"""Fail-closed bridge from extension evidence to the authoritative registry.

The extension's ``user_invoked`` and ``source_consent`` fields are untrusted
claims. Sensitive context is accepted only after a one-use consent grant is
minted through the trusted Electron/backend child channel for the current
session and registry-resolved workspace. This bridge has no write/test RPC.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from pydantic import ValidationError

from aether.coding.contracts import WorkspaceContextEvidence, WorkspaceUnavailable
from aether.coding.transport import DocumentState, ExtensionSession, TransportError
from aether.coding.workspace import EvidenceError, _uri_path, validate_workspace_evidence
from aether.core.resources.registry import ResourceRegistry

_CONTEXT_CONSENT_TTL = timedelta(minutes=2)


@dataclass(frozen=True, slots=True)
class ContextObservation:
    observation_id: str
    revision: int
    digest: str


@dataclass(frozen=True, slots=True)
class ContextConsent:
    session_id: str
    workspace_id: str
    resource_id: str
    editor_uri: str
    document_version: int
    buffer_sha256: str
    disk_sha256: str
    observation_id: str
    observation_revision: int
    observation_digest: str
    include_source: bool
    include_diagnostics: bool
    consent_token: str
    expires_at: datetime


class CodingBridge:
    """Authenticated evidence handler with no effectful authority."""

    def __init__(self, registry: ResourceRegistry) -> None:
        self.registry = registry
        self._evidence: dict[str, WorkspaceContextEvidence] = {}
        self._metadata: dict[str, WorkspaceContextEvidence] = {}
        self._consents: dict[str, ContextConsent] = {}
        self._observations: dict[str, ContextObservation] = {}
        self._observation_revisions: dict[str, int] = {}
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
        has_source = raw.get("source_text") is not None or raw.get("selected_text") is not None
        has_diagnostics = bool(raw.get("diagnostics"))
        has_sensitive = has_source or has_diagnostics or bool(raw.get("git_status"))
        now = datetime.now(UTC)
        grant = self._consents.get(session.session_id)
        observation = self._observations.get(session.session_id)
        if grant is not None and (
            now >= grant.expires_at
            or grant.workspace_id != session.workspace_id
            or observation is None
            or observation.observation_id != grant.observation_id
            or observation.revision != grant.observation_revision
            or observation.digest != grant.observation_digest
        ):
            self._consents.pop(session.session_id, None)
            grant = None
        if has_sensitive and grant is None:
            raise TransportError(
                "trusted_consent_required",
                "source, diagnostics and repository evidence require an unexpired scoped desktop grant",
            )
        if grant is not None and (
            (has_source and not grant.include_source)
            or (has_diagnostics and not grant.include_diagnostics)
            or (raw.get("source_consent") is True and not grant.include_source)
        ):
            self._consents.pop(session.session_id, None)
            raise TransportError(
                "context_scope_mismatch", "submitted evidence exceeds the approved scope"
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
            grant.session_id != session.session_id
            or grant.workspace_id != evidence.workspace_id
            or grant.resource_id != (evidence.active_resource_id or "")
            or grant.editor_uri != (evidence.active_editor_uri or "")
            or grant.document_version
            != (evidence.document_version if evidence.document_version is not None else -1)
            or grant.buffer_sha256 != (evidence.buffer_sha256 or "")
            or grant.disk_sha256 != (evidence.disk_sha256 or "")
            or grant.observation_id != (observation.observation_id if observation else "")
            or grant.observation_revision != (observation.revision if observation else -1)
            or grant.observation_digest != (observation.digest if observation else "")
        ):
            raise TransportError(
                "editor_scope_changed", "the editor observation changed after trusted consent"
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
                    "source_consent": grant is not None and grant.include_source,
                    "include_diagnostics": grant is not None and grant.include_diagnostics,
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
        self._record_observation(session, evidence)

    def _record_observation(
        self, session: ExtensionSession, evidence: WorkspaceContextEvidence
    ) -> ContextObservation:
        previous = self._observation_revisions.get(session.session_id, 0)
        revision = previous + 1
        material = {
            "session_id": session.session_id,
            "workspace_id": evidence.workspace_id,
            "resource_id": evidence.active_resource_id,
            "editor_uri": evidence.active_editor_uri,
            "document_version": evidence.document_version,
            "buffer_sha256": evidence.buffer_sha256,
            "disk_sha256": evidence.disk_sha256,
            "workspace_folders": evidence.workspace_folders,
            "revision": revision,
        }
        digest = hashlib.sha256(
            json.dumps(material, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        observation = ContextObservation(str(uuid4()), revision, digest)
        self._observation_revisions[session.session_id] = revision
        self._observations[session.session_id] = observation
        self._consents.pop(session.session_id, None)
        return observation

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
            observation = self._observations.get(session.session_id)
            if evidence is None or observation is None:
                continue
            result.append(
                {
                    "sessionId": session.session_id,
                    "workspaceId": session.workspace_id,
                    "roots": [{"alias": alias, "path": path} for alias, path in scope[1]],
                    "activeEditorUri": evidence.active_editor_uri,
                    "resourceId": evidence.active_resource_id,
                    "documentVersion": evidence.document_version,
                    "bufferSha256": evidence.buffer_sha256,
                    "diskSha256": evidence.disk_sha256,
                    "observationId": observation.observation_id,
                    "observationRevision": observation.revision,
                    "observationDigest": observation.digest,
                    "expiresAt": session.expires_at.isoformat(),
                }
            )
        return result

    def authorize_context(
        self,
        session: ExtensionSession,
        *,
        observation_id: str,
        observation_revision: int,
        observation_digest: str,
        include_source: bool,
        include_diagnostics: bool,
        now: datetime | None = None,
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
        observation = self._observations.get(session.session_id)
        if (
            metadata is None
            or metadata.active_editor_uri is None
            or metadata.active_resource_id is None
        ):
            raise TransportError(
                "active_editor_required", "the current scope has no supported active editor"
            )
        if (
            observation is None
            or observation.observation_id != observation_id
            or observation.revision != observation_revision
            or observation.digest != observation_digest
        ):
            raise TransportError(
                "observation_changed",
                "refresh workspace metadata and confirm the current observation",
            )
        if type(include_source) is not bool or type(include_diagnostics) is not bool:
            raise TransportError("invalid_context_scope", "context scope flags must be boolean")
        expiry = (now or datetime.now(UTC)) + _CONTEXT_CONSENT_TTL
        consent_token = uuid4().hex
        self._consents[session.session_id] = ContextConsent(
            session_id=session.session_id,
            workspace_id=session.workspace_id,
            resource_id=metadata.active_resource_id,
            editor_uri=metadata.active_editor_uri,
            document_version=metadata.document_version
            if metadata.document_version is not None
            else -1,
            buffer_sha256=metadata.buffer_sha256 or "",
            disk_sha256=metadata.disk_sha256 or "",
            observation_id=observation.observation_id,
            observation_revision=observation.revision,
            observation_digest=observation.digest,
            include_source=include_source,
            include_diagnostics=include_diagnostics,
            consent_token=consent_token,
            expires_at=expiry,
        )
        return {
            "status": "authorized",
            "expiresAt": expiry.isoformat(),
            "includeSource": include_source,
            "includeDiagnostics": include_diagnostics,
            "consentToken": consent_token,
            "observationId": observation.observation_id,
            "observationRevision": observation.revision,
            "observationDigest": observation.digest,
        }

    def clear_session(self, session_id: str) -> None:
        self._evidence.pop(session_id, None)
        self._metadata.pop(session_id, None)
        self._consents.pop(session_id, None)
        self._scopes.pop(session_id, None)

    def server_context_request(
        self,
        session: ExtensionSession,
        *,
        consent_token: str,
        observation_id: str,
        observation_revision: int,
        observation_digest: str,
        include_source: bool,
        include_diagnostics: bool,
        now: datetime | None = None,
    ) -> dict[str, object]:
        """Build a server-originated collection RPC only from a live exact grant."""
        grant = self._consents.get(session.session_id)
        current = self._observations.get(session.session_id)
        current_time = now or datetime.now(UTC)
        if (
            not session.connected
            or grant is None
            or current is None
            or grant.consent_token != consent_token
            or current_time >= grant.expires_at
            or grant.workspace_id != session.workspace_id
            or grant.observation_id != observation_id
            or grant.observation_revision != observation_revision
            or grant.observation_digest != observation_digest
            or current.observation_id != observation_id
            or current.revision != observation_revision
            or current.digest != observation_digest
            or grant.include_source != include_source
            or grant.include_diagnostics != include_diagnostics
        ):
            raise TransportError(
                "trusted_consent_required", "no live exact-scope context grant exists"
            )
        return {
            "consentToken": grant.consent_token,
            "observationId": grant.observation_id,
            "observationRevision": grant.observation_revision,
            "observationDigest": grant.observation_digest,
            "includeSource": grant.include_source,
            "includeDiagnostics": grant.include_diagnostics,
        }

    def accept_server_context(
        self, session: ExtensionSession, result: object, *, consent_token: str
    ) -> None:
        if not isinstance(result, dict) or set(result) != {"consentToken", "evidence"}:
            raise TransportError(
                "invalid_context_response", "server context response schema is invalid"
            )
        if result.get("consentToken") != consent_token:
            raise TransportError(
                "trusted_consent_required", "context response token does not match"
            )
        self.handle(
            session,
            "coding.editor.notify",
            {"event": "workspace_context", "evidence": result.get("evidence")},
        )

    def context_for_proposal(
        self,
        session: ExtensionSession,
        *,
        observation_id: str,
        observation_revision: int,
        observation_digest: str,
    ) -> WorkspaceContextEvidence:
        if not session.connected or not session.workspace_id:
            raise TransportError("context_unavailable", "the coding session is disconnected")
        observation = self._observations.get(session.session_id)
        evidence = self._evidence.get(session.session_id)
        if (
            observation is None
            or observation.observation_id != observation_id
            or observation.revision != observation_revision
            or observation.digest != observation_digest
            or evidence is None
            or evidence.workspace_id != session.workspace_id
            or not evidence.source_consent
            or evidence.source_text is None
        ):
            raise TransportError(
                "context_not_authorized", "fresh source evidence requires scoped trusted consent"
            )
        return evidence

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
