"""Phase 5 wake-word suppression and bounded VAD segmentation (B3, B4)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from aether.voice.audio.frames import (
    AudioFrame,
    AudioSegment,
    MalformedAudioError,
    make_frame,
    pcm_rms,
    synth_silence,
    synth_tone,
)
from aether.voice.audio.vad import (
    EnergyVAD,
    SegmentationState,
    SileroVAD,
    SpeechSegmenter,
    VadError,
    make_segmenter,
)
from aether.voice.audio.wake_word import (
    DisabledWakeWord,
    EnergyWakeWord,
    OpenWakeWordDetector,
    RollingAudioBuffer,
    WakeWordSuppression,
    wake_word_for,
)
from aether.voice.contracts import VadEngine, VoiceFailureCode, WakeWordEngine

_T0 = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)


def _frame(pcm: bytes, at: datetime, *, sequence: int = 0, session: str = "s-1") -> AudioFrame:
    return make_frame(session, 1, sequence, 16_000, pcm, captured_at=at)


# ---------------------------------------------------------------------------
# Wake word (B3)
# ---------------------------------------------------------------------------


def test_wake_phrase_is_configurable_and_never_authentication() -> None:
    detector = EnergyWakeWord(phrase="Hey Aether", sensitivity=0.1)
    wake = detector.analyze(_frame(synth_tone(30), _T0))
    assert wake is not None
    assert wake.phrase == "Hey Aether"
    assert not hasattr(wake, "authorization")


def test_suppression_debounce_and_cooldown() -> None:
    suppression = WakeWordSuppression(debounce_seconds=1.0, cooldown_seconds=3.0)
    assert suppression.allow(_T0, score=0.9, sensitivity=0.5) is True
    # Inside cooldown: suppressed.
    assert suppression.allow(_T0 + timedelta(seconds=1.5), score=0.9, sensitivity=0.5) is False
    # After cooldown: allowed.
    assert suppression.allow(_T0 + timedelta(seconds=4.0), score=0.9, sensitivity=0.5) is True


def test_low_score_is_suppressed() -> None:
    suppression = WakeWordSuppression()
    assert suppression.allow(_T0, score=0.1, sensitivity=0.5) is False


def test_playback_self_trigger_suppression() -> None:
    detector = EnergyWakeWord(sensitivity=0.1, cooldown_seconds=0.0)
    detector.mark_playback_active(True)
    assert detector.analyze(_frame(synth_tone(30), _T0)) is None
    detector.mark_playback_active(False)
    assert detector.analyze(_frame(synth_tone(30), _T0)) is not None


def test_disabled_wake_word_reports_unavailable_fallback() -> None:
    detector = DisabledWakeWord()
    health = detector.health()
    assert health.state.value == "UNAVAILABLE"
    assert detector.analyze(_frame(synth_tone(30), _T0)) is None


def test_openwakeword_is_gated_on_runtime_asset_and_license() -> None:
    detector = OpenWakeWordDetector(model_asset_verified=True, model_license_recorded=True)
    health = detector.health()
    # Without the runtime installed, honest unavailability (PTT fallback).
    assert health.state.value == "UNAVAILABLE"
    assert health.reason is VoiceFailureCode.RUNTIME_UNAVAILABLE


def test_rolling_buffer_is_bounded() -> None:
    buffer = RollingAudioBuffer(max_frames=3)
    for index in range(5):
        buffer.push(_frame(synth_tone(10), _T0 + timedelta(milliseconds=10 * index)))
    assert len(buffer) == 3


def test_wake_word_factory_honours_explicit_configuration() -> None:
    assert isinstance(wake_word_for(WakeWordEngine.DISABLED), DisabledWakeWord)
    assert isinstance(wake_word_for(WakeWordEngine.OPENWAKEWORD), OpenWakeWordDetector)


# ---------------------------------------------------------------------------
# VAD segmentation (B4)
# ---------------------------------------------------------------------------


def _segmenter(**overrides: object) -> SpeechSegmenter:
    defaults: dict[str, object] = {
        "session_id": "s-1",
        "generation": 1,
        "sample_rate_hz": 16_000,
        "min_utterance_ms": 60,
        "max_utterance_ms": 600,
        "silence_endpoint_ms": 90,
        "max_recording_ms": 1_000,
    }
    defaults.update(overrides)
    return make_segmenter(VadEngine.ENERGY, **defaults)


def test_segmenter_endpoints_on_silence() -> None:
    segmenter = _segmenter()
    at = _T0
    # leading silence is discarded
    assert segmenter.offer(_frame(synth_silence(30), at)) is None
    at += timedelta(milliseconds=30)
    assert segmenter.offer(_frame(synth_tone(30), at)) is None
    at += timedelta(milliseconds=30)
    assert segmenter.offer(_frame(synth_tone(30), at)) is None
    at += timedelta(milliseconds=30)
    # silence frames close the utterance once the endpoint window fills
    assert segmenter.offer(_frame(synth_silence(30), at)) is None
    at += timedelta(milliseconds=30)
    assert segmenter.offer(_frame(synth_silence(30), at)) is None
    at += timedelta(milliseconds=30)
    meta = segmenter.offer(_frame(synth_silence(30), at))
    assert meta is not None
    assert segmenter.state is SegmentationState.COMPLETE
    assert segmenter.last_segment is not None


def test_segmenter_rejects_too_short_utterances() -> None:
    segmenter = _segmenter(min_utterance_ms=500, silence_endpoint_ms=30)
    at = _T0
    assert segmenter.offer(_frame(synth_tone(30), at)) is None
    at += timedelta(milliseconds=30)
    with pytest.raises(VadError) as excinfo:
        segmenter.offer(_frame(synth_silence(30), at))
    assert excinfo.value.failure.code is VoiceFailureCode.UTTERANCE_TOO_SHORT


def test_segmenter_enforces_max_utterance() -> None:
    segmenter = _segmenter(max_utterance_ms=90, silence_endpoint_ms=300)
    at = _T0
    for index in range(5):
        meta = segmenter.offer(_frame(synth_tone(30), at + timedelta(milliseconds=30 * index)))
        if meta is not None:
            break
    assert meta is not None  # truncated at the maximum utterance length


def test_segmenter_hard_deadline_prevents_indefinite_recording() -> None:
    segmenter = _segmenter(max_utterance_ms=900, max_recording_ms=120, silence_endpoint_ms=10_000)
    at = _T0
    with pytest.raises(VadError) as excinfo:
        for index in range(10):
            segmenter.offer(_frame(synth_tone(30), at + timedelta(milliseconds=30 * index)))
    assert excinfo.value.failure.code is VoiceFailureCode.UTTERANCE_TOO_LONG
    assert segmenter.state is SegmentationState.COMPLETE


def test_segmenter_rejects_stale_and_cross_session_frames() -> None:
    segmenter = _segmenter()
    with pytest.raises(VadError) as excinfo:
        segmenter.offer(_frame(synth_tone(30), _T0, session="other-session"))
    assert excinfo.value.failure.code is VoiceFailureCode.STALE_EVENT
    segmenter.cancel()
    with pytest.raises(VadError):
        segmenter.offer(_frame(synth_tone(30), _T0))


def test_malformed_audio_is_rejected_loudly() -> None:
    with pytest.raises(MalformedAudioError):
        make_frame("s-1", 1, 0, 16_000, b"")
    with pytest.raises(MalformedAudioError):
        make_frame("s-1", 1, 0, 16_000, b"\x00")  # odd length
    with pytest.raises(MalformedAudioError):
        make_frame("s-1", 1, 0, 1_000, b"\x00\x00")  # sample rate out of bounds


def test_segment_rejects_cross_session_append() -> None:
    segment = AudioSegment("s-1", 1, sample_rate_hz=16_000, started_at=_T0)
    segment.append(_frame(synth_tone(30), _T0))
    with pytest.raises(MalformedAudioError):
        segment.append(_frame(synth_tone(30), _T0, session="s-2"))
    meta = segment.close(_T0 + timedelta(milliseconds=30))
    assert meta.session_id == "s-1"
    with pytest.raises(MalformedAudioError):
        segment.close(_T0 + timedelta(seconds=1))


def test_energy_vad_thresholds() -> None:
    vad = EnergyVAD(energy_threshold=0.05)
    assert vad.is_speech(_frame(synth_tone(30, amplitude=0.8), _T0)) is True
    assert vad.is_speech(_frame(synth_silence(30), _T0)) is False
    assert pcm_rms(synth_tone(30, amplitude=0.8)) > pcm_rms(synth_tone(30, amplitude=0.1))


def test_silero_vad_reports_honest_unavailability() -> None:
    vad = SileroVAD(model_asset_verified=True)
    health = vad.health()
    assert health.state.value == "UNAVAILABLE"
    assert health.reason is VoiceFailureCode.RUNTIME_UNAVAILABLE
    with pytest.raises(VadError):
        vad.is_speech(_frame(synth_tone(30), _T0))
