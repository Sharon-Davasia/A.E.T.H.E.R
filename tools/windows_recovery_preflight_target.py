"""Harmless synthetic processes used only by the Stage A preflight.

The target can either remain alive after spawning a delayed child
or exit while the contained child stays alive. Both processes only
sleep for bounded durations; no AETHER code, storage, hooks, or
authorization artifacts are touched.
"""

from __future__ import annotations

import argparse
import math
import os
import subprocess
import sys
import time
from pathlib import Path


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("tree", "root-exits"), required=True)
    parser.add_argument("--root-pid-file", type=Path, required=True)
    parser.add_argument("--root-exited-file", type=Path, required=True)
    parser.add_argument("--child-pid-file", type=Path, required=True)
    parser.add_argument("--ready-marker", type=Path, required=True)
    parser.add_argument("--child-delay", type=float, default=0.4)
    parser.add_argument("--root-sleep", type=float, default=20.0)
    parser.add_argument("--child-sleep", type=float, default=20.0)
    return parser.parse_args()


def _write_pid(path: Path, pid: int, ready_seen: bool) -> None:
    path.write_text(f"{pid},{int(ready_seen)}\n", encoding="utf-8")


def main() -> int:
    args = _arguments()
    timings = (args.child_delay, args.root_sleep, args.child_sleep)
    if (
        not all(math.isfinite(value) for value in timings)
        or args.child_delay < 0
        or args.child_delay > 5
        or args.root_sleep < 0
        or args.root_sleep > 120
        or args.child_sleep <= 0
        or args.child_sleep > 120
    ):
        return 2

    # This marker is emitted by the newly created root itself, before
    # any child creation. It proves the supervisor's arming marker was
    # already present when the documented CLI launched the runtime.
    _write_pid(args.root_pid_file, os.getpid(), args.ready_marker.is_file())
    time.sleep(args.child_delay)  # the descendant is deliberately late
    child = subprocess.Popen(
        [
            sys.executable,
            "-c",
            f"import time; time.sleep({args.child_sleep!r})",
        ],
        close_fds=True,
    )
    args.child_pid_file.write_text(str(child.pid), encoding="utf-8")
    if args.mode == "root-exits":
        args.root_exited_file.write_text("root returning\n", encoding="utf-8")
        return 0

    time.sleep(args.root_sleep)
    args.root_exited_file.write_text("root returning\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
