"""Bounded external recovery watchdog for Phase 3 native safety runs.

This is the executable dead-man recovery mechanism for the N3
Stage A/B verification procedure. It is completely independent of
AETHER: a standalone process, started by the operator from a
separate shell BEFORE the synthetic runtime starts, with a hard
deadline. If the operator does not disarm it in time (which they
can only do while their input is healthy), it terminates ONLY the
pre-registered synthetic test processes - each verified by PID +
process creation identity + full image path, so a reused PID or a
same-named unrelated process is never touched. It never opens any
storage or database, needs no administrator privileges, and makes
no Windows security changes.

Manifest (JSON), prepared and reviewed before the run:

    {
      "processes": [
        {"pid": 1234,
         "image_path": "C:\\\\path\\\\to\\\\synthetic\\\\python.exe",
         "creation_token": "133500000000000000"}
      ]
    }

The creation token is the process creation FILETIME as a decimal
string, captured at registration time (immediately after each
synthetic process starts). PID reuse is therefore detected: a
later, unrelated process that happens to inherit the PID has a
different creation token and is not a target.

Usage:

    # non-effectful targeting verification (terminates nothing):
    python tools/windows_input_safety_watchdog.py verify --manifest run.json

    # armed run (terminates verified targets only at the deadline
    # or not at all when disarmed in time):
    python tools/windows_input_safety_watchdog.py run \
        --manifest run.json --deadline-seconds 600 \
        --disarm-file run.disarm

Disarming is creating the disarm file (any shell, e.g. `type nul >
run.disarm` on Windows). The watchdog polls the disarm file and
the target liveness; it exits "disarmed" without terminating
anything, "completed" when all verified targets already exited on
their own, or "fired" after terminating the verified targets at
the deadline.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True, slots=True)
class ProcessInfo:
    pid: int
    image_path: str
    creation_token: str


@dataclass(frozen=True, slots=True)
class ManifestEntry:
    pid: int
    image_path: str
    creation_token: str


class ProcessProvider(Protocol):
    def list_processes(self) -> list[ProcessInfo]: ...

    def terminate(self, pid: int) -> bool: ...


def _normalize_path(value: str) -> str:
    return value.replace("/", "\\").rstrip("\\").casefold()


def load_manifest(path: Path) -> list[ManifestEntry]:
    """Load and strictly validate a watchdog manifest."""
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError("watchdog manifest unreadable") from exc
    if not isinstance(raw, dict) or not isinstance(raw.get("processes"), list):
        raise TypeError("watchdog manifest malformed")
    entries: list[ManifestEntry] = []
    for item in raw["processes"]:
        if not isinstance(item, dict):
            raise TypeError("watchdog manifest entry malformed")
        pid = item.get("pid")
        image = item.get("image_path")
        token = item.get("creation_token")
        if (
            not isinstance(pid, int)
            or isinstance(pid, bool)
            or pid <= 0
            or not isinstance(image, str)
            or not image
            or not isinstance(token, str)
            or not token
        ):
            raise TypeError("watchdog manifest entry malformed")
        entries.append(ManifestEntry(pid=pid, image_path=image, creation_token=token))
    if not entries:
        raise ValueError("watchdog manifest has no processes")
    return entries


def decide_targets(
    entries: list[ManifestEntry], current: list[ProcessInfo]
) -> list[ProcessInfo]:
    """Exact process-instance matching: PID + creation + full path.

    A reused PID (different creation token) never matches; a
    same-path process under a different PID never matches; an
    unrelated process never matches. Only verified synthetic-tree
    instances are ever returned.
    """
    by_pid = {process.pid: process for process in current}
    targets: list[ProcessInfo] = []
    for entry in entries:
        candidate = by_pid.get(entry.pid)
        if candidate is None:
            continue
        if candidate.creation_token != entry.creation_token:
            continue  # PID was reused by a different process instance
        if _normalize_path(candidate.image_path) != _normalize_path(entry.image_path):
            continue
        targets.append(candidate)
    return targets


class Watchdog:
    """Bounded dead-man watchdog over a verified manifest."""

    def __init__(
        self,
        *,
        provider: ProcessProvider,
        entries: list[ManifestEntry],
        deadline_seconds: float,
        disarm_file: Path,
        poll_seconds: float = 2.0,
        monotonic: object = time.monotonic,
        sleep: object = time.sleep,
    ) -> None:
        if deadline_seconds <= 0:
            raise ValueError("watchdog deadline must be positive")
        self._provider = provider
        self._entries = entries
        self._deadline = deadline_seconds
        self._disarm_file = Path(disarm_file)
        self._poll = poll_seconds
        self._monotonic = monotonic  # type: ignore[assignment]
        self._sleep = sleep  # type: ignore[assignment]

    def verify(self) -> list[ProcessInfo]:
        """Non-effectful: which registered instances are live now."""
        return decide_targets(self._entries, self._provider.list_processes())

    def run(self) -> dict[str, object]:
        started = self._monotonic()  # type: ignore[operator]
        while True:
            if self._disarm_file.exists():
                return {"outcome": "disarmed", "terminated": []}
            live = self.verify()
            if not live:
                return {"outcome": "completed", "terminated": []}
            if self._monotonic() - started >= self._deadline:  # type: ignore[operator]
                break
            self._sleep(self._poll)  # type: ignore[operator]
        # Deadline reached undisposed: terminate ONLY the verified
        # instances (re-decided at fire time), then confirm.
        terminated: list[int] = []
        for target in self.verify():
            if self._provider.terminate(target.pid):
                terminated.append(target.pid)
        remaining = {p.pid for p in self.verify()}
        return {
            "outcome": "fired",
            "terminated": terminated,
            "confirmed_gone": [pid for pid in terminated if pid not in remaining],
        }


class WindowsProcessProvider:  # pragma: no cover - exercised only on Windows
    """Real process provider via bounded Win32 queries (no psutil)."""

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise RuntimeError("watchdog process provider requires Windows")
        import ctypes

        self._ctypes = ctypes
        kernel32 = ctypes.windll.kernel32
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.OpenProcess.argtypes = [ctypes.c_uint, ctypes.c_int, ctypes.c_uint]
        kernel32.CloseHandle.restype = ctypes.c_int
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.GetProcessTimes.restype = ctypes.c_int
        kernel32.GetProcessTimes.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_ulonglong),
            ctypes.POINTER(ctypes.c_ulonglong),
            ctypes.POINTER(ctypes.c_ulonglong),
            ctypes.POINTER(ctypes.c_ulonglong),
        ]
        kernel32.QueryFullProcessImageNameW.restype = ctypes.c_int
        kernel32.QueryFullProcessImageNameW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint,
            ctypes.c_wchar_p,
            ctypes.POINTER(ctypes.c_uint),
        ]
        kernel32.TerminateProcess.restype = ctypes.c_int
        kernel32.TerminateProcess.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        self._kernel32 = kernel32

    def _open(self, pid: int, access: int) -> object:
        return self._kernel32.OpenProcess(access, 0, pid)

    def _describe(self, pid: int) -> ProcessInfo | None:
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        handle = self._open(pid, PROCESS_QUERY_LIMITED_INFORMATION)
        if not handle:
            return None
        try:
            ctypes = self._ctypes
            creation = ctypes.c_ulonglong(0)
            other = ctypes.c_ulonglong(0)
            if not self._kernel32.GetProcessTimes(
                handle,
                ctypes.byref(creation),
                ctypes.byref(other),
                ctypes.byref(other),
                ctypes.byref(other),
            ):
                return None
            buffer = ctypes.create_unicode_buffer(1024)
            size = ctypes.c_uint(len(buffer))
            if not self._kernel32.QueryFullProcessImageNameW(
                handle, 0, buffer, ctypes.byref(size)
            ):
                return None
            return ProcessInfo(
                pid=pid, image_path=buffer.value, creation_token=str(creation.value)
            )
        finally:
            self._kernel32.CloseHandle(handle)

    def list_processes(self) -> list[ProcessInfo]:
        import subprocess

        # Bounded PID enumeration via tasklist CSV (image names are
        # NOT trusted; every candidate is re-described by handle).
        output = subprocess.run(
            ["tasklist", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        ).stdout
        processes: list[ProcessInfo] = []
        for line in output.splitlines():
            parts = [part.strip('"') for part in line.split('","')]
            if len(parts) < 2:
                continue
            try:
                pid = int(parts[1])
            except ValueError:
                continue
            described = self._describe(pid)
            if described is not None:
                processes.append(described)
        return processes

    def terminate(self, pid: int) -> bool:
        PROCESS_TERMINATE = 0x0001
        handle = self._open(pid, PROCESS_TERMINATE)
        if not handle:
            return False
        try:
            return bool(self._kernel32.TerminateProcess(handle, 1))
        finally:
            self._kernel32.CloseHandle(handle)


def main(argv: list[str] | None = None) -> int:  # pragma: no cover - owner CLI
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["verify", "run"])
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--deadline-seconds", type=float, default=600.0)
    parser.add_argument("--disarm-file", default="watchdog.disarm")
    args = parser.parse_args(argv)
    try:
        entries = load_manifest(Path(args.manifest))
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if sys.platform != "win32":
        print("watchdog requires Windows", file=sys.stderr)
        return 2
    watchdog = Watchdog(
        provider=WindowsProcessProvider(),
        entries=entries,
        deadline_seconds=args.deadline_seconds,
        disarm_file=Path(args.disarm_file),
    )
    if args.mode == "verify":
        targets = watchdog.verify()
        for target in targets:
            print(f"verified target: pid={target.pid} image={target.image_path}")
        print(f"{len(targets)} verified synthetic process(es) currently live")
        return 0
    report = watchdog.run()
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
