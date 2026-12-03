"""Fail-closed bridge from extension evidence to the authoritative registry.

The extension's ``user_invoked`` and ``source_consent`` fields are untrusted
claims. Sensitive context is accepted only after a one-use consent grant is
minted through the trusted Electron/backend child channel for the current
session and registry-resolved workspace. This bridge has no write/test RPC.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from pydantic import ValidationError

from aether.coding.contracts import WorkspaceContextEvidence, WorkspaceUnavailable
from aether.coding.transport import DocumentState, ExtensionSession, TransportError
from aether.coding.workspace import EvidenceError, _uri_path, validate_workspace_evidence
from aether.core.resources.registry import ResourceRegistry

_CONTEXT_CONSENT_TTL = timedelta(minutes=2)


class CodingBridge:
    """Authenticated evidence handler with no effectful authority."""

    def __init__(self, registry: ResourceRegistry) -> None:
        self.registry = registry
        self._evidence: dict[str, WorkspaceContextEvidence] = {}
        self._metadata: dict[str, WorkspaceContextEvidence] = {}
        self._consents: dict[
            str, tuple[str, bool, datetime, str | None, int | None, str | None]
        ] = {}
        self._scopes: dict[str, tuple[str, tuple[tuple[str, str], ...]]] = {}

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
            self.clear_session(session.session_id)
            session.connected = False
            return {"disconnected": True}
        if method == "coding.editor.notify":
            self._accept_context(session, params)
            return {"accepted": True, "workspaceId": session.workspace_id}
        if method == "coding.editor.unavailable":
            self._accept_unavailable(session, params)
            return {"accepted": True, "status": "unavailable"}
        if method == "coding.test.result":
            raise TransportError("test_evidence_untrusted", "test outcomes are not authoritative")
        raise TransportError("unknown_method", "method is not supported")

    def _accept_context(self, session: ExtensionSession, params: dict[str, object]) -> None:
        if set(params) != {"event", "evidence"} or params.get("event") != "workspace_context":
            raise TransportError("invalid_request", "context notification schema is invalid")
        raw = params.get("evidence")
        if not isinstance(raw, dict) or raw.get("session_id") != session.session_id:
            raise TransportError("session_identity_mismatch", "context names a different session")
        has_sensitive = (
            raw.get("source_text") is not None
            or raw.get("selected_text") is not None
            or bool(raw.get("diagnostics"))
            or bool(raw.get("git_status"))
        )
        now = datetime.now(UTC)
        grant = self._consents.get(session.session_id)
        if grant is not None and (now >= grant[2] or grant[0] != session.workspace_id):
            self._consents.pop(session.session_id, None)
            grant = None
        if has_sensitive and (grant is None or not grant[1]):
            raise TransportError(
                "trusted_consent_required",
                "source, diagnostics and repository evidence require current trusted desktop consent",
            )
        if grant is not None:
            # Single-use consumption occurs before validation; malformed data
            # cannot preserve a trusted authorization window.
            self._consents.pop(session.session_id, None)
        try:
            evidence = validate_workspace_evidence(raw, registry=self.registry)
        except EvidenceError as exc:
            raise TransportError(exc.reason_code, "workspace evidence was refused") from exc
        if grant is not None and (
            grant[0] != evidence.workspace_id
            or grant[3] != evidence.active_editor_uri
            or grant[4] != evidence.document_version
            or grant[5] != evidence.disk_sha256
        ):
            raise TransportError(
                "editor_scope_changed", "the editor or disk changed after trusted consent"
            )
        if session.workspace_id and session.workspace_id != evidence.workspace_id:
            session.invalidated_reason = "workspace_changed"
            session.connected = False
            self.clear_session(session.session_id)
            raise TransportError(
                "workspace_changed_repair_required", "pair again after changing workspace"
            )
        resolved_roots: list[tuple[str, str]] = []
        known_roots = self.registry.known_roots()
        for folder_uri in evidence.workspace_folders:
            try:
                path = _uri_path(folder_uri, kind="workspace folder")
            except EvidenceError as exc:
                raise TransportError(exc.reason_code, "workspace root was refused") from exc
            root = next((item for item in known_roots if item.canonical_root == path), None)
            if root is None:
                raise TransportError(
                    "workspace_root_unregistered", "a workspace root is not registered"
                )
            resolved_roots.append((root.alias, str(root.canonical_root)))
        session.workspace_id = evidence.workspace_id
        self._scopes[session.session_id] = (evidence.workspace_id, tuple(resolved_roots))
        if has_sensitive:
            # These flags are set by the trusted backend after consuming its
            # grant. Values supplied by the extension never decide consent.
            evidence = evidence.model_copy(
                update={
                    "user_invoked": grant is not None,
                    "source_consent": grant is not None and grant[1],
                }
            )
            self._evidence[session.session_id] = evidence
            self._metadata[session.session_id] = evidence.model_copy(
                update={
                    "source_text": None,
                    "selected_text": None,
                    "diagnostics": (),
                    "git_status": (),
                    "user_invoked": False,
                    "source_consent": False,
                }
            )
        else:
            evidence = evidence.model_copy(
                update={
                    "user_invoked": False,
                    "source_consent": False,
                    "diagnostics": (),
                    "git_status": (),
                    "source_text": None,
                    "selected_text": None,
                }
            )
            self._metadata[session.session_id] = evidence
            self._evidence.pop(session.session_id, None)
        session.documents.clear()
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

    def _accept_unavailable(self, session: ExtensionSession, params: dict[str, object]) -> None:
        try:
            WorkspaceUnavailable.model_validate(params)
        except ValidationError as exc:
            raise TransportError(
                "invalid_request", "unavailable context schema is invalid"
            ) from exc
        # An unavailable editor evicts observed content and any pending grant,
        # but does not erase the session's workspace binding. Otherwise a client
        # could use this message to re-scope the paired session to another root.
        self._evidence.pop(session.session_id, None)
        self._metadata.pop(session.session_id, None)
        self._consents.pop(session.session_id, None)
        session.documents.clear()

    def context_sessions(self, sessions: tuple[ExtensionSession, ...]) -> list[dict[str, object]]:
        result: list[dict[str, object]] = []
        for session in sessions:
            scope = self._scopes.get(session.session_id)
            if scope is None or scope[0] != session.workspace_id:
                continue
            evidence = self._metadata.get(session.session_id)
            result.append(
                {
                    "sessionId": session.session_id,
                    "workspaceId": session.workspace_id,
                    "roots": [{"alias": alias, "path": path} for alias, path in scope[1]],
                    "activeEditorUri": evidence.active_editor_uri if evidence else None,
                    "expiresAt": session.expires_at.isoformat(),
                }
            )
        return result

    def authorize_context(
        self, session: ExtensionSession, *, include_source: bool, now: datetime | None = None
    ) -> dict[str, object]:
        if not session.connected or not session.workspace_id:
            raise TransportError(
                "context_scope_unbound", "the extension must first identify a registered workspace"
            )
        scope = self._scopes.get(session.session_id)
        if scope is None or scope[0] != session.workspace_id:
            raise TransportError(
                "context_scope_unbound", "there is no current validated workspace scope"
            )
        metadata = self._metadata.get(session.session_id)
        if metadata is None or metadata.active_editor_uri is None:
            raise TransportError(
                "active_editor_required", "the current scope has no supported active editor"
            )
        expiry = (now or datetime.now(UTC)) + _CONTEXT_CONSENT_TTL
        self._consents[session.session_id] = (
            session.workspace_id,
            include_source,
            expiry,
            metadata.active_editor_uri,
            metadata.document_version,
            metadata.disk_sha256,
        )
        return {
            "status": "authorized",
            "expiresAt": expiry.isoformat(),
            "includeSource": include_source,
        }

    def clear_session(self, session_id: str) -> None:
        self._evidence.pop(session_id, None)
        self._metadata.pop(session_id, None)
        self._consents.pop(session_id, None)
        self._scopes.pop(session_id, None)

    def context(self, session: ExtensionSession) -> WorkspaceContextEvidence:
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
