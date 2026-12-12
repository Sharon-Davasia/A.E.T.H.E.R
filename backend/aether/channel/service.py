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
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from aether.channel import protocol
from aether.channel.app_storage import (
    ACCEPTANCE_MODE_ENV,
    METADATA_ONLY_ALLOWED_KINDS,
    AcceptanceStorageError,
    MetadataOnlyLaunchError,
    fixture_layout,
    metadata_only_database_carries_no_history,
    metadata_only_database_is_fresh,
    metadata_only_requested,
    open_application_store,
    open_fixture_store,
    validate_metadata_only_launch,
    validate_metadata_only_request,
)
from aether.channel.live_bridge import LiveBridge
from aether.channel.protocol import canonical
from aether.channel.review_bridge import ReviewBridge
from aether.channel.voice_bridge import (
    AuthoritativeTaskPort,
    ScopedCodingReviewPort,
    TrustedNavigationPort,
    VerifiedModelPort,
    VoiceBridge,
    VoiceBridgeRefused,
)
from aether.coding.assistant import CodingAssistantError, CodingAssistantService
from aether.coding.bridge import CodingBridge, ContextObservation
from aether.coding.contracts import RepositoryInspectionEvidence
from aether.coding.git_runtime import ApprovedGitRuntime
from aether.coding.review import bind_context
from aether.coding.transport import CodingTransport
from aether.coding.workspace import EvidenceError, RepositoryInspector
from aether.core.composition import ActivationScope, CompositionUnavailable, TrustedComposition
from aether.core.persistence.sqlite_store import SQLiteTaskStore
from aether.model_gateway.base import ModelGateway


@dataclass(frozen=True, slots=True)
class _RepositoryReview:
    session_id: str
    root_id: UUID
    observation: ContextObservation
    evidence: dict[str, object]
    digest: str
    expires_at: float


@dataclass(slots=True)
class _ProposalOperation:
    operation_id: str
    owner_session_id: str
    owner_channel_session_id: str
    owner_request_id: str
    goal: str
    observation_id: str
    observation_revision: int
    observation_digest: str
    source_refs: tuple[str, ...]
    repository_refs: tuple[str, ...]
    status: str = "queued"
    reason: str | None = None
    model_started: bool = False
    model_completed: bool = False
    gateway_cancellation_confirmed: bool | None = None
    task_id: str | None = None
    task: asyncio.Task[None] | None = None
    assistant: CodingAssistantService | None = None
    gateway: ModelGateway | None = None
    result: tuple[dict[str, object], dict[str, bytes]] | None = None
    cancel_requested: bool = False
    created_at: float = field(default_factory=time.monotonic)
    result_delivered: bool = False
    # True once the persisted proposal was invalidated (cancelled, refused or
    # failed). Guards against double-invalidating and makes "settled" a fact
    # rather than an inference from status strings. Deliberately *not* set on
    # success: a delivered proposal can still be invalidated afterwards.
    asset_scrubbed: bool = False
    # True once the operation no longer holds any source/repository authority.
    authority_released: bool = False
    # Minimal durable-settlement handle: cancels the persisted proposal
    # without retaining the assistant's registry/clock graph for the whole
    # retention window.
    invalidator: Callable[..., None] | None = None


_MAX_PROPOSAL_OPERATIONS = 2
_MAX_RETAINED_PROPOSAL_OPERATIONS = 32
_PROPOSAL_OPERATION_TTL = 300.0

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
    "recovery.status": ("recovery_status", "recovery.status"),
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

# Voice kinds (Phase 5 operational integration), served by the composed
# VoiceService inside one authenticated channel session.  They are NOT on
# METADATA_ONLY_ALLOWED_KINDS, and the dispatch additionally refuses them
# in every controlled launch mode, so Phase 5 capabilities cannot activate
# through Native-04 metadata-only or acceptance-fixture launches at the
# backend authority boundary (Work Package WP1).  Unknown kinds still
# terminate the session.
_VOICE_KINDS = {
    "voice.health": ("health", "voice.health"),
    "voice.config.get": ("config_get", "voice.config"),
    "voice.config.set": ("config_set", "voice.config"),
    "voice.mic.authorize": ("mic_authorize", "voice.mic"),
    "voice.mic.revoke": ("mic_revoke", "voice.mic"),
    "voice.session.start": ("session_start", "voice.session"),
    "voice.session.stop": ("session_stop", "voice.session"),
    "voice.ptt.press": ("ptt_press", "voice.ptt"),
    "voice.ptt.release": ("ptt_release", "voice.ptt"),
    "voice.ptt.cancel": ("ptt_cancel", "voice.cancellation"),
    "voice.request.submit": ("request_submit", "voice.route"),
    "voice.transcript.submit": ("transcript_submit", "voice.route"),
    "voice.speech.synthesize": ("speech_synthesize", "voice.speech"),
    "voice.speech.cancel": ("speech_cancel", "voice.cancellation"),
    "voice.events.drain": ("events_drain", "voice.events"),
    "voice.notify": ("notify", "voice.notification"),
    "voice.task.pulse": ("task_pulse", "voice.task_pulse"),
    "voice.conversation.status": ("conversation_status", "voice.conversation.status"),
    "voice.conversation.result": ("conversation_result", "voice.conversation.result"),
    "voice.conversation.cancel": ("conversation_cancel", "voice.conversation.cancelled"),
}


def _metadata_only_payload_admitted(kind: str, payload: object, campaign_root: Path | None) -> bool:
    """True when this payload stays inside the metadata-only contract.

    ``campaign_root`` is the validated root from the launch contract, passed in
    rather than read from a module global: a global would be a second source of
    truth for which directory this process may touch.
    """

    try:
        validate_metadata_only_request(kind, payload, campaign_root=campaign_root)
    except MetadataOnlyLaunchError:
        return False
    return True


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
            "runtimePid": os.getpid(),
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
        model_manifest_sha256: str | None = None,
        git_manifest: str | None = None,
        git_manifest_sha256: str | None = None,
        git_platform_boundary: object | None = None,
    ) -> None:
        from aether.channel.coding_runtime import CodingModelRuntime

        self._bridge = bridge
        self._composition = composition
        self._model_runtime = CodingModelRuntime(
            model_gateway, manifest_sha256=model_manifest_sha256
        )
        self._fixture_model = model_gateway is not None
        self._git_manifest = git_manifest
        self._git_manifest_sha256 = git_manifest_sha256
        # Explicitly injected synthetic TEST boundary only (item 1): when
        # present it permits non-Windows Git inspection for acceptance-
        # fixture runs.  Ordinary production startup passes nothing, and no
        # environment switch exists; the production platform restriction is
        # restored below.
        self._git_platform_boundary = git_platform_boundary
        self._thread = threading.Thread(
            target=self._thread_main, name="aether-vscode-transport", daemon=True
        )
        self._ready = threading.Event()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._transport: CodingTransport | None = None
        self._startup_error: str | None = None
        self._repository_inspections: dict[str, _RepositoryReview] = {}
        self._authorized_repository_evidence: dict[str, _RepositoryReview] = {}
        self._proposal_operations: dict[str, _ProposalOperation] = {}
        # Provider-work reservations, keyed by operation id. Independent of
        # `_proposal_operations` because eviction removes the *record*, and a
        # removed record is not evidence that the worker stopped. An entry is
        # discarded only when termination (or completion) is positively
        # established; see `_release_provider_reservation`.
        self._provider_reservations: dict[str, str] = {}
        self._git_inspection_slots = asyncio.Semaphore(1)
        # Inspections whose thread has not yet finished, held so the event
        # loop cannot collect a pending future before it releases its slot.
        self._git_inspections_in_flight: set[asyncio.Future[tuple[Any, Any]]] = set()
        self._bridge.add_session_clear_listener(self._cancel_session_proposals)
        self._bridge.add_observation_change_listener(self._cancel_stale_observation_proposals)
        self._transport_shutdown_error: Exception | None = None
        self._thread.start()
        if not self._ready.wait(5):
            self._startup_error = "coding_transport_start_timeout"

    @property
    def model_runtime(self) -> Any:
        """The ONE supervised model runtime shared with voice inference."""
        return self._model_runtime

    @property
    def loop(self) -> asyncio.AbstractEventLoop | None:
        """The managed inference event loop (one scheduling boundary)."""
        return self._loop

    def _thread_main(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        maintenance = loop.create_task(self._eviction_loop())
        self._ready.set()
        loop.run_forever()
        maintenance.cancel()
        try:
            if self._transport is not None:
                loop.run_until_complete(self._transport.stop())
        except Exception as exc:
            self._transport_shutdown_error = exc
        finally:
            loop.run_until_complete(asyncio.gather(maintenance, return_exceptions=True))
            loop.close()

    async def _eviction_loop(self) -> None:
        while True:
            await asyncio.sleep(15)
            self._bridge.evict_expired_evidence()
            self._evict_repository_evidence()

    def _evict_repository_evidence(self) -> None:
        now = time.monotonic()
        self._repository_inspections = {
            key: row for key, row in self._repository_inspections.items() if now < row.expires_at
        }
        self._authorized_repository_evidence = {
            key: row
            for key, row in self._authorized_repository_evidence.items()
            if now < row.expires_at
        }
        while len(self._repository_inspections) + len(self._authorized_repository_evidence) > 8:
            if self._repository_inspections:
                self._repository_inspections.pop(next(iter(self._repository_inspections)))
            elif self._authorized_repository_evidence:
                self._authorized_repository_evidence.pop(
                    next(iter(self._authorized_repository_evidence))
                )
        while (
            sum(
                len(canonical(row.evidence))
                for row in (
                    *self._repository_inspections.values(),
                    *self._authorized_repository_evidence.values(),
                )
            )
            > 128 * 1024
        ):
            if self._repository_inspections:
                self._repository_inspections.pop(next(iter(self._repository_inspections)))
            elif self._authorized_repository_evidence:
                self._authorized_repository_evidence.pop(
                    next(iter(self._authorized_repository_evidence))
                )
            else:
                break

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
        *,
        attest_metadata: bool = False,
    ) -> dict[str, object]:
        loop = self._loop
        if loop is None or not loop.is_running():
            return {"status": "unavailable", "reason": "coding_transport_unavailable"}

        async def authorize_and_collect() -> dict[str, object]:
            if self._transport is None:
                return {"status": "unavailable", "reason": "coding_transport_unavailable"}
            session = self._transport.session(session_id)
            if attest_metadata and (
                include_source or include_diagnostics or not session.loopback_client_port
            ):
                return {"status": "unavailable", "reason": "metadata_peer_unverified"}
            grant = self._bridge.authorize_context(
                session,
                observation_id=observation_id,
                observation_revision=observation_revision,
                observation_digest=observation_digest,
                include_source=include_source,
                include_diagnostics=include_diagnostics,
            )
            consent_token = str(grant["consentToken"])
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
                if attest_metadata:
                    evidence = response.get("evidence") if isinstance(response, dict) else None
                    if (
                        not isinstance(evidence, dict)
                        or "source_text" in evidence
                        or "selected_text" in evidence
                        or evidence.get("diagnostics")
                        or evidence.get("git_status")
                    ):
                        return {"status": "unavailable", "reason": "metadata_disclosure_refused"}
                self._bridge.accept_server_context(session, response, consent_token=consent_token)
            finally:
                self._bridge.revoke_context(session_id, consent_token)
            current = self._bridge.context_sessions((session,))
            fresh = current[0] if current else {}
            if attest_metadata and not fresh:
                return {"status": "unavailable", "reason": "metadata_observation_unavailable"}
            return {
                "status": "authorized",
                "observationId": fresh.get("observationId"),
                "observationRevision": fresh.get("observationRevision"),
                "observationDigest": fresh.get("observationDigest"),
                "includeSource": include_source,
                "includeDiagnostics": include_diagnostics,
                **(
                    {
                        "clientPort": session.loopback_client_port,
                        "activeEditorUri": fresh["activeEditorUri"],
                        "documentVersion": fresh["documentVersion"],
                        "diskSha256": fresh["diskSha256"],
                        "expiresAt": min(
                            session.expires_at, datetime.fromisoformat(str(grant["expiresAt"]))
                        ).isoformat(),
                    }
                    if attest_metadata
                    else {}
                ),
            }

        future = asyncio.run_coroutine_threadsafe(authorize_and_collect(), loop)
        try:
            return future.result(timeout=30)
        except TimeoutError:
            future.cancel()
            return {"status": "unavailable", "reason": "context_collection_timeout"}
        except Exception:
            future.cancel()
            return {"status": "unavailable", "reason": "context_collection_refused"}

    def authorize_source_resources(
        self, session_id: str, observation: ContextObservation, resource_ids: tuple[str, ...]
    ) -> dict[str, object]:
        loop = self._loop
        if loop is None or not loop.is_running():
            return {"status": "unavailable", "reason": "coding_transport_unavailable"}

        async def authorize() -> dict[str, object]:
            if self._transport is None:
                return {"status": "unavailable", "reason": "coding_transport_unavailable"}
            session = self._transport.session(session_id)
            self._bridge.context_for_proposal(
                session,
                observation_id=observation.observation_id,
                observation_revision=observation.revision,
                observation_digest=observation.digest,
            )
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

    def inspect_repository(self, session_id: str, root_id: str) -> dict[str, object]:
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
                raise CodingAssistantError(
                    "coding_transport_unavailable", "pair the companion first"
                )
            session = self._transport.session(session_id)
            self._bridge.validate_repository_scope(session, parsed_root)
            observation = self._bridge.current_observation(session)
            manifest, pin = self._git_manifest, self._git_manifest_sha256
            if not manifest or not pin:
                raise EvidenceError(
                    "git_approved_identity_missing",
                    "no independently approved Git installation/runtime identity is configured",
                )
            # Phase 4 production capability restriction (restored, item 1):
            # coding Git inspection is Windows-only.  A Linux acceptance-
            # fixture run proceeds ONLY behind an explicitly injected
            # synthetic test boundary; there is no environment bypass and
            # ordinary production platform support is not expanded.
            if os.name != "nt" and getattr(self, "_git_platform_boundary", None) is None:
                raise EvidenceError(
                    "git_platform_unsupported", "coding Git inspection requires Windows"
                )
            root_path = self._composition.registry.root_by_id(parsed_root).canonical_root

            def collect() -> tuple[Any, Any]:
                runtime = ApprovedGitRuntime.load(Path(manifest), pin, repository=root_path)
                inspector = RepositoryInspector(
                    registry=self._composition.registry,
                    root_id=parsed_root,
                    approved_runtime=runtime,
                    timeout_seconds=3.0,
                    max_output_bytes=12_288,
                    max_entries=100,
                )
                return inspector.inspect()

            # The semaphore guards a thread and a Git subprocess, not a
            # coroutine. `async with` releases on the way out of the block,
            # including when the await is cancelled - at which point the thread
            # is still running and its subprocess is still alive. Cancelling an
            # await does not terminate its worker, so the slot is held until
            # the work itself reports completion.
            await self._git_inspection_slots.acquire()
            inspection = asyncio.ensure_future(asyncio.to_thread(collect))
            # Keep a reference: a pending future that nobody holds can be
            # collected, and its done-callback would then never run.
            self._git_inspections_in_flight.add(inspection)

            def _release_slot(task: asyncio.Future[tuple[Any, Any]]) -> None:
                self._git_inspections_in_flight.discard(task)
                self._git_inspection_slots.release()
                if not task.cancelled():
                    task.exception()  # The requesting coroutine may have timed out.

            inspection.add_done_callback(_release_slot)
            # shield(): cancellation propagates to this caller, not to the
            # thread. The slot is released by the callback above once the
            # inspection has actually finished.
            status, diff = await asyncio.shield(inspection)
            self._bridge.validate_repository_scope(session, parsed_root)
            if self._bridge.current_observation(session) != observation:
                raise EvidenceError(
                    "repository_observation_stale", "the editor changed during inspection"
                )
            if status.executable_sha256 != diff.executable_sha256:
                raise EvidenceError(
                    "git_executable_changed", "the Git executable changed during inspection"
                )
            if status.return_code or diff.return_code or status.truncated or diff.truncated:
                raise EvidenceError(
                    "repository_inspection_incomplete", "both complete Git results are required"
                )
            evidence = RepositoryInspectionEvidence(
                root_id=str(parsed_root),
                executable_sha256=status.executable_sha256,
                runtime_manifest_sha256=pin,
                status_return_code=status.return_code,
                status_text=status.stdout,
                status_stderr=status.stderr,
                status_duration_ms=status.duration_ms,
                diff_return_code=diff.return_code,
                diff_text=diff.stdout,
                diff_stderr=diff.stderr,
                diff_duration_ms=diff.duration_ms,
            ).model_dump(mode="json")
            review_bytes = canonical(evidence)
            if len(review_bytes) > 24_576:
                raise EvidenceError(
                    "repository_review_too_large", "complete evidence exceeds the review budget"
                )
            self._evict_repository_evidence()
            pending_size = sum(
                len(canonical(row.evidence))
                for row in (
                    *self._repository_inspections.values(),
                    *self._authorized_repository_evidence.values(),
                )
            )
            if (
                len(self._repository_inspections) + len(self._authorized_repository_evidence) >= 8
                or pending_size + len(review_bytes) > 128 * 1024
            ):
                raise EvidenceError(
                    "repository_evidence_capacity", "pending repository evidence is at capacity"
                )
            inspection_ref = secrets.token_hex(16)
            digest = hashlib.sha256(review_bytes).hexdigest()
            self._repository_inspections[inspection_ref] = _RepositoryReview(
                session_id, parsed_root, observation, evidence, digest, time.monotonic() + 120.0
            )
            return {
                "status": "ready",
                "inspectionRef": inspection_ref,
                "reviewSha256": digest,
                "reviewText": review_bytes.decode("utf-8"),
            }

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
        self, session_id: str, inspection_ref: str, reviewed_digest: str
    ) -> dict[str, object]:
        """Consume reviewed evidence after a separate trusted-UI consent."""
        loop = self._loop
        if loop is None or not loop.is_running():
            return {"status": "unavailable", "reason": "coding_transport_unavailable"}

        async def authorize() -> dict[str, object]:
            self._evict_repository_evidence()
            row = self._repository_inspections.get(inspection_ref)
            if self._transport is None or row is None or row.session_id != session_id:
                raise EvidenceError("repository_inspection_expired", "no current inspection exists")
            del self._repository_inspections[inspection_ref]
            session = self._transport.session(session_id)
            self._bridge.validate_repository_scope(session, row.root_id)
            if self._bridge.current_observation(session) != row.observation:
                raise EvidenceError(
                    "repository_observation_stale", "the editor changed after inspection"
                )
            bind_context(reviewed_digest=reviewed_digest, context_payload=canonical(row.evidence))
            repository_ref = secrets.token_hex(16)
            self._authorized_repository_evidence[repository_ref] = row
            return {"status": "authorized", "repositoryRef": repository_ref}

        future = asyncio.run_coroutine_threadsafe(authorize(), loop)
        try:
            return future.result(timeout=5)
        except Exception as exc:
            future.cancel()
            return {
                "status": "unavailable",
                "reason": getattr(exc, "reason_code", "repository_review_refused"),
            }

    def _consume_repository_evidence(
        self,
        session_id: str,
        refs: tuple[str, ...],
        observation_id: str,
        observation_revision: int,
        observation_digest: str,
    ) -> tuple[dict[str, object], ...]:
        self._evict_repository_evidence()
        if len(refs) > 1:
            raise CodingAssistantError(
                "repository_evidence_limit", "one reviewed repository context is permitted"
            )
        result: list[dict[str, object]] = []
        for ref in refs:
            row = self._authorized_repository_evidence.get(ref)
            if (
                row is None
                or row.session_id != session_id
                or row.observation
                != ContextObservation(observation_id, observation_revision, observation_digest)
                or self._transport is None
            ):
                raise CodingAssistantError(
                    "repository_evidence_expired",
                    "reviewed repository evidence expired or the editor context changed",
                )
            del self._authorized_repository_evidence[ref]
            self._bridge.validate_repository_scope(self._transport.session(session_id), row.root_id)
            bind_context(reviewed_digest=row.digest, context_payload=canonical(row.evidence))
            result.append(row.evidence)
        return tuple(result)

    def _observation_is_current(self, operation: _ProposalOperation) -> bool:
        """True when the paired observation still matches the proposal's.

        Re-asks the bridge for the same observation identity; a changed
        document version, dirty flag, URI or workspace makes the proposal
        stale. Any failure (transport gone, session unpaired, observation
        evicted) is treated as stale: freshness must be proven, never assumed.
        """

        transport = self._transport
        if transport is None:
            return False
        try:
            session = transport.session(operation.owner_session_id)
            self._bridge.context_for_proposal(
                session,
                observation_id=operation.observation_id,
                observation_revision=operation.observation_revision,
                observation_digest=operation.observation_digest,
            )
            return True
        except Exception:
            return False

    def _invalidate_delivered_proposal(self, operation: _ProposalOperation) -> bool:
        """Invalidate a proposal whose bytes were already delivered.

        A cancel or disconnect that arrives after the result was taken can no
        longer stop anything in flight; what it must still do is make sure the
        persisted proposal cannot be approved afterwards. The proposal is
        cancelled through the assistant, any retained post-image bytes are
        dropped, and the operation is marked settled so a repeated request is
        a no-op.
        """

        if operation.asset_scrubbed:
            return False
        task_id = operation.task_id
        invalidator = operation.invalidator
        if invalidator is not None and task_id is not None:
            with contextlib.suppress(Exception):
                invalidator(
                    UUID(task_id),
                    reason="coding_proposal_cancelled_after_delivery",
                    operation_id=operation.operation_id,
                )
        # The observation's source evidence must not survive invalidation: a
        # later operation must re-establish fresh consent, not reuse this one.
        with contextlib.suppress(Exception):
            self._bridge.scrub_proposal_evidence(
                operation.owner_session_id, operation.observation_id
            )
        operation.result = None
        operation.asset_scrubbed = True
        # The proposal no longer exists in any usable form; the status must
        # say so rather than keep advertising a published result.
        operation.status = "cancelled_after_delivery"
        return True

    def _cancel_session_proposals(self, session_id: str) -> None:
        """Invalidate all in-flight proposal authority when its paired session ends."""
        self._repository_inspections = {
            key: row
            for key, row in self._repository_inspections.items()
            if row.session_id != session_id
        }
        self._authorized_repository_evidence = {
            key: row
            for key, row in self._authorized_repository_evidence.items()
            if row.session_id != session_id
        }
        for operation in tuple(self._proposal_operations.values()):
            if operation.owner_session_id != session_id:
                continue
            if operation.status == "completed":
                # A published proposal whose bytes the client never collected
                # must not survive the death of the session that requested it.
                if not operation.result_delivered or operation.result is not None:
                    self._invalidate_delivered_proposal(operation)
                continue
            if operation.status not in {
                "queued",
                "running",
                "persisted",
                "cancellation_requested",
            }:
                continue
            operation.cancel_requested = True
            operation.status = "cancellation_requested"
            if operation.assistant is not None and operation.task_id is not None:
                operation.assistant.cancel_proposal(
                    UUID(operation.task_id),
                    reason="coding_session_disconnected",
                    operation_id=operation.operation_id,
                )
            if operation.task is not None and not operation.task.done():
                operation.task.cancel()

    def _cancel_stale_observation_proposals(
        self, session_id: str, stale_observation_id: str
    ) -> None:
        self._repository_inspections = {
            key: row
            for key, row in self._repository_inspections.items()
            if not (
                row.session_id == session_id
                and row.observation.observation_id == stale_observation_id
            )
        }
        self._authorized_repository_evidence = {
            key: row
            for key, row in self._authorized_repository_evidence.items()
            if not (
                row.session_id == session_id
                and row.observation.observation_id == stale_observation_id
            )
        }
        for operation in tuple(self._proposal_operations.values()):
            if (
                operation.owner_session_id != session_id
                or operation.observation_id != stale_observation_id
            ):
                continue
            if operation.status == "completed":
                self._invalidate_delivered_proposal(operation)
                continue
            if operation.status not in {"queued", "running", "persisted"}:
                continue
            operation.cancel_requested = True
            operation.status = "cancellation_requested"
            if operation.assistant is not None and operation.task_id is not None:
                operation.assistant.cancel_proposal(
                    UUID(operation.task_id),
                    reason="coding_context_stale",
                    operation_id=operation.operation_id,
                )
            if operation.task is not None and not operation.task.done():
                operation.task.cancel()

    def start_proposal_operation(
        self,
        *,
        owner_session_id: str,
        owner_channel_session_id: str,
        owner_request_id: str,
        goal: str,
        observation_id: str,
        observation_revision: int,
        observation_digest: str,
        source_refs: tuple[str, ...] = (),
        repository_refs: tuple[str, ...] = (),
    ) -> dict[str, object]:
        """Admit a bounded proposal operation without blocking the pipe reader."""
        loop = self._loop
        if loop is None or self._startup_error is not None or not loop.is_running():
            return {"status": "unavailable", "reason": "coding_transport_unavailable"}

        async def register() -> dict[str, object]:
            now = time.monotonic()
            for key, item in tuple(self._proposal_operations.items()):
                if (
                    now - item.created_at >= _PROPOSAL_OPERATION_TTL
                    and (
                        item.task is None or item.task.done()
                        # A TTL bounds how long we keep a *record*. It says nothing about
                        # a provider call that is still running: an operation whose
                        # gateway never confirmed termination keeps its reservation, and
                        # dropping the record would remove the only pointer to it. The
                        # record stays until the reservation is released.
                    )
                    and key not in self._provider_reservations
                ):
                    self._proposal_operations.pop(key, None)
                    # Eviction is not a free deletion: record that the
                    # operation expired still un-collected, and invalidate any
                    # proposal it left behind so it cannot be approved later.
                    with contextlib.suppress(Exception):
                        self._invalidate_delivered_proposal(item)
            # A completed-but-undelivered operation still holds result bytes
            # the client has not fetched, so it counts against admission
            # capacity exactly like a queued one. Only operations whose result
            # was taken (or that never produced one) free the slot.
            # `cancellation_unconfirmed` counts too.
            #
            # Cancelling an await does not terminate the worker it is awaiting:
            # we have requested cancellation and the gateway has not confirmed
            # that the underlying computation stopped. Freeing the slot on
            # "cancellation requested" would let an unkillable worker accumulate
            # behind a capacity limit that reports itself as honoured. The slot
            # is released only when the operation reaches a state that
            # positively means nothing is still computing: confirmed-cancelled,
            # failed, stale, or a completed result already taken.
            active = sum(
                item.status
                in {
                    "queued",
                    "running",
                    "persisted",
                    "cancellation_requested",
                    "cancellation_unconfirmed",
                }
                or (item.status == "completed" and item.result is not None)
                for item in self._proposal_operations.values()
            )
            # Reservations outlive the records that created them. An operation
            # whose record was TTL-evicted or capacity-evicted while its
            # provider call was still running is no longer countable above, but
            # its worker is still a worker - and a cancelled await does not
            # terminate it. Count live reservations for ids with no record so
            # the limit reflects work, not bookkeeping.
            orphaned = sum(
                1
                for operation_id in self._provider_reservations
                if operation_id not in self._proposal_operations
            )
            if active + orphaned >= _MAX_PROPOSAL_OPERATIONS:
                return {"status": "unavailable", "reason": "proposal_operation_capacity"}
            if len(self._proposal_operations) >= _MAX_RETAINED_PROPOSAL_OPERATIONS:
                removable = next(
                    (
                        key
                        for key, item in self._proposal_operations.items()
                        if item.status
                        in {"completed", "cancelled", "cancellation_unconfirmed", "failed"}
                        # A record may be dropped only when no provider work
                        # is reserved for it. Evicting the record of an
                        # unconfirmed cancellation would delete the last
                        # pointer to a running worker; the reservation keeps
                        # the slot, so this is a bookkeeping decision, not a
                        # capacity decision.
                        and key not in self._provider_reservations
                    ),
                    None,
                )
                if removable is None:
                    return {"status": "unavailable", "reason": "proposal_operation_capacity"}
                evicted = self._proposal_operations.pop(removable, None)
                if evicted is not None:
                    with contextlib.suppress(Exception):
                        self._invalidate_delivered_proposal(evicted)
            operation_id = secrets.token_hex(16)
            operation = _ProposalOperation(
                operation_id=operation_id,
                owner_session_id=owner_session_id,
                owner_channel_session_id=owner_channel_session_id,
                owner_request_id=owner_request_id,
                goal=goal,
                observation_id=observation_id,
                observation_revision=observation_revision,
                observation_digest=observation_digest,
                source_refs=source_refs,
                repository_refs=repository_refs,
            )
            self._proposal_operations[operation_id] = operation
            # Reserve before the worker exists, so there is no window in which
            # work is running with no reservation. The reservation outlives the
            # record: eviction removes bookkeeping, not a running provider call.
            self._provider_reservations[operation_id] = "admitted"
            operation.task = asyncio.create_task(self._run_proposal_operation(operation))
            return {
                "status": "accepted",
                "operationId": operation_id,
                "ownerRequestId": owner_request_id,
            }

        try:
            return asyncio.run_coroutine_threadsafe(register(), loop).result(timeout=5)
        except Exception:
            return {"status": "unavailable", "reason": "proposal_operation_start_failed"}

    def _release_provider_reservation(self, operation: _ProposalOperation) -> None:
        """Drop the provider-work reservation, but only on positive evidence.

        A reservation is removed when termination or completion has been
        *established*, not when the record is removed and not because an await
        was cancelled. The states that qualify:

        - the operation settled `cancelled` / `failed` / `stale`: the worker
          task has finished and no model call is outstanding;
        - the operation completed: the provider is done, even though the
          operation may still hold a capacity slot until its bytes are fetched.

        Everything else keeps the reservation. In particular
        ``cancellation_unconfirmed`` means we asked the gateway to stop and it
        has not confirmed that the underlying computation did - so the worker
        may still be running, and its reservation must outlive both its record
        and any eviction of that record.

        Leaking a reservation is the safe direction: it refuses admission
        rather than admitting work behind a limit that reports itself honoured.
        """

        status = operation.status
        if status == "cancellation_unconfirmed":
            self._provider_reservations[operation.operation_id] = "unconfirmed"
            return
        if status in {"queued", "running", "persisted", "cancellation_requested"}:
            # Reached only if the task ended without settling a terminal
            # status, which should not happen; keep the reservation rather than
            # assume the worker stopped.
            self._provider_reservations[operation.operation_id] = "running"
            return
        self._provider_reservations.pop(operation.operation_id, None)

    async def _run_proposal_operation(self, operation: _ProposalOperation) -> None:
        assistant: CodingAssistantService | None = None
        gateway: ModelGateway | None = None
        try:
            if (
                self._fixture_model
                and os.environ.get("AETHER_CODING_ACCEPTANCE_MODEL") == "delayed-answer-fixture-v1"
            ):
                gate = os.environ.get("AETHER_CODING_FIXTURE_START_GATE")
                while gate and Path(gate).is_file():
                    await asyncio.sleep(0.01)
            operation.status = "running"
            if self._transport is None:
                raise CodingAssistantError("coding_session_unavailable", "pair the companion first")
            session = self._transport.session(operation.owner_session_id)
            evidence = self._bridge.context_for_proposal(
                session,
                observation_id=operation.observation_id,
                observation_revision=operation.observation_revision,
                observation_digest=operation.observation_digest,
            )

            def context_is_current() -> bool:
                return self._observation_is_current(operation)

            gateway = await self._model_runtime.gateway()
            operation.gateway = gateway
            assistant = CodingAssistantService(
                gateway,
                store=self._composition.store,
                registry=self._composition.registry,
                narratives=self._composition.narratives,
                clock=self._composition.clock,
            )
            operation.assistant = assistant
            operation.invalidator = assistant.cancel_proposal
            source_refs = operation.source_refs
            repository_refs = operation.repository_refs
            additional_sources = (
                self._bridge.consume_source_contexts(session, source_refs) if source_refs else ()
            )
            repository_evidence = self._consume_repository_evidence(
                operation.owner_session_id,
                repository_refs,
                operation.observation_id,
                operation.observation_revision,
                operation.observation_digest,
            )

            def mark_inference_started() -> None:
                operation.model_started = True

            task_id, _preview, explanation, model_id = await assistant.propose(
                goal=operation.goal,
                session_id=operation.owner_session_id,
                evidence_raw=evidence,
                include_source=True,
                additional_sources=additional_sources,
                repository_evidence=repository_evidence,
                context_is_current=context_is_current,
                on_inference_start=mark_inference_started,
            )
            operation.task_id = str(task_id)
            persisted_task = self._composition.store.get_task(task_id)
            self._composition.store.record_observation_event(
                task_id,
                "CODING_PROPOSAL_OPERATION_PERSISTED",
                values={
                    "operation_id": operation.operation_id,
                    "plan_revision": persisted_task.plan_revision,
                    "plan_hash": persisted_task.plan_hash,
                },
                now=self._composition.clock(),
            )
            operation.model_completed = True
            operation.status = "persisted"
            # Test-only deterministic fault gate, available exclusively to the
            # canonical fixture launcher; production never reads this variable.
            if (
                self._fixture_model
                and os.environ.get("AETHER_CODING_ACCEPTANCE_MODEL") == "delayed-answer-fixture-v1"
            ):
                publish_gate = os.environ.get("AETHER_CODING_FIXTURE_PUBLISH_GATE")
                while publish_gate and Path(publish_gate).is_file():
                    await asyncio.sleep(0.01)
                crash_after_persist = os.environ.get("AETHER_CODING_FIXTURE_CRASH_AFTER_PERSIST")
                if crash_after_persist and Path(crash_after_persist).is_file():
                    Path(crash_after_persist).unlink(missing_ok=True)
                    # Deliberate acceptance fault injection at the durable
                    # persistence/publication boundary. Never enabled outside
                    # the canonical fixture model and dedicated fixture DB.
                    os._exit(86)
            # Yield at the persistence/publication boundary so an authenticated
            # cancel can invalidate the plan before bytes become available.
            await asyncio.sleep(0)
            if operation.cancel_requested:
                assistant.cancel_proposal(
                    task_id, reason="coding_proposal_cancelled", operation_id=operation.operation_id
                )
                operation.status = "cancelled"
                operation.gateway_cancellation_confirmed = True
                operation.task_id = str(task_id)
                return
            if not context_is_current():
                assistant.cancel_proposal(
                    task_id, reason="coding_context_stale", operation_id=operation.operation_id
                )
                raise CodingAssistantError(
                    "coding_context_stale", "the editor observation changed before publication"
                )
            post_images = assistant.take_post_images(task_id)
            operation.result = (
                {
                    "status": "ready",
                    "taskId": str(task_id),
                    "explanation": explanation,
                    "modelId": model_id,
                },
                post_images,
            )
            operation.status = "completed"
            # Durable settlement: the proposal is recorded as published so an
            # operation that is later cancelled/evicted still has a durable
            # trace of what it produced. Best-effort by design - a missing
            # event must never turn a published proposal into a failure.
            with contextlib.suppress(Exception):
                self._composition.store.record_observation_event(
                    task_id,
                    "CODING_PROPOSAL_OPERATION_SETTLED",
                    values={
                        "operation_id": operation.operation_id,
                        "outcome": "SUCCEEDED",
                    },
                    now=self._composition.clock(),
                )
        except asyncio.CancelledError:
            if assistant is not None and operation.task_id is not None:
                assistant.cancel_proposal(
                    UUID(operation.task_id),
                    reason="coding_proposal_cancelled",
                    operation_id=operation.operation_id,
                )
            operation.result = None
            if not operation.model_started or operation.model_completed:
                operation.gateway_cancellation_confirmed = None
                operation.status = "cancelled"
            else:
                operation.gateway_cancellation_confirmed = bool(
                    gateway is not None and getattr(gateway, "cancellation_is_confirmed", False)
                )
                operation.status = (
                    "cancelled"
                    if operation.gateway_cancellation_confirmed
                    else "cancellation_unconfirmed"
                )
        except Exception as exc:
            if assistant is not None and operation.task_id is not None:
                assistant.cancel_proposal(
                    UUID(operation.task_id),
                    reason="coding_proposal_failed",
                    operation_id=operation.operation_id,
                )
            operation.result = None
            operation.reason = str(
                getattr(exc, "reason_code", getattr(exc, "code", type(exc).__name__))
            ).casefold()[:64]
            operation.status = "failed"
        finally:
            # Every terminal path scrubs the operation's authority and
            # evidence. On success the post-image bytes stay with the operation
            # (the client still has to fetch them) but the source/repository
            # grants are one-use and must not linger.
            operation.authority_released = True
            self._bridge.discard_source_contexts(operation.owner_session_id, operation.source_refs)
            for ref in operation.repository_refs:
                self._authorized_repository_evidence.pop(ref, None)
            if operation.status in {"cancelled", "cancellation_unconfirmed", "failed", "stale"}:
                self._bridge.scrub_proposal_evidence(
                    operation.owner_session_id, operation.observation_id
                )
            operation.goal = ""
            operation.source_refs = ()
            operation.repository_refs = ()
            operation.assistant = None
            operation.gateway = None
            # Reconcile the provider-work reservation. This runs on every exit
            # path - success, cancellation and failure - and is deliberately
            # after the authority scrub so a leaked reservation cannot also
            # mean retained grants.
            self._release_provider_reservation(operation)

    def proposal_operation_status(
        self, *, session_id: str, channel_session_id: str, operation_id: str
    ) -> dict[str, object]:
        loop = self._loop
        if loop is None or not loop.is_running():
            return {"status": "unavailable", "reason": "coding_transport_unavailable"}

        async def get_status() -> dict[str, object]:
            operation = self._proposal_operations.get(operation_id)
            if (
                operation is None
                or operation.owner_session_id != session_id
                or operation.owner_channel_session_id != channel_session_id
            ):
                return {"status": "unavailable", "reason": "proposal_operation_not_found"}
            return {
                "status": operation.status,
                "operationId": operation.operation_id,
                "ownerRequestId": operation.owner_request_id,
                "modelStarted": operation.model_started,
                "taskId": operation.task_id,
                "reason": operation.reason,
                "gatewayCancellationConfirmed": operation.gateway_cancellation_confirmed,
            }

        try:
            return asyncio.run_coroutine_threadsafe(get_status(), loop).result(timeout=3)
        except Exception:
            return {"status": "unavailable", "reason": "proposal_operation_status_failed"}

    def cancel_proposal_operation(
        self, *, session_id: str, channel_session_id: str, operation_id: str
    ) -> dict[str, object]:
        loop = self._loop
        if loop is None or not loop.is_running():
            return {"status": "unavailable", "reason": "coding_transport_unavailable"}

        async def cancel() -> dict[str, object]:
            operation = self._proposal_operations.get(operation_id)
            if (
                operation is None
                or operation.owner_session_id != session_id
                or operation.owner_channel_session_id != channel_session_id
            ):
                return {"status": "unavailable", "reason": "proposal_operation_not_found"}
            if operation.status == "completed":
                # The proposal is published. Whether or not the client already
                # fetched the bytes, a cancel must still invalidate the
                # *persisted proposal* so it can never be approved later.
                invalidated = self._invalidate_delivered_proposal(operation)
                return {
                    "status": "cancelled_after_delivery",
                    "operationId": operation_id,
                    "proposalInvalidated": invalidated,
                }
            if operation.status in {"failed", "cancelled", "cancellation_unconfirmed"}:
                return {"status": operation.status, "operationId": operation_id}
            if operation.status == "completed":
                return {"status": operation.status, "operationId": operation_id}
            prior_status = operation.status
            operation.cancel_requested = True
            operation.status = "cancellation_requested"
            if operation.assistant is not None and operation.task_id is not None:
                operation.assistant.cancel_proposal(
                    UUID(operation.task_id),
                    reason="coding_proposal_cancelled",
                    operation_id=operation.operation_id,
                )
            task = operation.task
            if task is not None and not task.done():
                task.cancel()
                with contextlib.suppress(TimeoutError, asyncio.CancelledError):
                    await asyncio.wait_for(asyncio.shield(task), timeout=2.0)
            if prior_status == "queued" and operation.status == "cancellation_requested":
                self._bridge.discard_source_contexts(
                    operation.owner_session_id, operation.source_refs
                )
                for ref in operation.repository_refs:
                    self._authorized_repository_evidence.pop(ref, None)
                self._bridge.scrub_proposal_evidence(
                    operation.owner_session_id, operation.observation_id
                )
                operation.goal = ""
                operation.source_refs = ()
                operation.repository_refs = ()
                operation.gateway_cancellation_confirmed = None
                operation.status = "cancelled"
            if operation.status == "cancellation_requested":
                operation.status = "cancellation_unconfirmed"
            return {
                "status": operation.status,
                "operationId": operation_id,
                "gatewayCancellationConfirmed": operation.gateway_cancellation_confirmed,
            }

        try:
            return asyncio.run_coroutine_threadsafe(cancel(), loop).result(timeout=4)
        except Exception:
            return {"status": "unavailable", "reason": "proposal_operation_cancel_failed"}

    def take_proposal_operation_result(
        self, *, session_id: str, channel_session_id: str, operation_id: str
    ) -> tuple[dict[str, object], dict[str, bytes]] | dict[str, object]:
        loop = self._loop
        if loop is None or not loop.is_running():
            return {"status": "unavailable", "reason": "coding_transport_unavailable"}

        async def take() -> tuple[dict[str, object], dict[str, bytes]] | dict[str, object]:
            operation = self._proposal_operations.get(operation_id)
            if (
                operation is None
                or operation.owner_session_id != session_id
                or operation.owner_channel_session_id != channel_session_id
            ):
                return {"status": "unavailable", "reason": "proposal_operation_not_found"}
            # Verify the observation is STILL current at retrieval time,
            # not only when the proposal was published: the editor may have
            # moved on while the result sat waiting. A stale observation
            # invalidates the proposal and withholds its bytes.
            stale_at_retrieval = (
                operation.status == "completed"
                and operation.result is not None
                and not self._observation_is_current(operation)
            )
            if stale_at_retrieval:
                self._invalidate_delivered_proposal(operation)
                operation.status = "stale"
                operation.reason = "coding_context_stale"
                return {
                    "status": "unavailable",
                    "reason": "coding_context_stale",
                    "operationId": operation_id,
                }
            if operation.status != "completed" or operation.result is None:
                if operation.result_delivered:
                    # The result was already handed over once. Never return
                    # it again: a retried read must not duplicate proposal
                    # bytes that were already acted on.
                    return {
                        "status": "delivered",
                        "operationId": operation_id,
                        "reason": "proposal_result_already_delivered",
                    }
                return {"status": operation.status, "operationId": operation_id}
            operation.result_delivered = True
            result = operation.result
            operation.result = None
            return result

        try:
            return asyncio.run_coroutine_threadsafe(take(), loop).result(timeout=3)
        except Exception:
            return {"status": "unavailable", "reason": "proposal_result_unavailable"}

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

    def close(self, *, require_closed: bool = False) -> None:
        loop = self._loop
        if loop is not None and loop.is_running():
            try:
                asyncio.run_coroutine_threadsafe(self._model_runtime.close(), loop).result(
                    timeout=10
                )
            except Exception:
                if require_closed:
                    raise
            finally:
                loop.call_soon_threadsafe(loop.stop)
                self._thread.join(timeout=5)
        else:
            self._thread.join(timeout=5)
        if require_closed and (loop is None or self._thread.is_alive() or not loop.is_closed()):
            raise RuntimeError("coding transport shutdown did not complete")
        if require_closed and self._transport_shutdown_error is not None:
            raise RuntimeError(
                "coding transport shutdown failed"
            ) from self._transport_shutdown_error


def _build_model_port(
    coding_host: object | None, fixture_gateway: ModelGateway | None
) -> VerifiedModelPort:
    """Bind voice conversation to the shared supervised production runtime.

    Ordinary operation: the port uses ``coding_host.model_runtime`` (the
    verified lazy runtime) and ``coding_host.loop`` (the one managed
    scheduling boundary).  A fixture gateway is accepted only when explicitly
    composed (acceptance fixtures) and still runs on the shared loop.  With
    no transport host the port stays unbound: honest deterministic answers,
    never fabricated reasoning or a fallback provider.
    """
    runtime = getattr(coding_host, "model_runtime", None)
    loop = getattr(coding_host, "loop", None)
    return VerifiedModelPort(
        fixture_gateway,
        runtime=None if fixture_gateway is not None else runtime,
        loop=loop,
    )


def main(
    env_override: dict[str, str] | None = None,
    *,
    voice_capture_boundary: object | None = None,
) -> int:
    """Channel service entry.

    ``voice_capture_boundary`` is an EXPLICITLY INJECTED synthetic
    voice-capture TEST boundary (P5-N15): the integration test host is its
    only injection point, ordinary production startup (``python -m
    aether.channel.service``) passes nothing, and no environment switch
    exists.  It replaces only the hardware capture adapters - the
    authenticated protocol, the voice bridge and the voice service are the
    real production ones.
    """
    fixture_gateway: ModelGateway | None = None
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
    # A metadata-only campaign must have *no* mutation authority. Absence of
    # fixture variables is not evidence of that: a launch can inherit them.
    # So the contract is validated first and refuses any configuration that
    # could grant authority, before storage is opened or a composition built.
    metadata_only = metadata_only_requested(env)
    native04 = "AETHER_WP03_LAUNCH_SHA256" in env
    if native04 and (
        not metadata_only or not re.fullmatch(r"[a-f0-9]{64}", env["AETHER_WP03_LAUNCH_SHA256"])
    ):
        return 4
    metadata_only_root: Path | None = None
    if metadata_only:
        try:
            validate_metadata_only_launch(env)
            # The validated campaign root, resolved once here so the request
            # gate compares against the same directory the launch contract
            # approved rather than re-deriving it per request.
            from aether.channel.app_storage import metadata_only_campaign_root_for

            metadata_only_root = metadata_only_campaign_root_for(Path(env["AETHER_APP_DB"]))
            # The startup contract, and it runs HERE - before
            # ``open_application_store`` below, which creates the schema, and
            # before any composition, which creates the four sidecars. A
            # campaign is disposable: it is created once, runs once, and is
            # discarded. So the precondition is that its storage has never been
            # used, and "never used" means nothing is there yet.
            #
            # This replaces the design that enumerated known database files and
            # tables. That design missed an entire database
            # (``.consumption.sqlite3``, with its budgets, consumptions and
            # attempts) because it asked about what it knew rather than about
            # what exists. Requiring emptiness inverts the test: an artifact
            # nobody anticipated still makes the directory non-empty.
            from aether.channel.app_storage import metadata_only_storage_is_unused

            unused, _storage_detail = metadata_only_storage_is_unused(Path(env["AETHER_APP_DB"]))
            if not unused:
                # Before hello, before the store exists, before the vault can
                # be unlocked: a campaign that has already run must not open
                # anything at all.
                _emit_bounded(_error_payload("campaign_storage_already_used"))
                return 4
        except MetadataOnlyLaunchError:
            # Refuse startup outright: no hello, never ready. A campaign that
            # could not be proven metadata-only must not run at all.
            return 4
    app_store: SQLiteTaskStore | None
    fixture_project_root: Path | None = None
    if metadata_only:
        # A metadata-only campaign whose store or composition cannot be
        # created must not become ready. It is disposable storage with no
        # fallback path: if it cannot be opened, the campaign cannot run, and
        # reporting readiness would advertise a campaign that has no storage.
        # open_application_store does not raise: it catches its own failures
        # and returns None. An except clause here would therefore never fire
        # for an unopenable database, and the failure would surface as an
        # ordinary None that the readiness path treats as "no composition
        # configured" rather than "this campaign has no storage". The explicit
        # None check is the only thing that can see it.
        app_store = open_application_store(env)
        if app_store is None:
            _emit_bounded(_error_payload("campaign_storage_unavailable"))
            return 4
        bridge = None
    elif env.get(ACCEPTANCE_MODE_ENV) == "fixture":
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
    # Hello is emitted only after storage resolution AND after the
    # metadata-only freshness gate below. Emitting it earlier would report
    # readiness for a process that is about to refuse: the client would see a
    # successful authenticated hello and could then observe a refusal, which is
    # a worse contract than never becoming ready. The gate has to be able to
    # fail before anything claims success.
    composition_store = bridge.store if bridge is not None else app_store

    # Metadata-only freshness is decided HERE, before the composition is built
    # and before hello is emitted. It has to be: a composition constructed over
    # an inherited database can begin recovery processing, and a hello emitted
    # first would report authenticated success for a process about to refuse.
    # Neither is acceptable, so the gate runs on the file itself.
    if metadata_only_root is not None:
        fresh, freshness_detail = metadata_only_database_is_fresh(env["AETHER_APP_DB"])
        if not fresh:
            # The detail names *why* (inherited intents, or an unreadable
            # journal) without naming paths or counts the peer could use to
            # probe the host.
            refusal_reason = (
                "inherited_mutation_state"
                if freshness_detail.startswith("inherited_mutation_intents")
                else "recovery_state_unverifiable"
            )
            _emit_bounded(_error_payload(refusal_reason))
            return 4
        # A journal with no intents is not the same as clean storage. The
        # campaign must also carry no prior authority, consumption record or
        # receipt: an inherited grant ledger whose intents have all been
        # resolved leaves the journal gate with nothing to see while the
        # database still holds the authority that produced them. That is the
        # residual of a previous campaign, not a fresh one.
        clean, _history_detail = metadata_only_database_carries_no_history(env["AETHER_APP_DB"])
        if not clean:
            # The reason is deliberately not sent to the peer: "inherited_tasks:1"
            # would tell it how much history exists, which is host information it
            # has no reason to receive. The refusal code is the whole message.
            _emit_bounded(_error_payload("inherited_campaign_history"))
            return 4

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
            # Two independent paths decide freshness: the pre-open file probe
            # above and the composition's own journal view. For a metadata-only
            # campaign they must *both* be fresh, not merely agree. A
            # disagreement means one of them is wrong, and guessing which would
            # be worse than refusing; an agreement that both are stale is the
            # probe's own refusal and was already handled before composition.
            if metadata_only_root is not None:
                composed_fresh, _composed_detail = composition.recovery_is_fresh()
                if composed_fresh != fresh:
                    # Still before hello: this is a readiness decision, so it
                    # happens for every campaign, not only metadata-only ones.
                    _emit_bounded(_error_payload("recovery_state_inconsistent"))
                    return 4
                if not composed_fresh:
                    # Agreement on "not fresh" still must not become readiness.
                    _emit_bounded(_error_payload("inherited_mutation_state"))
                    return 4

            live_bridge = LiveBridge(composition, metadata_only=metadata_only_root is not None)
            if fixture_project_root is not None and env.get("AETHER_CODING_ACCEPTANCE_MODEL") in {
                "fixed-answer-fixture-v1",
                "delayed-answer-fixture-v1",
            }:
                if env.get("AETHER_CODING_ACCEPTANCE_MODEL") == "delayed-answer-fixture-v1":
                    from aether.coding.delayed_fixture_model import DelayedFixtureGateway

                    fixture_gateway = DelayedFixtureGateway()
                else:
                    from aether.coding.fixture_model import FixedAnswerFixtureGateway

                    fixture_gateway = FixedAnswerFixtureGateway()
            git_platform_boundary: object | None = None
            if fixture_gateway is not None:
                # Explicitly injected synthetic test boundary (item 1): the
                # acceptance-fixture composition is NOT ordinary production
                # configuration, and this is its only injection point.
                from aether.coding.synthetic_test_boundary import (
                    SyntheticGitPlatformBoundary,
                )

                git_platform_boundary = SyntheticGitPlatformBoundary()
            coding_host = _CodingTransportHost(
                CodingBridge(composition.registry),
                composition,
                model_gateway=fixture_gateway,
                model_manifest_sha256=env.get("AETHER_CODING_MODEL_MANIFEST_SHA256"),
                git_manifest=env.get("AETHER_CODING_GIT_MANIFEST"),
                git_manifest_sha256=env.get("AETHER_CODING_GIT_MANIFEST_SHA256"),
                git_platform_boundary=git_platform_boundary,
            )
        except CompositionUnavailable:
            # Fail closed for the trusted-execution tier only; the audit-only
            # review surface is independent and keeps working.
            composition = None
            live_bridge = None
            if metadata_only_root is not None:
                # ...but a metadata-only campaign has no audit-only tier to
                # fall back to. Its whole purpose is a trusted composition over
                # disposable storage; without one there is nothing to be ready
                # for. Reporting readiness here would advertise a campaign that
                # cannot serve a single metadata read.
                _emit_bounded(_error_payload("campaign_composition_unavailable"))
                return 4

    # Phase 5 operational voice composition (WP1).  Ordinary launches only:
    # metadata-only and controlled launch modes refuse every voice kind at
    # the backend authority boundary below, and the runtime is never
    # composed for them at all.
    voice_bridge: VoiceBridge | None = None
    voice_operations_allowed = (
        metadata_only_root is None
        and env.get("_CONTROLLED_ENTRY") != "acceptance"
        and env.get(ACCEPTANCE_MODE_ENV) != "fixture"
    )
    if voice_operations_allowed:
        from aether.voice.production import build_production_voice_service

        voice_runtime = build_production_voice_service(
            env, capture_boundary=voice_capture_boundary
        )
        registry = composition.registry if composition is not None else None
        coding_port = (
            ScopedCodingReviewPort(coding_host, registry)
            if coding_host is not None and registry is not None
            else None
        )
        task_store = composition.store if composition is not None else app_store
        task_port = AuthoritativeTaskPort(phase3_bridge, task_store)
        navigation = (
            TrustedNavigationPort(live_bridge, registry, on_task=task_port.observe_task)
            if live_bridge is not None and registry is not None
            else None
        )
        voice_bridge = VoiceBridge(
            voice_runtime.service,
            navigation=navigation,
            coding=coding_port,
            tasks=task_port,
            # Conversational answers come from the verified local model
            # runtime (blocker 1): the SAME supervised runtime and managed
            # inference loop that serve coding — never a fixture gateway in
            # ordinary mode, never a second server or a second loop.
            model=_build_model_port(coding_host, fixture_gateway),
        )

    # Hello is emitted here, and only here: after the pre-composition
    # freshness and history gates, after the composition has been built, and
    # after its own freshness verdict has been confirmed. Every refusal that
    # must not look like readiness has already happened, so a successful hello
    # can no longer be followed by a refusal that contradicts it.
    #
    # It is emitted once, on this path, for every launch shape - a healthy
    # composition, a composition that failed closed, and a launch that carries
    # no composition at all. Emitting it inside the success branch would make
    # readiness conditional on the tier that happens to be available, and a
    # composition-free launch would then never become ready.
    #
    # The pre-composition probe stays where it is. It is what stops an inherited
    # database *before* construction, so recovery processing never begins; the
    # post-construction check is not a substitute for it.
    _emit_bounded(_hello(session, challenge, key))

    shutdown_request_id: str | None = None
    synthetic_registered = False
    pairing_issued = False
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

            if native04 and kind == "channel.shutdown" and payload == {}:
                shutdown_request_id = request_id
                break
            if metadata_only and kind not in METADATA_ONLY_ALLOWED_KINDS:
                # Backend-side refusal, not an operator instruction. The
                # campaign's whole claim is that it *cannot* mutate; that has
                # to be true of a peer that asks anyway, or it is a claim
                # about the caller's good manners.
                response_kind = "live.error"
                response_payload = _error_payload("metadata_only_launch_refused")
            elif metadata_only and not _metadata_only_payload_admitted(
                kind, payload, metadata_only_root
            ):
                # Being on the allowlist is necessary, not sufficient. A
                # context authorization that asks for the buffer is the same
                # kind as one that asks for metadata; the difference is in the
                # payload, so that is where it is decided - before the bridge
                # can acquire anything.
                response_kind = "live.error"
                response_payload = _error_payload("metadata_only_launch_refused")
            elif kind == _PING_KIND:
                if payload != {"text": "synthetic-only"}:
                    raise ValueError("unsupported synthetic channel message")
                response_kind = "demo.pong"
                response_payload = {"text": "synthetic-only"}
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
                        if native04 and kind == "project.register":
                            recovery = result.get("deferredRecovery", {})
                            synthetic_registered = (
                                result.get("alias") == "synthetic-workspace"
                                and isinstance(recovery, dict)
                                and recovery.get("status") == "observation_only"
                                and recovery.get("fresh") is True
                            )
            elif kind == "coding.pairing.create":
                if payload != {}:
                    raise ValueError("coding pairing request must be empty")
                if native04 and (not synthetic_registered or pairing_issued):
                    response_kind = "coding.pairing"
                    response_payload = {
                        "status": "unavailable",
                        "reason": "pairing_already_issued"
                        if pairing_issued
                        else "synthetic_registration_required",
                    }
                elif coding_host is None:
                    response_kind = "coding.pairing"
                    response_payload = {
                        "status": "unavailable",
                        "reason": "composition_unavailable",
                    }
                else:
                    response_kind = "coding.pairing"
                    response_payload = coding_host.create_pairing_code()
                    pairing_issued = response_payload.get("status") == "ready"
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
                        attest_metadata=native04,
                    )
                    if coding_host
                    else {"status": "unavailable", "reason": "composition_unavailable"}
                )
            elif kind == "coding.sources.authorize":
                session_id = payload.get("sessionId")
                resource_ids = payload.get("resourceIds")
                observation_id = payload.get("observationId")
                revision = payload.get("observationRevision")
                digest = payload.get("observationDigest")
                if (
                    set(payload)
                    != {
                        "sessionId",
                        "observationId",
                        "observationRevision",
                        "observationDigest",
                        "resourceIds",
                    }
                    or not isinstance(session_id, str)
                    or not re.fullmatch(r"[a-f0-9]{32}", session_id)
                    or not isinstance(observation_id, str)
                    or not re.fullmatch(r"[a-f0-9]{32}", observation_id)
                    or type(revision) is not int
                    or revision < 1
                    or not isinstance(digest, str)
                    or not re.fullmatch(r"[a-f0-9]{64}", digest)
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
                    coding_host.authorize_source_resources(
                        session_id,
                        ContextObservation(observation_id, revision, digest),
                        tuple(resource_ids),
                    )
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
                reviewed_digest = payload.get("reviewSha256")
                if (
                    set(payload) != {"sessionId", "inspectionRef", "reviewSha256"}
                    or not isinstance(session_id, str)
                    or not re.fullmatch(r"[a-f0-9]{32}", session_id)
                    or not isinstance(inspection_ref, str)
                    or not re.fullmatch(r"[a-f0-9]{32}", inspection_ref)
                    or not isinstance(reviewed_digest, str)
                    or not re.fullmatch(r"[a-f0-9]{64}", reviewed_digest)
                ):
                    raise ValueError("repository inclusion request is invalid")
                response_kind = "coding.repository.authorized"
                response_payload = (
                    coding_host.authorize_repository_inclusion(
                        session_id, inspection_ref, reviewed_digest
                    )
                    if coding_host
                    else {"status": "unavailable", "reason": "composition_unavailable"}
                )
            elif kind == "coding.goal.start":
                goal = payload.get("goal")
                session_id = payload.get("sessionId")
                observation_id = payload.get("observationId")
                observation_revision = payload.get("observationRevision")
                observation_digest = payload.get("observationDigest")
                source_refs = payload.get("sourceRefs", [])
                repository_refs = payload.get("repositoryRefs", [])
                required = {
                    "goal",
                    "sessionId",
                    "observationId",
                    "observationRevision",
                    "observationDigest",
                }
                if (
                    not required <= set(payload)
                    or not set(payload) - required <= {"sourceRefs", "repositoryRefs"}
                    or not isinstance(source_refs, list)
                    or len(source_refs) > 16
                    or not isinstance(repository_refs, list)
                    or len(repository_refs) > 1
                    or any(
                        not isinstance(ref, str) or not re.fullmatch(r"[a-f0-9]{32}", ref)
                        for ref in (*source_refs, *repository_refs)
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
                response_kind = "coding.operation.started"
                response_payload = (
                    coding_host.start_proposal_operation(
                        owner_session_id=session_id,
                        owner_channel_session_id=session,
                        owner_request_id=request_id,
                        goal=goal,
                        observation_id=observation_id,
                        observation_revision=observation_revision,
                        observation_digest=observation_digest,
                        source_refs=tuple(source_refs),
                        repository_refs=tuple(repository_refs),
                    )
                    if coding_host is not None and live_bridge is not None
                    else {"status": "unavailable", "reason": "composition_unavailable"}
                )
            elif kind in {
                "coding.operation.status",
                "coding.operation.cancel",
                "coding.operation.result",
            }:
                session_id = payload.get("sessionId")
                operation_id = payload.get("operationId")
                if (
                    set(payload) != {"sessionId", "operationId"}
                    or not isinstance(session_id, str)
                    or not re.fullmatch(r"[a-f0-9]{32}", session_id)
                    or not isinstance(operation_id, str)
                    or not re.fullmatch(r"[a-f0-9]{32}", operation_id)
                ):
                    raise ValueError("coding operation request is invalid")
                if coding_host is None or live_bridge is None:
                    operation_result: Any = {
                        "status": "unavailable",
                        "reason": "composition_unavailable",
                    }
                elif kind == "coding.operation.status":
                    operation_result = coding_host.proposal_operation_status(
                        session_id=session_id, channel_session_id=session, operation_id=operation_id
                    )
                elif kind == "coding.operation.cancel":
                    operation_result = coding_host.cancel_proposal_operation(
                        session_id=session_id, channel_session_id=session, operation_id=operation_id
                    )
                else:
                    operation_result = coding_host.take_proposal_operation_result(
                        session_id=session_id, channel_session_id=session, operation_id=operation_id
                    )
                    if isinstance(operation_result, tuple):
                        proposal_payload, post_images = operation_result
                        try:
                            live_bridge.attach_coding_post_images(
                                task_id=UUID(str(proposal_payload["taskId"])),
                                session_id=session_id,
                                proposed_content_by_resource=post_images,
                            )
                            operation_result = proposal_payload
                        except Exception:
                            operation_result = {
                                "status": "unavailable",
                                "reason": "coding_plan_binding_failed",
                            }
                response_kind = {
                    "coding.operation.status": "coding.operation.status",
                    "coding.operation.cancel": "coding.operation.cancelled",
                    "coding.operation.result": "coding.operation.result",
                }[kind]
                response_payload = operation_result
            elif kind in _VOICE_KINDS:
                method_name, success_kind = _VOICE_KINDS[kind]
                if not voice_operations_allowed:
                    # Controlled launches (metadata-only, Native-04,
                    # acceptance fixture) refuse voice at the authority
                    # boundary — not merely in Electron.
                    response_kind = "voice.error"
                    response_payload = _error_payload(
                        "voice_operations_refused_in_controlled_launch"
                    )
                elif voice_bridge is None:
                    response_kind = "voice.error"
                    response_payload = _error_payload("voice_unavailable")
                else:
                    try:
                        result = getattr(voice_bridge, method_name)(payload)
                    except VoiceBridgeRefused as exc:
                        response_kind = "voice.error"
                        response_payload = _error_payload(exc.reason)
                    except Exception:
                        response_kind = "voice.error"
                        response_payload = _error_payload("voice_operation_failed")
                    else:
                        if result.get("status") == "unavailable":
                            response_kind = "voice.error"
                            response_payload = _error_payload(
                                str(result.get("reason", "voice_unavailable"))
                            )
                        else:
                            response_kind = success_kind
                            response_payload = result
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
        with contextlib.ExitStack() as cleanup:
            if app_store is not None:
                cleanup.callback(app_store.close)
            if bridge is not None:
                cleanup.callback(bridge.close)
            if composition is not None:
                cleanup.callback(composition.close)
            if phase3_composition is not None:
                cleanup.callback(phase3_composition.shutdown)
            if coding_host is not None:
                if shutdown_request_id is None:
                    cleanup.callback(coding_host.close)
                else:
                    cleanup.callback(coding_host.close, require_closed=True)
            if voice_bridge is not None:
                # Voice workers, consent, capture, playback and event
                # subscriptions are owned by the channel session and
                # released with it (WP1/WP10-12).
                cleanup.callback(voice_bridge.shutdown)
    if shutdown_request_id is not None:
        _emit_bounded(
            _response(
                "channel.shutdown.complete",
                session=session,
                seq=outbound_seq,
                request_id=shutdown_request_id,
                payload={"status": "closed"},
                key=key,
            )
        )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (EOFError, OSError, ValueError, UnicodeError):
        raise SystemExit(2) from None
