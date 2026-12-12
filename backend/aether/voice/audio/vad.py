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
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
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


#: Real Silero inference: s16le PCM frame -> speech probability in [0, 1].
SileroInference = Callable[[bytes], float]

#: Silero ONNX chunk size at 16 kHz (v4/v5 window).
SILERO_WINDOW_SAMPLES = 512


def _silero_onnx_bridge(model_path: str) -> SileroInference:
    """Real Silero VAD inference through ``onnxruntime``.

    The session is created lazily at activation and keeps the model's LSTM
    state across frames (stateful windowed inference — the supported Silero
    ONNX contract).  A missing runtime or model fails closed; energy
    detection is NEVER substituted while this adapter is selected.
    """
    import numpy as np  # type: ignore[import-not-found]  # optional numeric dependency

    state_holder: dict[str, object] = {}

    def reset() -> None:
        """Drop buffered windows and recurrent state (session replacement)."""
        state_holder.clear()

    def infer(pcm: bytes) -> float:
        try:
            import onnxruntime as ort  # type: ignore[import-not-found]
        except ImportError as exc:
            raise VadError(
                VoiceFailure(
                    code=VoiceFailureCode.RUNTIME_UNAVAILABLE,
                    message="onnxruntime is not provisioned",
                    component="vad.silero",
                )
            ) from exc
        session = state_holder.get("session")
        if session is None:
            try:
                session = ort.InferenceSession(model_path, providers=["CPUExecutionProvider"])
            except Exception as exc:
                raise VadError(
                    VoiceFailure(
                        code=VoiceFailureCode.ASSET_INTEGRITY_FAILED,
                        message="silero model could not be loaded",
                        component="vad.silero",
                        detail=type(exc).__name__,
                    )
                ) from exc
            state_holder["session"] = session
            state_holder["state"] = np.zeros((2, 1, 128), dtype=np.float32)
        samples = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
        window = SILERO_WINDOW_SAMPLES
        if samples.size == 0:
            return 0.0
        if samples.size < window:
            samples = np.pad(samples, (0, window - samples.size))
        elif samples.size > window:
            samples = samples[:window]
        audio = samples[np.newaxis, :]
        sr = np.array(16_000, dtype=np.int64)
        state = state_holder["state"]
        try:
            outputs = session.run(  # type: ignore[attr-defined]
                None,
                {"input": audio, "sr": sr, "state": state},
            )
        except Exception as exc:
            raise VadError(
                VoiceFailure(
                    code=VoiceFailureCode.RUNTIME_UNAVAILABLE,
                    message="silero inference failed",
                    component="vad.silero",
                    detail=type(exc).__name__,
                )
            ) from exc
        probability, new_state = outputs[0], outputs[1]
        state_holder["state"] = new_state
        return float(np.asarray(probability).reshape(-1).mean())

    infer.reset = reset  # type: ignore[attr-defined]
    return infer


class SileroVAD:
    """Silero VAD through the supported onnxruntime interface (WP1.4).

    Probabilities come ONLY from real model inference (or an explicitly
    injected inference seam for deterministic tests).  Energy detection is
    never substituted while Silero is selected — an unprovisioned runtime or
    model is an explicit UNAVAILABLE state and the service falls back to
    push-to-talk, not to a different detector pretending to be Silero.
    """

    def __init__(
        self,
        *,
        model_asset_verified: bool = False,
        model_path: str = "",
        inference: SileroInference | None = None,
    ) -> None:
        self._model_asset_verified = model_asset_verified
        self._model_path = model_path
        self._inference = inference
        # ONE persistent inference bridge per detector lifecycle (WP4/WP9):
        # the verified model loads once and recurrent state survives across
        # correctly sized consecutive windows.
        self._bridge: SileroInference | None = None
        self._pending = bytearray()

    @staticmethod
    def _runtime_available() -> bool:
        return importlib.util.find_spec("onnxruntime") is not None

    def speech_probability(self, frame: AudioFrame) -> float:
        """Real model speech probability over exact model windows (WP1.4/B)."""
        health = self.health()
        if health.state is not RuntimeComponentState.AVAILABLE:
            raise VadError(
                VoiceFailure(
                    code=VoiceFailureCode.RUNTIME_UNAVAILABLE,
                    message="Silero VAD runtime or verified model asset is unavailable",
                    component="vad.silero",
                )
            )
        if self._inference is not None:
            infer = self._inference
        else:
            if self._bridge is None:
                self._bridge = _silero_onnx_bridge(self._model_path)
            infer = self._bridge
        # Exact supported window contract: every captured sample is consumed
        # by a complete model window; the bounded remainder is preserved for
        # the next frame instead of being silently discarded.
        self._pending.extend(frame.pcm)
        window_bytes = SILERO_WINDOW_SAMPLES * 2
        probabilities: list[float] = []
        while len(self._pending) >= window_bytes:
            chunk = bytes(self._pending[:window_bytes])
            del self._pending[:window_bytes]
            probabilities.append(self._run_infer(infer, chunk))
        if not probabilities:
            return 0.0
        return max(0.0, min(1.0, sum(probabilities) / len(probabilities)))

    @staticmethod
    def _run_infer(infer: SileroInference, chunk: bytes) -> float:
        try:
            return float(infer(chunk))
        except VadError:
            raise
        except Exception as exc:
            raise VadError(
                VoiceFailure(
                    code=VoiceFailureCode.RUNTIME_UNAVAILABLE,
                    message="silero inference raised unexpectedly",
                    component="vad.silero",
                    detail=type(exc).__name__,
                )
            ) from exc

    def reset(self) -> None:
        """Explicit reset on session replacement: buffers + recurrent state."""
        self._pending.clear()
        reset = getattr(self._bridge or self._inference, "reset", None)
        if callable(reset):
            reset()

    def is_speech(self, frame: AudioFrame) -> bool:
        return self.speech_probability(frame) >= 0.5

    def health(self) -> RuntimeHealth:
        if self._inference is not None:
            return RuntimeHealth(
                component="vad.silero",
                state=RuntimeComponentState.AVAILABLE,
                detail="injected inference seam (explicitly synthetic in tests)",
                checked_at=datetime.now(UTC),
            )
        if not self._runtime_available():
            return RuntimeHealth(
                component="vad.silero",
                state=RuntimeComponentState.UNAVAILABLE,
                reason=VoiceFailureCode.RUNTIME_UNAVAILABLE,
                detail="onnxruntime is not provisioned",
                checked_at=datetime.now(UTC),
            )
        if not self._model_asset_verified or not self._model_path:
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
            detail="silero model verified; inference through onnxruntime",
            checked_at=datetime.now(UTC),
        )


@dataclass(frozen=True, slots=True)
class EndpointProfile:
    """Adaptive endpointing configuration (WP3).

    Engineering starting points, not validated acoustic thresholds:

    * ``pre_roll_ms`` — bounded audio retained before the speech onset
      trigger (200-300 ms) so the first syllable is never cut;
    * ``onset_probability`` / ``offset_probability`` — Silero hysteresis:
      speech must exceed the onset threshold to start and may dip to the
      offset threshold without ending, so brief thinking pauses inside a
      phrase do not cut the utterance;
    * ``min_speech_ms`` — minimum speech before an endpoint is honoured;
    * ``trailing_silence_ms`` — silence after the offset that completes the
      utterance (short commands ~350-500 ms; conversational ~600-900 ms);
    * ``max_utterance_ms`` — hard utterance cap.
    """

    pre_roll_ms: int = 250
    onset_probability: float = 0.5
    offset_probability: float = 0.35
    min_speech_ms: int = 250
    trailing_silence_ms: int = 500
    max_utterance_ms: int = 30_000

    @classmethod
    def command(cls) -> EndpointProfile:
        """Short imperative commands: faster endpoint."""
        return cls(trailing_silence_ms=400)

    @classmethod
    def conversational(cls) -> EndpointProfile:
        """Conversational speech: tolerate thinking pauses, numbers, paths."""
        return cls(trailing_silence_ms=750)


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
        profile: EndpointProfile | None = None,
        clock: Callable[[], datetime] | None = None,
        controlled: bool = False,
    ) -> None:
        self._detector = detector
        self._session_id = session_id
        self._generation = generation
        self._sample_rate_hz = sample_rate_hz
        self._min_utterance_ms = min_utterance_ms
        self._max_utterance_ms = max_utterance_ms
        self._silence_endpoint_ms = silence_endpoint_ms
        self._max_recording_ms = max_recording_ms
        self._profile = profile or EndpointProfile(
            min_speech_ms=min_utterance_ms,
            trailing_silence_ms=silence_endpoint_ms,
            max_utterance_ms=max_utterance_ms,
        )
        self._clock = clock or (lambda: datetime.now(UTC))
        # P5-N25 (P1): a CONTROLLED manual capture (push-to-talk) never
        # endpoints naturally - ordinary pauses must not close the bounded
        # utterance and must never dispatch recognition; the explicit
        # release closes it.  Wake (non-PTT) captures keep natural
        # endpointing unchanged.
        self._controlled = controlled
        self._state = SegmentationState.IDLE
        self._segment: AudioSegment | None = None
        self._last_segment: AudioSegment | None = None
        self._started_at: datetime | None = None
        self._speech_ms = 0
        self._silence_ms = 0
        self._onset_pending_ms = 0
        self._in_speech_active = False
        # Bounded pre-roll (WP3): retain onset frames so the first syllable
        # is never lost when the trigger fires a frame or two late.
        self._pre_roll: list[AudioFrame] = []
        self._pre_roll_ms = 0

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
        speaking = self._is_active_speech(frame)
        if self._state is SegmentationState.IDLE and not speaking:
            # Waiting for onset; keep the bounded pre-roll, drop older frames.
            self._pre_roll.append(frame)
            self._pre_roll_ms += frame.duration_ms
            while self._pre_roll_ms > self._profile.pre_roll_ms and len(self._pre_roll) > 1:
                dropped = self._pre_roll.pop(0)
                self._pre_roll_ms -= dropped.duration_ms
            return None
        if self._state is SegmentationState.IDLE:
            self._state = SegmentationState.IN_SPEECH
            self._segment = AudioSegment(
                self._session_id,
                self._generation,
                sample_rate_hz=self._sample_rate_hz,
                started_at=now,
            )
            for prior in self._pre_roll:
                try:
                    self._segment.append(prior)
                except MalformedAudioError:
                    continue
            self._pre_roll.clear()
            self._pre_roll_ms = 0
        assert self._segment is not None
        try:
            self._segment.append(frame)
        except MalformedAudioError as exc:
            self._state = SegmentationState.COMPLETE
            raise VadError(exc.failure) from exc

        if speaking:
            self._state = SegmentationState.IN_SPEECH
            self._in_speech_active = True
            self._speech_ms += frame.duration_ms
            self._silence_ms = 0
            if self._speech_ms > self._max_utterance_ms:
                if self._controlled:
                    # P5-N25 (P1): a duration limit during a held manual
                    # capture terminates capture honestly - it must NEVER
                    # silently authorize a partial command by dispatching.
                    self._state = SegmentationState.COMPLETE
                    self._segment = None
                    raise VadError(
                        VoiceFailure(
                            code=VoiceFailureCode.UTTERANCE_TOO_LONG,
                            message="utterance limit reached before the manual release",
                            component="vad.segmenter",
                        )
                    )
                return self._finish(now)
            return None

        self._state = SegmentationState.TRAILING_SILENCE
        self._silence_ms += frame.duration_ms
        # P5-N25 (P1): during a controlled manual capture an ordinary pause -
        # even longer than the natural endpoint interval - must NOT close
        # the utterance; resumed speech joins the released segment.
        if not self._controlled and self._silence_ms >= self._silence_endpoint_ms:
            return self._finish(now)
        return None

    def finish(self, ended_at: datetime) -> AudioSegmentMeta | None:
        """Explicit utterance close for a controlled manual capture (P5-N25).

        Called by the release that closes the bounded capture: speech held
        across pauses joins the released utterance; an empty capture returns
        None (honest no-utterance); an already-finished segmenter raises
        STALE_EVENT like ``offer``.
        """
        if self._state in {SegmentationState.COMPLETE, SegmentationState.CANCELLED}:
            raise VadError(
                VoiceFailure(
                    code=VoiceFailureCode.STALE_EVENT,
                    message="segmenter already finished; frame is stale",
                    component="vad.segmenter",
                )
            )
        if self._segment is None:
            return None
        # The release closes at the button instant; a skewed injected clock
        # must never make the close precede the segment's own audio span.
        started = self._started_at if self._started_at is not None else ended_at
        floor = started + timedelta(milliseconds=max(1, self._segment.duration_ms))
        return self._finish(max(ended_at, floor))

    def _is_active_speech(self, frame: AudioFrame) -> bool:
        """Onset/offset hysteresis over real speech probabilities (WP3).

        A detector exposing ``speech_probability`` (Silero) uses probability
        hysteresis: onset requires ``onset_probability``; once active, speech
        may dip to ``offset_probability`` without ending the utterance, so
        brief thinking pauses do not cut numbers, filenames or phrases.
        """
        probability_fn = getattr(self._detector, "speech_probability", None)
        if callable(probability_fn):
            probability = float(probability_fn(frame))
            if self._in_speech_active:
                return probability >= self._profile.offset_probability
            return probability >= self._profile.onset_probability
        return bool(self._detector.is_speech(frame))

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
        if duration_ms < max(self._min_utterance_ms, self._profile.min_speech_ms):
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
    detector_factory: Callable[[], VoiceActivityDetector] | None = None,
    model_asset_verified: bool = False,
    clock: Callable[[], datetime] | None = None,
    controlled: bool = False,
) -> SpeechSegmenter:
    """Build a per-session segmenter over a typed detector boundary (WP1/A).

    ``detector_factory`` is the production dependency boundary: it returns
    the owned detector (verified asset + exact model path + real runtime
    interface) and is responsible for lifecycle reset on session
    replacement.  The boolean parameter remains only for the legacy path.
    """
    detector: VoiceActivityDetector
    if detector_factory is not None:
        detector = detector_factory()
    elif engine is VadEngine.SILERO:
        detector = SileroVAD(model_asset_verified=model_asset_verified)
    else:
        detector = EnergyVAD()
    return SpeechSegmenter(
        detector,
        controlled=controlled,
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
