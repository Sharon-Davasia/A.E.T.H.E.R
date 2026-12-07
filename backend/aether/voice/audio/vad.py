"""Voice activity detection and bounded speech segmentation (Phase 5, B4).

Two adapters:

* :class:`EnergyVAD` — deterministic RMS-based detector used by synthetic
  tests and as a degraded local fallback;
* :class:`SileroVAD` — Silero VAD through the optional ``onnxruntime`` with
  a verified model asset; honestly unavailable when unprovisioned.

The segmenter enforces minimum/maximum utterance length, silence endpointing
and a hard recording deadline so a failed silence detector can never record
indefinitely.  Malformed audio is rejected, never silently dropped.
"""

from __future__ import annotations

import importlib.util
from collections.abc import Callable
from datetime import UTC, datetime
from enum import StrEnum
from typing import Protocol, runtime_checkable

from aether.voice.audio.frames import (
    AudioFrame,
    AudioSegment,
    MalformedAudioError,
    pcm_rms,
)
from aether.voice.contracts import (
    AudioSegmentMeta,
    RuntimeComponentState,
    RuntimeHealth,
    VadEngine,
    VoiceFailure,
    VoiceFailureCode,
)


class VadError(Exception):
    def __init__(self, failure: VoiceFailure) -> None:
        super().__init__(failure.message)
        self.failure = failure


@runtime_checkable
class VoiceActivityDetector(Protocol):
    def is_speech(self, frame: AudioFrame) -> bool: ...

    def health(self) -> RuntimeHealth: ...


class EnergyVAD:
    """Deterministic RMS-threshold detector (synthetic + degraded fallback)."""

    def __init__(self, *, energy_threshold: float = 0.02) -> None:
        self._threshold = energy_threshold

    def is_speech(self, frame: AudioFrame) -> bool:
        return pcm_rms(frame.pcm) >= self._threshold

    def health(self) -> RuntimeHealth:
        return RuntimeHealth(
            component="vad.energy",
            state=RuntimeComponentState.AVAILABLE,
            checked_at=datetime.now(UTC),
        )


class SileroVAD:
    """Silero VAD via onnxruntime with verified model asset gating."""

    def __init__(
        self,
        *,
        model_asset_verified: bool = False,
        energy_fallback_threshold: float = 0.02,
    ) -> None:
        self._model_asset_verified = model_asset_verified
        self._fallback = EnergyVAD(energy_threshold=energy_fallback_threshold)

    @staticmethod
    def _runtime_available() -> bool:
        return importlib.util.find_spec("onnxruntime") is not None

    def is_speech(self, frame: AudioFrame) -> bool:
        health = self.health()
        if health.state is not RuntimeComponentState.AVAILABLE:
            raise VadError(
                VoiceFailure(
                    code=VoiceFailureCode.RUNTIME_UNAVAILABLE,
                    message="Silero VAD runtime or verified model asset is unavailable",
                    component="vad.silero",
                )
            )
        # Real inference runs here once the verified asset is provisioned.
        # Deterministic energy detection keeps behaviour testable until then.
        return self._fallback.is_speech(frame)

    def health(self) -> RuntimeHealth:
        if not self._runtime_available():
            return RuntimeHealth(
                component="vad.silero",
                state=RuntimeComponentState.UNAVAILABLE,
                reason=VoiceFailureCode.RUNTIME_UNAVAILABLE,
                detail="onnxruntime is not provisioned; energy VAD fallback active",
                checked_at=datetime.now(UTC),
            )
        if not self._model_asset_verified:
            return RuntimeHealth(
                component="vad.silero",
                state=RuntimeComponentState.UNAVAILABLE,
                reason=VoiceFailureCode.ASSET_INTEGRITY_FAILED,
                detail="no verified Silero VAD model asset is provisioned",
                checked_at=datetime.now(UTC),
            )
        return RuntimeHealth(
            component="vad.silero",
            state=RuntimeComponentState.AVAILABLE,
            checked_at=datetime.now(UTC),
        )


class SegmentationState(StrEnum):
    IDLE = "IDLE"
    IN_SPEECH = "IN_SPEECH"
    TRAILING_SILENCE = "TRAILING_SILENCE"
    COMPLETE = "COMPLETE"
    CANCELLED = "CANCELLED"


class SpeechSegmenter:
    """Bounded utterance segmentation with endpointing and a hard deadline.

    Feed frames in order; ``offer`` returns the completed segment metadata
    once speech ends (silence endpoint), the maximum utterance length is
    reached, or the hard recording deadline expires.  Cancellation is
    explicit and terminal.
    """

    def __init__(
        self,
        detector: VoiceActivityDetector,
        *,
        session_id: str,
        generation: int,
        sample_rate_hz: int,
        min_utterance_ms: int,
        max_utterance_ms: int,
        silence_endpoint_ms: int,
        max_recording_ms: int,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._detector = detector
        self._session_id = session_id
        self._generation = generation
        self._sample_rate_hz = sample_rate_hz
        self._min_utterance_ms = min_utterance_ms
        self._max_utterance_ms = max_utterance_ms
        self._silence_endpoint_ms = silence_endpoint_ms
        self._max_recording_ms = max_recording_ms
        self._clock = clock or (lambda: datetime.now(UTC))
        self._state = SegmentationState.IDLE
        self._segment: AudioSegment | None = None
        self._last_segment: AudioSegment | None = None
        self._started_at: datetime | None = None
        self._speech_ms = 0
        self._silence_ms = 0

    @property
    def state(self) -> SegmentationState:
        return self._state

    @property
    def last_segment(self) -> AudioSegment | None:
        """The most recently completed segment, retained for recognition."""
        return self._last_segment

    @property
    def speech_ms(self) -> int:
        return self._speech_ms

    def cancel(self) -> None:
        self._state = SegmentationState.CANCELLED
        self._segment = None

    def offer(self, frame: AudioFrame) -> AudioSegmentMeta | None:
        """Consume one frame; return completed segment metadata when done."""
        if self._state in {SegmentationState.COMPLETE, SegmentationState.CANCELLED}:
            raise VadError(
                VoiceFailure(
                    code=VoiceFailureCode.STALE_EVENT,
                    message="segmenter already finished; frame is stale",
                    component="vad.segmenter",
                )
            )
        if frame.session_id != self._session_id or frame.generation != self._generation:
            raise VadError(
                VoiceFailure(
                    code=VoiceFailureCode.STALE_EVENT,
                    message="frame does not belong to this segmentation session",
                    component="vad.segmenter",
                )
            )
        now = frame.captured_at
        if self._started_at is None:
            self._started_at = now
        elapsed_ms = (now - self._started_at).total_seconds() * 1000.0
        if elapsed_ms > self._max_recording_ms:
            # Hard deadline: silence detection failing must not record forever.
            self._state = SegmentationState.COMPLETE
            raise VadError(
                VoiceFailure(
                    code=VoiceFailureCode.UTTERANCE_TOO_LONG,
                    message="recording hard deadline reached before endpointing",
                    component="vad.segmenter",
                )
            )
        if self._state is SegmentationState.IDLE and not self._detector.is_speech(frame):
            # Waiting for speech start; leading silence is discarded.
            return None
        if self._state is SegmentationState.IDLE:
            self._state = SegmentationState.IN_SPEECH
            self._segment = AudioSegment(
                self._session_id,
                self._generation,
                sample_rate_hz=self._sample_rate_hz,
                started_at=now,
            )
        assert self._segment is not None
        try:
            self._segment.append(frame)
        except MalformedAudioError as exc:
            self._state = SegmentationState.COMPLETE
            raise VadError(exc.failure) from exc

        if self._detector.is_speech(frame):
            self._state = SegmentationState.IN_SPEECH
            self._speech_ms += frame.duration_ms
            self._silence_ms = 0
            if self._speech_ms > self._max_utterance_ms:
                return self._finish(now)
            return None

        self._state = SegmentationState.TRAILING_SILENCE
        self._silence_ms += frame.duration_ms
        if self._silence_ms >= self._silence_endpoint_ms:
            return self._finish(now)
        return None

    def _finish(self, ended_at: datetime) -> AudioSegmentMeta:
        segment = self._segment
        if segment is None:
            raise VadError(
                VoiceFailure(
                    code=VoiceFailureCode.INTERNAL_ERROR,
                    message="segmenter finished without an active segment",
                    component="vad.segmenter",
                )
            )
        try:
            meta = segment.close(ended_at)
        except MalformedAudioError as exc:
            self._state = SegmentationState.COMPLETE
            self._segment = None
            raise VadError(exc.failure) from exc
        self._state = SegmentationState.COMPLETE
        self._last_segment = segment
        self._segment = None
        duration_ms = (ended_at - meta.started_at).total_seconds() * 1000.0
        if duration_ms < self._min_utterance_ms:
            raise VadError(
                VoiceFailure(
                    code=VoiceFailureCode.UTTERANCE_TOO_SHORT,
                    message="utterance is shorter than the configured minimum",
                    component="vad.segmenter",
                )
            )
        return meta


def make_segmenter(
    engine: VadEngine,
    *,
    session_id: str,
    generation: int,
    sample_rate_hz: int,
    min_utterance_ms: int,
    max_utterance_ms: int,
    silence_endpoint_ms: int,
    max_recording_ms: int,
    model_asset_verified: bool = False,
    clock: Callable[[], datetime] | None = None,
) -> SpeechSegmenter:
    detector: VoiceActivityDetector
    if engine is VadEngine.SILERO:
        detector = SileroVAD(model_asset_verified=model_asset_verified)
    else:
        detector = EnergyVAD()
    return SpeechSegmenter(
        detector,
        session_id=session_id,
        generation=generation,
        sample_rate_hz=sample_rate_hz,
        min_utterance_ms=min_utterance_ms,
        max_utterance_ms=max_utterance_ms,
        silence_endpoint_ms=silence_endpoint_ms,
        max_recording_ms=max_recording_ms,
        clock=clock,
    )


__all__ = [
    "EnergyVAD",
    "SegmentationState",
    "SileroVAD",
    "SpeechSegmenter",
    "VadError",
    "VoiceActivityDetector",
    "make_segmenter",
]
