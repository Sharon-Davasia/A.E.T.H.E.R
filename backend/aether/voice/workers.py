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
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

DEFAULT_STAGE_WORKERS = 2
DEFAULT_SHUTDOWN_TIMEOUT_SECONDS = 5.0
MAX_PENDING_JOBS = 16


class StageJobCancelled(RuntimeError):
    """A queued stage job was cancelled BEFORE its worker body ran.

    Distinct from any unexpected worker failure: the owning layer reports
    this honestly as a cancelled/discarded job, never as a crash and never
    as silent disappearance (P5-N04).
    """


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
    """One owned stage execution with generation-bound staleness.

    The job RETAINS its cancellation token and its future together: a
    cancelled job stays owned (its future can be polled and its token is
    signalled cooperatively) instead of being silently dropped.
    """

    job_id: str
    generation: int
    token: CancelledToken = field(default_factory=CancelledToken)
    future: Future[Any] | None = None
    created_at: float = field(default_factory=time.monotonic)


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
        self._pending: dict[str, StageJob] = {}
        self._max_pending = max_pending
        self._closed = False

    @property
    def active(self) -> int:
        with self._lock:
            return len(self._pending)

    def submit(
        self,
        job_id: str,
        generation: int,
        fn: Callable[[CancelledToken], Any],
    ) -> tuple[StageJob, Future[Any]]:
        """Run ``fn`` on an owned worker; raise when the bound is exceeded.

        Duplicate ACTIVE job identities are rejected; completion callbacks
        are registered AFTER the lock is released (they acquire the same
        lock and must never run under it).
        """
        with self._lock:
            if self._closed:
                raise RuntimeError(f"{self._name} stage is shut down")
            if job_id in self._pending:
                raise RuntimeError(f"{self._name} stage duplicate active job identity")
            if len(self._pending) >= self._max_pending:
                raise RuntimeError(f"{self._name} stage backlog bound exceeded")
            job = StageJob(job_id=job_id, generation=generation)

            def guarded() -> Any:
                if job.token.cancelled:
                    raise StageJobCancelled("stage job cancelled before execution")
                return fn(job.token)

            future = self._pool.submit(guarded)
            job.future = future
            self._pending[job_id] = job

        def _done(_: Future[Any]) -> None:
            with self._lock:
                self._pending.pop(job_id, None)

        future.add_done_callback(_done)
        return job, future

    def cancel(self, job_id: str, *, generation: int | None = None) -> bool:
        """Cancel one owned job by exact identity.

        Signals cooperative cancellation (running jobs observe the token)
        and cancels queued work.  ``generation`` filters by generation: a
        mismatched generation is never cancelled.  Returns True when an
        owned job identity matched and cancellation was signalled.
        """
        with self._lock:
            job = self._pending.get(job_id)
            if job is None:
                return False
            if generation is not None and job.generation != generation:
                return False
        job.token.cancel()
        future = job.future
        if future is not None:
            future.cancel()
        return True

    def cancel_all(self, *, generation: int | None = None) -> int:
        """Request cancellation of every owned job; returns how many matched.

        With ``generation`` set only jobs of that generation are cancelled
        (generation isolation); without it every job is cancelled.
        """
        with self._lock:
            jobs = [
                job
                for job in self._pending.values()
                if generation is None or job.generation == generation
            ]
        for job in jobs:
            job.token.cancel()
            if job.future is not None:
                job.future.cancel()
        return len(jobs)

    def shutdown(self, *, timeout_seconds: float = DEFAULT_SHUTDOWN_TIMEOUT_SECONDS) -> bool:
        """Verified worker shutdown; True when every owned job finished in time.

        The result must be CHECKED by the caller: an unsuccessful shutdown
        means workers (or devices they hold) may still be active and cleanup
        must never be reported as completed.
        """
        with self._lock:
            self._closed = True
            jobs = list(self._pending.values())
        for job in jobs:
            job.token.cancel()
            if job.future is not None:
                job.future.cancel()
        self._pool.shutdown(wait=False, cancel_futures=True)
        deadline = threading.Event()
        # ThreadPoolExecutor has no public join API; poll completion bound.
        remaining = timeout_seconds
        while remaining > 0:
            if all(job.future is None or job.future.done() for job in jobs):
                return True
            deadline.wait(0.05)
            remaining -= 0.05
        return all(job.future is None or job.future.done() for job in jobs)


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
        """Stop the capture loop; True only when the worker thread has
        VERIFIEDLY exited (joined) within the bound."""
        self._stop.set()
        thread = self._thread
        if thread is None:
            return True
        if thread is threading.current_thread():
            # Called from inside the loop (e.g. an error path): request-only -
            # a thread cannot join itself.  The loop exits at the next check.
            # P5-N22 (P0-2): a self-stop NEVER falsely establishes thread
            # termination - the thread is still running until it returns.
            return False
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
    "StageJobCancelled",
]
