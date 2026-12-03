from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from aether.coding.bridge import CodingBridge
from aether.coding.transport import ExtensionSession, TransportError
from aether.core.resources.path_safety import VolumeInfo, VolumeKind
from aether.core.resources.registry import ResourceRegistry


class FixedVolume:
    def inspect(self, path: Path) -> VolumeInfo:
        return VolumeInfo("bridge-test-volume", VolumeKind.FIXED)


def session(now: datetime) -> ExtensionSession:
    return ExtensionSession(
        session_id="d" * 32,
        key=b"x" * 32,
        instance_id="e" * 32,
        workspace_id="",
        created_at=now,
        expires_at=now + timedelta(hours=1),
    )


def make_registry(root: Path) -> ResourceRegistry:
    registry = ResourceRegistry(volume_inspector=FixedVolume(), windows_semantics=False)
    registry.register_root("fixture", root, allowed_capabilities=frozenset({"fs.read_file"}))
    return registry


def evidence_payload(
    session_id: str, root: Path, source: Path, *, source_text: str | None
) -> dict[str, object]:
    raw: dict[str, object] = {
        "session_id": session_id,
        "user_invoked": True,
        "source_consent": source_text is not None,
        "workspace_id": "untrusted-client-value",
        "workspace_folders": (root.as_uri(),),
        "active_editor_uri": source.as_uri(),
        "document_version": 1,
        "dirty": False,
        "line_ending": "lf",
        "encoding": "utf-8",
        "buffer_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "disk_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "observed_at": datetime.now(UTC).isoformat(),
    }
    if source_text is not None:
        raw["source_text"] = source_text
    return {"event": "workspace_context", "evidence": raw}


def test_bridge_accepts_only_authenticated_user_invoked_context(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    source = root / "main.py"
    source.write_text("value = 1\n", encoding="utf-8")
    bridge = CodingBridge(make_registry(root))
    active = session(datetime.now(UTC))
    params = evidence_payload(active.session_id, root, source, source_text="value = 1\n")
    assert bridge.handle(active, "coding.editor.notify", params) == {
        "accepted": True,
        "workspaceId": active.workspace_id,
    }
    context = bridge.context(active)
    assert context.active_resource_id is not None
    assert context.source_text == "value = 1\n"
    assert context.workspace_id != "untrusted-client-value"


def test_bridge_refuses_missing_consent_forged_session_and_unregistered_root(
    tmp_path: Path,
) -> None:
    root = tmp_path / "root"
    root.mkdir()
    source = root / "main.py"
    source.write_text("value = 1\n", encoding="utf-8")
    bridge = CodingBridge(make_registry(root))
    active = session(datetime.now(UTC))

    no_consent = evidence_payload(active.session_id, root, source, source_text="value = 1\n")
    evidence = no_consent["evidence"]
    assert isinstance(evidence, dict)
    evidence["source_consent"] = False
    with pytest.raises(TransportError, match="source_consent_required"):
        bridge.handle(active, "coding.editor.notify", no_consent)

    forged = evidence_payload("f" * 32, root, source, source_text=None)
    with pytest.raises(TransportError, match="session_identity_mismatch"):
        bridge.handle(active, "coding.editor.notify", forged)

    external = tmp_path / "external"
    external.mkdir()
    escaped = evidence_payload(active.session_id, external, source, source_text=None)
    with pytest.raises(TransportError, match="workspace_root_unregistered_or_ambiguous"):
        bridge.handle(active, "coding.editor.notify", escaped)


def test_bridge_never_authorizes_editor_mutation_or_test_execution(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    bridge = CodingBridge(make_registry(root))
    active = session(datetime.now(UTC))
    with pytest.raises(TransportError, match="unknown_method"):
        bridge.handle(active, "coding.editor.apply", {"planId": "forged"})
    with pytest.raises(TransportError, match="test_evidence_untrusted"):
        bridge.handle(active, "coding.test.result", {"status": "SUCCEEDED"})
