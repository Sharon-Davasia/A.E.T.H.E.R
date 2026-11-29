"""A3: external recovery watchdog targeting logic (non-effectful).

The watchdog's decide/verify/run logic is exercised against fake
process providers: exact process-instance matching (PID + creation
token + full image path), PID-reuse rejection, disarm behavior,
deadline firing on verified targets only, and manifest validation.
No process is ever terminated by these tests.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest


def _load_module():  # type: ignore[no-untyped-def]
    tool = Path(__file__).resolve().parents[2] / "tools" / "windows_input_safety_watchdog.py"
    spec = importlib.util.spec_from_file_location("input_safety_watchdog", tool)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    import sys

    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


wd = _load_module()


class FakeProvider:
    def __init__(self, processes: list[object]) -> None:
        self.processes = list(processes)
        self.terminated: list[int] = []

    def list_processes(self) -> list[object]:
        return list(self.processes)

    def terminate(self, pid: int) -> bool:
        self.terminated.append(pid)
        self.processes = [p for p in self.processes if p.pid != pid]  # type: ignore[attr-defined]
        return True


ENTRY = wd.ManifestEntry(pid=42, image_path=r"C:\synthetic\python.exe", creation_token="1000")
MATCH = wd.ProcessInfo(pid=42, image_path=r"C:\synthetic\python.exe", creation_token="1000")


def test_exact_instance_matches() -> None:
    assert wd.decide_targets([ENTRY], [MATCH]) == [MATCH]


def test_pid_reuse_never_matches() -> None:
    reused = wd.ProcessInfo(pid=42, image_path=r"C:\synthetic\python.exe", creation_token="2000")
    assert wd.decide_targets([ENTRY], [reused]) == []


def test_path_or_pid_mismatch_never_matches() -> None:
    other_path = wd.ProcessInfo(pid=42, image_path=r"C:\other\python.exe", creation_token="1000")
    other_pid = wd.ProcessInfo(pid=43, image_path=r"C:\synthetic\python.exe", creation_token="1000")
    assert wd.decide_targets([ENTRY], [other_path, other_pid]) == []


def test_verify_is_non_effectful() -> None:
    provider = FakeProvider([MATCH])
    watchdog = wd.Watchdog(
        provider=provider, entries=[ENTRY], deadline_seconds=60, disarm_file=Path("x.disarm")
    )
    assert watchdog.verify() == [MATCH]
    assert provider.terminated == []


def test_disarm_prevents_any_termination(tmp_path: Path) -> None:
    provider = FakeProvider([MATCH])
    disarm = tmp_path / "run.disarm"
    disarm.write_text("", encoding="utf-8")
    watchdog = wd.Watchdog(
        provider=provider,
        entries=[ENTRY],
        deadline_seconds=0.05,
        disarm_file=disarm,
        poll_seconds=0.01,
    )
    assert watchdog.run()["outcome"] == "disarmed"
    assert provider.terminated == []


def test_deadline_fires_only_on_verified_instances(tmp_path: Path) -> None:
    reused = wd.ProcessInfo(pid=42, image_path=r"C:\synthetic\python.exe", creation_token="2000")
    provider = FakeProvider([reused])
    watchdog = wd.Watchdog(
        provider=provider,
        entries=[ENTRY],
        deadline_seconds=0.05,
        disarm_file=tmp_path / "run.disarm",
        poll_seconds=0.01,
    )
    # The only live process with the registered PID is a reused-PID
    # stranger: the run completes without terminating anything.
    assert watchdog.run()["outcome"] == "completed"
    assert provider.terminated == []

    provider2 = FakeProvider([MATCH])
    watchdog2 = wd.Watchdog(
        provider=provider2,
        entries=[ENTRY],
        deadline_seconds=0.05,
        disarm_file=tmp_path / "run2.disarm",
        poll_seconds=0.01,
    )
    report = watchdog2.run()
    assert report["outcome"] == "fired"
    assert report["terminated"] == [42]
    assert report["confirmed_gone"] == [42]
    assert provider2.terminated == [42]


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
