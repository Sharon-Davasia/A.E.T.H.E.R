"""Trusted backend-hosted authenticated channel service.

Run as ``python -P -I -B -u -m aether.channel.service`` with an interpreter that
has the ``aether`` package installed (the backend project venv in development,
a bundled build in the future). ``-I`` implies ``-E`` (ignore ``PYTHON*``
environment variables, including ``PYTHONPATH`` and ``PYTHONHOME``) and ``-s``
(suppress user site-packages); ``-P`` (Python >= 3.11) removes the current
directory/script directory from ``sys.path``. Imports therefore resolve only
through the selected interpreter's own installation metadata. ``-I`` does not
prove every module physically resides in site-packages: an editable
development installation legitimately imports the AETHER source checkout
through an installed ``.pth``/editable finder. Development expects a trusted,
selected interpreter with a controlled editable or installed AETHER package;
packaged releases (future) must use a non-editable, verified package
installation with independent import-provenance and integrity verification as
required by the Master Specification. No uncontrolled ``PYTHONPATH``,
user-site or cwd injection exists at run time. This process is the single
trusted backend peer for the Electron desktop's authenticated channel at this
build stage. It performs the Stage 1 bootstrap (MAGIC, session id, per-launch
HMAC key, challenge) and speaks the same canonical-JSON envelope protocol; on
top of the Stage 1 ``demo.ping`` it additionally serves three narrow, typed
review operations backed by the real persisted task/plan store:

* ``review.get_preview``    — present the exact preview for one reviewable
  persisted PREVIEW_READY/AWAITING_APPROVAL task;
* ``review.record_outcome`` — record one exact bounded, non-authorizing audit
  outcome through ``PreviewReviewService``;
* ``review.get_outcome``    — read-only audit reconciliation of a previously
  submitted exact request (added so a lost acknowledgement can be confirmed).
  It never writes, never transitions state and never re-verifies a preview;
  it only reports what the persisted audit records already prove.

There is no generic privileged operation: unknown kinds terminate the session.
Storage initialization (FI-02A): the supported application database named
by ``AETHER_APP_DB`` (passed by Electron main for every build) opens via
``aether.channel.app_storage`` with the store's owner lock, private
permissions and active-schema-only migrations. The development review
database named by ``AETHER_REVIEW_DB`` is a dev-only seed mechanism; when
it is explicitly configured it takes precedence for the shared store.
When neither is usable, live operations answer ``composition_unavailable``
and review operations ``review_unavailable``; the ping path keeps working.

No operation here issues, stores, consumes or implies an ExactApprovalGrant;
every acknowledgement carries ``NON_AUTHORIZING_AUDIT_RECORD`` semantics.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import os
import platform
import re
import secrets
import sys
import threading
import time
from concurrent.futures import Future
from pathlib import Path
from typing import Any
from uuid import UUID

from aether.channel import protocol
from aether.channel.app_storage import (
    ACCEPTANCE_MODE_ENV,
    AcceptanceStorageError,
    fixture_layout,
    open_application_store,
    open_fixture_store,
)
from aether.channel.live_bridge import LiveBridge
from aether.channel.protocol import canonical
from aether.channel.review_bridge import ReviewBridge
from aether.coding.assistant import CodingAssistantError, CodingAssistantService
from aether.coding.bridge import CodingBridge
from aether.coding.contracts import RepositoryInspectionEvidence
from aether.coding.transport import CodingTransport
from aether.coding.workspace import EvidenceError, RepositoryInspector
from aether.core.composition import ActivationScope, CompositionUnavailable, TrustedComposition
from aether.core.persistence.sqlite_store import SQLiteTaskStore
from aether.model_gateway.base import ModelGateway

_PING_KIND = "demo.ping"
_GET_PREVIEW_KIND = "review.get_preview"
_RECORD_OUTCOME_KIND = "review.record_outcome"
_GET_OUTCOME_KIND = "review.get_outcome"

# Live workflow kinds (Phase 2 final integration), served by the trusted
# composition when it could be built; otherwise each answers a bounded
# `live.error` with reason `composition_unavailable`. There is no generic
# privileged operation: unknown kinds still terminate the session.
_PHASE3_KINDS = {
    "phase3.get_state": ("get_state", "phase3.state"),
    "phase3.get_lifecycle": ("get_lifecycle", "phase3.lifecycle"),
    "phase3.set_privacy": ("set_privacy", "phase3.state"),
    "phase3.search_apps": ("search_apps", "phase3.apps"),
    "phase3.inspect_window": ("inspect_window", "phase3.snapshot"),
    "phase3.preview_interaction": ("preview_fixture_interaction", "phase3.preview"),
    "phase3.approve_interaction": ("approve_fixture_interaction", "phase3.outcome"),
    "phase3.get_task": ("get_task_state", "phase3.task"),
    "phase3.pause_task": ("pause_task", "phase3.task"),
    "phase3.list_windows": ("list_windows", "phase3.windows"),
    "phase3.register_project": ("register_project", "phase3.project"),
    "phase3.check_project_context": ("check_project_context", "phase3.project"),
    "phase3.arm_project_context": ("arm_project_context", "phase3.project"),
    "phase3.cancel_project_context": ("cancel_project_context", "phase3.project"),
    "phase3.prepare_launch": ("prepare_launch", "phase3.prepared"),
    "phase3.prepare_activation": ("prepare_activation", "phase3.prepared"),
    "phase3.prepare_fixture": ("prepare_fixture_interaction", "phase3.prepared"),
    "phase3.preview_operation": ("preview_operation", "phase3.preview"),
    "phase3.approve_operation": ("approve_operation", "phase3.outcome"),
    "phase3.get_receipt": ("get_receipt", "phase3.receipt"),
    "phase3.cancel_task": ("cancel_task", "phase3.task"),
    "phase3.resume_task": ("resume_task", "phase3.task"),
}

_LIVE_KINDS = {
    "project.register": ("register_project", "project.registered"),
    "project.resolve": ("resolve_resource", "project.resolved"),
    "task.create": ("create_task", "task.created"),
    "task.plan": ("plan_task", "task.preview"),
    "task.planned_preview": ("get_planned_preview", "task.planned"),
    "fs.execute_read": ("execute_read", "fs.read_result"),
    "gesture.begin": ("begin_gesture", "gesture.challenge"),
    "gesture.submit": ("submit_gesture", "gesture.authorized"),
    "edit.execute": ("execute_edit", "edit.executed"),
    "coding.approval.cancel": ("cancel_coding_approvals", "coding.approval.cancelled"),
    "edit.receipt": ("get_receipt", "edit.receipt"),
}


def _hello(session: str, challenge: str, key: bytes) -> dict[str, object]:
    envelope: dict[str, object] = {
        "v": protocol.PROTOCOL,
        "session": session,
        "direction": "child-to-parent",
        "seq": 0,
        "nonce": secrets.token_hex(16),
        "timestamp": int(time.time() * 1000),
        "requestId": protocol.HELLO_REQUEST_ID,
        "kind": "channel.hello",
        "payload": {
            "challenge": challenge,
            "protocol": protocol.PROTOCOL,
            "pythonVersion": platform.python_version(),
        },
    }
    return protocol.signed(envelope, key)


def _response(
    kind: str,
    *,
    session: str,
    seq: int,
    request_id: str,
    payload: dict[str, object],
    key: bytes,
) -> dict[str, object]:
    envelope: dict[str, object] = {
        "v": protocol.PROTOCOL,
        "session": session,
        "direction": "child-to-parent",
        "seq": seq,
        "nonce": secrets.token_hex(16),
        "timestamp": int(time.time() * 1000),
        "requestId": request_id,
        "kind": kind,
        "payload": payload,
    }
    return protocol.signed(envelope, key)


def _emit_bounded(envelope: dict[str, object]) -> None:
    """Write one frame, enforcing the channel bound on the serialized body."""

    body = canonical(envelope)
    if not 2 <= len(body) <= protocol.MAX_FRAME:
        raise ValueError("frame size outside bounds")
    sys.stdout.buffer.write(len(body).to_bytes(4, "big") + body)
    sys.stdout.buffer.flush()


def _error_payload(reason: str) -> dict[str, object]:
    return {"reason": reason}


_GIT_BASENAMES = {"git", "git.exe"}


def _trusted_git_executable(
    env: dict[str, str], *, candidates: list[str] | None = None
) -> str | None:
    """Resolve Git from an explicitly validated trusted path only.

    The controlled backend is launched by Electron with a sanitized
    PATH (runtime dir + System32 on Windows) that intentionally
    excludes the normal Git installation directory, so invoking
    ``git`` by name cannot work and must not be attempted: a PATH
    lookup would also let any directory on that PATH supply the
    executable. Resolution therefore uses, in order:

    1. ``AETHER_GIT_EXECUTABLE`` when the trusted main process
       forwarded an owner-set absolute path — it must be absolute,
       name ``git``/``git.exe`` and be an existing regular file;
       an explicitly configured but invalid path denies resolution
       outright (no silent fallback).
    2. Fixed well-known installation locations (Program Files /
       per-user Git for Windows; ``/usr/bin/git`` etc. elsewhere),
       each validated the same way.

    Returns the validated absolute path or None (unverifiable).
    """
    from pathlib import Path as _Path

    def _valid(value: str) -> str | None:
        try:
            path = _Path(value)
            if not path.is_absolute() or path.name.casefold() not in _GIT_BASENAMES:
                return None
            if not path.is_file():
                return None
            return str(path)
        except Exception:
            return None

    explicit = env.get("AETHER_GIT_EXECUTABLE")
    if explicit:
        return _valid(explicit)
    if candidates is None:
        import os as _os
        import sys as _sys

        if _sys.platform == "win32":
            # The backend child may run with a deliberately stripped
            # environment (no USERPROFILE/HOME): home resolution must
            # never raise here, and the service-level env mapping is
            # consulted before the process environment.
            local_app_data = env.get("LOCALAPPDATA") or _os.environ.get("LOCALAPPDATA") or ""
            user_profile = env.get("USERPROFILE") or _os.environ.get("USERPROFILE") or ""
            roots = [
                env.get("PROGRAMFILES") or _os.environ.get("PROGRAMFILES", r"C:\Program Files"),
                env.get("PROGRAMFILES(X86)")
                or _os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"),
            ]
            if user_profile:
                roots.append(str(_Path(user_profile) / "AppData" / "Local" / "Programs"))
            candidates = [str(_Path(root) / "Git" / "cmd" / "git.exe") for root in roots] + [
                str(_Path(root) / "Git" / "bin" / "git.exe") for root in roots
            ]
            if local_app_data:
                candidates.append(
                    str(_Path(local_app_data) / "Programs" / "Git" / "cmd" / "git.exe")
                )
        else:
            candidates = ["/usr/bin/git", "/usr/local/bin/git", "/bin/git"]
    for candidate in candidates:
        resolved = _valid(candidate)
        if resolved is not None:
            return resolved
    return None


def _controlled_phase3_composition(env: dict[str, str], gesture_key: bytes):  # type: ignore[no-untyped-def]
    """A01 trusted startup path: explicit controlled-entry marker +
    owner authorization artifact. Ordinary startup never takes this
    path (it has no marker and no artifact). Any failure raises and
    the process refuses to start; there is no fallback storage."""
    import subprocess
    from pathlib import Path as _Path

    if env.get("_CONTROLLED_ENTRY") != "acceptance":
        return None
    artifact = env.get("AETHER_PHASE3_AUTHORIZATION")
    if not artifact:
        from aether.core.apps.acceptance_startup import StartupDenied

        raise StartupDenied("controlled_startup_artifact_missing")
    git_executable = _trusted_git_executable(env)
    try:
        commit = (
            subprocess.run(
                [git_executable, "rev-parse", "HEAD"],
                cwd=_Path(__file__).resolve().parents[2],
                capture_output=True,
                text=True,
                check=False,
                timeout=10,
            ).stdout.strip()
            if git_executable is not None
            else ""
        )
    except Exception:
        commit = ""
    from aether.core.apps.acceptance_startup import ControlledAcceptanceAuthorization
    from aether.core.apps.composition import Phase3Composition

    authorization = ControlledAcceptanceAuthorization.load(_Path(artifact))
    if not commit:
        from aether.core.apps.acceptance_startup import StartupDenied

        raise StartupDenied("approved_commit_unverifiable")
    # The gesture secret is the actual independent per-launch secret
    # from the authenticated Electron bootstrap — never derived from
    # the authorization artifact, session id or environment.
    platform = None
    if env.get("AETHER_PHASE3_PLATFORM") == "fake-windows":
        # Test-harness platform boundary only: raw Windows-API fakes
        # feed the identical provider construction path. It enables
        # no native capability and is never set by the desktop app.
        from aether.adapters.windows.fake_windows import build_fake_seams
        from aether.core.apps.composition import build_native_platform

        platform = build_native_platform(authorization, seams=build_fake_seams())
    # Startup order matters: the authorization artifact's isolated
    # storage is selected here — before any real-user store exists
    # (ordinary storage is opened only after this returns).
    return Phase3Composition.native(
        authorization=authorization,
        current_commit=commit,
        storage_dir=authorization.storage_path,
        gesture_key=gesture_key,
        platform=platform,
    )


def _simulated_phase3_bridge(env: dict[str, str], gesture_key: bytes):  # type: ignore[no-untyped-def]
    """Build the simulated composition for integration tests, or None."""
    import uuid as _uuid
    from datetime import UTC, datetime, timedelta
    from pathlib import Path as _Path

    storage = env.get("AETHER_PHASE3_STORAGE")
    if not storage:
        return None
    try:
        from aether.core.apps.composition import Phase3Composition
        from aether.core.apps.fixture import FixtureApp
        from aether.core.contracts.app_window import (
            ApplicationRecord,
            DiscoverySource,
            LaunchMethod,
            location_identity_digest,
            registration_app_id,
        )
        from aether.core.persistence.acceptance_storage import (
            OwnerAcceptanceAuthorization,
            open_acceptance_store,
        )

        now = datetime.now(UTC)
        store = open_acceptance_store(
            _Path(storage),
            authorization=OwnerAcceptanceAuthorization(
                decision_reference="simulated-acceptance-test",
                storage_id=str(_uuid.uuid4()),
                expires_at=now + timedelta(hours=1),
            ),
            now=now,
        )
        exe = "C:\\Fake\\AETHERFixture.exe"
        record = ApplicationRecord(
            app_id=registration_app_id(
                display_name="AETHER Fixture",
                executable_identity=exe,
                launch_method=LaunchMethod.APPROVED_EXECUTABLE,
            ),
            display_name="AETHER Fixture",
            launch_method=LaunchMethod.APPROVED_EXECUTABLE,
            executable_identity=exe,
            location_digest=location_identity_digest(exe),
            discovery_source=DiscoverySource.FAKE_FIXTURE,
            discovered_at=now,
            fresh_until=now + timedelta(hours=2),
        )
        composition = Phase3Composition.simulated(
            store=store, fixture=FixtureApp(), fixture_record=record, gesture_key=gesture_key
        )
        return composition.bridge
    except Exception:
        return None


class _CodingTransportHost:
    """Lazily start coding transport and scoped local proposal services."""

    def __init__(
        self,
        bridge: CodingBridge,
        composition: TrustedComposition,
        *,
        model_gateway: ModelGateway | None = None,
    ) -> None:
        from aether.channel.coding_runtime import CodingModelRuntime

        self._bridge = bridge
        self._composition = composition
        self._model_runtime = CodingModelRuntime(model_gateway)
        self._thread = threading.Thread(
            target=self._thread_main, name="aether-vscode-transport", daemon=True
        )
        self._ready = threading.Event()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._transport: CodingTransport | None = None
        self._startup_error: str | None = None
        self._repository_inspections: dict[
            str, tuple[str, str, dict[str, object], float, str, int, str]
        ] = {}
        self._authorized_repository_evidence: dict[
            str, tuple[str, str, dict[str, object], float, str, int, str]
        ] = {}
        self._thread.start()
        if not self._ready.wait(5):
            self._startup_error = "coding_transport_start_timeout"

    def _thread_main(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        maintenance = loop.create_task(self._eviction_loop())
        self._ready.set()
        loop.run_forever()
        maintenance.cancel()
        if self._transport is not None:
            loop.run_until_complete(self._transport.stop())
        loop.run_until_complete(asyncio.gather(maintenance, return_exceptions=True))
        loop.close()

    async def _eviction_loop(self) -> None:
        while True:
            await asyncio.sleep(15)
            self._bridge.evict_expired_evidence()

    def create_pairing_code(self) -> dict[str, object]:
        loop = self._loop
        if loop is None or self._startup_error is not None:
            return {
                "status": "unavailable",
                "reason": self._startup_error or "coding_transport_unavailable",
            }

        async def create() -> dict[str, object]:
            if self._transport is None:
                transport = CodingTransport(self._bridge)
                try:
                    await transport.start()
                except Exception:
                    return {"status": "unavailable", "reason": "coding_transport_bind_failed"}
                self._transport = transport
            try:
                code = self._transport.create_pairing_code()
            except Exception:
                return {"status": "unavailable", "reason": "pairing_capacity"}
            expires_at = self._transport.pairing_expires_at(code)
            if expires_at is None:
                return {"status": "unavailable", "reason": "pairing_expiry_unavailable"}
            return {
                "status": "ready",
                "pairingCode": code,
                "port": 47652,
                "expiresAt": expires_at.isoformat(),
            }

        future: Future[dict[str, object]] = asyncio.run_coroutine_threadsafe(create(), loop)
        try:
            return future.result(timeout=10)
        except Exception:
            return {"status": "unavailable", "reason": "coding_transport_start_failed"}

    def cancel_pairing_code(self, code: str) -> dict[str, object]:
        loop = self._loop
        if loop is None or not loop.is_running():
            return {"status": "unavailable", "reason": "coding_transport_unavailable"}

        async def cancel() -> bool:
            return self._transport.cancel_pairing_code(code) if self._transport else False

        future = asyncio.run_coroutine_threadsafe(cancel(), loop)
        try:
            return {"status": "cancelled" if future.result(timeout=5) else "expired"}
        except Exception:
            return {"status": "unavailable", "reason": "pairing_cancel_failed"}

    def context_sessions(self) -> dict[str, object]:
        loop = self._loop
        if loop is None or not loop.is_running():
            return {"status": "unavailable", "sessions": []}

        async def list_sessions() -> list[dict[str, object]]:
            if self._transport is None:
                return []
            return self._bridge.context_sessions(self._transport.sessions())

        future = asyncio.run_coroutine_threadsafe(list_sessions(), loop)
        try:
            return {"status": "ready", "sessions": future.result(timeout=5)}
        except Exception:
            return {"status": "unavailable", "sessions": []}

    def authorize_context(
        self,
        session_id: str,
        observation_id: str,
        observation_revision: int,
        observation_digest: str,
        include_source: bool,
        include_diagnostics: bool,
    ) -> dict[str, object]:
        loop = self._loop
        if loop is None or not loop.is_running():
            return {"status": "unavailable", "reason": "coding_transport_unavailable"}

        consent_token_ref: list[str] = []

        async def authorize_and_collect() -> dict[str, object]:
            if self._transport is None:
                return {"status": "unavailable", "reason": "coding_transport_unavailable"}
            session = self._transport.session(session_id)
            grant = self._bridge.authorize_context(
                session,
                observation_id=observation_id,
                observation_revision=observation_revision,
                observation_digest=observation_digest,
                include_source=include_source,
                include_diagnostics=include_diagnostics,
            )
            consent_token = str(grant["consentToken"])
            consent_token_ref.append(consent_token)
            try:
                request = self._bridge.server_context_request(
                    session,
                    consent_token=consent_token,
                    observation_id=observation_id,
                    observation_revision=observation_revision,
                    observation_digest=observation_digest,
                    include_source=include_source,
                    include_diagnostics=include_diagnostics,
                )
                response = await self._transport.call(
                    session_id, "coding.editor.context", request, timeout=20.0
                )
                self._bridge.accept_server_context(session, response, consent_token=consent_token)
            except BaseException:
                self._bridge.revoke_context(session_id, consent_token)
                raise
            current = self._bridge.context_sessions((session,))
            fresh = current[0] if current else {}
            return {
                "status": "authorized",
                "observationId": fresh.get("observationId"),
                "observationRevision": fresh.get("observationRevision"),
                "observationDigest": fresh.get("observationDigest"),
                "includeSource": include_source,
                "includeDiagnostics": include_diagnostics,
            }

        future = asyncio.run_coroutine_threadsafe(authorize_and_collect(), loop)
        try:
            return future.result(timeout=30)
        except TimeoutError:
            future.cancel()
            if consent_token_ref:
                self._bridge.revoke_context(session_id, consent_token_ref[0])
            return {"status": "unavailable", "reason": "context_collection_timeout"}
        except Exception:
            future.cancel()
            if consent_token_ref:
                self._bridge.revoke_context(session_id, consent_token_ref[0])
            return {"status": "unavailable", "reason": "context_collection_refused"}

    def authorize_source_resources(
        self, session_id: str, resource_ids: tuple[str, ...]
    ) -> dict[str, object]:
        loop = self._loop
        if loop is None or not loop.is_running():
            return {"status": "unavailable", "reason": "coding_transport_unavailable"}

        async def authorize() -> dict[str, object]:
            if self._transport is None:
                return {"status": "unavailable", "reason": "coding_transport_unavailable"}
            session = self._transport.session(session_id)
            sources = self._bridge.issue_source_contexts(session, resource_ids)
            return {
                "status": "authorized",
                "sources": [
                    {"resourceRef": item.resource_ref, "resourceId": item.resource_id}
                    for item in sources
                ],
            }

        future = asyncio.run_coroutine_threadsafe(authorize(), loop)
        try:
            return future.result(timeout=10)
        except Exception as exc:
            future.cancel()
            reason = getattr(exc, "reason_code", "source_consent_refused")
            return {"status": "unavailable", "reason": str(reason)[:64]}

    def inspect_repository(
        self, session_id: str, root_id: str
    ) -> dict[str, object]:
        """Inspect one explicitly selected registered Git root, read-only."""
        try:
            parsed_root = UUID(root_id)
        except ValueError:
            return {"status": "unavailable", "reason": "repository_root_invalid"}
        loop = self._loop
        if loop is None or not loop.is_running():
            return {"status": "unavailable", "reason": "coding_transport_unavailable"}

        async def inspect() -> dict[str, object]:
            if self._transport is None:
                raise CodingAssistantError("coding_transport_unavailable", "pair the companion first")
            session = self._transport.session(session_id)
            self._bridge.validate_repository_scope(session, parsed_root)
            observation = self._bridge.current_observation(session)
            git_executable = _trusted_git_executable(dict(os.environ))
            if git_executable is None:
                raise EvidenceError("git_executable_unverified", "no trusted Git installation is configured")
            executable_digest = hashlib.sha256(Path(git_executable).read_bytes()).hexdigest()
            inspector = RepositoryInspector(
                registry=self._composition.registry,
                root_id=parsed_root,
                executable=git_executable,
                executable_sha256=executable_digest,
                timeout_seconds=10.0,
                max_output_bytes=12_288,
                max_entries=100,
            )
            status = inspector.status()
            diff = inspector.diff()
            if status.executable_sha256 != diff.executable_sha256:
                raise EvidenceError("git_executable_changed", "the Git executable changed during inspection")
            evidence = RepositoryInspectionEvidence(
                root_id=str(parsed_root),
                executable_sha256=status.executable_sha256,
                status_return_code=status.return_code,
                status_text=status.stdout,
                status_stderr=status.stderr,
                status_duration_ms=status.duration_ms,
                diff_return_code=diff.return_code,
                diff_text=diff.stdout,
                diff_stderr=diff.stderr,
                diff_duration_ms=diff.duration_ms,
            ).model_dump(mode="json")
            inspection_ref = secrets.token_hex(16)
            self._repository_inspections[inspection_ref] = (
                session_id,
                str(parsed_root),
                evidence,
                time.monotonic() + 180.0,
                observation.observation_id,
                observation.revision,
                observation.digest,
            )
            return {"status": "ready", "inspectionRef": inspection_ref, "evidence": evidence}

        future = asyncio.run_coroutine_threadsafe(inspect(), loop)
        try:
            return future.result(timeout=25)
        except TimeoutError:
            future.cancel()
            return {"status": "unavailable", "reason": "repository_inspection_timeout"}
        except Exception as exc:
            reason = getattr(exc, "reason_code", "repository_inspection_refused")
            return {"status": "unavailable", "reason": str(reason)[:64]}

    def authorize_repository_inclusion(
        self, session_id: str, inspection_ref: str
    ) -> dict[str, object]:
        """Consume reviewed evidence after a separate trusted-UI consent."""
        row = self._repository_inspections.pop(inspection_ref, None)
        if row is None:
            return {"status": "unavailable", "reason": "repository_inspection_expired"}
        (
            bound_session,
            root_id,
            evidence,
            expires,
            observation_id,
            observation_revision,
            observation_digest,
        ) = row
        if bound_session != session_id or time.monotonic() >= expires:
            return {"status": "unavailable", "reason": "repository_inspection_expired"}
        repository_ref = secrets.token_hex(16)
        self._authorized_repository_evidence[repository_ref] = (
            session_id,
            root_id,
            evidence,
            time.monotonic() + 120.0,
            observation_id,
            observation_revision,
            observation_digest,
        )
        return {"status": "authorized", "repositoryRef": repository_ref}

    def _consume_repository_evidence(
        self,
        session_id: str,
        refs: tuple[str, ...],
        observation_id: str,
        observation_revision: int,
        observation_digest: str,
    ) -> tuple[dict[str, object], ...]:
        if len(refs) > 1:
            raise CodingAssistantError("repository_evidence_limit", "one reviewed repository context is permitted")
        result: list[dict[str, object]] = []
        for ref in refs:
            row = self._authorized_repository_evidence.pop(ref, None)
            if (
                row is None
                or row[0] != session_id
                or time.monotonic() >= row[3]
                or row[4] != observation_id
                or row[5] != observation_revision
                or row[6] != observation_digest
            ):
                raise CodingAssistantError("repository_evidence_expired", "reviewed repository evidence expired or the editor context changed")
            result.append(row[2])
        return tuple(result)

    def propose_coding_goal(
        self,
        *,

        goal: str,
        session_id: str,
        observation_id: str,
        observation_revision: int,
        observation_digest: str,
        source_refs: tuple[str, ...] = (),
        repository_refs: tuple[str, ...] = (),
    ) -> tuple[dict[str, object], dict[str, bytes]] | dict[str, object]:
        loop = self._loop
        if loop is None or self._startup_error is not None or not loop.is_running():
            return {"status": "unavailable", "reason": "coding_transport_unavailable"}

        async def propose() -> tuple[dict[str, object], dict[str, bytes]]:
            if self._transport is None:
                raise CodingAssistantError("coding_session_unavailable", "pair the companion first")
            session = self._transport.session(session_id)
            evidence = self._bridge.context_for_proposal(
                session,
                observation_id=observation_id,
                observation_revision=observation_revision,
                observation_digest=observation_digest,
            )

            def context_is_current() -> bool:
                transport = self._transport
                if transport is None:
                    return False
                try:
                    current_session = transport.session(session_id)
                    self._bridge.context_for_proposal(
                        current_session,
                        observation_id=observation_id,
                        observation_revision=observation_revision,
                        observation_digest=observation_digest,
                    )
                    return True
                except Exception:
                    return False

            gateway = await self._model_runtime.gateway()
            assistant = CodingAssistantService(
                gateway,
                store=self._composition.store,
                registry=self._composition.registry,
                narratives=self._composition.narratives,
                clock=self._composition.clock,
            )
            additional_sources = (
                self._bridge.consume_source_contexts(session, source_refs) if source_refs else ()
            )
            repository_evidence = self._consume_repository_evidence(
                session_id,
                repository_refs,
                observation_id,
                observation_revision,
                observation_digest,
            )
            task_id, _preview, explanation, model_id = await assistant.propose(
                goal=goal,
                session_id=session_id,
                evidence_raw=evidence,
                include_source=True,
                additional_sources=additional_sources,
                repository_evidence=repository_evidence,
                context_is_current=context_is_current,
            )
            if not context_is_current():
                assistant.cancel_proposal(task_id, reason="coding_context_stale")
                raise CodingAssistantError(
                    "coding_context_stale", "the editor observation changed before publication"
                )
            post_images = assistant.take_post_images(task_id)
            return (
                {
                    "status": "ready",
                    "taskId": str(task_id),
                    "explanation": explanation,
                    "modelId": model_id,
                },
                post_images,
            )

        future = asyncio.run_coroutine_threadsafe(propose(), loop)
        try:
            return future.result(timeout=180)
        except TimeoutError:
            future.cancel()
            return {"status": "unavailable", "reason": "coding_proposal_timeout"}
        except CodingAssistantError as exc:
            return {"status": "unavailable", "reason": exc.reason_code}
        except Exception as exc:
            reason = getattr(exc, "reason_code", "coding_proposal_failed")
            return {"status": "unavailable", "reason": str(reason)[:64]}

    def verify_execution_editor(self, payload: object) -> dict[str, object]:
        """Perform authenticated metadata-only live readback for coding plans."""
        if not isinstance(payload, dict) or set(payload) not in ({"taskId"}, {"taskId", "stepId"}):
            return {"status": "unavailable", "reason": "invalid_request"}
        try:
            task_id = UUID(str(payload["taskId"]))
            task = self._composition.store.get_task(task_id)
            plan = self._composition.store.get_plan(task_id, int(task.plan_revision))
            raw_step_id = payload.get("stepId")
            if len(plan.steps) > 1 and not isinstance(raw_step_id, str):
                return {"status": "unavailable", "reason": "coding_step_required"}
            step = next(
                (item for item in plan.steps if str(item.step_id) == raw_step_id),
                plan.steps[0] if raw_step_id is None and len(plan.steps) == 1 else None,
            )
            if step is None:
                return {"status": "unavailable", "reason": "coding_step_unavailable"}
            state = step.expected_state
            if "extension_session_id" not in state:
                return {"status": "not_coding"}
            required = {
                "extension_session_id",
                "workspace_id",
                "resource_id",
                "editor_uri",
                "editor_revision",
                "buffer_sha256",
                "disk_sha256",
            }
            if not required <= set(state) or not isinstance(state.get("extension_session_id"), str):
                return {"status": "unavailable", "reason": "coding_plan_scope_invalid"}
            session_id = str(state["extension_session_id"])
        except Exception:
            return {"status": "unavailable", "reason": "coding_plan_unavailable"}

        loop = self._loop
        if loop is None or not loop.is_running():
            return {"status": "unavailable", "reason": "coding_transport_unavailable"}

        async def readback() -> None:
            transport = self._transport
            if transport is None:
                raise CodingAssistantError("coding_session_unavailable", "pair the companion first")
            session = transport.session(session_id)
            response = await transport.call(
                session_id,
                "coding.editor.readback",
                {
                    "resourceId": state["resource_id"],
                    "editorUri": state["editor_uri"],
                    "workspaceId": state["workspace_id"],
                    "documentVersion": state["editor_revision"],
                    "bufferSha256": state["buffer_sha256"],
                    "diskSha256": state["disk_sha256"],
                },
                timeout=10.0,
            )
            self._bridge.validate_live_readback(session, response, state)

        future = asyncio.run_coroutine_threadsafe(readback(), loop)
        try:
            future.result(timeout=12)
            return {"status": "verified"}
        except TimeoutError:
            future.cancel()
            return {"status": "unavailable", "reason": "editor_readback_timeout"}
        except Exception as exc:
            future.cancel()
            return {
                "status": "unavailable",
                "reason": getattr(exc, "reason_code", "coding_editor_precondition_changed"),
            }

    def close(self) -> None:
        loop = self._loop
        if loop is not None and loop.is_running():
            with contextlib.suppress(Exception):
                asyncio.run_coroutine_threadsafe(self._model_runtime.close(), loop).result(
                    timeout=10
                )
            loop.call_soon_threadsafe(loop.stop)
        self._thread.join(timeout=5)


def main(env_override: dict[str, str] | None = None) -> int:
    # Bootstrap (private stdin pipe, written once by Electron main):
    # MAGIC | 16B session id | 32B channel HMAC key | 32B challenge |
    # 32B gesture key. The gesture key is an independent per-launch secret
    # (Decision A): cryptographically separated from the channel key, held
    # only by main and this child, never logged or persisted.
    bootstrap = protocol.read_exact(sys.stdin.buffer, len(protocol.MAGIC) + 16 + 32 + 32 + 32)
    if bootstrap[: len(protocol.MAGIC)] != protocol.MAGIC:
        raise ValueError("invalid startup bootstrap")
    offset = len(protocol.MAGIC)
    session = bootstrap[offset : offset + 16].hex()
    key = bootstrap[offset + 16 : offset + 48]
    challenge = bootstrap[offset + 48 : offset + 80].hex()
    gesture_key = bootstrap[offset + 80 : offset + 112]

    env = dict(env_override if env_override is not None else os.environ)
    # Controlled-activation acceptance launches (AETHER_ACCEPTANCE_MODE
    # =fixture) run ONLY against explicitly configured fixture storage:
    # an invalid or missing fixture configuration refuses startup here
    # (no hello is emitted, the backend never becomes ready) instead of
    # falling back to the real application database, and a development
    # review seed cannot redirect the launch.
    app_store: SQLiteTaskStore | None
    fixture_project_root: Path | None = None
    if env.get(ACCEPTANCE_MODE_ENV) == "fixture":
        try:
            # Canonical fixture layout is validated BEFORE storage is
            # opened or Activation B is enabled; an invalid layout
            # refuses startup outright.
            fixture_project_root = fixture_layout(env).project_dir
            app_store = open_fixture_store(env)
        except AcceptanceStorageError:
            return 3
        bridge = None
    elif env.get("_CONTROLLED_ENTRY") == "acceptance":
        # Controlled startup selects isolated acceptance storage
        # first: no review bridge and no real-user application store
        # is opened in this mode at all.
        bridge = None
        app_store = None
    else:
        bridge = ReviewBridge.from_env(env)
        # FI-02A: the supported application store (AETHER_APP_DB, passed by
        # Electron main for every build) initializes the trusted composition
        # independently of the development review seed. The review seed —
        # when explicitly configured — keeps precedence for the store the
        # composition shares, exactly as before; otherwise the application
        # store is used. Misconfiguration fails closed to no composition.
        app_store = None if bridge is not None else open_application_store(env)
    composition = None
    live_bridge = None
    coding_host: _CodingTransportHost | None = None
    # CP7: the Phase 3 surface is constructed disabled in ordinary
    # operation (no native providers are wired here); a reviewed
    # activation decision supplies a wired surface separately.
    from aether.channel.phase3_bridge import Phase3Bridge, Phase3Surface

    phase3_bridge = Phase3Bridge(Phase3Surface.disabled())
    phase3_composition = None
    if env.get("_CONTROLLED_ENTRY") == "acceptance":
        phase3_composition = _controlled_phase3_composition(env, gesture_key)
        phase3_bridge = phase3_composition.bridge
    # G01/G02 simulated acceptance (automated integration tests only):
    # an explicit test-harness launch may request the *simulated*
    # composition, which uses fake platform providers and isolated
    # acceptance storage. Ordinary launches never set this, native
    # providers are never constructed here, and this is not an
    # owner-side activation mechanism.
    if env.get("AETHER_PHASE3_SIMULATED") == "simulated-acceptance":
        phase3_bridge = _simulated_phase3_bridge(env, gesture_key) or phase3_bridge
    # Hello is emitted only after storage resolution: an acceptance
    # launch with invalid fixture storage exits above without ever
    # becoming ready.
    _emit_bounded(_hello(session, challenge, key))
    composition_store = bridge.store if bridge is not None else app_store
    if composition_store is not None:
        try:
            # Activation B: only a validated acceptance-fixture launch
            # carries a controlled-activation scope (production-trusted
            # issuance bounded to the fixture root). Ordinary launches
            # pass no scope and remain issuance-disabled.
            activation_scope = None
            if fixture_project_root is not None:
                activation_scope = ActivationScope(project_root=fixture_project_root)
            composition = TrustedComposition.build(
                store=composition_store,
                gesture_key=gesture_key,
                activation_scope=activation_scope,
            )
            live_bridge = LiveBridge(composition)
            fixture_gateway = None
            if (
                fixture_project_root is not None
                and env.get("AETHER_CODING_ACCEPTANCE_MODEL") == "fixed-answer-fixture-v1"
            ):
                from aether.coding.fixture_model import FixedAnswerFixtureGateway

                fixture_gateway = FixedAnswerFixtureGateway()
            coding_host = _CodingTransportHost(
                CodingBridge(composition.registry), composition, model_gateway=fixture_gateway
            )
        except CompositionUnavailable:
            # Fail closed for the trusted-execution tier only; the audit-only
            # review surface is independent and keeps working.
            composition = None
            live_bridge = None
    try:
        inbound_seen: set[str] = set()
        inbound_seq = 1
        outbound_seq = 1
        seen_requests: set[str] = set()
        while True:
            raw = protocol.read_frame(sys.stdin.buffer)
            if raw is None:
                break
            request = protocol.validate(
                raw,
                key=key,
                session=session,
                seq=inbound_seq,
                direction="parent-to-child",
                seen_nonces=inbound_seen,
            )
            inbound_seq += 1
            request_id = str(request["requestId"])
            if request_id in seen_requests:
                raise ValueError("duplicate request identifier")
            seen_requests.add(request_id)
            if len(seen_requests) > 4096:
                raise ValueError("session request capacity exceeded")
            kind = str(request["kind"])
            payload: Any = request["payload"]

            if kind == _PING_KIND:
                if payload != {"text": "synthetic-only"}:
                    raise ValueError("unsupported synthetic channel message")
                response_kind = "demo.pong"
                response_payload: dict[str, object] = {"text": "synthetic-only"}
            elif kind == _GET_PREVIEW_KIND:
                if bridge is None:
                    response_payload = {"status": "unavailable", "reason": "review_unavailable"}
                else:
                    response_payload = bridge.get_preview_payload(payload)
                response_kind = "review.preview"
            elif kind == _RECORD_OUTCOME_KIND:
                if bridge is None:
                    response_kind = "review.error"
                    response_payload = _error_payload("review_unavailable")
                else:
                    acknowledgement, reason = bridge.record_outcome(payload)
                    if acknowledgement is not None:
                        response_kind = "review.outcome"
                        response_payload = acknowledgement
                    else:
                        response_kind = "review.error"
                        response_payload = _error_payload(reason or "review_unavailable")
            elif kind == _GET_OUTCOME_KIND:
                if bridge is None:
                    response_kind = "review.error"
                    response_payload = _error_payload("review_unavailable")
                else:
                    acknowledgement, reason = bridge.get_outcome(payload)
                    if acknowledgement is not None:
                        response_kind = "review.outcome"
                        response_payload = acknowledgement
                    else:
                        response_kind = "review.error"
                        response_payload = _error_payload(reason or "review_unavailable")
            elif kind in _PHASE3_KINDS:
                method_name, success_kind = _PHASE3_KINDS[kind]
                result = getattr(phase3_bridge, method_name)(payload)
                if result.get("status") == "unavailable":
                    response_kind = "phase3.error"
                    response_payload = _error_payload(str(result.get("reason")))
                else:
                    response_kind = success_kind
                    response_payload = result
            elif kind in _LIVE_KINDS:
                method_name, success_kind = _LIVE_KINDS[kind]
                if live_bridge is None:
                    response_kind = "live.error"
                    response_payload = _error_payload("composition_unavailable")
                else:
                    if kind == "edit.execute" and coding_host is not None:
                        precondition = coding_host.verify_execution_editor(payload)
                        if precondition.get("status") == "unavailable":
                            result = live_bridge.invalidate_coding_execution(
                                payload,
                                reason=str(
                                    precondition.get("reason", "coding_editor_precondition_changed")
                                ),
                            )
                        else:
                            result = getattr(live_bridge, method_name)(payload)
                    else:
                        result = getattr(live_bridge, method_name)(payload)
                    if result.get("status") == "unavailable":
                        response_kind = "live.error"
                        response_payload = _error_payload(str(result.get("reason")))
                    else:
                        response_kind = success_kind
                        response_payload = result
            elif kind == "coding.pairing.create":
                if payload != {}:
                    raise ValueError("coding pairing request must be empty")
                if coding_host is None:
                    response_kind = "coding.pairing"
                    response_payload = {
                        "status": "unavailable",
                        "reason": "composition_unavailable",
                    }
                else:
                    response_kind = "coding.pairing"
                    response_payload = coding_host.create_pairing_code()
            elif kind == "coding.pairing.cancel":
                code = payload.get("pairingCode")
                if (
                    set(payload) != {"pairingCode"}
                    or not isinstance(code, str)
                    or not re.fullmatch(r"[a-f0-9]{32}", code)
                ):
                    raise ValueError("pairing cancellation request is invalid")
                response_kind = "coding.pairing.cancelled"
                response_payload = (
                    coding_host.cancel_pairing_code(code) if coding_host else {"status": "expired"}
                )
            elif kind == "coding.context.sessions":
                if payload:
                    raise ValueError("context session listing does not accept arguments")
                response_kind = "coding.context.sessions"
                response_payload = (
                    coding_host.context_sessions()
                    if coding_host
                    else {"status": "unavailable", "sessions": []}
                )
            elif kind == "coding.context.authorize":
                session_id = payload.get("sessionId")
                observation_id = payload.get("observationId")
                observation_revision = payload.get("observationRevision")
                observation_digest = payload.get("observationDigest")
                include_source = payload.get("includeSource")
                include_diagnostics = payload.get("includeDiagnostics")
                if (
                    set(payload)
                    != {
                        "sessionId",
                        "observationId",
                        "observationRevision",
                        "observationDigest",
                        "includeSource",
                        "includeDiagnostics",
                    }
                    or not isinstance(session_id, str)
                    or not re.fullmatch(r"[a-f0-9]{32}", session_id)
                    or not isinstance(observation_id, str)
                    or not re.fullmatch(r"[a-f0-9]{32}", observation_id)
                    or type(observation_revision) is not int
                    or observation_revision < 1
                    or not isinstance(observation_digest, str)
                    or not re.fullmatch(r"[a-f0-9]{64}", observation_digest)
                    or type(include_source) is not bool
                    or type(include_diagnostics) is not bool
                ):
                    raise ValueError("context authorization request is invalid")
                response_kind = "coding.context.authorized"
                response_payload = (
                    coding_host.authorize_context(
                        session_id,
                        observation_id,
                        observation_revision,
                        observation_digest,
                        include_source,
                        include_diagnostics,
                    )
                    if coding_host
                    else {"status": "unavailable", "reason": "composition_unavailable"}
                )
            elif kind == "coding.sources.authorize":
                session_id = payload.get("sessionId")
                resource_ids = payload.get("resourceIds")
                if (
                    set(payload) != {"sessionId", "resourceIds"}
                    or not isinstance(session_id, str)
                    or not re.fullmatch(r"[a-f0-9]{32}", session_id)
                    or not isinstance(resource_ids, list)
                    or not 1 <= len(resource_ids) <= 16
                    or any(
                        not isinstance(resource_id, str)
                        or not re.fullmatch(r"file:[0-9a-f-]{36}", resource_id)
                        for resource_id in resource_ids
                    )
                    or len(set(resource_ids)) != len(resource_ids)
                ):
                    raise ValueError("source authorization request is invalid")
                response_kind = "coding.sources.authorized"
                response_payload = (
                    coding_host.authorize_source_resources(session_id, tuple(resource_ids))
                    if coding_host
                    else {"status": "unavailable", "reason": "composition_unavailable"}
                )
            elif kind == "coding.repository.inspect":
                session_id = payload.get("sessionId")
                root_id = payload.get("rootId")
                if (
                    set(payload) != {"sessionId", "rootId"}
                    or not isinstance(session_id, str)
                    or not re.fullmatch(r"[a-f0-9]{32}", session_id)
                    or not isinstance(root_id, str)
                    or not re.fullmatch(r"[a-f0-9-]{36}", root_id)
                ):
                    raise ValueError("repository inspection request is invalid")
                response_kind = "coding.repository.inspected"
                response_payload = (
                    coding_host.inspect_repository(session_id, root_id)
                    if coding_host
                    else {"status": "unavailable", "reason": "composition_unavailable"}
                )
            elif kind == "coding.repository.authorize":
                session_id = payload.get("sessionId")
                inspection_ref = payload.get("inspectionRef")
                if (
                    set(payload) != {"sessionId", "inspectionRef"}
                    or not isinstance(session_id, str)
                    or not re.fullmatch(r"[a-f0-9]{32}", session_id)
                    or not isinstance(inspection_ref, str)
                    or not re.fullmatch(r"[a-f0-9]{32}", inspection_ref)
                ):
                    raise ValueError("repository inclusion request is invalid")
                response_kind = "coding.repository.authorized"
                response_payload = (
                    coding_host.authorize_repository_inclusion(session_id, inspection_ref)
                    if coding_host
                    else {"status": "unavailable", "reason": "composition_unavailable"}
                )
            elif kind == "coding.goal.propose":
                goal = payload.get("goal")
                session_id = payload.get("sessionId")
                observation_id = payload.get("observationId")
                observation_revision = payload.get("observationRevision")
                observation_digest = payload.get("observationDigest")
                source_refs = payload.get("sourceRefs", [])
                repository_refs = payload.get("repositoryRefs", [])
                expected_proposal_keys = {
                    "goal",
                    "sessionId",
                    "observationId",
                    "observationRevision",
                    "observationDigest",
                }
                if (
                    not expected_proposal_keys <= set(payload)
                    or not set(payload) - expected_proposal_keys <= {"sourceRefs", "repositoryRefs"}
                    or not isinstance(source_refs, list)
                    or len(source_refs) > 16
                    or not isinstance(repository_refs, list)
                    or len(repository_refs) > 1
                    or any(
                        not isinstance(ref, str) or not re.fullmatch(r"[a-f0-9]{32}", ref)
                        for ref in repository_refs
                    )
                    or any(
                        not isinstance(ref, str) or not re.fullmatch(r"[a-f0-9]{32}", ref)
                        for ref in source_refs
                    )
                    or len(set(source_refs)) != len(source_refs)
                    or len(set(repository_refs)) != len(repository_refs)
                    or not isinstance(goal, str)
                    or not goal.strip()
                    or len(goal) > 2_000
                    or not isinstance(session_id, str)
                    or not re.fullmatch(r"[a-f0-9]{32}", session_id)
                    or not isinstance(observation_id, str)
                    or not re.fullmatch(r"[a-f0-9]{32}", observation_id)
                    or type(observation_revision) is not int
                    or observation_revision < 1
                    or not isinstance(observation_digest, str)
                    or not re.fullmatch(r"[a-f0-9]{64}", observation_digest)
                ):
                    raise ValueError("coding proposal request is invalid")
                if coding_host is None or live_bridge is None:
                    response_kind = "coding.proposal"
                    response_payload = {
                        "status": "unavailable",
                        "reason": "composition_unavailable",
                    }
                else:
                    proposed = coding_host.propose_coding_goal(
                        goal=goal,
                        session_id=session_id,
                        observation_id=observation_id,
                        observation_revision=observation_revision,
                        observation_digest=observation_digest,
                        source_refs=tuple(source_refs),
                        repository_refs=tuple(repository_refs),
                    )
                    if isinstance(proposed, tuple):
                        proposal_payload, post_images = proposed
                        try:
                            live_bridge.attach_coding_post_images(
                                task_id=UUID(str(proposal_payload["taskId"])),
                                session_id=session_id,
                                proposed_content_by_resource=post_images,
                            )
                            response_payload = proposal_payload
                        except Exception:
                            response_payload = {
                                "status": "unavailable",
                                "reason": "coding_plan_binding_failed",
                            }
                    else:
                        response_payload = proposed
                    response_kind = "coding.proposal"
            else:
                raise ValueError("unsupported channel message")

            envelope = _response(
                response_kind,
                session=session,
                seq=outbound_seq,
                request_id=request_id,
                payload=response_payload,
                key=key,
            )
            try:
                _emit_bounded(envelope)
            except ValueError:
                if response_kind != "review.preview":
                    raise
                # A preview larger than the channel bound fails closed with a
                # bounded, non-success payload instead of an undeliverable frame.
                envelope = _response(
                    "review.preview",
                    session=session,
                    seq=outbound_seq,
                    request_id=request_id,
                    payload={"status": "unavailable", "reason": "preview_too_large"},
                    key=key,
                )
                _emit_bounded(envelope)
            outbound_seq += 1
    finally:
        if coding_host is not None:
            coding_host.close()
        if phase3_composition is not None:
            phase3_composition.shutdown()
        if composition is not None:
            composition.close()
        if bridge is not None:
            bridge.close()
        if app_store is not None:
            app_store.close()
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (EOFError, OSError, ValueError, UnicodeError):
        raise SystemExit(2) from None
