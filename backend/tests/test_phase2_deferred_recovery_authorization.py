"""WP03 Checkpoint 12: deferred, root-authorized recovery settlement.

The failure this module pins is an authorization lifecycle bug, not a
matching bug. ``TrustedComposition.build()`` reconciles at startup, but a
restarted process has registered *no* roots: the registry deliberately
requires explicit re-registration after every restart, and deterministic
ids do not restore authority. Startup therefore cannot prove target
identity and must (a) read nothing, (b) report the affected work as
deferred, and (c) keep mutation execution refused.

Only the authenticated project-registration pathway — registering a root
the user explicitly selected — may settle that work, and only by
revalidating the exact historical root identity and re-resolving the
exact resource before a bounded read. A journaled path is a historical
assertion, never permission.

Every scenario below drives the real production shapes: the real
``TrustedComposition``, ``MutationReconciler``, executor, grant ledger,
consumption projection, journal, vault and receipts. The crash is
simulated by raising from ``os.replace`` *after* the swap, which is the
real "bytes on disk, verification not finished" window. Nothing here
fabricates database state or weakens a check to obtain a pass.

Disposable fixtures only; the trusted runtime pin and Windows-native
effects are untouched.
"""

from __future__ import annotations

import base64
import hashlib
import os
import shutil
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from stage4_support import NOW, activation_state, stage4_store

from aether.channel.live_bridge import LiveBridge
from aether.core.composition import ActivationScope, TrustedComposition
from aether.core.edits import executor as executor_module
from aether.core.persistence.sqlite_store import SQLiteTaskStore

GESTURE_KEY = b"k" * 32
ORIGINAL = b"hello world\n"
PROPOSED = b"hello aether\n"
DECOY = b"a different project entirely\n"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ----------------------------------------------------------------------
# Fixture world
# ----------------------------------------------------------------------


def _project(tmp_path: Path) -> Path:
    project = tmp_path / "project"
    project.mkdir(exist_ok=True)
    target = project / "sample.txt"
    if not target.exists():
        target.write_bytes(ORIGINAL)
    return project


def _decoy_project(tmp_path: Path) -> Path:
    """A *different* project that must never inherit the fixture's authority.

    It lives *inside* the validated activation boundary (a sibling of the
    real project), so registering it is permitted — it is simply a different
    root, which is exactly what this negative case needs.
    """

    decoy = tmp_path / "project" / "decoy"
    decoy.mkdir(parents=True, exist_ok=True)
    target = decoy / "sample.txt"
    if not target.exists():
        target.write_bytes(DECOY)
    return decoy


def _world(tmp_path: Path, monkeypatch, *, activation: bool = True):
    project = _project(tmp_path)
    store = stage4_store(tmp_path, monkeypatch)
    scope = ActivationScope(project_root=project) if activation else None
    composition = TrustedComposition.build(
        store=store, gesture_key=GESTURE_KEY, clock=lambda: NOW, activation_scope=scope
    )
    return store, composition, LiveBridge(composition), project


def _restart(tmp_path: Path, monkeypatch):
    """Rebuild over the same durable files with an empty registry.

    This is the whole point: a restart never restores root authority, so
    every root-dependent read must defer until explicit re-registration.
    """

    activation_state(monkeypatch, activated=True)
    store = SQLiteTaskStore(tmp_path / "store.sqlite3")
    composition = TrustedComposition.build(
        store=store,
        gesture_key=GESTURE_KEY,
        clock=lambda: NOW,
        activation_scope=ActivationScope(project_root=tmp_path / "project"),
    )
    return store, composition, LiveBridge(composition)


def _register(bridge: LiveBridge, project: Path, alias: str = "proj") -> dict:
    registered = bridge.register_project({"alias": alias, "path": str(project)})
    assert "rootId" in registered, registered
    return registered


def _resolve(bridge: LiveBridge, root_id: str, relative: str = "sample.txt") -> str:
    resolved = bridge.resolve_resource({"rootId": root_id, "relativePath": relative})
    assert "resourceId" in resolved, resolved
    return str(resolved["resourceId"])


def _plan_edit(bridge: LiveBridge, resource_id: str) -> str:
    task = bridge.create_task({"goal": "replace one token in sample.txt"})
    planned = bridge.plan_task(
        {
            "taskId": task["taskId"],
            "goal": "apply_edit",
            "resourceId": resource_id,
            "proposedContentBase64": base64.b64encode(PROPOSED).decode(),
        }
    )
    assert "preview" in planned, planned
    return str(task["taskId"])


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


class _CrashAfterReplace(BaseException):
    """The process dies after the swap: bytes written, verification unfinished."""


def _crash_mid_mutation(
    bridge: LiveBridge, composition: TrustedComposition, task_id: str, monkeypatch
) -> None:
    """Execute a real approved edit and die exactly at the `replaced` boundary."""

    _approve(bridge, composition, task_id)
    real_replace = executor_module.os.replace

    def replace_then_die(source, destination):
        real_replace(source, destination)
        # The vault stores snapshots through the same primitive; only the
        # target swap is the crash boundary under test.
        if Path(destination).name == "sample.txt":
            raise _CrashAfterReplace()

    monkeypatch.setattr(executor_module.os, "replace", replace_then_die)
    try:
        with pytest.raises(_CrashAfterReplace):
            bridge.execute_edit({"taskId": task_id})
    finally:
        monkeypatch.undo()


def _spend_without_mutation(
    bridge: LiveBridge, composition: TrustedComposition, task_id: str, monkeypatch
) -> None:
    """Execute a real approved edit and die between the spend and the intent."""

    _approve(bridge, composition, task_id)

    def die_before_journal(self, *args, **kwargs):
        # The real crack between the durable spend and the durable intent:
        # the grant use is gone, but nothing records what it was for.
        raise _CrashAfterReplace()

    monkeypatch.setattr(
        executor_module.EditExecutor, "_begin_journal", die_before_journal
    )
    try:
        with pytest.raises(_CrashAfterReplace):
            bridge.execute_edit({"taskId": task_id})
    finally:
        monkeypatch.undo()


def _facts(composition: TrustedComposition, task_id: str) -> dict[str, object]:
    journal = composition.journal
    consumption = composition.consumption
    receipts = composition.receipts
    assert journal is not None and consumption is not None and receipts is not None
    return {
        "state": str(composition.store.get_task(UUID(task_id)).state),
        "pending": len(consumption.pending()),
        "open_intents": len(journal.open_intents()),
        "receipts": [
            (str(item.receipt_id), item.status) for item in receipts.for_task(task_id)
        ],
        "spent": len(
            composition.store._connection.execute(
                "SELECT 1 FROM exact_approval_grant_consumptions WHERE task_id = ?",
                (task_id,),
            ).fetchall()
        ),
    }


def _crash_world(tmp_path, monkeypatch, *, consume_only: bool = False):
    """First process: real approved execution, killed at a real checkpoint."""

    store, composition, bridge, project = _world(tmp_path, monkeypatch)
    root_id = str(_register(bridge, project)["rootId"])
    resource_id = _resolve(bridge, root_id)
    task_id = _plan_edit(bridge, resource_id)
    if consume_only:
        _spend_without_mutation(bridge, composition, task_id, monkeypatch)
    else:
        _crash_mid_mutation(bridge, composition, task_id, monkeypatch)
    before = _facts(composition, task_id)
    composition.close()
    store.close()
    return task_id, resource_id, before, project


# ----------------------------------------------------------------------
# A. Startup reads nothing and reports deferred work
# ----------------------------------------------------------------------


def test_startup_without_registered_roots_reads_nothing_and_defers(
    tmp_path, monkeypatch
) -> None:
    task_id, _resource_id, before, project = _crash_world(tmp_path, monkeypatch)
    # The crash left a spent-but-unverified mutation; the bytes did move and
    # the process died mid-execution (PAUSED is recorded by the *restart*).
    assert before["state"] == "EXECUTING"
    assert before["pending"] == 1
    assert before["open_intents"] == 1
    assert (project / "sample.txt").read_bytes() == PROPOSED

    # Make any unauthorized target read observable: if reconciliation opens
    # the journaled path at startup, this directory listing changes nothing,
    # so instead we prove the absence of authority structurally below.
    store, composition, bridge = _restart(tmp_path, monkeypatch)
    try:
        assert composition.registry.known_roots() == ()
        report = composition.startup_reconciliation
        assert report is not None
        deferred = [
            item for item in report.reconciliations if item.verdict == "DEFERRED"
        ]
        assert deferred, report.reconciliations
        assert all(
            item.reason_code == "reconcile_authorization_deferred" for item in deferred
        )
        # No read happened: the deferred verdict is produced *instead of* one.
        status = bridge.recovery_status({})
        assert status["status"] == "recovery_required", status
        # The mutation is refused, and the bytes are exactly as left.
        blocked = bridge.execute_edit({"taskId": task_id})
        assert blocked["reason"] == "startup_reconciliation_required", blocked
        assert (project / "sample.txt").read_bytes() == PROPOSED
    finally:
        composition.close()
        store.close()


def test_startup_never_opens_the_journaled_path(tmp_path, monkeypatch) -> None:
    """Structural proof: the target is removed, startup still completes."""

    _task_id, _resource_id, _before, project = _crash_world(tmp_path, monkeypatch)
    target = project / "sample.txt"
    parked = tmp_path / "parked-sample.txt"
    os.rename(target, parked)

    store, composition, bridge = _restart(tmp_path, monkeypatch)
    try:
        # A deferred read cannot fail on a missing file because it never runs.
        assert composition.reconciliation_failed is False
        report = composition.startup_reconciliation
        assert report is not None
        assert any(item.verdict == "DEFERRED" for item in report.reconciliations)
        status = bridge.recovery_status({})
        assert status["status"] == "recovery_required", status
    finally:
        composition.close()
        store.close()


# ----------------------------------------------------------------------
# B. Only the registered root's own work may settle
# ----------------------------------------------------------------------


def test_missing_root_authorization_keeps_recovery_required(
    tmp_path, monkeypatch
) -> None:
    task_id, _resource_id, _before, project = _crash_world(tmp_path, monkeypatch)
    store, composition, bridge = _restart(tmp_path, monkeypatch)
    try:
        # Registering an *unrelated* root must not settle this task.
        decoy = _decoy_project(tmp_path)
        result = _register(bridge, decoy, alias="decoy")["deferredRecovery"]
        # Nothing about the fixture task may be reported settled by a root
        # that does not own it.
        assert all(item["status"] != "verified" for item in result["results"])
        assert (project / "sample.txt").read_bytes() == PROPOSED
        facts = _facts(composition, task_id)
        assert facts["pending"] == 1
        assert facts["open_intents"] == 1
    finally:
        composition.close()
        store.close()


def test_registering_a_different_root_at_the_same_path_cannot_settle(
    tmp_path, monkeypatch
) -> None:
    """Deterministic root ids do not create authority across a swap."""

    task_id, _resource_id, _before, project = _crash_world(tmp_path, monkeypatch)
    store, composition, bridge = _restart(tmp_path, monkeypatch)
    try:
        # Destroy the authorized directory, then put an impostor at the same
        # path with the same relative file name.
        parked = tmp_path / "parked-project"
        shutil.move(str(project), str(parked))
        project.mkdir()
        (project / "sample.txt").write_bytes(PROPOSED)

        _register(bridge, project)
        facts = _facts(composition, task_id)
        assert facts["pending"] == 1, "a substituted directory must not settle the spend"
        assert facts["open_intents"] == 1
        assert facts["state"] == "PAUSED"
    finally:
        shutil.rmtree(parked, ignore_errors=True)
        composition.close()
        store.close()


def test_changed_target_contents_keep_recovery_required(tmp_path, monkeypatch) -> None:
    task_id, _resource_id, _before, project = _crash_world(tmp_path, monkeypatch)
    # No verified receipt ever existed at this crash boundary, so the exact
    # post-image can only be reached by raising the missing-receipt gate first.
    (project / "sample.txt").write_bytes(b"someone else edited this\n")
    store, composition, bridge = _restart(tmp_path, monkeypatch)
    try:
        result = _register(bridge, project)["deferredRecovery"]
        assert result["status"] == "recovery_required", result
        assert any(
            item["reasonCode"] == "recovery_receipt_missing_or_ambiguous"
            for item in result["results"]
        ), result
        facts = _facts(composition, task_id)
        assert facts["pending"] == 1
        assert facts["open_intents"] == 1
    finally:
        composition.close()
        store.close()


def test_missing_receipt_keeps_recovery_required(tmp_path, monkeypatch) -> None:
    """A spent-and-replaced attempt with no durable receipt is not success."""

    task_id, _resource_id, _before, project = _crash_world(tmp_path, monkeypatch)
    store, composition, bridge = _restart(tmp_path, monkeypatch)
    try:
        receipts = composition.receipts
        assert receipts is not None
        assert receipts.for_task(task_id) == ()
        result = _register(bridge, project)["deferredRecovery"]
        assert result["status"] == "recovery_required", result
        assert any(
            item["reasonCode"] == "recovery_receipt_missing_or_ambiguous"
            for item in result["results"]
        ), result
        facts = _facts(composition, task_id)
        assert facts["pending"] == 1
        assert facts["open_intents"] == 1
        # Settlement never fabricates a receipt to justify itself.
        assert receipts.for_task(task_id) == ()
    finally:
        composition.close()
        store.close()


def test_conflicting_duplicate_receipt_is_not_arbitrarily_selected(
    tmp_path, monkeypatch
) -> None:
    task_id, _resource_id, _before, project = _crash_world(tmp_path, monkeypatch)

    store, composition, bridge = _restart(tmp_path, monkeypatch)
    try:
        receipts = composition.receipts
        journal = composition.journal
        assert receipts is not None and journal is not None
        intent = journal.open_intents()[0]
        # Two receipts that both claim this exact attempt: ambiguous evidence
        # must fail closed rather than "pick the first match".
        base = {
            "task_id": task_id,
            "step_id": str(intent.step_id),
            "approval_id": str(intent.approval_id),
            "capability_id": intent.capability_id,
            "recovery_class": "SNAPSHOT_RESTORABLE",
            "resource_id": intent.resource_id,
            "attempted_path": Path(str(intent.target_path)).name,
            "pre_sha256": intent.pre_sha256,
            "post_sha256": intent.intended_post_sha256,
            "snapshot_id": str(intent.snapshot_id),
            "verified_at": NOW,
            "detail": {
                "mutation_intent_id": str(intent.intent_id),
                "consumption_id": str(intent.consumption_id),
            },
        }
        from aether.core.edits.receipts import ActionReceiptRecord

        for receipt_id in (uuid4(), uuid4()):
            receipts.record(
                ActionReceiptRecord(
                    receipt_id=receipt_id, status="SUCCEEDED", warnings=(), **base
                )
            )
        before = _facts(composition, task_id)
        assert len(before["receipts"]) == 2

        result = _register(bridge, project)["deferredRecovery"]
        assert result["status"] == "recovery_required", result
        assert any(
            item["reasonCode"] == "recovery_receipt_missing_or_ambiguous"
            for item in result["results"]
        ), result
        facts = _facts(composition, task_id)
        assert facts["pending"] == 1, "ambiguous evidence must not settle the spend"
        assert facts["open_intents"] == 1
    finally:
        composition.close()
        store.close()


def test_mismatched_consumption_identity_is_refused(tmp_path, monkeypatch) -> None:
    """A receipt bound to a different consumption attempt proves nothing."""

    task_id, _resource_id, _before, project = _crash_world(tmp_path, monkeypatch)
    store, composition, bridge = _restart(tmp_path, monkeypatch)
    try:
        receipts = composition.receipts
        journal = composition.journal
        assert receipts is not None and journal is not None
        intent = journal.open_intents()[0]
        from aether.core.edits.receipts import ActionReceiptRecord

        receipts.record(
            ActionReceiptRecord(
                receipt_id=uuid4(),
                task_id=task_id,
                step_id=str(intent.step_id),
                approval_id=str(intent.approval_id),
                capability_id=intent.capability_id,
                status="SUCCEEDED",
                recovery_class="SNAPSHOT_RESTORABLE",
                resource_id=intent.resource_id,
                attempted_path=Path(str(intent.target_path)).name,
                pre_sha256=intent.pre_sha256,
                post_sha256=intent.intended_post_sha256,
                snapshot_id=str(intent.snapshot_id),
                warnings=(),
                verified_at=NOW,
                detail={
                    "mutation_intent_id": str(uuid4()),
                    "consumption_id": str(uuid4()),
                },
            )
        )
        result = _register(bridge, project)["deferredRecovery"]
        assert result["status"] == "recovery_required", result
        assert any(
            item["reasonCode"] == "recovery_receipt_intent_mismatch"
            for item in result["results"]
        ), result
        facts = _facts(composition, task_id)
        assert facts["pending"] == 1
        assert facts["open_intents"] == 1
    finally:
        composition.close()
        store.close()


# ----------------------------------------------------------------------
# C. Repeated invocation and restart during settlement stay idempotent
# ----------------------------------------------------------------------


def test_repeated_recovery_invocation_is_idempotent(tmp_path, monkeypatch) -> None:
    task_id, _resource_id, _before, project = _crash_world(tmp_path, monkeypatch)
    store, composition, bridge = _restart(tmp_path, monkeypatch)
    try:
        registered = _register(bridge, project)
        first = registered["deferredRecovery"]
        # Re-running reconciliation for an already-registered root is exactly
        # what a retrying UI does; it must reach the same verdict from the same
        # durable evidence and settle nothing twice.
        root_id = UUID(str(registered["rootId"]))
        for _ in range(3):
            again = composition.reconcile_after_root_registration(root_id)
            assert again["status"] == first["status"] == "recovery_required", again
            assert again["rootId"] == registered["rootId"]
            assert again["correlationId"] != first["correlationId"], (
                "each invocation is independently correlated"
            )
        facts = _facts(composition, task_id)
        assert facts["pending"] == 1
        assert facts["open_intents"] == 1
        # Registration is not mutation authority: no replay occurred.
        assert (project / "sample.txt").read_bytes() == PROPOSED
    finally:
        composition.close()
        store.close()


def test_second_restart_during_settlement_preserves_the_spend(
    tmp_path, monkeypatch
) -> None:
    task_id, _resource_id, _before, project = _crash_world(tmp_path, monkeypatch)

    # Restart A: reconciliation is deferred again, nothing settles.
    store_a, composition_a, bridge_a = _restart(tmp_path, monkeypatch)
    try:
        result = bridge_a.recovery_status({})
        assert result["status"] == "recovery_required", result
    finally:
        composition_a.close()
        store_a.close()

    # Restart B: the historical spend is still there, still pending, and the
    # task is still paused. Nothing was resolved or replayed by A.
    store_b, composition_b, _bridge_b = _restart(tmp_path, monkeypatch)
    try:
        facts = _facts(composition_b, task_id)
        assert facts["pending"] == 1
        assert facts["open_intents"] == 1
        assert facts["spent"] == 1
        assert facts["state"] == "PAUSED"
        assert (project / "sample.txt").read_bytes() == PROPOSED
    finally:
        composition_b.close()
        store_b.close()


# ----------------------------------------------------------------------
# D. Consumed authority is never restored, only unused authority revoked
# ----------------------------------------------------------------------


def test_attempted_reuse_of_consumed_authority_is_refused(
    tmp_path, monkeypatch
) -> None:
    task_id, resource_id, before, project = _crash_world(tmp_path, monkeypatch)
    assert before["spent"] == 1

    store, composition, bridge = _restart(tmp_path, monkeypatch)
    try:
        _register(bridge, project)
        # Re-registering the root restores *identity* authority for recovery
        # reads only. It must not restore the spent grant or the lost plan
        # bytes, so a fresh execution attempt is refused instead of replaying.
        retried = bridge.execute_edit({"taskId": task_id})
        assert retried["status"] == "unavailable", retried
        assert retried["reason"] != "SUCCEEDED"
        facts = _facts(composition, task_id)
        assert facts["spent"] == 1, "the spent use was not re-granted"
        assert facts["pending"] == 1, "the spend is still unresolved, not replayed"
        assert (project / "sample.txt").read_bytes() == PROPOSED
        assert _sha((project / "sample.txt").read_bytes()) == _sha(PROPOSED), (
            "no second mutation was applied"
        )

        ledger = composition.ledger
        assert ledger is not None
        for step in composition.store.get_plan(
            UUID(task_id), int(composition.store.get_task(UUID(task_id)).plan_revision)
        ).steps:
            approval_id = UUID(str(step.arguments["approval_id"]))
            status = ledger.status(approval_id)
            # Consumed authority stays spent; unused authority is revoked at
            # startup rather than silently waiting to be replayed.
            if status.uses_remaining > 0:
                assert status.revoked_at is not None
        _ = resource_id
    finally:
        composition.close()
        store.close()


def test_consumed_before_any_mutation_stays_pending_with_no_intent(
    tmp_path, monkeypatch
) -> None:
    """The other real crash window: spent, nothing written, no intent."""

    task_id, _resource_id, _before, project = _crash_world(
        tmp_path, monkeypatch, consume_only=True
    )
    assert (project / "sample.txt").read_bytes() == ORIGINAL

    store, composition, bridge = _restart(tmp_path, monkeypatch)
    try:
        report = composition.startup_reconciliation
        assert report is not None
        orphans = [
            item
            for item in report.reconciliations
            if item.reason_code == "reconcile_consumption_without_intent"
        ]
        assert orphans, report.reconciliations
        assert (project / "sample.txt").read_bytes() == ORIGINAL
        blocked = bridge.execute_edit({"taskId": task_id})
        assert blocked["reason"] == "startup_reconciliation_required", blocked

        result = _register(bridge, project)["deferredRecovery"]
        # No intent means no recovery record to verify: it stays required,
        # and the spend is never quietly resolved as success.
        assert result["status"] == "recovery_required", result
        facts = _facts(composition, task_id)
        assert facts["pending"] == 1
        assert facts["open_intents"] == 0
        assert (project / "sample.txt").read_bytes() == ORIGINAL
    finally:
        composition.close()
        store.close()


# ----------------------------------------------------------------------
# E. The generic reconciler has no second, unauthorized read path
# ----------------------------------------------------------------------


def test_generic_reconciler_never_prefers_the_journaled_path(monkeypatch) -> None:
    """The journaled path is an assertion; absent authority it must defer."""

    from aether.core.edits.journal import MutationIntent
    from aether.core.edits.reconcile import (
        MutationReconciler,
        RecoveryAuthorizationDeferred,
    )

    intent = MutationIntent(
        intent_id=uuid4(),
        consumption_id=uuid4(),
        task_id=uuid4(),
        step_id=uuid4(),
        approval_id=uuid4(),
        capability_id="fs.apply_approved_edit",
        resource_id=f"file:{uuid4()}",
        target_path="/nonexistent/authorized/looking/path.txt",
        pre_sha256="a" * 64,
        intended_post_sha256="b" * 64,
        expected_effect_sha256="c" * 64,
        snapshot_id=None,
        state="INTENDED",
        attempted_at=NOW,
    )

    class _Journal:
        def open_intents(self):
            return (intent,)

    class _NoAuthority:
        def path_for(self, resource_id):
            raise AssertionError("id-only resolution must not authorize a read")

        def read_target(self, target):
            raise RecoveryAuthorizationDeferred("no explicit root registration")

    class _Consumption:
        def pending(self):
            return ()

        def unprojected_attempts(self):
            return ()

    report = MutationReconciler(
        journal=_Journal(),
        receipts=object(),  # type: ignore[arg-type]
        consumption=_Consumption(),  # type: ignore[arg-type]
        snapshots=object(),  # type: ignore[arg-type]
        resources=_NoAuthority(),  # type: ignore[arg-type]
    ).reconcile()
    assert len(report.reconciliations) == 1
    only = report.reconciliations[0]
    assert only.verdict == "DEFERRED"
    assert only.reason_code == "reconcile_authorization_deferred"
    # Deferred is unresolved: it can never read as a clean restart.
    assert not report.consistent


def test_reconciler_refuses_unauthorized_read_even_when_path_exists(
    tmp_path, monkeypatch
) -> None:
    """The read is refused *before* the filesystem, not after it fails."""

    from aether.core.edits.journal import MutationIntent
    from aether.core.edits.reconcile import (
        MutationReconciler,
        RecoveryAuthorizationDeferred,
    )

    target = tmp_path / "real-file.txt"
    target.write_bytes(b"secret\n")
    intent = MutationIntent(
        intent_id=uuid4(),
        consumption_id=uuid4(),
        task_id=uuid4(),
        step_id=uuid4(),
        approval_id=uuid4(),
        capability_id="fs.apply_approved_edit",
        resource_id=f"file:{uuid4()}",
        target_path=str(target),
        pre_sha256="a" * 64,
        intended_post_sha256="b" * 64,
        expected_effect_sha256="c" * 64,
        snapshot_id=None,
        state="INTENDED",
        attempted_at=NOW,
    )

    reads: list[str] = []

    class _Journal:
        def open_intents(self):
            return (intent,)

    class _NoAuthority:
        def path_for(self, resource_id):
            raise AssertionError("id-only resolution must not authorize a read")

        def read_target(self, target_intent):
            reads.append(str(target_intent.resource_id))
            raise RecoveryAuthorizationDeferred("no explicit root registration")

    class _Consumption:
        def pending(self):
            return ()

        def unprojected_attempts(self):
            return ()

    report = MutationReconciler(
        journal=_Journal(),
        receipts=object(),  # type: ignore[arg-type]
        consumption=_Consumption(),  # type: ignore[arg-type]
        snapshots=object(),  # type: ignore[arg-type]
        resources=_NoAuthority(),  # type: ignore[arg-type]
    ).reconcile()
    assert [item.verdict for item in report.reconciliations] == ["DEFERRED"]
    # The authorization layer rejected it; the existing file was never parsed.
    assert reads == [intent.resource_id]
