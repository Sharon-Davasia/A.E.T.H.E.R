"""Regression tests for deterministic evidence acquisition in the benign preflight."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any, cast

import pytest


def _load_preflight() -> ModuleType:
    tool = Path(__file__).resolve().parents[2] / "tools" / "windows_recovery_preflight.py"
    spec = importlib.util.spec_from_file_location("windows_recovery_preflight_under_test", tool)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


preflight = _load_preflight()
wd = preflight.wd


class _Handle:
    def __init__(self, info: Any, *, exited: bool | None = False) -> None:
        self._info = info
        self._exited = exited
        self.closed = False

    @property
    def pid(self) -> int:
        return cast(int, self._info.pid)

    def describe(self):  # type: ignore[no-untyped-def]
        return self._info

    def has_exited(self) -> bool | None:
        return self._exited

    def terminate(self) -> bool:
        return False

    def wait_confirmed(self, timeout_seconds: float) -> bool | None:
        del timeout_seconds
        return self._exited

    def close(self) -> None:
        self.closed = True


class _DescribeUnavailableAfterExitHandle(_Handle):
    def __init__(self, info: Any, *, wait_result: bool | None) -> None:
        super().__init__(info)
        self.wait_result = wait_result
        self.describe_calls = 0
        self.wait_calls = 0

    def describe(self):  # type: ignore[no-untyped-def]
        self.describe_calls += 1
        if self._exited is True:
            raise OSError("process image is unavailable after exit")
        return self._info

    def wait_confirmed(self, timeout_seconds: float) -> bool | None:
        del timeout_seconds
        self.wait_calls += 1
        if self.wait_result is True:
            self._exited = True
        return self.wait_result


class _Provider:
    def __init__(self, handle: _Handle | None) -> None:
        self.handle = handle
        self.opened: list[int] = []

    def open(self, pid: int) -> _Handle | None:
        self.opened.append(pid)
        if self.handle is None or self.handle.pid != pid:
            return None
        return self.handle


class _Process:
    def __init__(self, pid: int = 500) -> None:
        self.pid = pid
        self.returncode: int | None = None
        self.kill_calls = 0

    def poll(self) -> int | None:
        return self.returncode

    def kill(self) -> None:
        self.kill_calls += 1
        self.returncode = -9


class _DiagnosticProcess:
    returncode = 23

    def communicate(self, timeout: float) -> tuple[str, str]:
        del timeout
        return '{"outcome":"fired_unconfirmed"}\n', "identity query failed"


def _pid_payload(
    *,
    pid: int = 101,
    role: str = "root",
    parent_pid: int = 500,
    image_path: str | None = None,
    creation_token: str = "10001",
) -> dict[str, Any]:
    return {
        "pid": pid,
        "role": role,
        "parent_pid": parent_pid,
        "image_path": image_path or sys.executable,
        "creation_token": creation_token,
        "ready_seen": True,
    }


def test_retained_exit_succeeds_when_image_query_fails_after_confirmed_exit() -> None:
    info = wd.ProcessInfo(101, sys.executable, "10001")
    handle = _DescribeUnavailableAfterExitHandle(info, wait_result=True)
    retained = preflight.VerifiedSupervisor(pid=info.pid, info=info, handle=handle)
    failures: list[str] = []

    assert preflight._check_retained_exit(
        "retained handle confirms exit",
        retained,
        expected_exited=True,
        failures=failures,
    )
    assert handle.wait_calls == 1
    assert handle.describe_calls == 0
    assert failures == []


@pytest.mark.parametrize("wait_result", [False, None])
def test_retained_exit_rejects_unconfirmed_wait_result(
    wait_result: bool | None,
) -> None:
    info = wd.ProcessInfo(101, sys.executable, "10001")
    handle = _DescribeUnavailableAfterExitHandle(info, wait_result=wait_result)
    retained = preflight.VerifiedSupervisor(pid=info.pid, info=info, handle=handle)
    failures: list[str] = []

    assert not preflight._check_retained_exit(
        "retained handle exit is unconfirmed",
        retained,
        expected_exited=True,
        failures=failures,
    )
    assert handle.wait_calls == 1
    assert handle.describe_calls == 0
    assert failures == ["retained handle exit is unconfirmed"]


def _fake_clock(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[list[float], list[float]]:
    now = [0.0]
    sleeps: list[float] = []

    def monotonic() -> float:
        return now[0]

    def sleep(duration: float) -> None:
        sleeps.append(duration)
        now[0] += duration

    monkeypatch.setattr(preflight.time, "monotonic", monotonic)
    monkeypatch.setattr(preflight.time, "sleep", sleep)
    return now, sleeps


def test_windows_virtual_environment_selects_base_interpreter() -> None:
    selected = preflight._select_direct_interpreter(
        executable=r"C:\aether-venv\Scripts\python.exe",
        base_executable=r"C:\Python312\python.exe",
        prefix=r"C:\aether-venv",
        base_prefix=r"C:\Python312",
        platform_name="win32",
    )

    assert selected == r"C:\Python312\python.exe"


@pytest.mark.parametrize(
    "base_executable",
    [None, r"C:\aether-venv\Scripts\python.exe"],
)
def test_windows_virtual_environment_redirector_is_rejected(
    base_executable: str | None,
) -> None:
    with pytest.raises(ValueError, match="redirector"):
        preflight._select_direct_interpreter(
            executable=r"C:\aether-venv\Scripts\python.exe",
            base_executable=base_executable,
            prefix=r"C:\aether-venv",
            base_prefix=r"C:\Python312",
            platform_name="win32",
        )


def test_start_cli_uses_selected_direct_interpreter_for_supervisor_and_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    expected = r"C:\Python312\python.exe"
    captured: dict[str, Any] = {}

    class _CapturedPopen(_Process):
        def __init__(self, argv: list[str], **kwargs: Any) -> None:
            super().__init__(700)
            captured["argv"] = argv
            captured["kwargs"] = kwargs

    monkeypatch.setattr(preflight, "_direct_supervisor_interpreter", lambda: expected)
    monkeypatch.setattr(preflight.subprocess, "Popen", _CapturedPopen)

    run = preflight._start_cli(
        tmp_path,
        mode="tree",
        deadline_seconds=10,
        run_name="direct-python",
    )

    argv = captured["argv"]
    separator = argv.index("--")
    python_option = argv.index("--python-executable")
    assert run.interpreter_path == expected
    assert argv[0] == expected
    assert argv[separator + 1] == expected
    assert argv[python_option + 1] == expected
    assert captured["kwargs"]["close_fds"] is True


def test_supervisor_handle_rejects_virtual_environment_redirector_image() -> None:
    selected = r"C:\Python312\python.exe"
    redirector = wd.ProcessInfo(
        pid=500,
        image_path=r"C:\aether-venv\Scripts\python.exe",
        creation_token="supervisor-instance",
    )
    handle = _Handle(redirector)
    run = preflight.CliRun(
        "redirector-supervisor",
        _Process(500),
        {},
        interpreter_path=selected,
    )

    verified, reason = preflight._verify_supervisor_identity(run, _Provider(handle))

    assert verified is None
    assert reason is not None and "virtual-environment redirector" in reason
    assert handle.closed


def test_failure_diagnostic_preserves_exit_code_report_and_stderr() -> None:
    run = preflight.CliRun("supervisor-failure", _DiagnosticProcess(), {})

    execution = preflight._finish_cli(run, 1.0)
    details = preflight._execution_diagnostic(execution)

    assert execution.returncode == 23
    assert execution.report == {"outcome": "fired_unconfirmed"}
    assert "exit_code=23" in details
    assert '"outcome": "fired_unconfirmed"' in details
    assert "identity query failed" in details


def test_arming_marker_does_not_substitute_for_pid_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    armed = tmp_path / "supervisor.armed"
    pid_file = tmp_path / "root-pid.json"
    armed.write_text("armed\n", encoding="utf-8")
    now, sleeps = _fake_clock(monkeypatch)

    record, reason = preflight._wait_for_pid_record(pid_file, 0.1)

    assert armed.is_file()
    assert record is None
    assert reason is not None and "bounded PID readiness timeout" in reason
    assert now[0] == pytest.approx(0.1)
    assert sleeps


def test_partial_pid_record_waits_for_delayed_atomic_publication(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pid_file = tmp_path / "root-pid.json"
    pid_file.write_text('{"pid": 101, "role":', encoding="utf-8")
    expected = _pid_payload()
    writes = 0
    _fake_clock(monkeypatch)
    real_atomic_write_json = preflight.target.atomic_write_json

    def publish_after_partial_read(path: Path, payload: dict[str, Any]) -> None:
        nonlocal writes
        writes += 1
        real_atomic_write_json(path, payload)

    def delayed_sleep(duration: float) -> None:
        del duration
        publish_after_partial_read(pid_file, expected)

    monkeypatch.setattr(preflight.time, "sleep", delayed_sleep)

    record, reason = preflight._wait_for_pid_record(pid_file, 0.2)

    assert reason is None
    assert record is not None
    assert record.pid == expected["pid"]
    assert record.creation_token == expected["creation_token"]
    assert writes == 1
    assert json.loads(pid_file.read_text(encoding="utf-8")) == expected


def test_record_requires_complete_instance_identity(tmp_path: Path) -> None:
    pid_file = tmp_path / "root-pid.json"
    payload = _pid_payload()
    payload.pop("creation_token")
    pid_file.write_text(json.dumps(payload), encoding="utf-8")

    record, reason = preflight._read_pid_record(pid_file)

    assert record is None
    assert reason == "PID record has missing or invalid identity fields"

    payload = _pid_payload()
    payload["role"] = ["root"]
    pid_file.write_text(json.dumps(payload), encoding="utf-8")
    malformed_record, malformed_reason = preflight._read_pid_record(pid_file)
    assert malformed_record is None
    assert malformed_reason == "PID record has missing or invalid identity fields"


def test_target_publishes_identity_only_after_valid_arming_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ready = tmp_path / "supervisor.armed"
    pid_file = tmp_path / "root-pid.json"
    info = wd.ProcessInfo(101, sys.executable, "10001")
    monkeypatch.setattr(preflight.target, "_own_process_info", lambda: info)

    assert not preflight.target.publish_pid_record(
        pid_file, role="root", ready_marker=ready, parent_pid=500
    )
    assert not pid_file.exists()

    ready.write_text("incomplete", encoding="utf-8")
    assert not preflight.target.publish_pid_record(
        pid_file, role="root", ready_marker=ready, parent_pid=500
    )
    ready.write_text("armed\n", encoding="utf-8")
    assert preflight.target.publish_pid_record(
        pid_file, role="root", ready_marker=ready, parent_pid=500
    )

    record, reason = preflight._read_pid_record(pid_file)
    assert reason is None
    assert record is not None
    assert record.pid == 101
    assert record.parent_pid == 500
    assert record.creation_token == "10001"


def test_target_waits_for_complete_handshake_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    marker = tmp_path / "handle-ack"
    marker.write_text('{"ready":', encoding="utf-8")
    _fake_clock(monkeypatch)

    def publish_complete_marker(duration: float) -> None:
        del duration
        preflight.target.atomic_write_json(marker, {"ready": True})

    monkeypatch.setattr(preflight.target.time, "sleep", publish_complete_marker)

    assert preflight.target._wait_for_marker(marker, 0.1)


def test_pid_reuse_between_publication_and_open_is_rejected() -> None:
    record = preflight.PidRecord(
        pid=101,
        role="root",
        parent_pid=500,
        image_path=sys.executable,
        creation_token="published-instance",
        ready_seen=True,
    )
    actual = wd.ProcessInfo(
        pid=101,
        image_path=sys.executable,
        creation_token="different-instance-with-same-pid",
    )
    handle = _Handle(actual)

    verified, reason = preflight._verify_process_record(
        _Provider(handle),
        record,
        role="root",
        parent_pid=500,
        expected_image_path=sys.executable,
    )

    assert verified is None
    assert reason == "retained handle does not match the published process instance"
    assert handle.closed


def test_root_exit_before_handle_acquisition_never_permits_root_exit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = {
        name: tmp_path / name
        for name in (
            "armed",
            "disarm",
            "root_pid",
            "root_handle_ack",
            "root_exit_permit",
            "child_pid",
            "child_handle_ack",
        )
    }
    paths["root_pid"].write_text(json.dumps(_pid_payload()), encoding="utf-8")
    process = _Process()
    run = preflight.CliRun("root-exits-test", process, paths, interpreter_path=sys.executable)
    exited_handle = _Handle(wd.ProcessInfo(101, sys.executable, "10001"), exited=True)
    monkeypatch.setattr(preflight, "_start_cli", lambda *args, **kwargs: run)
    monkeypatch.setattr(preflight, "_await_armed", lambda *args, **kwargs: True)

    failures: list[str] = []
    retained: list[Any] = []
    preflight._run_root_exits_scenario(
        failures,
        tmp_path,
        _Provider(exited_handle),
        _Process(900),  # unused control-process stub
        retained,
    )

    assert any("root instance identity and live handle verified" in item for item in failures)
    assert exited_handle.closed
    assert not paths["root_handle_ack"].exists()
    assert not paths["root_exit_permit"].exists()
    assert retained == []


def test_missing_root_identity_invalidates_crash_and_never_kills_supervisor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = {
        name: tmp_path / name
        for name in (
            "armed",
            "disarm",
            "root_pid",
            "root_handle_ack",
            "root_exit_permit",
            "child_pid",
            "child_handle_ack",
        )
    }
    process = _Process()
    run = preflight.CliRun("crash-test", process, paths)
    monkeypatch.setattr(preflight, "_start_cli", lambda *args, **kwargs: run)
    monkeypatch.setattr(preflight, "_await_armed", lambda *args, **kwargs: True)
    monkeypatch.setattr(
        preflight,
        "_acquire_verified_process",
        lambda *args, **kwargs: None,
    )

    failures: list[str] = []
    preflight._run_kill_on_close_scenario(
        failures,
        tmp_path,
        _Provider(None),
        _Process(900),  # unused control-process stub
        [],
    )

    assert process.kill_calls == 0
    assert any("crash test gated" in item for item in failures)
    assert not paths["root_handle_ack"].exists()


def test_crash_prerequisites_reject_missing_or_wrong_root_identity() -> None:
    child_record = preflight.PidRecord(
        pid=102,
        role="child",
        parent_pid=101,
        image_path=sys.executable,
        creation_token="10002",
        ready_seen=True,
    )
    child_info = wd.ProcessInfo(102, sys.executable, "10002")
    child = preflight.VerifiedProcess(child_record, child_info, _Handle(child_info))

    missing_ok, missing_reason = preflight._crash_prerequisites(None, child, 500)
    assert not missing_ok
    assert missing_reason == "root identity/retained handle was not acquired"

    wrong_root_record = preflight.PidRecord(
        pid=101,
        role="root",
        parent_pid=501,  # an intermediary, not the actual supervisor
        image_path=sys.executable,
        creation_token="10001",
        ready_seen=True,
    )
    root_info = wd.ProcessInfo(101, sys.executable, "10001")
    wrong_root = preflight.VerifiedProcess(wrong_root_record, root_info, _Handle(root_info))
    wrong_parent_ok, wrong_parent_reason = preflight._crash_prerequisites(wrong_root, child, 500)
    assert not wrong_parent_ok
    assert wrong_parent_reason == "recorded root is not the direct supervisor child"


def test_bounded_readiness_timeout_does_not_wait_past_deadline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    now, sleeps = _fake_clock(monkeypatch)

    record, reason = preflight._wait_for_pid_record(tmp_path / "missing.json", 0.07)

    assert record is None
    assert reason is not None and "bounded PID readiness timeout" in reason
    assert now[0] == pytest.approx(0.07)
    assert sum(sleeps) <= 0.07 + 1e-12
    assert len(sleeps) <= 4
