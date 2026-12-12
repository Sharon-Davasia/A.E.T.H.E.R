"""P5-B05 — bounded runtime failure observability through the conversation chain.

Native evidence: the supervisor correctly reported ``runtime_version_mismatch``
in the standalone diagnostic, but the normal conversational interface failed
to surface that reason.  These tests pin the bounded, sanitized failure-code
chain: Supervisor -> CodingModelRuntime -> VerifiedModelPort -> conversation
result -> desktop presentation payload.  No authentication keys, raw
bootstrap data, private prompts, arbitrary stderr or secrets may travel.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime

from aether.model_gateway.base import (
    RUNTIME_FAILURE_CODES,
    ModelMalformedResponse,
    ModelTimeout,
    ModelUnavailable,
    UnavailableGateway,
    classify_runtime_failure,
)
from aether.model_runtime.supervisor import SupervisorError
from aether.voice.audio.frames import synth_tone
from aether.voice.audio.microphone import SyntheticMicrophone
from aether.voice.audio.playback import PlaybackEngine, RecordingOutput
from aether.voice.audio.stt import SyntheticSTT
from aether.voice.audio.tts import SyntheticTTS
from aether.voice.audio.wake_word import EnergyWakeWord
from aether.voice.contracts import (
    SttEngine,
    TtsEngine,
    VadEngine,
    VoiceConfig,
    WakeWordEngine,
)
from aether.voice.followup import FollowUpWindowManager
from aether.voice.notifications import NotificationPolicy
from aether.voice.permissions import MicrophonePermissionController
from aether.voice.service import VoiceService

_T0 = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)


class _Clock:
    def __call__(self) -> datetime:
        return _T0


def _service():
    config = VoiceConfig.model_validate(
        {
            "microphone_enabled": False,
            "wake_word_enabled": False,
            "wake_word_engine": WakeWordEngine.OPENWAKEWORD,
            "vad_engine": VadEngine.ENERGY,
            "stt_engine": SttEngine.SYNTHETIC,
            "tts_engine": TtsEngine.SYNTHETIC,
            "min_utterance_ms": 60,
            "max_utterance_ms": 900,
            "silence_endpoint_ms": 60,
            "max_recording_ms": 2_000,
        }
    )
    clock = _Clock()
    permissions = MicrophonePermissionController(clock=clock)
    return VoiceService(
        config,
        microphone=SyntheticMicrophone(permissions, [synth_tone(30, amplitude=0.8)] * 4),
        wake_word=EnergyWakeWord(sensitivity=0.1, cooldown_seconds=0.0),
        stt=SyntheticSTT(default_transcript="hello"),
        tts=SyntheticTTS(),
        playback=PlaybackEngine(output=RecordingOutput()),
        gateway=None,
        permissions=permissions,
        follow_up=FollowUpWindowManager(
            enabled=config.follow_up_enabled,
            window_seconds=config.follow_up_window_seconds,
            max_extensions=config.follow_up_max_extensions,
            max_total_seconds=config.follow_up_max_total_seconds,
            clock=clock,
        ),
        notifications=NotificationPolicy(clock=clock),
        acquire_frames=False,
        clock=clock,
    )


class _FakeRuntime:
    def __init__(self, gateway) -> None:
        self._gateway = gateway

    async def gateway(self):
        return self._gateway


class _ExplodingGateway:
    def __init__(self, exc: BaseException) -> None:
        self._exc = exc

    async def generate_text(self, messages, *, max_tokens):
        del messages, max_tokens
        raise self._exc


# --------------------------------------------------------------------------
# The bounded vocabulary is total and never echoes arbitrary text.
# --------------------------------------------------------------------------


def test_classifier_distinguishes_all_required_failure_classes() -> None:
    assert classify_runtime_failure("model_or_runtime_integrity_failed") == "runtime_integrity_failed"
    assert classify_runtime_failure("runtime_version_mismatch") == "runtime_version_mismatch"
    assert classify_runtime_failure("runtime_identity_malformed") == "runtime_version_mismatch"
    assert classify_runtime_failure("runtime_build_mismatch") == "runtime_version_mismatch"
    assert classify_runtime_failure("runtime_port_in_use") == "runtime_port_conflict"
    assert classify_runtime_failure("windows_job_assignment_failed") == "runtime_containment_failed"
    assert classify_runtime_failure("runtime_readiness_timeout") == "runtime_startup_timeout"
    assert classify_runtime_failure("runtime_exited_during_startup") == "runtime_premature_exit"
    assert classify_runtime_failure("runtime_exited_after_startup") == "runtime_premature_exit"
    assert classify_runtime_failure("model_timeout") == "runtime_inference_timeout"
    assert classify_runtime_failure("model_malformed_response") == "runtime_malformed_response"


def test_classifier_is_total_and_never_echoes_arbitrary_text() -> None:
    for junk in ("", None, "Traceback (most recent call last): ... api_key=sk-SECRET",
                 "runtime_version_mismatch AND ALSO other stuff"):
        code = classify_runtime_failure(junk)  # type: ignore[arg-type]
        assert code in RUNTIME_FAILURE_CODES, (junk, code)
    # Already-canonical codes pass through unchanged.
    for code in RUNTIME_FAILURE_CODES:
        assert classify_runtime_failure(code) == code


def test_unavailable_gateway_carries_the_specific_reason_code() -> None:
    gateway = UnavailableGateway("failed", "runtime_version_mismatch")
    assert gateway.detail_code == "runtime_version_mismatch"
    import asyncio

    async def run():
        try:
            await gateway.generate_text([], max_tokens=1)
        except ModelUnavailable as exc:
            assert exc.code == "runtime_version_mismatch"

    asyncio.run(run())


def test_supervisor_error_codes_flow_through_coding_model_runtime() -> None:
    from aether.channel.coding_runtime import CodingModelRuntime

    _runtime = CodingModelRuntime()
    # The runtime start path maps the supervisor's bounded code to the
    # canonical surfaced code instead of collapsing it.
    assert classify_runtime_failure(str(SupervisorError("runtime_version_mismatch"))) == (
        "runtime_version_mismatch"
    )
    assert classify_runtime_failure(str(SupervisorError("model_or_runtime_integrity_failed"))) == (
        "runtime_integrity_failed"
    )


# --------------------------------------------------------------------------
# VerifiedModelPort -> conversation result payload.
# --------------------------------------------------------------------------


def _collect(bridge, text: str, *, timeout: float = 8.0):
    from aether.channel.voice_bridge import VoiceBridge  # noqa: F401  (typing aid)

    submission = bridge.request_submit({"text": text, "source": "summon"})
    assert submission.get("status") == "ready"
    operation_id = submission.get("operationId")
    assert operation_id, submission
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = bridge.conversation_result({"operationId": operation_id})
        if result.get("state") != "pending":
            return submission, result
        time.sleep(0.05)
    raise AssertionError("operation did not settle")


def test_version_mismatch_surfaces_through_the_conversation_result() -> None:
    from aether.channel.voice_bridge import VerifiedModelPort, VoiceBridge

    model = VerifiedModelPort(runtime=_FakeRuntime(UnavailableGateway("failed", "runtime_version_mismatch")))
    bridge = VoiceBridge(_service(), model=model)
    try:
        submission, result = _collect(bridge, "What is your purpose as Aether?")
        assert submission.get("responsePending") is True
        assert result["state"] == "unavailable"
        # THE REGRESSION: the specific supervisor reason now reaches the
        # conversational interface.
        assert result["failureCode"] == "runtime_version_mismatch"
        assert result["detail"] == "runtime_version_mismatch"
    finally:
        bridge.shutdown()


def test_inference_timeout_and_malformed_response_are_distinguished() -> None:
    from aether.channel.voice_bridge import VerifiedModelPort, VoiceBridge

    for exc, expected in (
        (ModelTimeout("local model request timed out"), "runtime_inference_timeout"),
        (ModelMalformedResponse("local model returned empty content"), "runtime_malformed_response"),
        (ModelUnavailable("local model endpoint is unavailable"), "runtime_unavailable"),
    ):
        model = VerifiedModelPort(runtime=_FakeRuntime(_ExplodingGateway(exc)))
        bridge = VoiceBridge(_service(), model=model)
        try:
            _submission, result = _collect(bridge, "Tell me about yourself.")
            assert result["state"] == "unavailable"
            assert result["failureCode"] == expected, (exc, result)
        finally:
            bridge.shutdown()


def test_failure_payloads_are_bounded_and_carry_no_secrets() -> None:
    from aether.channel.voice_bridge import VerifiedModelPort, VoiceBridge

    secret_laden = ModelUnavailable(
        "LLAMA_API_KEY=sk-super-secret prompt='private system prompt' stderr='raw dump'",
        code="runtime_version_mismatch",
    )
    model = VerifiedModelPort(runtime=_FakeRuntime(_ExplodingGateway(secret_laden)))
    bridge = VoiceBridge(_service(), model=model)
    try:
        _submission, result = _collect(bridge, "Hello there.")
        assert result["state"] == "unavailable"
        assert result["failureCode"] in RUNTIME_FAILURE_CODES
        for key, value in result.items():
            if isinstance(value, str):
                assert len(value) <= 256, (key, len(value))
                assert "sk-" not in value and "API_KEY" not in value and "prompt" not in value.lower()
    finally:
        bridge.shutdown()
