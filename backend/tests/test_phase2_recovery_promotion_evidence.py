"""Recovery promotion must distinguish "never executed" from "contradictory".

WP03 Checkpoint 13, part B(i).

``TrustedComposition._promote_verified_recovered_tasks`` settles a task that
paused in ``POSTCHECK`` across a restart. Promotion is only sound when *every*
step of the exact persisted plan is proven applied by a verified receipt bound
to the same intent, consumption and approval.

The earlier implementation skipped any step whose attempt history was not
exactly ``["VERIFIED"]``:

    attempts = [intent for intent in ... if intent.state == "VERIFIED"]
    if len(attempts) != 1:
        continue

That made "no attempt" and "contradictory attempts" indistinguishable, and
since the trusted bridge plans exactly one edit step, skipping the only step
left ``successful`` empty and the code fell through to ``continue`` - the task
silently stayed in ``PAUSED``. Worse, the same shape would have allowed a
one-step plan whose step *was* proven to be promoted to ``COMPLETED`` even if
other historical attempts for that task contradicted it.

These tests drive the real crash path (the process dies after the target swap,
before verification completes), then rewrite only the journal's historical
attempt rows to construct the contradictory-evidence cases. Nothing here
fabricates a receipt: ``File A`` is always genuine; ``File B`` evidence is
either genuinely absent, genuinely settled differently, or duplicated.
"""

from __future__ import annotations

import base64
import sqlite3
from pathlib import Path
from uuid import UUID

import pytest
from stage4_support import NOW, activation_state, stage4_store

from aether.channel.live_bridge import LiveBridge
from aether.core.composition import ActivationScope, TrustedComposition
from aether.core.persistence.models import PersistentTaskState
from aether.core.persistence.sqlite_store import SQLiteTaskStore

PROPOSED = b"recovered contents\r\n"
GESTURE_KEY = b"k" * 32


# ---------------------------------------------------------------------------
# Harness: the same crash boundary the accepted recovery tests use
# ---------------------------------------------------------------------------


def _project(tmp_path: Path) -> Path:
    project = tmp_path / "project"
    project.mkdir(parents=True, exist_ok=True)
    (project / "sample.txt").write_bytes(b"original contents\r\n")
    return project


def _world(tmp_path: Path, monkeypatch):
    project = _project(tmp_path)
    store = stage4_store(tmp_path, monkeypatch)
    composition = TrustedComposition.build(
        store=store,
        gesture_key=GESTURE_KEY,
        clock=lambda: NOW,
        activation_scope=ActivationScope(project_root=project),
    )
    return store, composition, LiveBridge(composition), project


def _restart(tmp_path: Path, monkeypatch):
    """Rebuild over the same durable files with an empty registry."""

    activation_state(monkeypatch, activated=True)
    store = SQLiteTaskStore(tmp_path / "store.sqlite3")
    composition = TrustedComposition.build(
        store=store,
        gesture_key=GESTURE_KEY,
        clock=lambda: NOW,
        activation_scope=ActivationScope(project_root=tmp_path / "project"),
    )
    return store, composition, LiveBridge(composition)


class _CrashAtVerifiedCheckpoint(BaseException):
    """The process dies at the real ``verified`` checkpoint.

    That is the only window that produces a ``POSTCHECK`` restart origin:
    the durable verified receipt already exists, the journal still reads
    ``INTENT_RECORDED`` (its resolution follows the checkpoint), and the
    task has not yet reached ``COMPLETED``. This is exactly the state
    startup promotion is meant to settle from evidence.
    """


def _crash_mid_mutation(bridge: LiveBridge, composition: TrustedComposition, task_id: str):
    begun = bridge.begin_gesture({"taskId": task_id})
    binding = composition.gesture_binding(UUID(begun["binding"]["taskId"]))
    signed = composition.gestures.sign(nonce=begun["nonce"], binding=binding, user_intent="APPROVE")
    submitted = bridge.submit_gesture(
        {
            "nonce": signed.nonce,
            "binding": begun["binding"],
            "assertedAt": signed.asserted_at.isoformat(),
            "userIntent": signed.user_intent,
            "signature": signed.signature,
        }
    )
    assert "approvalId" in submitted, submitted

    import aether.core.edits.executor as executor_module

    real_apply = executor_module.EditExecutor.apply

    def apply_then_die(self, request, **kwargs):
        checkpoint = kwargs.get("checkpoint")

        def die_after_verified(phase: str) -> None:
            if checkpoint is not None:
                checkpoint(phase)
            if phase == "verified":
                raise _CrashAtVerifiedCheckpoint()

        kwargs["checkpoint"] = die_after_verified
        return real_apply(self, request, **kwargs)

    original = executor_module.EditExecutor.apply
    executor_module.EditExecutor.apply = apply_then_die
    try:
        with pytest.raises(_CrashAtVerifiedCheckpoint):
            bridge.execute_edit({"taskId": task_id})
    finally:
        executor_module.EditExecutor.apply = original


def _prepare_crash(tmp_path: Path, monkeypatch) -> tuple[str, Path]:
    store, composition, bridge, project = _world(tmp_path, monkeypatch)
    registered = bridge.register_project({"alias": "proj", "path": str(project)})
    resolved = bridge.resolve_resource(
        {"rootId": str(registered["rootId"]), "relativePath": "sample.txt"}
    )
    task = bridge.create_task({"goal": "replace one token in sample.txt"})
    planned = bridge.plan_task(
        {
            "taskId": task["taskId"],
            "goal": "apply_edit",
            "resourceId": str(resolved["resourceId"]),
            "proposedContentBase64": base64.b64encode(PROPOSED).decode(),
        }
    )
    assert "preview" in planned, planned
    task_id = str(task["taskId"])
    _crash_mid_mutation(bridge, composition, task_id)
    composition.close()
    store.close()
    return task_id, project


def _journal_path(tmp_path: Path) -> Path:
    """Locate the journal the composition actually opened.

    The composition derives sibling file names from the store's database
    stem, so the test must not guess "<tmp>/journal.sqlite3".
    """

    matches = sorted(tmp_path.glob("*.journal.sqlite3"))
    assert len(matches) == 1, f"expected exactly one journal, found {matches}"
    return matches[0]


def _journal_attempts(tmp_path: Path, task_id: str) -> list[tuple[str, str, str]]:
    """(intent_id, step_id, state) for every durable attempt of the task."""

    connection = sqlite3.connect(str(_journal_path(tmp_path)))
    try:
        return connection.execute(
            "SELECT intent_id, step_id, state FROM mutation_intents"
            " WHERE task_id = ? ORDER BY attempted_at, intent_id",
            (task_id,),
        ).fetchall()
    finally:
        connection.close()


def _rewrite_attempt_state(tmp_path: Path, intent_id: str, state: str) -> None:
    connection = sqlite3.connect(str(_journal_path(tmp_path)))
    try:
        connection.execute(
            "UPDATE mutation_intents SET state = ? WHERE intent_id = ?", (state, intent_id)
        )
        connection.commit()
    finally:
        connection.close()


def _duplicate_attempt(tmp_path: Path, intent_id: str) -> None:
    """Copy one historical attempt under a new intent id (same step)."""

    connection = sqlite3.connect(str(_journal_path(tmp_path)))
    try:
        row = connection.execute(
            "SELECT * FROM mutation_intents WHERE intent_id = ?", (intent_id,)
        ).fetchone()
        assert row is not None
        columns = [item[1] for item in connection.execute("PRAGMA table_info(mutation_intents)")]
        values = dict(zip(columns, row, strict=True))
        values["intent_id"] = "99999999-9999-4999-8999-999999999999"
        # The clone must not collide with the receipt it points at; a
        # duplicated attempt with the same receipt is exactly the ambiguity
        # under test.
        placeholders = ", ".join("?" for _ in columns)
        connection.execute(
            f"INSERT INTO mutation_intents ({', '.join(columns)}) VALUES ({placeholders})",
            [values[column] for column in columns],
        )
        # A duplicate must not land on the exact same timestamp: the
        # unique index is (task, step, attempted_at), and the point of the
        # case is an ambiguous history, not a schema violation. The column
        # holds an ISO-8601 string, so shift it as a timestamp.
        connection.execute(
            "UPDATE mutation_intents SET attempted_at = ? WHERE intent_id = ?",
            ("2099-01-01T00:00:00+00:00", values["intent_id"]),
        )
        connection.commit()
    finally:
        connection.close()


def _register(bridge: LiveBridge, project: Path) -> str:
    registered = bridge.register_project({"alias": "proj", "path": str(project)})
    assert "rootId" in registered, registered
    return str(registered["rootId"])


def _state(composition: TrustedComposition, task_id: str) -> str:
    return str(composition.store.get_task(UUID(task_id)).state)


def _pending(composition: TrustedComposition) -> int:
    assert composition.consumption is not None
    return len(composition.consumption.pending())


# ---------------------------------------------------------------------------
# A. Valid File A evidence alone settles the task (regression: this must keep
#    working now that "unproven" aborts promotion).
# ---------------------------------------------------------------------------


def test_genuine_single_step_evidence_still_settles_the_task(tmp_path, monkeypatch) -> None:
    task_id, project = _prepare_crash(tmp_path, monkeypatch)
    assert (project / "sample.txt").read_bytes() == PROPOSED

    store, composition, bridge = _restart(tmp_path, monkeypatch)
    try:
        _register(bridge, project)
        assert _state(composition, task_id) == str(PersistentTaskState.COMPLETED)
        assert composition.recovery_promotion_refusals == {}
    finally:
        composition.close()
        store.close()


# ---------------------------------------------------------------------------
# B. Contradictory historical attempts keep the task recovery-required
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("conflict", "expected_reason", "refusal_recorded"),
    [
        ("failed", "recovery_step_history_contradictory", True),
        ("abandoned", "recovery_step_history_contradictory", True),
        # A duplicated attempt is *also* an unresolved intent, so the task is
        # refused one gate earlier (open_intents) and promotion never runs.
        # The refusal reason therefore comes from the reconciler, not from
        # promotion - but the task must not settle either way.
        ("duplicate", None, False),
    ],
)
def test_conflicting_attempt_history_never_settles(
    tmp_path, monkeypatch, conflict: str, expected_reason: str | None, refusal_recorded: bool
) -> None:
    task_id, project = _prepare_crash(tmp_path, monkeypatch)
    attempts = _journal_attempts(tmp_path, task_id)
    assert len(attempts) == 1, attempts
    intent_id, _step_id, _state_before = attempts[0]

    if conflict == "duplicate":
        _duplicate_attempt(tmp_path, intent_id)
        remaining = _journal_attempts(tmp_path, task_id)
        assert len(remaining) == 2, f"duplicate was not stored: {remaining}"
    else:
        _rewrite_attempt_state(tmp_path, intent_id, conflict.upper())

    store, composition, bridge = _restart(tmp_path, monkeypatch)
    try:
        _register(bridge, project)
        # The target really does hold the approved bytes; the *record* is what
        # is contradictory. Promotion must refuse rather than pick a winner.
        assert (project / "sample.txt").read_bytes() == PROPOSED
        assert _state(composition, task_id) == str(PersistentTaskState.PAUSED)
        if refusal_recorded:
            assert expected_reason is not None
            assert task_id in composition.recovery_promotion_refusals, (
                "a contradictory historical attempt must record why promotion refused"
            )
            assert expected_reason in composition.recovery_promotion_refusals[task_id]
        else:
            # Refused earlier, by an independent gate. It must still not be
            # settled, and the reconciler must say why.
            assert task_id not in composition.recovery_promotion_refusals

        # The consumed grant is preserved: refusing to settle is not a licence
        # to restore authority. Whether the local projection is still PENDING
        # depends on which gate refused (the reconciler may resolve a spend it
        # has independently proven), so assert the authoritative fact that
        # matters: the grant has no uses left.
        status = composition.ledger.status(
            UUID(
                str(
                    composition.store.get_plan(
                        UUID(task_id),
                        int(composition.store.get_task(UUID(task_id)).plan_revision),
                    )
                    .steps[0]
                    .arguments["approval_id"]
                )
            )
        )
        assert status.uses_remaining == 0, "the consumed grant must stay consumed"

        # The task still reports recovery-required through the live surface.
        reported = bridge.recovery_status({})
        assert reported["status"] == "recovery_required", reported
        assert any(item["taskId"] == task_id for item in reported["results"]), reported
    finally:
        composition.close()
        store.close()


def test_settled_historical_record_blocks_promotion_permanently(tmp_path, monkeypatch) -> None:
    """A second restart must not forget the contradiction."""

    task_id, project = _prepare_crash(tmp_path, monkeypatch)
    attempts = _journal_attempts(tmp_path, task_id)
    _rewrite_attempt_state(tmp_path, attempts[0][0], "FAILED")

    for attempt in range(2):
        store, composition, bridge = _restart(tmp_path, monkeypatch)
        try:
            _register(bridge, project)
            assert _state(composition, task_id) == str(PersistentTaskState.PAUSED), (
                f"restart {attempt} settled a task with contradictory history"
            )
            assert "recovery_step_history_contradictory" in (
                composition.recovery_promotion_refusals.get(task_id, [])
            )
        finally:
            composition.close()
            store.close()


# ---------------------------------------------------------------------------
# C. "Never executed" stays distinguishable from "contradictory"
# ---------------------------------------------------------------------------


def test_never_executed_task_is_not_promoted_and_not_contradictory(tmp_path, monkeypatch) -> None:
    """No attempt row at all is a different case from a settled row."""

    store, composition, bridge, project = _world(tmp_path, monkeypatch)
    registered = bridge.register_project({"alias": "proj", "path": str(project)})
    resolved = bridge.resolve_resource(
        {"rootId": str(registered["rootId"]), "relativePath": "sample.txt"}
    )
    task = bridge.create_task({"goal": "no mutation is attempted"})
    bridge.plan_task(
        {
            "taskId": task["taskId"],
            "goal": "apply_edit",
            "resourceId": str(resolved["resourceId"]),
            "proposedContentBase64": base64.b64encode(PROPOSED).decode(),
        }
    )
    task_id = str(task["taskId"])
    assert _journal_attempts(tmp_path, task_id) == []
    composition.close()
    store.close()

    store, composition, bridge = _restart(tmp_path, monkeypatch)
    try:
        _register(bridge, project)
        # Never executed: the plan was approved but no attempt exists, so the
        # task is not settled. Crucially it is *not* reported as contradictory
        # history either - the two cases must remain distinguishable in the
        # durable record so an operator can act on them differently.
        assert _state(composition, task_id) == str(PersistentTaskState.PAUSED)
        assert task_id not in composition.recovery_promotion_refusals
        assert (project / "sample.txt").read_bytes() == b"original contents\r\n"
    finally:
        composition.close()
        store.close()


def test_refusals_are_reported_on_the_composition_not_on_the_store(tmp_path, monkeypatch) -> None:
    """Refusal records are in-memory metadata; nothing is persisted."""

    task_id, project = _prepare_crash(tmp_path, monkeypatch)
    attempts = _journal_attempts(tmp_path, task_id)
    _rewrite_attempt_state(tmp_path, attempts[0][0], "ABANDONED")

    store, composition, bridge = _restart(tmp_path, monkeypatch)
    try:
        _register(bridge, project)
        assert composition.recovery_promotion_refusals, "refusal was not recorded"
        tables = {
            row[0]
            for row in store._connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert not {name for name in tables if "refusal" in name}, (
            "promotion refusals must not create durable schema"
        )
    finally:
        composition.close()
        store.close()
