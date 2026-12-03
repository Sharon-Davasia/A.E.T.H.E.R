from __future__ import annotations

import hashlib
import re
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
        include_diagnostics=False,
    )


def test_bridge_accepts_sensitive_context_only_as_correlated_server_response(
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
    grant = authorize_current(bridge, active)
    params = evidence_payload(active.session_id, root, source, source_text="value = 1\n")
    evidence_raw = params["evidence"]
    assert isinstance(evidence_raw, dict)

    # An unsolicited notification cannot consume or borrow a pending grant.
    with pytest.raises(TransportError, match="trusted_consent_required"):
        bridge.handle(active, "coding.editor.notify", params)
    assert active.session_id in bridge._consents

    observation = bridge.context_sessions((active,))[0]
    request = bridge.server_context_request(
        active,
        consent_token=str(grant["consentToken"]),
        observation_id=str(observation["observationId"]),
        observation_revision=int(observation["observationRevision"]),
        observation_digest=str(observation["observationDigest"]),
        include_source=True,
        include_diagnostics=False,
    )
    assert request["consentToken"] == grant["consentToken"]
    response = {"consentToken": request["consentToken"], "evidence": evidence_raw}
    bridge.accept_server_context(active, response, consent_token=str(grant["consentToken"]))
    context = bridge.context(active)
    assert context.active_resource_id is not None
    assert context.source_text == "value = 1\n"
    assert context.workspace_id.startswith("workspace:")
    assert active.session_id not in bridge._consents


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


def test_trusted_context_grant_is_revoked_when_observation_changes(tmp_path: Path) -> None:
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
    grant = authorize_current(bridge, active)

    changed = evidence_payload(active.session_id, root, source, source_text=None)
    changed_evidence = changed["evidence"]
    assert isinstance(changed_evidence, dict)
    changed_evidence["document_version"] = 2
    bridge.handle(active, "coding.editor.notify", changed)
    assert active.session_id not in bridge._consents
    with pytest.raises(TransportError, match="trusted_consent_required"):
        bridge.server_context_request(
            active,
            consent_token=str(grant["consentToken"]),
            observation_id=str(grant["observationId"]),
            observation_revision=int(grant["observationRevision"]),
            observation_digest=str(grant["observationDigest"]),
            include_source=True,
            include_diagnostics=False,
        )


def test_context_response_token_substitution_revokes_the_outstanding_grant(tmp_path: Path) -> None:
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
    grant = authorize_current(bridge, active)
    observation = bridge.context_sessions((active,))[0]
    bridge.server_context_request(
        active,
        consent_token=str(grant["consentToken"]),
        observation_id=str(observation["observationId"]),
        observation_revision=int(observation["observationRevision"]),
        observation_digest=str(observation["observationDigest"]),
        include_source=True,
        include_diagnostics=False,
    )

    with pytest.raises(TransportError, match="trusted_consent_required"):
        bridge.accept_server_context(
            active,
            {"consentToken": "f" * 32, "evidence": {"session_id": active.session_id}},
            consent_token=str(grant["consentToken"]),
        )
    assert active.session_id not in bridge._consents
    assert active.session_id not in bridge._pending_collections


def test_closed_editor_readback_is_metadata_only_and_bound_to_plan_preconditions(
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
    observed = bridge.context_sessions((active,))[0]
    expected = {
        "workspace_id": observed["workspaceId"],
        "resource_id": observed["resourceId"],
        "editor_uri": observed["activeEditorUri"],
        "editor_revision": observed["documentVersion"],
        "buffer_sha256": observed["bufferSha256"],
        "disk_sha256": observed["diskSha256"],
    }
    readback = {
        "status": "closed",
        "workspaceFolders": [root.as_uri()],
        "resourceUri": source.as_uri(),
        "documentOpen": False,
        "diskSha256": observed["diskSha256"],
        "observedAt": datetime.now(UTC).isoformat(),
    }
    bridge.validate_live_readback(active, readback, expected)

    changed = {**readback, "diskSha256": "0" * 64}
    with pytest.raises(TransportError, match="disk no longer matches"):
        bridge.validate_live_readback(active, changed, expected)

    open_document = {**readback, "documentOpen": True}
    with pytest.raises(TransportError, match="close the approved document"):
        bridge.validate_live_readback(active, open_document, expected)

    leaked = {**readback, "source_text": "value = 1\\n"}
    with pytest.raises(TransportError, match="readback_unavailable"):
        bridge.validate_live_readback(active, leaked, expected)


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


def test_expired_sensitive_evidence_is_evicted_on_session_listing_and_all_context_reads(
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
    grant = authorize_current(bridge, active)
    observation = bridge.context_sessions((active,))[0]
    request = bridge.server_context_request(
        active,
        consent_token=str(grant["consentToken"]),
        observation_id=str(observation["observationId"]),
        observation_revision=int(observation["observationRevision"]),
        observation_digest=str(observation["observationDigest"]),
        include_source=True,
        include_diagnostics=False,
    )
    evidence = evidence_payload(active.session_id, root, source, source_text="value = 1\n")[
        "evidence"
    ]
    bridge.accept_server_context(
        active,
        {"consentToken": request["consentToken"], "evidence": evidence},
        consent_token=str(grant["consentToken"]),
    )
    bridge._evidence_expires_at[active.session_id] = datetime.now(UTC) - timedelta(seconds=1)

    assert bridge.evict_expired_evidence() == 1
    assert active.session_id not in bridge._evidence
    assert active.session_id not in bridge._evidence_expires_at
    with pytest.raises(TransportError, match="context_unavailable"):
        bridge.context(active)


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
    assert re.fullmatch(r"[a-f0-9]{32}", str(observation["observationId"]))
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


def test_per_resource_source_consent_is_opaque_bounded_and_one_use(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    source = root / "helper.py"
    raw = b"value = 1\r\n"
    source.write_bytes(raw)
    registry = make_registry(root)
    bridge = CodingBridge(registry)
    active = session(datetime.now(UTC))
    bridge.handle(
        active,
        "coding.editor.notify",
        evidence_payload(active.session_id, root, source, source_text=None),
    )
    resource = next(
        item for item in registry.known_resources() if item.canonical_path == source.resolve()
    )

    issued = bridge.issue_source_contexts(active, (resource.ref.resource_id,))

    assert len(issued) == 1
    grant = issued[0]
    assert re.fullmatch(r"[a-f0-9]{32}", grant.resource_ref)
    assert grant.source_text == "value = 1\r\n"
    assert grant.disk_sha256 == hashlib.sha256(raw).hexdigest()
    assert grant.line_ending.value == "crlf"
    consumed = bridge.consume_source_contexts(active, (grant.resource_ref,))
    assert consumed == (grant,)
    with pytest.raises(TransportError, match="source_resource_consent_missing"):
        bridge.consume_source_contexts(active, (grant.resource_ref,))
