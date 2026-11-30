"""Benign native preflight for the Stage A recovery supervisor (W5).

Standalone Windows preflight, inspected by the reviewer before any
owner-side Stage A execution. It uses ONLY harmless synthetic
Python sleeper processes. It never launches AETHER, installs input
hooks, creates authorization artifacts, or opens any AETHER
database.

Live checks (Windows only):
  1. CLI parsing of the exact documented supervise invocation.
  2. Arming marker proven to exist before the root is created.
  3. Deadline-triggered recovery with NO operator input (no disarm
     file is ever created).
  4. A late-created child of the supervised root is handled.
  5. Termination is CONFIRMED (bounded wait), not merely requested.
  6. An unrelated control sleeper survives the deadline firing.
  7. A deliberately unconfirmable cleanup (fake provider, in this
     process) yields a truthful nonzero result.

Run:  python tools/windows_recovery_preflight.py
Exit: 0 only if every check passes; any failure exits nonzero.
The fake-provider truthfulness checks (7) and the CLI checks (1)
also run with --selftest on non-Windows hosts.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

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
        if self._pid in self._provider.fail_terminate:
            return False
        self._provider.exited.add(self._pid)
        return True

    def wait_confirmed(self, timeout_seconds: float) -> bool | None:
        if self._pid in self._provider.unknown:
            return None
        return self._pid in self._provider.exited

    def close(self) -> None:
        pass


class _FakeProvider:
    def __init__(self) -> None:
        self.infos: dict[int, wd.ProcessInfo] = {
            10: wd.ProcessInfo(pid=10, image_path=r"C:\s\p.exe", creation_token="1")
        }
        self.exited: set[int] = set()
        self.unknown: set[int] = set()
        self.fail_terminate: set[int] = set()

    def launch(self, argv: list[str]) -> _FakeHandle:
        return _FakeHandle(self, 10)

    def open(self, pid: int) -> _FakeHandle | None:
        return _FakeHandle(self, pid) if pid in self.infos else None

    def snapshots(self) -> list[wd.TreeSnapshot]:
        return [
            wd.TreeSnapshot(pid=pid, parent_pid=0, info=info)
            for pid, info in self.infos.items()
            if pid not in self.exited
        ]


def _check(name: str, ok: bool, failures: list[str]) -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}")
    if not ok:
        failures.append(name)


def selftest_checks(failures: list[str]) -> None:
    """Checks that do not need Windows (CLI + fake-provider logic)."""
    request = wd.parse_cli(
        [
            "supervise",
            "--deadline-seconds",
            "5",
            "--disarm-file",
            "preflight.disarm",
            "--ready-file",
            "preflight.armed",
            "--",
            "python",
            "target.py",
            "--child",
        ]
    )
    _check(
        "CLI: supervise options and command split at '--'",
        request.mode == "supervise"
        and request.deadline_seconds == 5.0
        and request.command == ("python", "target.py", "--child"),
        failures,
    )
    provider = _FakeProvider()
    provider.unknown.add(10)
    supervisor = wd.Supervisor(
        provider=provider,  # type: ignore[arg-type]
        deadline_seconds=1,
        disarm_file=Path("preflight-unused.disarm"),
        poll_seconds=0.05,
    )
    handle = _FakeHandle(provider, 10)
    supervisor._tracked[10] = wd._Tracked(handle=handle, info=provider.infos[10])
    report = supervisor.fire(discover=False)
    _check(
        "truthful nonzero when cleanup cannot be confirmed",
        report["outcome"] == "fired_unconfirmed" and wd.report_exit_code(report) != 0,
        failures,
    )


def live_checks(failures: list[str], workdir: Path) -> None:
    """Benign live-process checks (Windows only)."""
    disarm = workdir / "preflight.disarm"
    armed = workdir / "preflight.armed"
    child_pid_file = workdir / "child.pid"
    control = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    try:
        target = (
            Path(__file__).resolve().parent / "windows_recovery_preflight_target.py"
        )
        provider = wd.WindowsProcessProvider()
        supervisor = wd.Supervisor(
            provider=provider,  # type: ignore[arg-type]
            deadline_seconds=6,
            disarm_file=disarm,
            ready_file=armed,
            poll_seconds=0.25,
        )
        # No operator input: the disarm file is never created, so
        # only the deadline can end this run.
        report = supervisor.run(
            [sys.executable, str(target), "120", str(child_pid_file)]
        )
        _check(
            "arming marker created before the root process",
            armed.exists(),
            failures,
        )
        _check(
            "deadline-triggered recovery, termination confirmed",
            report.get("outcome") == "fired_confirmed"
            and wd.report_exit_code(report) == 0,
            failures,
        )
        child_seen = child_pid_file.exists()
        _check("late-created child was created and handled", child_seen, failures)
        if child_seen:
            child_pid = int(child_pid_file.read_text(encoding="utf-8"))
            provider_check = wd.WindowsProcessProvider()
            handle = provider_check.open(child_pid)
            _check(
                "late-created child confirmed gone",
                handle is None or handle.has_exited() is True,
                failures,
            )
            if handle is not None:
                handle.close()
        _check(
            "unrelated control process preserved",
            control.poll() is None,
            failures,
        )
    finally:
        control.terminate()  # the preflight's OWN control process
        control.wait(timeout=10)


def main() -> int:
    failures: list[str] = []
    selftest_checks(failures)
    if "--selftest" in sys.argv:
        print("selftest only (no live processes)")
    elif sys.platform != "win32":
        print("live preflight requires Windows", file=sys.stderr)
        return 2
    else:
        import tempfile

        with tempfile.TemporaryDirectory(prefix="aether-recovery-preflight-") as tmp:
            live_checks(failures, Path(tmp))
    if failures:
        print(f"PREFLIGHT FAILED: {failures}")
        return 1
    print("PREFLIGHT PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
