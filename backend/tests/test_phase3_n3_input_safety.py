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
        self.fail_unhook: set[int] = set()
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
        return handle not in self.fail_unhook

    def set_low_level_hook(self, hook_id: int, callback: object) -> int:
        name = "mouse" if hook_id == WH_MOUSE_LL else "keyboard"
        assert hook_id in (WH_MOUSE_LL, WH_KEYBOARD_LL)
        self.ll_callback = callback
        return self._install(name)

    def unhook_low_level_hook(self, handle: int) -> bool:
        self.unhook_calls.append(("ll", handle))
        return handle not in self.fail_unhook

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
            "consumer_alive",
            "queue_ready",
            "pump_heartbeat_age_ms",
            "hooks",
            "generation",
            "input_events",
            "pending_events",
            "consumer_busy_ms",
            "dropped_events",
            "overflowed",
            "consumer_failures",
            "cleanup_failures",
            "callback_failures",
            "lifecycle_error",
            "healthy",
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
        assert _wait_for(lambda: len([s for s in signals if s.kind == "foreground_changed"]) == 2)
        foreground = [s for s in signals if s.kind == "foreground_changed"]
        assert [s.window_id for s in foreground] == [WINDOW_ID, None]
        # Unknown foreground during an active operation is treated
        # conservatively by the focus coordinator (takeover).
        focus._active_operation_window = WINDOW_ID
        focus.set_expected_activity_generation(source.monitoring_generation)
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
    # The monitoring cycle's generation must be bound before its
    # signals are evidence for an operation (unbound = rejected).
    focus.set_expected_activity_generation(source.monitoring_generation)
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


# -- N3-R1/R2: consumer isolation, overflow, failure -------------------------


def test_hook_thread_never_waits_on_authority_resolution() -> None:
    api = FakeActivityApi()
    release_resolver = threading.Event()
    signals: list[ActivitySignal] = []

    def blocking_resolver(hwnd: int) -> str | None:
        release_resolver.wait(timeout=5)
        return WINDOW_ID if hwnd == FG_HWND else None

    source = NativeActivitySource.for_testing(
        api, emit_to=signals.append, resolve_window_id=blocking_resolver
    )
    source.start()
    try:
        api.fire_foreground(FG_HWND)  # consumer now blocks in resolution
        started = time.monotonic()
        # The hook thread still forwards input immediately while the
        # consumer is stuck: callbacks and pump never wait on it.
        assert api.fire_ll(0, 0x200, 0) == 4242
        assert time.monotonic() - started < 1.0
        assert source.diagnostics()["input_events"] == 1
    finally:
        release_resolver.set()
        assert source.stop() is True


def test_consumer_failure_is_bounded_and_fails_health() -> None:
    api = FakeActivityApi()

    def exploding_emit(_signal: ActivitySignal) -> None:
        raise RuntimeError("consumer sink failed")

    source = NativeActivitySource.for_testing(
        api, emit_to=exploding_emit, resolve_window_id=lambda hwnd: WINDOW_ID
    )
    source.start()
    try:
        for _ in range(10):
            api.fire_foreground(FG_HWND)
        assert _wait_for(lambda: source.diagnostics()["consumer_failures"] >= 8)
        assert source.healthy() is False
    finally:
        source.stop()


def test_queue_overflow_is_latched_and_fails_health() -> None:
    api = FakeActivityApi()
    release_resolver = threading.Event()

    def blocking_resolver(hwnd: int) -> str | None:
        release_resolver.wait(timeout=5)
        return WINDOW_ID

    source = NativeActivitySource.for_testing(
        api, emit_to=lambda s: None, resolve_window_id=blocking_resolver
    )
    source.start()
    try:
        api.fire_foreground(FG_HWND)  # occupy the consumer
        for _ in range(300):
            api.fire_foreground(FG_HWND)
        diagnostics = source.diagnostics()
        assert diagnostics["overflowed"] is True
        assert diagnostics["dropped_events"] > 0
        assert source.healthy() is False
    finally:
        release_resolver.set()
        source.stop()


def test_single_pending_event_fails_health_without_overflow() -> None:
    api = FakeActivityApi()
    release_resolver = threading.Event()

    def blocking_resolver(hwnd: int) -> str | None:
        release_resolver.wait(timeout=5)
        return WINDOW_ID

    source = NativeActivitySource.for_testing(
        api, emit_to=lambda s: None, resolve_window_id=blocking_resolver
    )
    source.start()
    try:
        assert source.healthy() is True
        api.fire_foreground(FG_HWND)  # ONE pending event, no overflow
        assert _wait_for(lambda: source.diagnostics()["pending_events"] >= 1)
        diagnostics = source.diagnostics()
        assert diagnostics["overflowed"] is False
        # Unacknowledged takeover evidence is not clean authority.
        assert source.healthy() is False
        release_resolver.set()
        assert _wait_for(lambda: source.healthy())
    finally:
        release_resolver.set()
        assert source.stop() is True


def test_transient_monitoring_loss_stays_latched_for_operation(tmp_path: object) -> None:
    from types import SimpleNamespace as _NS

    from test_phase3_controlled_native import _harness, _setup_to_activation, _start

    h = _harness(tmp_path)  # type: ignore[arg-type]
    _setup_to_activation(h, None, None)
    comp = _start(h)
    real_activity = comp.activity_source
    state = {"healthy": False, "monitoring": False}

    def _start() -> None:
        state["healthy"] = True
        state["monitoring"] = True

    def _stop() -> bool:
        state["healthy"] = False
        state["monitoring"] = False
        return True

    stub = _NS(
        start=_start,
        stop=_stop,
        healthy=lambda: state["healthy"],
        diagnostics=lambda: {
            "hooks": {"mouse": False, "keyboard": False, "foreground": False, "focus": False},
            "thread_alive": False,
            "consumer_alive": False,
        },
        monitoring_generation=1,
    )
    try:
        out = comp.bridge.set_privacy({"optedIn": True, "mode": "metadata_only", "paused": False})
        assert out["status"] == "ready", out
        comp.activity_source = stub  # type: ignore[assignment]
        assert comp.ensure_activity_monitoring() is True
        state["healthy"] = False  # transient loss mid-operation
        assert comp.ensure_activity_monitoring() is False
        state["healthy"] = True  # apparent recovery
        # Recovery does NOT restore authority for this operation.
        assert comp.ensure_activity_monitoring() is False
        assert comp.activity_diagnostics()["monitoring_lost"] is True
        comp.release_activity_monitoring()
        # A NEW operation may establish fresh monitoring.
        assert comp.ensure_activity_monitoring() is True
        comp.release_activity_monitoring()
    finally:
        comp.activity_source = real_activity
        assert comp.shutdown() is True


# -- N3-R5: cleanup accounting ------------------------------------------------


def test_failed_unhook_retains_handle_and_refuses_restart() -> None:
    api = FakeActivityApi()
    api.fail_unhook.add(api._handles["mouse"])
    source = _source(api, [])
    source.start()
    assert source.stop() is False  # cleanup unconfirmed, propagated
    diagnostics = source.diagnostics()
    assert diagnostics["hooks"]["mouse"] is True  # handle retained
    assert diagnostics["cleanup_failures"] >= 1
    assert diagnostics["stage"] == "cleanup_unresolved"
    with pytest.raises(NativeActivityDisabled):
        source.start()


# -- N3-R3/R4: generation, unknown identity, lifecycle --------------------------


def test_unknown_manual_activity_during_active_operation_is_takeover() -> None:
    from datetime import UTC, datetime

    focus = FocusCoordinator()
    locks = focus.acquire_operation(window_id=WINDOW_ID, owner_task="t1", owner_session="s1")
    assert locks is not None
    focus.note_activity(
        ActivitySignal(
            kind="manual_activity_in_window",
            window_id=None,
            at=datetime.now(UTC),
        )
    )
    assert focus.takeover_detected(WINDOW_ID)
    for handle in locks:
        focus.release(handle)
    # Release paths cleared the active-operation marker.
    assert focus.active_operation_window is None


def test_stale_generation_signals_are_ignored() -> None:
    from datetime import UTC, datetime

    focus = FocusCoordinator()
    focus.set_expected_activity_generation(2)
    locks = focus.acquire_operation(window_id=WINDOW_ID, owner_task="t1", owner_session="s1")
    assert locks is not None
    focus.note_activity(
        ActivitySignal(
            kind="manual_activity_in_window",
            window_id=WINDOW_ID,
            at=datetime.now(UTC),
            generation=1,  # previous operation's monitoring cycle
        )
    )
    assert focus.takeover_detected(WINDOW_ID) is False
    focus.note_activity(
        ActivitySignal(
            kind="manual_activity_in_window",
            window_id=WINDOW_ID,
            at=datetime.now(UTC),
            generation=2,
        )
    )
    assert focus.takeover_detected(WINDOW_ID) is True
    focus.release_task("t1")
    assert focus.active_operation_window is None


def test_monitoring_loss_before_dispatch_dispatches_nothing(tmp_path: object) -> None:
    from test_phase3_cp5_interaction import _World

    world = _World(tmp_path)  # type: ignore[arg-type]
    try:
        task_id, step_id = world.plan_task()
        binding_id = world.executor.issue_binding(task_id, step_id)
        checks = {"count": 0}

        def available() -> bool:
            checks["count"] += 1
            return checks["count"] <= 2  # lost at the pre-dispatch recheck

        world.executor.takeover_monitor_available = available
        outcome = world.executor.execute(task_id, step_id, binding_id=binding_id)
        assert outcome.status != "SUCCEEDED"
        assert world.fixture.state.count == 0
    finally:
        world.close()


def test_takeover_during_final_verification_is_uncertain_not_success(
    tmp_path: object,
) -> None:
    from test_phase3_cp5_interaction import _World

    world = _World(tmp_path)  # type: ignore[arg-type]
    try:
        task_id, step_id = world.plan_task()
        binding_id = world.executor.issue_binding(task_id, step_id)
        checks = {"count": 0}

        def available() -> bool:
            checks["count"] += 1
            return checks["count"] <= 3  # lost only at the final recheck

        world.executor.takeover_monitor_available = available
        outcome = world.executor.execute(task_id, step_id, binding_id=binding_id)
        # The effect may have been dispatched, so the outcome is
        # preserved as uncertain - never a successful receipt, and
        # the consumed binding makes any replay impossible.
        assert outcome.status == "UNVERIFIED"
        assert world.fixture.state.count == 1
        from aether.core.apps.ui_executor import UiDenied

        with pytest.raises(UiDenied):
            world.executor.execute(task_id, step_id, binding_id=binding_id)
        assert world.fixture.state.count == 1
    finally:
        world.close()


def test_activity_before_final_precheck_blocks_dispatch(tmp_path: object) -> None:
    from datetime import UTC, datetime

    from test_phase3_cp5_interaction import _World

    from aether.core.apps.focus import ActivitySignal as _Signal
    from aether.core.apps.ui_executor import UiDenied

    world = _World(tmp_path)  # type: ignore[arg-type]
    try:
        task_id, step_id = world.plan_task()
        binding_id = world.executor.issue_binding(task_id, step_id)
        # Intervening user activity after monitoring started but
        # before the operation's precheck: takeover is already
        # recorded, so dispatch is denied with zero effect.
        world.focus.note_activity(
            _Signal(
                kind="manual_activity_in_window",
                window_id=world.window_id,
                at=datetime.now(UTC),
            )
        )
        world.focus.on_takeover(world.window_id)
        with pytest.raises(UiDenied):
            world.executor.execute(task_id, step_id, binding_id=binding_id)
        assert world.fixture.state.count == 0
    finally:
        world.close()


# -- N3-R5/R6: composition propagation and diagnostics --------------------------


def test_revocation_racing_monitor_startup_installs_nothing(tmp_path: object) -> None:
    from types import SimpleNamespace as _NS

    from test_phase3_controlled_native import _harness, _setup_to_activation, _start

    h = _harness(tmp_path)  # type: ignore[arg-type]
    _setup_to_activation(h, None, None)
    comp = _start(h)
    real_activity = comp.activity_source
    stub = _NS(monitoring=False)

    def _stub_start() -> None:
        # Revocation lands while startup is in progress.
        comp.revoke("race-test")
        stub.monitoring = True

    def _stub_stop() -> bool:
        stub.monitoring = False
        return True

    stub.start = _stub_start
    stub.stop = _stub_stop
    stub.healthy = lambda: stub.monitoring
    stub.diagnostics = lambda: {
        "hooks": {"mouse": False, "keyboard": False, "foreground": False, "focus": False},
        "thread_alive": False,
        "consumer_alive": False,
    }
    try:
        out = comp.bridge.set_privacy({"optedIn": True, "mode": "metadata_only", "paused": False})
        assert out["status"] == "ready", out
        comp.activity_source = stub  # type: ignore[assignment]
        assert comp.ensure_activity_monitoring() is False
        # Nothing remains installed under revoked authority.
        assert stub.monitoring is False
        assert comp.ensure_activity_monitoring() is False
    finally:
        comp.activity_source = real_activity
        comp.shutdown()


def test_failed_release_propagates_and_blocks_new_monitoring(tmp_path: object) -> None:
    from types import SimpleNamespace as _NS

    from test_phase3_controlled_native import _harness, _setup_to_activation, _start

    h = _harness(tmp_path)  # type: ignore[arg-type]
    _setup_to_activation(h, None, None)
    comp = _start(h)
    real_activity = comp.activity_source
    stub = _NS(
        start=lambda: None,
        healthy=lambda: True,
        stop=lambda: False,  # cleanup cannot be confirmed
        diagnostics=lambda: {
            "hooks": {"mouse": False, "keyboard": False, "foreground": False, "focus": False},
            "thread_alive": False,
            "consumer_alive": False,
        },
    )
    try:
        out = comp.bridge.set_privacy({"optedIn": True, "mode": "metadata_only", "paused": False})
        assert out["status"] == "ready", out
        comp.activity_source = stub  # type: ignore[assignment]
        assert comp.ensure_activity_monitoring() is True
        assert comp.release_activity_monitoring() is False
        assert comp.activity_diagnostics()["cleanup_unresolved"] is True
        # No new monitoring instance while cleanup is unresolved.
        assert comp.ensure_activity_monitoring() is False
        lifecycle = comp.bridge.get_lifecycle({})
        assert lifecycle["activityMonitoring"]["cleanup_unresolved"] is True
    finally:
        comp.activity_source = real_activity
        comp._activity_cleanup_unresolved = False
        assert comp.shutdown() is True


def test_owner_diagnostic_tool_reports_cleanup(tmp_path: object, capsys: object) -> None:
    import importlib.util
    import json
    from pathlib import Path

    evidence = Path(str(tmp_path)) / "aether-diagnostics"
    evidence.mkdir()
    record = {
        "candidate_commit": "c" * 40,
        "campaign_id": "campaign:test",
        "session_id": "session:test",
        "monitoring_generation": 3,
        "published_at": "2999-01-01T00:00:00+00:00",
        "stage": "idle",
        "hooks": {"mouse": False, "keyboard": False, "foreground": False, "focus": False},
        "thread_alive": False,
        "consumer_alive": False,
        "cleanup_unresolved": False,
        "cleanup_failures": 0,
        "dropped_events": 0,
        "overflowed": False,
        "healthy": False,
        "monitoring_operation_active": False,
        "pump_heartbeat_age_ms": None,
        "lifecycle_error": None,
    }
    (evidence / "activity-diagnostics.json").write_text(json.dumps(record), encoding="utf-8")
    tool_path = Path(__file__).resolve().parents[2] / "tools" / "windows_input_safety_diagnostic.py"
    spec = importlib.util.spec_from_file_location("input_safety_diagnostic", tool_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    # Historical cleanup record: valid cleanup evidence.
    assert module.main(["diagnostic", str(evidence)]) == 0
    out = capsys.readouterr().out  # type: ignore[attr-defined]
    assert "HISTORICAL CLEANUP RECORD" in out
    # Expectations bind the record to the exact candidate/session.
    assert module.main(["diagnostic", str(evidence), "--expect-commit", "c" * 40]) == 0
    assert module.main(["diagnostic", str(evidence), "--expect-session", "other"]) == 1
    assert module.main(["diagnostic", str(evidence), "--expect-generation", "9"]) == 1
    # Stage A established when no low-level monitoring is installed.
    assert module.main(["diagnostic", str(evidence), "--stage-a"]) == 0
    # Empty / missing-field / unresolved evidence is never success.
    (evidence / "activity-diagnostics.json").write_text("{}", encoding="utf-8")
    assert module.main(["diagnostic", str(evidence)]) == 1
    broken = dict(record)
    broken["cleanup_unresolved"] = True
    broken["published_at"] = "2000-01-01T00:00:00+00:00"
    (evidence / "activity-diagnostics.json").write_text(json.dumps(broken), encoding="utf-8")
    assert module.main(["diagnostic", str(evidence)]) == 1
    # Missing file is NOT ESTABLISHED, never invented.
    assert module.main(["diagnostic", str(Path(str(tmp_path)) / "empty")]) == 1


def test_activity_diagnostics_destination_substitution_rejected(tmp_path: object) -> None:
    import os
    from pathlib import Path

    from test_phase3_controlled_native import _harness, _setup_to_activation, _start

    h = _harness(tmp_path)  # type: ignore[arg-type]
    _setup_to_activation(h, None, None)
    comp = _start(h)
    try:
        target = Path(str(comp.activity_diagnostics_file))
        assert target.name == "activity-diagnostics.json"
        assert target.parent.name == "aether-diagnostics"
        assert target.is_file()
        record = __import__("json").loads(target.read_text(encoding="utf-8"))
        # Published evidence is bound to candidate/session/generation.
        assert record["session_id"]
        assert record["published_at"]
        assert "monitoring_generation" in record
        # Substituted directory (symlink swap) is rejected and the
        # failure is recorded, never mistaken for publication.
        evidence_dir = target.parent
        moved = evidence_dir.with_name("aether-diagnostics-original")
        evidence_dir.rename(moved)
        elsewhere = Path(str(tmp_path)) / "elsewhere"
        elsewhere.mkdir()
        os.symlink(elsewhere, evidence_dir, target_is_directory=True)
        comp._publish_activity_diagnostics()
        assert comp._diagnostics_publication_ok is False
        assert not (elsewhere / "activity-diagnostics.json").exists()
        assert comp.activity_diagnostics()["diagnostics_publication"] == "failed"
    finally:
        assert comp.shutdown() is True


def test_integrated_routing_does_not_discard_preownership_activity(
    tmp_path: object,
) -> None:
    """C1 regression through the ACTUAL composition routing +
    executor: activity injected after monitoring starts but before
    lock ownership exists must reach the precheck and deny dispatch
    with zero effect (the previous route discarded it)."""
    from test_phase3_controlled_native import _harness, _setup_to_activation, _start

    h = _harness(tmp_path)  # type: ignore[arg-type]
    _setup_to_activation(h, None, None)
    comp = _start(h)
    try:
        out = comp.bridge.set_privacy({"optedIn": True, "mode": "metadata_only", "paused": False})
        assert out["status"] == "ready", out
        assert comp.focus is not None and comp.authority is not None
        # Any window identity works for the routing assertion: the
        # production route forwards to the coordinator, which marks
        # the signalled window as taken over.
        window_id = comp.fixture_window_id or "window:fixture"
        # Monitoring established as the executor's gate will do;
        # activity now arrives BEFORE any operation ownership/locks.
        assert comp.ensure_activity_monitoring() is True
        assert comp.focus.active_operation_window is None
        h["activity"].manual_activity(window_id)
        # The production route must have recorded the takeover.
        assert comp.focus.takeover_detected(window_id)
        comp.release_activity_monitoring()
    finally:
        assert comp.shutdown() is True
