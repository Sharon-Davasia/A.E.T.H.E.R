from __future__ import annotations

import base64
import hashlib
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import ValidationError

from aether.coding.contracts import CodingPatchProposal, FilePatch, WorkspaceContextEvidence
from aether.coding.patch import PatchError, build_coding_plan, validate_file_patch
from aether.coding.workspace import (
    EvidenceError,
    is_protected_relative,
    validate_workspace_evidence,
)
from aether.core.planning.exact_diff import render_exact_diff
from aether.core.resources.path_safety import VolumeInfo, VolumeKind
from aether.core.resources.registry import ResourceRegistry


class FixedVolume:
    def inspect(self, path: Path) -> VolumeInfo:
        return VolumeInfo("coding-test-volume", VolumeKind.FIXED)


def registry_for(root: Path, capabilities: frozenset[str]) -> ResourceRegistry:
    registry = ResourceRegistry(volume_inspector=FixedVolume(), windows_semantics=False)
    registry.register_root("fixture", root, allowed_capabilities=capabilities)
    return registry


def make_patch(resource_id: str, before: bytes, after: bytes, *, dirty: bool = False) -> FilePatch:
    rendered = render_exact_diff(pre_image=before, post_image=after, display_name="sample.py")
    return FilePatch(
        resource_id=resource_id,
        display_name="sample.py",
        pre_sha256=hashlib.sha256(before).hexdigest(),
        post_sha256=hashlib.sha256(after).hexdigest(),
        pre_bytes=len(before),
        post_bytes=len(after),
        document_version=7,
        buffer_sha256=hashlib.sha256(before).hexdigest(),
        disk_sha256=hashlib.sha256(before).hexdigest(),
        dirty=dirty,
        encoding="utf-8",
        line_ending="lf",
        final_newline=after.endswith(b"\n"),
        post_image_base64=base64.b64encode(after).decode("ascii"),
        unified_diff=rendered.unified_diff,
        diff_sha256=rendered.diff_sha256,
        effect_sha256=rendered.effect_sha256,
    )


def test_plan_binds_exact_diff_resource_identity_and_editor_observation(tmp_path: Path) -> None:
    root = tmp_path / "workspace"
    root.mkdir()
    target = root / "sample.py"
    before = b"def answer():\n    return 41\n"
    after = b"def answer():\n    return 42\n"
    target.write_bytes(before)
    registry = registry_for(root, frozenset({"fs.read_file", "fs.apply_approved_edit"}))
    resource = registry.resolve(registry.root_by_alias("fixture").root_id, "sample.py")
    proposal = CodingPatchProposal(
        proposal_id=uuid4(),
        task_id=uuid4(),
        plan_revision=1,
        session_id="a" * 32,
        workspace_id="workspace:test",
        files=(make_patch(resource.ref.resource_id, before, after),),
        created_at=datetime.now(UTC),
    )
    plan = build_coding_plan(proposal=proposal, registry=registry)
    assert len(plan.plan.steps) == 1
    assert (
        plan.plan.steps[0].expected_effect["approved_result_digest"]
        == hashlib.sha256(after).hexdigest()
    )
    assert plan.plan.steps[0].expected_state["editor_revision"] == 7
    assert plan.plan.steps[0].expected_state["extension_session_id"] == "a" * 32
    assert plan.narrative.full_diff[0].unified_diff.endswith(
        "aether-diff-v2 eof: original=newline replacement=newline"
    )
    assert target.read_bytes() == before  # planning and display are non-effectful


def test_two_file_fixture_plan_topologically_orders_each_resource_step(tmp_path: Path) -> None:
    root = tmp_path / "workspace"
    (root / "src").mkdir(parents=True)
    (root / "tests").mkdir()
    source = root / "src" / "rate.py"
    test_file = root / "tests" / "test_rate.py"
    source_before = b"def rate():\\n    return 1\\n"
    source_after = b"def rate():\\n    return 2\\n"
    test_before = b"from src.rate import rate\\n\\ndef test_rate():\\n    assert rate() == 1\\n"
    test_after = b"from src.rate import rate\\n\\ndef test_rate():\\n    assert rate() == 2\\n"
    source.write_bytes(source_before)
    test_file.write_bytes(test_before)
    registry = registry_for(
        root, frozenset({"fs.read_file", "fs.apply_approved_edit", "fs.undo_edit"})
    )
    root_id = registry.root_by_alias("fixture").root_id
    source_ref = registry.resolve(root_id, "src/rate.py").ref.resource_id
    test_ref = registry.resolve(root_id, "tests/test_rate.py").ref.resource_id
    proposal = CodingPatchProposal(
        proposal_id=uuid4(),
        task_id=uuid4(),
        plan_revision=1,
        session_id="d" * 32,
        workspace_id="workspace:fixture",
        # Intentionally reverse dependency order; planner must order source first.
        files=(
            make_patch(test_ref, test_before, test_after),
            make_patch(source_ref, source_before, source_after),
        ),
        dependencies=({"resource_id": test_ref, "depends_on_resource_ids": (source_ref,)},),
        created_at=datetime.now(UTC),
    )
    planned = build_coding_plan(proposal=proposal, registry=registry)
    assert [step.resources[0].resource_id for step in planned.plan.steps] == [source_ref, test_ref]
    assert all(len(step.resources) == 1 for step in planned.plan.steps)
    assert len(planned.narrative.full_diff) == 2
    assert source.read_bytes() == source_before and test_file.read_bytes() == test_before


def test_dirty_buffer_preconditions_and_hash_substitution_fail_closed(tmp_path: Path) -> None:
    root = tmp_path / "workspace"
    root.mkdir()
    target = root / "sample.py"
    before = b"x = 1\n"
    target.write_bytes(before)
    registry = registry_for(root, frozenset({"fs.read_file", "fs.apply_approved_edit"}))
    resource = registry.resolve(registry.root_by_alias("fixture").root_id, "sample.py")
    with pytest.raises(PatchError, match="dirty_buffer_mutation_unsupported"):
        validate_file_patch(
            make_patch(resource.ref.resource_id, before, b"x = 2\n", dirty=True), registry=registry
        )
    stale = make_patch(resource.ref.resource_id, before, b"x = 2\n")
    target.write_bytes(b"x = 9\n")
    with pytest.raises(PatchError, match=r"pre_image_hash_mismatch|resource_version_changed"):
        validate_file_patch(stale, registry=registry)


def test_root_without_edit_scope_cannot_become_a_patch_plan(tmp_path: Path) -> None:
    root = tmp_path / "workspace"
    root.mkdir()
    target = root / "sample.py"
    before = b"x = 1\n"
    target.write_bytes(before)
    registry = registry_for(root, frozenset({"fs.read_file"}))
    resource = registry.resolve(registry.root_by_alias("fixture").root_id, "sample.py")
    with pytest.raises(PatchError, match="capability_outside_root_scope"):
        validate_file_patch(
            make_patch(resource.ref.resource_id, before, b"x = 2\n"), registry=registry
        )


def test_duplicate_resources_and_dependency_aliases_are_rejected(tmp_path: Path) -> None:
    root = tmp_path / "workspace"
    root.mkdir()
    target = root / "sample.py"
    before = b"x = 1\n"
    target.write_bytes(before)
    registry = registry_for(root, frozenset({"fs.read_file", "fs.apply_approved_edit"}))
    resource = registry.resolve(registry.root_by_alias("fixture").root_id, "sample.py")
    patch = make_patch(resource.ref.resource_id, before, b"x = 2\n")
    with pytest.raises(PatchError, match="duplicate_resource"):
        build_coding_plan(
            proposal=CodingPatchProposal(
                proposal_id=uuid4(),
                task_id=uuid4(),
                plan_revision=1,
                session_id="b" * 32,
                workspace_id="w",
                files=(patch, patch),
                created_at=datetime.now(UTC),
            ),
            registry=registry,
        )


def test_workspace_context_must_resolve_inside_exact_registered_root(tmp_path: Path) -> None:
    root = tmp_path / "workspace"
    root.mkdir()
    target = root / "source.py"
    target.write_text("print('ok')\n", encoding="utf-8")
    registry = registry_for(root, frozenset({"fs.read_file"}))
    evidence = WorkspaceContextEvidence(
        session_id="c" * 32,
        workspace_id="client-supplied-is-not-authority",
        workspace_folders=(root.as_uri(),),
        active_editor_uri=target.as_uri(),
        document_version=3,
        dirty=False,
        buffer_sha256=hashlib.sha256(target.read_bytes()).hexdigest(),
        disk_sha256=hashlib.sha256(target.read_bytes()).hexdigest(),
        observed_at=datetime.now(UTC),
    )
    validated = validate_workspace_evidence(
        evidence.model_dump(mode="json", exclude={"workspace_id"}), registry=registry
    )
    assert validated.active_resource_id is not None
    assert validated.workspace_id.startswith("workspace:")
    outside = tmp_path / "outside.py"
    outside.write_text("outside", encoding="utf-8")
    escaped = evidence.model_copy(update={"active_editor_uri": outside.as_uri()})
    with pytest.raises(EvidenceError, match="ambiguous_editor_identity"):
        validate_workspace_evidence(
            escaped.model_dump(mode="json", exclude={"workspace_id"}), registry=registry
        )


def test_secret_repository_paths_are_filtered() -> None:
    assert is_protected_relative(".env.local")
    assert is_protected_relative("config/private.key")
    assert is_protected_relative("../outside.py")
    assert not is_protected_relative("src/ordinary.py")


def test_unsupported_utf16_encoding_is_not_advertised() -> None:
    patch = make_patch("file:" + str(uuid4()), b"x=1\\n", b"x=2\\n")
    with pytest.raises(ValidationError):
        FilePatch.model_validate({**patch.model_dump(), "encoding": "utf-16le"})
