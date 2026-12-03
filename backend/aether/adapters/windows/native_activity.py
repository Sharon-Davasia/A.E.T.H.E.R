"""Privacy-preserving native activity signals (CP6 + N3), disabled.

Real source behind the same activation gate as the other native
adapters. Its job is manual-takeover evidence for *controlled
operations only*: WinEvent foreground/focus signals plus - solely
while a controlled operation is being executed - low-level
mouse/keyboard hooks that produce one content-free activity signal
per input event. It records no keystrokes, key codes, typed text,
pointer coordinates/histories or clipboard content.

N3 input-safety contract (after the b89ce6d campaign freeze):
- Metadata observation opt-in never starts this source and never
  installs global input hooks. Composition starts it only through
  the operation-scoped monitoring gate, before dispatch, and
  releases it when the operation ends.
- Low-level callbacks are strictly minimal: negative hook codes are
  forwarded immediately; otherwise the hook chain is called FIRST
  and its result returned unchanged, with only an O(1) counter
  increment as bookkeeping. No authority lookup, foreground query,
  database, IPC, filesystem, waiting or logging happens inside an
  input callback, and callback failures can never alter, delay or
  consume the user's input event. Pump ticks only enqueue a
  content-free marker; foreground identity resolution and signal
  emission happen on the separate bounded consumer thread.
- All Win32 signatures are declared pointer-width (HHOOK/HWND/
  LRESULT/WPARAM/LPARAM), verified against the official Windows
  documentation for LowLevelMouseProc / LowLevelKeyboardProc /
  CallNextHookEx.
- Lifecycle: the owning thread initializes its message queue before
  startup is acknowledged; partial installation rolls back every
  installed hook on the owning thread; the test seam's ``healthy()``
  checks lifecycle, queue, in-flight consumer, and input acknowledgement
  state. It is not proof of native hook coverage. Silent low-level hook
  removal is not observable through this API, so native activity startup
  is disabled until an independently verifiable coverage mechanism exists.
  ``stop()`` retains thread/handle references when cleanup is unconfirmed.
  Diagnostics are bounded and content-free.

On non-Windows platforms, or without trusted activation, construction
raises. ``FakeActivitySource`` and ``for_testing()`` serve tests only;
fake evidence is never native evidence. The precise native mechanism
of the b89ce6d freeze remains unconfirmed, and repeated health checks
cannot establish unobservable native input coverage.
"""

from __future__ import annotations

import contextlib
import queue
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

from aether.adapters.windows.native_observer import ActivationContext
from aether.core.apps.focus import ActivitySignal

WH_MOUSE_LL = 14
WH_KEYBOARD_LL = 13
EVENT_SYSTEM_FOREGROUND = 0x0003
EVENT_OBJECT_FOCUS = 0x8005

# Bounded, content-free lifecycle stage names (diagnostics only).
_STAGE_IDLE = "idle"
_STAGE_QUEUE = "message_queue"
_STAGE_HOOKS = "installing_hooks"
_STAGE_RUNNING = "running"
_STAGE_STOP_TIMEOUT = "stop_timeout"
_STAGE_FAILED = "startup_failed"


class NativeActivityDisabled(RuntimeError):
    pass


@dataclass(slots=True)
class FakeActivitySource:
    """Deterministic signal source for tests (not native evidence)."""

    emit_to: Callable[[ActivitySignal], None] | None = None
    _signals: list[ActivitySignal] = field(default_factory=list)
    start_calls: int = 0
    stop_calls: int = 0
    monitoring: bool = False

    def supports_effectful_operations(self) -> bool:
        """Test seam: deterministic signals satisfy the effectful prerequisite."""
        return True

    def emit(self, signal: ActivitySignal) -> None:
        self._signals.append(signal)
        if self.emit_to is not None:
            self.emit_to(signal)

    def foreground_changed(self, window_id: str | None) -> None:
        self.emit(
            ActivitySignal(kind="foreground_changed", window_id=window_id, at=datetime.now(UTC))
        )

    def manual_activity(self, window_id: str) -> None:
        self.emit(
            ActivitySignal(
                kind="manual_activity_in_window", window_id=window_id, at=datetime.now(UTC)
            )
        )

    def start(self) -> None:
        self.start_calls += 1
        self.monitoring = True

    def stop(self) -> bool:
        self.stop_calls += 1
        self.monitoring = False
        return True

    def healthy(self) -> bool:
        return self.monitoring


def _make_ll_callback(
    *,
    note_activity: Callable[[], None],
    call_next: Callable[[int, int, int], int],
) -> Callable[[int, int, int], int]:
    """Build the low-level hook callback body (pure, testable).

    Input transparency is structural here:
    - ``n_code < 0``: forwarded immediately, nothing else happens
      (per the LowLevelMouseProc/LowLevelKeyboardProc contract).
    - Otherwise the hook chain is invoked FIRST and its result is
      returned unchanged; the only bookkeeping is ``note_activity``
      (an O(1) counter increment supplied by the caller).
    - ``w_param``/``l_param`` are passed to the chain and never
      inspected, so no key code, coordinate or payload is read.
    - A bookkeeping failure cannot change the forwarded result.
    """

    def _callback(n_code: int, w_param: int, l_param: int) -> int:
        if n_code < 0:
            return call_next(n_code, w_param, l_param)
        result = call_next(n_code, w_param, l_param)
        with contextlib.suppress(Exception):
            note_activity()
        return result

    return _callback


def _configure_activity_user32(user32: Any, kernel32: Any, ctypes_module: Any) -> None:
    """Declare pointer-width Win32 signatures for the activity API.

    Verified against the official Windows documentation:
    SetWindowsHookExW returns HHOOK and takes (idHook, lpfn,
    hmod, dwThreadId); CallNextHookEx returns LRESULT and takes
    (hhk, nCode, wParam, lParam); UnhookWindowsHookEx returns BOOL
    and takes HHOOK. Handles/results are pointer-sized and must
    never pass through a default C-int signature.
    """
    c = ctypes_module
    user32.SetWindowsHookExW.restype = c.c_void_p  # HHOOK
    user32.SetWindowsHookExW.argtypes = [c.c_int, c.c_void_p, c.c_void_p, c.c_uint]
    user32.CallNextHookEx.restype = c.c_ssize_t  # LRESULT
    user32.CallNextHookEx.argtypes = [c.c_void_p, c.c_int, c.c_size_t, c.c_ssize_t]
    # Win32 BOOL is a 4-byte int, not a 1-byte C bool: every BOOL
    # return below is declared c_int so no result byte is truncated
    # or misread through a _Bool-width signature.
    user32.UnhookWindowsHookEx.restype = c.c_int  # BOOL
    user32.UnhookWindowsHookEx.argtypes = [c.c_void_p]
    user32.SetWinEventHook.restype = c.c_void_p  # HWINEVENTHOOK
    user32.SetWinEventHook.argtypes = [
        c.c_uint,
        c.c_uint,
        c.c_void_p,
        c.c_void_p,
        c.c_uint,
        c.c_uint,
        c.c_uint,
    ]
    user32.UnhookWinEvent.restype = c.c_int  # BOOL
    user32.UnhookWinEvent.argtypes = [c.c_void_p]
    user32.GetForegroundWindow.restype = c.c_void_p  # HWND
    user32.GetForegroundWindow.argtypes = []
    user32.GetMessageW.restype = c.c_int
    user32.GetMessageW.argtypes = [c.c_void_p, c.c_void_p, c.c_uint, c.c_uint]
    user32.PeekMessageW.restype = c.c_int  # BOOL
    user32.PeekMessageW.argtypes = [c.c_void_p, c.c_void_p, c.c_uint, c.c_uint, c.c_uint]
    user32.PostThreadMessageW.restype = c.c_int  # BOOL
    user32.PostThreadMessageW.argtypes = [c.c_uint, c.c_uint, c.c_size_t, c.c_ssize_t]
    user32.TranslateMessage.restype = c.c_int  # BOOL
    user32.TranslateMessage.argtypes = [c.c_void_p]
    user32.DispatchMessageW.restype = c.c_ssize_t
    user32.DispatchMessageW.argtypes = [c.c_void_p]
    kernel32.GetCurrentThreadId.restype = c.c_uint
    kernel32.GetCurrentThreadId.argtypes = []


class ActivityWin32Api(Protocol):
    """Bounded Win32 surface the activity source depends on."""

    def initialize_message_queue(self) -> None: ...

    def thread_id(self) -> int: ...

    def set_win_event_hook(self, event_type: int, callback: Callable[[int], None]) -> int: ...

    def unhook_win_event(self, handle: int) -> bool: ...

    def set_low_level_hook(self, hook_id: int, callback: Callable[[int, int, int], int]) -> int: ...

    def unhook_low_level_hook(self, handle: int) -> bool: ...

    def call_next_hook(self, n_code: int, w_param: int, l_param: int) -> int: ...

    def get_foreground_window(self) -> int: ...

    def message_pump(
        self, should_stop: Callable[[], bool], on_tick: Callable[[], None]
    ) -> None: ...

    def post_pump_quit(self) -> None: ...


class NativeActivitySource:
    """Operation-scoped activity monitoring (Windows, gated).

    The owning hook thread installs and removes every hook.
    Composition starts this source only for controlled operations;
    metadata observation never touches it.
    """

    def __init__(
        self,
        *,
        activation: ActivationContext | None,
        emit_to: Callable[[ActivitySignal], None],
        resolve_window_id: Callable[[int], str | None] | None = None,
        api: ActivityWin32Api | None = None,
        _test_only: bool = False,
    ) -> None:
        if activation is None or (api is None and sys.platform != "win32"):
            raise NativeActivityDisabled(
                "native activity monitoring requires Windows + trusted activation; disabled"
            )
        self._emit_to = emit_to
        # Authoritative HWND -> authorized window resource id,
        # resolved only through the app/window authority (injected
        # by trusted composition via bind_window_id_resolver). An
        # unresolvable foreground stays unknown (None), which the
        # focus coordinator treats conservatively.
        self._resolve_window_id = resolve_window_id
        self._api: ActivityWin32Api | None = api
        # Only for_testing() may exercise the hook lifecycle. Native
        # low-level-hook coverage cannot currently be independently
        # verified, so production startup fails closed before installing.
        self._test_only = _test_only
        self._lock = threading.Lock()
        # Serializes queue ownership transitions with health snapshots so
        # a just-dequeued event cannot disappear between qsize() and the
        # consumer-in-flight watermark. The low-level input callback never
        # takes this lock; it only increments its O(1) counter.
        self._work_lock = threading.Lock()
        self._events_ready = threading.Event()
        self._stop = threading.Event()
        self._consumer_stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._consumer_thread: threading.Thread | None = None
        self._started = False
        self._queue_ready = False
        self._stage = _STAGE_IDLE
        self._hooks: dict[str, int] = {}
        self._cleanup_failures = 0
        self._callback_failures = 0
        self._input_events = 0
        self._emitted_events = 0
        self._acknowledged_input_events = 0
        self._foreground_window_id: str | None = None
        self._lifecycle_error: str | None = None
        # N3-R1: all authority resolution and signal emission happen
        # on a separate bounded consumer thread. The hook-owning
        # thread only enqueues content-free (kind, hwnd) items and
        # increments the input counter - no lookups, locks that can
        # block on authority state, IPC, storage or logging.
        self._events: queue.Queue[tuple[str, int, int, int]] = queue.Queue(maxsize=256)
        self._generation = 0
        self._overflowed = False
        self._dropped_events = 0
        self._consumer_failures = 0
        self._consumer_failed = False
        self._last_pump_tick: float = 0.0
        self._consumer_busy_since: float = 0.0
        self._consumer_in_flight = False

    @property
    def monitoring_generation(self) -> int:
        """Generation of the current monitoring cycle (0 = none)."""
        return self._generation if self._started else 0

    @classmethod
    def for_testing(
        cls,
        api: ActivityWin32Api,
        *,
        emit_to: Callable[[ActivitySignal], None],
        resolve_window_id: Callable[[int], str | None] | None = None,
    ) -> NativeActivitySource:
        """Explicit test seam for fake APIs (never native evidence)."""
        return cls(
            activation=ActivationContext(issuer="test-fake-api"),
            emit_to=emit_to,
            resolve_window_id=resolve_window_id,
            api=api,
            _test_only=True,
        )

    def bind_window_id_resolver(self, resolver: Callable[[int], str | None]) -> None:
        """Inject the authoritative HWND->window-id resolver.

        Called by trusted composition, which owns the app/window
        authority the factory cannot see at construction time.
        """
        self._resolve_window_id = resolver

    # -- hook-thread handlers: enqueue only, never process --------------

    def _resolve(self, hwnd: int) -> str | None:
        """Authoritative resolution - CONSUMER thread only."""
        resolver = self._resolve_window_id
        if resolver is None or not hwnd:
            return None
        with contextlib.suppress(Exception):
            return resolver(hwnd)
        return None

    def _enqueue(self, kind: str, hwnd: int, input_sequence: int = 0) -> bool:
        """Bounded, non-blocking handoff from the hook thread.

        On overflow the event is dropped and the overflow is latched.
        Input markers carry the last callback counter they represent so
        health can require callback -> enqueue -> consumer acknowledgement.
        """
        with self._work_lock:
            try:
                self._events.put_nowait((kind, hwnd, self._generation, input_sequence))
            except queue.Full:
                self._overflowed = True
                self._dropped_events += 1
                return False
            self._events_ready.set()
            return True

    def _on_foreground_event(self, hwnd: int) -> None:
        self._enqueue("foreground", hwnd)

    def _on_focus_event(self, hwnd: int) -> None:
        self._enqueue("focus", hwnd)

    def _note_input_activity(self) -> None:
        # The entire low-level callback bookkeeping: one counter.
        # Coalescing is safe - any input in the operation window
        # produces a takeover signal on the next pump tick; nothing
        # about the event itself is read or retained.
        self._input_events += 1

    def _drain_input_activity(self) -> None:
        """Pump tick (hook thread): heartbeat + enqueue only.

        No foreground query, no authority resolution, no emission
        happens here; the consumer thread does that work. At most
        one input item per tick regardless of event volume. The emitted
        watermark advances only after the bounded queue accepts the item.
        """
        with self._work_lock:
            self._last_pump_tick = time.monotonic()
            input_sequence = self._input_events
            emitted_sequence = self._emitted_events
        if emitted_sequence == input_sequence:
            return
        if self._enqueue("input", 0, input_sequence):
            with self._work_lock:
                self._emitted_events = max(self._emitted_events, input_sequence)

    # -- consumer thread: resolution + emission, bounded -----------------

    def _consume(self) -> None:
        while not self._consumer_stop.is_set():
            # Dequeue and publish the in-flight marker under the same
            # lock used by enqueue and health snapshots. There is no
            # interval where qsize is zero but this item is unclaimed.
            with self._work_lock:
                try:
                    item = self._events.get_nowait()
                except queue.Empty:
                    self._events_ready.clear()
                    item = None
                else:
                    self._consumer_busy_since = time.monotonic()
                    self._consumer_in_flight = True
                    if self._events.empty():
                        self._events_ready.clear()
                    else:
                        self._events_ready.set()
            if item is None:
                self._events_ready.wait(timeout=0.05)
                continue

            kind, hwnd, generation, input_sequence = item
            try:
                if kind == "foreground":
                    window_id = self._resolve(hwnd)
                    self._foreground_window_id = window_id
                    self._emit_to(
                        ActivitySignal(
                            kind="foreground_changed",
                            window_id=window_id,
                            at=datetime.now(UTC),
                            generation=generation,
                        )
                    )
                elif kind == "focus":
                    window_id = self._resolve(hwnd)
                    if window_id is not None:
                        self._emit_to(
                            ActivitySignal(
                                kind="manual_activity_in_window",
                                window_id=window_id,
                                at=datetime.now(UTC),
                                generation=generation,
                            )
                        )
                else:  # input: resolve the CURRENT foreground here
                    window_id = None
                    api = self._api
                    if api is not None:
                        with contextlib.suppress(Exception):
                            window_id = self._resolve(api.get_foreground_window())
                    # N3-R3: an unresolved current identity stays
                    # unknown (None). A stale foreground identity is
                    # never substituted for it.
                    self._emit_to(
                        ActivitySignal(
                            kind="manual_activity_in_window",
                            window_id=window_id,
                            at=datetime.now(UTC),
                            generation=generation,
                        )
                    )
                with self._work_lock:
                    if kind == "input" and generation == self._generation:
                        self._acknowledged_input_events = max(
                            self._acknowledged_input_events, input_sequence
                        )
                    self._consumer_failures = 0
            except Exception:
                # Bounded consumer failure: repeated failures mark
                # monitoring failed (health denies automation) and
                # the consumer exits rather than spinning.
                with self._work_lock:
                    self._consumer_failures += 1
                    self._callback_failures += 1
                    failed = self._consumer_failures >= 8
                    if failed:
                        self._consumer_failed = True
                if failed:
                    return
            finally:
                with self._work_lock:
                    self._consumer_busy_since = 0.0
                    self._consumer_in_flight = False
                    if self._events.empty():
                        self._events_ready.clear()
                    else:
                        self._events_ready.set()

    # -- lifecycle ---------------------------------------------------------

    def start(self, *, timeout: float = 5.0) -> None:
        with self._lock:
            if not self._test_only:
                self._stage = "coverage_unverifiable"
                self._lifecycle_error = "native_coverage_unverifiable"
                raise NativeActivityDisabled(
                    "native input coverage is not independently verifiable; Stage B is disabled"
                )
            if self._thread is not None or self._consumer_thread is not None:
                if self._started and self.healthy():
                    return  # already monitoring: no duplicate instance
                raise NativeActivityDisabled(
                    "activity monitoring lifecycle unresolved; refusing duplicate instance"
                )
            if self._hooks:
                # A previous cycle left hooks whose removal was never
                # confirmed: cleanup is unresolved and no new instance
                # may be layered over it.
                raise NativeActivityDisabled(
                    "activity monitoring cleanup unresolved; refusing new instance"
                )
            api = self._api
            if api is None:  # pragma: no cover - Windows production path
                api = _CtypesActivityApi()
                self._api = api
            self._stop.clear()
            self._stage = _STAGE_QUEUE
            self._lifecycle_error = None
            ready = threading.Event()
            failure: list[BaseException] = []

            # Fresh monitoring cycle: new generation, empty bounded
            # queue (pending signals from any earlier cycle are
            # discarded, never carried into this operation).
            with self._work_lock:
                self._generation += 1
                self._events = queue.Queue(maxsize=256)
                self._events_ready.clear()
                self._overflowed = False
                self._dropped_events = 0
                self._input_events = 0
                self._emitted_events = 0
                self._acknowledged_input_events = 0
                self._consumer_in_flight = False
                self._consumer_busy_since = 0.0
                self._consumer_failures = 0
                self._consumer_failed = False
            self._consumer_stop.clear()

            def _run() -> None:
                hooks = self._hooks

                def _unhook_all() -> None:
                    # Cleanup accounting (N3-R5): a hook reference is
                    # cleared ONLY when its removal is confirmed. A
                    # failed removal keeps the handle recorded, so
                    # diagnostics and health keep reporting it and no
                    # later cycle can pretend cleanup succeeded.
                    for name, handle in list(hooks.items()):
                        try:
                            if name in ("foreground", "focus"):
                                ok = api.unhook_win_event(handle)
                            else:
                                ok = api.unhook_low_level_hook(handle)
                        except Exception:
                            ok = False
                        if ok:
                            hooks.pop(name, None)
                        else:
                            self._cleanup_failures += 1

                try:
                    # Message queue exists before hooks are installed
                    # and before startup can be acknowledged.
                    api.initialize_message_queue()
                    self._queue_ready = True
                    self._stage = _STAGE_HOOKS
                    ll_callback = _make_ll_callback(
                        note_activity=self._note_input_activity,
                        call_next=api.call_next_hook,
                    )
                    hooks["mouse"] = api.set_low_level_hook(WH_MOUSE_LL, ll_callback)
                    if not hooks["mouse"]:
                        raise NativeActivityDisabled("mouse activity hook unavailable")
                    hooks["keyboard"] = api.set_low_level_hook(WH_KEYBOARD_LL, ll_callback)
                    if not hooks["keyboard"]:
                        raise NativeActivityDisabled("keyboard activity hook unavailable")
                    hooks["foreground"] = api.set_win_event_hook(
                        EVENT_SYSTEM_FOREGROUND, self._on_foreground_event
                    )
                    if not hooks["foreground"]:
                        raise NativeActivityDisabled("foreground event hook unavailable")
                    hooks["focus"] = api.set_win_event_hook(
                        EVENT_OBJECT_FOCUS, self._on_focus_event
                    )
                    if not hooks["focus"]:
                        raise NativeActivityDisabled("focus event hook unavailable")
                except BaseException as exc:
                    # Exception-safe rollback: hooks installed so far
                    # are removed here, on their owning thread.
                    self._stage = _STAGE_FAILED
                    self._lifecycle_error = type(exc).__name__
                    _unhook_all()
                    self._queue_ready = False
                    failure.append(exc)
                    ready.set()
                    return
                self._hooks = hooks
                self._started = True
                self._stage = _STAGE_RUNNING
                with self._work_lock:
                    self._last_pump_tick = time.monotonic()
                ready.set()  # startup acknowledged only with simulated hooks live
                try:
                    api.message_pump(self._stop.is_set, self._drain_input_activity)
                finally:
                    _unhook_all()
                    self._started = False
                    self._queue_ready = False

            consumer = threading.Thread(
                target=self._consume, name="aether-activity-consumer", daemon=True
            )
            self._consumer_thread = consumer
            consumer.start()
            thread = threading.Thread(target=_run, name="aether-activity-hook", daemon=True)
            self._thread = thread
            thread.start()
            if not ready.wait(timeout=timeout):
                self._stop.set()
                with contextlib.suppress(Exception):
                    api.post_pump_quit()
                self._stage = _STAGE_FAILED
                self._lifecycle_error = "startup_timeout"
                raise NativeActivityDisabled("activity monitoring startup timed out")
            if failure:
                thread.join(timeout=timeout)
                self._consumer_stop.set()
                self._events_ready.set()
                consumer.join(timeout=timeout)
                if not thread.is_alive():
                    self._thread = None
                if not consumer.is_alive():
                    self._consumer_thread = None
                raise NativeActivityDisabled(
                    f"activity monitoring failed to start ({type(failure[0]).__name__})"
                )

    def supports_effectful_operations(self) -> bool:
        """Effectful-capability prerequisite (input-safety coverage).

        Only the explicit ``for_testing`` seam reports True. Production
        low-level hook coverage cannot be independently verified, so a
        production source never satisfies the prerequisite and every
        native effectful capability stays disabled at the composition
        boundary (fail closed).
        """
        return self._test_only

    def healthy(self) -> bool:
        """Check test-seam liveness and acknowledgement state only.

        This predicate is not proof of native input-hook coverage.
        The production source cannot start while silent hook removal
        remains unobservable; repeated calls never upgrade coverage.
        In the explicit fake seam, health requires the full simulated
        hook set, live threads/pump, no queued or in-flight consumer
        work, and equality of callback, enqueue, and acknowledgement
        watermarks. Any uncertainty denies the controlled operation.
        """
        if not self._test_only:
            return False
        thread = self._thread
        consumer = self._consumer_thread
        if not self._started or thread is None or not thread.is_alive():
            return False
        if consumer is None or not consumer.is_alive():
            return False
        if not self._queue_ready or self._stop.is_set():
            return False
        with self._work_lock:
            consumer_failed = self._consumer_failed
            overflowed = self._overflowed
            last_pump_tick = self._last_pump_tick
            pending = self._events.qsize() > 0 or self._consumer_in_flight
            input_events = self._input_events
            enqueued_events = self._emitted_events
            acknowledged_events = self._acknowledged_input_events
        if consumer_failed or overflowed:
            return False
        if time.monotonic() - last_pump_tick > 2.0:
            return False
        if pending:
            return False
        if input_events != enqueued_events:
            return False  # callback counted, marker not yet enqueued
        if enqueued_events != acknowledged_events:
            return False  # consumer has not acknowledged the marker
        return all(self._hooks.get(name) for name in ("mouse", "keyboard", "foreground", "focus"))

    def stop(self, *, timeout: float = 5.0) -> bool:
        """Bounded stop with confirmed termination.

        Returns True only when the hook thread has terminated (it
        removes its own hooks before exiting). On timeout the
        thread/stage references are RETAINED, health reports False,
        and a later start is refused rather than overlapping a
        second monitoring instance.
        """
        with self._lock:
            self._stop.set()
            api = self._api
            if api is not None:
                with contextlib.suppress(Exception):
                    api.post_pump_quit()
            thread = self._thread
            hook_alive = False
            if thread is not None:
                thread.join(timeout=timeout)
                hook_alive = thread.is_alive()
                if not hook_alive:
                    self._thread = None
            # The consumer stops only after the hook thread is done
            # enqueueing; pending items are discarded, not emitted
            # into a later operation.
            self._consumer_stop.set()
            self._events_ready.set()
            consumer = self._consumer_thread
            consumer_alive = False
            if consumer is not None:
                consumer.join(timeout=timeout)
                consumer_alive = consumer.is_alive()
                if not consumer_alive:
                    self._consumer_thread = None
            self._started = False
            if hook_alive or consumer_alive:
                self._stage = _STAGE_STOP_TIMEOUT
                self._lifecycle_error = "stop_timeout"
                return False  # references retained; never discarded
            if self._hooks:
                # Thread exited but some hook removals were never
                # confirmed (handles retained above): cleanup is
                # unresolved, shutdown is not confirmed, and start()
                # will refuse a new instance.
                self._stage = "cleanup_unresolved"
                self._lifecycle_error = "unhook_unconfirmed"
                return False
            # Invalidate the cycle: queued leftovers and the
            # generation stamp can never leak into a later operation.
            with self._work_lock:
                self._generation += 1
                self._events = queue.Queue(maxsize=256)
                self._events_ready.clear()
            self._stage = _STAGE_IDLE
            return True

    def diagnostics(self) -> dict[str, object]:
        """Bounded, content-free lifecycle diagnostics (no payload)."""
        thread = self._thread
        consumer = self._consumer_thread
        with self._work_lock:
            last_pump_tick = self._last_pump_tick
            generation = self._generation
            input_events = self._input_events
            enqueued_input_events = self._emitted_events
            acknowledged_input_events = self._acknowledged_input_events
            consumer_in_flight = self._consumer_in_flight
            consumer_busy_since = self._consumer_busy_since
            pending_events = self._events.qsize() + (1 if consumer_in_flight else 0)
            dropped_events = self._dropped_events
            overflowed = self._overflowed
            consumer_failures = self._consumer_failures
            callback_failures = self._callback_failures
        return {
            "stage": self._stage,
            "coverage_status": "test_fake_only" if self._test_only else "unverifiable",
            "thread_alive": bool(thread is not None and thread.is_alive()),
            "consumer_alive": bool(consumer is not None and consumer.is_alive()),
            "queue_ready": self._queue_ready,
            "pump_heartbeat_age_ms": (
                int((time.monotonic() - last_pump_tick) * 1000) if last_pump_tick else None
            ),
            "hooks": {
                name: bool(self._hooks.get(name))
                for name in ("mouse", "keyboard", "foreground", "focus")
            },
            "generation": generation,
            "input_events": input_events,
            "enqueued_input_events": enqueued_input_events,
            "acknowledged_input_events": acknowledged_input_events,
            "pending_events": pending_events,
            "consumer_in_flight": consumer_in_flight,
            "consumer_busy_ms": (
                int((time.monotonic() - consumer_busy_since) * 1000) if consumer_busy_since else 0
            ),
            "dropped_events": dropped_events,
            "overflowed": overflowed,
            "consumer_failures": consumer_failures,
            "cleanup_failures": self._cleanup_failures,
            "callback_failures": callback_failures,
            "lifecycle_error": self._lifecycle_error,
            "healthy": self.healthy(),
        }


class _CtypesActivityApi:  # pragma: no cover - exercised only on Windows
    """Real ctypes Win32 implementation (Windows only, not activated).

    Every signature is pointer-width via
    ``_configure_activity_user32``. Callback objects are retained
    for the life of their hooks. The message pump polls input
    counters and enqueues a bounded marker; foreground resolution
    and signal emission are performed by the separate consumer.
    """

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise NativeActivityDisabled("native_activity_requires_windows")
        import ctypes

        self._ctypes: Any = ctypes
        self._user32: Any = ctypes.windll.user32
        self._kernel32: Any = ctypes.windll.kernel32
        _configure_activity_user32(self._user32, self._kernel32, ctypes)
        self._winevent_type: Any = ctypes.WINFUNCTYPE(
            None,
            ctypes.c_void_p,
            ctypes.c_uint,
            ctypes.c_void_p,
            ctypes.c_long,
            ctypes.c_long,
            ctypes.c_uint,
            ctypes.c_uint,
        )
        self._ll_type: Any = ctypes.WINFUNCTYPE(
            ctypes.c_ssize_t, ctypes.c_int, ctypes.c_size_t, ctypes.c_ssize_t
        )
        self._callbacks: list[object] = []
        self._thread_id: int = 0

    def initialize_message_queue(self) -> None:
        ctypes = self._ctypes
        self._thread_id = int(self._kernel32.GetCurrentThreadId())
        msg = ctypes.create_string_buffer(48)
        self._user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)  # create the queue

    def thread_id(self) -> int:
        return self._thread_id

    def set_win_event_hook(self, event_type: int, callback: Callable[[int], None]) -> int:
        def _hook(_h: object, _event: object, hwnd: object, *_rest: object) -> None:
            with contextlib.suppress(Exception):
                callback(hwnd if isinstance(hwnd, int) else 0)

        c_callback = self._winevent_type(_hook)
        self._callbacks.append(c_callback)
        handle = self._user32.SetWinEventHook(event_type, event_type, None, c_callback, 0, 0, 0)
        return int(handle or 0)

    def unhook_win_event(self, handle: int) -> bool:
        return bool(self._user32.UnhookWinEvent(handle))

    def set_low_level_hook(self, hook_id: int, callback: Callable[[int, int, int], int]) -> int:
        c_callback = self._ll_type(callback)
        self._callbacks.append(c_callback)
        handle = self._user32.SetWindowsHookExW(hook_id, c_callback, None, 0)
        return int(handle or 0)

    def unhook_low_level_hook(self, handle: int) -> bool:
        return bool(self._user32.UnhookWindowsHookEx(handle))

    def call_next_hook(self, n_code: int, w_param: int, l_param: int) -> int:
        return int(self._user32.CallNextHookEx(None, n_code, w_param, l_param))

    def get_foreground_window(self) -> int:
        return int(self._user32.GetForegroundWindow() or 0)

    def message_pump(self, should_stop: Callable[[], bool], on_tick: Callable[[], None]) -> None:
        import time

        ctypes = self._ctypes
        PM_REMOVE = 0x0001
        msg = ctypes.create_string_buffer(48)
        while not should_stop():
            while self._user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_REMOVE):
                self._user32.TranslateMessage(ctypes.byref(msg))
                self._user32.DispatchMessageW(ctypes.byref(msg))
            on_tick()
            time.sleep(0.01)

    def post_pump_quit(self) -> None:
        if self._thread_id:
            WM_QUIT = 0x0012
            self._user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
