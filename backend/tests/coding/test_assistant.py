from __future__ import annotations

import base64
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from aether.coding.assistant import (
    CodingAssistantError,
    CodingAssistantService,
    CodingModelDecision,
)
from aether.core.persistence import PersistentTaskState, SQLiteTaskStore
from aether.core.planning.preview_authority import StoredNarrativeSource
from aether.core.resources.path_safety import VolumeInfo, VolumeKind
from aether.core.resources.registry import ResourceRegistry
from aether.model_gateway.base import GatewayHealth


class FixedVolume:
    def inspect(self, path: Path) -> VolumeInfo:
        return VolumeInfo("assistant-test-volume", VolumeKind.FIXED)


class FakeLocalGateway:
    def __init__(self, response: str) -> None:
        self.response = response
        self.last_messages: list[dict[str, str]] = []
        self.last_schema: dict[str, object] = {}

    async def health(self) -> GatewayHealth:
        return GatewayHealth(True, "fixture-local-model", "ready")

    async def generate_structured(self, messages, *, schema, max_tokens):
        assert max_tokens == 2048
        self.last_messages = messages
        self.last_schema = schema
        return self.response

    async def generate_text(self, messages, *, max_tokens):
        raise AssertionError("the coding helper must use structured local generation")

    async def count_tokens(self, text):
        return len(text.split())

    async def load(self):
        return None

    async def unload(self):
        return None

    def capabilities(self):
        return {"generate_structured": True}


@pytest.mark.asyncio
async def test_local_model_proposal_persists_preview_only(tmp_path: Path) -> None:
    root = tmp_path / "project"
    root.mkdir()
    target = root / "main.py"
    before = b"def answer():\n    return 41\n"
    after = b"def answer():\n    return 42\n"
    target.write_bytes(before)
    registry = ResourceRegistry(volume_inspector=FixedVolume(), windows_semantics=False)
    registry.register_root(
        "assistant-fixture",
        root,
        allowed_capabilities=frozenset({"fs.read_file", "fs.apply_approved_edit"}),
    )
    response = json.dumps(
        {
            "explanation": "The function returns the old constant; change it to 42.",
            "changes": [{"post_image_base64": base64.b64encode(after).decode("ascii")}],
            "abstain_reason": None,
        }
    )
    gateway = FakeLocalGateway(response)
    evidence = {
        "session_id": "a" * 32,
        "user_invoked": True,
        "source_consent": True,
        "workspace_folders": (root.as_uri(),),
        "active_editor_uri": target.as_uri(),
        "document_version": 9,
        "dirty": False,
        "line_ending": "lf",
        "encoding": "utf-8",
        "source_text": before.decode("utf-8"),
        "buffer_sha256": hashlib.sha256(before).hexdigest(),
        "disk_sha256": hashlib.sha256(before).hexdigest(),
        "observed_at": datetime.now(UTC).isoformat(),
    }
    database = tmp_path / "tasks.sqlite3"
    with SQLiteTaskStore(database) as store:
        service = CodingAssistantService(
            gateway, store=store, registry=registry, narratives=StoredNarrativeSource()
        )
        task_id, preview, explanation, model_id = await service.propose(
            goal="Fix the answer return value",
            session_id="a" * 32,
            evidence_raw=evidence,
            include_source=True,
        )
        assert store.get_task(task_id).state == PersistentTaskState.PREVIEW_READY
        plan = store.get_plan(task_id)
        assert (
            plan.steps[0].arguments["resource_id"]
            == registry.resource_by_id(plan.steps[0].resources[0].resource_id).ref.resource_id
        )
        assert preview.full_diff[0].unified_diff.find("return 42") > -1
        assert explanation.startswith("The function")
        assert model_id == "fixture-local-model"
        assert target.read_bytes() == before
        assert "source_text_untrusted" in gateway.last_messages[1]["content"]
        assert "source_file_resource_id" not in gateway.last_messages[1]["content"]
        schema_text = json.dumps(gateway.last_schema).lower()
        assert not any(
            f'"{field}"' in schema_text
            for field in ("path", "resource_id", "command", "permission")
        )


@pytest.mark.asyncio
async def test_model_path_refuses_dirty_or_missing_source_consent(tmp_path: Path) -> None:
    root = tmp_path / "project"
    root.mkdir()
    target = root / "main.py"
    target.write_text("value = 1\n", encoding="utf-8")
    registry = ResourceRegistry(volume_inspector=FixedVolume(), windows_semantics=False)
    registry.register_root("fixture", root, allowed_capabilities=frozenset({"fs.read_file"}))
    gateway = FakeLocalGateway("{}")
    with SQLiteTaskStore(tmp_path / "tasks.sqlite3") as store:
        service = CodingAssistantService(
            gateway, store=store, registry=registry, narratives=StoredNarrativeSource()
        )
        base = {
            "session_id": "b" * 32,
            "user_invoked": True,
            "source_consent": True,
            "workspace_folders": (root.as_uri(),),
            "active_editor_uri": target.as_uri(),
            "document_version": 2,
            "dirty": True,
            "line_ending": "lf",
            "encoding": "utf-8",
            "source_text": "value = 1\n",
            "buffer_sha256": hashlib.sha256(b"value = 1\n").hexdigest(),
            "disk_sha256": hashlib.sha256(b"value = 1\n").hexdigest(),
            "observed_at": datetime.now(UTC).isoformat(),
        }
        with pytest.raises(CodingAssistantError, match="dirty_buffer_mutation_unsupported"):
            await service.propose(
                goal="fix", session_id="b" * 32, evidence_raw=base, include_source=True
            )
        base["dirty"] = False
        base["source_consent"] = False
        with pytest.raises(CodingAssistantError, match="source_consent_required"):
            await service.propose(
                goal="fix", session_id="b" * 32, evidence_raw=base, include_source=True
            )


def test_model_output_contract_is_bounded_and_cannot_choose_authority() -> None:
    one_file = {"post_image_base64": base64.b64encode(b"x\n").decode("ascii")}
    decision = CodingModelDecision.model_validate(
        {"explanation": "bounded", "changes": [one_file] * 16}
    )
    assert len(decision.changes) == 16
    with pytest.raises(ValidationError):
        CodingModelDecision.model_validate({"explanation": "too many", "changes": [one_file] * 17})
    with pytest.raises(ValidationError):
        CodingModelDecision.model_validate(
            {
                "explanation": "model-selected resource",
                "changes": [{**one_file, "resource_id": "file:forged"}],
            }
        )
