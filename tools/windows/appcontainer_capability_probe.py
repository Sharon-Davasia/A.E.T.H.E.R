"""Read-only Windows API export probe for the WP03 AppContainer candidate.

Run with a pinned Python 3.12 interpreter on Windows:

    py -3.12 tools/windows/appcontainer_capability_probe.py

The script only calls GetSystemDirectoryW, loads system DLLs by their explicit
system-directory paths, and checks exports. It creates no profile, ACL, process,
job, file, network connection, or registry entry. Export presence is not an
isolation acceptance result and does not authorize candidate launch.
"""

from __future__ import annotations

import ctypes
import json
import os
import platform
import sys
from pathlib import Path
from typing import Any

REQUIRED_EXPORTS: tuple[tuple[str, str], ...] = (
    ("userenv.dll", "CreateAppContainerProfile"),
    ("userenv.dll", "DeleteAppContainerProfile"),
    ("advapi32.dll", "OpenProcessToken"),
    ("advapi32.dll", "GetTokenInformation"),
    ("advapi32.dll", "ConvertStringSidToSidW"),
    ("advapi32.dll", "ConvertSidToStringSidW"),
    ("advapi32.dll", "FreeSid"),
    ("advapi32.dll", "EqualSid"),
    ("advapi32.dll", "CheckTokenMembership"),
    ("advapi32.dll", "SetEntriesInAclW"),
    ("advapi32.dll", "SetNamedSecurityInfoW"),
    ("kernel32.dll", "GetSystemDirectoryW"),
    ("kernel32.dll", "LocalFree"),
    ("kernel32.dll", "GetCurrentProcess"),
    ("kernel32.dll", "CreatePipe"),
    ("kernel32.dll", "SetHandleInformation"),
    ("kernel32.dll", "InitializeProcThreadAttributeList"),
    ("kernel32.dll", "UpdateProcThreadAttribute"),
    ("kernel32.dll", "DeleteProcThreadAttributeList"),
    ("kernel32.dll", "CreateProcessW"),
    ("kernel32.dll", "CreateJobObjectW"),
    ("kernel32.dll", "SetInformationJobObject"),
    ("kernel32.dll", "QueryInformationJobObject"),
    ("kernel32.dll", "IsProcessInJob"),
    ("kernel32.dll", "ResumeThread"),
    ("kernel32.dll", "WaitForSingleObject"),
    ("kernel32.dll", "TerminateJobObject"),
    ("kernel32.dll", "TerminateProcess"),
    ("kernel32.dll", "GetExitCodeProcess"),
    ("kernel32.dll", "ReadFile"),
    ("kernel32.dll", "CloseHandle"),
    ("kernel32.dll", "GetLastError"),
)


def _system_directory() -> Path:
    loader = getattr(ctypes, "WinDLL")
    kernel = loader("kernel32.dll", use_last_error=True)
    function = kernel.GetSystemDirectoryW
    function.argtypes = [ctypes.c_wchar_p, ctypes.c_uint]
    function.restype = ctypes.c_uint
    buffer = ctypes.create_unicode_buffer(32_768)
    length = int(function(buffer, len(buffer)))
    if length == 0 or length >= len(buffer):
        raise OSError(ctypes.get_last_error(), "GetSystemDirectoryW failed")
    directory = Path(buffer.value)
    if not directory.is_absolute():
        raise OSError("Windows returned a non-absolute system directory")
    return directory


def run_probe() -> dict[str, Any]:
    if os.name != "nt":
        return {"status": "unavailable", "reason": "windows_only"}
    if sys.version_info[:2] != (3, 12):
        return {
            "status": "unavailable",
            "reason": "python_3_12_required",
            "python": platform.python_version(),
        }
    system_directory = _system_directory()
    exports: dict[str, bool] = {}
    failures: list[str] = []
    for dll_name, symbol in REQUIRED_EXPORTS:
        dll_path = system_directory / dll_name
        key = f"{dll_name}!{symbol}"
        try:
            library = getattr(ctypes, "WinDLL")(str(dll_path), use_last_error=True)
            getattr(library, symbol)
            exports[key] = True
        except (AttributeError, OSError) as exc:
            exports[key] = False
            failures.append(f"{key}:{type(exc).__name__}")
    return {
        "schema": "aether.appcontainer.python-probe.v1",
        "status": "complete" if not failures else "incomplete",
        "python": platform.python_version(),
        "architecture": platform.machine(),
        "systemDirectory": str(system_directory),
        "nativeExports": exports,
        "missingOrLoadErrors": failures,
        "interpretation": (
            "Read-only export check only; it does not create resources or prove ABI correctness, "
            "effective ACLs, process containment, network denial, cleanup, or AppContainer sufficiency. "
            "It does not authorize candidate launch."
        ),
    }


def main() -> int:
    result = run_probe()
    print(json.dumps(result, separators=(",", ":"), ensure_ascii=True))
    return 0 if result.get("status") == "complete" else 2


if __name__ == "__main__":
    raise SystemExit(main())
