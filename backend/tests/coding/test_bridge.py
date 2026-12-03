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


def authorize_current(
    bridge: CodingBridge, active: ExtensionSession, *, include_source: bool = True
) -> dict[str, object]:
    item = bridge.context_sessions((active,))[0]
    return bridge.authorize_context(
        active,
        observation_id=str(item["observationId"]),
        observation_revision=int(item["observationRevision"]),
        observation_digest=str(item["observationDigest"]),
        include_source=include_source,
        include_diagnostics=include_source,
    )


def test_bridge_accepts_only_authenticated_user_invoked_context(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    source = root / "main.py"
    source.write_text("value = 1\n", encoding="utf-8")
    bridge = CodingBridge(make_registry(root))
    active = session(datetime.now(UTC))
    metadata = evidence_payload(active.session_id, root, source, source_text=None)
    bridge.handle(active, "coding.editor.notify", metadata)
    workspace_id = active.workspace_id
    authorize_current(bridge, active)
    params = evidence_payload(active.session_id, root, source, source_text="value = 1\n")
    evidence_raw = params["evidence"]
    assert isinstance(evidence_raw, dict)
    evidence_raw["user_invoked"] = False
    evidence_raw["source_consent"] = False
    assert bridge.handle(active, "coding.editor.notify", params) == {
        "accepted": True,
        "workspaceId": workspace_id,
    }
    context = bridge.context(active)
    assert context.active_resource_id is not None
    assert context.source_text == "value = 1\n"
    assert context.workspace_id.startswith("workspace:")
    with pytest.raises(TransportError, match="trusted_consent_required"):
        bridge.handle(active, "coding.editor.notify", params)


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
    with pytest.raises(TransportError, match="trusted_consent_required"):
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


def test_trusted_context_grant_is_one_use_bound_to_session_workspace_and_editor(
    tmp_path: Path,
) -> None:
    root = tmp_path / "root"
    root.mkdir()
    source = root / "main.py"
    source.write_text("value = 1\n", encoding="utf-8")
    bridge = CodingBridge(make_registry(root))
    active = session(datetime.now(UTC))
    bridge.handle(
        active,
        "coding.editor.notify",
        evidence_payload(active.session_id, root, source, source_text=None),
    )
    authorize_current(bridge, active)

    stale = evidence_payload(active.session_id, root, source, source_text="value = 1\n")
    evidence = stale["evidence"]
    assert isinstance(evidence, dict)
    evidence["document_version"] = 2
    with pytest.raises(TransportError, match="editor_scope_changed"):
        bridge.handle(active, "coding.editor.notify", stale)

    retry = evidence_payload(active.session_id, root, source, source_text="value = 1\n")
    with pytest.raises(TransportError, match="trusted_consent_required"):
        bridge.handle(active, "coding.editor.notify", retry)


def test_expired_trusted_context_grant_is_refused_and_disconnect_evicts_cache(
    tmp_path: Path,
) -> None:
    root = tmp_path / "root"
    root.mkdir()
    source = root / "main.py"
    source.write_text("value = 1\n", encoding="utf-8")
    bridge = CodingBridge(make_registry(root))
    active = session(datetime.now(UTC))
    bridge.handle(
        active,
        "coding.editor.notify",
        evidence_payload(active.session_id, root, source, source_text=None),
    )
    bridge.authorize_context(
        active,
        observation_id=str(bridge.context_sessions((active,))[0]["observationId"]),
        observation_revision=int(bridge.context_sessions((active,))[0]["observationRevision"]),
        observation_digest=str(bridge.context_sessions((active,))[0]["observationDigest"]),
        include_source=True,
        include_diagnostics=True,
        now=datetime.now(UTC) - timedelta(minutes=3),
    )
    with pytest.raises(TransportError, match="trusted_consent_required"):
        bridge.handle(
            active,
            "coding.editor.notify",
            evidence_payload(active.session_id, root, source, source_text="value = 1\n"),
        )
    assert bridge.context_sessions((active,))
    bridge.clear_session(active.session_id)
    assert bridge.context_sessions((active,)) == []
    assert active.session_id not in bridge._evidence
    assert active.session_id not in bridge._metadata


def test_unavailable_context_clears_evidence_without_allowing_workspace_rescope(
    tmp_path: Path,
) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()
    source1 = first / "main.py"
    source2 = second / "main.py"
    source1.write_text("value = 1\n", encoding="utf-8")
    source2.write_text("value = 2\n", encoding="utf-8")
    registry = make_registry(first)
    registry.register_root("second", second, allowed_capabilities=frozenset({"fs.read_file"}))
    bridge = CodingBridge(registry)
    active = session(datetime.now(UTC))
    bridge.handle(
        active,
        "coding.editor.notify",
        evidence_payload(active.session_id, first, source1, source_text=None),
    )
    original_workspace = active.workspace_id

    bridge.handle(
        active, "coding.editor.unavailable", {"status": "unavailable", "reason": "no_active_editor"}
    )
    assert active.workspace_id == original_workspace
    assert active.session_id not in bridge._metadata
    assert active.session_id not in bridge._evidence

    with pytest.raises(TransportError, match="workspace_changed_repair_required"):
        bridge.handle(
            active,
            "coding.editor.notify",
            evidence_payload(active.session_id, second, source2, source_text=None),
        )
    assert not active.connected


def test_trusted_dialog_authorization_refuses_changed_observation(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    source = root / "main.py"
    source.write_text("value = 1\n", encoding="utf-8")
    bridge = CodingBridge(make_registry(root))
    active = session(datetime.now(UTC))
    bridge.handle(
        active,
        "coding.editor.notify",
        evidence_payload(active.session_id, root, source, source_text=None),
    )
    displayed = bridge.context_sessions((active,))[0]

    changed = evidence_payload(active.session_id, root, source, source_text=None)
    evidence = changed["evidence"]
    assert isinstance(evidence, dict)
    evidence["document_version"] = 2
    bridge.handle(active, "coding.editor.notify", changed)

    with pytest.raises(TransportError, match="observation_changed"):
        bridge.authorize_context(
            active,
            observation_id=str(displayed["observationId"]),
            observation_revision=int(displayed["observationRevision"]),
            observation_digest=str(displayed["observationDigest"]),
            include_source=True,
            include_diagnostics=True,
        )


def test_server_originated_context_request_requires_live_scoped_grant(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    source = root / "main.py"
    source.write_text("value = 1\n", encoding="utf-8")
    bridge = CodingBridge(make_registry(root))
    active = session(datetime.now(UTC))
    bridge.handle(
        active,
        "coding.editor.notify",
        evidence_payload(active.session_id, root, source, source_text=None),
    )
    observation = bridge.context_sessions((active,))[0]
    scope = {
        "observation_id": str(observation["observationId"]),
        "observation_revision": int(observation["observationRevision"]),
        "observation_digest": str(observation["observationDigest"]),
        "include_source": True,
        "include_diagnostics": True,
    }
    with pytest.raises(TransportError, match="trusted_consent_required"):
        bridge.server_context_request(active, consent_token="a" * 32, **scope)

    grant = bridge.authorize_context(active, **scope)
    request = bridge.server_context_request(
        active, consent_token=str(grant["consentToken"]), **scope
    )
    assert request["observationId"] == observation["observationId"]
    assert request["includeSource"] is True
    with pytest.raises(TransportError, match="trusted_consent_required"):
        bridge.server_context_request(active, consent_token="a" * 32, **scope)
