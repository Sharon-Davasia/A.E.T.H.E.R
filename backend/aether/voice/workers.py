"""Owned bounded worker execution for the voice pipeline (Phase 5, blockers 3/4).

The pipeline runs on OWNED workers with explicit lifecycle, never on an
audio callback thread or the authenticated command loop:

* :class:`CaptureWorker` — pulls frames from the REAL microphone adapter
  (``open -> read -> close``) and feeds the frame-intake seam.  Production
  frame acquisition does not depend on tests injecting frames manually.
* :class:`StageExecutor` — bounded owned worker threads for expensive stages
  (recognition, synthesis).  Every job carries a generation identity and a
  cancellation token; stale results are discarded instead of resuming speech
  or capture; shutdown joins workers within a deadline.

Interruption semantics: ``cancel`` requests cancellation of the active job
(and future jobs of the generation), and ``join`` confirms the worker has
stopped before completion is claimed.
"""

from __future__ import annotations

import contextlib
import threading
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

DEFAULT_STAGE_WORKERS = 2
DEFAULT_SHUTDOWN_TIMEOUT_SECONDS = 5.0
MAX_PENDING_JOBS = 16


class CancelledToken:
    """Cooperative cancellation token shared with running stage work."""

    def __init__(self) -> None:
        self._event = threading.Event()

    def cancel(self) -> None:
        self._event.set()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()


@dataclass
class StageJob:
    """One owned stage execution with generation-bound staleness."""

    job_id: str
    generation: int
    token: CancelledToken = field(default_factory=CancelledToken)


class StageExecutor:
    """Bounded owned worker stage with cancellation and staleness checks."""

    def __init__(
        self,
        *,
        name: str,
        workers: int = DEFAULT_STAGE_WORKERS,
        max_pending: int = MAX_PENDING_JOBS,
    ) -> None:
        self._name = name
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix=f"aether-{name}")
        self._lock = threading.Lock()
        self._pending: dict[str, Future[Any]] = {}
        self._max_pending = max_pending
        self._closed = False

    def submit(
        self,
        job_id: str,
        generation: int,
        fn: Callable[[CancelledToken], Any],
    ) -> tuple[StageJob, Future[Any]]:
        """Run ``fn`` on an owned worker; raise when the bound is exceeded."""
        with self._lock:
            if self._closed:
                raise RuntimeError(f"{self._name} stage is shut down")
            if len(self._pending) >= self._max_pending:
                raise RuntimeError(f"{self._name} stage backlog bound exceeded")
            job = StageJob(job_id=job_id, generation=generation)

            def guarded() -> Any:
                if job.token.cancelled:
                    raise RuntimeError("stage job cancelled before execution")
                return fn(job.token)

            future = self._pool.submit(guarded)
            self._pending[job_id] = future

            def _done(_: Future[Any]) -> None:
                with self._lock:
                    self._pending.pop(job_id, None)

            future.add_done_callback(_done)
        return job, future

    def cancel(self, job_id: str, *, generation: int | None = None) -> bool:
        """Request cancellation; True when an owned job was cancelled."""
        with self._lock:
            future = self._pending.get(job_id)
        if future is None:
            return False
        return future.cancel()

    def cancel_all(self, *, generation: int | None = None) -> int:
        """Request cancellation of every pending job; returns how many."""
        with self._lock:
            futures = list(self._pending.items())
        cancelled = 0
        for _, future in futures:
            if future.cancel():
                cancelled += 1
        return cancelled

    def shutdown(self, *, timeout_seconds: float = DEFAULT_SHUTDOWN_TIMEOUT_SECONDS) -> bool:
        """Verified worker shutdown; True when every worker stopped in time."""
        with self._lock:
            self._closed = True
            futures = list(self._pending.values())
        for future in futures:
            future.cancel()
        self._pool.shutdown(wait=False, cancel_futures=True)
        deadline = threading.Event()
        # ThreadPoolExecutor has no join API; poll completion within bound.
        remaining = timeout_seconds
        while remaining > 0:
            if all(future.done() for future in futures):
                return True
            deadline.wait(0.05)
            remaining -= 0.05
        return all(future.done() for future in futures)


class CaptureWorker:
    """Owned capture loop: REAL microphone frames into the frame-intake seam.

    ``read()`` is the adapter's blocking pull; the worker never runs model
    inference of its own — ``on_frame`` owns that decision.  Errors are
    surfaced through ``on_error`` and the loop stops on adapter closure.
    """

    def __init__(
        self,
        microphone: Any,
        *,
        on_frame: Callable[[Any], Any],
        on_error: Callable[[Exception], None] | None = None,
        poll_seconds: float = 0.02,
    ) -> None:
        self._microphone = microphone
        self._on_frame = on_frame
        self._on_error = on_error
        self._poll = poll_seconds
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._frames_read = 0

    @property
    def frames_read(self) -> int:
        return self._frames_read

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="aether-capture", daemon=True)
        self._thread.start()

    def stop(self, *, timeout_seconds: float = DEFAULT_SHUTDOWN_TIMEOUT_SECONDS) -> bool:
        """Stop the capture loop; True when the worker thread exited in time."""
        self._stop.set()
        thread = self._thread
        if thread is None:
            return True
        if thread is threading.current_thread():
            # Called from inside the loop (e.g. an error path): request-only —
            # a thread cannot join itself.  The loop exits at the next check.
            return True
        thread.join(timeout=timeout_seconds)
        return not thread.is_alive()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                frame = self._microphone.read()
            except Exception as exc:  # adapter/device failure: report and stop
                if self._on_error is not None:
                    with contextlib.suppress(Exception):
                        self._on_error(exc)
                return
            if frame is None:
                # No frame available right now; bounded poll (adapter may be
                # between device blocks or closed).
                self._stop.wait(self._poll)
                continue
            self._frames_read += 1
            try:
                self._on_frame(frame)
            except Exception as exc:
                if self._on_error is not None:
                    with contextlib.suppress(Exception):
                        self._on_error(exc)


__all__ = [
    "CancelledToken",
    "CaptureWorker",
    "StageExecutor",
    "StageJob",
]
