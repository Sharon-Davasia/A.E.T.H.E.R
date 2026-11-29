"""Bounded external recovery supervisor for Phase 3 native safety runs.

This is the executable dead-man recovery mechanism for the Stage A
verification procedure. It is completely independent of AETHER and
is genuinely armed BEFORE the controlled runtime starts, because
the supervisor itself launches the runtime root:

    python tools/windows_input_safety_watchdog.py supervise \
        --deadline-seconds 600 --disarm-file run.disarm \
        --ready-file run.armed -- <runtime command...>

The supervisor writes the ready file first (that file is the
arming proof the procedure waits for), then launches the root
process and RETAINS its process handle. It polls for child
processes of the tracked tree - including children created after
launch - opens each one, verifies its exact process-instance
identity (PID + process creation FILETIME + full image path)
through the retained handle, and keeps that handle. At the
deadline it terminates ONLY through retained, re-verified handles:
identity is re-read through the same handle immediately before
termination, so PID reuse between verification and termination
cannot redirect termination to an unrelated process. A process
whose identity is inaccessible or no longer matches is never
terminated and is reported as unconfirmed - unknown state is never
reported as a confirmed exit. Failed termination or any
unconfirmed cleanup yields a nonzero exit code.

Why not a Windows Job Object: containing the tree in an external
job from creation would require assigning the runtime root (and,
in the desktop case, an Electron/Chromium process tree that
creates its own job objects and breakaway children) to the
supervisor's job. That compatibility cannot be verified from the
available non-native evidence, and a job assignment failure or a
breakaway child would silently defeat containment. The retained-
handle supervisor needs no job assignment, no administrator
privileges, and no Windows security changes; its residual limit
is polling-based child discovery, mitigated by a final discovery
sweep at fire time and by reporting any undiscovered/unknown
remainder as unconfirmed failure rather than success.

The manifest ``verify`` mode remains available as a non-effectful
targeting check for already-registered process identities; it
terminates nothing. Manifest ``run`` mode is retained for
completeness and uses the same retained-handle termination path,
but the Stage A procedure uses ``supervise`` because only it can
be armed before the runtime exists.

Deadlines are finite, positive, and bounded by
MAX_DEADLINE_SECONDS. Disarming is creating the disarm file (from
any shell the operator can still use). The supervisor never opens
any AETHER storage or database.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

MAX_DEADLINE_SECONDS = 14_400.0  # never longer than the 4h authorization ceiling
MIN_POLL_SECONDS = 0.05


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


@dataclass(frozen=True, slots=True)
class TreeSnapshot:
    """One enumerated process: identity may be inaccessible."""

    pid: int
    parent_pid: int
    info: ProcessInfo | None  # None = unknown/inaccessible, never "gone"


class ProcessHandle(Protocol):
    """A retained OS process handle: identity and termination are
    bound to the exact process object the handle was opened for."""

    @property
    def pid(self) -> int: ...

    def describe(self) -> ProcessInfo | None:
        """Identity read THROUGH this handle; None = unknown."""
        ...

    def has_exited(self) -> bool | None:
        """True/False from the handle; None = unknown."""
        ...

    def terminate(self) -> bool: ...

    def close(self) -> None: ...


class ProcessProvider(Protocol):
    def launch(self, argv: list[str]) -> ProcessHandle: ...

    def open(self, pid: int) -> ProcessHandle | None: ...

    def snapshots(self) -> list[TreeSnapshot]: ...


def validate_deadline(value: float) -> float:
    """Deadlines are finite, positive, and bounded."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError("watchdog deadline must be a number")
    deadline = float(value)
    if not math.isfinite(deadline) or deadline <= 0 or deadline > MAX_DEADLINE_SECONDS:
        raise ValueError("watchdog deadline must be finite, positive and bounded")
    return deadline


def _normalize_path(value: str) -> str:
    return value.replace("/", "\\").rstrip("\\").casefold()


def identity_matches(expected: ProcessInfo, actual: ProcessInfo | None) -> bool:
    return (
        actual is not None
        and actual.pid == expected.pid
        and actual.creation_token == expected.creation_token
        and _normalize_path(actual.image_path) == _normalize_path(expected.image_path)
    )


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
    unrelated process never matches.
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


@dataclass(slots=True)
class _Tracked:
    handle: ProcessHandle
    info: ProcessInfo
    depth: int = 0


@dataclass(slots=True)
class Supervisor:
    """Dead-man supervisor over one launched synthetic process tree.

    Armed before the runtime exists: ``run`` writes the ready file
    and only then launches the root through the provider, retaining
    the root handle for the whole run.
    """

    provider: ProcessProvider
    deadline_seconds: float
    disarm_file: Path
    ready_file: Path | None = None
    poll_seconds: float = 0.5
    _tracked: dict[int, _Tracked] = field(default_factory=dict)
    _unknown_pids: set[int] = field(default_factory=set)

    def __post_init__(self) -> None:
        self.deadline_seconds = validate_deadline(self.deadline_seconds)
        if self.poll_seconds < MIN_POLL_SECONDS:
            raise ValueError("watchdog poll interval below minimum")

    # -- tracking ---------------------------------------------------

    def _track(self, handle: ProcessHandle, *, depth: int = 0) -> bool:
        info = handle.describe()
        if info is None or info.pid != handle.pid:
            self._unknown_pids.add(handle.pid)
            return False
        self._tracked[handle.pid] = _Tracked(handle=handle, info=info, depth=depth)
        self._unknown_pids.discard(handle.pid)
        return True

    def discover_children(self) -> None:
        """Attach late-created children of any tracked process.

        Children are opened and identity-verified through their own
        retained handles. A child whose identity is inaccessible is
        recorded as unknown - never as absent or exited.
        """
        known = set(self._tracked) | self._unknown_pids
        for snapshot in self.provider.snapshots():
            if snapshot.parent_pid not in self._tracked or snapshot.pid in known:
                continue
            handle = self.provider.open(snapshot.pid)
            if handle is None:
                self._unknown_pids.add(snapshot.pid)
                continue
            parent = self._tracked[snapshot.parent_pid]
            if not self._track(handle, depth=parent.depth + 1):
                handle.close()
            known.add(snapshot.pid)

    def _tree_exited(self) -> bool | None:
        """True only when every tracked handle confirms exit and no
        unknown tree member remains; None when anything is unknown."""
        unknown = bool(self._unknown_pids)
        for tracked in self._tracked.values():
            exited = tracked.handle.has_exited()
            if exited is None:
                unknown = True
            elif not exited:
                return False
        return None if unknown else True

    # -- termination --------------------------------------------------

    def fire(self) -> dict[str, object]:
        """Terminate the tracked tree through retained handles only.

        Identity is re-read through the SAME retained handle
        immediately before termination; a mismatch or inaccessible
        identity refuses termination for that process. Children are
        terminated before parents. Anything not confirmed gone -
        failed terminate, refused identity, unknown member - makes
        the outcome unconfirmed.
        """
        self.discover_children()  # final sweep for late children
        terminated: list[int] = []
        refused: list[int] = []
        failed: list[int] = []
        for pid, tracked in sorted(
            self._tracked.items(), key=lambda item: item[1].depth, reverse=True
        ):
            if tracked.handle.has_exited() is True:
                continue
            if not identity_matches(tracked.info, tracked.handle.describe()):
                refused.append(pid)  # never terminate an unverified instance
                continue
            if tracked.handle.terminate():
                terminated.append(pid)
            else:
                failed.append(pid)
        unconfirmed: list[int] = sorted(self._unknown_pids)
        for pid, tracked in self._tracked.items():
            if tracked.handle.has_exited() is not True:
                unconfirmed.append(pid)
        confirmed = not refused and not failed and not unconfirmed
        return {
            "outcome": "fired_confirmed" if confirmed else "fired_unconfirmed",
            "terminated": terminated,
            "refused_identity": refused,
            "failed": failed,
            "unconfirmed": sorted(set(unconfirmed)),
        }

    def close(self) -> None:
        for tracked in self._tracked.values():
            tracked.handle.close()
        self._tracked.clear()

    # -- main loop ----------------------------------------------------

    def run(self, argv: list[str]) -> dict[str, object]:
        if not argv:
            raise ValueError("supervisor requires a runtime command")
        # Genuine pre-launch arming: the ready marker exists BEFORE
        # the controlled runtime is launched, and this same process
        # performs the launch - no already-running identities are
        # needed from the operator.
        if self.ready_file is not None:
            self.ready_file.write_text("armed\n", encoding="utf-8")
        root = self.provider.launch(list(argv))
        if not self._track(root):
            # The root handle itself pins the process we just
            # created, but its identity is unverifiable: terminate
            # through that handle and report unconfirmed.
            root.terminate()
            self.close()
            return {
                "outcome": "launch_identity_unknown",
                "terminated": [],
                "unconfirmed": [root.pid],
            }
        started = time.monotonic()
        try:
            while True:
                if self.disarm_file.exists():
                    return {"outcome": "disarmed", "terminated": []}
                self.discover_children()
                if self._tree_exited() is True:
                    return {"outcome": "completed", "terminated": []}
                if time.monotonic() - started >= self.deadline_seconds:
                    return self.fire()
                time.sleep(self.poll_seconds)
        finally:
            self.close()


@dataclass(slots=True)
class ManifestWatchdog:
    """Manifest mode with retained-handle termination (verify/run).

    ``verify`` is non-effectful. ``run`` opens and retains a handle
    per matched entry at arm time; termination re-verifies identity
    through that same handle, closing the verify/terminate PID
    reuse race of reopening by PID.
    """

    provider: ProcessProvider
    entries: list[ManifestEntry]
    deadline_seconds: float
    disarm_file: Path
    poll_seconds: float = 0.5

    def __post_init__(self) -> None:
        self.deadline_seconds = validate_deadline(self.deadline_seconds)

    def verify(self) -> list[ProcessInfo]:
        current = [s.info for s in self.provider.snapshots() if s.info is not None]
        return decide_targets(self.entries, current)

    def run(self) -> dict[str, object]:
        supervisor = Supervisor(
            provider=self.provider,
            deadline_seconds=self.deadline_seconds,
            disarm_file=self.disarm_file,
            poll_seconds=self.poll_seconds,
        )
        matched = {target.pid: target for target in self.verify()}
        for entry in self.entries:
            if entry.pid not in matched:
                continue
            handle = self.provider.open(entry.pid)
            if handle is None:
                supervisor._unknown_pids.add(entry.pid)
                continue
            expected = ProcessInfo(
                pid=entry.pid,
                image_path=entry.image_path,
                creation_token=entry.creation_token,
            )
            if identity_matches(expected, handle.describe()):
                supervisor._tracked[entry.pid] = _Tracked(handle=handle, info=expected)
            else:
                supervisor._unknown_pids.add(entry.pid)
                handle.close()
        started = time.monotonic()
        try:
            while True:
                if self.disarm_file.exists():
                    return {"outcome": "disarmed", "terminated": []}
                if supervisor._tree_exited() is True and matched:
                    return {"outcome": "completed", "terminated": []}
                if not matched and not supervisor._unknown_pids:
                    return {"outcome": "completed", "terminated": []}
                if time.monotonic() - started >= self.deadline_seconds:
                    return supervisor.fire()
                time.sleep(self.poll_seconds)
        finally:
            supervisor.close()


def report_exit_code(report: dict[str, object]) -> int:
    """Only fully confirmed outcomes exit zero."""
    return (
        0
        if report.get("outcome") in {"disarmed", "completed", "fired_confirmed"}
        else 3
    )


class _WindowsHandle:  # pragma: no cover - exercised only on Windows
    def __init__(
        self, kernel32: object, ctypes_mod: object, pid: int, handle: int
    ) -> None:
        self._kernel32 = kernel32
        self._ctypes = ctypes_mod
        self._pid = pid
        self._handle = handle

    @property
    def pid(self) -> int:
        return self._pid

    def describe(self) -> ProcessInfo | None:
        ctypes = self._ctypes
        creation = ctypes.c_ulonglong(0)
        other = ctypes.c_ulonglong(0)
        if not self._kernel32.GetProcessTimes(  # type: ignore[attr-defined]
            self._handle,
            ctypes.byref(creation),
            ctypes.byref(other),
            ctypes.byref(other),
            ctypes.byref(other),
        ):
            return None
        buffer = ctypes.create_unicode_buffer(1024)
        size = ctypes.c_uint(len(buffer))
        if not self._kernel32.QueryFullProcessImageNameW(  # type: ignore[attr-defined]
            self._handle, 0, buffer, ctypes.byref(size)
        ):
            return None
        return ProcessInfo(
            pid=self._pid, image_path=buffer.value, creation_token=str(creation.value)
        )

    def has_exited(self) -> bool | None:
        ctypes = self._ctypes
        code = ctypes.c_uint(0)
        if not self._kernel32.GetExitCodeProcess(self._handle, ctypes.byref(code)):  # type: ignore[attr-defined]
            return None
        return code.value != 259  # STILL_ACTIVE

    def terminate(self) -> bool:
        return bool(self._kernel32.TerminateProcess(self._handle, 1))  # type: ignore[attr-defined]

    def close(self) -> None:
        if self._handle:
            self._kernel32.CloseHandle(self._handle)  # type: ignore[attr-defined]
            self._handle = 0


class WindowsProcessProvider:  # pragma: no cover - exercised only on Windows
    """Real provider: retained Win32 handles + Toolhelp tree walks."""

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
        kernel32.GetExitCodeProcess.restype = ctypes.c_int
        kernel32.GetExitCodeProcess.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_uint),
        ]
        kernel32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
        kernel32.CreateToolhelp32Snapshot.argtypes = [ctypes.c_uint, ctypes.c_uint]
        self._kernel32 = kernel32
        self._launched: list[object] = []

    def launch(self, argv: list[str]) -> ProcessHandle:
        import subprocess

        process = subprocess.Popen(argv)  # operator-supplied runtime command
        self._launched.append(process)
        # Popen retains the process handle on Windows; wrap a
        # duplicate so supervisor close() cannot invalidate Popen's
        # own bookkeeping, while identity/termination still use a
        # handle opened for this exact process instance.
        handle = self.open(process.pid)
        if handle is None:
            process.terminate()
            raise RuntimeError("launched process handle unavailable")
        return handle

    def open(self, pid: int) -> ProcessHandle | None:
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        PROCESS_TERMINATE = 0x0001
        SYNCHRONIZE = 0x00100000
        raw = self._kernel32.OpenProcess(
            PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_TERMINATE | SYNCHRONIZE, 0, pid
        )
        if not raw:
            return None
        return _WindowsHandle(self._kernel32, self._ctypes, pid, int(raw))

    def snapshots(self) -> list[TreeSnapshot]:
        ctypes = self._ctypes

        class _Entry(ctypes.Structure):
            _fields_ = [  # noqa: RUF012 - ctypes structure layout
                ("dwSize", ctypes.c_uint),
                ("cntUsage", ctypes.c_uint),
                ("th32ProcessID", ctypes.c_uint),
                ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
                ("th32ModuleID", ctypes.c_uint),
                ("cntThreads", ctypes.c_uint),
                ("th32ParentProcessID", ctypes.c_uint),
                ("pcPriClassBase", ctypes.c_long),
                ("dwFlags", ctypes.c_uint),
                ("szExeFile", ctypes.c_wchar * 260),
            ]

        TH32CS_SNAPPROCESS = 0x00000002
        snap = self._kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        result: list[TreeSnapshot] = []
        if not snap or snap == -1:
            return result
        try:
            entry = _Entry()
            entry.dwSize = ctypes.sizeof(_Entry)
            ok = self._kernel32.Process32FirstW(snap, ctypes.byref(entry))
            while ok:
                pid = int(entry.th32ProcessID)
                handle = self.open(pid)
                info = handle.describe() if handle is not None else None
                if handle is not None:
                    handle.close()
                result.append(
                    TreeSnapshot(
                        pid=pid, parent_pid=int(entry.th32ParentProcessID), info=info
                    )
                )
                ok = self._kernel32.Process32NextW(snap, ctypes.byref(entry))
        finally:
            self._kernel32.CloseHandle(snap)
        return result


def _bounded_deadline(text: str) -> float:
    try:
        return validate_deadline(float(text))
    except (TypeError, ValueError) as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def main(argv: list[str] | None = None) -> int:  # pragma: no cover - owner CLI
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["verify", "run", "supervise"])
    parser.add_argument("--manifest")
    parser.add_argument("--deadline-seconds", type=_bounded_deadline, default=600.0)
    parser.add_argument("--disarm-file", default="watchdog.disarm")
    parser.add_argument("--ready-file")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    if sys.platform != "win32":
        print("watchdog requires Windows", file=sys.stderr)
        return 2
    provider = WindowsProcessProvider()
    if args.mode == "supervise":
        command = [c for c in args.command if c != "--"]
        if not command:
            print("supervise requires a runtime command after --", file=sys.stderr)
            return 2
        supervisor = Supervisor(
            provider=provider,
            deadline_seconds=args.deadline_seconds,
            disarm_file=Path(args.disarm_file),
            ready_file=Path(args.ready_file) if args.ready_file else None,
        )
        report = supervisor.run(command)
        print(json.dumps(report, sort_keys=True))
        return report_exit_code(report)
    if not args.manifest:
        print("--manifest is required for verify/run", file=sys.stderr)
        return 2
    try:
        entries = load_manifest(Path(args.manifest))
    except (ValueError, TypeError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    watchdog = ManifestWatchdog(
        provider=provider,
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
    return report_exit_code(report)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
