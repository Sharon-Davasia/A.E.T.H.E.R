"""Partial promotion from a genuinely multi-step approved revision.

WP03 Checkpoint 13. Found by the desktop integration suite, not by review.

``_is_complete_approved_revision`` justifies ``PARTIALLY_COMPLETED``: "the
approved revision, in full, but not the whole task". It was unreachable. Its
first guard required

    if len(successful) != len(steps) or not successful:
        return False

which demands that *every* step of the revision be proven, while the only
caller reaches it when fewer steps than the plan were proven. Both cannot
hold, so partial promotion could never happen.

The consequence was not a crash. A two-step approved plan whose first step was
applied, verified and receipted across a restart stayed ``PAUSED`` forever and
reported ``recovery_task_unresolved``. Silent non-progress is the worst failure
mode for recovery: the evidence is sound, so nothing ever reports an error.

These tests drive the real predicate over the real plan type, using the real
planner to build the plan so the fixture cannot drift from the product. The
false cases are the ones that keep the fix from becoming a licence to settle
anything with a receipt attached.
"""

from __future__ import annotations

import base64
import hashlib
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from stage4_support import NOW, activation_state, stage4_store

from aether.coding.contracts import CodingPatchProposal, FilePatch
from aether.coding.patch import build_coding_plan
from aether.core.composition import ActivationScope, TrustedComposition
from aether.core.edits.receipts import ActionReceiptRecord
from aether.core.planning.exact_diff import render_exact_diff
from aether.core.resources.path_safety import VolumeInfo, VolumeKind
from aether.core.resources.registry import ResourceRegistry

GESTURE_KEY = b"k" * 32
FIRST_BEFORE = b"def rate():\n    return 1\n"
FIRST_AFTER = b"def rate():\n    return 2\n"
SECOND_BEFORE = b"from src.rate import rate\n\ndef test_rate():\n    assert rate() == 1\n"
SECOND_AFTER = b"from src.rate import rate\n\ndef test_rate():\n    assert rate() == 2\n"


class _FixedVolume:
    def inspect(self, path: Path) -> VolumeInfo:
        return VolumeInfo("coding-test-volume", VolumeKind.FIXED)


def _patch(resource_id: str, before: bytes, after: bytes, name: str) -> FilePatch:
    rendered = render_exact_diff(pre_image=before, post_image=after, display_name=name)
    return FilePatch(
        resource_id=resource_id,
        display_name=name,
        pre_sha256=hashlib.sha256(before).hexdigest(),
        post_sha256=hashlib.sha256(after).hexdigest(),
        pre_bytes=len(before),
        post_bytes=len(after),
        document_version=7,
        buffer_sha256=hashlib.sha256(before).hexdigest(),
        disk_sha256=hashlib.sha256(before).hexdigest(),
        dirty=False,
        encoding="utf-8",
        line_ending="lf",
        final_newline=after.endswith(b"\n"),
        post_image_base64=base64.b64encode(after).decode("ascii"),
        unified_diff=rendered.unified_diff,
        diff_sha256=rendered.diff_sha256,
        effect_sha256=rendered.effect_sha256,
    )


def _two_step_plan(project: Path):
    """Build a real two-step plan whose second step depends on the first."""

    registry = ResourceRegistry(volume_inspector=_FixedVolume(), windows_semantics=False)
    registry.register_root(
        "fixture",
        project,
        allowed_capabilities=frozenset({"fs.read_file", "fs.apply_approved_edit"}),
    )
    root_id = registry.root_by_alias("fixture").root_id
    first_ref = registry.resolve(root_id, "src/rate.py").ref.resource_id
    second_ref = registry.resolve(root_id, "tests/test_rate.py").ref.resource_id
    return build_coding_plan(
        proposal=CodingPatchProposal(
            proposal_id=uuid4(),
            task_id=uuid4(),
            plan_revision=1,
            session_id="e" * 32,
            workspace_id="workspace:partial-promotion",
            files=(
                _patch(first_ref, FIRST_BEFORE, FIRST_AFTER, "rate.py"),
                _patch(second_ref, SECOND_BEFORE, SECOND_AFTER, "test_rate.py"),
            ),
            dependencies=(
                {"resource_id": second_ref, "depends_on_resource_ids": (first_ref,)},
            ),
            created_at=datetime.now(UTC),
        ),
        registry=registry,
    )


@pytest.fixture
def planned(tmp_path: Path):
    (tmp_path / "project" / "src").mkdir(parents=True)
    (tmp_path / "project" / "tests").mkdir()
    (tmp_path / "project" / "src" / "rate.py").write_bytes(FIRST_BEFORE)
    (tmp_path / "project" / "tests" / "test_rate.py").write_bytes(SECOND_BEFORE)
    plan = _two_step_plan(tmp_path / "project")
    assert len(plan.plan.steps) == 2, "the fixture must produce a two-step plan"
    return plan


@pytest.fixture
def composition(tmp_path: Path, monkeypatch):
    activation_state(monkeypatch, activated=True)
    store = stage4_store(tmp_path, monkeypatch)
    instance = TrustedComposition.build(
        store=store,
        gesture_key=GESTURE_KEY,
        clock=lambda: NOW,
        activation_scope=ActivationScope(project_root=tmp_path / "project"),
    )
    try:
        yield instance
    finally:
        instance.close()
        store.close()


def _receipt(step_id: UUID, task_id: UUID, *, revision: int = 1, index: int = 0) -> ActionReceiptRecord:
    """A receipt shaped like the executor's, for the pure predicate only.

    Nothing here is persisted or verified; ``_is_complete_approved_revision``
    reasons over the *shape* of the evidence the caller already gathered.
    """

    return SimpleNamespace(  # type: ignore[return-value]
        receipt_id=uuid4(),
        step_id=str(step_id),
        task_id=str(task_id),
        status="SUCCEEDED",
        approval_id=str(uuid4()),
        detail={"plan_revision": revision},
        created_at=NOW,
    )


def _task(task_id: UUID, revision: int = 1) -> SimpleNamespace:
    return SimpleNamespace(task_id=str(task_id), plan_revision=revision)


def test_one_proven_step_out_of_two_is_a_complete_revision(
    planned, composition: TrustedComposition
) -> None:
    """The exact case the old guard forbade. This is the regression."""

    plan = planned.plan
    first, second = plan.steps
    proven = [_receipt(first.step_id, plan.task_id)]

    assert composition._is_complete_approved_revision(
        _task(plan.task_id), plan.steps, proven
    ), (
        "a partly executed two-step revision must still be promotable to "
        "PARTIALLY_COMPLETED; requiring every step proof makes the predicate "
        "unsatisfiable and strands the task in PAUSED forever"
    )
    assert second.step_id is not None  # the second step really exists and is unproven


def test_all_steps_proven_is_not_this_predicate_s_job(
    planned, composition: TrustedComposition
) -> None:
    """The fully-proven case is `COMPLETED`, handled before this call.

    It must not be *wrong*, merely unused - but asserting it keeps the
    predicate's contract explicit for anyone who moves the call site.
    """

    plan = planned.plan
    proven = [_receipt(step.step_id, plan.task_id) for step in plan.steps]
    assert composition._is_complete_approved_revision(_task(plan.task_id), plan.steps, proven)


def test_a_receipt_for_another_revision_is_refused(
    planned, composition: TrustedComposition
) -> None:
    plan = planned.plan
    first = plan.steps[0]
    proven = [_receipt(first.step_id, plan.task_id, revision=2)]

    assert not composition._is_complete_approved_revision(
        _task(plan.task_id), plan.steps, proven
    ), "a receipt belonging to another plan revision must not settle this one"


def test_a_receipt_for_an_unknown_step_is_refused(
    planned, composition: TrustedComposition
) -> None:
    plan = planned.plan
    proven = [_receipt(uuid4(), plan.task_id)]

    assert not composition._is_complete_approved_revision(
        _task(plan.task_id), plan.steps, proven
    ), "a receipt whose step is not in this revision is not evidence for it"


def test_no_evidence_is_never_a_complete_revision(
    planned, composition: TrustedComposition
) -> None:
    plan = planned.plan
    assert not composition._is_complete_approved_revision(
        _task(plan.task_id), plan.steps, []
    ), "an empty evidence list must never justify PARTIALLY_COMPLETED"


def test_duplicate_receipt_ids_are_refused(
    planned, composition: TrustedComposition
) -> None:
    """Two references to one receipt is not two proven steps."""

    plan = planned.plan
    receipt = _receipt(plan.steps[0].step_id, plan.task_id)
    proven = [receipt, _receipt(plan.steps[1].step_id, plan.task_id)]
    proven[0] = proven[1]
    proven[0].receipt_id = proven[1].receipt_id

    assert not composition._is_complete_approved_revision(
        _task(plan.task_id), plan.steps, proven
    ), "duplicated receipt identity must not count as two proofs"
