"""Benign, handshake-driven Windows preflight for the Stage A supervisor.

The live checks use only bounded Python sleepers and the documented
``supervise ... -- <runtime command>`` CLI. PID records are atomically
published; the synthetic root/child wait for retained-handle
acknowledgements before proceeding. This script never launches AETHER,
installs hooks, creates authorization artifacts, or opens an AETHER DB.

Run on Windows: ``python tools/windows_recovery_preflight.py``
Cross-platform selftest: ``python tools/windows_recovery_preflight.py --selftest``
"""

from __future__ import annotations

import json
import math
import ntpath
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Protocol

sys.path.insert(0, str(Path(__file__).resolve().parent))

import windows_input_safety_watchdog as wd
import windows_recovery_preflight_target as target

READINESS_POLL_SECONDS = 0.02
READINESS_TIMEOUT_SECONDS = 12.0
MAX_LIVE_WAIT_SECONDS = 60.0
DIAGNOSTIC_LIMIT = 2400


def _normalize_windows_path(value: str) -> str:
    return ntpath.normcase(ntpath.normpath(value)).casefold()


def _select_direct_interpreter(
    *,
    executable: str,
    base_executable: str | None,
    prefix: str,
    base_prefix: str,
    platform_name: str,
) -> str:
    """Select a direct Python executable, bypassing Windows venv redirectors."""
    if not isinstance(executable, str) or not executable.strip():
        raise ValueError("Python executable path is unavailable")
    if platform_name != "win32":
        return executable
    if not ntpath.isabs(executable):
        raise ValueError("Windows Python executable path must be absolute")
    if _normalize_windows_path(prefix) == _normalize_windows_path(base_prefix):
        return executable
    if not isinstance(base_executable, str) or not base_executable.strip():
        raise ValueError(
            "Windows virtual-environment redirector detected without a base interpreter"
        )
    if not ntpath.isabs(base_executable):
        raise ValueError("Windows base Python executable path must be absolute")
    normalized_executable = _normalize_windows_path(executable)
    normalized_base = _normalize_windows_path(base_executable)
    normalized_prefix = _normalize_windows_path(prefix).rstrip("\\")
    if (
        normalized_base == normalized_executable
        or normalized_base == normalized_prefix
        or normalized_base.startswith(normalized_prefix + "\\")
    ):
        raise ValueError(
            "Windows base interpreter resolves to the virtual-environment redirector"
        )
    return base_executable


def _direct_supervisor_interpreter() -> str:
    base_value = getattr(sys, "_base_executable", None)
    base_executable = base_value if isinstance(base_value, str) else None
    selected = _select_direct_interpreter(
        executable=sys.executable,
        base_executable=base_executable,
        prefix=sys.prefix,
        base_prefix=sys.base_prefix,
        platform_name=sys.platform,
    )
    if sys.platform == "win32" and not Path(selected).is_file():
        raise ValueError("selected direct Windows Python interpreter is not a file")
    return selected


@dataclass(frozen=True, slots=True)
class PidRecord:
    pid: int
    role: str
    parent_pid: int
    image_path: str
    creation_token: str
    ready_seen: bool


@dataclass(frozen=True, slots=True)
class VerifiedProcess:
    record: PidRecord
    info: wd.ProcessInfo
    handle: wd.ProcessHandle


@dataclass(frozen=True, slots=True)
class VerifiedSupervisor:
    pid: int
    info: wd.ProcessInfo
    handle: wd.ProcessHandle


class _RetainedIdentity(Protocol):
    @property
    def info(self) -> wd.ProcessInfo: ...

    @property
    def handle(self) -> wd.ProcessHandle: ...


@dataclass(frozen=True, slots=True)
class CliExecution:
    returncode: int | None
    report: dict[str, Any] | None
    stdout: str
    stderr: str
    timed_out: bool


@dataclass(slots=True)
class CliRun:
    label: str
    process: subprocess.Popen[str]
    paths: dict[str, Path]
    interpreter_path: str = ""
    supervisor_identity_verified: bool = False
    execution: CliExecution | None = None


class _FakeHandle:
    def __init__(self, provider: _FakeProvider, pid: int) -> None:
        self._provider = provider
        self._pid = pid

    @property
    def pid(self) -> int:
        return self._pid

    def describe(self) -> wd.ProcessInfo | None:
        return self._provider.infos.get(self._pid)

    def has_exited(self) -> bool | None:
        if self._pid in self._provider.unknown:
            return None
        return self._pid in self._provider.exited

    def terminate(self) -> bool:
        return False

    def wait_confirmed(self, timeout_seconds: float) -> bool | None:
        del timeout_seconds
        return self.has_exited()

    def close(self) -> None:
        pass


class _FakeProvider:
    def __init__(self) -> None:
        self.infos: dict[int, wd.ProcessInfo] = {
            10: wd.ProcessInfo(
                pid=10, image_path=r"C:\synthetic\python.exe", creation_token="1"
            )
        }
        self.exited: set[int] = set()
        self.unknown: set[int] = set()
        self.termination_requested = False
        self.release_calls = 0

    def launch(self, argv: list[str]) -> _FakeHandle:
        del argv
        return _FakeHandle(self, 10)

    def open(self, pid: int) -> _FakeHandle | None:
        return _FakeHandle(self, pid) if pid in self.infos else None

    def snapshots(self) -> list[wd.TreeSnapshot]:
        return [
            wd.TreeSnapshot(pid=pid, parent_pid=0, info=info)
            for pid, info in self.infos.items()
            if pid not in self.exited
        ]

    def containment_active(self) -> int | None:
        return None

    def terminate_containment(self) -> bool:
        self.termination_requested = True
        return True

    def release_containment(self) -> None:
        self.release_calls += 1


def _check(
    name: str,
    ok: bool,
    failures: list[str],
    details: str | None = None,
) -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}")
    if not ok:
        failures.append(name)
        if details:
            print(f"      {details[:DIAGNOSTIC_LIMIT]}")


def _normalize_image_path(value: str) -> str:
    return value.replace("/", "\\").rstrip("\\").casefold()


def _read_pid_record(path: Path) -> tuple[PidRecord | None, str | None]:
    """Read only complete, schema-valid records; a partial file is pending."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None, "PID record not published yet"
    except (OSError, UnicodeError, ValueError) as exc:
        return None, f"PID record incomplete/unreadable: {type(exc).__name__}"
    if not isinstance(raw, dict):
        return None, "PID record is not an object"
    pid = raw.get("pid")
    role = raw.get("role")
    parent_pid = raw.get("parent_pid")
    image_path = raw.get("image_path")
    creation_token = raw.get("creation_token")
    ready_seen = raw.get("ready_seen")
    if (
        not isinstance(pid, int)
        or isinstance(pid, bool)
        or pid <= 0
        or pid > 0xFFFFFFFF
        or not isinstance(role, str)
        or role not in {"root", "child"}
        or not isinstance(parent_pid, int)
        or isinstance(parent_pid, bool)
        or parent_pid <= 0
        or parent_pid > 0xFFFFFFFF
        or pid == parent_pid
        or not isinstance(image_path, str)
        or not image_path
        or not isinstance(creation_token, str)
        or not creation_token
        or ready_seen is not True
    ):
        return None, "PID record has missing or invalid identity fields"
    return (
        PidRecord(
            pid=pid,
            role=role,
            parent_pid=parent_pid,
            image_path=image_path,
            creation_token=creation_token,
            ready_seen=True,
        ),
        None,
    )


def _wait_for_pid_record(
    path: Path,
    timeout_seconds: float,
    producer: subprocess.Popen[str] | None = None,
) -> tuple[PidRecord | None, str | None]:
    """Wait boundedly for a complete atomic PID record, never just a marker."""
    if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
        return None, "readiness timeout must be finite and positive"
    deadline = time.monotonic() + timeout_seconds
    last_error: str | None = None
    while True:
        record, last_error = _read_pid_record(path)
        if record is not None:
            return record, None
        if producer is not None and producer.poll() is not None:
            return None, f"producer exited before valid PID publication: {last_error}"
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None, f"bounded PID readiness timeout: {last_error}"
        time.sleep(min(READINESS_POLL_SECONDS, remaining))


def _verify_process_record(
    provider: wd.ProcessProvider,
    record: PidRecord,
    *,
    role: str,
    parent_pid: int,
    expected_image_path: str,
) -> tuple[VerifiedProcess | None, str | None]:
    """Bind a complete record to the exact live instance through one handle."""
    if record.role != role:
        return None, f"expected role {role}, got {record.role}"
    if record.parent_pid != parent_pid:
        return None, f"expected direct parent PID {parent_pid}, got {record.parent_pid}"
    if record.pid == parent_pid:
        return None, "recorded process PID cannot equal its direct parent PID"
    if not record.ready_seen:
        return None, "target did not observe the arming marker"
    if _normalize_image_path(record.image_path) != _normalize_image_path(
        expected_image_path
    ):
        return None, "recorded executable does not match the expected Python image"
    expected = wd.ProcessInfo(
        pid=record.pid,
        image_path=record.image_path,
        creation_token=record.creation_token,
    )
    try:
        handle = provider.open(record.pid)
    except Exception as exc:  # noqa: BLE001 - missing evidence is a failure
        return None, f"OpenProcess raised {type(exc).__name__}"
    if handle is None:
        return None, "OpenProcess did not yield a retained handle"
    try:
        info = handle.describe()
        if (
            info is None
            or not wd.identity_matches(expected, info)
            or handle.pid != record.pid
        ):
            handle.close()
            return None, "retained handle does not match the published process instance"
        if handle.has_exited() is not False:
            handle.close()
            return None, "process is exited or its live state is unknown"
        current = handle.describe()
        if not wd.identity_matches(info, current):
            handle.close()
            return None, "process instance changed during identity verification"
        if handle.has_exited() is not False:
            handle.close()
            return None, "process exited during identity verification"
    except Exception as exc:  # noqa: BLE001 - close and retain truthful failure
        handle.close()
        return None, f"retained-handle verification raised {type(exc).__name__}"
    assert info is not None
    return VerifiedProcess(record=record, info=info, handle=handle), None


def _verified_process_alive(process: _RetainedIdentity | None) -> bool:
    if process is None:
        return False
    try:
        return (
            process.handle.pid == process.info.pid
            and process.handle.has_exited() is False
            and wd.identity_matches(process.info, process.handle.describe())
        )
    except Exception:  # noqa: BLE001 - unverifiable is not alive evidence
        return False


def _crash_prerequisites(
    root: VerifiedProcess | None,
    child: VerifiedProcess | None,
    supervisor_pid: int,
) -> tuple[bool, str | None]:
    """Only authorize a deliberate supervisor kill with both verified instances."""
    if root is None:
        return False, "root identity/retained handle was not acquired"
    if child is None:
        return False, "child identity/retained handle was not acquired"
    if root.record.role != "root" or child.record.role != "child":
        return False, "retained process roles do not match the intended root and child"
    if root.record.pid == child.record.pid:
        return False, "root and child records identify the same process"
    if root.record.parent_pid != supervisor_pid:
        return False, "recorded root is not the direct supervisor child"
    if child.record.parent_pid != root.record.pid:
        return False, "recorded child is not the direct root child"
    if not _verified_process_alive(root):
        return (
            False,
            "root identity is not stable and alive through its retained handle",
        )
    if not _verified_process_alive(child):
        return (
            False,
            "child identity is not stable and alive through its retained handle",
        )
    return True, None


def _write_marker(path: Path) -> None:
    target.atomic_write_json(path, {"ready": True})


def _arming_marker_is_valid(path: Path) -> bool:
    try:
        return path.read_text(encoding="utf-8").strip() == "armed"
    except (OSError, UnicodeError):
        return False


def _wait_for_marker(
    path: Path,
    timeout_seconds: float,
    producer: subprocess.Popen[str] | None = None,
) -> tuple[bool, str | None]:
    if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
        return False, "marker timeout must be finite and positive"
    deadline = time.monotonic() + timeout_seconds
    while not _arming_marker_is_valid(path):
        if producer is not None and producer.poll() is not None:
            return (
                False,
                f"producer exited before marker publication (code {producer.returncode})",
            )
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False, "bounded marker readiness timeout"
        time.sleep(min(READINESS_POLL_SECONDS, remaining))
    return True, None


def selftest_checks(failures: list[str]) -> None:
    """CLI parsing and truthful unknown-cleanup checks on any platform."""
    with TemporaryDirectory(prefix="aether-cli-selftest-") as temporary:
        request = wd.parse_cli(
            [
                "supervise",
                "--deadline-seconds",
                "5",
                "--disarm-file",
                str(Path(temporary) / "preflight.disarm"),
                "--ready-file",
                str(Path(temporary) / "preflight.armed"),
                "--",
                "python",
                "target.py",
                "--child",
            ]
        )
    _check(
        "documented CLI: supervisor options and runtime split at '--'",
        request.mode == "supervise"
        and request.deadline_seconds == 5.0
        and request.command == ("python", "target.py", "--child"),
        failures,
    )
    with TemporaryDirectory(prefix="aether-recovery-selftest-") as temporary:
        provider = _FakeProvider()
        provider.unknown.add(10)
        supervisor = wd.Supervisor(
            provider=provider,
            deadline_seconds=0.01,
            disarm_file=Path(temporary) / "selftest.disarm",
            poll_seconds=0.05,
        )
        confirmation_budget = wd.CONFIRM_TIMEOUT_SECONDS
        wd.CONFIRM_TIMEOUT_SECONDS = 0.01
        try:
            report = supervisor.run(["synthetic-python", "sleep-only"])
        finally:
            wd.CONFIRM_TIMEOUT_SECONDS = confirmation_budget
        _check(
            "truthful nonzero when Job Object cleanup cannot be confirmed",
            report["outcome"] == "fired_unconfirmed"
            and report.get("cleanup_confirmed") is False
            and wd.report_exit_code(report) != 0
            and provider.termination_requested
            and provider.release_calls == 1,
            failures,
        )


def _watchdog_path() -> Path:
    return Path(__file__).resolve().parent / "windows_input_safety_watchdog.py"


def _target_path() -> Path:
    return Path(__file__).resolve().parent / "windows_recovery_preflight_target.py"


def _start_cli(
    directory: Path,
    *,
    mode: str,
    deadline_seconds: float,
    run_name: str,
    root_lifetime: float = 20.0,
    child_lifetime: float = 20.0,
    handshake_timeout: float = 15.0,
    interpreter_path: str | None = None,
) -> CliRun:
    """Launch the CLI with a direct interpreter, never a Windows venv redirector."""
    selected_interpreter = interpreter_path or _direct_supervisor_interpreter()
    directory.mkdir(parents=True, exist_ok=True)
    paths = {
        "armed": directory / f"{run_name}.armed",
        "disarm": directory / f"{run_name}.disarm",
        "root_pid": directory / f"{run_name}.root-pid.json",
        "root_handle_ack": directory / f"{run_name}.root-handle-ack",
        "root_exit_permit": directory / f"{run_name}.root-exit-permit",
        "child_pid": directory / f"{run_name}.child-pid.json",
        "child_handle_ack": directory / f"{run_name}.child-handle-ack",
    }
    argv = [
        selected_interpreter,
        str(_watchdog_path()),
        "supervise",
        "--deadline-seconds",
        str(deadline_seconds),
        "--disarm-file",
        str(paths["disarm"]),
        "--ready-file",
        str(paths["armed"]),
        "--",
        selected_interpreter,
        str(_target_path()),
        "--mode",
        mode,
        "--python-executable",
        selected_interpreter,
        "--pid-record",
        str(paths["root_pid"]),
        "--ready-marker",
        str(paths["armed"]),
        "--handle-ack",
        str(paths["root_handle_ack"]),
        "--child-pid-record",
        str(paths["child_pid"]),
        "--child-handle-ack",
        str(paths["child_handle_ack"]),
        "--root-exit-permit",
        str(paths["root_exit_permit"]),
        "--root-lifetime",
        str(root_lifetime),
        "--child-lifetime",
        str(child_lifetime),
        "--handshake-timeout",
        str(handshake_timeout),
    ]
    process = subprocess.Popen(
        argv,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        close_fds=True,
    )
    return CliRun(
        label=run_name,
        process=process,
        paths=paths,
        interpreter_path=selected_interpreter,
    )


def _verify_supervisor_identity(
    run: CliRun, provider: wd.ProcessProvider
) -> tuple[VerifiedSupervisor | None, str | None]:
    """Retain the actual supervisor PID and reject a venv redirector image."""
    if run.process.pid <= 0 or not run.interpreter_path:
        return None, "supervisor PID or selected direct interpreter is unavailable"
    try:
        handle = provider.open(run.process.pid)
    except Exception as exc:  # noqa: BLE001 - inaccessible means unverified
        return None, f"supervisor OpenProcess raised {type(exc).__name__}"
    if handle is None:
        return None, "supervisor OpenProcess did not yield a retained handle"
    try:
        info = handle.describe()
        if info is None or info.pid != run.process.pid or not info.creation_token:
            handle.close()
            return None, "supervisor handle lacks a matching process-instance identity"
        if _normalize_image_path(info.image_path) != _normalize_image_path(
            run.interpreter_path
        ):
            handle.close()
            return None, (
                "Popen PID image is not the selected direct interpreter "
                "(possible virtual-environment redirector)"
            )
        if handle.has_exited() is not False:
            handle.close()
            return None, "supervisor is exited or its live state is unknown"
        current = handle.describe()
        if not wd.identity_matches(info, current):
            handle.close()
            return None, "supervisor process instance changed during verification"
        if handle.has_exited() is not False or run.process.poll() is not None:
            handle.close()
            return None, "supervisor exited during identity verification"
    except Exception as exc:  # noqa: BLE001 - close and preserve truthful failure
        handle.close()
        return (
            None,
            f"supervisor retained-handle verification raised {type(exc).__name__}",
        )
    assert info is not None
    return VerifiedSupervisor(pid=run.process.pid, info=info, handle=handle), None


def _await_armed(
    run: CliRun,
    failures: list[str],
    provider: wd.ProcessProvider,
    retained: list[_RetainedIdentity],
) -> VerifiedSupervisor | None:
    ok, reason = _wait_for_marker(
        run.paths["armed"], READINESS_TIMEOUT_SECONDS, run.process
    )
    _check(f"{run.label}: supervisor arming marker published", ok, failures, reason)
    if not ok:
        return None
    supervisor, reason = _verify_supervisor_identity(run, provider)
    _check(
        f"{run.label}: actual supervisor is the selected direct interpreter",
        supervisor is not None,
        failures,
        reason,
    )
    if supervisor is None:
        return None
    run.supervisor_identity_verified = True
    retained.append(supervisor)
    return supervisor


def _acquire_verified_process(
    run: CliRun,
    *,
    role: str,
    record_path: Path,
    expected_parent_pid: int,
    provider: wd.ProcessProvider,
    failures: list[str],
) -> VerifiedProcess | None:
    record, reason = _wait_for_pid_record(
        record_path, READINESS_TIMEOUT_SECONDS, run.process
    )
    _check(
        f"{run.label}: complete {role} PID record published",
        record is not None,
        failures,
        reason,
    )
    if record is None:
        return None
    verified, reason = _verify_process_record(
        provider,
        record,
        role=role,
        parent_pid=expected_parent_pid,
        expected_image_path=run.interpreter_path,
    )
    _check(
        f"{run.label}: {role} instance identity and live handle verified",
        verified is not None,
        failures,
        reason,
    )
    return verified


def _acknowledge(path: Path) -> None:
    _write_marker(path)


def _as_text(value: str | bytes | None) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value


def _read_cli_report(stdout: str) -> dict[str, Any] | None:
    lines = [line for line in stdout.splitlines() if line.strip()]
    if not lines:
        return None
    try:
        value = json.loads(lines[-1])
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def _finish_cli(run: CliRun, timeout_seconds: float) -> CliExecution:
    timed_out = False
    try:
        stdout, stderr = run.process.communicate(timeout=timeout_seconds)
    except subprocess.TimeoutExpired as first_timeout:
        timed_out = True
        stdout = _as_text(first_timeout.stdout)
        stderr = _as_text(first_timeout.stderr)
        if run.supervisor_identity_verified:
            try:
                run.process.kill()
            except OSError:
                pass
        try:
            final_stdout, final_stderr = run.process.communicate(timeout=5)
            stdout = _as_text(final_stdout) or stdout
            stderr = _as_text(final_stderr) or stderr
        except subprocess.TimeoutExpired as final_timeout:
            stdout = _as_text(final_timeout.stdout) or stdout
            stderr = _as_text(final_timeout.stderr) or stderr
    result = CliExecution(
        returncode=run.process.returncode,
        report=_read_cli_report(_as_text(stdout)),
        stdout=_as_text(stdout),
        stderr=_as_text(stderr),
        timed_out=timed_out,
    )
    run.execution = result
    return result


def _execution_diagnostic(execution: CliExecution) -> str:
    report = (
        json.dumps(execution.report, sort_keys=True)
        if execution.report is not None
        else "<no JSON report>"
    )
    stdout = execution.stdout[-900:]
    stderr = execution.stderr[-1400:]
    return (
        f"exit_code={execution.returncode} timed_out={execution.timed_out}; "
        f"report={report}; stderr_tail={stderr!r}; stdout_tail={stdout!r}"
    )[:DIAGNOSTIC_LIMIT]


def _assert_cli_cleanup(
    run: CliRun,
    *,
    expected_outcome: str,
    expected_code: int,
    timeout_seconds: float,
    failures: list[str],
) -> CliExecution:
    execution = _finish_cli(run, timeout_seconds)
    details = _execution_diagnostic(execution)
    _check(
        f"{run.label}: documented CLI exit code {expected_code}",
        execution.returncode == expected_code and not execution.timed_out,
        failures,
        details,
    )
    _check(
        f"{run.label}: report outcome {expected_outcome}",
        execution.report is not None
        and execution.report.get("outcome") == expected_outcome,
        failures,
        details,
    )
    return execution


def _check_retained_exit(
    label: str,
    process: _RetainedIdentity | None,
    *,
    expected_exited: bool,
    failures: list[str],
) -> bool:
    ok = False
    detail = "no verified retained handle"
    if process is not None:
        try:
            handle_pid_matches = process.handle.pid == process.info.pid
            if expected_exited:
                # Identity and liveness were verified before termination. Keep
                # using that same retained handle; image queries may be
                # unavailable once the process has exited.
                observed = process.handle.wait_confirmed(5.0)
                ok = handle_pid_matches and observed is True
                detail = (
                    f"handle_pid_matches={handle_pid_matches} "
                    f"wait_confirmed={observed!r} expected_exited=True"
                )
            else:
                before = process.handle.describe()
                identity_before = handle_pid_matches and wd.identity_matches(
                    process.info, before
                )
                observed = process.handle.has_exited()
                after = process.handle.describe()
                identity_after = wd.identity_matches(process.info, after)
                state_after = process.handle.has_exited()
                ok = (
                    identity_before
                    and identity_after
                    and observed is False
                    and state_after is False
                )
                detail = (
                    f"identity_before={identity_before} identity_after={identity_after} "
                    f"state_before={observed!r} state_after={state_after!r} "
                    "expected_exited=False"
                )
        except Exception as exc:  # noqa: BLE001 - unknown remains failure
            detail = f"retained-handle check raised {type(exc).__name__}"
    _check(label, ok, failures, detail)
    return ok


def _check_process_alive(
    process: _RetainedIdentity | None, label: str, failures: list[str]
) -> bool:
    alive = _verified_process_alive(process)
    _check(
        label,
        alive,
        failures,
        None if alive else "child identity/state not confirmed alive",
    )
    return alive


def _run_deadline_scenario(
    failures: list[str],
    workdir: Path,
    provider: wd.ProcessProvider,
    control: subprocess.Popen[str],
    retained: list[_RetainedIdentity],
) -> list[CliRun]:
    run = _start_cli(
        workdir / "deadline-tree",
        mode="tree",
        deadline_seconds=10,
        run_name="deadline",
        root_lifetime=30,
        child_lifetime=30,
    )
    runs = [run]
    supervisor = _await_armed(run, failures, provider, retained)
    if supervisor is None:
        return runs
    root = _acquire_verified_process(
        run,
        role="root",
        record_path=run.paths["root_pid"],
        expected_parent_pid=run.process.pid,
        provider=provider,
        failures=failures,
    )
    if root is not None:
        retained.append(root)
    if root is None:
        return runs
    _check(
        "deadline: arming marker observed by root before its PID publication",
        run.paths["armed"].is_file() and root.record.ready_seen,
        failures,
    )
    _acknowledge(run.paths["root_handle_ack"])
    child = _acquire_verified_process(
        run,
        role="child",
        record_path=run.paths["child_pid"],
        expected_parent_pid=root.record.pid,
        provider=provider,
        failures=failures,
    )
    if child is not None:
        retained.append(child)
    if child is None:
        return runs
    _acknowledge(run.paths["child_handle_ack"])
    _check_process_alive(
        child, "deadline: child alive after retained-handle acknowledgement", failures
    )
    execution = _assert_cli_cleanup(
        run,
        expected_outcome="fired_confirmed",
        expected_code=0,
        timeout_seconds=22,
        failures=failures,
    )
    _check_retained_exit(
        "deadline: root exit confirmed through retained handle",
        root,
        expected_exited=True,
        failures=failures,
    )
    _check_retained_exit(
        "deadline: late child exit confirmed through retained handle",
        child,
        expected_exited=True,
        failures=failures,
    )
    report = execution.report
    _check(
        "deadline: zero Job Object members reported",
        report is not None
        and report.get("active_processes") == 0
        and report.get("cleanup_confirmed") is True,
        failures,
        _execution_diagnostic(execution),
    )
    _check(
        "control sleeper preserved after deadline recovery",
        control.poll() is None,
        failures,
    )
    return runs


def _run_root_exits_scenario(
    failures: list[str],
    workdir: Path,
    provider: wd.ProcessProvider,
    control: subprocess.Popen[str],
    retained: list[_RetainedIdentity],
) -> list[CliRun]:
    run = _start_cli(
        workdir / "root-exits",
        mode="root-exits",
        deadline_seconds=10,
        run_name="root-exits",
        root_lifetime=30,
        child_lifetime=30,
    )
    runs = [run]
    supervisor = _await_armed(run, failures, provider, retained)
    if supervisor is None:
        return runs
    root = _acquire_verified_process(
        run,
        role="root",
        record_path=run.paths["root_pid"],
        expected_parent_pid=run.process.pid,
        provider=provider,
        failures=failures,
    )
    if root is not None:
        retained.append(root)
    if root is None:
        return runs
    _acknowledge(run.paths["root_handle_ack"])
    child = _acquire_verified_process(
        run,
        role="child",
        record_path=run.paths["child_pid"],
        expected_parent_pid=root.record.pid,
        provider=provider,
        failures=failures,
    )
    if child is not None:
        retained.append(child)
    if child is None:
        return runs
    _acknowledge(run.paths["child_handle_ack"])
    prerequisites, reason = _crash_prerequisites(root, child, run.process.pid)
    _check(
        "root-exits: root and child identities are retained and alive",
        prerequisites,
        failures,
        reason,
    )
    if not prerequisites:
        return runs

    # The synthetic root remains blocked until both live process
    # identities are retained and the child is confirmed alive.
    if not _check_process_alive(
        root, "root-exits: root alive before root exit permit", failures
    ):
        return runs
    if not _check_process_alive(
        child, "root-exits: child alive before root exit permit", failures
    ):
        return runs
    _acknowledge(run.paths["root_exit_permit"])
    _check_retained_exit(
        "root-exits: actual root exit confirmed through retained handle",
        root,
        expected_exited=True,
        failures=failures,
    )
    _check_process_alive(
        child, "root-exits: contained child remains alive after root exit", failures
    )
    _check(
        "root-exits: supervisor remains active while child lives",
        run.process.poll() is None,
        failures,
    )

    execution = _assert_cli_cleanup(
        run,
        expected_outcome="fired_confirmed",
        expected_code=0,
        timeout_seconds=22,
        failures=failures,
    )
    _check_retained_exit(
        "root-exits: child exit confirmed through retained handle",
        child,
        expected_exited=True,
        failures=failures,
    )
    _check(
        "root-exits: zero Job Object members reported",
        execution.report is not None
        and execution.report.get("active_processes") == 0
        and execution.report.get("cleanup_confirmed") is True,
        failures,
        _execution_diagnostic(execution),
    )
    _check(
        "control sleeper preserved after root-exits recovery",
        control.poll() is None,
        failures,
    )
    return runs


def _run_premature_disarm_scenario(
    failures: list[str],
    workdir: Path,
    provider: wd.ProcessProvider,
    control: subprocess.Popen[str],
    retained: list[_RetainedIdentity],
) -> list[CliRun]:
    run = _start_cli(
        workdir / "premature-disarm",
        mode="root-exits",
        deadline_seconds=20,
        run_name="premature",
        root_lifetime=30,
        child_lifetime=30,
    )
    runs = [run]
    supervisor = _await_armed(run, failures, provider, retained)
    if supervisor is None:
        return runs
    root = _acquire_verified_process(
        run,
        role="root",
        record_path=run.paths["root_pid"],
        expected_parent_pid=run.process.pid,
        provider=provider,
        failures=failures,
    )
    if root is not None:
        retained.append(root)
    if root is None:
        return runs
    _acknowledge(run.paths["root_handle_ack"])
    child = _acquire_verified_process(
        run,
        role="child",
        record_path=run.paths["child_pid"],
        expected_parent_pid=root.record.pid,
        provider=provider,
        failures=failures,
    )
    if child is not None:
        retained.append(child)
    if child is None:
        return runs
    _acknowledge(run.paths["child_handle_ack"])
    if not _check_process_alive(
        root, "premature disarm: root alive before root exit", failures
    ):
        return runs
    if not _check_process_alive(
        child, "premature disarm: child alive before root exit", failures
    ):
        return runs
    _acknowledge(run.paths["root_exit_permit"])
    if not _check_retained_exit(
        "premature disarm: root exit confirmed through retained handle",
        root,
        expected_exited=True,
        failures=failures,
    ):
        return runs
    if not _check_process_alive(
        child, "premature disarm: child remains alive", failures
    ):
        return runs
    _write_marker(run.paths["disarm"])
    execution = _assert_cli_cleanup(
        run,
        expected_outcome="disarm_rejected_active",
        expected_code=3,
        timeout_seconds=10,
        failures=failures,
    )
    _check(
        "premature disarm: cleanup confirmed through job and retained root",
        execution.report is not None
        and execution.report.get("cleanup_confirmed") is True,
        failures,
        _execution_diagnostic(execution),
    )
    _check_retained_exit(
        "premature disarm: child exit confirmed through retained handle",
        child,
        expected_exited=True,
        failures=failures,
    )
    _check(
        "control sleeper preserved after disarm rejection",
        control.poll() is None,
        failures,
    )
    return runs


def _run_kill_on_close_scenario(
    failures: list[str],
    workdir: Path,
    provider: wd.ProcessProvider,
    control: subprocess.Popen[str],
    retained: list[_RetainedIdentity],
) -> list[CliRun]:
    run = _start_cli(
        workdir / "supervisor-crash",
        mode="tree",
        deadline_seconds=45,
        run_name="crash",
        root_lifetime=60,
        child_lifetime=60,
    )
    runs = [run]
    supervisor = _await_armed(run, failures, provider, retained)
    if supervisor is None:
        return runs
    root = _acquire_verified_process(
        run,
        role="root",
        record_path=run.paths["root_pid"],
        expected_parent_pid=run.process.pid,
        provider=provider,
        failures=failures,
    )
    if root is not None:
        retained.append(root)
    if root is None:
        _check(
            "crash test gated: root identity required before supervisor termination",
            False,
            failures,
        )
        return runs
    _acknowledge(run.paths["root_handle_ack"])
    child = _acquire_verified_process(
        run,
        role="child",
        record_path=run.paths["child_pid"],
        expected_parent_pid=root.record.pid,
        provider=provider,
        failures=failures,
    )
    if child is not None:
        retained.append(child)
    if child is None:
        _check(
            "crash test gated: child identity required before supervisor termination",
            False,
            failures,
        )
        return runs
    _acknowledge(run.paths["child_handle_ack"])
    ready, reason = _crash_prerequisites(root, child, run.process.pid)
    _check(
        "crash test prerequisites: both exact instances alive and retained",
        ready,
        failures,
        reason,
    )
    if not ready:
        # Do not deliberately kill the supervisor without both verified
        # live handles. The bounded synthetic lifetimes let this case
        # finish naturally; final cleanup retains a timed fallback.
        return runs

    supervisor_alive = _check_process_alive(
        supervisor,
        "crash test: actual supervisor is alive through its retained handle",
        failures,
    )
    root_alive = _check_process_alive(
        root,
        "crash test: root alive immediately before supervisor termination",
        failures,
    )
    child_alive = _check_process_alive(
        child,
        "crash test: child alive immediately before supervisor termination",
        failures,
    )
    if not supervisor_alive or not root_alive or not child_alive:
        return runs
    supervisor_process_active = run.process.poll() is None
    _check(
        "crash test: direct supervisor process is active immediately before termination",
        supervisor_process_active,
        failures,
    )
    if not supervisor_process_active:
        return runs
    run.process.kill()  # only the verified preflight supervisor process
    crash_execution = _finish_cli(run, timeout_seconds=10)
    _check(
        "crash test: supervisor terminated with a nonzero exit status",
        run.process.poll() is not None
        and not crash_execution.timed_out
        and crash_execution.returncode not in {None, 0},
        failures,
        _execution_diagnostic(crash_execution),
    )
    _check_retained_exit(
        "kill-on-close: supervisor exit confirmed through its retained handle",
        supervisor,
        expected_exited=True,
        failures=failures,
    )
    _check_retained_exit(
        "kill-on-close: root exit confirmed through retained handle",
        root,
        expected_exited=True,
        failures=failures,
    )
    _check_retained_exit(
        "kill-on-close: child exit confirmed through retained handle",
        child,
        expected_exited=True,
        failures=failures,
    )
    _check(
        "control sleeper preserved after kill-on-close",
        control.poll() is None,
        failures,
    )
    return runs


def _emit_run_diagnostics(runs: list[CliRun], failures: list[str]) -> None:
    if not failures:
        return
    for run in runs:
        if run.execution is not None:
            print(f"DIAGNOSTIC {run.label}: {_execution_diagnostic(run.execution)}")


def live_checks(failures: list[str], workdir: Path) -> None:
    """Run bounded native checks against the private Job Object."""
    try:
        direct_interpreter = _direct_supervisor_interpreter()
    except ValueError as exc:
        _check(
            "direct Windows Python interpreter is available",
            False,
            failures,
            str(exc),
        )
        return
    provider = wd.WindowsProcessProvider()
    control = subprocess.Popen(
        [direct_interpreter, "-c", "import time; time.sleep(120)"],
        close_fds=True,
        text=True,
    )
    runs: list[CliRun] = []
    retained: list[_RetainedIdentity] = []
    try:
        deadline_runs = _run_deadline_scenario(
            failures, workdir, provider, control, retained
        )
        runs.extend(deadline_runs)
        root_exit_runs = _run_root_exits_scenario(
            failures, workdir, provider, control, retained
        )
        runs.extend(root_exit_runs)
        disarm_runs = _run_premature_disarm_scenario(
            failures, workdir, provider, control, retained
        )
        runs.extend(disarm_runs)
        crash_runs = _run_kill_on_close_scenario(
            failures, workdir, provider, control, retained
        )
        runs.extend(crash_runs)
    finally:
        # Readiness failures are still bounded: allow the finite target
        # lifetime/deadline to finish naturally before using a final
        # emergency cleanup kill. Capture output either way.
        for run in runs:
            if run.execution is None:
                run.execution = _finish_cli(run, MAX_LIVE_WAIT_SECONDS)
                if run.execution.timed_out or run.process.poll() is None:
                    failures.append(
                        f"{run.label}: synthetic supervisor exceeded bounded cleanup wait"
                    )
        for process in retained:
            process.handle.close()
        if control.poll() is None:
            control.terminate()
        try:
            control.wait(timeout=10)
        except subprocess.TimeoutExpired:
            control.kill()
            control.wait(timeout=5)
    _emit_run_diagnostics(runs, failures)


def main() -> int:
    failures: list[str] = []
    selftest_checks(failures)
    if "--selftest" in sys.argv:
        print("selftest only (no native process launch)")
    elif sys.platform != "win32":
        print("live preflight requires Windows", file=sys.stderr)
        return 2
    else:
        with TemporaryDirectory(prefix="aether-recovery-preflight-") as tmp:
            live_checks(failures, Path(tmp))
    if failures:
        print(f"PREFLIGHT FAILED: {failures}")
        return 1
    print("PREFLIGHT PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
