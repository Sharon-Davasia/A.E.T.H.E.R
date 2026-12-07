"""Native Windows AppContainer synthetic harness candidate.

This module binds documented Win32 APIs with ``ctypes`` and can launch only a
fixed AETHER-authored no-op payload. It is intentionally NOT an
``IsolationProvider`` and is not wired into ordinary compositions. It does not
run project-controlled code. Native behavior remains unverified until reviewed
and exercised on the target Windows build.

Candidate invocation (Python 3.12, standard user, separately authorized):

    python -m aether.coding.windows_appcontainer --synthetic-harness \
        --authorize-synthetic-only --runtime-root PATH \
        --runtime-manifest PATH --scratch-root PATH

This CLI uses a dedicated disposable evidence database under the candidate
scratch root, never the ordinary AETHER task database. The current build has
no reviewed Windows runtime-manifest digest configured and therefore refuses
launch. A Windows campaign still requires separate authorization. This is a
fixed-output smoke-test candidate, not a project test runner or provider.
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import threading
import time
import unicodedata
from collections.abc import Callable
from ctypes import wintypes
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol, cast
from uuid import uuid4

MAX_CAPTURE = 64 * 1024
MAX_RUNTIME_BYTES = 2 * 1024 * 1024 * 1024
MAX_MANIFEST_BYTES = 4 * 1024 * 1024
CANDIDATE_RUNTIME_MANIFEST_SHA256: str | None = (
    None  # Must be pinned by an independently reviewed Windows build.
)
ERROR_ALREADY_EXISTS = 183
ERROR_INSUFFICIENT_BUFFER = 122
ERROR_INSUFFICIENT_RESOURCES = 1450
CREATE_SUSPENDED = 0x00000004
CREATE_UNICODE_ENVIRONMENT = 0x00000400
EXTENDED_STARTUPINFO_PRESENT = 0x00080000
CREATE_NO_WINDOW = 0x08000000
STARTF_USESTDHANDLES = 0x00000100
PROC_THREAD_ATTRIBUTE_HANDLE_LIST = 0x00020002
PROC_THREAD_ATTRIBUTE_JOB_LIST = 0x0002000D
PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES = 0x00020009
HANDLE_FLAG_INHERIT = 0x00000001
WAIT_OBJECT_0 = 0
WAIT_TIMEOUT = 258
INFINITE = 0xFFFFFFFF
JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
JOB_OBJECT_LIMIT_PROCESS_TIME = 0x00000002
JOB_OBJECT_LIMIT_ACTIVE_PROCESS = 0x00000008
JOB_OBJECT_LIMIT_PROCESS_MEMORY = 0x00000100
JOB_OBJECT_LIMIT_JOB_MEMORY = 0x00000200
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
SE_FILE_OBJECT = 1
OWNER_SECURITY_INFORMATION = 0x00000001
DACL_SECURITY_INFORMATION = 0x00000004
PROTECTED_DACL_SECURITY_INFORMATION = 0x80000000
DELETE = 0x00010000
FILE_DELETE_CHILD = 0x00000040
GRANT_ACCESS = 1
SUB_CONTAINERS_AND_OBJECTS_INHERIT = 0x00000003
TRUSTEE_IS_SID = 0
TRUSTEE_IS_USER = 1
TRUSTEE_IS_GROUP = 2
FILE_GENERIC_READ = 0x00120089
FILE_GENERIC_WRITE = 0x00120116
FILE_GENERIC_EXECUTE = 0x001200A0
TOKEN_QUERY = 0x0008
TOKEN_USER_CLASS = 1
TOKEN_GROUPS_CLASS = 2
TOKEN_IS_APP_CONTAINER_CLASS = 29
TOKEN_CAPABILITIES_CLASS = 30
TOKEN_APP_CONTAINER_SID_CLASS = 31
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


# Fixed safe code: no inputs, imports, filesystem reads, network access or
# user-controlled string interpolation. It proves only process startup and
# bounded stdout/stderr capture in an empty synthetic directory.
_SYNTHETIC_PAYLOAD = (
    "import sys; "
    "sys.stdout.buffer.write(b'AETHER_APPContainer_SYNTHETIC_OK\\n'); "
    "sys.stderr.buffer.write(b'AETHER_APPContainer_SYNTHETIC_DIAGNOSTIC\\n')"
)


class NativeCandidateError(RuntimeError):
    """Native API failed closed; carries a stable non-sensitive reason code."""

    def __init__(self, reason: str, winerror: int | None = None) -> None:
        self.reason = reason
        self.winerror = winerror
        suffix = f" (WinError {winerror})" if winerror is not None else ""
        super().__init__(f"{reason}{suffix}")


def _last_error() -> int:
    getter = cast(Any, getattr(ctypes, "get_" + "last_error"))
    return int(getter())


def _void_ptr(value: object) -> wintypes.LPVOID:
    return ctypes.cast(cast(Any, value), wintypes.LPVOID)


class _SID_AND_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("Sid", wintypes.LPVOID), ("Attributes", wintypes.DWORD)]


class _TOKEN_GROUPS(ctypes.Structure):
    _fields_ = [("GroupCount", wintypes.DWORD), ("Groups", _SID_AND_ATTRIBUTES * 1)]


class _SECURITY_CAPABILITIES(ctypes.Structure):
    _fields_ = [
        ("AppContainerSid", wintypes.LPVOID),
        ("Capabilities", ctypes.POINTER(_SID_AND_ATTRIBUTES)),
        ("CapabilityCount", wintypes.DWORD),
        ("Reserved", wintypes.DWORD),
    ]


class _STARTUPINFOW(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("lpReserved", wintypes.LPWSTR),
        ("lpDesktop", wintypes.LPWSTR),
        ("lpTitle", wintypes.LPWSTR),
        ("dwX", wintypes.DWORD),
        ("dwY", wintypes.DWORD),
        ("dwXSize", wintypes.DWORD),
        ("dwYSize", wintypes.DWORD),
        ("dwXCountChars", wintypes.DWORD),
        ("dwYCountChars", wintypes.DWORD),
        ("dwFillAttribute", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("wShowWindow", wintypes.WORD),
        ("cbReserved2", wintypes.WORD),
        ("lpReserved2", ctypes.POINTER(ctypes.c_ubyte)),
        ("hStdInput", wintypes.HANDLE),
        ("hStdOutput", wintypes.HANDLE),
        ("hStdError", wintypes.HANDLE),
    ]


class _STARTUPINFOEXW(ctypes.Structure):
    _fields_ = [("StartupInfo", _STARTUPINFOW), ("lpAttributeList", wintypes.LPVOID)]


class _PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("hProcess", wintypes.HANDLE),
        ("hThread", wintypes.HANDLE),
        ("dwProcessId", wintypes.DWORD),
        ("dwThreadId", wintypes.DWORD),
    ]


class _TRUSTEEW(ctypes.Structure):
    _fields_ = [
        ("pMultipleTrustee", wintypes.LPVOID),
        ("MultipleTrusteeOperation", wintypes.DWORD),
        ("TrusteeForm", wintypes.DWORD),
        ("TrusteeType", wintypes.DWORD),
        ("ptstrName", wintypes.LPWSTR),
    ]


class _EXPLICIT_ACCESSW(ctypes.Structure):
    _fields_ = [
        ("grfAccessPermissions", wintypes.DWORD),
        ("grfAccessMode", wintypes.DWORD),
        ("grfInheritance", wintypes.DWORD),
        ("Trustee", _TRUSTEEW),
    ]


class _IO_COUNTERS(ctypes.Structure):
    _fields_ = [
        (name, ctypes.c_ulonglong)
        for name in (
            "ReadOperationCount",
            "WriteOperationCount",
            "OtherOperationCount",
            "ReadTransferCount",
            "WriteTransferCount",
            "OtherTransferCount",
        )
    ]


class _JOBOBJECT_BASIC_ACCOUNTING_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("TotalUserTime", ctypes.c_longlong),
        ("TotalKernelTime", ctypes.c_longlong),
        ("ThisPeriodTotalUserTime", ctypes.c_longlong),
        ("ThisPeriodTotalKernelTime", ctypes.c_longlong),
        ("TotalPageFaultCount", wintypes.DWORD),
        ("TotalProcesses", wintypes.DWORD),
        ("ActiveProcesses", wintypes.DWORD),
        ("TotalTerminatedProcesses", wintypes.DWORD),
    ]


class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_longlong),
        ("PerJobUserTimeLimit", ctypes.c_longlong),
        ("LimitFlags", wintypes.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wintypes.DWORD),
        ("SchedulingClass", wintypes.DWORD),
    ]


class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION),
        ("IoInfo", _IO_COUNTERS),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


@dataclass(frozen=True, slots=True)
class RuntimeManifestEntry:
    path: str
    sha256: str
    size: int
    role: str


@dataclass(frozen=True, slots=True)
class TrustedRuntimeManifest:
    """Complete candidate-pinned file identity, not just a copied executable."""

    digest: str
    entrypoint: str
    entries: tuple[RuntimeManifestEntry, ...]

    @classmethod
    def load(
        cls, *, runtime_root: Path, manifest_path: Path, expected_sha256: str | None
    ) -> TrustedRuntimeManifest:
        if expected_sha256 is None or not re_full_sha256(expected_sha256):
            raise NativeCandidateError("trusted_runtime_manifest_pin_unconfigured")
        _reject_reparse(manifest_path)
        try:
            if manifest_path.stat().st_size > MAX_MANIFEST_BYTES:
                raise NativeCandidateError("runtime_manifest_too_large")
            raw = manifest_path.read_bytes()
        except OSError as exc:
            raise NativeCandidateError("runtime_manifest_unavailable") from exc
        if len(raw) > MAX_MANIFEST_BYTES:
            raise NativeCandidateError("runtime_manifest_too_large")
        digest = hashlib.sha256(raw).hexdigest()
        if digest != expected_sha256.casefold():
            raise NativeCandidateError("runtime_manifest_pin_mismatch")
        try:
            parsed = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise NativeCandidateError("runtime_manifest_invalid") from exc
        if (
            not isinstance(parsed, dict)
            or set(parsed) != {"schema", "candidate_id", "entrypoint", "files"}
            or parsed.get("schema") != "aether.candidate-runtime.v1"
            or parsed.get("candidate_id") != "wp03-appcontainer-fixed-synthetic-v1"
            or not isinstance(parsed.get("entrypoint"), str)
            or not isinstance(parsed.get("files"), list)
            or not 1 <= len(parsed["files"]) <= 50_000
        ):
            raise NativeCandidateError("runtime_manifest_invalid")
        entries: list[RuntimeManifestEntry] = []
        names: set[str] = set()
        roles: set[str] = set()
        for row in parsed["files"]:
            if not isinstance(row, dict) or set(row) != {"path", "sha256", "size", "role"}:
                raise NativeCandidateError("runtime_manifest_invalid")
            path, file_hash, size, role = row["path"], row["sha256"], row["size"], row["role"]
            if (
                not isinstance(path, str)
                or not path
                or path.startswith(("/", "\\"))
                or "\\" in path
                or any(part in {"", ".", ".."} for part in path.split("/"))
                or not isinstance(file_hash, str)
                or not re_full_sha256(file_hash)
                or type(size) is not int
                or size < 0
                or size > MAX_RUNTIME_BYTES
                or not isinstance(role, str)
                or role not in {"interpreter", "dll", "library", "startup_config"}
                or unicodedata.normalize("NFC", path).casefold() in names
            ):
                raise NativeCandidateError("runtime_manifest_entry_invalid")
            names.add(unicodedata.normalize("NFC", path).casefold())
            roles.add(role)
            entries.append(RuntimeManifestEntry(path, file_hash.casefold(), size, role))
        entrypoint = parsed["entrypoint"]
        if (
            entrypoint not in {entry.path for entry in entries}
            or not {"interpreter", "dll", "library", "startup_config"}.issubset(roles)
            or next(entry for entry in entries if entry.path == entrypoint).role != "interpreter"
        ):
            raise NativeCandidateError("runtime_manifest_incomplete")
        manifest = cls(digest, entrypoint, tuple(entries))
        manifest.verify_tree(runtime_root)
        return manifest

    def verify_tree(self, root: Path) -> None:
        if _tree_bytes(root) > MAX_RUNTIME_BYTES:
            raise NativeCandidateError("runtime_root_exceeds_bound")
        actual: dict[str, Path] = {}
        for current, dirs, files in os.walk(root, topdown=True, followlinks=False):
            current_path = Path(current)
            for name in (*dirs, *files):
                item = current_path / name
                _reject_reparse(item)
                if item.is_file():
                    rel = item.relative_to(root).as_posix()
                    if rel.casefold() in actual:
                        raise NativeCandidateError("runtime_path_collision")
                    actual[rel.casefold()] = item
        expected = {entry.path.casefold(): entry for entry in self.entries}
        if set(actual) != set(expected):
            raise NativeCandidateError("runtime_manifest_file_set_mismatch")
        for folded, entry in expected.items():
            file_path = actual[folded]
            if (
                file_path.stat().st_size != entry.size
                or _hash_file_bounded(file_path) != entry.sha256
            ):
                raise NativeCandidateError("runtime_manifest_file_mismatch")


@dataclass(frozen=True, slots=True)
class NativeHarnessResult:
    run_id: str
    exit_code: int | None
    stdout: bytes
    stderr: bytes
    timed_out: bool
    output_limit_hit: bool
    cleanup_verified: bool
    duration_ms: int
    reason: str | None
    outcome: str

    @property
    def success(self) -> bool:
        return (
            self.outcome == "SUCCEEDED"
            and self.exit_code == 0
            and self.stdout == b"AETHER_APPContainer_SYNTHETIC_OK\n"
            and self.stderr == b"AETHER_APPContainer_SYNTHETIC_DIAGNOSTIC\n"
            and not self.timed_out
            and not self.output_limit_hit
            and self.cleanup_verified
            and self.reason is None
        )


class _NativeApi(Protocol):
    def secure_private_directory(self, path: Path) -> None: ...
    def ensure_standard_user(self) -> None: ...
    def create_profile(self, name: str) -> tuple[int, object]: ...
    def sid_to_string(self, sid: object) -> str: ...
    def delete_profile(self, name: str) -> None: ...
    def apply_acl(self, path: Path, sid: object, permissions: int, *, recursive: bool) -> None: ...
    def close(self, handle: object) -> None: ...
    def run_fixed_payload(
        self,
        *,
        executable: Path,
        runtime_root: Path,
        scratch: Path,
        timeout_seconds: int,
        cpu_time_seconds: int,
        output_limit: int,
        profile_name: str,
        job_name: str,
        record_profile_identity: Callable[[str], None],
    ) -> tuple[int | None, bytes, bytes, bool, bool]: ...


class _WindowsApi:
    """Exact Win32 bindings. Instantiated only on Windows."""

    def __init__(self) -> None:
        if os.name != "nt":
            raise NativeCandidateError("windows_only")
        loader = cast(Any, getattr(ctypes, "Win" + "DLL"))
        # kernel32 is already loaded by Windows. Ask it for the canonical
        # system directory instead of trusting mutable SYSTEMROOT environment.
        bootstrap = loader("kernel32.dll", use_last_error=True)
        get_system_directory = bootstrap.GetSystemDirectoryW
        get_system_directory.argtypes = [wintypes.LPWSTR, wintypes.UINT]
        get_system_directory.restype = wintypes.UINT
        system_directory = ctypes.create_unicode_buffer(32_768)
        length = int(get_system_directory(system_directory, len(system_directory)))
        if length == 0 or length >= len(system_directory):
            raise NativeCandidateError("system_directory_unavailable", _last_error())
        root = Path(system_directory.value)
        if not root.is_absolute() or root.name.casefold() not in {"system32", "syswow64"}:
            raise NativeCandidateError("system_directory_untrusted")
        self.system_directory = root
        self.userenv = loader(str(root / "userenv.dll"), use_last_error=True)
        self.advapi = loader(str(root / "advapi32.dll"), use_last_error=True)
        self.kernel = loader(str(root / "kernel32.dll"), use_last_error=True)
        self._startup_attribute_storage: tuple[object, ...] = ()
        self._bind()

    def _bind(self) -> None:
        u, a, k = self.userenv, self.advapi, self.kernel
        u.CreateAppContainerProfile.argtypes = [
            wintypes.LPCWSTR,
            wintypes.LPCWSTR,
            wintypes.LPCWSTR,
            wintypes.LPVOID,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.LPVOID),
        ]
        u.CreateAppContainerProfile.restype = ctypes.c_long
        u.DeleteAppContainerProfile.argtypes = [wintypes.LPCWSTR]
        u.DeleteAppContainerProfile.restype = ctypes.c_long
        a.OpenProcessToken.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.HANDLE),
        ]
        a.OpenProcessToken.restype = wintypes.BOOL
        a.GetTokenInformation.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.LPVOID,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
        ]
        a.GetTokenInformation.restype = wintypes.BOOL
        a.ConvertStringSidToSidW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.LPVOID)]
        a.ConvertStringSidToSidW.restype = wintypes.BOOL
        a.ConvertSidToStringSidW.argtypes = [wintypes.LPVOID, ctypes.POINTER(wintypes.LPWSTR)]
        a.ConvertSidToStringSidW.restype = wintypes.BOOL
        a.FreeSid.argtypes = [wintypes.LPVOID]
        a.FreeSid.restype = wintypes.LPVOID
        a.EqualSid.argtypes = [wintypes.LPVOID, wintypes.LPVOID]
        a.EqualSid.restype = wintypes.BOOL
        a.CheckTokenMembership.argtypes = [
            wintypes.HANDLE,
            wintypes.LPVOID,
            ctypes.POINTER(wintypes.BOOL),
        ]
        a.CheckTokenMembership.restype = wintypes.BOOL
        a.SetEntriesInAclW.argtypes = [
            wintypes.ULONG,
            ctypes.POINTER(_EXPLICIT_ACCESSW),
            wintypes.LPVOID,
            ctypes.POINTER(wintypes.LPVOID),
        ]
        a.SetEntriesInAclW.restype = wintypes.DWORD
        a.SetNamedSecurityInfoW.argtypes = [
            wintypes.LPWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.LPVOID,
            wintypes.LPVOID,
            wintypes.LPVOID,
            wintypes.LPVOID,
        ]
        a.SetNamedSecurityInfoW.restype = wintypes.DWORD
        a.GetNamedSecurityInfoW.argtypes = [
            wintypes.LPWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.LPVOID),
            ctypes.POINTER(wintypes.LPVOID),
            ctypes.POINTER(wintypes.LPVOID),
            ctypes.POINTER(wintypes.LPVOID),
            ctypes.POINTER(wintypes.LPVOID),
        ]
        a.GetNamedSecurityInfoW.restype = wintypes.DWORD
        a.GetEffectiveRightsFromAclW.argtypes = [
            wintypes.LPVOID,
            ctypes.POINTER(_TRUSTEEW),
            ctypes.POINTER(wintypes.DWORD),
        ]
        a.GetEffectiveRightsFromAclW.restype = wintypes.DWORD
        a.IsValidSecurityDescriptor.argtypes = [wintypes.LPVOID]
        a.IsValidSecurityDescriptor.restype = wintypes.BOOL
        a.GetSecurityDescriptorOwner.argtypes = [
            wintypes.LPVOID,
            ctypes.POINTER(wintypes.LPVOID),
            ctypes.POINTER(wintypes.BOOL),
        ]
        a.GetSecurityDescriptorOwner.restype = wintypes.BOOL
        a.GetSecurityDescriptorDacl.argtypes = [
            wintypes.LPVOID,
            ctypes.POINTER(wintypes.BOOL),
            ctypes.POINTER(wintypes.LPVOID),
            ctypes.POINTER(wintypes.BOOL),
        ]
        a.GetSecurityDescriptorDacl.restype = wintypes.BOOL
        k.LocalFree.argtypes = [wintypes.HANDLE]
        k.LocalFree.restype = wintypes.HANDLE
        k.GetCurrentProcess.restype = wintypes.HANDLE
        k.CreatePipe.argtypes = [
            ctypes.POINTER(wintypes.HANDLE),
            ctypes.POINTER(wintypes.HANDLE),
            wintypes.LPVOID,
            wintypes.DWORD,
        ]
        k.CreatePipe.restype = wintypes.BOOL
        k.SetHandleInformation.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD]
        k.SetHandleInformation.restype = wintypes.BOOL
        k.InitializeProcThreadAttributeList.argtypes = [
            wintypes.LPVOID,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.POINTER(ctypes.c_size_t),
        ]
        k.InitializeProcThreadAttributeList.restype = wintypes.BOOL
        k.UpdateProcThreadAttribute.argtypes = [
            wintypes.LPVOID,
            wintypes.DWORD,
            ctypes.c_size_t,
            wintypes.LPVOID,
            ctypes.c_size_t,
            wintypes.LPVOID,
            wintypes.LPVOID,
        ]
        k.UpdateProcThreadAttribute.restype = wintypes.BOOL
        k.DeleteProcThreadAttributeList.argtypes = [wintypes.LPVOID]
        k.CreateProcessW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.LPWSTR,
            wintypes.LPVOID,
            wintypes.LPVOID,
            wintypes.BOOL,
            wintypes.DWORD,
            wintypes.LPVOID,
            wintypes.LPCWSTR,
            ctypes.POINTER(_STARTUPINFOEXW),
            ctypes.POINTER(_PROCESS_INFORMATION),
        ]
        k.CreateProcessW.restype = wintypes.BOOL
        k.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
        k.CreateJobObjectW.restype = wintypes.HANDLE
        k.SetInformationJobObject.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            wintypes.LPVOID,
            wintypes.DWORD,
        ]
        k.SetInformationJobObject.restype = wintypes.BOOL
        k.QueryInformationJobObject.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            wintypes.LPVOID,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
        ]
        k.QueryInformationJobObject.restype = wintypes.BOOL
        k.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        k.AssignProcessToJobObject.restype = wintypes.BOOL
        k.IsProcessInJob.argtypes = [
            wintypes.HANDLE,
            wintypes.HANDLE,
            ctypes.POINTER(wintypes.BOOL),
        ]
        k.IsProcessInJob.restype = wintypes.BOOL
        k.ResumeThread.argtypes = [wintypes.HANDLE]
        k.ResumeThread.restype = wintypes.DWORD
        k.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        k.WaitForSingleObject.restype = wintypes.DWORD
        k.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
        k.TerminateJobObject.restype = wintypes.BOOL
        k.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        k.GetExitCodeProcess.restype = wintypes.BOOL
        k.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
        k.TerminateProcess.restype = wintypes.BOOL
        k.ReadFile.argtypes = [
            wintypes.HANDLE,
            wintypes.LPVOID,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
            wintypes.LPVOID,
        ]
        k.ReadFile.restype = wintypes.BOOL
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        k.CloseHandle.restype = wintypes.BOOL

    @staticmethod
    def _check(ok: bool, reason: str) -> None:
        if not ok:
            raise NativeCandidateError(reason, _last_error())

    def ensure_standard_user(self) -> None:
        token = wintypes.HANDLE()
        self._check(
            self.advapi.OpenProcessToken(
                self.kernel.GetCurrentProcess(), TOKEN_QUERY, ctypes.byref(token)
            ),
            "open_current_token_failed",
        )
        try:
            elevation = wintypes.DWORD()
            returned = wintypes.DWORD()
            self._check(
                self.advapi.GetTokenInformation(
                    token,
                    20,
                    ctypes.byref(elevation),
                    ctypes.sizeof(elevation),
                    ctypes.byref(returned),
                ),
                "query_current_elevation_failed",
            )
            if elevation.value != 0:
                raise NativeCandidateError("elevated_token_denied")
            admins = wintypes.LPVOID()
            self._check(
                self.advapi.ConvertStringSidToSidW("S-1-5-32-544", ctypes.byref(admins)),
                "administrators_sid_unavailable",
            )
            try:
                # CheckTokenMembership ignores deny-only SIDs in a UAC-filtered
                # administrator token. Inspect TokenGroups as well so a user
                # launched from an admin account is not accepted as standard.
                needed = wintypes.DWORD()
                self.advapi.GetTokenInformation(
                    token, TOKEN_GROUPS_CLASS, None, 0, ctypes.byref(needed)
                )
                offset = _TOKEN_GROUPS.Groups.offset
                item_size = ctypes.sizeof(_SID_AND_ATTRIBUTES)
                if needed.value < offset + item_size or needed.value > 1024 * 1024:
                    raise NativeCandidateError("token_groups_size_invalid")
                groups_buffer = ctypes.create_string_buffer(needed.value)
                self._check(
                    self.advapi.GetTokenInformation(
                        token,
                        TOKEN_GROUPS_CLASS,
                        groups_buffer,
                        needed,
                        ctypes.byref(needed),
                    ),
                    "query_token_groups_failed",
                )
                groups = ctypes.cast(groups_buffer, ctypes.POINTER(_TOKEN_GROUPS))
                count = int(groups.contents.GroupCount)
                if count > (needed.value - offset) // item_size:
                    raise NativeCandidateError("token_groups_count_invalid")
                for index in range(count):
                    address = ctypes.addressof(groups_buffer) + offset + index * item_size
                    group = ctypes.cast(address, ctypes.POINTER(_SID_AND_ATTRIBUTES)).contents
                    if group.Sid and self.advapi.EqualSid(group.Sid, admins):
                        raise NativeCandidateError("administrator_membership_denied")
            finally:
                if self.kernel.LocalFree(admins):
                    raise NativeCandidateError("free_administrators_sid_failed", _last_error())
        finally:
            self.close(token)

    def create_profile(self, name: str) -> tuple[int, object]:
        sid = wintypes.LPVOID()
        hr = self.userenv.CreateAppContainerProfile(
            name, name, "AETHER fixed synthetic harness candidate", None, 0, ctypes.byref(sid)
        )
        if hr < 0:
            raise NativeCandidateError("appcontainer_profile_create_failed", int(hr & 0xFFFFFFFF))
        if not sid.value:
            try:
                self.delete_profile(name)
            except NativeCandidateError as exc:
                raise NativeCandidateError("profile_sid_missing_cleanup_uncertain") from exc
            raise NativeCandidateError("appcontainer_profile_sid_missing")
        return int(hr), sid

    def sid_to_string(self, sid: object) -> str:
        text = wintypes.LPWSTR()
        self._check(
            self.advapi.ConvertSidToStringSidW(_void_ptr(sid), ctypes.byref(text)),
            "convert_appcontainer_sid_failed",
        )
        try:
            return str(text.value)
        finally:
            if self.kernel.LocalFree(text):
                raise NativeCandidateError("free_appcontainer_sid_text_failed", _last_error())

    def _free_profile_sid(self, sid: object) -> None:
        if self.advapi.FreeSid(_void_ptr(sid)):
            raise NativeCandidateError("free_appcontainer_profile_sid_failed", _last_error())

    def delete_profile(self, name: str) -> None:
        hr = self.userenv.DeleteAppContainerProfile(name)
        if hr < 0:
            raise NativeCandidateError("appcontainer_profile_delete_failed", int(hr & 0xFFFFFFFF))

    def _current_user_sid(self) -> tuple[object, object]:
        token = wintypes.HANDLE()
        self._check(
            self.advapi.OpenProcessToken(
                self.kernel.GetCurrentProcess(), TOKEN_QUERY, ctypes.byref(token)
            ),
            "open_process_token_failed",
        )
        try:
            needed = wintypes.DWORD()
            self.advapi.GetTokenInformation(token, TOKEN_USER_CLASS, None, 0, ctypes.byref(needed))
            if needed.value < ctypes.sizeof(ctypes.c_void_p) * 2 or needed.value > 64 * 1024:
                raise NativeCandidateError("token_user_size_invalid")
            buffer = ctypes.create_string_buffer(needed.value)
            self._check(
                self.advapi.GetTokenInformation(
                    token, TOKEN_USER_CLASS, buffer, needed, ctypes.byref(needed)
                ),
                "get_token_user_failed",
            )
            sid = ctypes.cast(buffer, ctypes.POINTER(_SID_AND_ATTRIBUTES)).contents.Sid
            # Copy the SID into LocalAlloc-owned memory so it outlives the buffer.
            sid_text = wintypes.LPWSTR()
            convert = self.advapi.ConvertSidToStringSidW
            convert.argtypes = [wintypes.LPVOID, ctypes.POINTER(wintypes.LPWSTR)]
            convert.restype = wintypes.BOOL
            self._check(convert(sid, ctypes.byref(sid_text)), "convert_user_sid_failed")
            try:
                sid_copy = wintypes.LPVOID()
                self._check(
                    self.advapi.ConvertStringSidToSidW(sid_text, ctypes.byref(sid_copy)),
                    "copy_user_sid_failed",
                )
                return sid_copy, sid_text
            except BaseException:
                self.kernel.LocalFree(sid_text)
                raise
        finally:
            self.kernel.CloseHandle(token)

    def secure_private_directory(self, path: Path) -> None:
        """Protect candidate scratch root to the current user and SYSTEM."""
        user_sid, user_text = self._current_user_sid()
        system_sid = wintypes.LPVOID()
        self._check(
            self.advapi.ConvertStringSidToSidW("S-1-5-18", ctypes.byref(system_sid)),
            "system_sid_unavailable",
        )
        entries = (_EXPLICIT_ACCESSW * 2)()
        try:
            for index, trustee_sid in enumerate((user_sid, system_sid)):
                entries[index].grfAccessPermissions = (
                    FILE_GENERIC_READ
                    | FILE_GENERIC_WRITE
                    | FILE_GENERIC_EXECUTE
                    | DELETE
                    | FILE_DELETE_CHILD
                )
                entries[index].grfAccessMode = GRANT_ACCESS
                entries[index].grfInheritance = SUB_CONTAINERS_AND_OBJECTS_INHERIT
                entries[index].Trustee = _TRUSTEEW(
                    None,
                    0,
                    TRUSTEE_IS_SID,
                    TRUSTEE_IS_USER,
                    ctypes.cast(_void_ptr(trustee_sid), wintypes.LPWSTR),
                )
            acl = wintypes.LPVOID()
            error = self.advapi.SetEntriesInAclW(2, entries, None, ctypes.byref(acl))
            if error != 0:
                raise NativeCandidateError("build_scratch_acl_failed", int(error))
            try:
                error = self.advapi.SetNamedSecurityInfoW(
                    str(path),
                    SE_FILE_OBJECT,
                    OWNER_SECURITY_INFORMATION
                    | DACL_SECURITY_INFORMATION
                    | PROTECTED_DACL_SECURITY_INFORMATION,
                    user_sid,
                    None,
                    acl,
                    None,
                )
                if error != 0:
                    raise NativeCandidateError("secure_scratch_root_failed", int(error))
                self._verify_acl_readback(
                    path,
                    owner_sid=user_sid,
                    worker_sid=None,
                    expected_worker=0,
                    require_host_delete=True,
                )
            finally:
                self.kernel.LocalFree(acl)
        finally:
            self.kernel.LocalFree(user_sid)
            self.kernel.LocalFree(user_text)
            self.kernel.LocalFree(system_sid)

    def _verify_acl_readback(
        self,
        path: Path,
        *,
        owner_sid: object,
        worker_sid: object | None,
        expected_worker: int,
        require_host_delete: bool,
    ) -> None:
        """Independently read the installed owner/DACL and effective rights."""
        owner = wintypes.LPVOID()
        dacl = wintypes.LPVOID()
        descriptor = wintypes.LPVOID()
        try:
            error = self.advapi.GetNamedSecurityInfoW(
                str(path),
                SE_FILE_OBJECT,
                OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION,
                ctypes.byref(owner),
                None,
                ctypes.byref(dacl),
                None,
                ctypes.byref(descriptor),
            )
            if error != 0 or not descriptor.value:
                raise NativeCandidateError("acl_readback_failed", int(error))
            if not self.advapi.IsValidSecurityDescriptor(descriptor):
                raise NativeCandidateError("acl_descriptor_invalid")
            owner_present = wintypes.BOOL()
            self._check(
                self.advapi.GetSecurityDescriptorOwner(
                    descriptor, ctypes.byref(owner), ctypes.byref(owner_present)
                ),
                "acl_owner_readback_failed",
            )
            if (
                not owner_present.value
                or not owner.value
                or not self.advapi.EqualSid(owner, owner_sid)
            ):
                raise NativeCandidateError("acl_owner_mismatch")
            dacl_present = wintypes.BOOL()
            dacl_defaulted = wintypes.BOOL()
            dacl_ptr = wintypes.LPVOID()
            self._check(
                self.advapi.GetSecurityDescriptorDacl(
                    descriptor,
                    ctypes.byref(dacl_present),
                    ctypes.byref(dacl_ptr),
                    ctypes.byref(dacl_defaulted),
                ),
                "acl_dacl_readback_failed",
            )
            if not dacl_present.value or not dacl_ptr.value:
                raise NativeCandidateError("acl_null_dacl_refused")

            def effective(sid_value: object, trustee_type: int) -> int:
                rights = wintypes.DWORD()
                trustee = _TRUSTEEW(
                    None,
                    0,
                    TRUSTEE_IS_SID,
                    trustee_type,
                    ctypes.cast(_void_ptr(sid_value), wintypes.LPWSTR),
                )
                result = self.advapi.GetEffectiveRightsFromAclW(
                    dacl_ptr, ctypes.byref(trustee), ctypes.byref(rights)
                )
                if result != 0:
                    raise NativeCandidateError("acl_effective_access_readback_failed", int(result))
                return int(rights.value)

            if require_host_delete:
                user_sid, user_text = self._current_user_sid()
                try:
                    host_rights = effective(user_sid, TRUSTEE_IS_USER)
                finally:
                    self.kernel.LocalFree(user_sid)
                    self.kernel.LocalFree(user_text)
                if host_rights & (DELETE | FILE_DELETE_CHILD) != (DELETE | FILE_DELETE_CHILD):
                    raise NativeCandidateError("host_delete_rights_missing")
            if worker_sid is not None:
                worker_rights = effective(worker_sid, TRUSTEE_IS_GROUP)
                if worker_rights != expected_worker:
                    raise NativeCandidateError("worker_effective_access_mismatch")
        finally:
            if descriptor.value:
                self.kernel.LocalFree(descriptor)

    def apply_acl(self, path: Path, sid: object, permissions: int, *, recursive: bool) -> None:
        _reject_reparse(path)
        targets = [path]
        if recursive and path.is_dir():
            for current, dirs, files in os.walk(path, topdown=True, followlinks=False):
                for name in (*dirs, *files):
                    child = Path(current) / name
                    _reject_reparse(child)
                    targets.append(child)
                    if len(targets) > 50_001:
                        raise NativeCandidateError("acl_tree_entry_limit")
        for target in targets:
            self._apply_acl_one(target, sid, permissions, recursive=recursive and target.is_dir())

    def _apply_acl_one(self, path: Path, sid: object, permissions: int, *, recursive: bool) -> None:
        user_sid, user_text = self._current_user_sid()
        system_sid = wintypes.LPVOID()
        self._check(
            self.advapi.ConvertStringSidToSidW("S-1-5-18", ctypes.byref(system_sid)),
            "system_sid_unavailable",
        )
        inheritance = SUB_CONTAINERS_AND_OBJECTS_INHERIT if recursive else 0
        entries = (_EXPLICIT_ACCESSW * 3)()
        sid_values = (user_sid, system_sid, sid)
        perm_values = (
            FILE_GENERIC_READ
            | FILE_GENERIC_WRITE
            | FILE_GENERIC_EXECUTE
            | DELETE
            | FILE_DELETE_CHILD,
            FILE_GENERIC_READ
            | FILE_GENERIC_WRITE
            | FILE_GENERIC_EXECUTE
            | DELETE
            | FILE_DELETE_CHILD,
            permissions,
        )
        try:
            for index, (trustee_sid, access) in enumerate(
                zip(sid_values, perm_values, strict=True)
            ):
                entries[index].grfAccessPermissions = access
                entries[index].grfAccessMode = GRANT_ACCESS
                entries[index].grfInheritance = inheritance
                entries[index].Trustee = _TRUSTEEW(
                    None,
                    0,
                    TRUSTEE_IS_SID,
                    TRUSTEE_IS_GROUP if index == 2 else TRUSTEE_IS_USER,
                    ctypes.cast(_void_ptr(trustee_sid), wintypes.LPWSTR),
                )
            acl = wintypes.LPVOID()
            error = self.advapi.SetEntriesInAclW(3, entries, None, ctypes.byref(acl))
            if error != 0:
                raise NativeCandidateError("build_explicit_acl_failed", int(error))
            try:
                error = self.advapi.SetNamedSecurityInfoW(
                    str(path),
                    SE_FILE_OBJECT,
                    OWNER_SECURITY_INFORMATION
                    | DACL_SECURITY_INFORMATION
                    | PROTECTED_DACL_SECURITY_INFORMATION,
                    user_sid,
                    None,
                    acl,
                    None,
                )
                if error != 0:
                    raise NativeCandidateError("apply_explicit_acl_failed", int(error))
                self._verify_acl_readback(
                    path,
                    owner_sid=user_sid,
                    worker_sid=sid,
                    expected_worker=permissions,
                    require_host_delete=True,
                )
            finally:
                self.kernel.LocalFree(acl)
        finally:
            self.kernel.LocalFree(user_sid)
            self.kernel.LocalFree(user_text)
            self.kernel.LocalFree(system_sid)

    def _create_attribute_list(
        self, sid: object, inherit_handles: tuple[object, ...], job: object
    ) -> tuple[ctypes.Array[ctypes.c_char], wintypes.LPVOID]:
        size = ctypes.c_size_t()
        self.kernel.InitializeProcThreadAttributeList(None, 3, 0, ctypes.byref(size))
        if size.value == 0 or size.value > 64 * 1024:
            raise NativeCandidateError("attribute_list_size_invalid", _last_error())
        storage = ctypes.create_string_buffer(size.value)
        ptr = ctypes.cast(storage, wintypes.LPVOID)
        self._check(
            self.kernel.InitializeProcThreadAttributeList(ptr, 3, 0, ctypes.byref(size)),
            "initialize_attribute_list_failed",
        )
        capabilities = _SECURITY_CAPABILITIES(_void_ptr(sid), None, 0, 0)
        try:
            self._check(
                self.kernel.UpdateProcThreadAttribute(
                    ptr,
                    0,
                    PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES,
                    ctypes.byref(capabilities),
                    ctypes.sizeof(capabilities),
                    None,
                    None,
                ),
                "set_security_capabilities_failed",
            )
            handles = (wintypes.HANDLE * len(inherit_handles))(
                *[_void_ptr(handle) for handle in inherit_handles]
            )
            self._check(
                self.kernel.UpdateProcThreadAttribute(
                    ptr,
                    0,
                    PROC_THREAD_ATTRIBUTE_HANDLE_LIST,
                    ctypes.byref(handles),
                    ctypes.sizeof(handles),
                    None,
                    None,
                ),
                "set_handle_list_failed",
            )
            jobs = (wintypes.HANDLE * 1)(_void_ptr(job))
            self._check(
                self.kernel.UpdateProcThreadAttribute(
                    ptr,
                    0,
                    PROC_THREAD_ATTRIBUTE_JOB_LIST,
                    ctypes.byref(jobs),
                    ctypes.sizeof(jobs),
                    None,
                    None,
                ),
                "set_job_list_failed",
            )
            # UpdateProcThreadAttribute stores pointers, not copies. Retain the
            # SECURITY_CAPABILITIES structure and every referenced array until
            # DeleteProcThreadAttributeList has completed.
            self._startup_attribute_storage = (capabilities, handles, jobs)
            return storage, ptr
        except BaseException:
            self.kernel.DeleteProcThreadAttributeList(ptr)
            raise

    def _set_job_limits(self, job: object, cpu_time_seconds: int) -> None:
        limits = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        # PerProcessUserTimeLimit is CPU time in 100-ns units. Wall time is
        # enforced independently by the parent monotonic deadline.
        limits.BasicLimitInformation.PerProcessUserTimeLimit = cpu_time_seconds * 10_000_000
        limits.BasicLimitInformation.LimitFlags = (
            JOB_OBJECT_LIMIT_PROCESS_TIME
            | JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            | JOB_OBJECT_LIMIT_ACTIVE_PROCESS
            | JOB_OBJECT_LIMIT_PROCESS_MEMORY
            | JOB_OBJECT_LIMIT_JOB_MEMORY
        )
        limits.BasicLimitInformation.ActiveProcessLimit = 8
        limits.ProcessMemoryLimit = 512 * 1024 * 1024
        limits.JobMemoryLimit = 768 * 1024 * 1024
        self._check(
            self.kernel.SetInformationJobObject(
                job,
                JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
                ctypes.byref(limits),
                ctypes.sizeof(limits),
            ),
            "set_job_limits_failed",
        )

    def _verify_child_token(self, process: object, expected_sid: object) -> None:
        token = wintypes.HANDLE()
        self._check(
            self.advapi.OpenProcessToken(process, TOKEN_QUERY, ctypes.byref(token)),
            "open_child_token_failed",
        )
        try:
            is_container = wintypes.DWORD()
            returned = wintypes.DWORD()
            self._check(
                self.advapi.GetTokenInformation(
                    token,
                    TOKEN_IS_APP_CONTAINER_CLASS,
                    ctypes.byref(is_container),
                    ctypes.sizeof(is_container),
                    ctypes.byref(returned),
                ),
                "query_child_appcontainer_flag_failed",
            )
            if is_container.value != 1:
                raise NativeCandidateError("child_not_appcontainer")
            sid_info = wintypes.LPVOID()
            returned = wintypes.DWORD()
            self._check(
                self.advapi.GetTokenInformation(
                    token,
                    TOKEN_APP_CONTAINER_SID_CLASS,
                    ctypes.byref(sid_info),
                    ctypes.sizeof(sid_info),
                    ctypes.byref(returned),
                ),
                "query_child_appcontainer_sid_failed",
            )
            if not sid_info.value or not self.advapi.EqualSid(sid_info, expected_sid):
                raise NativeCandidateError("child_appcontainer_sid_mismatch")
            needed = wintypes.DWORD()
            self.advapi.GetTokenInformation(
                token, TOKEN_CAPABILITIES_CLASS, None, 0, ctypes.byref(needed)
            )
            if needed.value < ctypes.sizeof(wintypes.DWORD) or needed.value > 64 * 1024:
                raise NativeCandidateError("child_capabilities_size_invalid")
            capability_info = ctypes.create_string_buffer(needed.value)
            self._check(
                self.advapi.GetTokenInformation(
                    token,
                    TOKEN_CAPABILITIES_CLASS,
                    capability_info,
                    needed,
                    ctypes.byref(needed),
                ),
                "query_child_capabilities_failed",
            )
            capability_count = ctypes.cast(
                capability_info, ctypes.POINTER(wintypes.DWORD)
            ).contents.value
            if capability_count != 0:
                raise NativeCandidateError("child_has_unapproved_capabilities")
        finally:
            self.close(token)

    def _verify_job_membership(self, process: object, job: object) -> None:
        in_job = wintypes.BOOL()
        self._check(
            self.kernel.IsProcessInJob(process, job, ctypes.byref(in_job)),
            "verify_process_job_membership_failed",
        )
        if not in_job.value:
            raise NativeCandidateError("child_job_membership_missing")

    def _active_job_processes(self, job: object) -> int:
        accounting = _JOBOBJECT_BASIC_ACCOUNTING_INFORMATION()
        returned = wintypes.DWORD()
        self._check(
            self.kernel.QueryInformationJobObject(
                job,
                1,
                ctypes.byref(accounting),
                ctypes.sizeof(accounting),
                ctypes.byref(returned),
            ),
            "query_job_process_count_failed",
        )
        return int(accounting.ActiveProcesses)

    def _read_pipe(
        self,
        handle: object,
        output: bytearray,
        limit: int,
        total: list[int],
        total_lock: threading.Lock,
        overflow: threading.Event,
        read_errors: list[int],
        done: threading.Event,
    ) -> None:
        buffer = ctypes.create_string_buffer(8192)
        read = wintypes.DWORD()
        try:
            while True:
                ok = self.kernel.ReadFile(handle, buffer, len(buffer), ctypes.byref(read), None)
                if not ok:
                    error = _last_error()
                    if error != 109:  # ERROR_BROKEN_PIPE is the expected EOF.
                        read_errors.append(error)
                    break
                if read.value == 0:
                    break
                with total_lock:
                    remaining = limit - total[0]
                    accepted = min(read.value, max(0, remaining))
                    if accepted:
                        output.extend(buffer.raw[:accepted])
                        total[0] += accepted
                    if read.value > accepted:
                        overflow.set()
        finally:
            done.set()

    def run_fixed_payload(
        self,
        *,
        executable: Path,
        runtime_root: Path,
        scratch: Path,
        timeout_seconds: int,
        cpu_time_seconds: int,
        output_limit: int,
        profile_name: str,
        job_name: str,
        record_profile_identity: Callable[[str], None],
    ) -> tuple[int | None, bytes, bytes, bool, bool]:
        sid: object | None = None
        profile_created = False
        # Runner owns profile SID until process/job cleanup has been verified.
        in_read = wintypes.HANDLE()
        in_write = wintypes.HANDLE()
        out_read = wintypes.HANDLE()
        out_write = wintypes.HANDLE()
        err_read = wintypes.HANDLE()
        err_write = wintypes.HANDLE()
        job: object | None = None
        process_info = _PROCESS_INFORMATION()
        attr_ptr: wintypes.LPVOID | None = None
        overflow = threading.Event()
        read_errors: list[int] = []
        out = bytearray()
        err = bytearray()
        captured_total = [0]
        capture_lock = threading.Lock()
        readers: list[threading.Thread] = []
        timed_out = output_limit_hit = False
        exit_code: int | None = None
        try:
            _hr, sid = self.create_profile(profile_name)
            profile_created = True
            # Persist the profile SID before applying ACLs or creating a process.
            record_profile_identity(self.sid_to_string(sid))
            self.apply_acl(scratch, sid, FILE_GENERIC_READ | FILE_GENERIC_EXECUTE, recursive=False)
            self.apply_acl(
                scratch / "input", sid, FILE_GENERIC_READ | FILE_GENERIC_EXECUTE, recursive=True
            )
            self.apply_acl(scratch / "output", sid, FILE_GENERIC_WRITE, recursive=True)
            self.apply_acl(
                runtime_root, sid, FILE_GENERIC_READ | FILE_GENERIC_EXECUTE, recursive=True
            )
            sa = ctypes.create_string_buffer(SECURITY_ATTRIBUTES_SIZE)
            ctypes.cast(
                sa, ctypes.POINTER(_SECURITY_ATTRIBUTES)
            ).contents.nLength = SECURITY_ATTRIBUTES_SIZE
            ctypes.cast(sa, ctypes.POINTER(_SECURITY_ATTRIBUTES)).contents.bInheritHandle = True
            self._check(
                self.kernel.CreatePipe(ctypes.byref(in_read), ctypes.byref(in_write), sa, 0),
                "create_stdin_pipe_failed",
            )
            self._check(
                self.kernel.SetHandleInformation(in_write, HANDLE_FLAG_INHERIT, 0),
                "protect_stdin_write_handle_failed",
            )
            self._check(
                self.kernel.CreatePipe(ctypes.byref(out_read), ctypes.byref(out_write), sa, 0),
                "create_stdout_pipe_failed",
            )
            self._check(
                self.kernel.CreatePipe(ctypes.byref(err_read), ctypes.byref(err_write), sa, 0),
                "create_stderr_pipe_failed",
            )
            self._check(
                self.kernel.SetHandleInformation(out_read, HANDLE_FLAG_INHERIT, 0),
                "protect_stdout_read_handle_failed",
            )
            self._check(
                self.kernel.SetHandleInformation(err_read, HANDLE_FLAG_INHERIT, 0),
                "protect_stderr_read_handle_failed",
            )
            job = self.kernel.CreateJobObjectW(None, job_name)
            if not job:
                raise NativeCandidateError("create_job_failed", _last_error())
            if _last_error() == ERROR_ALREADY_EXISTS:
                self.close(job)
                job = None
                raise NativeCandidateError("candidate_job_name_collision")
            self._set_job_limits(job, cpu_time_seconds)
            _attr_storage, attr_ptr = self._create_attribute_list(
                sid, (in_read, out_write, err_write), job
            )
            startup = _STARTUPINFOEXW()
            startup.StartupInfo.cb = ctypes.sizeof(startup)
            startup.StartupInfo.dwFlags = STARTF_USESTDHANDLES
            startup.StartupInfo.hStdOutput = out_write
            startup.StartupInfo.hStdError = err_write
            startup.StartupInfo.hStdInput = in_read
            startup.lpAttributeList = attr_ptr
            system_root = str(self.system_directory.parent)
            env = {
                "SystemRoot": system_root,
                "WINDIR": system_root,
                "PATH": str(runtime_root),
                "TEMP": str(scratch / "output"),
                "TMP": str(scratch / "output"),
                "PYTHONNOUSERSITE": "1",
                "PYTHONDONTWRITEBYTECODE": "1",
            }
            env_block = ctypes.create_unicode_buffer(
                "\0".join(f"{key}={value}" for key, value in sorted(env.items())) + "\0\0"
            )
            command = ctypes.create_unicode_buffer(
                f'"{executable}" -I -B -c "{_SYNTHETIC_PAYLOAD}"'
            )
            flags = (
                CREATE_SUSPENDED
                | CREATE_UNICODE_ENVIRONMENT
                | EXTENDED_STARTUPINFO_PRESENT
                | CREATE_NO_WINDOW
            )
            self._check(
                self.kernel.CreateProcessW(
                    str(executable),
                    command,
                    None,
                    None,
                    True,
                    flags,
                    env_block,
                    str(scratch / "input"),
                    ctypes.byref(startup),
                    ctypes.byref(process_info),
                ),
                "create_appcontainer_process_failed",
            )
            self.close(in_read)
            in_read.value = None
            self.close(in_write)
            in_write.value = None
            self.close(out_write)
            out_write.value = None
            self.close(err_write)
            err_write.value = None
            # JOB_LIST makes process creation and job assignment one kernel
            # operation. A crash cannot strand a suspended process outside the
            # kill-on-close job between CreateProcess and AssignProcessToJob.
            self._verify_job_membership(process_info.hProcess, job)
            self._verify_child_token(process_info.hProcess, sid)
            if self.kernel.ResumeThread(process_info.hThread) == 0xFFFFFFFF:
                raise NativeCandidateError("resume_worker_failed", _last_error())
            done_out, done_err = threading.Event(), threading.Event()
            readers = [
                threading.Thread(
                    target=self._read_pipe,
                    args=(
                        out_read,
                        out,
                        output_limit,
                        captured_total,
                        capture_lock,
                        overflow,
                        read_errors,
                        done_out,
                    ),
                    daemon=True,
                ),
                threading.Thread(
                    target=self._read_pipe,
                    args=(
                        err_read,
                        err,
                        output_limit,
                        captured_total,
                        capture_lock,
                        overflow,
                        read_errors,
                        done_err,
                    ),
                    daemon=True,
                ),
            ]
            for thread in readers:
                thread.start()
            deadline = time.monotonic() + timeout_seconds
            while True:
                wait = self.kernel.WaitForSingleObject(process_info.hProcess, 50)
                if wait == WAIT_OBJECT_0:
                    break
                if wait not in (WAIT_TIMEOUT,):
                    raise NativeCandidateError("wait_worker_failed", _last_error())
                if overflow.is_set():
                    output_limit_hit = True
                    self._check(
                        self.kernel.TerminateJobObject(job, 0xE001), "terminate_overflow_job_failed"
                    )
                    break
                if time.monotonic() >= deadline:
                    timed_out = True
                    self._check(
                        self.kernel.TerminateJobObject(job, 0xE002), "terminate_timeout_job_failed"
                    )
                    break
            self.kernel.WaitForSingleObject(process_info.hProcess, 5_000)
            code = wintypes.DWORD()
            if self.kernel.GetExitCodeProcess(process_info.hProcess, ctypes.byref(code)):
                exit_code = int(code.value)
            for thread in readers:
                thread.join(timeout=5)
            if any(thread.is_alive() for thread in readers):
                raise NativeCandidateError("output_reader_did_not_stop")
            if read_errors:
                raise NativeCandidateError("output_capture_failed", read_errors[0])
            if overflow.is_set():
                output_limit_hit = True
            if self._active_job_processes(job) != 0:
                self._check(
                    self.kernel.TerminateJobObject(job, 0xE004),
                    "terminate_unexpected_child_failed",
                )
                child_deadline = time.monotonic() + 5
                while time.monotonic() < child_deadline:
                    if self._active_job_processes(job) == 0:
                        break
                    time.sleep(0.01)
                if self._active_job_processes(job) != 0:
                    raise NativeCandidateError("job_child_cleanup_unverified")
                raise NativeCandidateError("unexpected_worker_child_detected")
            return exit_code, bytes(out), bytes(err), timed_out, output_limit_hit
        finally:
            cleanup_failed = False
            if job:
                try:
                    active = self._active_job_processes(job)
                    if active:
                        if not self.kernel.TerminateJobObject(job, 0xE003):
                            cleanup_failed = True
                        deadline = time.monotonic() + 5
                        while active and time.monotonic() < deadline:
                            time.sleep(0.01)
                            active = self._active_job_processes(job)
                        if active:
                            cleanup_failed = True
                except NativeCandidateError:
                    cleanup_failed = True
            if process_info.hProcess:
                try:
                    wait_state = self.kernel.WaitForSingleObject(process_info.hProcess, 0)
                    if wait_state == WAIT_TIMEOUT:
                        # If the job exists, terminate the whole tree, not just
                        # the primary process. The job was atomically associated
                        # at process creation via PROC_THREAD_ATTRIBUTE_JOB_LIST.
                        if job:
                            if not self.kernel.TerminateJobObject(job, 0xE003):
                                cleanup_failed = True
                        elif not self.kernel.TerminateProcess(process_info.hProcess, 0xE003):
                            cleanup_failed = True
                        wait_state = self.kernel.WaitForSingleObject(process_info.hProcess, 5_000)
                    if wait_state != WAIT_OBJECT_0:
                        cleanup_failed = True
                except Exception:
                    cleanup_failed = True
            # A dead primary process does not imply that inherited pipe writers
            # or descendant readers are gone. Require reader completion too.
            for thread in readers:
                if thread.ident is not None:
                    thread.join(timeout=5)
                    if thread.is_alive():
                        cleanup_failed = True
            if job:
                try:
                    if self._active_job_processes(job) != 0:
                        cleanup_failed = True
                except NativeCandidateError:
                    cleanup_failed = True
            for handle in (
                in_read,
                in_write,
                out_write,
                err_write,
                out_read,
                err_read,
                process_info.hThread,
                process_info.hProcess,
                job,
            ):
                if handle:
                    try:
                        self.close(handle)
                    except NativeCandidateError:
                        cleanup_failed = True
            if attr_ptr:
                try:
                    self.kernel.DeleteProcThreadAttributeList(attr_ptr)
                except Exception:
                    cleanup_failed = True
            self._startup_attribute_storage = ()
            if sid:
                try:
                    self._free_profile_sid(sid)
                except NativeCandidateError:
                    cleanup_failed = True
            if profile_created:
                try:
                    self.delete_profile(profile_name)
                except NativeCandidateError:
                    cleanup_failed = True
            if cleanup_failed:
                raise NativeCandidateError("native_process_cleanup_unverified")

    def close(self, handle: object) -> None:
        if handle and not self.kernel.CloseHandle(handle):
            raise NativeCandidateError("close_handle_failed", _last_error())


class _SECURITY_ATTRIBUTES(ctypes.Structure):
    _fields_ = [
        ("nLength", wintypes.DWORD),
        ("lpSecurityDescriptor", wintypes.LPVOID),
        ("bInheritHandle", wintypes.BOOL),
    ]


SECURITY_ATTRIBUTES_SIZE = ctypes.sizeof(_SECURITY_ATTRIBUTES)


class HarnessEvidence(Protocol):
    def unresolved(self) -> bool: ...
    def begin(self, *, started_at: datetime, **event: object) -> None: ...
    def record_profile_identity(
        self, *, profile_sid: str, recorded_at: datetime, **event: object
    ) -> None: ...
    def finish(
        self,
        *,
        finished_at: datetime,
        outcome: str,
        output_sha256: str | None,
        cleanup_verified: bool,
        detail: str,
        **event: object,
    ) -> None: ...


class DedicatedHarnessEvidence:
    """Disposable candidate-local evidence DB, never the ordinary task DB."""

    def __init__(self, database: Path) -> None:
        if not database.is_absolute() or database.name != "evidence.sqlite3":
            raise NativeCandidateError("candidate_evidence_path_invalid")
        _reject_reparse(database.parent)
        if database.exists():
            _reject_reparse(database)
        self._database = database
        self._connection = sqlite3.connect(database, isolation_level=None, timeout=5)
        self._connection.execute("PRAGMA journal_mode=DELETE")
        self._connection.execute("PRAGMA synchronous=FULL")
        self._connection.execute("PRAGMA trusted_schema=OFF")
        self._connection.executescript(
            "CREATE TABLE IF NOT EXISTS events ("
            "run_id TEXT NOT NULL, sequence INTEGER NOT NULL, candidate_id TEXT NOT NULL, "
            "stage TEXT NOT NULL, outcome TEXT NOT NULL, recorded_at TEXT NOT NULL, "
            "profile_name TEXT NOT NULL, profile_sid TEXT, job_name TEXT NOT NULL, "
            "scratch_path TEXT NOT NULL, runtime_root TEXT NOT NULL, "
            "runtime_manifest_sha256 TEXT NOT NULL, python_sha256 TEXT NOT NULL, "
            "output_sha256 TEXT, cleanup_verified INTEGER NOT NULL, detail TEXT NOT NULL, "
            "PRIMARY KEY(run_id, sequence));"
            "CREATE TRIGGER IF NOT EXISTS events_no_update BEFORE UPDATE ON events BEGIN "
            "SELECT RAISE(ABORT, 'candidate evidence is append-only'); END;"
            "CREATE TRIGGER IF NOT EXISTS events_no_delete BEFORE DELETE ON events BEGIN "
            "SELECT RAISE(ABORT, 'candidate evidence is append-only'); END;"
        )

    def unresolved(self) -> bool:
        row = self._connection.execute(
            "SELECT 1 FROM events e WHERE e.sequence=(SELECT MAX(x.sequence) FROM events x "
            "WHERE x.run_id=e.run_id) AND (e.stage!='terminal' OR e.cleanup_verified=0 "
            "OR e.outcome='CLEANUP_UNCERTAIN') LIMIT 1"
        ).fetchone()
        return row is not None

    def _append(
        self,
        *,
        stage: str,
        outcome: str,
        recorded_at: datetime,
        profile_sid: str | None,
        output_sha256: str | None,
        cleanup_verified: bool,
        detail: str,
        **event: object,
    ) -> None:
        run_id = str(event["run_id"])
        row = self._connection.execute(
            "SELECT COALESCE(MAX(sequence),0)+1 FROM events WHERE run_id=?", (run_id,)
        ).fetchone()
        self._connection.execute(
            "INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                run_id,
                int(row[0]),
                str(event["candidate_id"]),
                stage,
                outcome,
                recorded_at.astimezone(UTC).isoformat(),
                str(event["profile_name"]),
                profile_sid,
                str(event["job_name"]),
                str(event["scratch_path"]),
                str(event["runtime_root"]),
                str(event["runtime_manifest_sha256"]),
                str(event["python_sha256"]),
                output_sha256,
                int(cleanup_verified),
                detail[:512],
            ),
        )

    def begin(self, *, started_at: datetime, **event: object) -> None:
        # The unresolved check and owner reservation are one cross-process
        # SQLite write transaction. A competing harness can neither pass the
        # stale check nor write a second started row before this reservation is
        # visible. The started row remains the reservation until a terminal
        # cleanup-verified event is appended.
        self._connection.execute("BEGIN IMMEDIATE")
        try:
            if self.unresolved():
                raise NativeCandidateError("prior_native_cleanup_unresolved")
            self._append(
                stage="started",
                outcome="RUNNING",
                recorded_at=started_at,
                profile_sid=None,
                output_sha256=None,
                cleanup_verified=False,
                detail="planned_native_resources_recorded",
                **event,
            )
            self._connection.execute("COMMIT")
        except BaseException:
            self._connection.execute("ROLLBACK")
            raise

    def record_profile_identity(
        self, *, profile_sid: str, recorded_at: datetime, **event: object
    ) -> None:
        self._append(
            stage="profile_created",
            outcome="RUNNING",
            recorded_at=recorded_at,
            profile_sid=profile_sid,
            output_sha256=None,
            cleanup_verified=False,
            detail="profile_sid_recorded_before_acl_or_process",
            **event,
        )

    def finish(
        self,
        *,
        finished_at: datetime,
        outcome: str,
        output_sha256: str | None,
        cleanup_verified: bool,
        detail: str,
        **event: object,
    ) -> None:
        self._append(
            stage="terminal",
            outcome=outcome,
            recorded_at=finished_at,
            profile_sid=None,
            output_sha256=output_sha256,
            cleanup_verified=cleanup_verified,
            detail=detail,
            **event,
        )

    def close(self) -> None:
        self._connection.close()


@dataclass(frozen=True, slots=True)
class SyntheticHarnessAuthorization:
    """Explicit caller authorization for the fixed synthetic probe only."""

    confirmed: bool


class AppContainerSyntheticHarness:
    """Separately gated fixed-payload AppContainer candidate, never project code."""

    CANDIDATE_ID = "wp03-appcontainer-fixed-synthetic-v1"

    def __init__(
        self,
        *,
        python: Path,
        python_sha256: str,
        runtime_root: Path,
        scratch_root: Path,
        runtime_manifest: TrustedRuntimeManifest,
        evidence: HarnessEvidence,
        authorization: SyntheticHarnessAuthorization,
        api: _NativeApi | None = None,
    ) -> None:
        if not authorization.confirmed:
            raise NativeCandidateError("synthetic_harness_authorization_required")
        if (
            CANDIDATE_RUNTIME_MANIFEST_SHA256 is None
            or runtime_manifest.digest != CANDIDATE_RUNTIME_MANIFEST_SHA256.casefold()
        ):
            raise NativeCandidateError("trusted_runtime_manifest_pin_unconfigured")
        self.python = _validate_absolute(python, "python")
        self.runtime_root = _validate_absolute(runtime_root, "runtime_root")
        self.scratch_root = _validate_absolute(scratch_root, "scratch_root")
        if os.name == "nt":
            local_app_data = os.environ.get("LOCALAPPDATA")
            if not local_app_data:
                raise NativeCandidateError("local_app_data_unavailable")
            expected_scratch = (
                Path(local_app_data) / "AETHER" / "coding-runner-candidate"
            ).resolve()
            if self.scratch_root.resolve() != expected_scratch:
                raise NativeCandidateError("scratch_root_outside_private_app_data")
        if not re_full_sha256(python_sha256):
            raise NativeCandidateError("python_digest_invalid")
        if not self.python.is_file() or not self.runtime_root.is_dir():
            raise NativeCandidateError("pinned_runtime_unavailable")
        _reject_reparse(self.python)
        _reject_reparse(self.runtime_root)
        _reject_reparse(self.scratch_root, allow_missing=True)
        try:
            self.python.relative_to(self.runtime_root)
        except ValueError as exc:
            raise NativeCandidateError("python_outside_runtime_root") from exc
        runtime_manifest.verify_tree(self.runtime_root)
        relative_python = self.python.relative_to(self.runtime_root).as_posix()
        if relative_python != runtime_manifest.entrypoint:
            raise NativeCandidateError("runtime_manifest_entrypoint_mismatch")
        digest = _hash_file_bounded(self.python)
        if digest != python_sha256.casefold():
            raise NativeCandidateError("python_digest_mismatch")
        entry = next(item for item in runtime_manifest.entries if item.path == relative_python)
        if entry.sha256 != digest:
            raise NativeCandidateError("runtime_manifest_interpreter_mismatch")
        self.runtime_manifest = runtime_manifest
        self.python_sha256 = digest
        self.evidence = evidence
        self.api = api if api is not None else _WindowsApi()

    def run(
        self,
        *,
        timeout_seconds: int = 10,
        cpu_time_seconds: int = 5,
        output_limit: int = MAX_CAPTURE,
    ) -> NativeHarnessResult:
        if (
            not 1 <= timeout_seconds <= 30
            or not 1 <= cpu_time_seconds <= 20
            or not 1 <= output_limit <= MAX_CAPTURE
        ):
            raise NativeCandidateError("harness_limits_invalid")
        run_id = uuid4().hex
        started = datetime.now(UTC)
        scratch = self.scratch_root / run_id
        profile_name = f"AetherSynthetic-{run_id}"
        job_name = f"AetherCandidateJob-{run_id}"
        outcome = "FAILED"
        cleanup_verified = False
        native_cleanup_verified = True
        stdout = stderr = b""
        exit_code = None
        timed_out = output_hit = False
        reason: str | None = None
        scratch_owned = False
        if self.evidence.unresolved():
            raise NativeCandidateError("prior_native_cleanup_unresolved")
        _reject_reparse(self.scratch_root, allow_missing=True)
        self.evidence.begin(
            run_id=run_id,
            candidate_id=self.CANDIDATE_ID,
            python_sha256=self.python_sha256,
            runtime_root=self.runtime_root,
            runtime_manifest_sha256=self.runtime_manifest.digest,
            profile_name=profile_name,
            job_name=job_name,
            scratch_path=scratch,
            started_at=started,
        )
        try:
            self.scratch_root.mkdir(parents=True, exist_ok=True)
            _reject_reparse(self.scratch_root)
            self.api.secure_private_directory(self.scratch_root)
            scratch.mkdir(mode=0o700)
            scratch_owned = True
            (scratch / "input").mkdir()
            (scratch / "output").mkdir()
            staged_runtime = scratch / "runtime"
            relative_executable = self.python.relative_to(self.runtime_root)
            _stage_runtime(self.runtime_root, staged_runtime)
            self.runtime_manifest.verify_tree(staged_runtime)
            staged_executable = staged_runtime / relative_executable
            if _hash_file_bounded(staged_executable) != self.python_sha256:
                raise NativeCandidateError("staged_executable_digest_mismatch")
            _reject_reparse(scratch)

            def record_profile_identity(profile_sid: str) -> None:
                self.evidence.record_profile_identity(
                    run_id=run_id,
                    candidate_id=self.CANDIDATE_ID,
                    python_sha256=self.python_sha256,
                    runtime_root=self.runtime_root,
                    runtime_manifest_sha256=self.runtime_manifest.digest,
                    profile_name=profile_name,
                    job_name=job_name,
                    scratch_path=scratch,
                    profile_sid=profile_sid,
                    recorded_at=datetime.now(UTC),
                )

            exit_code, stdout, stderr, timed_out, output_hit = self.api.run_fixed_payload(
                executable=staged_executable,
                runtime_root=staged_runtime,
                scratch=scratch,
                timeout_seconds=timeout_seconds,
                cpu_time_seconds=cpu_time_seconds,
                output_limit=output_limit,
                profile_name=profile_name,
                job_name=job_name,
                record_profile_identity=record_profile_identity,
            )
            if timed_out:
                outcome, reason = "TIMED_OUT", "deadline_exceeded"
            elif output_hit:
                outcome, reason = "FAILED", "output_limit_exceeded"
            elif (
                exit_code == 0
                and stdout == b"AETHER_APPContainer_SYNTHETIC_OK\n"
                and stderr == b"AETHER_APPContainer_SYNTHETIC_DIAGNOSTIC\n"
            ):
                outcome = "SUCCEEDED"
            else:
                outcome, reason = "FAILED", "fixed_payload_result_mismatch"
        except Exception as exc:
            reason = (
                exc.reason if isinstance(exc, NativeCandidateError) else "native_candidate_error"
            )
            if reason in {
                "native_process_cleanup_unverified",
                "job_child_cleanup_unverified",
                "terminate_unexpected_child_failed",
                "query_job_process_count_failed",
            }:
                native_cleanup_verified = False
        finally:
            cleanup_error: str | None = None
            try:
                if scratch_owned:
                    _safe_remove_tree(scratch)
                cleanup_verified = native_cleanup_verified and not _path_exists_lstat(scratch)
            except Exception as cleanup_exc:
                # Path-security exceptions are evidence too: do not skip the
                # terminal append and lose the pre-recorded recovery identities.
                cleanup_verified = False
                cleanup_error = (
                    cleanup_exc.reason
                    if isinstance(cleanup_exc, NativeCandidateError)
                    else "cleanup_path_security_or_io_error"
                )
            finished = datetime.now(UTC)
            if cleanup_error is not None:
                reason = cleanup_error
            digest = (
                hashlib.sha256(stdout + b"\0" + stderr).hexdigest() if stdout or stderr else None
            )
            self.evidence.finish(
                run_id=run_id,
                candidate_id=self.CANDIDATE_ID,
                python_sha256=self.python_sha256,
                runtime_root=self.runtime_root,
                runtime_manifest_sha256=self.runtime_manifest.digest,
                profile_name=profile_name,
                job_name=job_name,
                scratch_path=scratch,
                finished_at=finished,
                outcome=outcome if cleanup_verified else "CLEANUP_UNCERTAIN",
                output_sha256=digest,
                cleanup_verified=cleanup_verified,
                detail=reason or ("cleanup_verified" if cleanup_verified else "cleanup_failed"),
            )
        terminal_outcome = outcome if cleanup_verified else "CLEANUP_UNCERTAIN"
        return NativeHarnessResult(
            run_id,
            exit_code,
            stdout,
            stderr,
            timed_out,
            output_hit,
            cleanup_verified,
            int((finished - started).total_seconds() * 1000),
            reason,
            terminal_outcome,
        )


def _validate_absolute(path: Path, label: str) -> Path:
    if not isinstance(path, Path) or not path.is_absolute() or ".." in path.parts:
        raise NativeCandidateError(f"{label}_path_invalid")
    return path


def _path_exists_lstat(path: Path) -> bool:
    try:
        path.lstat()
        return True
    except FileNotFoundError:
        return False


def _reject_reparse(path: Path, *, allow_missing: bool = False) -> None:
    lexical = Path(os.path.abspath(path))
    missing_seen = False
    for part in (lexical, *lexical.parents):
        try:
            metadata = part.lstat()
        except FileNotFoundError:
            missing_seen = True
            if allow_missing:
                continue
            raise NativeCandidateError("path_component_missing") from None
        if missing_seen and not allow_missing:
            raise NativeCandidateError("path_component_missing")
        if stat.S_ISLNK(metadata.st_mode) or getattr(metadata, "st_file_attributes", 0) & 0x400:
            raise NativeCandidateError("reparse_point_denied")


def _hash_file_bounded(path: Path) -> str:
    digest = hashlib.sha256()
    total = 0
    with path.open("rb") as stream:
        while block := stream.read(1024 * 1024):
            total += len(block)
            if total > 512 * 1024 * 1024:
                raise NativeCandidateError("runtime_executable_too_large")
            digest.update(block)
    return digest.hexdigest()


def _tree_bytes(root: Path) -> int:
    total = 0
    nodes: dict[str, tuple[str, str]] = {}
    for current, dirs, files in os.walk(root, followlinks=False):
        current_path = Path(current)
        for name, kind in [(name, "dir") for name in dirs] + [(name, "file") for name in files]:
            item = current_path / name
            _reject_reparse(item)
            _validate_runtime_name(name)
            relative = item.relative_to(root).as_posix()
            normalized = unicodedata.normalize("NFC", relative).casefold()
            parts = normalized.split("/")
            prefixes = ["/".join(parts[:index]) for index in range(1, len(parts))]
            if any(nodes.get(prefix, ("", ""))[0] == "file" for prefix in prefixes):
                raise NativeCandidateError("runtime_file_directory_conflict")
            prior = nodes.get(normalized)
            if prior is not None and prior != (kind, relative):
                raise NativeCandidateError("runtime_path_collision")
            if kind == "file" and any(key.startswith(normalized + "/") for key in nodes):
                raise NativeCandidateError("runtime_file_directory_conflict")
            nodes[normalized] = (kind, relative)
            if kind == "file":
                total += item.stat().st_size
                if total > MAX_RUNTIME_BYTES:
                    return total
    return total


def _validate_runtime_name(name: str) -> None:
    reserved = {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
    stem = name.split(".", 1)[0].upper()
    if (
        not name
        or name in {".", ".."}
        or name.endswith((".", " "))
        or any(char in '<>:"|?*' or ord(char) < 32 for char in name)
        or stem in reserved
    ):
        raise NativeCandidateError("runtime_path_alias")


def _stage_runtime(source: Path, destination: Path) -> None:
    """Copy a pinned runtime tree into per-run scratch without following links."""
    source = source.resolve(strict=True)
    _tree_bytes(source)
    destination.mkdir()
    total = 0
    count = 0
    for current, dirs, files in os.walk(source, topdown=True, followlinks=False):
        current_path = Path(current)
        relative = current_path.relative_to(source)
        target_dir = destination / relative
        for name in dirs:
            _validate_runtime_name(name)
            candidate = current_path / name
            _reject_reparse(candidate)
            (target_dir / name).mkdir(exist_ok=True)
        for name in files:
            _validate_runtime_name(name)
            src = current_path / name
            _reject_reparse(src)
            before = src.stat()
            if not stat.S_ISREG(before.st_mode):
                raise NativeCandidateError("runtime_nonregular_file")
            total += before.st_size
            count += 1
            if total > MAX_RUNTIME_BYTES or count > 50_000:
                raise NativeCandidateError("runtime_tree_bound_exceeded")
            dst = target_dir / name
            shutil.copyfile(src, dst, follow_symlinks=False)
            after = src.stat()
            copied = dst.stat()
            if (
                (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)
                != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns)
                or before.st_size != copied.st_size
                or _hash_file_bounded(src) != _hash_file_bounded(dst)
            ):
                raise NativeCandidateError("runtime_changed_during_staging")
    if count == 0:
        raise NativeCandidateError("runtime_tree_empty")
    _reject_reparse(destination)


def _safe_remove_tree(root: Path) -> None:
    if not _path_exists_lstat(root):
        return
    _reject_reparse(root)
    for current, dirs, files in os.walk(root, topdown=False, followlinks=False):
        for name in files:
            path = Path(current) / name
            _reject_reparse(path)
            path.unlink()
        for name in dirs:
            path = Path(current) / name
            _reject_reparse(path)
            path.rmdir()
    root.rmdir()


def re_full_sha256(value: str) -> bool:
    return re.fullmatch(r"[0-9a-fA-F]{64}", value) is not None


def _cli() -> int:
    parser = argparse.ArgumentParser(description="Fixed synthetic AppContainer candidate harness")
    parser.add_argument("--synthetic-harness", action="store_true")
    parser.add_argument("--authorize-synthetic-only", action="store_true")
    parser.add_argument("--runtime-root", type=Path, required=True)
    parser.add_argument("--runtime-manifest", type=Path, required=True)
    parser.add_argument("--scratch-root", type=Path, required=True)
    args = parser.parse_args()
    if not args.synthetic_harness or not args.authorize_synthetic_only:
        parser.error("both synthetic-harness and explicit authorization flags are required")
    if CANDIDATE_RUNTIME_MANIFEST_SHA256 is None:
        parser.error(
            "this candidate build has no reviewed runtime-manifest pin; launch is disabled"
        )
    local_app_data = os.environ.get("LOCALAPPDATA")
    if not local_app_data:
        parser.error("LOCALAPPDATA is unavailable")
    expected_scratch = Path(local_app_data) / "AETHER" / "coding-runner-candidate"
    if args.scratch_root.resolve() != expected_scratch.resolve():
        parser.error("scratch root is not the exact candidate-local storage path")
    if input("Type AETHER-SYNTHETIC-ONLY to proceed: ") != "AETHER-SYNTHETIC-ONLY":
        raise SystemExit("authorization refused")
    try:
        runtime_manifest = TrustedRuntimeManifest.load(
            runtime_root=args.runtime_root,
            manifest_path=args.runtime_manifest,
            expected_sha256=CANDIDATE_RUNTIME_MANIFEST_SHA256,
        )
        python = args.runtime_root / runtime_manifest.entrypoint
        python_entry = next(
            entry for entry in runtime_manifest.entries if entry.path == runtime_manifest.entrypoint
        )
        api = _WindowsApi()
        api.ensure_standard_user()
        args.scratch_root.mkdir(parents=True, exist_ok=True)
        _reject_reparse(args.scratch_root)
        api.secure_private_directory(args.scratch_root)
        evidence = DedicatedHarnessEvidence(args.scratch_root / "evidence.sqlite3")
        try:
            harness = AppContainerSyntheticHarness(
                python=python,
                python_sha256=python_entry.sha256,
                runtime_root=args.runtime_root,
                runtime_manifest=runtime_manifest,
                scratch_root=args.scratch_root,
                evidence=evidence,
                authorization=SyntheticHarnessAuthorization(True),
                api=api,
            )
            result = harness.run()
            print(
                json.dumps(
                    {
                        "runId": result.run_id,
                        "outcome": result.outcome,
                        "cleanupVerified": result.cleanup_verified,
                        "durationMs": result.duration_ms,
                        "reason": result.reason,
                    },
                    separators=(",", ":"),
                )
            )
            return 0 if result.success else 2
        finally:
            evidence.close()
    except NativeCandidateError as exc:
        print(json.dumps({"outcome": "BLOCKED", "reason": exc.reason}, separators=(",", ":")))
        return 2


if __name__ == "__main__":
    raise SystemExit(_cli())
