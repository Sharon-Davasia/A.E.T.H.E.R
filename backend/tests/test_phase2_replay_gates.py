"""Replay refusal on a fresh authenticated live session (WP03 CP13, part B(ii)).

A recovered task must not be replayable, and the refusal must not depend on a
single check that a future refactor could weaken. Three *independent* gates
stand between a restarted session and a second mutation:

1. **recovered-task gate** - the task is reported ``recovery_required`` (still
   ``PAUSED``) and carries no proven settlement, so there is nothing to
   replay;
2. **exact-plan gate** - proposal bytes live only in the bridge's in-memory
   proposal table and are never persisted, so a restarted session has no
   content to execute (``proposed_content_unavailable``);
3. **consumed-authority gate** - the exact-approval grant was already consumed
   before the crash, and the executor's scope check refuses a second spend.

Each test below isolates one gate and shows it refuses *on its own*. The
shared fixture deliberately does **not** restore or re-issue stale authority
to "make the gate testable": the spent grant stays spent, exactly as it is
after a real crash.

The session is an authenticated one: the bridge is the live trusted surface
the channel service drives, built over the real composed object graph.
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
from aether.core.persistence.sqlite_store import _EXECUTION_TRANSITIONS, SQLiteTaskStore

PROPOSED = b"replay must never happen\r\n"
GESTURE_KEY = b"k" * 32


# ---------------------------------------------------------------------------
# Harness
# ---------------------------------------------------------------------------


def _world(tmp_path: Path, monkeypatch):
    project = tmp_path / "project"
    project.mkdir(parents=True, exist_ok=True)
    (project / "sample.txt").write_bytes(b"original\r\n")
    store = stage4_store(tmp_path, monkeypatch)
    composition = TrustedComposition.build(
        store=store,
        gesture_key=GESTURE_KEY,
        clock=lambda: NOW,
        activation_scope=ActivationScope(project_root=project),
    )
    return store, composition, LiveBridge(composition), project


def _restart(tmp_path: Path, monkeypatch):
    activation_state(monkeypatch, activated=True)
    store = SQLiteTaskStore(tmp_path / "store.sqlite3")
    composition = TrustedComposition.build(
        store=store,
        gesture_key=GESTURE_KEY,
        clock=lambda: NOW,
        activation_scope=ActivationScope(project_root=tmp_path / "project"),
    )
    return store, composition, LiveBridge(composition)


class _Crash(BaseException):
    """Stands in for the process dying at a durable checkpoint."""


def _plan_task(bridge: LiveBridge, project: Path) -> tuple[str, str]:
    registered = bridge.register_project({"alias": "proj", "path": str(project)})
    assert "rootId" in registered, registered
    resolved = bridge.resolve_resource(
        {"rootId": str(registered["rootId"]), "relativePath": "sample.txt"}
    )
    assert "resourceId" in resolved, resolved
    task = bridge.create_task({"goal": "attempted replay"})
    planned = bridge.plan_task(
        {
            "taskId": task["taskId"],
            "goal": "apply_edit",
            "resourceId": str(resolved["resourceId"]),
            "proposedContentBase64": base64.b64encode(PROPOSED).decode(),
        }
    )
    assert "preview" in planned, planned
    return str(task["taskId"]), str(resolved["resourceId"])


def _approve(bridge: LiveBridge, composition: TrustedComposition, task_id: str) -> None:
    begun = bridge.begin_gesture({"taskId": task_id})
    assert "nonce" in begun, begun
    binding = composition.gesture_binding(UUID(begun["binding"]["taskId"]))
    signed = composition.gestures.sign(
        nonce=begun["nonce"], binding=binding, user_intent="APPROVE"
    )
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


def _crash_after_consume(
    bridge: LiveBridge, composition: TrustedComposition, task_id: str
) -> None:
    """Die after the durable spend but before any journal intent.

    This is the strongest replay scenario: the authority is genuinely gone,
    no verified receipt proves what it was for, and the target file is
    untouched. Nothing about the refusal depends on the file having changed.
    """

    _approve(bridge, composition, task_id)

    import aether.core.edits.executor as executor_module

    original = executor_module.EditExecutor._begin_journal

    def die_before_journal(self, *args, **kwargs):
        raise _Crash()

    executor_module.EditExecutor._begin_journal = die_before_journal
    try:
        with pytest.raises(_Crash):
            bridge.execute_edit({"taskId": task_id})
    finally:
        executor_module.EditExecutor._begin_journal = original


def _spent_uses(tmp_path: Path, task_id: str) -> int:
    connection = sqlite3.connect(str(tmp_path / "store.sqlite3"))
    try:
        return int(
            connection.execute(
                "SELECT COUNT(*) FROM exact_approval_grant_consumptions WHERE task_id = ?",
                (task_id,),
            ).fetchone()[0]
        )
    finally:
        connection.close()


def _approval_id(composition: TrustedComposition, task_id: str) -> UUID:
    task = composition.store.get_task(UUID(task_id))
    plan = composition.store.get_plan(UUID(task_id), int(task.plan_revision))
    return UUID(str(plan.steps[0].arguments["approval_id"]))


def _prepare_spent_crash(tmp_path: Path, monkeypatch) -> tuple[str, Path]:
    store, composition, bridge, project = _world(tmp_path, monkeypatch)
    task_id, _resource_id = _plan_task(bridge, project)
    _crash_after_consume(bridge, composition, task_id)
    assert _spent_uses(tmp_path, task_id) == 1, "the crash window did not consume authority"
    composition.close()
    store.close()
    return task_id, project


# ---------------------------------------------------------------------------
# Gate 1: the recovered-task gate refuses on its own
# ---------------------------------------------------------------------------


def test_recovered_task_gate_refuses_replay_by_itself(tmp_path, monkeypatch) -> None:
    task_id, project = _prepare_spent_crash(tmp_path, monkeypatch)

    store, composition, bridge = _restart(tmp_path, monkeypatch)
    try:
        registered = bridge.register_project({"alias": "proj", "path": str(project)})
        assert "rootId" in registered, registered

        # The task is still unresolved: the recovery surface says so.
        status = bridge.recovery_status({})
        assert status["status"] == "recovery_required", status
        reported = {item["taskId"] for item in status["results"]}
        assert task_id in reported, status
        assert str(composition.store.get_task(UUID(task_id)).state) == "PAUSED"

        # ... and executing it is refused for that reason. The reported code
        # identifies the recovery gate, not a missing proposal.
        attempted = bridge.execute_edit({"taskId": task_id})
        assert attempted["status"] == "unavailable", attempted
        assert attempted["reason"] == "startup_reconciliation_required", attempted

        # Nothing was written and no second spend happened.
        assert (project / "sample.txt").read_bytes() == b"original\r\n"
        assert _spent_uses(tmp_path, task_id) == 1
    finally:
        composition.close()
        store.close()


# ---------------------------------------------------------------------------
# Gate 2: the exact-plan gate refuses when recovery is no longer pending
# ---------------------------------------------------------------------------


def test_exact_plan_gate_refuses_without_recovered_task_state(tmp_path, monkeypatch) -> None:
    """Even with the recovery gate neutralised, replay needs the exact bytes.

    The task is moved out of ``PAUSED`` (so it no longer trips the
    recovered-task gate) without any verified receipt. The bridge must then
    refuse because the proposal content it would have to execute existed only
    in the dead process's memory: nothing reconstructs it from the plan.
    """

    task_id, project = _prepare_spent_crash(tmp_path, monkeypatch)

    store, composition, bridge = _restart(tmp_path, monkeypatch)
    try:
        bridge.register_project({"alias": "proj", "path": str(project)})
        # Neutralise gate 1 only (metadata transition, no receipt evidence).
        composition.store.transition_task(
            UUID(task_id), PersistentTaskState.CANCELLED
        )
        composition.unresolved_task_ids = frozenset()

        attempted = bridge.execute_edit({"taskId": task_id})
        assert attempted["status"] == "unavailable", attempted
        assert attempted["reason"] == "proposed_content_unavailable", attempted
        assert (project / "sample.txt").read_bytes() == b"original\r\n"
        assert _spent_uses(tmp_path, task_id) == 1
    finally:
        composition.close()
        store.close()


# ---------------------------------------------------------------------------
# Gate 3: the consumed-authority gate refuses the second spend
# ---------------------------------------------------------------------------


def test_consumed_authority_gate_refuses_the_second_spend(tmp_path, monkeypatch) -> None:
    """The ledger itself is the last line of defence.

    Both earlier gates are bypassed in the harness by replaying the *exact*
    original request through a fresh bridge that is handed the original
    proposal bytes - i.e. we simulate a hypothetical future refactor that
    wrongly persisted proposal content. The exact-approval grant has already
    been consumed, so the executor's scope check must still refuse.
    """

    task_id, project = _prepare_spent_crash(tmp_path, monkeypatch)
    store, composition, bridge = _restart(tmp_path, monkeypatch)
    try:
        registered = bridge.register_project({"alias": "proj", "path": str(project)})
        assert "rootId" in registered, registered
        # Neutralise gates 1 and 2. AWAITING_APPROVAL is a state the store
        # genuinely permits to enter PRECHECK, so the only thing left that can
        # refuse is the ledger's own scope/consumption check.
        # PAUSED -> PLANNING -> PREVIEW_READY -> AWAITING_APPROVAL is the
        # store's own legal path back to a pre-execution state (a fresh
        # consent round). No receipt evidence is created by any of it.
        for target in (
            PersistentTaskState.PLANNING,
            PersistentTaskState.PREVIEW_READY,
            PersistentTaskState.AWAITING_APPROVAL,
        ):
            composition.store.transition_task(UUID(task_id), target)
        # Re-issue resource identity (a metadata read only). This is NOT
        # authority: it only removes the registry gate so the *ledger* is what
        # refuses.
        bridge.resolve_resource(
            {"rootId": registered["rootId"], "relativePath": "sample.txt"}
        )
        composition.unresolved_task_ids = frozenset()
        task = composition.store.get_task(UUID(task_id))
        bridge._proposed[(str(task_id), int(task.plan_revision))] = PROPOSED

        attempted = bridge.execute_edit({"taskId": task_id})
        assert attempted["status"] == "unavailable", attempted
        assert attempted["reason"] == "GRANT_EXHAUSTED", (
            "the consumed-authority gate must be what refuses; "
            f"got {attempted['reason']!r}"
        )
        # A refused attempt settles the task into a terminal state with no
        # outbound execution edge, so a second attempt cannot even start.
        settled = str(composition.store.get_task(UUID(task_id)).state)
        assert settled in {"FAILED", "DENIED"}, settled
        assert not _EXECUTION_TRANSITIONS.get(PersistentTaskState(settled)), (
            f"{settled} must have no execution transitions after a denial"
        )
        assert (project / "sample.txt").read_bytes() == b"original\r\n"
        assert _spent_uses(tmp_path, task_id) == 1, "authority was spent twice"
    finally:
        composition.close()
        store.close()


# ---------------------------------------------------------------------------
# Cross-cutting: no gate is satisfied by stale authority being made usable
# ---------------------------------------------------------------------------


def test_spent_authority_stays_spent_and_is_never_reissued(tmp_path, monkeypatch) -> None:
    task_id, project = _prepare_spent_crash(tmp_path, monkeypatch)
    store, composition, bridge = _restart(tmp_path, monkeypatch)
    try:
        bridge.register_project({"alias": "proj", "path": str(project)})
        approval = _approval_id(composition, task_id)
        assert composition.ledger is not None
        status = composition.ledger.status(approval)
        assert status.uses_remaining == 0, "the consumed grant must stay consumed"
        # Unused grants are revoked at startup; a *used* one must never be
        # restored to make a replay test pass.
        assert _spent_uses(tmp_path, task_id) == 1
    finally:
        composition.close()
        store.close()


def test_terminal_states_have_no_execution_edges() -> None:
    """Structural backstop: COMPLETED cannot be walked back into execution."""

    for terminal in (
        PersistentTaskState.COMPLETED,
        PersistentTaskState.PARTIALLY_COMPLETED,
        PersistentTaskState.CANCELLED,
    ):
        assert not _EXECUTION_TRANSITIONS.get(terminal), (
            f"{terminal} must have no outbound execution transitions"
        )


def test_proposal_bytes_are_never_persisted_to_the_database(tmp_path, monkeypatch) -> None:
    """The exact-plan gate is structural: the bytes exist only in memory."""

    store, composition, bridge, project = _world(tmp_path, monkeypatch)
    try:
        _plan_task(bridge, project)
    finally:
        composition.close()
        store.close()

    needles = (PROPOSED, base64.b64encode(PROPOSED))
    for database in tmp_path.glob("*.sqlite3"):
        payload = database.read_bytes()
        for needle in needles:
            assert needle not in payload, (
                f"{database.name} persisted the approved proposal bytes; "
                "a restarted session could then replay them"
            )
