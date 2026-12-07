"""The one trusted composition root for the live Phase 2 workflow.

Decision C: the running application is composed in exactly one place, on the
existing authenticated Electron-main<->backend child channel. This module is
that place. It owns the single task store (and therefore the single database
ownership lock), the resource registry, the preview authority, the ephemeral
gesture authority, the production attestation verifier, and — only when the
database schema supports it — the grant ledger, issuer and edit executor.

Fail-closed, deterministic capability registration:

* Construction either produces a fully consistent object graph or raises
  :class:`CompositionUnavailable`; there is no partially wired state.
* :meth:`TrustedComposition.capabilities` reports, deterministically, which
  capability groups are available and the machine reason for each that is
  not. Nothing degrades silently.
* The grant/execution tier exists only on a schema-v2 database. On the
  shipped schema-v1 configuration the tier is *absent* (not stubbed): the
  issuer and executor are never constructed, so no code path in the running
  application can issue a grant or mutate a file. Even on v2, the ledger's
  own ``GRANT_ISSUANCE_DISABLED`` policy still refuses production issuance
  until the separately reviewed enablement.
* Startup reconciliation runs through the store's ``recover_on_startup``
  (already executed on open) plus the mutation reconciler when the journal
  exists; uncertain mutations are reported, never auto-replayed.

The gesture key is the ephemeral per-launch secret delivered over the
authenticated private process bootstrap (Decision A). It is used only to
construct :class:`TrustedGestureAuthority` here and is never stored,
logged, or exposed beyond this object.
"""

from __future__ import annotations

import contextlib
import hashlib
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast
from uuid import UUID, uuid4

from aether.core.contracts.approval import (
    ApprovedOperation,
    ApprovedResourceVersion,
    ExactApprovalGrant,
    exact_approval_scope_digest,
)
from aether.core.contracts.receipt import RecoveryClass
from aether.core.edits.executor import EditExecutor
from aether.core.edits.journal import MutationIntent, MutationJournal
from aether.core.edits.receipts import ActionReceiptRecord, ReceiptStore
from aether.core.edits.reconcile import (
    MutationReconciler,
    ReconciliationReport,
    RecoveryAuthorizationDeferred,
    read_bounded_recovery_target,
)
from aether.core.fs.executor import FilesystemExecutor
from aether.core.fs.session import CapabilitySession
from aether.core.grants.attestation import AuthorizationAttestation
from aether.core.grants.authority import GrantAuthority
from aether.core.grants.authorization import operation_hashes
from aether.core.grants.consumption import ConsumptionLedger, GrantAuthoritySource
from aether.core.grants.errors import GrantNotFoundError
from aether.core.grants.issuance import GrantIssuer
from aether.core.grants.ledger import GrantLedger
from aether.core.grants.models import GrantIssuanceOutcome
from aether.core.persistence.models import (
    ExecutionEvidence,
    PersistentTaskState,
    PlanStep,
    TaskPlan,
)
from aether.core.persistence.sqlite_store import SQLiteTaskStore, StoredTask
from aether.core.planning.authorizing_gesture import (
    GestureBinding,
    GestureNonceRegister,
    SignedGesture,
    TrustedGestureAuthority,
)
from aether.core.planning.planner import Planner
from aether.core.planning.preview_authority import (
    PersistedPreviewAuthority,
    StoredNarrativeSource,
)
from aether.core.planning.production_verifier import ProductionAttestationVerifier
from aether.core.policy.broker import PolicyBroker
from aether.core.policy.capabilities import CapabilityRegistry
from aether.core.resources.path_safety import PathSafetyError, reject_reparse_components
from aether.core.resources.registry import (
    ResolvedResource,
    ResourceRegistry,
    ResourceRegistryError,
)
from aether.core.vault.undo_vault import UndoVault

GESTURE_AUTHORITY_ID = "electron-main-gesture"
_EDIT_CAPABILITIES = frozenset({"fs.apply_approved_edit", "fs.undo_edit"})
_GRANT_WINDOW = timedelta(minutes=30)

# Capability groups, in deterministic registration order.
CAPABILITY_GROUPS = (
    "project_registration",
    "read_search_open",
    "task_planning",
    "exact_preview",
    "trusted_gesture",
    "grant_issuance",
    "edit_execution",
    "undo",
)


@dataclass(frozen=True, slots=True)
class ActivationScope:
    """Validated controlled-activation scope (Activation B).

    Constructed only by the channel service for a validated
    acceptance-fixture launch. ``project_root`` is the designated
    synthetic project directory (``<fixture-root>/project``): the
    composition enables production-trusted issuance only under this
    scope and restricts registration and mutation to that subtree —
    the fixture root itself, its storage directory and outside
    directories are refused. Ordinary application launches never
    carry a scope: issuance stays disabled and the mutation tier is
    not executable. Neither a caller-provided object outside the
    composition's own construction sites, a module name, an
    environment variable nor a renderer request constitutes this
    authorization — the service derives it solely from the validated
    fixture layout.
    """

    project_root: Path


class CompositionUnavailable(RuntimeError):
    """The trusted composition could not be built; nothing is available."""

    def __init__(self, reason_code: str, message: str) -> None:
        self.reason_code = reason_code
        super().__init__(f"{reason_code}: {message}")


@dataclass(frozen=True, slots=True)
class CapabilityState:
    """One capability group's availability and, when absent, the reason."""

    name: str
    available: bool
    reason: str | None = None


class _RegistryResourceResolver:
    """Resolve historical target assertions only under a current explicit root."""

    def __init__(self, registry: ResourceRegistry) -> None:
        self._registry = registry

    def path_for(self, resource_id: str) -> Path:
        return self._registry.resource_by_id(resource_id).canonical_path

    def resolve_intent(self, intent: MutationIntent) -> ResolvedResource:
        """Revalidate the exact resource and historical root identity, no reads."""
        if (
            intent.target_path is None
            or intent.root_id is None
            or intent.root_volume_id is None
            or intent.root_device_id is None
            or intent.root_file_id is None
        ):
            raise RecoveryAuthorizationDeferred("protected historical root identity is unavailable")
        try:
            root = self._registry.root_by_id(intent.root_id)
        except ResourceRegistryError as exc:
            raise RecoveryAuthorizationDeferred(
                "the historical root is not currently registered"
            ) from exc
        if "fs.read_file" not in root.allowed_capabilities:
            raise RecoveryAuthorizationDeferred(
                "the registered root does not authorize recovery reads"
            )
        if (
            root.volume.volume_id != intent.root_volume_id
            or root.device_id != intent.root_device_id
            or root.file_id != intent.root_file_id
        ):
            raise RecoveryAuthorizationDeferred(
                "the registered root identity differs from protected evidence"
            )
        asserted_path = Path(intent.target_path)
        if not asserted_path.is_absolute():
            raise RecoveryAuthorizationDeferred("the historical target assertion is not absolute")
        try:
            relative = asserted_path.relative_to(root.canonical_root).as_posix()
            resolved = self._registry.resolve(root.root_id, relative)
        except (OSError, ValueError, ResourceRegistryError) as exc:
            raise RecoveryAuthorizationDeferred(
                "the historical target is outside the authorized root"
            ) from exc
        if (
            resolved.ref.resource_id != intent.resource_id
            or resolved.canonical_path != asserted_path
            or resolved.device_id != root.device_id
        ):
            raise RecoveryAuthorizationDeferred(
                "the exact historical resource identity did not re-resolve"
            )
        return resolved

    def read_target(self, intent: MutationIntent) -> bytes:
        resolved = self.resolve_intent(intent)
        try:
            return read_bounded_recovery_target(resolved.canonical_path)
        except (OSError, PathSafetyError) as exc:
            raise OSError("authorized recovery target could not be safely read") from exc


class TrustedComposition:
    """Owns every trusted Phase 2 component for one channel session."""

    def __init__(
        self,
        *,
        store: SQLiteTaskStore,
        registry: ResourceRegistry,
        narratives: StoredNarrativeSource,
        previews: PersistedPreviewAuthority,
        gestures: TrustedGestureAuthority,
        nonces: GestureNonceRegister,
        verifier: ProductionAttestationVerifier,
        planner: Planner,
        session: CapabilitySession,
        ledger: GrantLedger | None,
        issuer: GrantIssuer | None,
        executor: EditExecutor | None,
        consumption: ConsumptionLedger | None,
        receipts: ReceiptStore | None,
        journal: MutationJournal | None,
        vault: UndoVault | None,
        schema_version: int,
        clock: Callable[[], datetime] | None = None,
        mutation_enabled: bool = False,
        startup_reconciliation: ReconciliationReport | None = None,
        unresolved_task_ids: frozenset[UUID] = frozenset(),
        reconciliation_failed: bool = False,
    ) -> None:
        self.clock = clock or (lambda: datetime.now(UTC))
        self.store = store
        self.registry = registry
        self.narratives = narratives
        self.previews = previews
        self.gestures = gestures
        self.nonces = nonces
        self.verifier = verifier
        self.planner = planner
        self.session = session
        self.ledger = ledger
        self.issuer = issuer
        self.executor = executor
        self.consumption = consumption
        self.receipts = receipts
        self.journal = journal
        self.vault = vault
        self.schema_version = schema_version
        # Execution-tier enablement (Activation B boundary correction):
        # True only under a controlled-activation scope or an explicitly
        # injected (test-scoped) ledger. Issuance denial alone is not an
        # execution-disable guarantee, so ordinary launches — which may
        # reopen a database holding previously issued grants — must
        # refuse execution here too.
        self.mutation_enabled = mutation_enabled
        # FI-05 startup reconciliation results (None on schema v1, where
        # there is no mutation tier to reconcile).
        self.startup_reconciliation = startup_reconciliation
        self.unresolved_task_ids = unresolved_task_ids
        self.reconciliation_failed = reconciliation_failed
        # Metadata-only record of recovered tasks that stayed
        # recovery-required because their evidence was not provable.
        # Populated by startup promotion; never consulted for authorization.
        self.recovery_promotion_refusals: dict[str, list[str]] = {}
        self._pending_gesture: SignedGesture | None = None
        self._gesture_lock = threading.Lock()
        self._closed = False
        self._recovery_lock = threading.RLock()

    def _recovery_resolver(self) -> _RegistryResourceResolver:
        return _RegistryResourceResolver(self.registry)

    def _verified_recovery_receipt(
        self, intent: MutationIntent
    ) -> tuple[ActionReceiptRecord | None, str]:
        """Prove one exact receipt against all protected and current facts."""
        if (
            self.journal is None
            or self.receipts is None
            or self.consumption is None
            or self.vault is None
            or intent.consumption_id is None
            or intent.snapshot_id is None
        ):
            return None, "recovery_evidence_unavailable"
        try:
            task = self.store.get_task(intent.task_id)
            revision = int(task.plan_revision)
            plan = self.store.get_plan(intent.task_id, revision)
            if plan.plan_hash != task.plan_hash:
                return None, "recovery_plan_hash_mismatch"
            matches = [step for step in plan.steps if step.step_id == intent.step_id]
            if len(matches) != 1:
                return None, "recovery_step_identity_ambiguous"
            step = matches[0]
            if (
                step.capability_id != intent.capability_id
                or step.capability_id != "fs.apply_approved_edit"
                or str(step.arguments.get("approval_id")) != str(intent.approval_id)
                or step.arguments.get("expected_sha256") != intent.resource_version
                or intent.resource_version != intent.pre_sha256
                or len(step.resources) != 1
                or step.resources[0].resource_id != intent.resource_id
                or step.expected_effect.get("approved_result_digest") != intent.intended_post_sha256
            ):
                return None, "recovery_plan_identity_mismatch"
            arguments_hash, effect_hash = operation_hashes(step)
            if intent.expected_effect_sha256 != effect_hash:
                return None, "recovery_effect_hash_mismatch"

            receipts = self.receipts.for_task(str(intent.task_id))
            related = [
                record
                for record in receipts
                if record.step_id == str(intent.step_id)
                or record.detail.get("mutation_intent_id") == str(intent.intent_id)
                or record.detail.get("consumption_id") == str(intent.consumption_id)
            ]
            if len(related) != 1:
                return None, "recovery_receipt_missing_or_ambiguous"
            receipt = related[0]
            receipt_checks = (
                ("id", bool(str(receipt.receipt_id))),
                ("task", receipt.task_id == str(intent.task_id)),
                ("verified", receipt.status == "SUCCEEDED" and receipt.verified_at is not None),
                ("step", receipt.step_id == str(intent.step_id)),
                ("approval", receipt.approval_id == str(intent.approval_id)),
                ("capability", receipt.capability_id == intent.capability_id),
                ("resource", receipt.resource_id == intent.resource_id),
                (
                    "path",
                    intent.target_path is not None
                    and receipt.attempted_path == Path(intent.target_path).name,
                ),
                ("pre_hash", receipt.pre_sha256 == intent.pre_sha256),
                ("post_hash", receipt.post_sha256 == intent.intended_post_sha256),
                ("snapshot", receipt.snapshot_id == str(intent.snapshot_id)),
                ("intent", receipt.detail.get("mutation_intent_id") == str(intent.intent_id)),
                ("consumption", receipt.detail.get("consumption_id") == str(intent.consumption_id)),
                ("plan_revision", receipt.detail.get("plan_revision") == revision),
                ("plan_hash", receipt.detail.get("plan_hash") == task.plan_hash),
                (
                    "approved_post",
                    receipt.detail.get("approved_post_sha256") == intent.intended_post_sha256,
                ),
                (
                    "arguments_hash",
                    receipt.detail.get("approved_arguments_sha256") == arguments_hash,
                ),
                ("effect_hash", receipt.detail.get("approved_effect_sha256") == effect_hash),
            )
            for field, matches_identity in receipt_checks:
                if not matches_identity:
                    return None, f"recovery_receipt_{field}_mismatch"

            spent = self.consumption.authoritative_consumption(intent.consumption_id)
            if (
                spent is None
                or str(getattr(spent, "consumption_id", "")) != str(intent.consumption_id)
                or str(getattr(spent, "approval_id", "")) != str(intent.approval_id)
                or str(getattr(spent, "task_id", "")) != str(intent.task_id)
                or getattr(spent, "plan_revision", None) != revision
                or getattr(spent, "plan_hash", None) != task.plan_hash
                or str(getattr(spent, "step_id", "")) != str(intent.step_id)
                or getattr(spent, "capability_id", None) != intent.capability_id
                or getattr(spent, "arguments_sha256", None) != arguments_hash
                or getattr(spent, "expected_effect_sha256", None) != effect_hash
            ):
                return None, "recovery_authoritative_consumption_mismatch"
            local = self.consumption.get_consumption(intent.consumption_id)
            if (
                local is None
                or str(local.consumption_id) != str(intent.consumption_id)
                or str(local.approval_id) != str(intent.approval_id)
                or local.state not in {"PENDING", "SUCCEEDED"}
            ):
                return None, "recovery_local_consumption_mismatch"
            pre_image = self.vault.get(intent.snapshot_id)
            if hashlib.sha256(pre_image).hexdigest() != intent.pre_sha256:
                return None, "recovery_snapshot_hash_mismatch"
            observed = self._recovery_resolver().read_target(intent)
            if hashlib.sha256(observed).hexdigest() != intent.intended_post_sha256:
                return None, "recovery_observed_post_image_mismatch"
            return receipt, "recovery_verified"
        except RecoveryAuthorizationDeferred:
            return None, "recovery_authorization_deferred"
        except Exception:
            return None, "recovery_evidence_unavailable"

    def recovery_is_fresh(self) -> tuple[bool, str]:
        """True when no historical mutation state could drive a recovery read.

        A metadata-only campaign claims the process cannot mutate. That claim
        is about capability, not intent: reconciliation reads the *target file*
        to confirm a historical post-image, and the retained ``fs.read_file``
        capability (kept only to bind a resource identity) is enough to do it.
        So the campaign must not merely avoid reconciliation - it must be
        impossible to start one from inherited state.

        "Fresh" means the journal holds no mutation intents at all. A campaign
        database created by ``New-CampaignRoot.ps1`` has none. One copied from
        a previous run, restored from a backup, or otherwise inherited can.
        The check is deliberately about intents rather than about the
        reconciliation report: the report is what a run *found*, while the
        journal is what a run *could act on*.
        """

        if self.journal is None:
            # No journal: there is no mutation history to reconcile, and no
            # gateway through which one could be fabricated.
            return True, "no_mutation_journal"
        intents = self.journal.all_intents()
        if intents:
            return False, f"inherited_mutation_intents:{len(intents)}"
        return True, "no_mutation_intents"

    def reconcile_after_root_registration(
        self, root_id: UUID, *, require_fresh: bool = False
    ) -> dict[str, object]:
        """Run root-dependent recovery only after authenticated registration.

        ``require_fresh`` is the metadata-only guard. It refuses to begin
        reconciliation at all when inherited mutation intents exist, rather
        than letting the per-intent evidence checks decide: those checks are
        thorough, but "the checks happened to fail" is not the claim being made.
        The claim is that no recovery read was ever attempted.
        """
        correlation_id = str(uuid4())
        if require_fresh:
            fresh, detail = self.recovery_is_fresh()
            if not fresh:
                return {
                    "correlationId": correlation_id,
                    "rootId": str(root_id),
                    "status": "recovery_required",
                    "reason": "inherited_mutation_state",
                    "detail": detail,
                    "results": [],
                }
        with self._recovery_lock:
            try:
                root = self.registry.root_by_id(root_id)
            except ResourceRegistryError:
                return {
                    "correlationId": correlation_id,
                    "rootId": str(root_id),
                    "status": "recovery_required",
                    "results": [],
                }
            if "fs.read_file" not in root.allowed_capabilities:
                return {
                    "correlationId": correlation_id,
                    "rootId": str(root_id),
                    "status": "recovery_required",
                    "results": [],
                }
            outcomes: list[dict[str, str]] = []
            if self.journal is not None and self.consumption is not None:
                for intent in self.journal.all_intents():
                    if intent.root_id != root_id:
                        continue
                    if intent.state not in {"INTENT_RECORDED", "REPLACED_UNVERIFIED", "VERIFIED"}:
                        continue
                    receipt, reason = self._verified_recovery_receipt(intent)
                    if receipt is not None and intent.state in {
                        "INTENT_RECORDED",
                        "REPLACED_UNVERIFIED",
                    }:
                        try:
                            local = self.consumption.get_consumption(intent.consumption_id)  # type: ignore[arg-type]
                            if local is not None and local.state == "PENDING":
                                self.consumption.resolve(
                                    intent.consumption_id,  # type: ignore[arg-type]
                                    state="SUCCEEDED",
                                    detail="authorized deferred recovery matched exact durable evidence",
                                )
                            self.journal.resolve(
                                intent.intent_id,
                                state="VERIFIED",
                                detail="authorized deferred recovery matched exact durable evidence",
                            )
                            reason = "recovery_settled"
                        except Exception:
                            reason = "recovery_settlement_interrupted"
                    outcomes.append(
                        {
                            "taskId": str(intent.task_id),
                            "intentId": str(intent.intent_id),
                            "status": "verified"
                            if reason in {"recovery_verified", "recovery_settled"}
                            else "recovery_required",
                            "reasonCode": reason,
                        }
                    )
            self._refresh_recovery_state()
            self._promote_verified_recovered_tasks()
            # Promotion changes the task state; the report and gate must be
            # rebuilt from the post-promotion durable facts, not startup cache.
            self._refresh_recovery_state()
            # A task is resolved only when *every* recovery record that names it
            # is settled. One verified intent must never mask an unresolved
            # pending consumption or open intent on the same task.
            unresolved_after = {str(task_id) for task_id in self.unresolved_task_ids}
            for result in outcomes:
                if result["taskId"] in unresolved_after and result["status"] == "verified":
                    result["status"] = "recovery_required"
                    result["reasonCode"] = "recovery_task_unresolved"
            for task_id in sorted(unresolved_after, key=str):
                if not any(
                    item["taskId"] == task_id and item["status"] != "verified" for item in outcomes
                ):
                    outcomes.append(
                        {
                            "taskId": task_id,
                            "status": "recovery_required",
                            "reasonCode": "recovery_required",
                        }
                    )
            unresolved_for_root = [result for result in outcomes if result["status"] != "verified"]
            return {
                "correlationId": correlation_id,
                "rootId": str(root_id),
                "status": "ready" if not unresolved_for_root else "recovery_required",
                "results": outcomes,
            }

    def _refresh_recovery_state(self) -> None:
        journal, receipts, consumption, vault = (
            self.journal,
            self.receipts,
            self.consumption,
            self.vault,
        )
        if journal is None or receipts is None or consumption is None or vault is None:
            self.startup_reconciliation = None
            self.unresolved_task_ids = frozenset()
            self.reconciliation_failed = False
            return
        try:
            report = MutationReconciler(
                journal=journal,
                receipts=receipts,
                consumption=consumption,
                snapshots=vault,
                resources=self._recovery_resolver(),
            ).reconcile()
            intents = {intent.intent_id: intent for intent in journal.open_intents()}
            pending = {str(item.consumption_id): item for item in consumption.pending()}
            unresolved: set[UUID] = set()
            for item in report.needs_review:
                if item.intent_id in intents:
                    unresolved.add(intents[item.intent_id].task_id)
                if item.consumption_id is not None:
                    local = pending.get(str(item.consumption_id))
                    task_id = getattr(local, "task_id", None)
                    if task_id is not None:
                        unresolved.add(UUID(str(task_id)))
            unresolved.update(
                task_id for task_id, _prior_state in self.store.recovered_task_origins()
            )
            for receipt in receipts.unresolved():
                with contextlib.suppress(ValueError):
                    unresolved.add(UUID(receipt.task_id))
            self.startup_reconciliation = report
            self.unresolved_task_ids = frozenset(unresolved)
            self.reconciliation_failed = False
        except Exception:
            self.reconciliation_failed = True

    def _promote_verified_recovered_tasks(self) -> None:
        """Settle only fully proven recovered tasks; never guess.

        A task is promoted when the exact persisted plan's every step is shown
        applied by a verified receipt over the same intent, consumption and
        approval. Any weaker evidence leaves the task recovery-required and
        records the refusal reason for reporting; no grant, receipt or journal
        row is created, consumed, revoked or removed here.
        """

        if self.journal is None or self.receipts is None or self.reconciliation_failed:
            return
        promotion_refusals: dict[str, list[str]] = {}
        for task_id, prior_state in self.store.recovered_task_origins():
            if prior_state is not PersistentTaskState.POSTCHECK:
                continue
            try:
                if self.consumption is None or any(
                    getattr(item, "task_id", None) == task_id for item in self.consumption.pending()
                ):
                    continue
                if any(intent.task_id == task_id for intent in self.journal.open_intents()):
                    continue
                if any(record.task_id == str(task_id) for record in self.receipts.unresolved()):
                    continue
                task = self.store.get_task(task_id)
                plan = self.store.get_plan(task_id, int(task.plan_revision))
                if not plan.steps:
                    continue
                successful: list[ActionReceiptRecord] = []
                # Promotion is only sound when *every* step of the exact plan
                # is proven applied. A step whose history is absent,
                # duplicated, contradictory or unverifiable is NOT the same as
                # a step that was never executed: today only the absent case
                # can occur (the bridge plans exactly one edit step and an
                # edit is only recorded once the swap happened), so treating
                # "not proven" as "not executed" would silently settle a
                # single-step task as completed. "Unproven" must therefore
                # abort promotion for the whole task, keeping the task
                # recovery-required and the consumed grant untouched.
                reasons: set[str] = set()
                unpromotable = False
                for step in plan.steps:
                    references = [item for item in step.resources]
                    if len(references) != 1 or step.capability_id != "fs.apply_approved_edit":
                        unpromotable = True
                        reasons.add("recovery_step_unsupported")
                        break
                    attempts = [
                        intent
                        for intent in self.journal.intents_for_task(task_id)
                        if intent.step_id == step.step_id
                    ]
                    if not attempts:
                        # Genuinely never executed: the journal keeps the
                        # attempt row before the mutation window opens, so a
                        # missing row is positive evidence of no attempt.
                        # Promotion of the partially executed plan is still
                        # possible once the other steps are proven.
                        continue
                    if len(attempts) != 1:
                        # More than one durable attempt for one step: there is
                        # no principled way to choose which one is the plan's
                        # outcome, so the whole task stays recovery-required.
                        unpromotable = True
                        reasons.add("recovery_step_attempt_ambiguous")
                        break
                    if attempts[0].state != "VERIFIED":
                        # A settled historical attempt (FAILED / ABANDONED /
                        # REPLACED_UNVERIFIED) is contradictory evidence, not
                        # an unexecuted step.
                        unpromotable = True
                        reasons.add("recovery_step_history_contradictory")
                        break
                    receipt, reason = self._verified_recovery_receipt(attempts[0])
                    if receipt is None or reason != "recovery_verified":
                        unpromotable = True
                        reasons.add(reason)
                        break
                    successful.append(receipt)
                if unpromotable or not successful:
                    if unpromotable:
                        # Durable, metadata-only record of *why* the task stays
                        # recovery-required; nothing is settled or replayed.
                        promotion_refusals[str(task_id)] = sorted(reasons)
                    continue
                if len(successful) == len(plan.steps):
                    target = PersistentTaskState.COMPLETED
                elif len(successful) < len(plan.steps):
                    target = PersistentTaskState.PARTIALLY_COMPLETED
                    # Only reachable for a plan the bridge cannot currently
                    # build (it emits exactly one step). Partial promotion is
                    # "the whole approved revision was applied"; any other
                    # combination is not a settled plan.
                    if not self._is_complete_approved_revision(task, plan.steps, successful):
                        promotion_refusals[str(task_id)] = ["recovery_partial_revision_incomplete"]
                        continue
                else:
                    continue
                receipt = sorted(
                    successful, key=lambda item: (item.created_at, item.receipt_id.hex)
                )[-1]
                if receipt.approval_id is None:
                    continue
                self.store.advance_execution_state(
                    task_id,
                    target,
                    evidence=ExecutionEvidence(
                        approval_id=UUID(receipt.approval_id),
                        receipt_id=receipt.receipt_id,
                    ),
                )
                if target is PersistentTaskState.PARTIALLY_COMPLETED and self.ledger is not None:
                    for step in plan.steps:
                        raw = step.arguments.get("approval_id")
                        if not isinstance(raw, str):
                            continue
                        try:
                            status = self.ledger.status(UUID(raw))
                            if status.uses_remaining > 0:
                                self.ledger.revoke(UUID(raw), reason_code="SCOPE_INVALIDATED")
                        except GrantNotFoundError:
                            continue
            except Exception:
                continue
        self.recovery_promotion_refusals = promotion_refusals

    def _is_complete_approved_revision(
        self,
        task: StoredTask,
        steps: tuple[PlanStep, ...],
        successful: list[ActionReceiptRecord],
    ) -> bool:
        """True only when the proven receipts are the whole approved revision.

        ``PARTIALLY_COMPLETED`` must mean "the approved revision, in full, but
        not the whole task". Since a multi-step approved task may be part-way
        through *one* revision, that means: every step that was executed in
        this revision finished at the revision's current hash, no step is
        unproven or contradictory (the caller refuses those separately), and
        no verified attempt exists for the task outside this revision.
        Anything else is contradictory evidence and must not settle the task.
        """

        if self.journal is None or self.receipts is None:
            return False
        revision = int(task.plan_revision)
        if not successful:
            return False
        proven_steps = {str(receipt.step_id) for receipt in successful}
        if not proven_steps <= {str(step.step_id) for step in steps}:
            # A receipt for a step outside this revision: not this revision.
            return False
        if any(
            receipt.detail.get("plan_revision") not in (None, revision) for receipt in successful
        ):
            return False
        plan_step_ids = {str(step.step_id) for step in steps}
        proven_ids = {str(receipt.receipt_id) for receipt in successful}
        if len(proven_ids) != len(successful):
            return False
        for intent in self.journal.intents_for_task(UUID(str(task.task_id))):
            if intent.state != "VERIFIED":
                continue
            if str(intent.step_id) in plan_step_ids:
                continue
            # An attempt outside this exact revision was also verified: the
            # historical record contradicts "this revision is the whole
            # applied work".
            return False
        for record in self.receipts.for_task(str(task.task_id)):
            if record.status != "SUCCEEDED" or str(record.receipt_id) in proven_ids:
                continue
            if record.detail.get("plan_revision") not in (None, revision):
                return False
        return True

    # ------------------------------------------------------------------
    # Construction
    # ------------------------------------------------------------------
    @classmethod
    def build(
        cls,
        *,
        store: SQLiteTaskStore,
        gesture_key: bytes,
        clock: Callable[[], datetime] | None = None,
        ledger: GrantLedger | None = None,
        activation_scope: ActivationScope | None = None,
    ) -> TrustedComposition:
        """Compose the trusted object graph around one open store, or fail closed.

        The caller owns the store (in the channel service, the review bridge
        opened it): exactly one store, one connection and one database
        ownership lock exist per database, shared by review, planning,
        issuance and execution. Receipts, journal, consumption and vault
        state live beside the database under deterministic sibling names.
        ``activation_scope`` (Activation B) is set only for validated
        acceptance-fixture launches: it enables production-trusted
        issuance and the executable mutation tier, bounded to the
        designated fixture project subtree. Ordinary launches pass
        None: issuance stays disabled and execution refuses.

        Two distinct startup mechanisms run before mutations enable: the
        store's ``recover_on_startup`` (on open) pauses in-flight tasks and
        forces fresh consent through replanning, and — on schema v2 — this
        build runs the mutation reconciler over journal intents,
        consumptions, receipts and vault state (FI-05). Uncertain mutations
        are reported via ``startup_reconciliation``/``unresolved_task_ids``
        and blocked, never auto-replayed.
        """
        clock = clock or (lambda: datetime.now(UTC))
        database_path = store.database_path
        consumption: ConsumptionLedger | None = None
        ledger_injected = ledger is not None
        # Activation B: validate the controlled-activation boundary
        # before composing anything. Canonical containment is decided
        # on reparse-checked resolved paths, never name prefixes.
        activation_boundary: Path | None = None
        if activation_scope is not None:
            try:
                reject_reparse_components(Path(activation_scope.project_root))
                activation_boundary = Path(activation_scope.project_root).resolve(strict=True)
                if not activation_boundary.is_dir():
                    raise CompositionUnavailable(
                        "activation_boundary_invalid",
                        "the controlled-activation fixture root is not a directory",
                    )
            except (OSError, PathSafetyError) as exc:
                raise CompositionUnavailable(
                    "activation_boundary_invalid",
                    "the designated fixture project directory could not be validated",
                ) from exc
        try:
            schema_version = int(store._connection.execute("PRAGMA user_version").fetchone()[0])

            registry = ResourceRegistry(registration_boundary=activation_boundary)
            narratives = StoredNarrativeSource()
            previews = PersistedPreviewAuthority(
                store, narratives=narratives, resources=registry, clock=clock
            )
            nonces = GestureNonceRegister(clock=clock)
            gestures = TrustedGestureAuthority(key=gesture_key, nonces=nonces, clock=clock)

            composition_ref: dict[str, TrustedComposition] = {}

            def resolve_gesture(attestation: AuthorizationAttestation) -> SignedGesture | None:
                composition = composition_ref.get("self")
                if composition is None:
                    return None
                return composition._take_pending_gesture()

            verifier = ProductionAttestationVerifier(
                authority_id=GESTURE_AUTHORITY_ID,
                previews=previews,
                gestures=gestures,
                resolve_gesture=resolve_gesture,
                clock=clock,
            )

            capabilities = CapabilityRegistry.phase2_filesystem()
            broker = PolicyBroker(
                capabilities=capabilities,
                resources=registry,
                executors=frozenset(
                    {
                        "fs.inspect_file",
                        "fs.read_file",
                        "fs.search",
                        "fs.open_folder",
                    }
                ),
            )
            session = CapabilitySession(
                store=store,
                broker=broker,
                executor=FilesystemExecutor(registry),
                clock=clock,
            )
            planner = Planner(capabilities=capabilities, resources=registry, clock=clock)

            issuer: GrantIssuer | None = None
            executor: EditExecutor | None = None
            receipts: ReceiptStore | None = None
            journal: MutationJournal | None = None
            vault: UndoVault | None = None
            startup_reconciliation: ReconciliationReport | None = None
            unresolved: set[UUID] = set()
            reconciliation_failed = False
            if schema_version >= 2:
                # The authoritative tier. GrantLedger.open shares the store's
                # connection and lock; production issuance still refuses via
                # the ledger's own GRANT_ISSUANCE_DISABLED policy. Tests may
                # inject an already-open ledger on this same store (the only
                # way a test-scoped ledger can exist); the channel service
                # never does.
                if ledger is None:
                    # Activation B: production-trusted issuance only
                    # under a validated controlled-activation scope
                    # (acceptance fixture). Every other launch keeps
                    # default-deny ledger construction.
                    ledger = GrantLedger.open(
                        store, production_trusted=activation_scope is not None
                    )
                # FI-04: the executor's authority checks at spend time,
                # after PRECHECK has been recorded against the grant.
                authority = GrantAuthority(ledger, store=store, execution_in_progress=True)
                issuer = GrantIssuer(
                    store=store, ledger=ledger, attestations=verifier, previews=previews
                )
                sibling = database_path.parent
                stem = database_path.name
                consumption = ConsumptionLedger(
                    sibling / f"{stem}.consumption.sqlite3",
                    # GrantLedger provides exactly the protocol operations;
                    # its consume() signature is narrower than the protocol's.
                    authority=cast(GrantAuthoritySource, ledger),
                    clock=clock,
                )
                vault = UndoVault(sibling / f"{stem}.vault").open()
                receipts = ReceiptStore(sibling / f"{stem}.receipts.sqlite3")
                # FI-03: the task store must independently verify durable
                # receipts before recording COMPLETED; register the real
                # loader now that the receipts database exists.
                store.set_receipt_evidence_source(receipts.receipt_facts)
                journal = MutationJournal(sibling / f"{stem}.journal.sqlite3", clock=clock)
                executor = EditExecutor(
                    registry,
                    authority,
                    vault,
                    receipts,
                    plans=store,
                    grants=consumption,
                    journal=journal,
                    clock=clock,
                )
                # FI-05: startup reconciliation BEFORE any mutation can be
                # enabled on this composition. Outstanding journal intents,
                # authoritative (and unprojected) grant consumptions,
                # durable receipts and vault state are compared by the
                # existing MutationReconciler; uncertain mutations are
                # reported, never auto-replayed. Tasks they touch stay
                # blocked (see unresolved_task_ids) until a human reviews
                # them and fresh consent is given through a new plan. The
                # task store has already paused in-flight tasks at open,
                # forcing that replanning; reconciliation failure blocks
                # every mutation rather than guessing.
                try:
                    # Startup is metadata-only. With no explicitly registered
                    # project root, the resolver reports root-dependent reads
                    # as deferred; no journal path is opened here.
                    reconciler = MutationReconciler(
                        journal=journal,
                        receipts=receipts,
                        consumption=consumption,
                        snapshots=vault,
                        resources=_RegistryResourceResolver(registry),
                    )
                    startup_reconciliation = reconciler.reconcile()
                    intents = {intent.intent_id: intent for intent in journal.open_intents()}
                    pending_by_id = {
                        str(item.consumption_id): item for item in consumption.pending()
                    }
                    for item in startup_reconciliation.needs_review:
                        if item.intent_id is not None and item.intent_id in intents:
                            unresolved.add(intents[item.intent_id].task_id)
                        if item.consumption_id is not None:
                            record = pending_by_id.get(str(item.consumption_id))
                            task_value = getattr(record, "task_id", None)
                            if task_value is not None:
                                unresolved.add(UUID(str(task_value)))
                    # Every interrupted execution remains gated until either
                    # fresh planning or authorized target reconciliation.
                    unresolved.update(
                        task_id for task_id, _prior_state in store.recovered_task_origins()
                    )
                    for receipt_record in receipts.unresolved():
                        with contextlib.suppress(ValueError):
                            unresolved.add(UUID(receipt_record.task_id))
                    # Success-state promotion is intentionally deferred until
                    # an explicit root registration allows exact target reads.
                    if ledger is not None:
                        # A restart invalidates every still-unused authorization
                        # for tasks that remain PAUSED, including spends that
                        # stopped before a journal intent was written. A prior
                        # consumption never grants authority to replay a later
                        # operation in the same plan.
                        paused_rows = store._connection.execute(
                            "SELECT id FROM tasks WHERE state = ?",
                            (PersistentTaskState.PAUSED.value,),
                        ).fetchall()
                        for paused_row in paused_rows:
                            task_id = UUID(str(paused_row["id"]))
                            grant_rows = store._connection.execute(
                                "SELECT approval_id FROM exact_approval_grants WHERE task_id = ?",
                                (str(task_id),),
                            ).fetchall()
                            for grant_row in grant_rows:
                                approval_id = UUID(str(grant_row["approval_id"]))
                                try:
                                    status = ledger.status(approval_id)
                                    if status.uses_remaining > 0:
                                        ledger.revoke(approval_id, reason_code="SCOPE_INVALIDATED")
                                except GrantNotFoundError:
                                    continue
                except Exception:
                    reconciliation_failed = True
                    startup_reconciliation = None

            composition = cls(
                mutation_enabled=activation_scope is not None or ledger_injected,
                store=store,
                registry=registry,
                narratives=narratives,
                previews=previews,
                gestures=gestures,
                nonces=nonces,
                verifier=verifier,
                planner=planner,
                session=session,
                ledger=ledger,
                issuer=issuer,
                executor=executor,
                consumption=consumption,
                receipts=receipts,
                journal=journal,
                vault=vault,
                schema_version=schema_version,
                clock=clock,
                startup_reconciliation=startup_reconciliation,
                unresolved_task_ids=frozenset(unresolved),
                reconciliation_failed=reconciliation_failed,
            )
            composition_ref["self"] = composition
            return composition
        except CompositionUnavailable:
            raise
        except Exception as exc:
            # Fail closed: release whatever this build acquired. The caller's
            # store stays open (the review surface keeps working); only the
            # trusted-execution tier reports unavailable.
            store.set_receipt_evidence_source(None)
            for sibling_store in (consumption, receipts, journal, vault, ledger):
                if sibling_store is not None:
                    with contextlib.suppress(Exception):
                        sibling_store.close()
            raise CompositionUnavailable(
                "composition_unavailable",
                "the trusted composition could not be built; no capability is available",
            ) from exc

    @classmethod
    def build_from_path(
        cls,
        *,
        database_path: Path,
        gesture_key: bytes,
        clock: Callable[[], datetime] | None = None,
    ) -> tuple[TrustedComposition, SQLiteTaskStore]:
        """Open the store and compose around it; the caller owns both.

        Returns ``(composition, store)``; close the composition first, then
        the store. Used by tests and tools; the channel service instead
        shares the review bridge's already-open store.
        """
        store = SQLiteTaskStore(database_path)
        try:
            return cls.build(store=store, gesture_key=gesture_key, clock=clock), store
        except Exception:
            store.close()
            raise

    # ------------------------------------------------------------------
    # Capability registration (deterministic; absence always has a reason)
    # ------------------------------------------------------------------
    def capabilities(self) -> tuple[CapabilityState, ...]:
        if self.ledger is None:
            mutation_reason: str | None = "schema_activation_pending"
        elif not self.mutation_enabled:
            mutation_reason = "mutation_not_enabled"
        else:
            mutation_reason = None
        return (
            CapabilityState("project_registration", True),
            CapabilityState("read_search_open", True),
            CapabilityState("task_planning", True),
            CapabilityState("exact_preview", True),
            CapabilityState("trusted_gesture", True),
            CapabilityState(
                "grant_issuance",
                self.issuer is not None and self.mutation_enabled,
                mutation_reason,
            ),
            CapabilityState(
                "edit_execution",
                self.executor is not None and self.mutation_enabled,
                mutation_reason,
            ),
            CapabilityState(
                "undo", self.executor is not None and self.mutation_enabled, mutation_reason
            ),
        )

    # ------------------------------------------------------------------
    # Authorizing gesture: server-computed binding + verified issuance
    # ------------------------------------------------------------------
    def gesture_binding(self, task_id: UUID, step_id: UUID | None = None) -> GestureBinding:
        """Bind one exact broker operation to a signed user gesture.

        Multi-step coding plans require a caller-selected persisted step. The
        resulting grant contains exactly that one operation/resource; the
        renderer cannot supply scope fields or widen the broker request.
        """
        store = self.store
        task = store.get_task(task_id)
        plan = store.get_plan(task_id, int(task.plan_revision))
        if not plan.steps or any(
            step.capability_id not in _EDIT_CAPABILITIES for step in plan.steps
        ):
            raise CompositionUnavailable("not_an_edit_plan", "the current plan is not editable")
        selected: PlanStep | None
        if step_id is None:
            if len(plan.steps) != 1:
                raise CompositionUnavailable("coding_step_required", "choose one plan operation")
            selected = plan.steps[0]
        else:
            selected = next((step for step in plan.steps if step.step_id == step_id), None)
            if selected is None:
                raise CompositionUnavailable(
                    "plan_step_unavailable", "the operation is not in this plan"
                )
        preview = self.previews.preview_for(
            task_id, plan_revision=int(task.plan_revision), plan_hash=str(task.plan_hash)
        )
        operations, approval_id = self._operations_for(plan, step_ids=(selected.step_id,))
        scope_digest = exact_approval_scope_digest(self._grant_shape(plan, operations, approval_id))
        return GestureBinding(
            task_id=task_id,
            plan_revision=int(task.plan_revision),
            plan_hash=str(task.plan_hash),
            preview_id=preview.preview_id,
            preview_digest=preview.preview_digest,
            scope_digest=scope_digest,
            step_id=selected.step_id if len(plan.steps) > 1 else None,
        )

    def issue_from_gesture(self, gesture: SignedGesture) -> GrantIssuanceOutcome:
        """Issue the exact grant for one main-signed gesture, or refuse.

        The submitted binding must equal the server-computed binding; the
        production verifier then re-checks authority, preview identity,
        freshness and the single-use nonce before the issuer persists
        anything. On the production-configured ledger the issuer still
        refuses with ``GRANT_ISSUANCE_DISABLED`` (Decision F).
        """
        expected = self.gesture_binding(gesture.binding.task_id, gesture.binding.step_id)
        if gesture.binding != expected:
            raise CompositionUnavailable(
                "gesture_binding_mismatch",
                "the submitted gesture approves a different action than the persisted one",
            )
        if self.issuer is None or self.ledger is None:
            raise CompositionUnavailable(
                "schema_activation_pending",
                "grant issuance requires the schema version 2 ledger",
            )
        plan = self.store.get_plan(gesture.binding.task_id, gesture.binding.plan_revision)
        selected_step_id = gesture.binding.step_id
        if selected_step_id is None:
            if len(plan.steps) != 1:
                raise CompositionUnavailable(
                    "coding_step_required", "one operation must be approved at a time"
                )
            selected_step_id = plan.steps[0].step_id
        selected = next((step for step in plan.steps if step.step_id == selected_step_id), None)
        if selected is None:
            raise CompositionUnavailable(
                "plan_step_unavailable", "the operation is not in this plan"
            )
        operations, approval_id = self._operations_for(plan, step_ids=(selected_step_id,))
        self.note_gesture(gesture)
        now = self.clock()
        attestation = AuthorizationAttestation(
            authorization_id=uuid4(),
            authority_id=GESTURE_AUTHORITY_ID,
            approval_origin="trusted-electron",
            task_id=gesture.binding.task_id,
            plan_revision=gesture.binding.plan_revision,
            plan_hash=gesture.binding.plan_hash,
            preview_id=gesture.binding.preview_id,
            preview_digest=gesture.binding.preview_digest,
            scope_digest=gesture.binding.scope_digest,
            authorized_at=now,
            expires_at=now + _GRANT_WINDOW,
        )
        return self.issuer.issue(
            attestation=attestation,
            task_id=gesture.binding.task_id,
            plan_revision=gesture.binding.plan_revision,
            plan_hash=gesture.binding.plan_hash,
            operations=operations,
            max_tier=selected.risk_tier,
            issued_at=now,
            expires_at=now + _GRANT_WINDOW,
            uses_remaining=1,
            approval_id=approval_id,
        )

    def _operations_for(
        self, plan: TaskPlan, *, step_ids: tuple[UUID, ...] | None = None
    ) -> tuple[tuple[ApprovedOperation, ...], UUID]:
        selected = tuple(
            step for step in plan.steps if step_ids is None or step.step_id in step_ids
        )
        if not selected or (step_ids is not None and len(selected) != len(step_ids)):
            raise CompositionUnavailable(
                "plan_step_unavailable", "the selected operation is unavailable"
            )
        operations: list[ApprovedOperation] = []
        approval_ids: set[UUID] = set()
        for step in selected:
            arguments_sha256, effect_sha256 = operation_hashes(step)
            operations.append(
                ApprovedOperation(
                    step_id=step.step_id,
                    capability_id=step.capability_id,
                    risk_tier=step.risk_tier,
                    arguments_sha256=arguments_sha256,
                    expected_effect_sha256=effect_sha256,
                    resources=tuple(
                        ApprovedResourceVersion(
                            resource_id=resource.resource_id,
                            expected_version=resource.expected_version,
                        )
                        for resource in step.resources
                    ),
                    recovery_class=RecoveryClass(step.recovery_class),
                )
            )
            raw_approval = step.arguments.get("approval_id")
            if not isinstance(raw_approval, str):
                raise CompositionUnavailable(
                    "plan_has_no_approval_identity",
                    "the persisted operation names no approval identity",
                )
            approval_ids.add(UUID(raw_approval))
        if len(approval_ids) != 1:
            raise CompositionUnavailable(
                "operation_approval_scope_ambiguous",
                "each grant must map to exactly one approval identity",
            )
        return tuple(operations), next(iter(approval_ids))

    def _grant_shape(
        self, plan: TaskPlan, operations: tuple[ApprovedOperation, ...], approval_id: UUID
    ) -> ExactApprovalGrant:
        now = self.clock()
        return ExactApprovalGrant(
            approval_id=approval_id,
            task_id=plan.task_id,
            plan_revision=plan.revision,
            plan_hash=plan.plan_hash,
            operations=operations,
            max_tier=max(operation.risk_tier for operation in operations),
            issued_at=now,
            expires_at=now + _GRANT_WINDOW,
            uses_remaining=1,
            revoked_at=None,
            approval_origin="trusted-electron",
        )

    # ------------------------------------------------------------------
    # Gesture hand-off (main -> verifier, exactly once)
    # ------------------------------------------------------------------
    def note_gesture(self, gesture: SignedGesture) -> None:
        """Record the signed gesture main delivered for the pending approval.

        At most one gesture may be pending: a second arrival while one is
        outstanding is refused rather than overwriting evidence.
        """
        with self._gesture_lock:
            if self._pending_gesture is not None:
                raise CompositionUnavailable(
                    "gesture_already_pending",
                    "a signed gesture is already awaiting verification",
                )
            self._pending_gesture = gesture

    def _take_pending_gesture(self) -> SignedGesture | None:
        with self._gesture_lock:
            gesture = self._pending_gesture
            self._pending_gesture = None
            return gesture

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    def close(self) -> None:
        """Close the tiers this composition owns (never the caller's store)."""
        if self._closed:
            return
        self._closed = True
        # Receipt-gated transitions fail closed once the source is gone.
        self.store.set_receipt_evidence_source(None)
        # Outstanding gesture nonces die with the session (Decision A).
        with self._gesture_lock:
            self._pending_gesture = None
        for closer in (
            getattr(self.consumption, "close", None),
            getattr(self.journal, "close", None),
            getattr(self.receipts, "close", None),
            getattr(self.vault, "close", None),
            getattr(self.ledger, "close", None),
        ):
            if closer is not None:
                with contextlib.suppress(Exception):
                    closer()


__all__ = [
    "CAPABILITY_GROUPS",
    "GESTURE_AUTHORITY_ID",
    "ActivationScope",
    "CapabilityState",
    "CompositionUnavailable",
    "TrustedComposition",
]
