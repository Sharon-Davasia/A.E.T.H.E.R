"""Fail-closed bridge from extension evidence to the authoritative registry.

The extension's ``user_invoked`` and ``source_consent`` fields are untrusted
claims. Sensitive context is accepted only after a one-use consent grant is
minted through the trusted Electron/backend child channel for the current
session and registry-resolved workspace. This bridge has no write/test RPC.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from pydantic import ValidationError

from aether.coding.contracts import (
    ConsentedSourceContext,
    LineEnding,
    SupportedEncoding,
    WorkspaceContextEvidence,
    WorkspaceUnavailable,
)
from aether.coding.transport import DocumentState, ExtensionSession, TransportError
from aether.coding.workspace import EvidenceError, _uri_path, validate_workspace_evidence
from aether.core.resources.bounded_read import BoundedReadError, read_bounded_bytes
from aether.core.resources.registry import ResourceRegistry, ResourceRegistryError

_CONTEXT_CONSENT_TTL = timedelta(minutes=2)
_MAX_SOURCE_BYTES = 49_152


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
        self._pending_collections: dict[str, str] = {}
        self._evidence_expires_at: dict[str, datetime] = {}
        self._observations: dict[str, ContextObservation] = {}
        self._observation_revisions: dict[str, int] = {}
        self._scopes: dict[str, tuple[str, tuple[tuple[str, str], ...]]] = {}
        self._source_grants: dict[str, dict[str, tuple[ConsentedSourceContext, datetime]]] = {}
        self._session_clear_callbacks: list[Callable[[str], None]] = []
        self._observation_change_callbacks: list[Callable[[str, str], None]] = []

    def evict_expired_evidence(self, *, now: datetime | None = None) -> int:
        """Scrub expired source-bearing evidence and return the number evicted."""
        current = now or datetime.now(UTC)
        expired = [
            session_id
            for session_id, expires_at in self._evidence_expires_at.items()
            if current >= expires_at
        ]
        for session_id in expired:
            self._evidence.pop(session_id, None)
            self._evidence_expires_at.pop(session_id, None)
        for session_id, grant in tuple(self._consents.items()):
            if current >= grant.expires_at:
                self.revoke_context(session_id, grant.consent_token)
        for session_id, grants in tuple(self._source_grants.items()):
            valid = {ref: grant for ref, grant in grants.items() if current < grant[1]}
            if valid:
                self._source_grants[session_id] = valid
            else:
                self._source_grants.pop(session_id, None)
        return len(expired)

    def handle(
        self, session: ExtensionSession, method: str, params: dict[str, object]
    ) -> dict[str, object] | None:
        self.evict_expired_evidence()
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

    def _accept_context(
        self,
        session: ExtensionSession,
        params: dict[str, object],
        *,
        server_grant: ContextConsent | None = None,
    ) -> None:
        if set(params) != {"event", "evidence"} or params.get("event") != "workspace_context":
            raise TransportError("invalid_request", "context notification schema is invalid")
        raw = params.get("evidence")
        if not isinstance(raw, dict) or raw.get("session_id") != session.session_id:
            raise TransportError("session_identity_mismatch", "context names a different session")
        has_source = raw.get("source_text") is not None
        has_selection = raw.get("selected_text") is not None
        has_diagnostics = bool(raw.get("diagnostics"))
        if raw.get("git_branch") is not None or raw.get("git_status"):
            raise TransportError("context_scope_mismatch", "Git evidence requires separate review")
        observation = self._observations.get(session.session_id)
        if server_grant is None and (has_source or has_selection or has_diagnostics):
            # An extension-originated notification is never the response to a
            # server-issued collection request. In particular, it cannot spend
            # an outstanding one-use grant by racing the real response.
            raise TransportError(
                "trusted_consent_required",
                "sensitive context must arrive as the correlated server collection response",
            )
        if server_grant is not None:
            current = self._consents.get(session.session_id)
            pending_token = self._pending_collections.get(session.session_id)
            if (
                current != server_grant
                or pending_token != server_grant.consent_token
                or not session.connected
                or datetime.now(UTC) >= server_grant.expires_at
                or server_grant.workspace_id != session.workspace_id
                or observation is None
                or observation.observation_id != server_grant.observation_id
                or observation.revision != server_grant.observation_revision
                or observation.digest != server_grant.observation_digest
            ):
                raise TransportError(
                    "trusted_consent_required",
                    "the outstanding context grant is stale or mismatched",
                )
            if (
                has_source != server_grant.include_source
                or (has_selection and not server_grant.include_source)
                or (has_diagnostics and not server_grant.include_diagnostics)
            ):
                raise TransportError(
                    "context_scope_mismatch", "the response differs from the approved scope"
                )
        try:
            evidence = validate_workspace_evidence(raw, registry=self.registry)
        except EvidenceError as exc:
            raise TransportError(exc.reason_code, "workspace evidence was refused") from exc
        if (
            len((evidence.source_text or "").encode("utf-8")) > _MAX_SOURCE_BYTES
            or len((evidence.selected_text or "").encode("utf-8")) > 8_192
            or len(evidence.diagnostics) > 32
            or len(
                json.dumps(
                    [d.model_dump() for d in evidence.diagnostics],
                    ensure_ascii=False,
                    separators=(",", ":"),
                ).encode("utf-8")
            )
            > 8_192
        ):
            raise TransportError(
                "context_disclosure_budget", "sensitive context exceeded its bound"
            )
        metadata = self._metadata.get(session.session_id)
        if server_grant is not None and (
            metadata is None
            or server_grant.session_id != session.session_id
            or server_grant.workspace_id != evidence.workspace_id
            or server_grant.resource_id != (evidence.active_resource_id or "")
            or server_grant.editor_uri != (evidence.active_editor_uri or "")
            or server_grant.document_version
            != (evidence.document_version if evidence.document_version is not None else -1)
            or server_grant.buffer_sha256 != (evidence.buffer_sha256 or "")
            or server_grant.disk_sha256 != (evidence.disk_sha256 or "")
            or metadata.selection != evidence.selection
            or metadata.dirty != evidence.dirty
            or metadata.encoding != evidence.encoding
            or metadata.line_ending != evidence.line_ending
            or metadata.workspace_folders != evidence.workspace_folders
            or server_grant.observation_id != (observation.observation_id if observation else "")
            or server_grant.observation_revision != (observation.revision if observation else -1)
            or server_grant.observation_digest != (observation.digest if observation else "")
        ):
            raise TransportError(
                "editor_scope_changed", "the editor observation changed after trusted consent"
            )
        grant = server_grant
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
        self._record_observation(session, evidence)
        if grant is not None and (grant.include_source or grant.include_diagnostics):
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
            self._evidence_expires_at[session.session_id] = grant.expires_at
            self._metadata[session.session_id] = evidence.model_copy(
                update={
                    "source_text": None,
                    "selected_text": None,
                    "diagnostics": (),
                    "git_status": (),
                    "user_invoked": False,
                    "source_consent": False,
                    "include_diagnostics": False,
                }
            )
        else:
            evidence = evidence.model_copy(
                update={
                    "user_invoked": False,
                    "source_consent": False,
                    "include_diagnostics": False,
                    "diagnostics": (),
                    "git_status": (),
                    "source_text": None,
                    "selected_text": None,
                }
            )
            self._metadata[session.session_id] = evidence
            self._evidence.pop(session.session_id, None)
            self._evidence_expires_at.pop(session.session_id, None)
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
            "selection": evidence.selection.model_dump() if evidence.selection else None,
            "dirty": evidence.dirty,
            "encoding": evidence.encoding.value,
            "line_ending": evidence.line_ending.value,
            "revision": revision,
        }
        digest = hashlib.sha256(
            json.dumps(material, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        observation = ContextObservation(uuid4().hex, revision, digest)
        old_observation = self._observations.get(session.session_id)
        if old_observation is not None:
            for callback in tuple(self._observation_change_callbacks):
                callback(session.session_id, old_observation.observation_id)
        self._observation_revisions[session.session_id] = revision
        self._observations[session.session_id] = observation
        self._consents.pop(session.session_id, None)
        self._pending_collections.pop(session.session_id, None)
        self._evidence_expires_at.pop(session.session_id, None)
        self._source_grants.pop(session.session_id, None)
        return observation

    def _accept_unavailable(self, session: ExtensionSession, params: dict[str, object]) -> None:
        try:
            unavailable = WorkspaceUnavailable.model_validate(params)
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
        self._pending_collections.pop(session.session_id, None)
        self._evidence_expires_at.pop(session.session_id, None)
        self._source_grants.pop(session.session_id, None)
        # Retain the last identity for explicit revocation even if the editor
        # was already closed. Missing metadata makes it unusable for collection.
        observation = self._observations.get(session.session_id)
        if observation is not None and unavailable.reason in {
            "consent_revoked",
            "observation_changed",
        }:
            for callback in tuple(self._observation_change_callbacks):
                callback(session.session_id, observation.observation_id)
        session.documents.clear()

    def context_sessions(self, sessions: tuple[ExtensionSession, ...]) -> list[dict[str, object]]:
        self.evict_expired_evidence()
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
        self.evict_expired_evidence(now=now)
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
        if self._pending_collections.get(session.session_id) is not None:
            raise TransportError(
                "context_collection_pending", "one collection request is already outstanding"
            )
        expiry = min((now or datetime.now(UTC)) + _CONTEXT_CONSENT_TTL, session.expires_at)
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

    def revoke_context(self, session_id: str, consent_token: str | None = None) -> None:
        grant = self._consents.get(session_id)
        if grant is not None and (consent_token is None or grant.consent_token == consent_token):
            self._consents.pop(session_id, None)
        pending = self._pending_collections.get(session_id)
        if pending is not None and (consent_token is None or pending == consent_token):
            self._pending_collections.pop(session_id, None)

    def add_session_clear_listener(self, callback: Callable[[str], None]) -> None:
        self._session_clear_callbacks.append(callback)

    def add_observation_change_listener(self, callback: Callable[[str, str], None]) -> None:
        self._observation_change_callbacks.append(callback)

    def clear_session(self, session_id: str) -> None:
        self._evidence.pop(session_id, None)
        self._evidence_expires_at.pop(session_id, None)
        self._metadata.pop(session_id, None)
        self._consents.pop(session_id, None)
        self._pending_collections.pop(session_id, None)
        self._observations.pop(session_id, None)
        self._observation_revisions.pop(session_id, None)
        self._scopes.pop(session_id, None)
        self._source_grants.pop(session_id, None)
        for callback in tuple(self._session_clear_callbacks):
            callback(session_id)

    def validate_repository_scope(self, session: ExtensionSession, root_id: UUID) -> None:
        """Require a live paired workspace and an explicitly registered root."""
        if not session.connected or not session.workspace_id:
            raise TransportError(
                "workspace_scope_unavailable", "the paired workspace is unavailable"
            )
        scope = self._scopes.get(session.session_id)
        if scope is None or scope[0] != session.workspace_id:
            raise TransportError(
                "workspace_scope_unavailable", "the session has no registered workspace"
            )
        try:
            root = self.registry.root_by_id(root_id)
        except ResourceRegistryError as exc:
            raise TransportError(exc.reason_code, "the repository root is not registered") from exc
        if str(root.canonical_root) not in {path for _alias, path in scope[1]}:
            raise TransportError(
                "repository_root_outside_workspace", "select a registered paired root"
            )
        if "coding.inspect.repository" not in root.allowed_capabilities:
            raise TransportError(
                "capability_outside_root_scope", "Git inspection is not enabled for this root"
            )

    def current_observation(self, session: ExtensionSession) -> ContextObservation:
        """Return the current authenticated observation for scoped evidence."""
        self.evict_expired_evidence()
        observation = self._observations.get(session.session_id)
        if (
            not session.connected
            or datetime.now(UTC) >= session.expires_at
            or observation is None
            or session.session_id not in self._metadata
        ):
            raise TransportError(
                "coding_context_unavailable", "the paired observation is unavailable"
            )
        return observation

    def issue_source_contexts(
        self, session: ExtensionSession, resource_ids: tuple[str, ...]
    ) -> tuple[ConsentedSourceContext, ...]:
        """Mint opaque per-resource source grants after the trusted UI consent.

        The desktop host must call this only after presenting each selected
        registered resource and recording affirmative source disclosure. This
        bridge re-derives every ID under the paired workspace; a URI/path from
        the renderer is never accepted here.
        """
        self.evict_expired_evidence()
        if not session.connected or not session.workspace_id:
            raise TransportError("context_unavailable", "the paired workspace is unavailable")
        if (
            not resource_ids
            or len(resource_ids) > 16
            or len(set(resource_ids)) != len(resource_ids)
        ):
            raise TransportError(
                "source_resource_scope_invalid", "select one to sixteen distinct files"
            )
        scope = self._scopes.get(session.session_id)
        if scope is None or scope[0] != session.workspace_id:
            raise TransportError(
                "workspace_scope_unavailable", "the session has no registered workspace"
            )
        allowed_roots = {path for _alias, path in scope[1]}
        now = datetime.now(UTC)
        expires = min(now + _CONTEXT_CONSENT_TTL, session.expires_at)
        grants: dict[str, tuple[ConsentedSourceContext, datetime]] = {}
        contexts: list[ConsentedSourceContext] = []
        total_bytes = 0
        for resource_id in resource_ids:
            try:
                registered = self.registry.resource_by_id(resource_id)
                root = self.registry.root_by_id(registered.root_id)
                if str(root.canonical_root) not in allowed_roots:
                    raise TransportError(
                        "source_resource_outside_workspace", "a source is outside the paired root"
                    )
                authorized = self.registry.authorize_ref(registered.ref, "fs.read_file")
                document = session.document(resource_id)
                if document is not None and document.dirty:
                    raise TransportError(
                        "dirty_source_resource", "save or close dirty files before source consent"
                    )
                raw = read_bounded_bytes(authorized, max_bytes=_MAX_SOURCE_BYTES)
            except (ResourceRegistryError, BoundedReadError) as exc:
                raise TransportError(
                    getattr(exc, "reason_code", "source_resource_unavailable"),
                    "a selected source file could not be safely read",
                ) from exc
            total_bytes += len(raw)
            if total_bytes > _MAX_SOURCE_BYTES:
                raise TransportError(
                    "source_resource_too_large", "the selected sources exceed the context bound"
                )
            encoding = "utf-8-bom" if raw.startswith(b"\xef\xbb\xbf") else "utf-8"
            try:
                text = raw.decode("utf-8-sig" if encoding == "utf-8-bom" else "utf-8")
            except UnicodeDecodeError as exc:
                raise TransportError(
                    "source_encoding_unsupported", "a selected source is not supported UTF-8"
                ) from exc
            if "\x00" in text:
                raise TransportError(
                    "binary_source_denied", "binary files cannot enter coding context"
                )
            disk_hash = hashlib.sha256(raw).hexdigest()
            buffer_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
            uri = registered.canonical_path.as_uri()
            if document is not None and (
                document.disk_sha256 != disk_hash
                or document.buffer_sha256 != buffer_hash
                or document.uri != uri
            ):
                raise TransportError(
                    "source_observation_stale", "an open source changed after consent"
                )
            crlf_count = raw.count(b"\r\n")
            lf_count = raw.count(b"\n") - crlf_count
            if crlf_count and lf_count:
                raise TransportError(
                    "mixed_line_endings_unsupported",
                    "mixed newline files cannot be safely proposed",
                )
            line_ending = "crlf" if crlf_count else "lf"
            ref = uuid4().hex
            context = ConsentedSourceContext(
                resource_ref=ref,
                resource_id=registered.ref.resource_id,
                uri=uri,
                source_text=text,
                buffer_sha256=buffer_hash,
                disk_sha256=disk_hash,
                document_version=document.version if document is not None else None,
                encoding=SupportedEncoding(encoding),
                line_ending=LineEnding(line_ending),
                observed_at=now,
            )
            grants[ref] = (context, expires)
            contexts.append(context)
        self._source_grants[session.session_id] = grants
        return tuple(contexts)

    def discard_source_contexts(self, session_id: str, refs: tuple[str, ...]) -> None:
        """Scrub unconsumed one-use source grants for an abandoned proposal."""
        grants = self._source_grants.get(session_id)
        if grants is None:
            return
        for ref in refs:
            grants.pop(ref, None)
        if not grants:
            self._source_grants.pop(session_id, None)

    def scrub_proposal_evidence(self, session_id: str, observation_id: str) -> None:
        """Remove source-bearing evidence for the cancelled observation only."""
        observation = self._observations.get(session_id)
        if observation is None or observation.observation_id != observation_id:
            return
        self._evidence.pop(session_id, None)
        self._evidence_expires_at.pop(session_id, None)

    def consume_source_contexts(
        self, session: ExtensionSession, resource_refs: tuple[str, ...]
    ) -> tuple[ConsentedSourceContext, ...]:
        """Consume all requested backend-issued source refs exactly once."""
        self.evict_expired_evidence()
        grants = self._source_grants.get(session.session_id, {})
        scope = self._scopes.get(session.session_id)
        if (
            not session.connected
            or not session.workspace_id
            or scope is None
            or scope[0] != session.workspace_id
        ):
            raise TransportError(
                "workspace_scope_unavailable", "the source grant session is no longer scoped"
            )
        if (
            not resource_refs
            or len(resource_refs) > 16
            or len(set(resource_refs)) != len(resource_refs)
        ):
            raise TransportError("source_resource_scope_invalid", "source refs are malformed")
        selected: list[ConsentedSourceContext] = []
        for ref in resource_refs:
            entry = grants.get(ref)
            if entry is None or datetime.now(UTC) >= entry[1]:
                raise TransportError(
                    "source_resource_consent_missing", "a source consent expired or was not issued"
                )
            selected.append(entry[0])
        for ref in resource_refs:
            grants.pop(ref, None)
        if not grants:
            self._source_grants.pop(session.session_id, None)
        return tuple(selected)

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
        current_time = now or datetime.now(UTC)
        self.evict_expired_evidence(now=current_time)
        grant = self._consents.get(session.session_id)
        current = self._observations.get(session.session_id)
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
            self.revoke_context(session.session_id, consent_token)
            raise TransportError(
                "trusted_consent_required", "no live exact-scope context grant exists"
            )
        if self._pending_collections.get(session.session_id) is not None:
            raise TransportError(
                "context_collection_pending", "one collection request is already outstanding"
            )
        self._pending_collections[session.session_id] = grant.consent_token
        metadata = self._metadata[session.session_id]
        return {
            "consentToken": grant.consent_token,
            "observationId": grant.observation_id,
            "observationRevision": grant.observation_revision,
            "observationDigest": grant.observation_digest,
            "includeSource": grant.include_source,
            "includeDiagnostics": grant.include_diagnostics,
            **(
                {
                    "expectedEditor": {
                        "uri": grant.editor_uri,
                        "version": grant.document_version,
                        "bufferSha256": grant.buffer_sha256,
                        "diskSha256": grant.disk_sha256,
                        "selectionSha256": metadata.selection.selected_text_sha256
                        if metadata.selection
                        else None,
                    },
                    "expiresAt": grant.expires_at.isoformat(),
                }
                if grant.include_source or grant.include_diagnostics
                else {}
            ),
        }

    def accept_server_context(
        self, session: ExtensionSession, result: object, *, consent_token: str
    ) -> None:
        grant = self._consents.get(session.session_id)
        if (
            not isinstance(result, dict)
            or set(result) != {"consentToken", "evidence"}
            or not isinstance(consent_token, str)
            or grant is None
            or grant.consent_token != consent_token
            or self._pending_collections.get(session.session_id) != consent_token
            or result.get("consentToken") != consent_token
        ):
            self.revoke_context(session.session_id, consent_token)
            raise TransportError(
                "trusted_consent_required",
                "context response token does not match an outstanding grant",
            )
        try:
            self._accept_context(
                session,
                {"event": "workspace_context", "evidence": result.get("evidence")},
                server_grant=grant,
            )
        finally:
            self.revoke_context(session.session_id, consent_token)

    def validate_live_readback(
        self,
        session: ExtensionSession,
        result: object,
        expected_state: dict[str, object],
    ) -> None:
        """Require a fresh, metadata-only readback after the user closes the file."""
        self.evict_expired_evidence()
        if not session.connected:
            raise TransportError("coding_session_unavailable", "the editor session is disconnected")
        if (
            not isinstance(result, dict)
            or set(result)
            != {
                "status",
                "workspaceFolders",
                "resourceUri",
                "documentOpen",
                "diskSha256",
                "observedAt",
            }
            or result.get("status") != "closed"
            or result.get("documentOpen") is not False
            or not isinstance(result.get("workspaceFolders"), list)
            or not isinstance(result.get("resourceUri"), str)
            or not isinstance(result.get("diskSha256"), str)
            or not isinstance(result.get("observedAt"), str)
        ):
            raise TransportError(
                "editor_readback_unavailable",
                "close the approved document before restricted fixture execution",
            )
        if result["resourceUri"] != expected_state.get("editor_uri"):
            raise TransportError(
                "coding_editor_precondition_changed", "the approved resource changed"
            )
        disk_hash = result["diskSha256"]
        if disk_hash != expected_state.get("disk_sha256") or disk_hash != expected_state.get(
            "buffer_sha256"
        ):
            raise TransportError(
                "coding_editor_precondition_changed",
                "the closed document disk no longer matches the approved clean buffer",
            )
        raw = {
            "session_id": session.session_id,
            "user_invoked": False,
            "source_consent": False,
            "include_diagnostics": False,
            "workspace_folders": result["workspaceFolders"],
            "active_editor_uri": result["resourceUri"],
            "document_version": expected_state.get("editor_revision"),
            "dirty": False,
            "line_ending": "lf",
            "encoding": "utf-8",
            "buffer_sha256": disk_hash,
            "disk_sha256": disk_hash,
            "source_truncated": False,
            "selection_truncated": False,
            "selection": None,
            "diagnostics": [],
            "observed_at": result["observedAt"],
        }
        try:
            evidence = validate_workspace_evidence(raw, registry=self.registry)
        except EvidenceError as exc:
            raise TransportError(exc.reason_code, "closed-resource evidence was refused") from exc
        expected = {
            "workspace_id": expected_state.get("workspace_id"),
            "resource_id": expected_state.get("resource_id"),
            "editor_uri": expected_state.get("editor_uri"),
            "document_version": expected_state.get("editor_revision"),
            "buffer_sha256": expected_state.get("buffer_sha256"),
            "disk_sha256": expected_state.get("disk_sha256"),
        }
        observed = {
            "workspace_id": evidence.workspace_id,
            "resource_id": evidence.active_resource_id,
            "editor_uri": evidence.active_editor_uri,
            "document_version": evidence.document_version,
            "buffer_sha256": evidence.buffer_sha256,
            "disk_sha256": evidence.disk_sha256,
        }
        if any(observed[key] != value for key, value in expected.items()):
            raise TransportError(
                "coding_editor_precondition_changed",
                "workspace or approved disk preconditions changed; prepare a fresh proposal",
            )
        try:
            observed_at = datetime.fromisoformat(result["observedAt"].replace("Z", "+00:00"))
        except ValueError as exc:
            raise TransportError("editor_readback_stale", "readback timestamp is invalid") from exc
        age = (datetime.now(UTC) - observed_at.astimezone(UTC)).total_seconds()
        if age < -5 or age > 30:
            raise TransportError(
                "editor_readback_stale", "the closed-resource readback is not fresh"
            )

    def context_for_proposal(
        self,
        session: ExtensionSession,
        *,
        observation_id: str,
        observation_revision: int,
        observation_digest: str,
    ) -> WorkspaceContextEvidence:
        self.evict_expired_evidence()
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
        self.evict_expired_evidence()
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
