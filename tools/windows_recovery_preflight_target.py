"""Harmless synthetic target for the recovery preflight (W5).

A benign sleeper: optionally spawns one equally benign child
sleeper after a delay, records the child's PID to a file, and
sleeps. It touches no AETHER code, storage, hooks, or artifacts.
Used only by tools/windows_recovery_preflight.py on Windows.
"""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path


def main(argv: list[str]) -> int:
    # argv: <sleep-seconds> [child-pid-file]
    sleep_seconds = float(argv[0]) if argv else 60.0
    child_pid_file = argv[1] if len(argv) > 1 else ""
    if child_pid_file:
        time.sleep(1.0)  # the child is deliberately LATE-created
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        Path(child_pid_file).write_text(str(child.pid), encoding="utf-8")
    time.sleep(sleep_seconds)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
