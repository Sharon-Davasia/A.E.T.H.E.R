"""Read-only input-safety diagnostic (N3-R6/R2).

Owner-observable, bounded and content-free. It reads ONLY the
``activity-diagnostics.json`` file the trusted backend composition
publishes in the dedicated campaign evidence directory (a sibling
of the synthetic storage directory, outside the registered
workspace and outside the database directory) on every
activity-monitoring lifecycle transition. It never opens any
database, never starts the backend, never installs hooks, and
never modifies anything.

Usage:

    python tools/windows_input_safety_diagnostic.py <evidence-dir>
        [--expect-commit SHA] [--expect-campaign ID]
        [--expect-session ID] [--expect-generation N] [--stage-a]

Truthfulness contract: required fields and types are validated.
Missing, malformed, stale, or identity-mismatched evidence is
reported as NOT ESTABLISHED with a nonzero exit code - absent
fields are never defaulted into a success claim. A record showing
no hooks, no live threads, and resolved cleanup is reported as a
HISTORICAL CLEANUP RECORD (valid cleanup evidence at any age). A
record claiming live/healthy monitoring is believed only while
fresh (publication age and heartbeat age within bounds). With
``--stage-a`` the tool additionally requires proof that the
low-level monitoring subsystem is not installed (Stage A evidence).
"""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime
from pathlib import Path

_DIAGNOSTICS_NAME = "activity-diagnostics.json"
_LL_HOOKS = ("mouse", "keyboard")
_HOOK_NAMES = ("mouse", "keyboard", "foreground", "focus")
_MAX_LIVE_AGE_SECONDS = 120.0
_MAX_HEARTBEAT_AGE_MS = 5000


class _Invalid(Exception):
    pass


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise _Invalid(message)


def _validate(data: object) -> dict[str, object]:
    _require(isinstance(data, dict), "diagnostics root is not an object")
    record: dict[str, object] = data  # type: ignore[assignment]
    _require(
        isinstance(record.get("candidate_commit"), str), "candidate_commit missing"
    )
    _require(isinstance(record.get("campaign_id"), str), "campaign_id missing")
    _require(isinstance(record.get("session_id"), str), "session_id missing")
    _require(isinstance(record.get("published_at"), str), "published_at missing")
    try:
        datetime.fromisoformat(str(record["published_at"]))
    except ValueError:
        raise _Invalid("published_at malformed") from None
    _require(isinstance(record.get("stage"), str), "stage missing")
    generation = record.get("monitoring_generation")
    _require(
        isinstance(generation, int) and not isinstance(generation, bool),
        "monitoring_generation missing/not an int",
    )
    hooks = record.get("hooks")
    _require(isinstance(hooks, dict), "hooks missing")
    for name in _HOOK_NAMES:
        _require(isinstance(hooks.get(name), bool), f"hooks.{name} missing/not bool")
    for field in ("thread_alive", "consumer_alive", "cleanup_unresolved"):
        _require(isinstance(record.get(field), bool), f"{field} missing/not bool")
    return record


def _parse_args(argv: list[str]) -> tuple[Path, dict[str, str], bool]:
    args = argv[1:]
    if not args:
        raise _Invalid(f"usage: {argv[0]} <evidence-dir> [--expect-*] [--stage-a]")
    directory = Path(args[0])
    expectations: dict[str, str] = {}
    stage_a = False
    index = 1
    while index < len(args):
        token = args[index]
        if token == "--stage-a":
            stage_a = True
            index += 1
            continue
        if token in (
            "--expect-commit",
            "--expect-campaign",
            "--expect-session",
            "--expect-generation",
        ) and index + 1 < len(args):
            expectations[token] = args[index + 1]
            index += 2
            continue
        raise _Invalid(f"unrecognized argument: {token}")
    return directory, expectations, stage_a


def main(argv: list[str]) -> int:
    try:
        directory, expectations, stage_a = _parse_args(argv)
    except _Invalid as exc:
        print(str(exc))
        return 2
    target = directory / _DIAGNOSTICS_NAME
    raw: object = None
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = None
    if raw is None:
        print(
            "activity safety evidence: NOT ESTABLISHED (diagnostics file missing/unreadable)"
        )
        return 1
    try:
        record = _validate(raw)
    except _Invalid as exc:
        print(f"activity safety evidence: NOT ESTABLISHED ({exc})")
        return 1

    identity_checks = (
        ("--expect-commit", "candidate_commit"),
        ("--expect-campaign", "campaign_id"),
        ("--expect-session", "session_id"),
    )
    for flag, field in identity_checks:
        if flag in expectations and expectations[flag] != str(record[field]):
            print(
                f"activity safety evidence: NOT ESTABLISHED "
                f"({field} mismatch: expected {expectations[flag]!r}, "
                f"record has {record[field]!r})"
            )
            return 1
    if "--expect-generation" in expectations:
        try:
            expected_generation = int(expectations["--expect-generation"])
        except ValueError:
            print("activity safety evidence: NOT ESTABLISHED (bad --expect-generation)")
            return 1
        if expected_generation != record["monitoring_generation"]:
            print(
                "activity safety evidence: NOT ESTABLISHED "
                f"(generation mismatch: expected {expected_generation}, "
                f"record has {record['monitoring_generation']})"
            )
            return 1

    hooks = record["hooks"]  # type: ignore[assignment]
    ll_installed = any(bool(hooks[name]) for name in _LL_HOOKS)
    any_hooks = any(bool(hooks[name]) for name in _HOOK_NAMES)
    published_at = datetime.fromisoformat(str(record["published_at"]))
    if published_at.tzinfo is None:
        published_at = published_at.replace(tzinfo=UTC)
    age_seconds = (datetime.now(UTC) - published_at).total_seconds()
    heartbeat_age = record.get("pump_heartbeat_age_ms")

    print("activity monitoring diagnostics (bounded, content-free)")
    print(f"  candidate: {record['candidate_commit']}")
    print(f"  campaign: {record['campaign_id']}")
    print(f"  session: {record['session_id']}")
    print(f"  monitoring generation: {record['monitoring_generation']}")
    print(f"  published at: {record['published_at']} (age {age_seconds:.0f}s)")
    print(f"  stage: {record['stage']}")
    print(f"  low-level hooks installed: {ll_installed}")
    print(f"  any hooks installed: {any_hooks}")
    print(f"  hook thread alive: {record['thread_alive']}")
    print(f"  consumer thread alive: {record['consumer_alive']}")
    print(f"  pump heartbeat age (ms): {heartbeat_age}")
    print(f"  monitoring healthy (at publication): {record.get('healthy')}")
    print(f"  operation active: {record.get('monitoring_operation_active')}")
    print(f"  queue overflowed: {record.get('overflowed')}")
    print(f"  dropped events: {record.get('dropped_events')}")
    print(f"  cleanup failures: {record.get('cleanup_failures')}")
    print(f"  cleanup unresolved: {record['cleanup_unresolved']}")
    print(f"  lifecycle error: {record.get('lifecycle_error')}")

    cleanup_confirmed = (
        not any_hooks
        and not record["thread_alive"]
        and not record["consumer_alive"]
        and not record["cleanup_unresolved"]
    )
    if stage_a:
        if ll_installed or record["thread_alive"] or record["consumer_alive"]:
            print("STAGE A: NOT ESTABLISHED (low-level monitoring is installed)")
            return 1
        print("STAGE A: ESTABLISHED (low-level monitoring not installed)")
        return 0
    if cleanup_confirmed:
        print("evidence: HISTORICAL CLEANUP RECORD (cleanup confirmed)")
        return 0
    # A live-monitoring claim is believed only while fresh.
    if age_seconds > _MAX_LIVE_AGE_SECONDS:
        print("activity safety evidence: NOT ESTABLISHED (stale live record)")
        return 1
    if not isinstance(heartbeat_age, int) or heartbeat_age > _MAX_HEARTBEAT_AGE_MS:
        print(
            "activity safety evidence: NOT ESTABLISHED (heartbeat stale at publication)"
        )
        return 1
    if record.get("healthy") is True and any_hooks:
        print("evidence: LIVE MONITORING RECORD (fresh, healthy at publication)")
        return 0
    print(
        "activity safety evidence: NOT ESTABLISHED (no cleanup, no healthy live state)"
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
