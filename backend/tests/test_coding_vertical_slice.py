"""Synthetic integration of coding proposal through the trusted edit/recovery stack."""

from __future__ import annotations

import base64
import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest
from aether.coding.assistant import MAX_LOCAL_OUTPUT_TOKENS
from stage4_support import NOW, open_tests_scoped_ledger, stage4_store

from aether.channel.live_bridge import LiveBridge
from aether.coding.assistant import CodingAssistantService
from aether.coding.bridge import CodingBridge
from aether.coding.transport import ExtensionSession
from aether.core.composition import TrustedComposition
from aether.core.planning.authorizing_gesture import TrustedGestureAuthority
from aether.core.resources.path_safety import VolumeInfo, VolumeKind
from aether.model_gateway.base import GatewayHealth


class FixedVolume:
    def inspect(self, path: Path) -> VolumeInfo:
        del path
        return VolumeInfo("coding-slice-volume", VolumeKind.FIXED)


class FakeLocalGateway:
    def __init__(self, post_image: bytes) -> None:
        self.response = json.dumps(
            {
                "explanation": "Update the fixture's answer to the requested value.",
                "changes": [{"post_image_base64": base64.b64encode(post_image).decode("ascii")}],
                "abstain_reason": None,
            }
        )

    async def health(self) -> GatewayHealth:
        return GatewayHealth(True, "synthetic-fake-local-model", "ready")

    async def generate_structured(self, messages, *, schema, max_tokens):
        assert max_tokens == MAX_LOCAL_OUTPUT_TOKENS
        assert "cloud" in messages[0]["content"]
        return self.response

    async def generate_text(self, messages, *, max_tokens):
        raise AssertionError("the coding helper must use structured generation")

    async def count_tokens(self, text):
        return len(text.split())

    async def load(self):
        return None

    async def unload(self):
        return None

    def capabilities(self):
        return {"generate_structured": True}


def _context_payload(session_id: str, root: Path, source: Path, data: bytes, *, text: str | None):
    return {
        "event": "workspace_context",
        "evidence": {
            "session_id": session_id,
            "user_invoked": True,
            "source_consent": text is not None,
            "include_diagnostics": False,
            "workspace_folders": [root.as_uri()],
            "active_editor_uri": source.as_uri(),
            "document_version": 1,
            "dirty": False,
            "line_ending": "lf",
            "encoding": "utf-8",
            "buffer_sha256": hashlib.sha256(data).hexdigest(),
            "disk_sha256": hashlib.sha256(data).hexdigest(),
            **({"source_text": text} if text is not None else {}),
            "observed_at": datetime.now(UTC).isoformat(),
        },
    }


def _approve(live: LiveBridge, composition: TrustedComposition, task_id: str) -> dict:
    challenge = live.begin_gesture({"taskId": task_id})
    binding_raw = challenge["binding"]
    from aether.core.planning.authorizing_gesture import GestureBinding

    binding = GestureBinding(
        task_id=UUID(binding_raw["taskId"]),
        plan_revision=binding_raw["planRevision"],
        plan_hash=binding_raw["planHash"],
        preview_id=UUID(binding_raw["previewId"]),
        preview_digest=binding_raw["previewDigest"],
        scope_digest=binding_raw["scopeDigest"],
    )
    signed = TrustedGestureAuthority(
        key=b"g" * 32, nonces=composition.nonces, clock=lambda: NOW
    ).sign(nonce=challenge["nonce"], binding=binding, user_intent="APPROVE")
    return live.submit_gesture(
        {
            "nonce": signed.nonce,
            "binding": binding_raw,
            "assertedAt": signed.asserted_at.isoformat(),
            "userIntent": signed.user_intent,
            "signature": signed.signature,
        }
    )


@pytest.mark.asyncio
async def test_synthetic_coding_goal_exact_preview_approval_receipt_and_separate_undo(
    tmp_path, monkeypatch
):
    project = tmp_path / "project"
    project.mkdir()
    target = project / "answer.py"
    original = b"def answer():\n    return 41\n"
    post = b"def answer():\n    return 42\n"
    target.write_bytes(original)
    store = stage4_store(tmp_path, monkeypatch)
    ledger = open_tests_scoped_ledger(store)
    composition = TrustedComposition.build(
        store=store, gesture_key=b"g" * 32, ledger=ledger, clock=lambda: NOW
    )
    try:
        root = composition.registry.register_root(
            "coding-fixture",
            project,
            allowed_capabilities=frozenset(
                {"fs.read_file", "fs.apply_approved_edit", "fs.undo_edit"}
            ),
        )
        resource = composition.registry.resolve(root.root_id, "answer.py")
        session = ExtensionSession(
            session_id="a" * 32,
            key=b"k" * 32,
            instance_id="b" * 32,
            workspace_id="",
            created_at=datetime.now(UTC),
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )
        coding = CodingBridge(composition.registry)
        live = LiveBridge(composition)
        coding.handle(
            session,
            "coding.editor.notify",
            _context_payload(session.session_id, project, target, original, text=None),
        )
        row = coding.context_sessions((session,))[0]
        grant = coding.authorize_context(
            session,
            observation_id=row["observationId"],
            observation_revision=row["observationRevision"],
            observation_digest=row["observationDigest"],
            include_source=True,
            include_diagnostics=False,
        )
        assert grant["status"] == "authorized"
        collection_request = coding.server_context_request(
            session,
            consent_token=grant["consentToken"],
            observation_id=row["observationId"],
            observation_revision=row["observationRevision"],
            observation_digest=row["observationDigest"],
            include_source=True,
            include_diagnostics=False,
        )
        collected = _context_payload(
            session.session_id, project, target, original, text=original.decode()
        )
        coding.accept_server_context(
            session,
            {"consentToken": collection_request["consentToken"], "evidence": collected["evidence"]},
            consent_token=grant["consentToken"],
        )
        observed = coding.context_sessions((session,))[0]
        evidence = coding.context_for_proposal(
            session,
            observation_id=observed["observationId"],
            observation_revision=observed["observationRevision"],
            observation_digest=observed["observationDigest"],
        )
        assistant = CodingAssistantService(
            FakeLocalGateway(post),
            store=composition.store,
            registry=composition.registry,
            narratives=composition.narratives,
            clock=lambda: NOW,
        )
        task_id, _preview, explanation, model_id = await assistant.propose(
            goal="Change the answer to 42.",
            session_id=session.session_id,
            evidence_raw=evidence,
            include_source=True,
        )
        assert model_id == "synthetic-fake-local-model"
        assert explanation.startswith("Update")
        live.attach_coding_post_images(
            task_id=task_id,
            session_id=session.session_id,
            proposed_content_by_resource=assistant.take_post_images(task_id),
        )
        preview = live.get_planned_preview({"taskId": str(task_id)})
        assert preview["preview"]["planHash"] == composition.store.get_task(task_id).plan_hash
        assert "return 42" in str(preview["preview"])

        # Rejection is represented by not issuing a trusted gesture; no write occurs.
        assert target.read_bytes() == original
        _approve(live, composition, str(task_id))
        executed = live.execute_edit({"taskId": str(task_id)})
        assert executed["status"] == "SUCCEEDED"
        assert target.read_bytes() == post
        receipt_id = executed["receiptId"]
        receipt = live.get_receipt({"receiptId": receipt_id})
        assert receipt["status"] == "SUCCEEDED" and receipt["verifiedAt"]
        assert receipt["postSha256"] == hashlib.sha256(post).hexdigest()

        undo_task = live.create_task({"goal": "restore the accepted synthetic change"})
        undo_plan = live.plan_task(
            {
                "taskId": undo_task["taskId"],
                "goal": "undo_edit",
                "resourceId": resource.ref.resource_id,
                "receiptId": receipt_id,
            }
        )
        assert "preview" in undo_plan
        _approve(live, composition, undo_task["taskId"])
        undone = live.execute_edit({"taskId": undo_task["taskId"]})
        assert undone["status"] == "SUCCEEDED"
        assert target.read_bytes() == original
    finally:
        composition.close()
        store.close()
