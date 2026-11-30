"""A3/A5: external recovery supervisor targeting logic (non-effectful).

Identity and termination are bound to retained process handles.
Deterministic regressions cover PID reuse at the termination
boundary, late-created children, inaccessible identity (never a
confirmed exit), failed termination, bounded deadlines, and
genuine pre-launch arming (the supervisor launches the runtime
itself, after writing its ready marker). No real process is ever
terminated by these tests.
"""

from __future__ import annotations

import importlib.util
import json
import math
import sys
from pathlib import Path

import pytest


def _load_module():  # type: ignore[no-untyped-def]
    tool = Path(__file__).resolve().parents[2] / "tools" / "windows_input_safety_watchdog.py"
    spec = importlib.util.spec_from_file_location("input_safety_watchdog", tool)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


wd = _load_module()

ROOT_INFO = wd.ProcessInfo(pid=10, image_path=r"C:\synthetic\python.exe", creation_token="1000")
CHILD_INFO = wd.ProcessInfo(pid=11, image_path=r"C:\synthetic\fixture.exe", creation_token="1001")


class FakeHandle:
    def __init__(self, provider: FakeProvider, pid: int) -> None:
        self._provider = provider
        self._pid = pid
        self.terminate_calls = 0
        self.closed = False

    @property
    def pid(self) -> int:
        return self._pid

    def describe(self):  # type: ignore[no-untyped-def]
        return self._provider.describe(self._pid)

    def has_exited(self):  # type: ignore[no-untyped-def]
        return self._provider.has_exited(self._pid)

    def terminate(self) -> bool:
        self.terminate_calls += 1
        return self._provider.terminate(self._pid)

    def wait_confirmed(self, timeout_seconds: float):  # type: ignore[no-untyped-def]
        return self._provider.wait_confirmed(self._pid)

    def close(self) -> None:
        self.closed = True


class FakeProvider:
    """Fake process table. `describe_override` simulates identity
    changing at the termination boundary; `inaccessible` simulates
    processes whose identity/state cannot be read."""

    def __init__(self) -> None:
        self.processes: dict[int, dict[str, object]] = {}
        self.inaccessible: set[int] = set()
        self.describe_override: dict[int, object] = {}
        self.terminate_fails: set[int] = set()
        self.launch_calls: list[list[str]] = []
        self.launch_exited = False
        self.events: list[str] = []
        self.next_pid = 10
        self.wait_unconfirmed: set[int] = set()
        self.terminated: list[int] = []
        self.containment_active_count: int | None = 0
        self.containment_terminated = False
        self.snapshots_error: Exception | None = None
        self.on_launch = None  # type: ignore[var-annotated]
        self.ready_probe: Path | None = None
        self.ready_existed_at_launch: bool | None = None

    # -- fixture helpers --
    def add(self, info, parent_pid: int = 0, *, exited: bool = False):  # type: ignore[no-untyped-def]
        self.processes[info.pid] = {"info": info, "parent": parent_pid, "exited": exited}
        return FakeHandle(self, info.pid)

    # -- provider protocol --
    def launch(self, argv: list[str]):  # type: ignore[no-untyped-def]
        self.events.append("launch")
        self.launch_calls.append(list(argv))
        if self.ready_probe is not None:
            self.ready_existed_at_launch = self.ready_probe.exists()
        if self.on_launch is not None:
            self.on_launch()
        pid = self.next_pid
        info = wd.ProcessInfo(pid=pid, image_path=r"C:\synthetic\python.exe", creation_token="1000")
        return self.add(info, exited=self.launch_exited)

    def open(self, pid: int):  # type: ignore[no-untyped-def]
        if pid not in self.processes:
            return None
        return FakeHandle(self, pid)

    def snapshots(self):  # type: ignore[no-untyped-def]
        if self.snapshots_error is not None:
            raise self.snapshots_error
        return [
            wd.TreeSnapshot(
                pid=pid,
                parent_pid=int(record["parent"]),  # type: ignore[arg-type]
                info=None if pid in self.inaccessible else record["info"],  # type: ignore[arg-type]
            )
            for pid, record in self.processes.items()
            if not record["exited"]
        ]

    # -- handle backend --
    def describe(self, pid: int):  # type: ignore[no-untyped-def]
        if pid in self.describe_override:
            return self.describe_override[pid]
        if pid in self.inaccessible or pid not in self.processes:
            return None
        return self.processes[pid]["info"]

    def has_exited(self, pid: int):  # type: ignore[no-untyped-def]
        if pid in self.inaccessible or pid not in self.processes:
            return None
        return bool(self.processes[pid]["exited"])

    def terminate(self, pid: int) -> bool:
        if pid in self.terminate_fails or pid not in self.processes:
            return False
        self.terminated.append(pid)
        self.processes[pid]["exited"] = True
        return True

    def wait_confirmed(self, pid: int):  # type: ignore[no-untyped-def]
        if pid in self.wait_unconfirmed or pid in self.inaccessible:
            return None
        if pid not in self.processes:
            return None
        return bool(self.processes[pid]["exited"])

    # -- containment (Job Object analogue) --
    def containment_active(self):  # type: ignore[no-untyped-def]
        return self.containment_active_count

    def terminate_containment(self) -> bool:
        self.containment_terminated = True
        self.containment_active_count = 0
        return True

    def release_containment(self) -> None:
        pass


def _supervisor(provider: FakeProvider, tmp_path: Path, deadline: float = 0.2):  # type: ignore[no-untyped-def]
    return wd.Supervisor(
        provider=provider,
        deadline_seconds=deadline,
        disarm_file=tmp_path / "run.disarm",
        ready_file=tmp_path / "run.armed",
        poll_seconds=0.05,
    )


def test_deadlines_are_finite_positive_and_bounded() -> None:
    for bad in (0, -1, math.inf, math.nan, wd.MAX_DEADLINE_SECONDS + 1):
        with pytest.raises((ValueError, TypeError)):
            wd.validate_deadline(bad)  # type: ignore[arg-type]
    assert wd.validate_deadline(600) == 600.0


def test_genuine_pre_launch_arming_launches_runtime_itself(tmp_path: Path) -> None:
    provider = FakeProvider()
    ready = tmp_path / "run.armed"
    supervisor = _supervisor(provider, tmp_path, deadline=5)
    # Nothing is running and no identities exist yet; the supervisor
    # arms (ready marker) BEFORE launching the root itself.
    assert not ready.exists()
    assert provider.launch_calls == []
    # Root exits immediately in this fake, so the run completes.
    provider.launch_exited = True
    report = supervisor.run(["python", "runtime.py"])
    assert provider.launch_calls == [["python", "runtime.py"]]
    assert ready.exists(), "arming marker must be written before/at launch"
    assert report["outcome"] in {"completed", "disarmed"}
    assert wd.report_exit_code(report) == 0


def test_preexisting_disarm_marker_is_rejected_before_launch(tmp_path: Path) -> None:
    # W1: a stale/pre-existing disarm marker is unsafe - nothing launches.
    provider = FakeProvider()
    (tmp_path / "run.disarm").write_text("", encoding="utf-8")
    supervisor = _supervisor(provider, tmp_path, deadline=5)
    with pytest.raises(ValueError):
        supervisor.run(["python", "runtime.py"])
    assert provider.launch_calls == []
    assert provider.terminated == []


def test_preexisting_ready_marker_is_rejected_before_launch(tmp_path: Path) -> None:
    provider = FakeProvider()
    (tmp_path / "run.armed").write_text("stale", encoding="utf-8")
    supervisor = _supervisor(provider, tmp_path, deadline=5)
    with pytest.raises(ValueError):
        supervisor.run(["python", "runtime.py"])
    assert provider.launch_calls == []


def test_disarm_during_run_prevents_any_termination(tmp_path: Path) -> None:
    provider = FakeProvider()
    supervisor = _supervisor(provider, tmp_path, deadline=5)
    provider.on_launch = lambda: (tmp_path / "run.disarm").write_text("", encoding="utf-8")
    report = supervisor.run(["python", "runtime.py"])
    assert report["outcome"] == "disarmed"
    assert provider.processes[10]["exited"] is False  # type: ignore[index]
    assert provider.terminated == []


def test_pid_reuse_at_termination_boundary_is_refused(tmp_path: Path) -> None:
    provider = FakeProvider()
    supervisor = _supervisor(provider, tmp_path)
    handle = provider.add(ROOT_INFO)
    assert supervisor._track(handle) is True
    # At fire time the SAME pid resolves to a different process
    # instance (reused PID): termination must be refused and the
    # outcome unconfirmed (nonzero).
    provider.describe_override[10] = wd.ProcessInfo(
        pid=10, image_path=r"C:\synthetic\python.exe", creation_token="9999"
    )
    report = supervisor.fire()
    assert report["outcome"] == "fired_unconfirmed"
    assert report["refused_identity"] == [10]
    assert handle.terminate_calls == 0, "an unverified instance must never be terminated"
    assert wd.report_exit_code(report) != 0


def test_late_created_child_is_discovered_and_terminated(tmp_path: Path) -> None:
    provider = FakeProvider()
    supervisor = _supervisor(provider, tmp_path)
    root = provider.add(ROOT_INFO)
    assert supervisor._track(root) is True
    # Child created AFTER the root launch / initial tracking.
    provider.add(CHILD_INFO, parent_pid=10)
    report = supervisor.fire()  # fire performs a final discovery sweep
    assert report["outcome"] == "fired_confirmed"
    assert sorted(report["terminated"]) == [10, 11]
    assert provider.processes[11]["exited"] is True
    assert wd.report_exit_code(report) == 0


def test_inaccessible_identity_is_never_confirmed_exit(tmp_path: Path) -> None:
    provider = FakeProvider()
    supervisor = _supervisor(provider, tmp_path)
    root = provider.add(ROOT_INFO)
    assert supervisor._track(root) is True
    provider.add(CHILD_INFO, parent_pid=10)
    provider.inaccessible.add(11)  # child identity/state unreadable
    report = supervisor.fire()
    # The inaccessible child is not terminated and the cleanup is
    # NOT confirmed - unknown is never reported as safely gone.
    assert report["outcome"] == "fired_unconfirmed"
    assert 11 in report["unconfirmed"]  # type: ignore[operator]
    assert provider.processes[11]["exited"] is False
    assert wd.report_exit_code(report) != 0


def test_failed_termination_is_unconfirmed_and_nonzero(tmp_path: Path) -> None:
    provider = FakeProvider()
    supervisor = _supervisor(provider, tmp_path)
    root = provider.add(ROOT_INFO)
    assert supervisor._track(root) is True
    provider.terminate_fails.add(10)
    report = supervisor.fire()
    assert report["outcome"] == "fired_unconfirmed"
    assert report["failed"] == [10]
    assert wd.report_exit_code(report) != 0


def test_exact_instance_matching_unchanged() -> None:
    entry = wd.ManifestEntry(pid=42, image_path=r"C:\s\p.exe", creation_token="1000")
    match = wd.ProcessInfo(pid=42, image_path=r"C:\s\p.exe", creation_token="1000")
    reused = wd.ProcessInfo(pid=42, image_path=r"C:\s\p.exe", creation_token="2000")
    assert wd.decide_targets([entry], [match]) == [match]
    assert wd.decide_targets([entry], [reused]) == []


def test_manifest_validation_rejects_malformed(tmp_path: Path) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"processes": [{"pid": "42"}]}), encoding="utf-8")
    with pytest.raises((ValueError, TypeError)):
        wd.load_manifest(bad)
    empty = tmp_path / "empty.json"
    empty.write_text(json.dumps({"processes": []}), encoding="utf-8")
    with pytest.raises((ValueError, TypeError)):
        wd.load_manifest(empty)
    good = tmp_path / "good.json"
    good.write_text(
        json.dumps(
            {"processes": [{"pid": 42, "image_path": r"C:\s\p.exe", "creation_token": "1"}]}
        ),
        encoding="utf-8",
    )
    assert wd.load_manifest(good)[0].pid == 42


# ---------------------------------------------------------------- W1 CLI


def test_cli_supervise_parses_options_and_command(tmp_path: Path) -> None:
    request = wd.parse_cli(
        [
            "supervise",
            "--deadline-seconds",
            "12.5",
            "--disarm-file",
            str(tmp_path / "a.disarm"),
            "--ready-file",
            str(tmp_path / "a.armed"),
            "--",
            "python",
            "runtime.py",
            "--runtime-flag",
            "value",
        ]
    )
    assert request.mode == "supervise"
    assert request.deadline_seconds == 12.5
    assert request.disarm_file == tmp_path / "a.disarm"
    assert request.ready_file == tmp_path / "a.armed"
    # Supervisor options are NOT swallowed into the command, and
    # runtime options after -- are NOT parsed as supervisor options.
    assert request.command == ("python", "runtime.py", "--runtime-flag", "value")


def test_cli_verify_and_run_parse(tmp_path: Path) -> None:
    manifest = tmp_path / "m.json"
    for mode in ("verify", "run"):
        request = wd.parse_cli([mode, "--manifest", str(manifest), "--deadline-seconds", "30"])
        assert request.mode == mode
        assert request.manifest == manifest
        assert request.deadline_seconds == 30.0


def test_cli_rejects_invalid_supervise_requests(tmp_path: Path) -> None:
    with pytest.raises(SystemExit):  # no '--' separator
        wd.parse_cli(["supervise", "--deadline-seconds", "5", "python", "x.py"])
    with pytest.raises(SystemExit):  # empty runtime command
        wd.parse_cli(["supervise", "--", "--deadline-seconds", "5"])
    with pytest.raises(SystemExit):  # option token as the executable
        wd.parse_cli(["supervise", "--", "--python"])
    with pytest.raises(SystemExit):  # unbounded deadline
        wd.parse_cli(["supervise", "--deadline-seconds", "99999", "--", "python", "x.py"])
    stale = tmp_path / "stale.disarm"
    stale.write_text("", encoding="utf-8")
    with pytest.raises(SystemExit):  # pre-existing disarm marker
        wd.parse_cli(["supervise", "--disarm-file", str(stale), "--", "python", "x.py"])
    armed = tmp_path / "stale.armed"
    armed.write_text("", encoding="utf-8")
    with pytest.raises(SystemExit):  # reused arming-marker destination
        wd.parse_cli(
            [
                "supervise",
                "--disarm-file",
                str(tmp_path / "d"),
                "--ready-file",
                str(armed),
                "--",
                "python",
                "x.py",
            ]
        )


def test_main_supervise_verify_and_run_with_fake_provider(tmp_path: Path) -> None:
    # supervise: the actual CLI entry point, supervisor-launched root.
    provider = FakeProvider()
    provider.launch_exited = True
    provider.ready_probe = tmp_path / "m.armed"
    code = wd.main(
        [
            "supervise",
            "--deadline-seconds",
            "5",
            "--disarm-file",
            str(tmp_path / "m.disarm"),
            "--ready-file",
            str(tmp_path / "m.armed"),
            "--",
            "python",
            "runtime.py",
        ],
        provider=provider,
    )
    assert code == 0
    assert provider.launch_calls == [["python", "runtime.py"]]
    assert provider.ready_existed_at_launch is True

    # verify: non-effectful; run: retained-handle deadline recovery.
    provider2 = FakeProvider()
    provider2.add(ROOT_INFO)
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "processes": [
                    {
                        "pid": 10,
                        "image_path": ROOT_INFO.image_path,
                        "creation_token": ROOT_INFO.creation_token,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    assert wd.main(["verify", "--manifest", str(manifest)], provider=provider2) == 0
    assert provider2.terminated == []
    code = wd.main(
        [
            "run",
            "--manifest",
            str(manifest),
            "--deadline-seconds",
            "0.2",
            "--disarm-file",
            str(tmp_path / "r.disarm"),
        ],
        provider=provider2,
    )
    assert code == 0
    assert provider2.terminated == [10]
    # Pre-existing disarm marker at the CLI: refused, exit 2.
    stale_disarm = tmp_path / "stale.disarm"
    stale_disarm.write_text("", encoding="utf-8")
    assert (
        wd.main(
            [
                "run",
                "--manifest",
                str(manifest),
                "--disarm-file",
                str(stale_disarm),
            ],
            provider=provider2,
        )
        == 2
    )


# ---------------------------------------------------------------- W2 ABI


def test_enumeration_error_contract() -> None:
    assert wd.enumeration_step(True, 0) == "entry"
    assert wd.enumeration_step(False, wd.ERROR_NO_MORE_FILES) == "done"
    assert wd.enumeration_step(False, 5) == "error"
    assert wd.handle_is_invalid(0)
    assert wd.handle_is_invalid(wd.invalid_handle_value())
    assert not wd.handle_is_invalid(1234)


class _FakeKernel32:
    def __init__(self, *, snapshot: int = 4321, first_error: int = 0) -> None:
        self._snapshot = snapshot
        self._first_error = first_error
        self.closed: list[int] = []
        self.last_error = 0

    def last_error_code(self) -> int:
        return self.last_error

    def CreateToolhelp32Snapshot(self, _flags: int, _pid: int) -> int:
        return self._snapshot

    def Process32FirstW(self, _snap: int, entry_ptr: object) -> int:
        import ctypes as _ctypes

        if self._first_error:
            self.last_error = self._first_error
            return 0
        entry = _ctypes.cast(entry_ptr, _ctypes.POINTER(wd._ProcessEntry32W)).contents
        entry.th32ProcessID = 77
        entry.th32ParentProcessID = 10
        return 1

    def Process32NextW(self, _snap: int, _entry_ptr: object) -> int:
        self.last_error = wd.ERROR_NO_MORE_FILES
        return 0

    def OpenProcess(self, _a: int, _b: int, _pid: int) -> int:
        return 0

    def CloseHandle(self, handle: int) -> int:
        self.closed.append(handle)
        return 1


def _windows_provider_with_kernel(kernel: _FakeKernel32):  # type: ignore[no-untyped-def]
    import ctypes as _ctypes

    provider = object.__new__(wd.WindowsProcessProvider)
    provider._kernel32 = kernel  # type: ignore[attr-defined]
    provider._ctypes = _ctypes  # type: ignore[attr-defined]
    provider._job = 0  # type: ignore[attr-defined]
    return provider


def test_snapshot_invalid_handle_raises_not_empty() -> None:
    provider = _windows_provider_with_kernel(_FakeKernel32(snapshot=wd.invalid_handle_value()))
    with pytest.raises(wd.EnumerationError):
        provider.snapshots()


def test_snapshot_enumeration_failure_raises_not_empty() -> None:
    provider = _windows_provider_with_kernel(_FakeKernel32(first_error=5))
    with pytest.raises(wd.EnumerationError):
        provider.snapshots()


def test_snapshot_clean_completion_and_entries() -> None:
    provider = _windows_provider_with_kernel(_FakeKernel32(first_error=0))
    snapshots = provider.snapshots()
    assert [(s.pid, s.parent_pid) for s in snapshots] == [(77, 10)]
    empty = _windows_provider_with_kernel(_FakeKernel32(first_error=wd.ERROR_NO_MORE_FILES))
    assert empty.snapshots() == []


# ---------------------------------------------------------------- W3 waits


def test_unconfirmed_wait_is_not_reported_as_cleanup(tmp_path: Path) -> None:
    provider = FakeProvider()
    supervisor = _supervisor(provider, tmp_path)
    root = provider.add(ROOT_INFO)
    assert supervisor._track(root) is True
    provider.wait_unconfirmed.add(10)  # termination requested, never confirmed
    report = supervisor.fire()
    assert report["terminated"] == [10]
    assert report["outcome"] == "fired_unconfirmed"
    assert 10 in report["unconfirmed"]  # type: ignore[operator]
    assert wd.report_exit_code(report) != 0


def test_deadline_starts_before_launch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    clock = {"now": 1000.0}
    monkeypatch.setattr(wd.time, "monotonic", lambda: clock["now"])
    monkeypatch.setattr(wd.time, "sleep", lambda _s: None)
    provider = FakeProvider()
    provider.on_launch = lambda: clock.__setitem__("now", clock["now"] + 10.0)
    supervisor = _supervisor(provider, tmp_path, deadline=0.2)
    report = supervisor.run(["python", "runtime.py"])
    # Launch itself consumed the deadline: recovery fires immediately.
    assert report["outcome"] == "fired_confirmed"
    assert provider.terminated == [10]


def test_supervisor_error_recovers_and_reports_unresolved(tmp_path: Path) -> None:
    provider = FakeProvider()
    provider.snapshots_error = RuntimeError("enumeration blew up")
    supervisor = _supervisor(provider, tmp_path, deadline=5)
    report = supervisor.run(["python", "runtime.py"])
    assert report["outcome"] == "supervisor_error"
    assert provider.processes[10]["exited"] is True  # emergency recovery ran
    assert wd.report_exit_code(report) != 0


# ---------------------------------------------------------------- W4 membership


def test_child_attachment_requires_snapshot_identity_match(tmp_path: Path) -> None:
    provider = FakeProvider()
    supervisor = _supervisor(provider, tmp_path)
    root = provider.add(ROOT_INFO)
    assert supervisor._track(root) is True
    provider.add(CHILD_INFO, parent_pid=10)
    # The opened child's identity does NOT match the snapshot
    # identity (PID reused between enumeration and open): it must
    # never be attached and never terminated.
    provider.describe_override[11] = wd.ProcessInfo(
        pid=11, image_path=r"C:\other\unrelated.exe", creation_token="9999"
    )
    report = supervisor.fire()
    assert provider.processes[11]["exited"] is False
    assert 11 not in provider.terminated
    assert 11 in report["unconfirmed"]  # type: ignore[operator]
    assert report["outcome"] == "fired_unconfirmed"


def test_containment_backstop_covers_undiscovered_processes(tmp_path: Path) -> None:
    provider = FakeProvider()
    supervisor = _supervisor(provider, tmp_path)
    root = provider.add(ROOT_INFO)
    assert supervisor._track(root) is True
    provider.containment_active_count = 1  # a descendant polling never saw
    report = supervisor.fire()
    assert provider.containment_terminated is True
    assert report["containment_terminated"] is True
    assert report["outcome"] == "fired_confirmed"


def test_containment_unknown_is_unconfirmed(tmp_path: Path) -> None:
    provider = FakeProvider()
    supervisor = _supervisor(provider, tmp_path)
    root = provider.add(ROOT_INFO)
    assert supervisor._track(root) is True
    provider.containment_active_count = None  # job accounting unreadable
    report = supervisor.fire()
    assert report["outcome"] == "fired_unconfirmed"
    assert wd.report_exit_code(report) != 0
