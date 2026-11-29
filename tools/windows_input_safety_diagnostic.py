"""Read-only input-safety diagnostic (N3-R6).

Owner-observable, bounded and content-free. It reads ONLY the
``activity-diagnostics.json`` file the trusted backend composition
publishes inside the campaign's separate synthetic workspace on
every activity-monitoring lifecycle transition. It never opens any
database (synthetic or otherwise), never starts the backend, never
installs hooks, and never modifies anything.

Usage (owner-side, while the backend runs or after it exits):

    python tools/windows_input_safety_diagnostic.py <synthetic-workspace-dir>

Stage A evidence (metadata observation only): with observation
opted in and no fixture operation executed, the report must show
no installed low-level hooks and no live hook thread - i.e. the
low-level monitoring subsystem is not installed.

Stage B evidence (bounded fixture operation, only after stage A
passes and only under a future campaign approval): during the
operation the report shows the full hook set installed with a
fresh pump heartbeat; after the operation (any outcome) it must
return to no hooks, no live threads, and ``cleanup_unresolved``
false. That post-operation state is the cleanup confirmation.

This tool is diagnostic only; nothing it prints authorizes
anything, and it is not an activation mechanism.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

_DIAGNOSTICS_NAME = "activity-diagnostics.json"
_LL_HOOKS = ("mouse", "keyboard")


def _load(storage_dir: Path) -> dict[str, object] | None:
    target = storage_dir / _DIAGNOSTICS_NAME
    if not target.is_file():
        return None
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(f"usage: {argv[0]} <synthetic-workspace-dir>")
        return 2
    storage_dir = Path(argv[1])
    diagnostics = _load(storage_dir)
    if diagnostics is None:
        print("activity diagnostics: NOT AVAILABLE (no diagnostics file found)")
        print("the backend has not published monitoring diagnostics in this directory")
        return 1

    hooks = diagnostics.get("hooks", {})
    hooks = hooks if isinstance(hooks, dict) else {}
    ll_installed = any(bool(hooks.get(name)) for name in _LL_HOOKS)
    any_hooks = any(bool(value) for value in hooks.values())
    print("activity monitoring diagnostics (bounded, content-free)")
    print(f"  stage: {diagnostics.get('stage')}")
    print(f"  low-level hooks installed: {ll_installed}")
    print(f"  any hooks installed: {any_hooks}")
    print(f"  hook thread alive: {bool(diagnostics.get('thread_alive'))}")
    print(f"  consumer thread alive: {bool(diagnostics.get('consumer_alive'))}")
    print(f"  pump heartbeat age (ms): {diagnostics.get('pump_heartbeat_age_ms')}")
    print(f"  monitoring generation: {diagnostics.get('generation')}")
    print(f"  monitoring healthy: {bool(diagnostics.get('healthy'))}")
    print(f"  operation active: {bool(diagnostics.get('monitoring_operation_active'))}")
    print(f"  monitoring lost latch: {bool(diagnostics.get('monitoring_lost'))}")
    print(f"  queue overflowed: {bool(diagnostics.get('overflowed'))}")
    print(f"  dropped events: {diagnostics.get('dropped_events')}")
    print(f"  cleanup failures: {diagnostics.get('cleanup_failures')}")
    print(f"  cleanup unresolved: {bool(diagnostics.get('cleanup_unresolved'))}")
    print(f"  lifecycle error: {diagnostics.get('lifecycle_error')}")

    cleaned = (
        not any_hooks
        and not diagnostics.get("thread_alive")
        and not diagnostics.get("consumer_alive")
        and not diagnostics.get("cleanup_unresolved")
    )
    print(f"cleanup confirmed (no hooks, no threads, cleanup resolved): {cleaned}")
    if ll_installed:
        print("note: low-level monitoring is INSTALLED in this state")
    else:
        print("note: low-level monitoring is NOT installed in this state")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
