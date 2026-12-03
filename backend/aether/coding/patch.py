"""Exact coding patch proposal validation and immutable multi-file planning.

The model (or a deterministic fixture) proposes a set of exact file changes.
This module independently re-derives every security-relevant fact from the
*current* registered bytes — never from the proposal's own claims — and builds
one immutable :class:`~aether.core.persistence.models.TaskPlan` whose steps are
individually resource-bound. The proposal's digests are checked against the
canonical ``aether-diff-v2`` rendering so what the user reviews is what the
grant binds.

The plan is a *plan*, not permission. Approval still requires the trusted
Electron gesture and the persisted ledger; this module cannot issue either.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid4, uuid5

from pydantic import ValidationError

from aether.coding.contracts import (
    SUPPORTED_ENCODINGS,
    SUPPORTED_LINE_ENDINGS,
    CodingPatchProposal,
    FilePatch,
)
from aether.core.approval_review import PreviewDiff, PreviewNarrative
from aether.core.contracts.policy import RiskTier
from aether.core.persistence.models import PlanStep, TaskPlan, TaskPlanResource
from aether.core.planning.edit_binding import ApprovedEdit
from aether.core.planning.exact_diff import DiffError, render_exact_diff
from aether.core.resources.bounded_read import BoundedReadError, read_bounded_bytes
from aether.core.resources.registry import ResourceRegistry, ResourceRegistryError

_PLAN_NAMESPACE = UUID("7a2c9d41-6b1e-4f3a-9c55-1d2e3f4a5b6c")
MAX_FILES = 16  # PreviewNarrative/ExactPreview bound; refusing more is fail-closed.


class PatchError(Exception):
    """The proposal cannot become an exact plan; ``reason_code`` is authoritative."""

    def __init__(self, reason_code: str, message: str) -> None:
        self.reason_code = reason_code
        super().__init__(f"{reason_code}: {message}")


@dataclass(frozen=True, slots=True)
class PlannedCodingPlan:
    """The immutable plan plus its display narrative and proposal identity."""

    plan: TaskPlan
    plan_hash: str
    narrative: PreviewNarrative
    proposal_id: UUID
    approval_id: UUID
    step_ids: tuple[UUID, ...]


def parse_proposal(raw: object) -> CodingPatchProposal:
    """Validate the wire shape of a coding proposal, fail-closed."""

    try:
        return CodingPatchProposal.model_validate(raw)
    except ValidationError as exc:
        raise PatchError("proposal_invalid", "the coding proposal violates its schema") from exc


def validate_file_patch(
    patch: FilePatch,
    *,
    registry: ResourceRegistry,
) -> ApprovedEdit:
    """Independently re-derive one file change from current registered bytes."""

    if patch.encoding.value not in SUPPORTED_ENCODINGS:
        raise PatchError("unsupported_encoding", "the proposed encoding is not supported")
    if patch.line_ending.value not in SUPPORTED_LINE_ENDINGS:
        raise PatchError("unsupported_line_ending", "the proposed line ending is not supported")
    if len(patch.display_name) > 256 or "/" in patch.display_name or "\\" in patch.display_name:
        raise PatchError("display_name_invalid", "the display name must be a single path component")
    try:
        post_image = patch.post_image
    except ValueError as exc:
        raise PatchError("proposal_invalid", "the post-image is not valid base64") from exc
    if len(post_image) != patch.post_bytes:
        raise PatchError("post_image_size_mismatch", "the post-image size does not match its claim")
    if hashlib.sha256(post_image).hexdigest() != patch.post_sha256:
        raise PatchError(
            "post_image_hash_mismatch", "the post-image does not hash to the claimed digest"
        )
    if patch.dirty:
        raise PatchError(
            "dirty_buffer_mutation_unsupported",
            "dirty editor buffers are inspectable but cannot be replaced in this release",
        )
    try:
        registered = registry.resource_by_id(patch.resource_id)
        authorized = registry.authorize_ref(registered.ref, "fs.apply_approved_edit")
        pre_image = read_bounded_bytes(authorized)
    except (ResourceRegistryError, BoundedReadError) as exc:
        reason = getattr(exc, "reason_code", "resource_unavailable")
        raise PatchError(str(reason), "the pre-image could not be read from the registry") from exc
    if len(pre_image) != patch.pre_bytes:
        raise PatchError(
            "pre_image_size_mismatch", "the current file size does not match the claim"
        )
    current_disk_sha256 = hashlib.sha256(pre_image).hexdigest()
    if current_disk_sha256 != patch.pre_sha256:
        raise PatchError(
            "pre_image_hash_mismatch",
            "the file changed since the proposal was made; a fresh preview is required",
        )
    if patch.disk_sha256 is not None and patch.disk_sha256 != current_disk_sha256:
        raise PatchError(
            "disk_identity_hash_mismatch",
            "the disk observation differs from the current registered resource",
        )
    _validate_encoding(post_image, patch)
    try:
        rendered = render_exact_diff(
            pre_image=pre_image, post_image=post_image, display_name=patch.display_name
        )
    except DiffError as exc:
        raise PatchError(exc.reason_code, "the change cannot be previewed exactly") from exc
    if rendered.diff_sha256 != patch.diff_sha256:
        raise PatchError(
            "diff_hash_mismatch", "the proposed diff is not the canonical rendering of these bytes"
        )
    if rendered.effect_sha256 != patch.effect_sha256:
        raise PatchError(
            "effect_hash_mismatch", "the proposed effect digest does not match the exact change"
        )
    return ApprovedEdit.from_rendered(resource_id=patch.resource_id, rendered=rendered)


def _validate_encoding(post_image: bytes, patch: FilePatch) -> None:
    encoding = patch.encoding.value
    if encoding == "utf-8":
        try:
            post_image.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise PatchError("unsupported_encoding", "the post-image is not valid UTF-8") from exc
    elif encoding == "utf-8-bom":
        if not post_image.startswith(b"\xef\xbb\xbf"):
            raise PatchError("unsupported_encoding", "a utf-8-bom image must start with a BOM")
        try:
            post_image.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise PatchError("unsupported_encoding", "the post-image is not valid UTF-8") from exc
    elif encoding in {"utf-16le", "utf-16be"}:
        try:
            post_image.decode(encoding)
        except UnicodeDecodeError as exc:
            raise PatchError("unsupported_encoding", "the post-image is not valid UTF-16") from exc
        if len(post_image) % 2 != 0:
            raise PatchError("unsupported_encoding", "a UTF-16 image must have even length")
    crlf = post_image.count(b"\r\n")
    lf = post_image.count(b"\n") - crlf
    cr = post_image.count(b"\r") - crlf
    if cr:
        raise PatchError(
            "unsupported_line_ending", "a lone carriage return cannot be preserved exactly"
        )
    if patch.line_ending.value == "lf" and crlf:
        raise PatchError(
            "line_ending_mismatch", "the image contains CRLF but the proposal declares LF"
        )
    if patch.line_ending.value == "crlf" and lf:
        raise PatchError(
            "line_ending_mismatch", "the image contains LF but the proposal declares CRLF"
        )
    ends_with_newline = post_image.endswith(b"\n")
    if patch.final_newline != ends_with_newline:
        raise PatchError(
            "final_newline_mismatch", "the end-of-file newline state does not match the proposal"
        )


def build_coding_plan(
    *,
    proposal: CodingPatchProposal,
    registry: ResourceRegistry,
    clock: Callable[[], datetime] | None = None,
    summary: str = "Apply reviewed coding changes",
    approval_id: UUID | None = None,
) -> PlannedCodingPlan:
    """Validate a proposal and build one immutable multi-file plan revision.

    Each file becomes one ``fs.apply_approved_edit`` step bound to its own
    registry-issued resource and exact pre/post images. Dependencies come from
    the proposal's declared ordering; the plan refuses a dependency cycle via
    the persistent plan validator.
    """

    now = clock or (lambda: datetime.now(UTC))
    if len(proposal.files) > MAX_FILES:
        raise PatchError("too_many_files", f"a coding plan may change at most {MAX_FILES} files")
    resource_ids = [item.resource_id for item in proposal.files]
    if len(resource_ids) != len(set(resource_ids)):
        raise PatchError("duplicate_resource", "two file patches name the same resource")
    dependency_ids = [item.resource_id for item in proposal.dependencies]
    if len(dependency_ids) != len(set(dependency_ids)):
        raise PatchError("duplicate_dependency", "a resource has more than one dependency record")
    for dependency in proposal.dependencies:
        if dependency.resource_id not in resource_ids:
            raise PatchError(
                "unknown_dependency", "a dependency record names a resource outside the plan"
            )
        if len(dependency.depends_on_resource_ids) != len(set(dependency.depends_on_resource_ids)):
            raise PatchError(
                "duplicate_dependency", "a dependency list contains duplicate resources"
            )
        if dependency.resource_id in dependency.depends_on_resource_ids:
            raise PatchError("dependency_cycle", "a file cannot depend on itself")
    bindings: list[tuple[FilePatch, ApprovedEdit]] = []
    physical_resources: set[tuple[str, int, int]] = set()
    canonical_resources: set[str] = set()
    for patch in proposal.files:
        resolved = registry.resource_by_id(patch.resource_id)
        physical = (resolved.volume_id, resolved.device_id, resolved.file_id)
        if physical in physical_resources or resolved.ref.resource_id in canonical_resources:
            raise PatchError(
                "duplicate_resource_alias",
                "multiple proposal entries resolve to one physical resource",
            )
        physical_resources.add(physical)
        canonical_resources.add(resolved.ref.resource_id)
        bindings.append((patch, validate_file_patch(patch, registry=registry)))
    dependency_map = {
        item.resource_id: item.depends_on_resource_ids for item in proposal.dependencies
    }
    pending = list(bindings)
    ordered: list[tuple[FilePatch, ApprovedEdit]] = []
    completed_resources: set[str] = set()
    while pending:
        ready_index = next(
            (
                index
                for index, (candidate, _binding) in enumerate(pending)
                if set(dependency_map.get(candidate.resource_id, ())) <= completed_resources
            ),
            None,
        )
        if ready_index is None:
            raise PatchError("dependency_cycle", "the file dependency graph is cyclic")
        ready = pending.pop(ready_index)
        ordered.append(ready)
        completed_resources.add(ready[0].resource_id)
    bindings = ordered
    approval = approval_id or uuid4()
    step_ids: list[UUID] = []
    approval_ids: list[UUID] = []
    steps: list[PlanStep] = []
    dependencies_by_index: dict[int, tuple[UUID, ...]] = {}
    step_id_by_resource: dict[str, UUID] = {}
    for patch, _binding in bindings:
        step_id = uuid5(
            _PLAN_NAMESPACE,
            f"{proposal.task_id}:{proposal.plan_revision}:{patch.resource_id}",
        )
        step_ids.append(step_id)
        step_id_by_resource[patch.resource_id] = step_id
        operation_approval = (
            approval
            if len(bindings) == 1
            else uuid5(
                _PLAN_NAMESPACE,
                f"{proposal.task_id}:{proposal.plan_revision}:{patch.resource_id}:approval",
            )
        )
        approval_ids.append(operation_approval)
    for index, (patch, _binding) in enumerate(bindings):
        declared = next(
            (item for item in proposal.dependencies if item.resource_id == patch.resource_id), None
        )
        if declared is None:
            dependencies_by_index[index] = ()
            continue
        resolved_steps: list[UUID] = []
        for dependency_resource_id in declared.depends_on_resource_ids:
            target = step_id_by_resource.get(dependency_resource_id)
            if target is None:
                raise PatchError(
                    "unknown_dependency", "a declared dependency does not name a file in this plan"
                )
            resolved_steps.append(target)
        dependencies_by_index[index] = tuple(dict.fromkeys(resolved_steps))
    for index, (patch, binding) in enumerate(bindings):
        step_id = step_ids[index]
        operation_approval = approval_ids[index]
        resolved_resource = registry.resource_by_id(patch.resource_id)
        resource = TaskPlanResource(
            resource_id=resolved_resource.ref.resource_id,
            expected_version=resolved_resource.version_token,
            display_name=patch.display_name,
        )
        arguments: dict[str, object] = {
            "resource_id": patch.resource_id,
            "step_id": str(step_id),
            "approval_id": str(operation_approval),
            "expected_sha256": patch.pre_sha256,
        }
        expected_effect: dict[str, object] = {
            "effect": "file_replaced",
            "resource": patch.display_name,
            "expected_sha256": patch.pre_sha256,
        }
        expected_effect.update(binding.to_step_arguments())
        step = PlanStep(
            step_id=step_id,
            dependencies=dependencies_by_index[index],
            capability_id="fs.apply_approved_edit",
            arguments=arguments,
            resources=(resource,),
            resource_locks=(f"file:{resolved_resource.volume_id}:{resolved_resource.file_id}",),
            expected_state={
                "resource_id": resource.resource_id,
                "expected_version": resource.expected_version,
                "editor_revision": patch.document_version,
                "buffer_sha256": patch.buffer_sha256,
                "disk_sha256": patch.disk_sha256 or patch.pre_sha256,
                "extension_session_id": proposal.session_id,
                "workspace_id": proposal.workspace_id,
                "editor_uri": patch.editor_uri or proposal.active_editor_uri,
                "dirty": patch.dirty,
            },
            expected_effect=expected_effect,
            risk_tier=RiskTier.MODIFY,
            timeout_seconds=60,
            idempotency_key=uuid5(
                _PLAN_NAMESPACE,
                f"{proposal.task_id}:{proposal.plan_revision}:{step_id}:idempotency",
            ),
            postconditions=(
                {
                    "verify": "bytes_reread_from_disk",
                    "check": "sha256_matches_approved",
                },
            ),
            recovery_class="SNAPSHOT_RESTORABLE",
        )
        steps.append(step)
    plan = TaskPlan(
        task_id=proposal.task_id,
        revision=proposal.plan_revision,
        summary=summary[:512],
        steps=tuple(steps),
        created_at=now(),
    )
    plan_hash = plan.plan_hash
    narrative = PreviewNarrative(
        action_intent=f"Apply {len(steps)} reviewed coding change(s)",
        explanation=(
            "Every file change below is exact and hash-bound. The pre-image is "
            "captured before mutation, and the result is verified against the "
            "approved bytes. Native diff display is not authorization."
        ),
        preconditions=(
            "Each affected file still has the exact content that was previewed.",
            "The connected extension session is authorized for the open editor buffers.",
        ),
        external_effects=("Files on disk and open editor buffers are modified.",),
        risks=(
            "A dirty editor buffer is never overwritten silently; such a change is refused.",
            "Test execution is a separate approval and may be unavailable.",
        ),
        verification_strategy=(
            "Each file is re-read after the approved edit and its SHA-256 must match "
            "the approved post-image.",
        ),
        proposed_effect=",".join(patch.display_name for patch, _ in bindings),
        full_diff=tuple(
            PreviewDiff(resource_id=patch.resource_id, unified_diff=binding.unified_diff)
            for patch, binding in bindings
        ),
    )
    return PlannedCodingPlan(
        plan=plan,
        plan_hash=plan_hash,
        narrative=narrative,
        proposal_id=proposal.proposal_id,
        approval_id=approval_ids[0],
        step_ids=tuple(step_ids),
    )


def proposal_from_bytes(raw: bytes) -> CodingPatchProposal:
    """Parse a JSON proposal from bytes (used by the transport bridge)."""

    import json

    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PatchError("proposal_invalid", "the proposal is not valid UTF-8 JSON") from exc
    return parse_proposal(payload)


__all__ = [
    "MAX_FILES",
    "PatchError",
    "PlannedCodingPlan",
    "build_coding_plan",
    "parse_proposal",
    "proposal_from_bytes",
    "validate_file_patch",
]
