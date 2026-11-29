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

    # -- fixture helpers --
    def add(self, info, parent_pid: int = 0, *, exited: bool = False):  # type: ignore[no-untyped-def]
        self.processes[info.pid] = {"info": info, "parent": parent_pid, "exited": exited}
        return FakeHandle(self, info.pid)

    # -- provider protocol --
    def launch(self, argv: list[str]):  # type: ignore[no-untyped-def]
        self.events.append("launch")
        self.launch_calls.append(list(argv))
        pid = self.next_pid
        info = wd.ProcessInfo(pid=pid, image_path=r"C:\synthetic\python.exe", creation_token="1000")
        return self.add(info, exited=self.launch_exited)

    def open(self, pid: int):  # type: ignore[no-untyped-def]
        if pid not in self.processes:
            return None
        return FakeHandle(self, pid)

    def snapshots(self):  # type: ignore[no-untyped-def]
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
        self.processes[pid]["exited"] = True
        return True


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


def test_disarm_prevents_any_termination(tmp_path: Path) -> None:
    provider = FakeProvider()
    (tmp_path / "run.disarm").write_text("", encoding="utf-8")
    supervisor = _supervisor(provider, tmp_path, deadline=5)
    report = supervisor.run(["python", "runtime.py"])
    assert report["outcome"] == "disarmed"
    assert provider.processes[10]["exited"] is False  # type: ignore[index]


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
