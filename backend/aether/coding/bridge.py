"""Fail-closed bridge from authenticated extension evidence to the registry.

This bridge intentionally implements no planner execution, grant issuance,
edit RPC or test execution. It validates user-invoked evidence and binds a
session to the explicitly registered workspace roots. Mutations remain default
unavailable until the trusted desktop approval path, persistence receipts and
native editor race guarantees are wired and accepted.
"""

from __future__ import annotations

from datetime import UTC

from aether.coding.contracts import WorkspaceContextEvidence
from aether.coding.transport import DocumentState, ExtensionSession, TransportError
from aether.coding.workspace import EvidenceError, validate_workspace_evidence
from aether.core.resources.registry import ResourceRegistry


class CodingBridge:
    """Authenticated evidence handler with no effectful authority."""

    def __init__(self, registry: ResourceRegistry) -> None:
        self.registry = registry
        self._evidence: dict[str, WorkspaceContextEvidence] = {}

    def handle(
        self, session: ExtensionSession, method: str, params: dict[str, object]
    ) -> dict[str, object] | None:
        if method == "coding.session.ping":
            if params:
                raise TransportError("invalid_request", "ping does not accept arguments")
            return {"connected": True, "sessionId": session.session_id}
        if method == "coding.session.disconnect":
            if params:
                raise TransportError("invalid_request", "disconnect does not accept arguments")
            session.connected = False
            return {"disconnected": True}
        if method == "coding.editor.notify":
            self._accept_context(session, params)
            return {"accepted": True, "workspaceId": session.workspace_id}
        if method == "coding.test.result":
            # A remote test status is untrusted evidence. This endpoint does
            # not mark a task successful or verify that a process ran.
            raise TransportError("test_evidence_untrusted", "test outcomes are not authoritative")
        raise TransportError("unknown_method", "method is not supported")

    def _accept_context(self, session: ExtensionSession, params: dict[str, object]) -> None:
        if set(params) != {"event", "evidence"} or params.get("event") != "workspace_context":
            raise TransportError("invalid_request", "context notification schema is invalid")
        raw = params.get("evidence")
        if not isinstance(raw, dict):
            raise TransportError("invalid_request", "context evidence must be an object")
        if raw.get("session_id") != session.session_id:
            raise TransportError("session_identity_mismatch", "context names a different session")
        if raw.get("user_invoked") is not True:
            raise TransportError(
                "context_not_user_invoked", "workspace evidence must be explicitly requested"
            )
        has_text = raw.get("source_text") is not None or raw.get("selected_text") is not None
        if has_text and raw.get("source_consent") is not True:
            raise TransportError(
                "source_consent_required", "source text requires separate explicit consent"
            )
        try:
            evidence = validate_workspace_evidence(raw, registry=self.registry)
        except EvidenceError as exc:
            raise TransportError(exc.reason_code, "workspace evidence was refused") from exc
        workspace_id = evidence.workspace_id
        if session.workspace_id and session.workspace_id != workspace_id:
            # A workspace change invalidates, rather than re-scopes, this
            # credential. The caller must explicitly pair the new window.
            session.invalidated_reason = "workspace_changed"
            session.connected = False
            raise TransportError(
                "workspace_changed_repair_required", "pair again after changing workspace"
            )
        session.workspace_id = workspace_id
        self._evidence[session.session_id] = evidence
        if evidence.active_resource_id is not None and evidence.active_editor_uri is not None:
            session.documents[evidence.active_resource_id] = DocumentState(
                resource_id=evidence.active_resource_id,
                uri=evidence.active_editor_uri,
                version=evidence.document_version or 0,
                dirty=evidence.dirty,
                line_ending=evidence.line_ending.value,
                encoding=evidence.encoding.value,
                buffer_sha256=evidence.buffer_sha256,
                disk_sha256=evidence.disk_sha256,
                observed_at=evidence.observed_at.astimezone(UTC),
            )

    def context(self, session: ExtensionSession) -> WorkspaceContextEvidence:
        """Return only the latest validated observation for the active resource."""

        if not session.connected or not session.workspace_id:
            raise TransportError(
                "context_unavailable", "no authorized workspace context is available"
            )
        evidence = self._evidence.get(session.session_id)
        if evidence is None:
            raise TransportError(
                "context_unavailable", "no authorized workspace context is available"
            )
        return evidence


__all__ = ["CodingBridge"]
