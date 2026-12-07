"""Composition-backed live workflow surface for the authenticated channel.

This bridge serves the Phase 2 final-integration channel kinds on top of the
one trusted composition root (:class:`TrustedComposition`): user-authorized
project registration, bounded read/search/open, real task creation, exact
preview delivery, the authorizing-gesture flow, approved-edit execution,
receipt retrieval and separately-authorized undo.

Trust rules enforced here, mirroring the decisions in the integration plan:

* Nothing in a renderer-originated payload can authorize anything. The
  renderer may only *ask main to initiate*; signing happens in Electron main
  after a native confirmation, and this bridge only ever *verifies*.
* Authorization is derived from persisted backend state (the current plan,
  the authoritative preview, the exact scope digest recomputed from the
  plan) — never from identity fields echoed back by the client. Client-
  supplied binding fields on ``gesture.submit`` are checked against the
  server-computed binding, not trusted.
* Every failure is a bounded machine reason; no exception crosses the wire,
  and no partial success is ever reported as success.
* When the schema-v2 tier is absent (shipped configuration), the mutation
  kinds answer ``schema_activation_pending`` and production issuance
  continues to be refused by the ledger itself
  (``GRANT_ISSUANCE_DISABLED``) — this bridge cannot widen either gate.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import re
from collections.abc import Callable
from dataclasses import fields as fields_of
from dataclasses import is_dataclass
from datetime import datetime
from pathlib import Path
from uuid import UUID, uuid4

from aether.channel.app_storage import METADATA_ONLY_PROJECT_CAPABILITIES
from aether.core.composition import CompositionUnavailable, TrustedComposition
from aether.core.edits.executor import EditDenied, EditOutcome, EditRequest
from aether.core.edits.receipts import ActionReceiptRecord, ReceiptError
from aether.core.fs.session import CapabilityOutcome
from aether.core.grants.errors import GrantDeniedError, GrantIssuanceDenied, GrantNotFoundError
from aether.core.persistence import (
    ExecutionEvidence,
    PersistentTaskState,
)
from aether.core.persistence.models import PlanStep, TaskPlan
from aether.core.persistence.sqlite_store import IllegalPersistentTransition, StoredTask
from aether.core.planning.authorizing_gesture import (
    GestureBinding,
    GestureRejected,
    SignedGesture,
)
from aether.core.planning.edit_binding import ApprovedEdit, EditBindingError
from aether.core.planning.planner import PlanGoal, PlanIntent, PlannerError
from aether.core.resources.bounded_read import BoundedReadError, read_bounded_bytes
from aether.core.resources.path_safety import PathSafetyError
from aether.core.resources.registry import ResourceRegistryError
from aether.core.review_contract import electron_preview_payload
from aether.core.vault.undo_vault import VaultError

_UUID_TEXT = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
_SHA256_TEXT = re.compile(r"^[0-9a-fA-F]{64}$")
_MAX_PROPOSED_BYTES = 1_000_000
_MAX_READ_WIRE_BYTES = 16 * 1024
# Aligned with the edit executor's own bound: a target larger than this can
# never be edited, so hashing/planning it is refused before allocation.
_MAX_TARGET_BYTES = 4 * 1024 * 1024
_HASH_CHUNK_BYTES = 64 * 1024
# Plan-argument keys the bridge alone may set (FI-06): caller-supplied
# values for these are discarded, never merged.
_RESERVED_ARGUMENT_KEYS = frozenset(
    {"resource_id", "step_id", "approval_id", "expected_sha256", "receipt_id", "snapshot_id"}
)
_EDIT_CAPABILITIES = frozenset({"fs.apply_approved_edit", "fs.undo_edit"})

_READ_GOALS = {
    "inspect_file": PlanGoal.INSPECT_FILE,
    "read_file": PlanGoal.READ_FILE,
    "search_project": PlanGoal.SEARCH_PROJECT,
    "open_folder": PlanGoal.OPEN_FOLDER,
}
_EDIT_GOALS = {"apply_edit": PlanGoal.APPLY_EDIT, "undo_edit": PlanGoal.UNDO_EDIT}


class _Refused(Exception):
    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


def _canonical_sha256(value: object) -> str:
    text = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _uuid_field(value: object, reason: str = "invalid_request") -> UUID:
    if not isinstance(value, str) or _UUID_TEXT.fullmatch(value) is None:
        raise _Refused(reason)
    return UUID(value)


class LiveBridge:
    """Serves the live workflow kinds from the trusted composition."""

    def __init__(self, composition: TrustedComposition, *, metadata_only: bool = False) -> None:
        self._composition = composition
        # Under a metadata-only launch the bridge must not hand out a
        # capability that searches, edits, undoes or inspects a repository,
        # even to a peer the channel has already admitted: the campaign claims
        # the process *cannot* mutate, and a registration is where it would
        # acquire the means. The channel's allowlist decides which operations
        # may be requested; this decides what they may be granted. The retained
        # capability set, and why it still contains `fs.read_file`, is
        # documented at METADATA_ONLY_PROJECT_CAPABILITIES.
        self._metadata_only = metadata_only
        # Exact proposed bytes, held process-locally like preview narratives:
        # losing them on restart forces a safe re-plan, never a guess.
        self._proposed: dict[tuple[str, int], bytes | dict[str, bytes]] = {}

    def attach_coding_post_image(
        self, *, task_id: UUID, session_id: str, proposed_content: bytes
    ) -> None:
        """Bind process-local model bytes to one persisted, exact coding plan.

        The assistant never provides an executor or permission. This handoff
        verifies the persisted step, session/workspace context and approved
        post-image digest before the existing LiveBridge can execute it.
        """
        task = self._composition.store.get_task(task_id)
        if PersistentTaskState(task.state) is not PersistentTaskState.PREVIEW_READY:
            raise _Refused("coding_plan_not_preview_ready")
        plan = self._composition.store.get_plan(task_id, int(task.plan_revision))
        if len(plan.steps) != 1:
            raise _Refused("coding_vertical_slice_single_file_only")
        step = plan.steps[0]
        if step.capability_id != "fs.apply_approved_edit" or len(step.resources) != 1:
            raise _Refused("coding_plan_not_editable")
        if step.expected_state.get("extension_session_id") != session_id:
            raise _Refused("coding_session_binding_mismatch")
        if step.expected_state.get("workspace_id") != task.project_id:
            raise _Refused("coding_workspace_binding_mismatch")
        resource_id = step.resources[0].resource_id
        try:
            binding = ApprovedEdit.from_step_arguments(
                resource_id=resource_id, values=step.expected_effect
            )
            registered = self._composition.registry.resource_by_id(resource_id)
            resolved = self._composition.registry.resolve(
                registered.root_id, registered.relative_path
            )
            current = read_bounded_bytes(resolved, max_bytes=_MAX_TARGET_BYTES)
            binding.verify_proposed(proposed_content=proposed_content, current_pre_image=current)
        except (EditBindingError, ResourceRegistryError, BoundedReadError, ValueError) as exc:
            raise _Refused(getattr(exc, "reason_code", "coding_post_image_binding_failed")) from exc
        self._proposed[(str(task_id), plan.revision)] = bytes(proposed_content)

    def attach_coding_post_images(
        self,
        *,
        task_id: UUID,
        session_id: str,
        proposed_content_by_resource: dict[str, bytes],
    ) -> None:
        """Bind every generated image to its exact step for complete review.

        This is a preview handoff only. Multi-resource approval and execution
        remain refused by the existing single-resource live executor.
        """
        task = self._composition.store.get_task(task_id)
        if PersistentTaskState(task.state) is not PersistentTaskState.PREVIEW_READY:
            raise _Refused("coding_plan_not_preview_ready")
        plan = self._composition.store.get_plan(task_id, int(task.plan_revision))
        if not plan.steps:
            raise _Refused("coding_plan_empty")
        if any(
            step.capability_id != "fs.apply_approved_edit" or len(step.resources) != 1
            for step in plan.steps
        ):
            raise _Refused("coding_plan_not_editable")
        expected_ids = {step.resources[0].resource_id for step in plan.steps}
        if set(proposed_content_by_resource) != expected_ids:
            raise _Refused("coding_post_image_resource_scope_mismatch")
        verified: dict[str, bytes] = {}
        for step in plan.steps:
            if step.expected_state.get("extension_session_id") != session_id:
                raise _Refused("coding_session_binding_mismatch")
            if step.expected_state.get("workspace_id") != task.project_id:
                raise _Refused("coding_workspace_binding_mismatch")
            resource_id = step.resources[0].resource_id
            proposed_content = proposed_content_by_resource[resource_id]
            try:
                binding = ApprovedEdit.from_step_arguments(
                    resource_id=resource_id, values=step.expected_effect
                )
                registered = self._composition.registry.resource_by_id(resource_id)
                resolved = self._composition.registry.resolve(
                    registered.root_id, registered.relative_path
                )
                current = read_bounded_bytes(resolved, max_bytes=_MAX_TARGET_BYTES)
                binding.verify_proposed(
                    proposed_content=proposed_content, current_pre_image=current
                )
            except (EditBindingError, ResourceRegistryError, BoundedReadError, ValueError) as exc:
                raise _Refused(
                    getattr(exc, "reason_code", "coding_post_image_binding_failed")
                ) from exc
            verified[resource_id] = bytes(proposed_content)
        key = (str(task_id), plan.revision)
        if len(verified) == 1:
            self._proposed[key] = next(iter(verified.values()))
        else:
            # Keep the exact, independently verified images in process memory
            # for ordered one-resource broker calls. Restart loses them and
            # therefore refuses replay; the durable plan and receipts remain.
            self._proposed[key] = verified

    # ------------------------------------------------------------------
    # Project registration (user-authorized; path chosen in main's dialog)
    # ------------------------------------------------------------------
    def register_project(self, payload: object) -> dict[str, object]:
        def run() -> dict[str, object]:
            if not isinstance(payload, dict) or set(payload) != {"alias", "path"}:
                raise _Refused("invalid_request")
            alias, path = payload["alias"], payload["path"]
            if not isinstance(alias, str) or not isinstance(path, str):
                raise _Refused("invalid_request")
            root = self._composition.registry.register_root(
                alias,
                path,
                allowed_capabilities=(
                    METADATA_ONLY_PROJECT_CAPABILITIES
                    if self._metadata_only
                    else frozenset(
                        {
                            "fs.inspect_file",
                            "fs.read_file",
                            "fs.search",
                            "fs.open_folder",
                            "fs.apply_approved_edit",
                            "fs.undo_edit",
                            "coding.inspect.repository",
                        }
                    )
                ),
            )
            # Under a metadata-only launch, registration must not initiate
            # mutation reconciliation at all. Reconciliation proves a
            # historical post-image by reading the target file, and the
            # retained `fs.read_file` capability (see
            # METADATA_ONLY_PROJECT_CAPABILITIES) would permit exactly that
            # read. `require_fresh` refuses to start when inherited intents
            # exist; on a fresh campaign database there is nothing to reconcile
            # and no read is attempted. The ordinary bridge keeps the full
            # authorized deferred-recovery lifecycle.
            if self._metadata_only:
                fresh, detail = self._composition.recovery_is_fresh()
                recovery: dict[str, object] = {
                    "correlationId": str(uuid4()),
                    "rootId": str(root.root_id),
                    "status": "observation_only" if fresh else "recovery_required",
                    "reconciliation": "not_attempted_metadata_only",
                    "fresh": fresh,
                    "detail": detail,
                    "results": [],
                }
            else:
                recovery = self._composition.reconcile_after_root_registration(root.root_id)
            return {
                "rootId": str(root.root_id),
                "alias": root.alias,
                "deferredRecovery": recovery,
            }

        return self._guarded(run)

    def recovery_status(self, payload: object) -> dict[str, object]:
        """Return metadata-only recovery state without touching target paths."""

        def run() -> dict[str, object]:
            if payload != {}:
                raise _Refused("invalid_request")
            composition = self._composition
            report = composition.startup_reconciliation
            intents = (
                {intent.intent_id: intent for intent in composition.journal.open_intents()}
                if composition.journal is not None
                else {}
            )
            pending = (
                {str(item.consumption_id): item for item in composition.consumption.pending()}
                if composition.consumption is not None
                else {}
            )
            results: list[dict[str, str]] = []
            if report is not None:
                for item in report.needs_review:
                    task_id = None
                    if item.intent_id in intents:
                        task_id = intents[item.intent_id].task_id
                    elif item.consumption_id is not None:
                        task_id = getattr(pending.get(str(item.consumption_id)), "task_id", None)
                    if task_id is not None:
                        result = {
                            "taskId": str(task_id),
                            "status": "recovery_required",
                            "reasonCode": item.reason_code,
                        }
                        if item.intent_id is not None:
                            result["intentId"] = str(item.intent_id)
                        results.append(result)
            represented = {item["taskId"] for item in results}
            for task_id, _prior_state in composition.store.recovered_task_origins():
                if str(task_id) not in represented:
                    results.append(
                        {
                            "taskId": str(task_id),
                            "status": "recovery_required",
                            "reasonCode": "recovery_authorization_deferred",
                        }
                    )
            return {
                "correlationId": str(uuid4()),
                "status": "recovery_required"
                if composition.reconciliation_failed or results
                else "ready",
                "results": results,
            }

        return self._guarded(run)

    def resolve_resource(self, payload: object) -> dict[str, object]:
        def run() -> dict[str, object]:
            if not isinstance(payload, dict) or set(payload) != {"rootId", "relativePath"}:
                raise _Refused("invalid_request")
            root_id = _uuid_field(payload["rootId"])
            relative = payload["relativePath"]
            if not isinstance(relative, str):
                raise _Refused("invalid_request")
            resolved = self._composition.registry.resolve(root_id, relative)
            return {
                "resourceId": resolved.ref.resource_id,
                "version": resolved.version_token,
                "kind": resolved.ref.kind,
            }

        return self._guarded(run)

    # ------------------------------------------------------------------
    # Tasks and planning
    # ------------------------------------------------------------------
    def create_task(self, payload: object) -> dict[str, object]:
        def run() -> dict[str, object]:
            if not isinstance(payload, dict) or set(payload) != {"goal"}:
                raise _Refused("invalid_request")
            goal = payload["goal"]
            if not isinstance(goal, str) or not goal.strip():
                raise _Refused("invalid_request")
            task = self._composition.store.create_task(goal)
            return {"taskId": str(task.task_id)}

        return self._guarded(run)

    def plan_task(self, payload: object) -> dict[str, object]:
        def run() -> dict[str, object]:
            if (
                not isinstance(payload, dict)
                or not {
                    "taskId",
                    "goal",
                    "resourceId",
                }
                <= set(payload)
                or not set(payload)
                <= {
                    "taskId",
                    "goal",
                    "resourceId",
                    "arguments",
                    "proposedContentBase64",
                    "receiptId",
                }
            ):
                raise _Refused("invalid_request")
            task_id = _uuid_field(payload["taskId"])
            goal_name = payload["goal"]
            resource_id = payload["resourceId"]
            if not isinstance(goal_name, str) or not isinstance(resource_id, str):
                raise _Refused("invalid_request")
            goal = _READ_GOALS.get(goal_name) or _EDIT_GOALS.get(goal_name)
            if goal is None:
                raise _Refused("unsupported_goal")
            arguments_in = payload.get("arguments") or {}
            if not isinstance(arguments_in, dict):
                raise _Refused("invalid_request")
            # FI-06: security-critical argument keys are bridge-generated.
            # Caller values for them are discarded, never merged, so a
            # planning request cannot override the authoritative resource
            # identity, approval identity, expected hash or (FI-07) the
            # receipt/snapshot an undo is bound to.
            arguments: dict[str, object] = {
                key: value
                for key, value in arguments_in.items()
                if key not in _RESERVED_ARGUMENT_KEYS
            }
            arguments["resource_id"] = resource_id
            proposed: bytes | None = None
            expected_state: dict[str, object] = {}
            if goal is PlanGoal.APPLY_EDIT:
                raw = payload.get("proposedContentBase64")
                if not isinstance(raw, str):
                    raise _Refused("proposed_content_required")
                try:
                    proposed = base64.b64decode(raw, validate=True)
                except (binascii.Error, ValueError) as exc:
                    raise _Refused("invalid_request") from exc
                if len(proposed) > _MAX_PROPOSED_BYTES:
                    raise _Refused("proposed_content_too_large")
            elif goal is PlanGoal.UNDO_EDIT:
                # FI-07: the restoration bytes, receipt and snapshot are
                # derived from the durable receipt + protected vault —
                # caller-supplied restoration content is refused outright.
                if "proposedContentBase64" in payload:
                    raise _Refused("undo_content_must_be_derived")
                receipt_id = _uuid_field(payload.get("receiptId"))
                proposed, undo_arguments, expected_state = self._derive_undo(
                    receipt_id, resource_id
                )
                arguments.update(undo_arguments)
                resource_id = str(arguments["resource_id"])
            if goal in (PlanGoal.APPLY_EDIT, PlanGoal.UNDO_EDIT):
                arguments["approval_id"] = str(uuid4())
                if goal is PlanGoal.APPLY_EDIT:
                    arguments["expected_sha256"] = self._current_file_sha256(resource_id)
                # Placeholder, corrected after the first in-memory build below:
                # the persisted step arguments must name the plan step's real
                # (planner-derived) id, because the executor's grant scope
                # check hashes those arguments verbatim.
                arguments["step_id"] = str(uuid4())

            store = self._composition.store
            task = store.get_task(task_id)
            state = PersistentTaskState(task.state)
            if state is PersistentTaskState.RECEIVED or state in {
                PersistentTaskState.PREVIEW_READY,
                PersistentTaskState.AWAITING_APPROVAL,
                PersistentTaskState.VALIDATING,
            }:
                store.transition_task(task_id, PersistentTaskState.PLANNING)
            elif state is not PersistentTaskState.PLANNING:
                raise _Refused("task_not_plannable")
            revision = int(store.get_task(task_id).plan_revision) + 1
            intent = PlanIntent(
                goal=goal,
                resource_id=resource_id,
                arguments=arguments,
                summary=f"{goal_name} via trusted channel",
                proposed_content=proposed,
                expected_state=expected_state,
            )
            planned = self._composition.planner.plan(task_id, intent, revision=revision)
            if goal in (PlanGoal.APPLY_EDIT, PlanGoal.UNDO_EDIT) and str(
                planned.step_id
            ) != arguments.get("step_id"):
                # Rebuild in memory with the step identity aligned (see the
                # placeholder note above); only this second build is persisted.
                arguments["step_id"] = str(planned.step_id)
                intent = PlanIntent(
                    goal=goal,
                    resource_id=resource_id,
                    arguments=arguments,
                    summary=f"{goal_name} via trusted channel",
                    proposed_content=proposed,
                    expected_state=expected_state,
                )
                planned = self._composition.planner.plan(task_id, intent, revision=revision)
            plan_hash = store.save_plan(planned.plan)
            self._composition.narratives.remember(
                task_id=task_id,
                plan_revision=revision,
                plan_hash=plan_hash,
                narrative=planned.narrative,
            )
            if proposed is not None:
                self._proposed[(str(task_id), revision)] = proposed
            store.transition_task(task_id, PersistentTaskState.PREVIEW_READY)
            preview = self._composition.previews.preview_for(
                task_id, plan_revision=revision, plan_hash=plan_hash
            )
            return {
                "taskId": str(task_id),
                "planRevision": revision,
                "planHash": plan_hash,
                "preview": electron_preview_payload(preview),
            }

        return self._guarded(run)

    # ------------------------------------------------------------------
    # Bounded read/search/open execution (no grant required; T0/T1)
    # ------------------------------------------------------------------
    def execute_read(self, payload: object) -> dict[str, object]:
        def run() -> dict[str, object]:
            if not isinstance(payload, dict) or set(payload) != {"taskId"}:
                raise _Refused("invalid_request")
            task_id = _uuid_field(payload["taskId"])
            store = self._composition.store
            task = store.get_task(task_id)
            plan = store.get_plan(task_id, int(task.plan_revision))
            step = plan.steps[0]
            session = self._composition.session
            resource_id = step.resources[0].resource_id if step.resources else None
            if resource_id is None:
                raise _Refused("plan_has_no_resource")
            if step.capability_id == "fs.inspect_file":
                outcome = session.inspect(task_id=task_id, resource_id=resource_id)
                result = self._outcome_payload(outcome)
            elif step.capability_id == "fs.read_file":
                outcome = session.read(
                    task_id=task_id, resource_id=resource_id, max_bytes=_MAX_READ_WIRE_BYTES
                )
                result = self._outcome_payload(outcome)
            elif step.capability_id == "fs.search":
                query = step.arguments.get("query")
                if not isinstance(query, str):
                    raise _Refused("plan_arguments_invalid")
                outcome = session.search(task_id=task_id, resource_id=resource_id, query=query)
                result = self._outcome_payload(outcome)
            elif step.capability_id == "fs.open_folder":
                outcome = session.open(task_id=task_id, resource_id=resource_id)
                result = self._outcome_payload(outcome)
            else:
                raise _Refused("not_a_read_plan")
            return {"taskId": str(task_id), **result}

        return self._guarded(run)

    # ------------------------------------------------------------------
    # Authorizing gesture: begin (server-computed binding + nonce)
    # ------------------------------------------------------------------
    def begin_gesture(self, payload: object) -> dict[str, object]:
        def run() -> dict[str, object]:
            if not isinstance(payload, dict) or set(payload) not in (
                {"taskId"},
                {"taskId", "stepId"},
            ):
                raise _Refused("invalid_request")
            task_id = _uuid_field(payload["taskId"])
            store = self._composition.store
            task = store.get_task(task_id)
            plan = store.get_plan(task_id, int(task.plan_revision))
            requested_step = payload.get("stepId")
            step_id = _uuid_field(requested_step) if requested_step is not None else None
            if len(plan.steps) > 1 and step_id is None:
                raise _Refused("coding_step_required")
            binding = self._composition.gesture_binding(task_id, step_id)
            state = PersistentTaskState(task.state)
            if state is PersistentTaskState.PREVIEW_READY:
                store.transition_task(task_id, PersistentTaskState.AWAITING_APPROVAL)
            elif state is not PersistentTaskState.AWAITING_APPROVAL:
                raise _Refused("task_not_awaiting_approval")
            nonce = self._composition.nonces.issue(binding)
            return {"nonce": nonce, "binding": self._binding_payload(binding)}

        return self._guarded(run)

    def submit_gesture(self, payload: object) -> dict[str, object]:
        def run() -> dict[str, object]:
            gesture = self._parse_gesture(payload)
            # All trust decisions live in the composition: it recomputes the
            # binding from persisted state, verifies the gesture through the
            # production verifier and issues (or refuses) the exact grant.
            outcome = self._composition.issue_from_gesture(gesture)
            return {"approvalId": str(outcome.approval_id), "scopeDigest": outcome.scope_digest}

        return self._guarded(run)

    def invalidate_coding_execution(self, payload: object, *, reason: str) -> dict[str, object]:
        """Revoke approval and abandon a stale coding proposal without replay."""
        try:
            if not isinstance(payload, dict) or set(payload) not in (
                {"taskId"},
                {"taskId", "stepId"},
            ):
                raise _Refused("invalid_request")
            task_id = _uuid_field(payload["taskId"])
            task = self._composition.store.get_task(task_id)
            plan = self._composition.store.get_plan(task_id, int(task.plan_revision))
            raw_step_id = payload.get("stepId")
            if raw_step_id is not None and not any(
                str(step.step_id) == raw_step_id for step in plan.steps
            ):
                raise _Refused("coding_step_unavailable")
            if not plan.steps or any(
                "extension_session_id" not in step.expected_state for step in plan.steps
            ):
                raise _Refused("not_a_coding_plan")
            self._proposed.pop((str(task_id), plan.revision), None)
            state = PersistentTaskState(task.state)
            prior = self._successful_operation_receipts(task_id)
            if state in {
                PersistentTaskState.PREVIEW_READY,
                PersistentTaskState.AWAITING_APPROVAL,
            }:
                self._composition.store.transition_task(
                    task_id,
                    PersistentTaskState.CANCELLED,
                    error_code=reason[:64],
                )
                self._revoke_unconsumed_plan_grants(plan)
                return {"status": "unavailable", "reason": reason[:64]}
            if state is PersistentTaskState.POSTCHECK and prior:
                # A preceding file write has a verified durable receipt. The
                # next resource failed its fresh precondition before entering
                # the executor, so settle partial completion here rather than
                # depending on Electron to send coding.approval.cancel.
                receipt = prior[-1]
                if receipt.approval_id is None:
                    raise _Refused("partial_receipt_scope_missing")
                self._composition.store.advance_execution_state(
                    task_id,
                    PersistentTaskState.PARTIALLY_COMPLETED,
                    evidence=ExecutionEvidence(
                        approval_id=UUID(receipt.approval_id), receipt_id=receipt.receipt_id
                    ),
                )
                self._revoke_unconsumed_plan_grants(plan)
                return self._partial_result(task_id, prior)
            if state in {
                PersistentTaskState.PRECHECK,
                PersistentTaskState.EXECUTING,
                PersistentTaskState.RECOVERING,
            }:
                # A live mutation may have crossed its consume point. Preserve
                # an explicit uncertain state; never describe this as rollback.
                step = next(
                    (
                        item
                        for item in plan.steps
                        if raw_step_id is None or str(item.step_id) == raw_step_id
                    ),
                    plan.steps[0],
                )
                self._composition.store.advance_execution_state(
                    task_id,
                    PersistentTaskState.UNVERIFIED,
                    evidence=ExecutionEvidence(
                        approval_id=UUID(str(step.arguments["approval_id"])),
                        mutation_may_have_happened=True,
                    ),
                )
                self._revoke_unconsumed_plan_grants(plan)
                return {
                    "taskId": str(task_id),
                    "status": "UNVERIFIED",
                    "reasonCode": reason[:64],
                    "receiptId": None,
                    "preSha256": None,
                    "postSha256": None,
                    "snapshotId": None,
                    "receipts": [
                        {
                            "stepId": item.step_id,
                            "resourceId": item.resource_id,
                            "receiptId": str(item.receipt_id),
                            "preSha256": item.pre_sha256,
                            "postSha256": item.post_sha256,
                            "status": item.status,
                        }
                        for item in prior
                    ],
                }
            if state in {PersistentTaskState.PARTIALLY_COMPLETED, PersistentTaskState.UNVERIFIED}:
                return {
                    "taskId": str(task_id),
                    "status": state.value,
                    "reasonCode": reason[:64],
                    "receiptId": None,
                    "preSha256": None,
                    "postSha256": None,
                    "snapshotId": None,
                    "receipts": [
                        {
                            "stepId": item.step_id,
                            "resourceId": item.resource_id,
                            "receiptId": str(item.receipt_id),
                            "preSha256": item.pre_sha256,
                            "postSha256": item.post_sha256,
                            "status": item.status,
                        }
                        for item in prior
                    ],
                }
            return {"status": "unavailable", "reason": reason[:64]}
        except Exception as exc:
            reason = getattr(exc, "reason_code", getattr(exc, "reason", type(exc).__name__))
            return {"status": "unavailable", "reason": str(reason).lower()[:64]}

    def cancel_coding_approvals(self, payload: object) -> dict[str, object]:
        """Cancel an unexecuted multi-file approval round or settle partial work."""

        def run() -> dict[str, object]:
            if not isinstance(payload, dict) or set(payload) != {"taskId"}:
                raise _Refused("invalid_request")
            task_id = _uuid_field(payload["taskId"])
            task = self._composition.store.get_task(task_id)
            plan = self._composition.store.get_plan(task_id, int(task.plan_revision))
            if len(plan.steps) < 2 or any(
                "extension_session_id" not in step.expected_state for step in plan.steps
            ):
                raise _Refused("not_a_multi_file_coding_plan")
            self._revoke_unconsumed_plan_grants(plan)
            state = PersistentTaskState(task.state)
            if state in {PersistentTaskState.PREVIEW_READY, PersistentTaskState.AWAITING_APPROVAL}:
                self._composition.store.transition_task(task_id, PersistentTaskState.CANCELLED)
                return {"taskId": str(task_id), "status": "CANCELLED", "receipts": []}
            if state is PersistentTaskState.POSTCHECK:
                prior = self._successful_operation_receipts(task_id)
                if prior:
                    receipt = prior[-1]
                    if receipt.approval_id is None:
                        raise _Refused("partial_receipt_scope_missing")
                    self._composition.store.advance_execution_state(
                        task_id,
                        PersistentTaskState.PARTIALLY_COMPLETED,
                        evidence=ExecutionEvidence(
                            approval_id=UUID(receipt.approval_id), receipt_id=receipt.receipt_id
                        ),
                    )
                    return self._partial_result(task_id, prior)
            if state in {
                PersistentTaskState.COMPLETED,
                PersistentTaskState.PARTIALLY_COMPLETED,
                PersistentTaskState.UNVERIFIED,
                PersistentTaskState.CANCELLED,
                PersistentTaskState.FAILED,
            }:
                return {
                    "taskId": str(task_id),
                    "status": state.value,
                    "receipts": [
                        {
                            "receiptId": str(item.receipt_id),
                            "stepId": item.step_id,
                            "resourceId": item.resource_id,
                            "status": item.status,
                        }
                        for item in self._successful_operation_receipts(task_id)
                    ],
                }
            raise _Refused("coding_operation_state_requires_reconciliation")

        return self._guarded(run)

    # ------------------------------------------------------------------
    # Approved-edit execution + receipt + undo
    # ------------------------------------------------------------------
    def execute_edit(self, payload: object) -> dict[str, object]:
        def run() -> dict[str, object]:
            if not isinstance(payload, dict) or set(payload) not in (
                {"taskId"},
                {"taskId", "stepId"},
            ):
                raise _Refused("invalid_request")
            task_id = _uuid_field(payload["taskId"])
            requested_step = payload.get("stepId")
            step_id = _uuid_field(requested_step) if requested_step is not None else None
            composition = self._composition
            if composition.executor is None:
                raise _Refused("schema_activation_pending")
            if not composition.mutation_enabled:
                # Execution-disable guarantee: an ordinary launch refuses
                # execution even over a database holding previously
                # issued (unconsumed) Activation B grants. Issuance
                # denial alone was never this guarantee.
                raise _Refused("mutation_not_enabled")
            if composition.reconciliation_failed or task_id in composition.unresolved_task_ids:
                raise _Refused("startup_reconciliation_required")
            store = composition.store
            task = store.get_task(task_id)
            plan = store.get_plan(task_id, int(task.plan_revision))
            if not plan.steps:
                raise _Refused("plan_empty")
            if len(plan.steps) > 1 and step_id is None:
                raise _Refused("coding_step_required")
            step = (
                next((item for item in plan.steps if item.step_id == step_id), None)
                if step_id is not None
                else plan.steps[0]
            )
            if step is None or step.capability_id not in _EDIT_CAPABILITIES:
                raise _Refused("not_an_edit_plan")
            if len(step.resources) != 1:
                raise _Refused("single_resource_operation_required")
            approval_id = UUID(str(step.arguments["approval_id"]))
            evidence = ExecutionEvidence(approval_id=approval_id)
            # Dependencies must have independent durable success receipts;
            # request order or renderer claims cannot satisfy the DAG.
            if step.dependencies:
                if composition.receipts is None:
                    raise _Refused("schema_activation_pending")
                succeeded_steps = {
                    UUID(item.step_id)
                    for item in composition.receipts.for_task(str(task_id))
                    if item.status == "SUCCEEDED" and item.verified_at is not None
                }
                if not set(step.dependencies) <= succeeded_steps:
                    raise _Refused("coding_dependency_not_satisfied")
            # Build the request before state transition: process restart loses
            # proposal bytes and must refuse rather than reconstruct/replay.
            proposed_entry = self._proposed.get((str(task_id), int(task.plan_revision)))
            if step.capability_id == "fs.apply_approved_edit":
                if isinstance(proposed_entry, dict):
                    proposed = proposed_entry.get(step.resources[0].resource_id)
                else:
                    proposed = proposed_entry
                if proposed is None:
                    raise _Refused("proposed_content_unavailable")
                request = self._edit_request(task, plan, step, proposed_content=proposed)
            else:
                receipt_id = UUID(str(step.arguments["receipt_id"]))
                snapshot_id = UUID(str(step.arguments["snapshot_id"]))
                request = self._edit_request(task, plan, step, proposed_content=b"")

            # FI-04: PRECHECK is recorded BEFORE the executor runs, from the
            # live grant the ledger already holds. A transition failure here
            # refuses execution outright — it is never suppressed to obtain
            # a successful-looking response.
            store.advance_execution_state(task_id, PersistentTaskState.PRECHECK, evidence=evidence)

            progress = {"consumed": False, "verified": False}

            def checkpoint(phase: str) -> None:
                # Invoked by the executor at real durable checkpoints. The
                # hard-exit hook is fixture-only and lets the integration kill
                # this backend child after actual grant/journal/file/receipt
                # operations, not after synthetic database fabrication.
                if phase == "consumed":
                    progress["consumed"] = True
                    store.advance_execution_state(
                        task_id, PersistentTaskState.EXECUTING, evidence=evidence
                    )
                elif phase == "verified":
                    progress["verified"] = True
                    store.advance_execution_state(
                        task_id, PersistentTaskState.POSTCHECK, evidence=evidence
                    )
                crash_marker = os.environ.get("AETHER_CODING_FIXTURE_EXECUTOR_CRASH")
                if (
                    crash_marker
                    and os.environ.get("AETHER_ACCEPTANCE_MODE") == "fixture"
                    and os.environ.get("AETHER_CODING_ACCEPTANCE_MODEL")
                    in {"fixed-answer-fixture-v1", "delayed-answer-fixture-v1"}
                ):
                    try:
                        marker = json.loads(Path(crash_marker).read_text(encoding="utf-8"))
                    except (OSError, json.JSONDecodeError):
                        marker = None
                    if (
                        isinstance(marker, dict)
                        and marker.get("phase") == phase
                        and marker.get("resourceId") == step.resources[0].resource_id
                    ):
                        Path(crash_marker).unlink(missing_ok=True)
                        os._exit(87)

            try:
                if step.capability_id == "fs.apply_approved_edit":
                    outcome = composition.executor.apply(request, checkpoint=checkpoint)
                else:
                    # fs.undo_edit: content comes from the vault snapshot,
                    # never the wire.
                    assert receipt_id is not None and snapshot_id is not None
                    outcome = composition.executor.undo(
                        request,
                        snapshot_id=snapshot_id,
                        receipt_id=receipt_id,
                        checkpoint=checkpoint,
                    )
            except EditDenied as exc:
                partial = self._settle_denied(task_id, evidence, progress, plan=plan)
                if partial is not None:
                    return partial
                raise exc
            except (Exception, KeyboardInterrupt):
                partial = self._settle_interrupted(task_id, evidence, progress, plan=plan)
                if partial is not None:
                    return partial
                return {"status": "unavailable", "reason": "execution_interrupted"}
            return self._execution_result(
                task_id, approval_id, outcome, progress, plan=plan, step=step
            )

        return self._guarded(run)

    def _successful_operation_receipts(self, task_id: UUID) -> tuple[ActionReceiptRecord, ...]:
        receipts = self._composition.receipts
        if receipts is None:
            return ()
        return tuple(
            item
            for item in receipts.for_task(str(task_id))
            if item.status == "SUCCEEDED" and item.verified_at is not None
        )

    def _partial_result(
        self, task_id: UUID, receipts: tuple[ActionReceiptRecord, ...]
    ) -> dict[str, object]:
        ordered = sorted(receipts, key=lambda item: (item.created_at, item.receipt_id.hex))
        return {
            "taskId": str(task_id),
            "status": "PARTIALLY_COMPLETED",
            "reasonCode": "coding_operation_failed_after_prior_success",
            "receiptId": str(ordered[-1].receipt_id) if ordered else None,
            "preSha256": None,
            "postSha256": None,
            "snapshotId": None,
            "receipts": [
                {
                    "stepId": item.step_id,
                    "resourceId": item.resource_id,
                    "receiptId": str(item.receipt_id),
                    "preSha256": item.pre_sha256,
                    "postSha256": item.post_sha256,
                    "status": item.status,
                }
                for item in ordered
            ],
        }

    def _settle_denied(
        self,
        task_id: UUID,
        evidence: ExecutionEvidence,
        progress: dict[str, bool],
        *,
        plan: TaskPlan,
    ) -> dict[str, object] | None:
        """Settle a proved denial, preserving earlier per-file successes."""
        store = self._composition.store
        prior = self._successful_operation_receipts(task_id)
        if len(plan.steps) > 1 and prior:
            receipt = prior[-1]
            store.advance_execution_state(
                task_id,
                PersistentTaskState.PARTIALLY_COMPLETED,
                evidence=ExecutionEvidence(
                    approval_id=UUID(receipt.approval_id), receipt_id=receipt.receipt_id
                ),
            )
            self._revoke_unconsumed_plan_grants(plan)
            return self._partial_result(task_id, prior)
        if progress["consumed"]:
            store.advance_execution_state(
                task_id, PersistentTaskState.RECOVERING, evidence=evidence
            )
            store.advance_execution_state(task_id, PersistentTaskState.FAILED, evidence=evidence)
            return None
        store.advance_execution_state(task_id, PersistentTaskState.FAILED, evidence=evidence)
        return None

    def _settle_interrupted(
        self,
        task_id: UUID,
        evidence: ExecutionEvidence,
        progress: dict[str, bool],
        *,
        plan: TaskPlan,
    ) -> dict[str, object] | None:
        """Interruption is uncertain after spend; never replay automatically."""
        store = self._composition.store
        if progress["consumed"]:
            store.advance_execution_state(
                task_id,
                PersistentTaskState.UNVERIFIED,
                evidence=ExecutionEvidence(
                    approval_id=evidence.approval_id, mutation_may_have_happened=True
                ),
            )
            return None
        prior = self._successful_operation_receipts(task_id)
        if len(plan.steps) > 1 and prior:
            receipt = prior[-1]
            store.advance_execution_state(
                task_id,
                PersistentTaskState.PARTIALLY_COMPLETED,
                evidence=ExecutionEvidence(
                    approval_id=UUID(receipt.approval_id), receipt_id=receipt.receipt_id
                ),
            )
            self._revoke_unconsumed_plan_grants(plan)
            return self._partial_result(task_id, prior)
        store.advance_execution_state(task_id, PersistentTaskState.CANCELLED, evidence=evidence)
        return None

    def _revoke_unconsumed_plan_grants(self, plan: TaskPlan) -> None:
        ledger = self._composition.ledger
        if ledger is None:
            return
        for step in plan.steps:
            raw = step.arguments.get("approval_id")
            if isinstance(raw, str):
                approval_id = UUID(raw)
                # Consumption is authoritative: do not classify a spent grant
                # as unused authority or attempt to revoke it during settlement.
                if ledger.list_consumptions(approval_id):
                    continue
                try:
                    ledger.revoke(approval_id, reason_code="SCOPE_INVALIDATED")
                except GrantNotFoundError:
                    # No challenge was issued for this operation yet; there is
                    # no persisted authority to revoke.
                    continue
                except Exception as exc:
                    raise _Refused("coding_grant_revocation_failed") from exc

    def get_planned_preview(self, payload: object) -> dict[str, object]:
        """Recompute the authoritative exact preview for the current plan.

        The trusted host compares this against the preview it displayed
        before signing; any divergence refuses the approval (FI-01).
        """

        def run() -> dict[str, object]:
            if not isinstance(payload, dict) or set(payload) != {"taskId"}:
                raise _Refused("invalid_request")
            task_id = _uuid_field(payload["taskId"])
            store = self._composition.store
            task = store.get_task(task_id)
            if task.plan_hash is None:
                raise _Refused("planned_preview_unavailable")
            plan = store.get_plan(task_id, int(task.plan_revision))
            preview = self._composition.previews.preview_for(
                task_id, plan_revision=int(task.plan_revision), plan_hash=str(task.plan_hash)
            )
            # Native-confirmation verification: the trusted dialog must
            # identify the unambiguous affected path for every preview
            # resource — not merely a basename. Paths are re-resolved
            # through the registry here; an unresolvable resource makes
            # the whole preview unusable for authorization.
            affected_paths: list[dict[str, object]] = []
            for resource in preview.resources:
                try:
                    resolved = self._composition.registry.resource_by_id(resource.resource_id)
                except ResourceRegistryError as exc:
                    raise _Refused("planned_preview_path_unavailable") from exc
                affected_paths.append(
                    {
                        "resourceId": resource.resource_id,
                        "canonicalPath": str(resolved.canonical_path),
                    }
                )
            return {
                "taskId": str(task_id),
                "planRevision": int(task.plan_revision),
                "executionState": str(task.state),
                "executionReceipts": [
                    {
                        "stepId": item.step_id,
                        "resourceId": item.resource_id,
                        "receiptId": str(item.receipt_id),
                        "status": item.status,
                        "preSha256": item.pre_sha256,
                        "postSha256": item.post_sha256,
                    }
                    for item in (
                        self._composition.receipts.for_task(str(task_id))
                        if self._composition.receipts is not None
                        else ()
                    )[:64]
                ],
                "preview": electron_preview_payload(preview),
                "affectedPaths": affected_paths,
                "approvalSteps": [
                    {
                        "stepId": str(step.step_id),
                        "resourceId": step.resources[0].resource_id,
                        "dependencies": [str(item) for item in step.dependencies],
                    }
                    for step in plan.steps
                    if len(step.resources) == 1
                ],
            }

        return self._guarded(run)

    def get_receipt(self, payload: object) -> dict[str, object]:
        def run() -> dict[str, object]:
            if not isinstance(payload, dict) or set(payload) != {"receiptId"}:
                raise _Refused("invalid_request")
            receipt_id = _uuid_field(payload["receiptId"])
            composition = self._composition
            if composition.receipts is None:
                raise _Refused("schema_activation_pending")
            record = composition.receipts.get(receipt_id)
            return {
                "receiptId": str(record.receipt_id),
                "taskId": record.task_id,
                "status": str(record.status),
                "capabilityId": record.capability_id,
                "resourceId": record.resource_id,
                "preSha256": record.pre_sha256,
                "postSha256": record.post_sha256,
                "snapshotId": record.snapshot_id,
                "verifiedAt": record.verified_at.isoformat() if record.verified_at else None,
            }

        return self._guarded(run)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------
    def _guarded(self, run: Callable[[], dict[str, object]]) -> dict[str, object]:
        try:
            return run()
        except _Refused as refused:
            return {"status": "unavailable", "reason": refused.reason}
        except CompositionUnavailable as unavailable:
            return {"status": "unavailable", "reason": unavailable.reason_code}
        except ResourceRegistryError as exc:
            return {"status": "unavailable", "reason": str(exc)}
        except PathSafetyError as exc:
            return {"status": "unavailable", "reason": str(exc)}
        except PlannerError as exc:
            return {"status": "unavailable", "reason": exc.reason_code.lower()}
        except (GrantIssuanceDenied, GrantDeniedError) as exc:
            reason = getattr(exc, "reason_code", None) or "grant_refused"
            return {"status": "unavailable", "reason": str(reason).lower()}
        except GestureRejected as exc:
            return {"status": "unavailable", "reason": exc.reason_code.lower()}
        except EditDenied as exc:
            return {"status": "unavailable", "reason": exc.reason_code}
        except IllegalPersistentTransition:
            return {"status": "unavailable", "reason": "illegal_task_transition"}
        except KeyError:
            return {"status": "unavailable", "reason": "not_found"}
        except Exception:
            return {"status": "unavailable", "reason": "live_unavailable"}

    def _derive_undo(
        self, receipt_id: UUID, requested_resource_id: str
    ) -> tuple[bytes, dict[str, object], dict[str, object]]:
        """Derive an undo plan's bytes and bindings authoritatively (FI-07).

        The only caller input is the receipt identity. The durable receipt
        must record a verified success with a snapshot; the restoration
        bytes come from the protected vault and must hash to the receipt's
        pre-image; the resource must be the receipt's resource; and the
        current file (bounded, revalidating hash) must still be the
        receipt's verified post-image — a conflicting newer change refuses
        the plan outright. The separately approved undo grant then binds
        exactly this receipt, snapshot, resource and restoration.
        """

        composition = self._composition
        if composition.receipts is None or composition.vault is None:
            raise _Refused("schema_activation_pending")
        try:
            record = composition.receipts.get(receipt_id)
        except ReceiptError as exc:
            raise _Refused(exc.reason_code) from exc
        if str(record.status) != "SUCCEEDED" or record.verified_at is None:
            raise _Refused("receipt_not_undoable")
        if not record.snapshot_id or record.pre_sha256 is None or record.post_sha256 is None:
            raise _Refused("receipt_has_no_snapshot")
        if requested_resource_id != record.resource_id:
            raise _Refused("undo_resource_mismatch")
        try:
            restored = composition.vault.get(UUID(record.snapshot_id))
        except VaultError as exc:
            raise _Refused(exc.reason_code) from exc
        if hashlib.sha256(restored).hexdigest() != record.pre_sha256:
            raise _Refused("undo_snapshot_hash_mismatch")
        current_sha256 = self._current_file_sha256(record.resource_id)
        if current_sha256 != record.post_sha256:
            raise _Refused("undo_conflict_newer_change")
        coding_state: dict[str, object] = {}
        try:
            original_task_id = UUID(record.task_id)
            original_task = composition.store.get_task(original_task_id)
            historical_matches = []
            for revision in range(1, int(original_task.plan_revision) + 1):
                historical_plan = composition.store.get_plan(original_task_id, revision)
                for historical_step in historical_plan.steps:
                    if str(historical_step.step_id) == record.step_id:
                        historical_matches.append((historical_plan, historical_step))
            if len(historical_matches) != 1:
                raise _Refused("undo_original_step_ambiguous")
            original_plan, original_step = historical_matches[0]
        except _Refused:
            raise
        except Exception as exc:
            raise _Refused("undo_original_plan_unavailable") from exc
        if (
            original_step.capability_id != "fs.apply_approved_edit"
            or original_step.arguments.get("approval_id") != record.approval_id
            or len(original_step.resources) != 1
            or original_step.resources[0].resource_id != record.resource_id
        ):
            raise _Refused("undo_original_receipt_binding_mismatch")
        if original_plan.steps:
            expected = original_step.expected_state
            if "extension_session_id" in expected:
                required = {
                    "extension_session_id",
                    "workspace_id",
                    "editor_uri",
                    "editor_revision",
                    "buffer_sha256",
                    "disk_sha256",
                }
                if (
                    original_step.capability_id != "fs.apply_approved_edit"
                    or len(original_step.resources) != 1
                    or original_step.resources[0].resource_id != record.resource_id
                    or not required <= set(expected)
                ):
                    raise _Refused("undo_coding_scope_invalid")
                coding_state = {key: expected[key] for key in required}
                # The Undo precondition is the verified post-image, not the
                # original source image committed by the edit proposal.
                coding_state["buffer_sha256"] = record.post_sha256
                coding_state["disk_sha256"] = record.post_sha256
        return (
            restored,
            {
                "resource_id": record.resource_id,
                "receipt_id": str(record.receipt_id),
                "snapshot_id": record.snapshot_id,
                "expected_sha256": current_sha256,
            },
            coding_state,
        )

    def _current_file_sha256(self, resource_id: str) -> str:
        """Bounded, revalidating SHA-256 of a registered file (FI-06/FI-06A).

        The stored resolution is never trusted at face value: the
        resource is re-resolved through the registry (containment +
        reparse-point rejection), the re-resolved identity must match
        the issued one, and the bytes come from the shared
        security-reviewed bounded read (descriptor identity, regular
        file, hard-link and size checks, consistent snapshot).
        """

        registry = self._composition.registry
        stored = registry.resource_by_id(resource_id)
        resolved = registry.resolve(stored.root_id, stored.relative_path)
        if resolved.ref.resource_id != stored.ref.resource_id:
            raise _Refused("resource_identity_mismatch")
        try:
            data = read_bounded_bytes(resolved, max_bytes=_MAX_TARGET_BYTES)
        except BoundedReadError as exc:
            raise _Refused(exc.reason_code) from exc
        return hashlib.sha256(data).hexdigest()

    def _parse_gesture(self, payload: object) -> SignedGesture:
        if not isinstance(payload, dict) or set(payload) != {
            "nonce",
            "binding",
            "assertedAt",
            "userIntent",
            "signature",
        }:
            raise _Refused("invalid_gesture")
        binding_raw = payload["binding"]
        binding_keys = {
            "taskId",
            "planRevision",
            "planHash",
            "previewId",
            "previewDigest",
            "scopeDigest",
        }
        if not isinstance(binding_raw, dict) or set(binding_raw) not in (
            binding_keys,
            binding_keys | {"stepId"},
        ):
            raise _Refused("invalid_gesture")
        try:
            asserted_at = datetime.fromisoformat(str(payload["assertedAt"]))
        except ValueError as exc:
            raise _Refused("invalid_gesture") from exc
        if asserted_at.tzinfo is None:
            raise _Refused("invalid_gesture")
        return SignedGesture(
            nonce=str(payload["nonce"]),
            binding=GestureBinding(
                task_id=_uuid_field(binding_raw["taskId"], "invalid_gesture"),
                plan_revision=int(binding_raw["planRevision"]),
                plan_hash=str(binding_raw["planHash"]),
                preview_id=_uuid_field(binding_raw["previewId"], "invalid_gesture"),
                preview_digest=str(binding_raw["previewDigest"]),
                scope_digest=str(binding_raw["scopeDigest"]),
                step_id=(
                    _uuid_field(binding_raw["stepId"], "invalid_gesture")
                    if "stepId" in binding_raw
                    else None
                ),
            ),
            asserted_at=asserted_at,
            user_intent=str(payload["userIntent"]),
            signature=str(payload["signature"]),
        )

    @staticmethod
    def _binding_payload(binding: GestureBinding) -> dict[str, object]:
        return {
            "taskId": str(binding.task_id),
            "planRevision": binding.plan_revision,
            "planHash": binding.plan_hash,
            "previewId": str(binding.preview_id),
            "previewDigest": binding.preview_digest,
            "scopeDigest": binding.scope_digest,
            **({"stepId": str(binding.step_id)} if binding.step_id is not None else {}),
        }

    def _edit_request(
        self, task: StoredTask, plan: TaskPlan, step: PlanStep, *, proposed_content: bytes
    ) -> EditRequest:
        return EditRequest(
            task_id=task.task_id,
            step_id=step.step_id,
            approval_id=UUID(str(step.arguments["approval_id"])),
            plan_revision=plan.revision,
            plan_hash=plan.plan_hash,
            resource_id=step.resources[0].resource_id,
            expected_sha256=str(step.arguments["expected_sha256"]),
            proposed_content=proposed_content,
            expected_effect_sha256=str(step.expected_effect.get("approved_effect_digest")),
        )

    def _execution_result(
        self,
        task_id: UUID,
        approval_id: UUID,
        outcome: EditOutcome,
        progress: dict[str, bool],
        *,
        plan: TaskPlan,
        step: PlanStep,
    ) -> dict[str, object]:
        """Persist one per-resource result and a truthful task terminal state."""
        store = self._composition.store
        evidence = ExecutionEvidence(approval_id=approval_id)
        if outcome.status == "SUCCEEDED":
            if not progress["verified"]:
                return {"status": "unavailable", "reason": "execution_checkpoint_missing"}
            receipt_id = outcome.receipt.receipt_id if outcome.receipt else None
            succeeded_ids = {item.step_id for item in self._successful_operation_receipts(task_id)}
            plan_complete = all(str(item.step_id) in succeeded_ids for item in plan.steps)
            if len(plan.steps) == 1 or plan_complete:
                store.advance_execution_state(
                    task_id,
                    PersistentTaskState.COMPLETED,
                    evidence=ExecutionEvidence(approval_id=approval_id, receipt_id=receipt_id),
                )
            return {
                "taskId": str(task_id),
                "status": "SUCCEEDED",
                "reasonCode": None,
                "receiptId": str(receipt_id) if receipt_id else None,
                "preSha256": outcome.pre_sha256,
                "postSha256": outcome.post_sha256,
                "snapshotId": outcome.snapshot_id,
            }
        if outcome.status in ("UNVERIFIED", "PARTIAL"):
            store.advance_execution_state(
                task_id,
                PersistentTaskState.UNVERIFIED,
                evidence=ExecutionEvidence(
                    approval_id=approval_id, mutation_may_have_happened=True
                ),
            )
        elif outcome.status == "FAILED":
            prior = tuple(
                item
                for item in self._successful_operation_receipts(task_id)
                if item.step_id != str(step.step_id)
            )
            if len(plan.steps) > 1 and prior:
                receipt = prior[-1]
                if receipt.approval_id is None:
                    raise _Refused("partial_receipt_scope_missing")
                store.advance_execution_state(
                    task_id,
                    PersistentTaskState.PARTIALLY_COMPLETED,
                    evidence=ExecutionEvidence(
                        approval_id=UUID(receipt.approval_id), receipt_id=receipt.receipt_id
                    ),
                )
                self._revoke_unconsumed_plan_grants(plan)
                return self._partial_result(task_id, prior)
            if progress["consumed"] and not progress["verified"]:
                store.advance_execution_state(
                    task_id, PersistentTaskState.RECOVERING, evidence=evidence
                )
            store.advance_execution_state(task_id, PersistentTaskState.FAILED, evidence=evidence)
        return {
            "taskId": str(task_id),
            "status": outcome.status,
            "reasonCode": outcome.reason_code,
            "receiptId": str(outcome.receipt.receipt_id) if outcome.receipt else None,
            "preSha256": outcome.pre_sha256,
            "postSha256": outcome.post_sha256,
            "snapshotId": outcome.snapshot_id,
        }

    @staticmethod
    def _outcome_payload(outcome: CapabilityOutcome) -> dict[str, object]:
        # Bounded, JSON-safe projection of a capability result: scalar fields
        # only, lists flattened to scalars, text truncated to the wire bound.
        result = outcome.result
        payload: dict[str, object] = {"succeeded": bool(outcome.succeeded)}
        if result is not None and is_dataclass(result):
            # Slots dataclasses have no __dict__; project their declared
            # fields (FI-02B — search/read outcomes must actually cross).
            fields = {field.name: getattr(result, field.name) for field in fields_of(result)}
        elif result is not None and hasattr(result, "__dict__"):
            fields = vars(result)
        else:
            fields = {}
        safe: dict[str, object] = {}
        for key, value in fields.items():
            if isinstance(value, bool) or value is None or isinstance(value, (int, float)):
                safe[key] = value
            elif isinstance(value, str):
                safe[key] = value[:_MAX_READ_WIRE_BYTES]
            elif isinstance(value, (list, tuple)):
                flattened: list[object] = []
                for item in value[:50]:
                    if isinstance(item, (str, int, float, bool)):
                        flattened.append(item)
                    elif isinstance(item, dict) and (
                        isinstance(item.get("relative_path"), str)
                        and isinstance(item.get("line_number"), int)
                        and isinstance(item.get("line_text"), str)
                    ):
                        # FI-02B: search matches cross as bounded
                        # "path:line: text" strings — scalars only, no
                        # structured objects and no extra file access.
                        flattened.append(
                            f"{item['relative_path']}:{item['line_number']}: "
                            f"{str(item['line_text'])[:256]}"
                        )
                    elif (
                        isinstance(getattr(item, "relative_path", None), str)
                        and isinstance(getattr(item, "line_number", None), int)
                        and isinstance(getattr(item, "line_text", None), str)
                    ):
                        flattened.append(
                            f"{item.relative_path}:{item.line_number}: {item.line_text[:256]}"
                        )
                safe[key] = flattened
        if safe:
            payload["data"] = safe
        return payload


__all__ = ["LiveBridge"]
