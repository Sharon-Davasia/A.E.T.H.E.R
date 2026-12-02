"""Benign native preflight for the Stage A Job Object supervisor.

Standalone Windows preflight, to be reviewed before any owner-side
execution. It launches only harmless Python sleepers, through the
same documented ``supervise ... -- <runtime command>`` CLI path.
It never launches AETHER, installs input hooks, creates authorization
artifacts, or opens an AETHER database.

Live checks:
  * arming marker exists before the root's first instruction;
  * deadline recovery confirms root and a late-created child;
  * a root that exits cannot hide its still-live contained child;
  * a disarm marker while members are active is rejected/nonzero;
  * forcibly exiting the supervisor invokes kill-on-job-close;
  * an unrelated control sleeper survives all recovery checks.
The selftest also verifies a fake-provider unconfirmed cleanup
remains truthful and nonzero.

Run on Windows: ``python tools/windows_recovery_preflight.py``
Selftest only: ``python tools/windows_recovery_preflight.py --selftest``
All synthetic process sleeps are bounded; exit 0 requires every
applicable check to pass.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import windows_input_safety_watchdog as wd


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
        return None  # deliberately unconfirmable

    def terminate_containment(self) -> bool:
        self.termination_requested = True
        return True

    def release_containment(self) -> None:
        self.release_calls += 1


def _check(name: str, ok: bool, failures: list[str]) -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}")
    if not ok:
        failures.append(name)


def selftest_checks(failures: list[str]) -> None:
    """CLI split and truthful unknown-cleanup checks on any platform."""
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
            provider=provider,  # type: ignore[arg-type]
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
) -> tuple[subprocess.Popen[str], dict[str, Path]]:
    """Run the documented CLI shape, using only the harmless target."""
    directory.mkdir(parents=True, exist_ok=True)
    paths = {
        "armed": directory / f"{run_name}.armed",
        "disarm": directory / f"{run_name}.disarm",
        "root_pid": directory / f"{run_name}.root-pid",
        "root_exited": directory / f"{run_name}.root-exited",
        "child_pid": directory / f"{run_name}.child-pid",
    }
    argv = [
        sys.executable,
        str(_watchdog_path()),
        "supervise",
        "--deadline-seconds",
        str(deadline_seconds),
        "--disarm-file",
        str(paths["disarm"]),
        "--ready-file",
        str(paths["armed"]),
        "--",
        sys.executable,
        str(_target_path()),
        "--mode",
        mode,
        "--root-pid-file",
        str(paths["root_pid"]),
        "--root-exited-file",
        str(paths["root_exited"]),
        "--child-pid-file",
        str(paths["child_pid"]),
        "--ready-marker",
        str(paths["armed"]),
        "--child-delay",
        "0.4",
        "--root-sleep",
        "20",
        "--child-sleep",
        "20",
    ]
    process = subprocess.Popen(
        argv,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    return process, paths


def _wait_for_file(
    path: Path, timeout_seconds: float, process: subprocess.Popen[str] | None = None
) -> bool:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if path.is_file():
            return True
        if process is not None and process.poll() is not None:
            return False
        time.sleep(0.02)
    return path.is_file()


def _pid_from_file(path: Path) -> tuple[int, bool] | None:
    try:
        raw = path.read_text(encoding="utf-8").strip()
        pid_text, ready_text = raw.split(",", maxsplit=1)
        return int(pid_text), ready_text == "1"
    except (OSError, ValueError):
        return None


def _child_pid(path: Path) -> int | None:
    try:
        pid = int(path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None
    return pid if pid > 0 else None


def _read_cli_report(stdout: str) -> dict[str, Any] | None:
    lines = [line for line in stdout.splitlines() if line.strip()]
    if not lines:
        return None
    try:
        value = json.loads(lines[-1])
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def _finish_cli(
    process: subprocess.Popen[str], timeout_seconds: float
) -> tuple[int | None, dict[str, Any] | None, str, str]:
    try:
        stdout, stderr = process.communicate(timeout=timeout_seconds)
    except subprocess.TimeoutExpired:
        process.kill()
        stdout, stderr = process.communicate(timeout=5)
        return process.returncode, _read_cli_report(stdout), stdout, stderr
    return process.returncode, _read_cli_report(stdout), stdout, stderr


def _open_handle(
    provider: wd.WindowsProcessProvider,
    pid: int | None,
    failures: list[str],
    name: str,
) -> Any | None:
    if pid is None:
        _check(f"{name}: PID file valid", False, failures)
        return None
    handle = provider.open(pid)
    _check(
        f"{name}: retained process handle opened while alive",
        handle is not None,
        failures,
    )
    return handle


def _close_handles(handles: list[Any]) -> None:
    for handle in handles:
        if handle is not None:
            handle.close()


def _assert_cli_cleanup(
    process: subprocess.Popen[str],
    *,
    expected_outcome: str,
    expected_code: int,
    timeout_seconds: float,
    failures: list[str],
    label: str,
) -> dict[str, Any] | None:
    code, report, _stdout, _stderr = _finish_cli(process, timeout_seconds)
    _check(
        f"{label}: documented CLI exit code {expected_code}",
        code == expected_code,
        failures,
    )
    _check(
        f"{label}: report outcome {expected_outcome}",
        report is not None and report.get("outcome") == expected_outcome,
        failures,
    )
    return report


def live_checks(failures: list[str], workdir: Path) -> None:
    """Run bounded native checks against a private Job Object."""
    provider = wd.WindowsProcessProvider()
    control = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(120)"],
        close_fds=True,
    )
    retained: list[Any] = []
    processes: list[subprocess.Popen[str]] = []
    try:
        # Deadline recovery of a live root and a late-created child.
        deadline_run, deadline_paths = _start_cli(
            workdir / "deadline-tree",
            mode="tree",
            deadline_seconds=3,
            run_name="deadline",
        )
        processes.append(deadline_run)
        ready_before_root = _wait_for_file(deadline_paths["root_pid"], 5, deadline_run)
        _check(
            "arming marker created before root process",
            deadline_paths["armed"].is_file(),
            failures,
        )
        root_identity = _pid_from_file(deadline_paths["root_pid"])
        _check(
            "root observed the ready marker before its first action",
            ready_before_root and root_identity is not None and root_identity[1],
            failures,
        )
        root_handle = _open_handle(
            provider,
            root_identity[0] if root_identity else None,
            failures,
            "deadline root",
        )
        if root_handle is not None:
            retained.append(root_handle)
        child_created = _wait_for_file(deadline_paths["child_pid"], 5, deadline_run)
        _check("late-created descendant was created", child_created, failures)
        child_handle = _open_handle(
            provider,
            _child_pid(deadline_paths["child_pid"]) if child_created else None,
            failures,
            "deadline child",
        )
        if child_handle is not None:
            retained.append(child_handle)
        report = _assert_cli_cleanup(
            deadline_run,
            expected_outcome="fired_confirmed",
            expected_code=0,
            timeout_seconds=12,
            failures=failures,
            label="deadline recovery",
        )
        for label, handle in (("root", root_handle), ("late child", child_handle)):
            _check(
                f"deadline recovery: {label} exit confirmed by retained handle",
                handle is not None and handle.wait_confirmed(5.0) is True,
                failures,
            )
        _check(
            "deadline recovery: zero Job Object members reported",
            report is not None
            and report.get("active_processes") == 0
            and report.get("cleanup_confirmed") is True,
            failures,
        )
        _check(
            "control sleeper preserved after deadline recovery",
            control.poll() is None,
            failures,
        )

        # The root exits after spawning; its Job Object child must keep
        # the supervisor alive until the deadline fires.
        root_exit_run, root_exit_paths = _start_cli(
            workdir / "root-exits",
            mode="root-exits",
            deadline_seconds=3,
            run_name="root-exits",
        )
        processes.append(root_exit_run)
        _check(
            "root-exits scenario armed before process creation",
            _wait_for_file(root_exit_paths["armed"], 5, root_exit_run),
            failures,
        )
        root_exit_info = _pid_from_file(root_exit_paths["root_pid"])
        child_ready = _wait_for_file(root_exit_paths["child_pid"], 5, root_exit_run)
        root_returned = _wait_for_file(root_exit_paths["root_exited"], 5, root_exit_run)
        root_exit_child = _open_handle(
            provider,
            _child_pid(root_exit_paths["child_pid"]) if child_ready else None,
            failures,
            "root-exits child",
        )
        if root_exit_child is not None:
            retained.append(root_exit_child)
        time.sleep(0.15)
        _check(
            "root exited while contained child remains alive",
            root_returned
            and root_exit_info is not None
            and root_exit_info[1]
            and root_exit_child is not None
            and root_exit_child.has_exited() is False,
            failures,
        )
        _check(
            "live child prevents premature successful completion",
            root_exit_run.poll() is None,
            failures,
        )
        root_exit_report = _assert_cli_cleanup(
            root_exit_run,
            expected_outcome="fired_confirmed",
            expected_code=0,
            timeout_seconds=12,
            failures=failures,
            label="root-exits recovery",
        )
        _check(
            "root-exits child confirmed gone by retained handle",
            root_exit_child is not None and root_exit_child.wait_confirmed(5.0) is True,
            failures,
        )
        _check(
            "root-exits recovery reports zero active job members",
            root_exit_report is not None
            and root_exit_report.get("active_processes") == 0
            and root_exit_report.get("cleanup_confirmed") is True,
            failures,
        )
        _check(
            "control sleeper preserved after root-exits recovery",
            control.poll() is None,
            failures,
        )

        # An operator may not use a disarm marker to abandon active
        # synthetic members. The run is rejected and recovered nonzero.
        disarm_run, disarm_paths = _start_cli(
            workdir / "premature-disarm",
            mode="root-exits",
            deadline_seconds=8,
            run_name="premature",
        )
        processes.append(disarm_run)
        _wait_for_file(disarm_paths["armed"], 5, disarm_run)
        _wait_for_file(disarm_paths["child_pid"], 5, disarm_run)
        disarm_child = _open_handle(
            provider,
            _child_pid(disarm_paths["child_pid"]),
            failures,
            "premature-disarm child",
        )
        if disarm_child is not None:
            retained.append(disarm_child)
        _wait_for_file(disarm_paths["root_exited"], 5, disarm_run)
        disarm_paths["disarm"].write_text("premature\n", encoding="utf-8")
        disarm_report = _assert_cli_cleanup(
            disarm_run,
            expected_outcome="disarm_rejected_active",
            expected_code=3,
            timeout_seconds=8,
            failures=failures,
            label="premature disarm",
        )
        _check(
            "premature disarm cleanup confirmed through job and retained root",
            disarm_report is not None
            and disarm_report.get("cleanup_confirmed") is True,
            failures,
        )
        _check(
            "premature-disarm child confirmed gone by retained handle",
            disarm_child is not None and disarm_child.wait_confirmed(5.0) is True,
            failures,
        )
        _check(
            "control sleeper preserved after disarm rejection",
            control.poll() is None,
            failures,
        )

        # Kill the supervisor without allowing its normal recovery path.
        # Closing its non-inherited kill-on-close Job handle must still
        # terminate the synthetic root and child.
        crash_run, crash_paths = _start_cli(
            workdir / "supervisor-crash",
            mode="tree",
            deadline_seconds=60,
            run_name="crash",
        )
        processes.append(crash_run)
        _wait_for_file(crash_paths["armed"], 5, crash_run)
        crash_root_info = _pid_from_file(crash_paths["root_pid"])
        crash_child_ready = _wait_for_file(crash_paths["child_pid"], 5, crash_run)
        crash_root = _open_handle(
            provider,
            crash_root_info[0] if crash_root_info else None,
            failures,
            "crash root",
        )
        crash_child = _open_handle(
            provider,
            _child_pid(crash_paths["child_pid"]) if crash_child_ready else None,
            failures,
            "crash child",
        )
        if crash_root is not None:
            retained.append(crash_root)
        if crash_child is not None:
            retained.append(crash_child)
        crash_run.kill()
        crash_run.communicate(timeout=5)
        _check(
            "supervisor process exited for kill-on-close check",
            crash_run.poll() is not None,
            failures,
        )
        _check(
            "kill-on-close confirms crash root exit",
            crash_root is not None and crash_root.wait_confirmed(5.0) is True,
            failures,
        )
        _check(
            "kill-on-close confirms crash child exit",
            crash_child is not None and crash_child.wait_confirmed(5.0) is True,
            failures,
        )
        _check("unrelated control sleeper preserved", control.poll() is None, failures)
    finally:
        for process in processes:
            if process.poll() is None:
                process.kill()
                process.communicate(timeout=5)
        _close_handles(retained)
        control.terminate()  # preflight's own unrelated control process
        control.wait(timeout=10)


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
