"""Bounded external recovery supervisor for Phase 3 native safety runs.

This is the executable dead-man recovery mechanism for the Stage A
verification procedure. It is completely independent of AETHER and
is genuinely armed BEFORE the controlled runtime starts, because
the supervisor itself launches the runtime root:

    python tools/windows_input_safety_watchdog.py supervise \
        --deadline-seconds 600 --disarm-file run.disarm \
        --ready-file run.armed -- <runtime command...>

Containment model (W4): on Windows the runtime root is created
SUSPENDED, assigned to a supervisor-owned Job Object, and only
then resumed. Processes created by a job member belong to the job
unless they break away; breakaway is not permitted by this job's
limits, so descendants - including late-created children - are
contained from creation. If assignment or resumption fails,
launch fails closed: termination is requested on the newly created
process or its dedicated job, confirmation is bounded, and local
process/thread/job handles are closed. An unconfirmed failure is
reported unresolved and nonzero; no launch failure is called clean.
Nested jobs are supported on Windows 8+; no Electron/Chromium
sandbox or security setting is changed. Electron compatibility is
therefore not assumed either way - an assignment the platform
refuses aborts the run before anything executes.

The Job Object is the authoritative Stage A process boundary.
Its private handle is non-inheritable, the launch does not inherit
handles, breakaway is not permitted, and
`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` kills members if the
supervisor exits unexpectedly. Normal completion and successful
disarm both require a confirmed zero active-process count from
Job Object accounting plus confirmation through the retained root
handle; a root that exits while a child remains cannot complete
supervision. Unknown/failed accounting is never treated as zero.

At deadline or premature disarm, the supervisor calls
`TerminateJobObject` immediately and uses one bounded recovery
budget to confirm zero active members; `WaitForSingleObject` on
the retained root handle is supplemental evidence within that
same budget. It does not terminate children individually or infer
Job membership from parent PIDs. Kill-on-close is a final
recovery backstop only, not confirmation. The deadline starts
BEFORE the runtime is launched. Launch creates the root suspended,
assigns it, validates `ResumeThread`, and fails closed with
bounded cleanup confirmation if any step fails. No Electron
sandbox or Windows security setting is changed.

The manifest ``verify`` mode remains a non-effectful targeting
check for already-registered process identities; it terminates
nothing. Manifest ``run`` retains its separate legacy targeting
path; Stage A uses only Job Object-backed ``supervise`` mode.

Deadlines are finite, positive, and bounded by
MAX_DEADLINE_SECONDS. Pre-existing disarm or ready (arming)
markers are rejected before anything launches: a stale marker is
an unsafe, reused destination. Create the disarm marker only after
normal runtime shutdown; an active or unaccountable Job Object is
terminated and the disarm is rejected with a nonzero result. The
supervisor never opens any AETHER storage or database and makes
no Windows security changes.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import math
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

MAX_DEADLINE_SECONDS = 14_400.0  # never longer than the 4h authorization ceiling
MIN_POLL_SECONDS = 0.05
CONFIRM_TIMEOUT_SECONDS = 5.0
ERROR_NO_MORE_FILES = 18
JOB_OBJECT_LIMIT_BREAKAWAY_OK = 0x00000800
JOB_OBJECT_LIMIT_SILENT_BREAKAWAY_OK = 0x00001000
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000


class EnumerationError(RuntimeError):
    """Process enumeration failed; never an empty successful snapshot."""


class ContainmentError(RuntimeError):
    """Job Object containment could not be established pre-launch.

    ``cleanup_confirmed`` is explicit on launch failures: False/None
    means the just-created synthetic process could not be confirmed
    gone, even though cleanup was attempted and all local handles
    were closed. Kill-on-close is a backstop, never proof.
    """

    def __init__(self, message: str, *, cleanup_confirmed: bool | None = None) -> None:
        super().__init__(message)
        self.cleanup_confirmed = cleanup_confirmed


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
    """A retained OS process handle: identity, termination, and
    exit confirmation are bound to the exact process object the
    handle was opened for."""

    @property
    def pid(self) -> int: ...

    def describe(self) -> ProcessInfo | None:
        """Identity read THROUGH this handle; None = unknown."""
        ...

    def has_exited(self) -> bool | None:
        """True/False from the handle; None = unknown."""
        ...

    def terminate(self) -> bool: ...

    def wait_confirmed(self, timeout_seconds: float) -> bool | None:
        """Bounded wait THROUGH this handle: True only when the
        process object is confirmed exited; None = unknown."""
        ...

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


def invalid_handle_value() -> int:
    """INVALID_HANDLE_VALUE in pointer-width representation."""
    return int(ctypes.c_void_p(-1).value or 0)


def handle_is_invalid(value: int) -> bool:
    return value == 0 or value == invalid_handle_value()


def last_error_code(kernel32: object) -> int:
    """Win32 last-error for an enumeration step. The production
    kernel32 (loaded with use_last_error=True) reports through
    ctypes.get_last_error(); test doubles expose last_error_code
    directly."""
    probe = getattr(kernel32, "last_error_code", None)
    if callable(probe):
        return int(probe())
    get_last_error = getattr(ctypes, "get_last_error", None)
    if get_last_error is None:
        raise EnumerationError("Win32 last-error API unavailable")
    return int(get_last_error())


def enumeration_step(ok: bool, last_error: int) -> str:
    """Documented Toolhelp iteration contract: a step succeeds with
    an entry, ends cleanly only on ERROR_NO_MORE_FILES, and any
    other failure is an enumeration error - never an empty success."""
    if ok:
        return "entry"
    if last_error == ERROR_NO_MORE_FILES:
        return "done"
    return "error"


def _query_job_active_processes(provider: object) -> int | None:
    """Read authoritative Job Object accounting; missing, failed,
    malformed, or negative counts are unknown, never zero."""
    probe = getattr(provider, "containment_active", None)
    if not callable(probe):
        return None
    try:
        result = probe()
    except Exception:  # noqa: BLE001 - an accounting failure is unknown
        return None
    if isinstance(result, bool) or not isinstance(result, int) or result < 0:
        return None
    return result


def _wait_for_job_and_root(
    provider: object,
    root: ProcessHandle,
    timeout_seconds: float,
) -> tuple[int | None, bool | None]:
    """Use one bounded budget to confirm an empty Job Object and the
    retained root handle. Job accounting is authoritative; the root
    wait is supplemental and uses only the remaining budget."""
    deadline = time.monotonic() + max(0.0, timeout_seconds)
    active: int | None = None
    root_confirmed: bool | None = None
    while True:
        active = _query_job_active_processes(provider)
        if active == 0:
            remaining = max(0.0, deadline - time.monotonic())
            try:
                root_confirmed = root.wait_confirmed(remaining)
            except Exception:  # noqa: BLE001 - an invalid wait is unknown
                root_confirmed = None
            # Re-read the kernel-owned boundary after the retained
            # handle wait; never infer an empty job from the root alone.
            active = _query_job_active_processes(provider)
            return active, root_confirmed
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            try:
                root_confirmed = root.wait_confirmed(0.0)
            except Exception:  # noqa: BLE001 - an invalid wait is unknown
                root_confirmed = None
            active = _query_job_active_processes(provider)
            return active, root_confirmed
        time.sleep(min(MIN_POLL_SECONDS, remaining))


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

    Armed before the runtime exists: ``run`` starts the deadline,
    writes the ready file, and only then launches the root through
    the provider, retaining the root handle for the whole run.
    """

    provider: ProcessProvider
    deadline_seconds: float
    disarm_file: Path
    ready_file: Path | None = None
    poll_seconds: float = 0.5
    _tracked: dict[int, _Tracked] = field(default_factory=dict)
    _unknown_pids: set[int] = field(default_factory=set)
    _supervised_root: ProcessHandle | None = None
    _close_errors: list[str] = field(default_factory=list)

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

        Membership is validated per process INSTANCE: the identity
        read through the newly opened child's own retained handle
        must exactly match the identity in the enumeration snapshot
        (same PID, creation token, and full image path). A snapshot
        entry whose PID was reused before the handle was opened, an
        inaccessible identity, or any mismatch is never attached
        and never terminated - it is recorded unknown.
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
            opened = handle.describe()
            if (
                snapshot.info is None
                or opened is None
                or opened.pid != snapshot.pid
                or not identity_matches(snapshot.info, opened)
            ):
                self._unknown_pids.add(snapshot.pid)
                handle.close()
                continue
            self._tracked[snapshot.pid] = _Tracked(
                handle=handle, info=opened, depth=parent.depth + 1
            )
            self._unknown_pids.discard(snapshot.pid)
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

    def _containment_active(self) -> int | None:
        """Query Job Object accounting; missing is unknown, never zero."""
        return _query_job_active_processes(self.provider)

    def _supervise_api_available(self) -> bool:
        """Stage A must fail closed unless the provider implements a
        dedicated, queryable, terminable, close-owned Job Object."""
        return all(
            callable(getattr(self.provider, name, None))
            for name in (
                "containment_active",
                "terminate_containment",
                "release_containment",
            )
        )

    # -- termination --------------------------------------------------

    def fire(self, *, discover: bool = True) -> dict[str, object]:
        """Manifest-mode per-entry recovery; supervise dispatches
        to the Job Object path below.

        Identity is re-read through the same retained handle before
        termination, and every requested per-process termination
        requires a bounded wait. This legacy manifest path is not
        used for Stage A supervise mode, which never kills individual
        processes based on inferred parent-PID membership.
        """
        if self._supervised_root is not None:
            return self._fire_supervised_job()
        if discover:
            self.discover_children()  # final sweep for late children
        terminated: list[int] = []
        confirmed_gone: list[int] = []
        refused: list[int] = []
        failed: list[int] = []
        unconfirmed: set[int] = set(self._unknown_pids)
        for pid, tracked in sorted(
            self._tracked.items(), key=lambda item: item[1].depth, reverse=True
        ):
            if tracked.handle.has_exited() is True:
                confirmed_gone.append(pid)
                continue
            if not identity_matches(tracked.info, tracked.handle.describe()):
                refused.append(pid)  # never terminate an unverified instance
                unconfirmed.add(pid)
                continue
            if not tracked.handle.terminate():
                failed.append(pid)
                unconfirmed.add(pid)
                continue
            terminated.append(pid)
            # TerminateProcess is asynchronous: confirm through the
            # same retained handle with a bounded wait.
            if tracked.handle.wait_confirmed(CONFIRM_TIMEOUT_SECONDS) is True:
                confirmed_gone.append(pid)
            else:
                unconfirmed.add(pid)
        containment_terminated = False
        active = self._containment_active()
        if active is None:
            unconfirmed.update(self._tracked)
        elif active > 0:
            terminator = getattr(self.provider, "terminate_containment", None)
            if terminator is not None and terminator():
                containment_terminated = True
                deadline = time.monotonic() + CONFIRM_TIMEOUT_SECONDS
                while time.monotonic() < deadline:
                    active = self._containment_active()
                    if active == 0:
                        break
                    time.sleep(MIN_POLL_SECONDS)
            if self._containment_active() != 0:
                unconfirmed.update(self._tracked)
        confirmed = (
            not refused
            and not failed
            and not unconfirmed
            and len(confirmed_gone) == len(self._tracked)
        )
        return {
            "outcome": "fired_confirmed" if confirmed else "fired_unconfirmed",
            "terminated": terminated,
            "confirmed_gone": sorted(confirmed_gone),
            "refused_identity": refused,
            "failed": failed,
            "unconfirmed": sorted(unconfirmed),
            "containment_terminated": containment_terminated,
        }

    def _fire_supervised_job(self) -> dict[str, object]:
        """Recover supervise mode at the Job Object boundary only.

        No process is opened, attached, or terminated by inferred
        parent PID here. TerminateJobObject is requested first; one
        shared confirmation budget covers authoritative active-count
        queries and a supplemental wait on the retained root handle.
        """
        root = self._supervised_root
        terminator = getattr(self.provider, "terminate_containment", None)
        termination_requested = False
        if callable(terminator):
            try:
                termination_requested = bool(terminator())
            except Exception:  # noqa: BLE001 - confirmation below decides truth
                termination_requested = False
        if root is None:
            active = _query_job_active_processes(self.provider)
            root_confirmed = None
        else:
            active, root_confirmed = _wait_for_job_and_root(
                self.provider, root, CONFIRM_TIMEOUT_SECONDS
            )
        cleanup_confirmed = active == 0 and root_confirmed is True
        unconfirmed: list[str] = []
        if active != 0:
            unconfirmed.append("job_active_processes")
        if root_confirmed is not True:
            unconfirmed.append("root_process")
        return {
            "outcome": "fired_confirmed" if cleanup_confirmed else "fired_unconfirmed",
            "termination_boundary": "job_object",
            "termination_requested": termination_requested,
            # True means TerminateJobObject accepted the request,
            # not that cleanup was confirmed.
            "containment_terminated": termination_requested,
            "active_processes": active,
            "root_exit_confirmed": root_confirmed is True,
            "cleanup_confirmed": cleanup_confirmed,
            "unconfirmed": unconfirmed,
        }

    def _emergency_recovery(self) -> dict[str, object]:
        """Attempt bounded Job Object recovery after a supervise-mode
        error; preserve explicit unknown outcomes."""
        try:
            if self._supervised_root is not None:
                return self._fire_supervised_job()
            return self.fire(discover=False)
        except Exception:  # noqa: BLE001 - report unresolved, never hide it
            return {
                "outcome": "fired_unconfirmed",
                "termination_boundary": "job_object",
                "cleanup_confirmed": False,
                "unconfirmed": ["recovery_exception"],
            }

    def close(self) -> None:
        """Close every retained process handle, then the Job Object.

        The Windows Job Object is configured kill-on-close. Closing
        it is a last-resort containment backstop, not evidence that
        its members exited; reports are finalized before this runs.
        """
        handles: dict[int, ProcessHandle] = {
            id(tracked.handle): tracked.handle for tracked in self._tracked.values()
        }
        if self._supervised_root is not None:
            handles[id(self._supervised_root)] = self._supervised_root
        self._close_errors.clear()
        for handle in handles.values():
            try:
                handle.close()
            except Exception as exc:  # noqa: BLE001 - continue closing the rest
                self._close_errors.append(type(exc).__name__)
        self._tracked.clear()
        self._unknown_pids.clear()
        self._supervised_root = None
        release = getattr(self.provider, "release_containment", None)
        if callable(release):
            try:
                released = release()
                if released is False:
                    self._close_errors.append("JobHandleCloseFailed")
            except Exception as exc:  # noqa: BLE001 - preserve report and OS backstop
                self._close_errors.append(type(exc).__name__)

    # -- main loop ----------------------------------------------------

    def run(self, argv: list[str]) -> dict[str, object]:
        validate_supervise_request(
            command=list(argv),
            disarm_file=self.disarm_file,
            ready_file=self.ready_file,
        )
        if not self._supervise_api_available():
            return {
                "outcome": "launch_failed",
                "error": "job_object_boundary_unavailable",
                "cleanup_confirmed": True,
                "unconfirmed": [],
            }
        # The deadline starts BEFORE the runtime is launched (and
        # before arming completes), so launch time is bounded too.
        started = time.monotonic()
        launched = False
        try:
            # Genuine pre-launch arming: the ready marker exists
            # before the controlled runtime is launched.
            if self.ready_file is not None:
                self.ready_file.write_text("armed\n", encoding="utf-8")
            root = self.provider.launch(list(argv))
            self._supervised_root = root
            launched = True
            if not self._track(root):
                recovery = self._fire_supervised_job()
                return {
                    **recovery,
                    "outcome": "launch_identity_unknown",
                    "error": "root_process_identity_unavailable",
                }
            while True:
                active = _query_job_active_processes(self.provider)
                root_exited = root.has_exited()
                if self.disarm_file.exists():
                    if active == 0 and root_exited is True:
                        return {
                            "outcome": "disarmed",
                            "termination_boundary": "job_object",
                            "active_processes": 0,
                            "root_exit_confirmed": True,
                            "cleanup_confirmed": True,
                            "termination_requested": False,
                            "unconfirmed": [],
                        }
                    recovery = self._fire_supervised_job()
                    outcome = (
                        "disarm_rejected_active"
                        if active is not None and active > 0
                        else "disarm_rejected_unconfirmed"
                    )
                    return {
                        **recovery,
                        "outcome": outcome,
                        "disarm_rejected": True,
                        "disarm_observed_active_processes": active,
                    }
                # A tracked root handle alone is not sufficient:
                # kernel Job Object accounting must prove zero active
                # members, including descendants never enumerated.
                if active == 0 and root_exited is True:
                    return {
                        "outcome": "completed",
                        "termination_boundary": "job_object",
                        "active_processes": 0,
                        "root_exit_confirmed": True,
                        "cleanup_confirmed": True,
                        "termination_requested": False,
                        "unconfirmed": [],
                    }
                if time.monotonic() - started >= self.deadline_seconds:
                    return self._fire_supervised_job()
                time.sleep(self.poll_seconds)
        except Exception as exc:  # noqa: BLE001 - recovery must not be silent
            if not launched:
                cleanup_confirmed = getattr(exc, "cleanup_confirmed", None)
                unconfirmed = [] if cleanup_confirmed is True else ["launch_cleanup"]
                return {
                    "outcome": "launch_failed",
                    "error": type(exc).__name__,
                    "cleanup_confirmed": cleanup_confirmed,
                    "unconfirmed": unconfirmed,
                }
            recovery = self._emergency_recovery()
            recovery_outcome = recovery.get("outcome")
            return {
                **recovery,
                "outcome": "supervisor_error",
                "recovery_outcome": recovery_outcome,
                "error": type(exc).__name__,
            }
        finally:
            self.close()


def validate_supervise_request(
    *,
    command: list[str],
    disarm_file: Path,
    ready_file: Path | None,
) -> None:
    """Reject unsafe supervise requests BEFORE launching anything."""
    if not command or any(not isinstance(token, str) or not token for token in command):
        raise ValueError("supervisor requires a non-empty runtime command")
    if command[0].startswith("-"):
        raise ValueError("runtime executable must not be an option token")
    if Path(disarm_file).exists():
        raise ValueError("disarm marker already exists; refusing to arm")
    if ready_file is not None:
        if Path(ready_file).exists():
            raise ValueError(
                "ready marker already exists; refusing a reused destination"
            )
        if Path(ready_file).resolve() == Path(disarm_file).resolve():
            raise ValueError("ready and disarm markers must be distinct files")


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
        if Path(self.disarm_file).exists():
            raise ValueError("disarm marker already exists; refusing to arm")
        supervisor = Supervisor(
            provider=self.provider,
            deadline_seconds=self.deadline_seconds,
            disarm_file=self.disarm_file,
            poll_seconds=self.poll_seconds,
        )
        started = time.monotonic()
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


class _ProcessEntry32W(ctypes.Structure):
    _fields_ = [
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
        ctypes_mod = self._ctypes
        creation = ctypes_mod.c_ulonglong(0)
        other = ctypes_mod.c_ulonglong(0)
        if not self._kernel32.GetProcessTimes(  # type: ignore[attr-defined]
            self._handle,
            ctypes_mod.byref(creation),
            ctypes_mod.byref(other),
            ctypes_mod.byref(other),
            ctypes_mod.byref(other),
        ):
            return None
        buffer = ctypes_mod.create_unicode_buffer(1024)
        size = ctypes_mod.c_uint(len(buffer))
        if not self._kernel32.QueryFullProcessImageNameW(  # type: ignore[attr-defined]
            self._handle, 0, buffer, ctypes_mod.byref(size)
        ):
            return None
        return ProcessInfo(
            pid=self._pid, image_path=buffer.value, creation_token=str(creation.value)
        )

    def has_exited(self) -> bool | None:
        ctypes_mod = self._ctypes
        code = ctypes_mod.c_uint(0)
        if not self._kernel32.GetExitCodeProcess(  # type: ignore[attr-defined]
            self._handle, ctypes_mod.byref(code)
        ):
            return None
        return code.value != 259  # STILL_ACTIVE

    def terminate(self) -> bool:
        return bool(self._kernel32.TerminateProcess(self._handle, 1))  # type: ignore[attr-defined]

    def wait_confirmed(self, timeout_seconds: float) -> bool | None:
        """Bounded WaitForSingleObject on THIS retained handle."""
        WAIT_OBJECT_0 = 0
        WAIT_TIMEOUT = 0x00000102
        WAIT_FAILED = 0xFFFFFFFF
        timeout_ms = max(0, int(timeout_seconds * 1000))
        result = int(self._kernel32.WaitForSingleObject(self._handle, timeout_ms))  # type: ignore[attr-defined]
        if result == WAIT_OBJECT_0:
            return True
        if result == WAIT_TIMEOUT:
            return False
        if result == WAIT_FAILED:
            return None
        return None

    def close(self) -> None:
        if self._handle:
            self._kernel32.CloseHandle(self._handle)  # type: ignore[attr-defined]
            self._handle = 0


class WindowsProcessProvider:  # pragma: no cover - exercised only on Windows
    """Real provider: private Job Object containment and retained
    handles. Toolhelp enumeration is retained for manifest modes;
    supervise mode uses kernel Job Object membership/accounting."""

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise RuntimeError("watchdog process provider requires Windows")
        ctypes_mod = ctypes
        self._ctypes = ctypes_mod
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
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
        kernel32.WaitForSingleObject.restype = ctypes.c_uint
        kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        kernel32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
        kernel32.CreateToolhelp32Snapshot.argtypes = [ctypes.c_uint, ctypes.c_uint]
        # Pointer-width Toolhelp iteration signatures (W2).
        kernel32.Process32FirstW.restype = ctypes.c_int
        kernel32.Process32FirstW.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(_ProcessEntry32W),
        ]
        kernel32.Process32NextW.restype = ctypes.c_int
        kernel32.Process32NextW.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(_ProcessEntry32W),
        ]
        kernel32.CreateJobObjectW.restype = ctypes.c_void_p
        kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
        kernel32.SetInformationJobObject.restype = ctypes.c_int
        kernel32.SetInformationJobObject.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.c_uint,
        ]
        kernel32.AssignProcessToJobObject.restype = ctypes.c_int
        kernel32.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        kernel32.TerminateJobObject.restype = ctypes.c_int
        kernel32.TerminateJobObject.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        kernel32.QueryInformationJobObject.restype = ctypes.c_int
        kernel32.QueryInformationJobObject.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.c_uint,
            ctypes.POINTER(ctypes.c_uint),
        ]
        kernel32.CreateProcessW.restype = ctypes.c_int
        kernel32.CreateProcessW.argtypes = [
            ctypes.c_wchar_p,
            ctypes.c_wchar_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_uint,
            ctypes.c_void_p,
            ctypes.c_wchar_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
        ]
        kernel32.ResumeThread.restype = ctypes.c_uint
        kernel32.ResumeThread.argtypes = [ctypes.c_void_p]
        self._kernel32 = kernel32
        self._job: int = 0

    # -- containment (Job Object) ------------------------------------

    def _create_job(self) -> int:
        ctypes_mod = self._ctypes
        kernel32 = self._kernel32

        class _BasicLimit(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_longlong),
                ("PerJobUserTimeLimit", ctypes.c_longlong),
                ("LimitFlags", ctypes.c_uint),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", ctypes.c_uint),
                ("Affinity", ctypes.POINTER(ctypes.c_ulong)),
                ("PriorityClass", ctypes.c_uint),
                ("SchedulingClass", ctypes.c_uint),
            ]

        class _IoCounters(ctypes.Structure):
            _fields_ = [
                ("ReadOperationCount", ctypes.c_ulonglong),
                ("WriteOperationCount", ctypes.c_ulonglong),
                ("OtherOperationCount", ctypes.c_ulonglong),
                ("ReadTransferCount", ctypes.c_ulonglong),
                ("WriteTransferCount", ctypes.c_ulonglong),
                ("OtherTransferCount", ctypes.c_ulonglong),
            ]

        class _ExtendedLimit(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", _BasicLimit),
                ("IoInfo", _IoCounters),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        # Null security attributes create a non-inheritable handle.
        job = kernel32.CreateJobObjectW(None, None)
        if handle_is_invalid(int(job or 0)):
            raise ContainmentError("CreateJobObjectW failed", cleanup_confirmed=True)
        # Close the private Job Object if its supervisor exits
        # unexpectedly. Neither breakaway flag is set, so members
        # cannot opt out. Normal disarm is permitted only after the
        # authoritative active count reaches zero.
        info = _ExtendedLimit()
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        JobObjectExtendedLimitInformation = 9
        try:
            configured = bool(
                kernel32.SetInformationJobObject(
                    job,
                    JobObjectExtendedLimitInformation,
                    ctypes_mod.byref(info),
                    ctypes_mod.sizeof(info),
                )
            )
        except Exception:  # noqa: BLE001 - an unconfigured job is unsafe
            configured = False
        if not configured:
            self._close_native_handle(int(job))
            raise ContainmentError(
                "SetInformationJobObject failed", cleanup_confirmed=True
            )
        return int(job)

    def containment_active(self) -> int | None:
        if not self._job:
            return None
        ctypes_mod = self._ctypes

        class _Accounting(ctypes.Structure):
            _fields_ = [
                ("TotalUserTime", ctypes.c_longlong),
                ("TotalKernelTime", ctypes.c_longlong),
                ("ThisPeriodTotalUserTime", ctypes.c_longlong),
                ("ThisPeriodTotalKernelTime", ctypes.c_longlong),
                ("TotalPageFaultCount", ctypes.c_uint),
                ("TotalProcesses", ctypes.c_uint),
                ("ActiveProcesses", ctypes.c_uint),
                ("TotalTerminatedProcesses", ctypes.c_uint),
            ]

        accounting = _Accounting()
        JobObjectBasicAccountingInformation = 1
        if not self._kernel32.QueryInformationJobObject(
            self._job,
            JobObjectBasicAccountingInformation,
            ctypes_mod.byref(accounting),
            ctypes_mod.sizeof(accounting),
            None,
        ):
            return None
        return int(accounting.ActiveProcesses)

    def terminate_containment(self) -> bool:
        if not self._job:
            return False
        return bool(self._kernel32.TerminateJobObject(self._job, 1))

    def _close_native_handle(self, handle: int) -> bool:
        try:
            return bool(self._kernel32.CloseHandle(handle))
        except Exception:  # noqa: BLE001 - callers still attempt other handles
            return False

    def release_containment(self) -> bool:
        # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE is the unexpected-
        # supervisor-exit backstop. Callers confirm zero members
        # before successful disarm; closing alone is never evidence.
        if not self._job:
            return True
        if not self._close_native_handle(self._job):
            return False
        self._job = 0
        return True

    def _terminate_process_and_confirm(self, process_handle: int) -> tuple[bool, bool]:
        """Fallback for a suspended process not assigned to its job."""
        try:
            termination_requested = bool(
                self._kernel32.TerminateProcess(process_handle, 1)
            )
        except Exception:  # noqa: BLE001 - still perform the bounded wait
            termination_requested = False
        process = _WindowsHandle(self._kernel32, self._ctypes, 0, process_handle)
        try:
            confirmed = process.wait_confirmed(CONFIRM_TIMEOUT_SECONDS) is True
        except Exception:  # noqa: BLE001 - unknown is not cleanup
            confirmed = False
        return termination_requested, confirmed

    def _terminate_job_and_confirm(
        self, job: int, process_handle: int
    ) -> tuple[bool, bool]:
        """Kill-on-close is fallback; explicit bounded accounting and
        retained-root wait must confirm launch-failure cleanup."""
        self._job = job
        try:
            termination_requested = bool(self._kernel32.TerminateJobObject(job, 1))
        except Exception:  # noqa: BLE001 - continue to independent confirmation
            termination_requested = False
        root = _WindowsHandle(self._kernel32, self._ctypes, 0, process_handle)
        active, root_confirmed = _wait_for_job_and_root(
            self, root, CONFIRM_TIMEOUT_SECONDS
        )
        return termination_requested, active == 0 and root_confirmed is True

    # -- process operations -------------------------------------------

    def launch(self, argv: list[str]) -> ProcessHandle:
        """Create suspended, assign, and validate resumption.

        Every failed launch path terminates and boundedly confirms
        the process (directly if assignment failed, through the job
        otherwise), then closes all local handles. The job handle is
        retained only after successful resume.
        """
        import subprocess

        ctypes_mod = self._ctypes
        kernel32 = self._kernel32
        job = self._create_job()

        class _StartupInfo(ctypes.Structure):
            _fields_ = [
                ("cb", ctypes.c_uint),
                ("lpReserved", ctypes.c_wchar_p),
                ("lpDesktop", ctypes.c_wchar_p),
                ("lpTitle", ctypes.c_wchar_p),
                ("dwX", ctypes.c_uint),
                ("dwY", ctypes.c_uint),
                ("dwXSize", ctypes.c_uint),
                ("dwYSize", ctypes.c_uint),
                ("dwXCountChars", ctypes.c_uint),
                ("dwYCountChars", ctypes.c_uint),
                ("dwFillAttribute", ctypes.c_uint),
                ("dwFlags", ctypes.c_uint),
                ("wShowWindow", ctypes.c_ushort),
                ("cbReserved2", ctypes.c_ushort),
                ("lpReserved2", ctypes.POINTER(ctypes.c_ubyte)),
                ("hStdInput", ctypes.c_void_p),
                ("hStdOutput", ctypes.c_void_p),
                ("hStdError", ctypes.c_void_p),
            ]

        class _ProcessInformation(ctypes.Structure):
            _fields_ = [
                ("hProcess", ctypes.c_void_p),
                ("hThread", ctypes.c_void_p),
                ("dwProcessId", ctypes.c_uint),
                ("dwThreadId", ctypes.c_uint),
            ]

        startup = _StartupInfo()
        startup.cb = ctypes_mod.sizeof(startup)
        process_info = _ProcessInformation()
        process_handle = 0
        thread_handle = 0
        assigned = False
        retain_job = False
        CREATE_SUSPENDED = 0x00000004
        command_line = ctypes_mod.create_unicode_buffer(subprocess.list2cmdline(argv))
        try:
            try:
                created = kernel32.CreateProcessW(
                    None,
                    command_line,
                    None,
                    None,
                    0,  # bInheritHandles: Job Object and process handles are private
                    CREATE_SUSPENDED,
                    None,
                    None,
                    ctypes_mod.byref(startup),
                    ctypes_mod.byref(process_info),
                )
            except Exception as exc:
                process_handle = int(process_info.hProcess or 0)
                thread_handle = int(process_info.hThread or 0)
                cleanup_confirmed = (
                    self._terminate_process_and_confirm(process_handle)[1]
                    if process_handle
                    else False
                )
                raise ContainmentError(
                    "CreateProcessW raised before returning",
                    cleanup_confirmed=cleanup_confirmed,
                ) from exc
            process_handle = int(process_info.hProcess or 0)
            thread_handle = int(process_info.hThread or 0)
            if not created:
                cleanup_confirmed = (
                    self._terminate_process_and_confirm(process_handle)[1]
                    if process_handle
                    else True
                )
                raise ContainmentError(
                    "CreateProcessW failed", cleanup_confirmed=cleanup_confirmed
                )
            if not process_handle or not thread_handle:
                cleanup_confirmed = (
                    self._terminate_process_and_confirm(process_handle)[1]
                    if process_handle
                    else False
                )
                raise ContainmentError(
                    "CreateProcessW returned incomplete handles",
                    cleanup_confirmed=cleanup_confirmed,
                )
            try:
                process_assigned = bool(
                    kernel32.AssignProcessToJobObject(job, process_handle)
                )
            except Exception:  # noqa: BLE001 - assignment outcome is unknown
                process_assigned = False
            if not process_assigned:
                # The new root is still suspended but is not a job
                # member, so terminate and wait through its own handle.
                cleanup_confirmed = self._terminate_process_and_confirm(process_handle)[
                    1
                ]
                raise ContainmentError(
                    "AssignProcessToJobObject failed",
                    cleanup_confirmed=cleanup_confirmed,
                )
            assigned = True
            self._job = job
            try:
                previous_suspend_count = int(kernel32.ResumeThread(thread_handle))
            except Exception:  # noqa: BLE001 - treat API exception as failure
                previous_suspend_count = 0xFFFFFFFF
            # CREATE_SUSPENDED establishes a primary-thread count of 1.
            # Accept only the expected successful decrement. Any other
            # result is fail-closed by terminating the contained job.
            if previous_suspend_count != 1:
                cleanup_confirmed = self._terminate_job_and_confirm(
                    job, process_handle
                )[1]
                raise ContainmentError(
                    "ResumeThread failed or returned an unexpected count",
                    cleanup_confirmed=cleanup_confirmed,
                )
            if not self._close_native_handle(thread_handle):
                cleanup_confirmed = self._terminate_job_and_confirm(
                    job, process_handle
                )[1]
                raise ContainmentError(
                    "primary thread handle close failed",
                    cleanup_confirmed=cleanup_confirmed,
                )
            thread_handle = 0
            result = _WindowsHandle(
                kernel32,
                ctypes_mod,
                int(process_info.dwProcessId),
                process_handle,
            )
            process_handle = 0  # ownership transferred to the retained wrapper
            retain_job = True
            return result
        finally:
            if thread_handle:
                self._close_native_handle(thread_handle)
            if process_handle:
                self._close_native_handle(process_handle)
            if not retain_job:
                if assigned and self._job == job:
                    # Closing invokes KILL_ON_JOB_CLOSE after the
                    # explicit termination/confirmation attempt.
                    self.release_containment()
                else:
                    self._close_native_handle(job)

    def open(self, pid: int) -> ProcessHandle | None:
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        PROCESS_TERMINATE = 0x0001
        SYNCHRONIZE = 0x00100000
        raw = self._kernel32.OpenProcess(
            PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_TERMINATE | SYNCHRONIZE,
            0,
            pid,
        )
        if not raw:
            return None
        return _WindowsHandle(self._kernel32, self._ctypes, pid, int(raw))

    def snapshots(self) -> list[TreeSnapshot]:
        """Toolhelp enumeration honoring the Win32 error contract:
        failure raises EnumerationError, never an empty success."""
        ctypes_mod = self._ctypes
        kernel32 = self._kernel32
        TH32CS_SNAPPROCESS = 0x00000002
        snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        if handle_is_invalid(int(snap or 0)):
            raise EnumerationError("CreateToolhelp32Snapshot failed")
        result: list[TreeSnapshot] = []
        try:
            entry = _ProcessEntry32W()
            entry.dwSize = ctypes_mod.sizeof(_ProcessEntry32W)
            first = True
            while True:
                if first:
                    ok = kernel32.Process32FirstW(snap, ctypes_mod.byref(entry))
                    first = False
                else:
                    ok = kernel32.Process32NextW(snap, ctypes_mod.byref(entry))
                step = enumeration_step(bool(ok), last_error_code(kernel32))
                if step == "done":
                    break
                if step == "error":
                    raise EnumerationError("Process32 enumeration failed")
                pid = int(entry.th32ProcessID)
                handle = self.open(pid)
                info = handle.describe() if handle is not None else None
                if handle is not None:
                    handle.close()
                result.append(
                    TreeSnapshot(
                        pid=pid,
                        parent_pid=int(entry.th32ParentProcessID),
                        info=info,
                    )
                )
        finally:
            kernel32.CloseHandle(snap)
        return result


def _bounded_deadline(text: str) -> float:
    try:
        return validate_deadline(float(text))
    except (TypeError, ValueError) as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


@dataclass(frozen=True, slots=True)
class CliRequest:
    mode: str
    manifest: Path | None = None
    deadline_seconds: float = 600.0
    disarm_file: Path = Path("watchdog.disarm")
    ready_file: Path | None = None
    command: tuple[str, ...] = ()


def parse_cli(argv: list[str]) -> CliRequest:
    """Parse the watchdog CLI with proper subcommands.

    `supervise` options are parsed by its subparser; the runtime
    command is taken only from after an explicit ``--`` separator,
    so supervisor options can never be swallowed into the command
    (and runtime options after ``--`` are never parsed as ours).
    """
    parser = argparse.ArgumentParser(description="Phase 3 external recovery watchdog")
    sub = parser.add_subparsers(dest="mode", required=True)
    for name in ("verify", "run"):
        subparser = sub.add_parser(name)
        subparser.add_argument("--manifest", required=True)
        subparser.add_argument(
            "--deadline-seconds", type=_bounded_deadline, default=600.0
        )
        subparser.add_argument("--disarm-file", default="watchdog.disarm")
    supervise = sub.add_parser("supervise")
    supervise.add_argument("--deadline-seconds", type=_bounded_deadline, default=600.0)
    supervise.add_argument("--disarm-file", default="watchdog.disarm")
    supervise.add_argument("--ready-file")
    # Explicit split at the command separator.
    tokens = list(argv)
    command: tuple[str, ...] = ()
    if tokens and tokens[0] == "supervise":
        if "--" not in tokens:
            parser.error("supervise requires '--' before the runtime command")
        separator = tokens.index("--")
        command = tuple(tokens[separator + 1 :])
        tokens = tokens[:separator]
    args = parser.parse_args(tokens)
    if args.mode == "supervise":
        try:
            validate_supervise_request(
                command=list(command),
                disarm_file=Path(args.disarm_file),
                ready_file=Path(args.ready_file) if args.ready_file else None,
            )
        except ValueError as exc:
            parser.error(str(exc))
        return CliRequest(
            mode="supervise",
            deadline_seconds=args.deadline_seconds,
            disarm_file=Path(args.disarm_file),
            ready_file=Path(args.ready_file) if args.ready_file else None,
            command=command,
        )
    return CliRequest(
        mode=args.mode,
        manifest=Path(args.manifest),
        deadline_seconds=args.deadline_seconds,
        disarm_file=Path(args.disarm_file),
    )


def main(
    argv: list[str] | None = None,
    *,
    provider: ProcessProvider | None = None,
) -> int:
    try:
        request = parse_cli(list(argv) if argv is not None else sys.argv[1:])
    except SystemExit as exc:
        return int(exc.code or 0)
    if provider is None:
        if sys.platform != "win32":
            print("watchdog requires Windows", file=sys.stderr)
            return 2
        provider = WindowsProcessProvider()
    if request.mode == "supervise":
        assert request.command
        supervisor = Supervisor(
            provider=provider,
            deadline_seconds=request.deadline_seconds,
            disarm_file=request.disarm_file,
            ready_file=request.ready_file,
        )
        report = supervisor.run(list(request.command))
        print(json.dumps(report, sort_keys=True))
        return report_exit_code(report)
    assert request.manifest is not None
    try:
        entries = load_manifest(request.manifest)
    except (ValueError, TypeError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    watchdog = ManifestWatchdog(
        provider=provider,
        entries=entries,
        deadline_seconds=request.deadline_seconds,
        disarm_file=request.disarm_file,
    )
    if request.mode == "verify":
        try:
            targets = watchdog.verify()
        except EnumerationError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        for target in targets:
            print(f"verified target: pid={target.pid} image={target.image_path}")
        print(f"{len(targets)} verified synthetic process(es) currently live")
        return 0
    if request.disarm_file.exists():
        print("disarm marker already exists; refusing to arm", file=sys.stderr)
        return 2
    report = watchdog.run()
    print(json.dumps(report, sort_keys=True))
    return report_exit_code(report)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
