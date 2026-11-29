"""N3: native input-safety regressions (fake APIs only).

These tests pin the input-transparency, monitoring-scope and
lifecycle contracts of the operation-scoped activity source and its
composition wiring. They are Linux/fake evidence only; they cannot
establish native Windows input transparency, which requires the
owner-side procedure in
docs/engineering/PHASE3_N3_INPUT_SAFETY_VERIFICATION.md.
"""

from __future__ import annotations

import ctypes
import threading
import time
from types import SimpleNamespace

import pytest

from aether.adapters.windows.native_activity import (
    WH_KEYBOARD_LL,
    WH_MOUSE_LL,
    NativeActivityDisabled,
    NativeActivitySource,
    _configure_activity_user32,
    _make_ll_callback,
)
from aether.core.apps.focus import ActivitySignal, FocusCoordinator

FG_HWND = 111
WINDOW_ID = "window:fixture"


class FakeActivityApi:
    """In-memory ActivityWin32Api fake with failure injection."""

    def __init__(self) -> None:
        self.order: list[str] = []
        self.fail: dict[str, str] = {}
        self.block_pump = threading.Event()
        self.unhook_calls: list[tuple[str, int]] = []
        self.install_counts: dict[str, int] = {}
        self.winevent_callbacks: dict[int, object] = {}
        self.ll_callback: object = None
        self.next_calls: list[tuple[int, int, int]] = []
        self.quit_posts = 0
        self._thread_id = 0
        self._handles = {"mouse": 1001, "keyboard": 1002, "foreground": 2003, "focus": 2004}

    # -- api surface ------------------------------------------------------
    def initialize_message_queue(self) -> None:
        self.order.append("queue")
        self._thread_id = threading.get_ident()

    def thread_id(self) -> int:
        return self._thread_id

    def _install(self, name: str) -> int:
        self.order.append(f"install:{name}")
        self.install_counts[name] = self.install_counts.get(name, 0) + 1
        mode = self.fail.get(name)
        if mode == "raise":
            raise RuntimeError(f"{name} install failed")
        if mode == "zero":
            return 0
        return self._handles[name]

    def set_win_event_hook(self, event_type: int, callback: object) -> int:
        name = "foreground" if event_type == 0x0003 else "focus"
        self.winevent_callbacks[event_type] = callback
        return self._install(name)

    def unhook_win_event(self, handle: int) -> bool:
        self.unhook_calls.append(("winevent", handle))
        return True

    def set_low_level_hook(self, hook_id: int, callback: object) -> int:
        name = "mouse" if hook_id == WH_MOUSE_LL else "keyboard"
        assert hook_id in (WH_MOUSE_LL, WH_KEYBOARD_LL)
        self.ll_callback = callback
        return self._install(name)

    def unhook_low_level_hook(self, handle: int) -> bool:
        self.unhook_calls.append(("ll", handle))
        return True

    def call_next_hook(self, n_code: int, w_param: int, l_param: int) -> int:
        self.next_calls.append((n_code, w_param, l_param))
        return 4242

    def get_foreground_window(self) -> int:
        return FG_HWND

    def message_pump(self, should_stop: object, on_tick: object) -> None:
        while True:
            if self.block_pump.is_set():
                # Stuck pump: cannot observe the stop request at all.
                time.sleep(0.01)
                continue
            if should_stop():  # type: ignore[operator]
                return
            on_tick()  # type: ignore[operator]
            time.sleep(0.005)

    def post_pump_quit(self) -> None:
        self.quit_posts += 1

    # -- test helpers -------------------------------------------------------
    def fire_foreground(self, hwnd: int) -> None:
        callback = self.winevent_callbacks[0x0003]
        callback(hwnd)  # type: ignore[operator]

    def fire_ll(self, n_code: int, w_param: int = 0, l_param: int = 0) -> int:
        return self.ll_callback(n_code, w_param, l_param)  # type: ignore[operator]


def _source(api: FakeActivityApi, signals: list[ActivitySignal]) -> NativeActivitySource:
    return NativeActivitySource.for_testing(
        api,
        emit_to=signals.append,
        resolve_window_id=lambda hwnd: WINDOW_ID if hwnd == FG_HWND else None,
    )


def _wait_for(predicate: object, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():  # type: ignore[operator]
            return True
        time.sleep(0.01)
    return False


# -- N3-A: input transparency --------------------------------------------


def test_abi_signatures_are_pointer_width() -> None:
    user32 = SimpleNamespace(
        SetWindowsHookExW=SimpleNamespace(),
        CallNextHookEx=SimpleNamespace(),
        UnhookWindowsHookEx=SimpleNamespace(),
        SetWinEventHook=SimpleNamespace(),
        UnhookWinEvent=SimpleNamespace(),
        GetForegroundWindow=SimpleNamespace(),
        GetMessageW=SimpleNamespace(),
        PeekMessageW=SimpleNamespace(),
        PostThreadMessageW=SimpleNamespace(),
        TranslateMessage=SimpleNamespace(),
        DispatchMessageW=SimpleNamespace(),
    )
    kernel32 = SimpleNamespace(GetCurrentThreadId=SimpleNamespace())
    _configure_activity_user32(user32, kernel32, ctypes)
    # HHOOK/HWND results are pointer-sized, never default C int.
    assert user32.SetWindowsHookExW.restype is ctypes.c_void_p
    assert user32.SetWinEventHook.restype is ctypes.c_void_p
    assert user32.GetForegroundWindow.restype is ctypes.c_void_p
    # LRESULT is pointer-width signed; WPARAM pointer-width unsigned.
    assert user32.CallNextHookEx.restype is ctypes.c_ssize_t
    assert user32.CallNextHookEx.argtypes[2] is ctypes.c_size_t
    assert user32.CallNextHookEx.argtypes[3] is ctypes.c_ssize_t
    assert user32.SetWindowsHookExW.argtypes == [
        ctypes.c_int,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_uint,
    ]
    assert ctypes.sizeof(user32.CallNextHookEx.restype) == ctypes.sizeof(ctypes.c_void_p)


def test_negative_code_forwarded_immediately_without_processing() -> None:
    noted: list[int] = []
    calls: list[tuple[int, int, int]] = []

    def call_next(n_code: int, w_param: int, l_param: int) -> int:
        calls.append((n_code, w_param, l_param))
        return 777

    callback = _make_ll_callback(note_activity=lambda: noted.append(1), call_next=call_next)
    # Negative codes: chain result returned, zero bookkeeping work.
    assert callback(-1, 0x41, 0x1234) == 777
    assert calls == [(-1, 0x41, 0x1234)]
    assert noted == []


def test_positive_code_chain_result_unchanged_and_note_is_o1() -> None:
    noted: list[int] = []
    callback = _make_ll_callback(
        note_activity=lambda: noted.append(1), call_next=lambda n, w, lp: 777
    )
    assert callback(0, 0x41, 0x1234) == 777
    assert noted == [1]

    def exploding_note() -> None:
        raise RuntimeError("bookkeeping failed")

    resilient = _make_ll_callback(note_activity=exploding_note, call_next=lambda n, w, lp: 777)
    # Callback bookkeeping failure never alters the forwarded result.
    assert resilient(0, 0x41, 0x1234) == 777


def test_input_payload_is_never_read_or_retained() -> None:
    api = FakeActivityApi()
    signals: list[ActivitySignal] = []
    source = _source(api, signals)
    source.start()
    try:
        # Mouse move + 'A' key parameters: forwarded untouched; the
        # only retained state is a count plus the resolved window.
        assert api.fire_ll(0, 0x200, 0xAAAA) == 4242
        assert api.fire_ll(0, 0x41, 0xBBBB) == 4242
        assert _wait_for(lambda: any(s.kind == "manual_activity_in_window" for s in signals))
        manual = [s for s in signals if s.kind == "manual_activity_in_window"]
        assert manual and all(s.window_id == WINDOW_ID for s in manual)
        diagnostics = source.diagnostics()
        assert diagnostics["input_events"] == 2
        # Diagnostics carry counters/stages only - no payload fields.
        assert set(diagnostics) == {
            "stage",
            "thread_alive",
            "queue_ready",
            "hooks",
            "input_events",
            "cleanup_failures",
            "callback_failures",
            "lifecycle_error",
        }
        assert "0xaaaa" not in repr(diagnostics).lower()
        assert "0xbbbb" not in repr(diagnostics).lower()
    finally:
        assert source.stop() is True


def test_no_signal_for_negative_codes_through_source() -> None:
    api = FakeActivityApi()
    signals: list[ActivitySignal] = []
    source = _source(api, signals)
    source.start()
    try:
        assert api.fire_ll(-3, 0x41, 0x1) == 4242
        time.sleep(0.1)
        assert source.diagnostics()["input_events"] == 0
        assert not any(s.kind == "manual_activity_in_window" for s in signals)
    finally:
        assert source.stop() is True


# -- N3-B: monitoring scope and identity -----------------------------------


def test_healthy_requires_full_coverage_and_queue_order() -> None:
    api = FakeActivityApi()
    signals: list[ActivitySignal] = []
    source = _source(api, signals)
    assert source.healthy() is False
    source.start()
    try:
        assert source.healthy() is True
        diagnostics = source.diagnostics()
        assert diagnostics["queue_ready"] is True
        assert diagnostics["hooks"] == {
            "mouse": True,
            "keyboard": True,
            "foreground": True,
            "focus": True,
        }
        # Message queue initialization precedes every hook install:
        # startup can never be acknowledged into a queue-less race.
        assert api.order[0] == "queue"
        assert all(entry == "queue" or entry.startswith("install:") for entry in api.order)
    finally:
        assert source.stop() is True
    assert source.healthy() is False


def test_foreground_identity_resolution_and_unknown_is_conservative() -> None:
    api = FakeActivityApi()
    signals: list[ActivitySignal] = []
    focus = FocusCoordinator()
    source = _source(api, signals)
    source.start()
    try:
        api.fire_foreground(FG_HWND)
        api.fire_foreground(999)  # unresolvable HWND -> unknown
        foreground = [s for s in signals if s.kind == "foreground_changed"]
        assert [s.window_id for s in foreground] == [WINDOW_ID, None]
        # Unknown foreground during an active operation is treated
        # conservatively by the focus coordinator (takeover).
        focus._active_operation_window = WINDOW_ID
        focus.note_activity(foreground[-1])
        assert focus.takeover_detected(WINDOW_ID)
    finally:
        assert source.stop() is True


def test_same_window_and_foreground_takeover_still_detected() -> None:
    api = FakeActivityApi()
    focus = FocusCoordinator()
    source = NativeActivitySource.for_testing(
        api, emit_to=focus.note_activity, resolve_window_id=lambda hwnd: WINDOW_ID
    )
    focus._active_operation_window = WINDOW_ID
    source.start()
    try:
        api.fire_ll(0, 0x200, 0)  # input while operation window focused
        assert _wait_for(lambda: focus.takeover_detected(WINDOW_ID))
    finally:
        assert source.stop() is True


# -- N3-C: lifecycle and containment -----------------------------------------


@pytest.mark.parametrize("failing", ["mouse", "keyboard", "foreground", "focus"])
def test_partial_installation_rolls_back_on_owning_thread(failing: str) -> None:
    api = FakeActivityApi()
    api.fail[failing] = "raise"
    signals: list[ActivitySignal] = []
    source = _source(api, signals)
    with pytest.raises(NativeActivityDisabled):
        source.start()
    assert source.healthy() is False
    assert source.diagnostics()["thread_alive"] is False
    installed_before_failure = [
        name
        for name in ("mouse", "keyboard", "foreground", "focus")
        if name != failing and api.install_counts.get(name)
    ]
    # Every hook installed before the failure was unhooked again.
    unhooked = {handle for _kind, handle in api.unhook_calls}
    expected = {api._handles[name] for name in installed_before_failure}
    if failing in ("foreground", "focus") or installed_before_failure:
        assert expected <= unhooked


def test_zero_handle_installation_also_rolls_back() -> None:
    api = FakeActivityApi()
    api.fail["keyboard"] = "zero"
    source = _source(api, [])
    with pytest.raises(NativeActivityDisabled):
        source.start()
    assert ("ll", api._handles["mouse"]) in api.unhook_calls
    assert source.healthy() is False


def test_repeated_start_stop_cycles_without_duplicate_installs() -> None:
    api = FakeActivityApi()
    source = _source(api, [])
    for _cycle in range(2):
        source.start()
        source.start()  # duplicate start is a no-op while healthy
        assert api.install_counts == {
            "mouse": _cycle + 1,
            "keyboard": _cycle + 1,
            "foreground": _cycle + 1,
            "focus": _cycle + 1,
        }
        assert source.healthy() is True
        assert source.stop() is True
        assert source.healthy() is False


def test_stop_timeout_retains_thread_and_refuses_duplicate_start() -> None:
    api = FakeActivityApi()
    api.block_pump.set()  # pump cannot observe the stop request
    source = _source(api, [])
    source.start()
    try:
        assert source.stop(timeout=0.3) is False
        diagnostics = source.diagnostics()
        # Reference retained, health fail-closed, stage bounded.
        assert diagnostics["thread_alive"] is True
        assert diagnostics["stage"] == "stop_timeout"
        assert source.healthy() is False
        with pytest.raises(NativeActivityDisabled):
            source.start()
    finally:
        api.block_pump.clear()
    # Once the pump can exit, a later stop confirms termination.
    assert _wait_for(lambda: source.stop(timeout=1.0))
    assert source.diagnostics()["thread_alive"] is False


# -- N3-B/C: composition separation ------------------------------------------


def test_metadata_optin_never_starts_activity_monitoring(tmp_path: object) -> None:
    from test_phase3_controlled_native import _harness, _setup_to_activation, _start

    h = _harness(tmp_path)  # type: ignore[arg-type]
    _setup_to_activation(h, None, None)
    comp = _start(h)
    try:
        activity = h["activity"]
        assert activity.start_calls == 0
        out = comp.bridge.set_privacy({"optedIn": True, "mode": "metadata_only", "paused": False})
        assert out["status"] == "ready", out
        # Metadata opt-in started observation only: no hook source.
        assert activity.start_calls == 0
        assert activity.monitoring is False
        # Operation-scoped establishment is explicit and healthy.
        assert comp.ensure_activity_monitoring() is True
        assert activity.start_calls == 1 and activity.monitoring is True
        comp.release_activity_monitoring()
        assert activity.stop_calls == 1 and activity.monitoring is False
        # Privacy pause stops monitoring again.
        assert comp.ensure_activity_monitoring() is True
        out = comp.bridge.set_privacy({"optedIn": True, "mode": "metadata_only", "paused": True})
        assert out["status"] == "ready", out
        assert activity.monitoring is False
        # Revocation fails the gate closed.
        comp.revoke("test")
        assert comp.ensure_activity_monitoring() is False
    finally:
        assert comp.shutdown() is True


def test_executor_releases_monitoring_on_denial(tmp_path: object) -> None:
    from test_phase3_cp5_interaction import _World

    world = _World(tmp_path)  # type: ignore[arg-type]
    try:
        task_id, step_id = world.plan_task()
        binding_id = world.executor.issue_binding(task_id, step_id)
        released: list[int] = []
        world.executor.takeover_monitor_release = lambda: released.append(1)
        world.executor.takeover_monitor_available = False
        from aether.core.apps.ui_executor import UiDenied

        with pytest.raises(UiDenied):
            world.executor.execute(task_id, step_id, binding_id=binding_id)
        # Monitoring released even on the denial path; the denied
        # operation dispatched nothing and is never replayed.
        assert released == [1]
        assert world.fixture.state.count == 0
    finally:
        world.close()
