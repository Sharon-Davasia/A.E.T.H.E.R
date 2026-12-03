"""Typed focus/window resource locks + manual-takeover handling (CP5-R8).

Locks coordinate *our own* tasks; they are never proof that a target
window is still valid — window/process identity and focus are
revalidated at every operation boundary. Acquisition ordering is
deterministic (window lock before the shared foreground lock) so two
tasks can never deadlock or run parallel foreground operations on
different windows. Locks have bounded duration and explicit release;
stale owners cannot release another owner's lock; expired locks are
reconciled rather than blocking later authorized tasks forever.

Manual takeover uses privacy-preserving activity signals only:
relevant foreground changes and same-window manual-activity signals.
No key values, typed text, pointer histories or clipboard content are
ever recorded. On takeover, automated actions stop, focus ownership
is released safely and stale observations are invalidated; resumption
requires a fresh precheck.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

MAX_LOCK_SECONDS = 30.0


@dataclass(frozen=True, slots=True)
class LockHandle:
    kind: str  # "window" | "foreground"
    key: str
    owner_task: str
    owner_session: str
    acquired_at: float
    expires_at: float
    # F13: unique ownership token; release and validity require it, so
    # a stale or forged handle can never act for the current owner.
    token: str = ""


@dataclass(slots=True)
class _HeldLock:
    handle: LockHandle
    window_id: str | None


@dataclass(frozen=True, slots=True)
class ActivitySignal:
    """Privacy-preserving activity signal (no content of any kind)."""

    kind: str  # "foreground_changed" | "manual_activity_in_window" | "focus_lost"
    window_id: str | None
    at: datetime
    # Monitoring-cycle generation (N3-R): signals stamped by an
    # activity source with the generation of the monitoring cycle
    # that produced them. 0 means unbound (test fakes). A mismatched
    # nonzero signal is ignored after a generation is bound; while an
    # operation is active but startup has not bound its generation,
    # it conservatively records takeover rather than losing evidence.
    generation: int = 0


@dataclass(slots=True)
class FocusCoordinator:
    """Deterministic, bounded focus/window lock coordination."""

    monotonic: Callable[[], float] = time.monotonic
    max_lock_seconds: float = MAX_LOCK_SECONDS
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _held: dict[tuple[str, str], _HeldLock] = field(default_factory=dict)
    _takeover_windows: set[str] = field(default_factory=set)
    _invalidated_snapshots: set[str] = field(default_factory=set)
    _active_operation_window: str | None = field(default=None)
    _operation_generation: int = 0
    _expected_activity_generation: int = 0

    # -- acquisition ----------------------------------------------------

    def _clear_active_if_unheld_locked(self) -> None:
        """The active-operation marker lives exactly as long as an
        operation lock for that window is held - every release path
        (release, release_task, takeover, expiry reconciliation)
        funnels through here so no stale ownership survives."""
        if self._active_operation_window is None:
            return
        if not any(v.window_id == self._active_operation_window for v in self._held.values()):
            self._active_operation_window = None

    def _reconcile_expired_locked(self) -> None:
        now = self.monotonic()
        for key in [k for k, v in self._held.items() if v.handle.expires_at <= now]:
            self._held.pop(key, None)
        self._clear_active_if_unheld_locked()

    def acquire_window(
        self, *, window_id: str, owner_task: str, owner_session: str, duration: float | None = None
    ) -> LockHandle | None:
        return self._acquire("window", window_id, owner_task, owner_session, duration, window_id)

    def acquire_foreground(
        self, *, owner_task: str, owner_session: str, window_id: str, duration: float | None = None
    ) -> LockHandle | None:
        """The single shared foreground-desktop lock (one holder system-wide)."""
        return self._acquire(
            "foreground", "desktop", owner_task, owner_session, duration, window_id
        )

    def _acquire(
        self,
        kind: str,
        key: str,
        owner_task: str,
        owner_session: str,
        duration: float | None,
        window_id: str | None,
    ) -> LockHandle | None:
        with self._lock:
            self._reconcile_expired_locked()
            slot = (kind, key)
            existing = self._held.get(slot)
            if existing is not None:
                # Same-task re-entry must not bypass session ownership.
                if (
                    existing.handle.owner_task == owner_task
                    and existing.handle.owner_session == owner_session
                ):
                    return existing.handle
                return None  # contention: fail, never queue-steal focus
            now = self.monotonic()
            handle = LockHandle(
                kind=kind,
                key=key,
                owner_task=owner_task,
                owner_session=owner_session,
                acquired_at=now,
                expires_at=now + min(duration or self.max_lock_seconds, MAX_LOCK_SECONDS),
            )
            self._held[slot] = _HeldLock(handle=handle, window_id=window_id)
            return handle

    def acquire_operation(
        self, *, window_id: str, owner_task: str, owner_session: str
    ) -> tuple[LockHandle, LockHandle] | None:
        """Deterministic ordering: window lock, then foreground lock.

        On foreground contention the window lock is released, so a
        failed task never blocks later authorized tasks.
        """
        window_lock = self.acquire_window(
            window_id=window_id, owner_task=owner_task, owner_session=owner_session
        )
        if window_lock is None:
            return None
        with self._lock:
            self._active_operation_window = window_id
            self._operation_generation += 1
        foreground_lock = self.acquire_foreground(
            owner_task=owner_task, owner_session=owner_session, window_id=window_id
        )
        if foreground_lock is None:
            self.release(window_lock)
            return None
        return window_lock, foreground_lock

    # -- release / reconciliation ----------------------------------------

    def release(self, handle: LockHandle) -> bool:
        """Release only the caller's own lock; stale owners fail."""
        with self._lock:
            slot = (handle.kind, handle.key)
            existing = self._held.get(slot)
            if existing is None:
                return False
            current = existing.handle
            if (
                current.token != handle.token
                or current.owner_task != handle.owner_task
                or current.owner_session != handle.owner_session
            ):
                return False  # another owner's lock: not ours to release
            self._held.pop(slot, None)
            self._clear_active_if_unheld_locked()
            return True

    def is_valid(self, handle: LockHandle) -> bool:
        """True while this exact ownership token is held and unexpired.

        Expiry never silently transfers ownership while a worker may
        still be executing: callers must re-check validity at every
        dispatch boundary and treat a lapsed lock after possible
        effect as uncertain, not as permission to proceed.
        """
        with self._lock:
            existing = self._held.get((handle.kind, handle.key))
            if existing is None or existing.handle.token != handle.token:
                return False
            return existing.handle.expires_at > self.monotonic()

    def release_task(self, owner_task: str) -> int:
        with self._lock:
            keys = [k for k, v in self._held.items() if v.handle.owner_task == owner_task]
            for key in keys:
                self._held.pop(key, None)
            self._clear_active_if_unheld_locked()
            return len(keys)

    def reconcile_after_crash(self) -> int:
        """Drop expired locks (e.g. after restart); returns count dropped."""
        with self._lock:
            before = len(self._held)
            self._reconcile_expired_locked()
            return before - len(self._held)

    def holder_of_window(self, window_id: str) -> str | None:
        with self._lock:
            self._reconcile_expired_locked()
            held = self._held.get(("window", window_id))
            return held.handle.owner_task if held else None

    # -- operation tracking (established before monitoring) --------------

    def begin_operation_tracking(self, window_id: str) -> int:
        """Establish the operation target + generation BEFORE any
        monitoring becomes authoritative for it (N3-R2 C1).

        Called by the executor as soon as the target is loaded and
        before the first monitoring availability check, so activity
        between monitoring startup, precheck, commitment and lock
        acquisition is attributed to this operation - never dropped
        for lack of an active marker, and never inherited from a
        previous operation (the generation increments every time).
        Returns the new operation generation."""
        with self._lock:
            self._active_operation_window = window_id
            self._operation_generation += 1
            return self._operation_generation

    def clear_operation_tracking(self, window_id: str | None = None) -> None:
        """Clear tracking on operation exit, unless locks still held."""
        with self._lock:
            if window_id is not None and self._active_operation_window != window_id:
                return
            self._clear_active_if_unheld_locked()

    # -- manual takeover ---------------------------------------------------

    def note_activity(self, signal: ActivitySignal) -> None:
        """Record a takeover-relevant signal (content-free).

        G04 mapping: signals are interpreted against the *active
        controlled operation*, never in isolation. Foreground moving
        to a different window is a takeover of the active operation;
        manual activity inside the active window is a takeover of it;
        manual activity in an unrelated window while nothing is held
        is only recorded for that window's own future checks. Unknown
        window identity (``None``) never clears or creates permission:
        it marks the active operation, conservatively.
        """
        with self._lock:
            active = self._active_operation_window
            # A signal from a different already-bound cycle is stale
            # and cannot contaminate this operation. During startup,
            # however, the operation target exists before composition
            # can bind the new monitoring generation. Any stamped
            # signal in that unbound interval is conservatively treated
            # as takeover for the active target rather than dropped.
            # This may deny on stale startup evidence, but can never
            # authorize after losing an input event.
            signal_generation = getattr(signal, "generation", 0)
            expected_generation = self._expected_activity_generation
            if signal_generation and signal_generation != expected_generation:
                if expected_generation == 0 and active is not None:
                    self._takeover_windows.add(active)
                return
            if signal.kind == "foreground_changed":
                if (active is not None and signal.window_id != active) or (
                    signal.window_id is None and active is not None
                ):
                    self._takeover_windows.add(active)
            elif signal.kind in ("manual_activity_in_window", "focus_lost"):
                if signal.window_id is not None:
                    self._takeover_windows.add(signal.window_id)
                elif active is not None:
                    # Unknown identity during an active operation is
                    # conservative, exactly as documented: it marks
                    # the ACTIVE operation as taken over. It never
                    # clears or creates permission.
                    self._takeover_windows.add(active)

    def set_expected_activity_generation(self, generation: int) -> None:
        """Bind the monitoring cycle whose signals are current.

        Called by trusted composition when operation monitoring is
        established (and with 0 when it is released)."""
        with self._lock:
            self._expected_activity_generation = generation

    @property
    def active_operation_window(self) -> str | None:
        with self._lock:
            return self._active_operation_window

    def takeover_detected(self, window_id: str) -> bool:
        with self._lock:
            return window_id in self._takeover_windows

    def on_takeover(self, window_id: str, *, snapshot_ids: tuple[str, ...] = ()) -> None:
        """Stop automation on this window: drop its locks, stale its snapshots."""
        with self._lock:
            self._takeover_windows.add(window_id)
            for key in [k for k, v in self._held.items() if v.window_id == window_id]:
                self._held.pop(key, None)
            self._clear_active_if_unheld_locked()
            self._invalidated_snapshots.update(snapshot_ids)

    def snapshot_invalidated(self, snapshot_id: str) -> bool:
        with self._lock:
            return snapshot_id in self._invalidated_snapshots

    def clear_takeover(self, window_id: str) -> None:
        """Called only by a fresh precheck before any resumption."""
        with self._lock:
            self._takeover_windows.discard(window_id)


def lock_deadline_exceeded(handle: LockHandle, *, now: datetime, acquired_wall: datetime) -> bool:
    return now - acquired_wall > timedelta(seconds=MAX_LOCK_SECONDS)
