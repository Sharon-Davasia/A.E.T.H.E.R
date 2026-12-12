"""Phase 5 voice contracts: strict validation, bounds and failure vocabulary."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from aether.voice.contracts import (
    VOICE_CONTRACT_VERSION,
    AmbiguityReport,
    AudioSegmentMeta,
    CancellationAck,
    CancellationOutcome,
    CancellationScope,
    CommandMode,
    ConfidenceReport,
    ListeningSession,
    MicrophonePermission,
    MicrophonePermissionState,
    RuntimeComponentState,
    RuntimeHealth,
    SpeechChunk,
    SpeechChunkState,
    SynthesisRequest,
    TranscriptionResult,
    VoiceConfig,
    VoiceFailure,
    VoiceFailureCode,
    VoiceIntent,
    VoiceIntentKind,
    WakeEvent,
)

_NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)


def test_contract_version_is_pinned() -> None:
    assert VOICE_CONTRACT_VERSION == "1.0"


def test_microphone_disabled_by_default() -> None:
    config = VoiceConfig()
    assert config.microphone_enabled is False
    permission = MicrophonePermission()
    assert permission.state is MicrophonePermissionState.DISABLED
    assert permission.may_capture is False
    assert permission.scope == "microphone_capture"


def test_config_rejects_inconsistent_shapes() -> None:
    with pytest.raises(ValidationError):
        VoiceConfig(wake_word_enabled=True, wake_word_engine="disabled")
    with pytest.raises(ValidationError):
        VoiceConfig(push_to_talk_enabled=True, push_to_talk_shortcut="")
    with pytest.raises(ValidationError):
        VoiceConfig(min_utterance_ms=5_000, max_utterance_ms=1_000)
    with pytest.raises(ValidationError):
        VoiceConfig(max_utterance_ms=50_000, max_recording_ms=10_000)
    with pytest.raises(ValidationError):
        VoiceConfig(follow_up_window_seconds=120.0, follow_up_max_total_seconds=60.0)


def test_config_defaults_match_master_spec() -> None:
    config = VoiceConfig()
    assert config.wake_phrase == "Hey Aether"
    assert config.follow_up_window_seconds == 6.0
    # P5-N14 (WP6): follow-up CAPTURE is disabled by default - the initial
    # acceptance is push-to-talk only and no capture opens merely because a
    # response finished speaking.
    assert config.follow_up_enabled is False


def test_config_is_strict_and_bounded() -> None:
    with pytest.raises(ValidationError):
        VoiceConfig(unknown_option=True)  # type: ignore[call-arg]
    with pytest.raises(ValidationError):
        VoiceConfig(wake_phrase="x")  # too short
    with pytest.raises(ValidationError):
        VoiceConfig(stt_language="english that is far too long to be valid")


def test_listening_session_bounds() -> None:
    session = ListeningSession(
        session_id="s-1",
        generation=1,
        started_at=_NOW,
        expires_at=_NOW + timedelta(minutes=5),
    )
    assert session.mode is CommandMode.COMMAND
    with pytest.raises(ValidationError):
        ListeningSession(
            session_id="s-1",
            generation=1,
            started_at=_NOW,
            expires_at=_NOW,
        )


def test_wake_event_is_never_authentication() -> None:
    event = WakeEvent(
        event_id="w-1",
        session_id="s-1",
        phrase="Hey Aether",
        detected_at=_NOW,
        score=0.8,
        sensitivity=0.5,
    )
    assert event.source == "wake_word"
    assert not hasattr(event, "authorization_weight")


def test_audio_segment_metadata_bounds() -> None:
    meta = AudioSegmentMeta(
        segment_id="seg-1",
        session_id="s-1",
        generation=2,
        started_at=_NOW,
        ended_at=_NOW + timedelta(seconds=1),
        sample_rate_hz=16_000,
        channels=1,
        frame_count=10,
        pcm_bytes=3200,
        pcm_sha256="a" * 64,
    )
    assert len(meta.pcm_sha256) == 64
    with pytest.raises(ValidationError):
        AudioSegmentMeta(
            segment_id="seg-1",
            session_id="s-1",
            generation=2,
            started_at=_NOW,
            ended_at=_NOW,
            sample_rate_hz=16_000,
            channels=1,
            frame_count=10,
            pcm_bytes=3200,
            pcm_sha256="a" * 64,
        )


def test_confidence_is_never_fabricated() -> None:
    with pytest.raises(ValidationError):
        ConfidenceReport(value=0.5, source="none")
    with pytest.raises(ValidationError):
        ConfidenceReport(value=None, source="runtime")
    assert ConfidenceReport().value is None
    assert ConfidenceReport(value=0.5, source="runtime").source == "runtime"


def test_ambiguity_requires_prompt() -> None:
    with pytest.raises(ValidationError):
        AmbiguityReport(is_ambiguous=True)
    report = AmbiguityReport(
        is_ambiguous=True,
        clarification_prompt="Which file?",
        candidates=("a", "b"),
    )
    assert report.clarification_prompt == "Which file?"


def test_refused_transcript_carries_no_text() -> None:
    with pytest.raises(ValidationError):
        TranscriptionResult(
            result_id="r-1",
            segment_id="seg-1",
            session_id="s-1",
            generation=1,
            text="",
            created_at=_NOW,
            refused=True,
        )
    result = TranscriptionResult(
        result_id="r-1",
        segment_id="seg-1",
        session_id="s-1",
        generation=1,
        text="",
        created_at=_NOW,
        refused=True,
        refusal_reason=VoiceFailureCode.TRANSCRIPT_REFUSED,
    )
    assert result.refused is True


def test_voice_intent_never_carries_authorization() -> None:
    intent = VoiceIntent(
        intent_id="i-1",
        session_id="s-1",
        source_result_id="r-1",
        kind=VoiceIntentKind.OPEN_REGISTERED_FOLDER,
        utterance="open projects",
        created_at=_NOW,
        expires_at=_NOW + timedelta(minutes=1),
    )
    assert intent.authorization_weight == "none"
    with pytest.raises(ValidationError):
        VoiceIntent(
            intent_id="i-1",
            session_id="s-1",
            source_result_id="r-1",
            kind=VoiceIntentKind.OPEN_REGISTERED_FOLDER,
            utterance="open projects",
            created_at=_NOW,
            expires_at=_NOW + timedelta(minutes=1),
            authorization_weight="elevated",  # type: ignore[arg-type]
        )
    with pytest.raises(ValidationError):
        VoiceIntent(
            intent_id="i-1",
            session_id="s-1",
            source_result_id="r-1",
            kind=VoiceIntentKind.UNKNOWN,
            utterance="x",
            created_at=_NOW + timedelta(minutes=2),
            expires_at=_NOW,
        )


def test_speech_chunk_states() -> None:
    chunk = SpeechChunk(
        chunk_id="c-1",
        request_id="req-1",
        session_id="s-1",
        generation=1,
        sequence=0,
        text="Hello.",
        created_at=_NOW,
        duration_ms=500,
    )
    assert chunk.state is SpeechChunkState.QUEUED


def test_synthesis_request_bounds() -> None:
    with pytest.raises(ValidationError):
        SynthesisRequest(
            request_id="req-1",
            session_id="s-1",
            generation=1,
            text="",
            created_at=_NOW,
        )


def test_cancellation_ack_requires_acknowledgement() -> None:
    with pytest.raises(ValidationError):
        CancellationAck(
            ack_id="a-1",
            scope=CancellationScope.TASK,
            outcome=CancellationOutcome.TASK_CANCELLED,
            requested_at=_NOW,
        )
    ack = CancellationAck(
        ack_id="a-1",
        scope=CancellationScope.SPEECH,
        outcome=CancellationOutcome.CANCELLATION_REQUESTED,
        requested_at=_NOW,
    )
    assert ack.acknowledged_at is None


def test_runtime_health_is_truthful() -> None:
    health = RuntimeHealth(
        component="stt.whisper_cpp",
        state=RuntimeComponentState.UNAVAILABLE,
        reason=VoiceFailureCode.RUNTIME_UNAVAILABLE,
        checked_at=_NOW,
    )
    assert health.state is RuntimeComponentState.UNAVAILABLE


def test_failure_reason_is_structured() -> None:
    failure = VoiceFailure(
        code=VoiceFailureCode.DEVICE_LOST,
        message="capture device lost",
        component="voice.microphone",
        retriable=True,
    )
    assert failure.code is VoiceFailureCode.DEVICE_LOST
    with pytest.raises(ValidationError):
        VoiceFailure(
            code=VoiceFailureCode.DEVICE_LOST,
            message="",
            component="voice.microphone",
        )
