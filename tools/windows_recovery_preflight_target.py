"""Harmless, handshake-driven synthetic processes for the recovery preflight.

The supervised root and its child publish atomic PID records, then
remain alive until the preflight has opened and verified retained
process handles. ``root-exits`` exits only after an explicit permit;
``tree`` remains alive for a bounded lifetime. No AETHER code,
storage, hooks, or authorization artifacts are touched.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

import windows_input_safety_watchdog as wd

MAX_HANDSHAKE_SECONDS = 30.0
MAX_PROCESS_LIFETIME_SECONDS = 120.0
MARKER_POLL_SECONDS = 0.02


def atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    """Publish a complete JSON record with same-directory atomic replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(payload, stream, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_name, path)
    finally:
        try:
            os.unlink(temporary_name)
        except FileNotFoundError:
            pass


def _own_process_info() -> wd.ProcessInfo | None:
    """Get this exact process's OS creation token through a retained handle."""
    try:
        provider = wd.WindowsProcessProvider()
        handle = provider.open(os.getpid())
    except Exception:  # noqa: BLE001 - identity unavailable means no record
        return None
    if handle is None:
        return None
    try:
        info = handle.describe()
        if (
            info is None
            or info.pid != os.getpid()
            or not info.creation_token
            or handle.has_exited() is not False
        ):
            return None
        return info
    except Exception:  # noqa: BLE001 - identity unavailable means no record
        return None
    finally:
        handle.close()


def _arming_marker_is_valid(path: Path) -> bool:
    try:
        return path.read_text(encoding="utf-8").strip() == "armed"
    except (OSError, UnicodeError):
        return False


def _handshake_marker_is_valid(path: Path) -> bool:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError):
        return False
    return (
        isinstance(value, dict)
        and set(value) == {"ready"}
        and value.get("ready") is True
    )


def publish_pid_record(
    path: Path,
    *,
    role: str,
    ready_marker: Path,
    parent_pid: int | None = None,
) -> bool:
    """Record this process only after the supervisor has armed.

    The record includes the OS creation token, direct parent PID and
    executable. The preflight binds all of them to a retained handle
    before it authorizes the target to continue.
    """
    if (
        not isinstance(role, str)
        or role not in {"root", "child"}
        or not _arming_marker_is_valid(ready_marker)
    ):
        return False
    info = _own_process_info()
    if info is None:
        return False
    record = {
        "pid": info.pid,
        "role": role,
        "parent_pid": os.getppid() if parent_pid is None else parent_pid,
        "image_path": info.image_path,
        "creation_token": info.creation_token,
        "ready_seen": True,
    }
    atomic_write_json(path, record)
    return True


def _wait_for_marker(path: Path, timeout_seconds: float) -> bool:
    deadline = time.monotonic() + timeout_seconds
    while not _handshake_marker_is_valid(path):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(MARKER_POLL_SECONDS, remaining))
    return True


def _arguments(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--mode", choices=("tree", "root-exits", "child"), required=True
    )
    parser.add_argument("--python-executable", required=True)
    parser.add_argument("--pid-record", type=Path, required=True)
    parser.add_argument("--ready-marker", type=Path, required=True)
    parser.add_argument("--handle-ack", type=Path, required=True)
    parser.add_argument("--child-pid-record", type=Path)
    parser.add_argument("--child-handle-ack", type=Path)
    parser.add_argument("--root-exit-permit", type=Path)
    parser.add_argument("--root-lifetime", type=float, default=20.0)
    parser.add_argument("--child-lifetime", type=float, default=20.0)
    parser.add_argument("--handshake-timeout", type=float, default=15.0)
    return parser.parse_args(argv)


def _valid_durations(args: argparse.Namespace) -> bool:
    values = (args.root_lifetime, args.child_lifetime, args.handshake_timeout)
    return (
        all(math.isfinite(value) for value in values)
        and 0 < args.root_lifetime <= MAX_PROCESS_LIFETIME_SECONDS
        and 0 < args.child_lifetime <= MAX_PROCESS_LIFETIME_SECONDS
        and 0 < args.handshake_timeout <= MAX_HANDSHAKE_SECONDS
    )


def _run_child(args: argparse.Namespace) -> int:
    if not publish_pid_record(
        args.pid_record, role="child", ready_marker=args.ready_marker
    ):
        return 3
    if not _wait_for_marker(args.handle_ack, args.handshake_timeout):
        return 4
    time.sleep(args.child_lifetime)
    return 0


def _run_root(args: argparse.Namespace) -> int:
    if args.child_pid_record is None or args.child_handle_ack is None:
        return 2
    if args.mode == "root-exits" and args.root_exit_permit is None:
        return 2
    if not publish_pid_record(
        args.pid_record, role="root", ready_marker=args.ready_marker
    ):
        return 3
    if not _wait_for_marker(args.handle_ack, args.handshake_timeout):
        return 4

    child_argv = [
        args.python_executable,
        str(Path(__file__).resolve()),
        "--mode",
        "child",
        "--python-executable",
        args.python_executable,
        "--pid-record",
        str(args.child_pid_record),
        "--ready-marker",
        str(args.ready_marker),
        "--handle-ack",
        str(args.child_handle_ack),
        "--child-lifetime",
        str(args.child_lifetime),
        "--handshake-timeout",
        str(args.handshake_timeout),
    ]
    subprocess.Popen(child_argv, close_fds=True)
    if not _wait_for_marker(args.child_handle_ack, args.handshake_timeout):
        return 5

    if args.mode == "root-exits":
        assert args.root_exit_permit is not None
        return (
            0 if _wait_for_marker(args.root_exit_permit, args.handshake_timeout) else 6
        )

    time.sleep(args.root_lifetime)
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _arguments(argv)
    if not _valid_durations(args):
        return 2
    if args.mode == "child":
        return _run_child(args)
    return _run_root(args)


if __name__ == "__main__":
    raise SystemExit(main())
