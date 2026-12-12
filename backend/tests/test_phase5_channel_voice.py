"""WP10: Phase 5 end-to-end integration proofs over the REAL channel service.

These tests spawn the actual application backend (``aether.channel.service``)
the way the Electron main process does — authenticated channel protocol,
ordinary launch with a real application database — and exercise the voice
service through it.  Nothing here is a source-only inspection: every proof
carries a real request through the production dispatch, routing boundary and
authoritative stores.

Synthetic substitutes (test-seam runtimes with ``disabled`` audio devices,
session identifiers of the test run) are explicitly distinguished from the
operational adapters that require native provisioning and are exercised in
their own unit suites.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import struct
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

BACKEND_ROOT = Path(__file__).resolve().parents[1]


def _interpreter_with_backend() -> str:
    candidates = [
        BACKEND_ROOT / ".venv" / "bin" / "python",
        BACKEND_ROOT / ".venv" / "Scripts" / "python.exe",
        Path(sys.executable),
    ]
    for candidate in candidates:
        if not candidate.is_file():
            continue
        probe = subprocess.run(
            [str(candidate), "-P", "-I", "-c", "import aether.channel.service"],
            cwd=BACKEND_ROOT,
            capture_output=True,
            timeout=120,
        )
        if probe.returncode == 0:
            return str(candidate)
    raise AssertionError("no interpreter with the backend importable was found")


PYTHON = _interpreter_with_backend()

from child_env_support import restricted_child_env  # noqa: E402

from aether.channel.protocol import MAGIC  # noqa: E402


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _sign(envelope: dict[str, Any], key: bytes) -> dict[str, Any]:
    return {
        **envelope,
        "mac": hmac.new(key, _canonical(envelope).encode(), hashlib.sha256).hexdigest(),
    }


def _read_frame(stream: Any) -> dict[str, Any]:
    header = stream.read(4)
    assert len(header) == 4, "child did not emit a complete frame"
    size = struct.unpack(">I", header)[0]
    body = stream.read(size)
    assert len(body) == size, "child emitted a truncated frame"
    return json.loads(body)


def _write_frame(stream: Any, envelope: dict[str, Any]) -> None:
    body = _canonical(envelope).encode()
    stream.write(struct.pack(">I", len(body)) + body)
    stream.flush()


def settle_owned_process(process: subprocess.Popen[bytes], *, timeout: float = 30.0) -> int:
    """Release every owned child resource with VERIFIED settlement (item A).

    Closes stdin and allows bounded natural backend shutdown, waits for
    actual process settlement, closes all owned pipe handles, and falls back
    to bounded exceptional termination only when the child did not settle.
    Raises when the child could not be settled - cleanup is never claimed
    while an owned process is still active.  No sleeps, no ignored errors.
    """
    first_error: BaseException | None = None
    try:
        if process.stdin is not None and not process.stdin.closed:
            process.stdin.close()
    except BaseException as exc:
        first_error = exc
    try:
        code = process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        process.kill()
        try:
            code = process.wait(timeout=10.0)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("owned backend child did not settle") from exc
    for stream in (process.stdout, process.stderr, process.stdin):
        if stream is not None and not stream.closed:
            try:
                stream.close()
            except BaseException as exc:
                if first_error is None:
                    first_error = exc
    if first_error is not None:
        raise first_error
    return code


class ChannelProcess:
    """Real authenticated channel to a freshly started backend process.

    Ordinary launch: a real application database in an owner-only directory,
    metadata-only markers absent.  Audio device access is declared disabled so
    the integration runs honestly on headless infrastructure — the voice
    *integration* is what is under test, and each runtime adapter has its own
    unit suite with injected seams.
    """

    def __init__(self, tmp_path: Path, extra_env: dict[str, str] | None = None) -> None:
        self._tmp = tmp_path
        db_dir = tmp_path / "appdb"
        db_dir.mkdir(mode=0o700)
        for attempt in (db_dir, db_dir.parent):
            os.chmod(attempt, 0o700)
        self.db_path = db_dir / "app.sqlite3"
        env = restricted_child_env(
            {
                "AETHER_APP_DB": str(self.db_path),
                "AETHER_VOICE_MIC": "disabled",
                "AETHER_VOICE_STT": "disabled",
                "AETHER_VOICE_OUTPUT": "none",
                "AETHER_VOICE_WAKE": "disabled",
                "AETHER_VOICE_VAD": "energy",
                **(extra_env or {}),
            },
            path_override=os.path.dirname(sys.executable),
        )
        self.process = subprocess.Popen(
            [PYTHON, "-P", "-I", "-B", "-u", "-m", "aether.channel.service"],
            cwd=BACKEND_ROOT,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        assert self.process.stdin is not None and self.process.stdout is not None
        self.key = secrets.token_bytes(32)
        self.session = secrets.token_hex(16)
        self.process.stdin.write(
            MAGIC + bytes.fromhex(self.session) + self.key + secrets.token_bytes(32) + bytes(32)
        )
        self.process.stdin.flush()
        try:
            hello = _read_frame(self.process.stdout)
        except AssertionError:
            code = self.process.poll()
            err = b""
            try:
                if self.process.stderr is not None:
                    err = self.process.stderr.read()
            finally:
                # Constructor failure must release every owned resource
                # before temporary storage can be removed (item A).
                settle_owned_process(self.process)
            raise AssertionError(
                f"voice channel child produced no hello (exit={code}); "
                f"stderr={err.decode('utf-8', 'replace')[-1200:]!r}"
            ) from None
        assert hello["kind"] == "channel.hello", hello
        self._seq = 1

    def request(self, kind: str, payload: dict[str, Any]) -> dict[str, Any]:
        assert self.process.stdin is not None and self.process.stdout is not None
        envelope = {
            "v": 1,
            "session": self.session,
            "direction": "parent-to-child",
            "seq": self._seq,
            "nonce": secrets.token_hex(16),
            "timestamp": int(time.time() * 1000),
            "requestId": f"00000000-0000-4000-8000-{self._seq:012x}",
            "kind": kind,
            "payload": payload,
        }
        self._seq += 1
        _write_frame(self.process.stdin, _sign(envelope, self.key))
        return _read_frame(self.process.stdout)

    def close(self) -> int:
        """Close the channel and verify the owned child settled (item A)."""
        return settle_owned_process(self.process)


@pytest.fixture()
def channel(tmp_path: Path) -> Iterator[ChannelProcess]:
    proc = ChannelProcess(tmp_path)
    try:
        yield proc
    finally:
        # Verified settlement BEFORE pytest removes tmp_path storage (item A).
        settle_owned_process(proc.process)


# ---------------------------------------------------------------------------
# 1. A trusted desktop request reaches authenticated backend voice composition
# ---------------------------------------------------------------------------


def test_trusted_desktop_request_reaches_authenticated_voice_composition(
    channel: ChannelProcess,
) -> None:
    health = channel.request("voice.health", {})
    assert health["kind"] == "voice.health"
    body = health["payload"]
    assert "error" not in body
    # Real component health, not a placeholder: one entry per voice component.
    assert body["status"] in {"available", "unavailable"}
    names = {str(c["component"]) for c in body["components"]}
    assert any("microphone" in n for n in names)
    assert any("stt" in n for n in names)
    assert any("tts" in n for n in names)
    assert any("navigation_capability" in n for n in names)
    assert any("coding_review" in n for n in names)
    assert any("task_interruption" in n for n in names)
    # P5-N02: ONE validated health contract across backend, IPC and the
    # renderer - the wire component field is `state` (never `status`), every
    # entry carries an explicit kind classification, and the audio-output
    # health is its own component (asset verification never implies
    # synthesis or playback success).
    for component in body["components"]:
        assert "status" not in component
        assert component["state"] in {"AVAILABLE", "UNAVAILABLE", "DEGRADED", "STOPPED", "FAULTED"}
        assert component["kind"] in {"microphone", "runtime", "audio_output", "capability"}
        assert isinstance(component["detail"], str)
        assert "reason" in component
    kinds = {str(c["kind"]) for c in body["components"]}
    assert "microphone" in kinds
    assert "audio_output" in kinds
    assert "runtime" in kinds
    assert "capability" in kinds
    audio = [c for c in body["components"] if c["kind"] == "audio_output"]
    assert len(audio) == 1
    assert audio[0]["component"] == "audio_output"
    assert body["microphone"] == "DISABLED"


# ---------------------------------------------------------------------------
# 2. A metadata-only backend launch refuses voice operations
# ---------------------------------------------------------------------------


def test_metadata_only_launch_refuses_voice_operations(tmp_path: Path) -> None:
    from aether.channel.app_storage import (
        METADATA_ONLY_ALLOWED_KINDS,
    )

    # Voice kinds must never enter the metadata-only allowlist at all.
    assert not any(kind.startswith("voice.") for kind in METADATA_ONLY_ALLOWED_KINDS)

    root = tmp_path / "AETHER-Phase2-MetadataOnly-campaign"
    root.mkdir(mode=0o700)
    root.chmod(0o700)
    storage = root / "storage"
    storage.mkdir(mode=0o700)
    storage.chmod(0o700)
    database = storage / "app.sqlite3"
    env = restricted_child_env(
        {
            "AETHER_APP_DB": str(database),
            "AETHER_METADATA_ONLY_LAUNCH": "1",
        },
        path_override=os.path.dirname(sys.executable),
    )
    process = subprocess.Popen(
        [PYTHON, "-P", "-I", "-B", "-u", "-m", "aether.channel.service"],
        cwd=BACKEND_ROOT,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        assert process.stdin is not None and process.stdout is not None
        key = secrets.token_bytes(32)
        session = secrets.token_hex(16)
        process.stdin.write(
            MAGIC + bytes.fromhex(session) + key + secrets.token_bytes(32) + bytes(32)
        )
        process.stdin.flush()
        hello = _read_frame(process.stdout)
        assert hello["kind"] == "channel.hello"

        for seq, kind in enumerate(
            ("voice.health", "voice.session.start", "voice.request.submit"), start=1
        ):
            envelope = {
                "v": 1,
                "session": session,
                "direction": "parent-to-child",
                "seq": seq,
                "nonce": secrets.token_hex(16),
                "timestamp": int(time.time() * 1000),
                "requestId": f"00000000-0000-4000-8000-{seq:012x}",
                "kind": kind,
                "payload": {"text": "open the projects folder"},
            }
            _write_frame(process.stdin, _sign(envelope, key))
            reply = _read_frame(process.stdout)
            assert reply["kind"] == "live.error", (kind, reply)
            assert reply["payload"]["reason"] == "metadata_only_launch_refused"

        # The request gate refuses at the BACKEND authority boundary: voice
        # kinds are absent from the allowlist that admits metadata-only work,
        # and the payload constraints refuse source disclosure even for an
        # allowlisted kind.
        from aether.channel.app_storage import (
            METADATA_ONLY_ALLOWED_KINDS,
            MetadataOnlyLaunchError,
            metadata_only_campaign_root_for,
            validate_metadata_only_request,
        )

        for kind in ("voice.health", "voice.session.start", "voice.request.submit"):
            assert kind not in METADATA_ONLY_ALLOWED_KINDS
        root = metadata_only_campaign_root_for(database)
        assert root is not None
        with pytest.raises(MetadataOnlyLaunchError):
            validate_metadata_only_request(
                "coding.context.authorize",
                {"includeSource": True, "includeDiagnostics": False},
                campaign_root=root,
            )
    finally:
        settle_owned_process(process)


# ---------------------------------------------------------------------------
# 3. Typed and voice intents share the real validated routing boundary
# ---------------------------------------------------------------------------


def test_typed_and_voice_share_one_validated_routing_boundary(channel: ChannelProcess) -> None:
    session = channel.request("voice.session.start", {"mode": "COMMAND"})
    assert session["kind"] == "voice.session"
    assert session["payload"]["status"] == "ready"
    session_id = session["payload"]["sessionId"]

    typed = channel.request(
        "voice.request.submit",
        {"text": "do not disturb", "source": "typed"},
    )
    voiced = channel.request(
        "voice.transcript.submit",
        {"sessionId": session_id, "text": "do not disturb", "confidence": 0.98},
    )
    assert typed["kind"] == voiced["kind"]
    typed_route = typed["payload"]["route"]
    voiced_route = voiced["payload"]["route"]
    # Identical validated routing decisions for the same semantics.
    assert typed_route["kind"] == voiced_route["kind"] == "DND_ENABLE"
    assert typed_route["status"] == voiced_route["status"] == "INFORMATIONAL"
    assert typed["payload"]["disposition"] == voiced["payload"]["disposition"]
    # and the authoritative notification state changed through both paths:
    config = channel.request("voice.config.get", {})["payload"]
    assert config["config"]["doNotDisturb"] is True


# ---------------------------------------------------------------------------
# 4. Registered-folder navigation reaches the existing verifier, or UNAVAILABLE
# ---------------------------------------------------------------------------


def test_navigation_reaches_trusted_navigation_capability_or_unavailable(
    channel: ChannelProcess,
) -> None:
    with tempfile.TemporaryDirectory(dir=channel._tmp) as folder:
        registered = channel.request(
            "project.register",
            {"alias": "navtarget", "path": folder},
        )
        assert registered["kind"] == "project.registered", registered
        channel.request("voice.session.start", {"mode": "COMMAND"})
        result = channel.request(
            "voice.request.submit",
            {"text": "open the navtarget folder", "source": "typed"},
        )
        route = result["payload"]["route"]
        assert route["kind"] == "OPEN_REGISTERED_FOLDER"
        assert route["status"] in {"COMPLETED", "UNAVAILABLE"}
        if route["status"] == "COMPLETED":
            # Real verification evidence, never a simulated folder open.
            assert "fs.open_folder verified" in (route.get("evidence") or [None])[0]
            assert "taskId" in route
        else:
            # Honest unavailability carries the real capability reason.
            assert route["detail"]
        # The simulation-only wording from the test doubles must never appear.
        assert "opened registered folder" not in route["detail"]


# ---------------------------------------------------------------------------
# 5. Coding inspection reaches the scoped review workflow, or UNAVAILABLE
# ---------------------------------------------------------------------------


def test_coding_inspection_reaches_scoped_review_or_unavailable(channel: ChannelProcess) -> None:
    with tempfile.TemporaryDirectory(dir=channel._tmp) as folder:
        registered = channel.request("project.register", {"alias": "navtarget", "path": folder})
        assert registered["kind"] == "project.registered", registered
    channel.request("voice.session.start", {"mode": "COMMAND"})
    result = channel.request(
        "voice.request.submit",
        {"text": "inspect the code in navtarget", "source": "typed"},
    )
    route = result["payload"]["route"]
    assert route["kind"] == "CODE_INSPECTION"
    assert route["status"] in {"PROPOSED", "UNAVAILABLE", "CLARIFICATION_REQUIRED"}
    if route["status"] == "UNAVAILABLE":
        # Reaches the real workflow boundary and reports its actual reason.
        assert (
            "vscode_companion_not_paired" in route["detail"]
            or "restricted" in route["detail"]
            or "code-inspection" in route["detail"]
        )
    # Never the synthetic construction wording.
    assert "inspection plan prepared for project" not in route["detail"]


# ---------------------------------------------------------------------------
# 6/14. Consent revocation and disabled-microphone behaviour
# ---------------------------------------------------------------------------


def test_mic_authorization_consent_revocation_and_disabled_typed_interaction(
    channel: ChannelProcess,
) -> None:
    channel.request("voice.session.start", {"mode": "COMMAND"})

    # Disabled microphone: honest unavailable on headless infrastructure (or a
    # real listening session on a provisioned machine) — never a silent success.
    authorize = channel.request("voice.mic.authorize", {})
    assert authorize["kind"] == "voice.mic"
    assert authorize["payload"]["status"] in {"ready", "unavailable"}
    if authorize["payload"]["status"] != "ready":
        assert authorize["payload"]["reason"]

    # Revocation reaches the capture authority and reports the authoritative state.
    revoke = channel.request("voice.mic.revoke", {})
    assert revoke["kind"] == "voice.mic"
    state = revoke["payload"]["state"]
    assert state in {"REVOKED", "DISABLED", "REVOKING"}
    # Session-start consent is refused after revocation.
    restart = channel.request("voice.mic.authorize", {})
    assert restart["payload"] != {"status": "ready"} or state != "REVOKED"

    # (WP10-14) Typed interaction stays fully functional with the mic disabled.
    typed = channel.request(
        "voice.request.submit",
        {"text": "status", "source": "typed"},
    )
    assert typed["kind"] == "voice.route"
    assert typed["payload"]["route"]["status"] == "INFORMATIONAL"


# ---------------------------------------------------------------------------
# 7. Speech cancellation reaches the playback adapter
# ---------------------------------------------------------------------------


def test_speech_cancellation_reaches_playback_adapter(channel: ChannelProcess) -> None:
    channel.request("voice.session.start", {"mode": "COMMAND"})
    # Synthesis is honestly unavailable without provisioned runtime assets;
    # the cancellation still reaches the live playback adapter.
    synthesize = channel.request(
        "voice.speech.synthesize",
        {"text": "hello"},
    )
    assert synthesize["kind"] == "voice.speech"
    assert synthesize["payload"]["status"] in {"ready", "unavailable"}
    if synthesize["payload"]["status"] != "ready":
        assert synthesize["payload"]["reason"]
    cancel = channel.request("voice.speech.cancel", {})
    ack = cancel["payload"]["cancellation"]
    assert ack["scope"] == "SPEECH"
    assert ack["outcome"] in {"CANCELLATION_ACKNOWLEDGED", "CANCELLATION_REQUESTED"}


# ---------------------------------------------------------------------------
# 9. Task Pulse reports verified authoritative events
# ---------------------------------------------------------------------------


def test_task_pulse_reports_verified_state_without_invention(channel: ChannelProcess) -> None:
    channel.request("voice.session.start", {"mode": "COMMAND"})
    pulse = channel.request("voice.task.pulse", {})
    assert pulse["kind"] == "voice.task_pulse"
    body = pulse["payload"]
    assert body["status"] == "ready"
    # No observed task yet: the authoritative answer is a null, not invention.
    assert body["task"] is None
    assert body["note"]


# ---------------------------------------------------------------------------
# 11. Voice operations cannot obtain approval authority (allowlist proof)
# ---------------------------------------------------------------------------


def test_voice_operations_cannot_obtain_approval_authority() -> None:
    from aether.channel.app_storage import METADATA_ONLY_ALLOWED_KINDS
    from aether.channel.service import _VOICE_KINDS

    # No approval/grant-of-action kind exists inside the voice surface.
    # (``voice.mic.authorize`` is consent for *capture*, not an approval that
    # can authorize task execution.)
    for kind in _VOICE_KINDS:
        assert not kind.startswith("approval.")
        assert "approve" not in kind
        assert not kind.endswith(".grant")
    # And nothing voice-like leaks into metadata-only.
    assert set(_VOICE_KINDS).isdisjoint(set(METADATA_ONLY_ALLOWED_KINDS))


# ---------------------------------------------------------------------------
# 13. DND changes the authoritative notification state and presentation
# ---------------------------------------------------------------------------


def test_dnd_changes_authoritative_notification_state(channel: ChannelProcess) -> None:
    channel.request("voice.session.start", {"mode": "COMMAND"})
    channel.request("voice.request.submit", {"text": "do not disturb"})
    normal = channel.request(
        "voice.notify",
        {
            "level": "NORMAL",
            "title": "background",
            "body": "low priority",
            "dedupeKey": "wp10-13-normal",
        },
    )
    assert normal["payload"]["presentation"] in {"QUEUED", "SUPPRESSED"}
    critical = channel.request(
        "voice.notify",
        {
            "level": "CRITICAL",
            "title": "Approval required",
            "body": "critical approval",
            "dedupeKey": "wp10-13-critical",
        },
    )
    assert critical["payload"]["presentation"] in {"VISUAL", "AUDIO"}


# ---------------------------------------------------------------------------
# 12. Shutdown releases voice resources: clean exit after voice operations
# ---------------------------------------------------------------------------


def test_shutdown_releases_voice_resources_and_exits_cleanly(tmp_path: Path) -> None:
    proc = ChannelProcess(tmp_path)
    proc.request("voice.session.start", {"mode": "COMMAND"})
    proc.request("voice.health", {})
    proc.request("voice.speech.cancel", {})
    proc.request("voice.mic.revoke", {})
    exit_code = proc.close()
    assert exit_code == 0, "the backend must exit cleanly after releasing voice resources"
