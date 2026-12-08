"""Pluggable wake-word detection (Phase 5, Work Package B3).

The proposed wake phrase is "Hey Aether"; it is configurable and NEVER
serves as authentication.  The detector layer implements sensitivity,
debounce, cooldown, false-trigger suppression, a bounded rolling buffer and
playback self-trigger mitigation.  When no verified detector is provisioned
the system falls back to push-to-talk (honestly reported as unavailable).

Licensing note (Master Specification): openWakeWord's *code* is Apache-2.0
while its *supplied pretrained weights* carry non-commercial-sharealike
conditions.  The :class:`OpenWakeWordDetector` therefore refuses to run
until both a compatible runtime and a verified, license-recorded model asset
are present; nothing is downloaded automatically.
"""

from __future__ import annotations

import importlib.util
from collections import deque
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Protocol, runtime_checkable
from uuid import uuid4

from aether.voice.audio.frames import AudioFrame, pcm_rms
from aether.voice.contracts import (
    RuntimeComponentState,
    RuntimeHealth,
    VoiceFailure,
    VoiceFailureCode,
    WakeEvent,
    WakeWordEngine,
)

# A crude but deterministic keyword heuristic used by the synthetic detector
# only; real acoustic detection belongs to the verified wake-word runtime.
DEFAULT_WAKE_PHRASE = "Hey Aether"


class WakeWordError(Exception):
    def __init__(self, failure: VoiceFailure) -> None:
        super().__init__(failure.message)
        self.failure = failure


@runtime_checkable
class WakeWordDetector(Protocol):
    def analyze(self, frame: AudioFrame) -> WakeEvent | None: ...

    def reset(self) -> None: ...

    def mark_playback_active(self, active: bool) -> None: ...

    def health(self) -> RuntimeHealth: ...


class WakeWordSuppression:
    """Debounce, cooldown and playback self-trigger mitigation."""

    def __init__(
        self,
        *,
        debounce_seconds: float = 1.0,
        cooldown_seconds: float = 3.0,
    ) -> None:
        self._debounce_seconds = debounce_seconds
        self._cooldown_seconds = cooldown_seconds
        self._last_fire_at: datetime | None = None
        self._playback_active = False

    @property
    def playback_active(self) -> bool:
        return self._playback_active

    def reset(self) -> None:
        """Explicit reset on session replacement: buffer + model state."""
        return None

    def mark_playback_active(self, active: bool) -> None:
        self._playback_active = active

    def allow(self, now: datetime, *, score: float, sensitivity: float) -> bool:
        """True when a detection at ``now`` survives all suppression rules."""
        if self._playback_active:
            # Assistant output must not trigger an uncontrolled loop.
            return False
        if score < sensitivity:
            return False
        if self._last_fire_at is not None:
            elapsed = (now - self._last_fire_at).total_seconds()
            if elapsed < self._cooldown_seconds:
                return False
            if elapsed < self._debounce_seconds:
                return False
        self._last_fire_at = now
        return True


class RollingAudioBuffer:
    """Bounded rolling window of recent frames."""

    def __init__(self, *, max_frames: int) -> None:
        if max_frames < 1:
            raise ValueError("max_frames must be positive")
        self._frames: deque[AudioFrame] = deque(maxlen=max_frames)

    def push(self, frame: AudioFrame) -> None:
        self._frames.append(frame)

    def snapshot(self) -> tuple[AudioFrame, ...]:
        return tuple(self._frames)

    def clear(self) -> None:
        self._frames.clear()

    def __len__(self) -> int:
        return len(self._frames)


class DisabledWakeWord:
    """No wake word; push-to-talk is the fallback.  Honest unavailability."""

    def __init__(self, *, reason: str = "wake-word detection is explicitly disabled") -> None:
        self._reason = reason

    def analyze(self, frame: AudioFrame) -> WakeEvent | None:
        del frame
        return None

    def reset(self) -> None:
        """Explicit reset on session replacement: buffer + model state."""
        return None

    def mark_playback_active(self, active: bool) -> None:
        del active

    def health(self) -> RuntimeHealth:
        return RuntimeHealth(
            component="wake_word.disabled",
            state=RuntimeComponentState.UNAVAILABLE,
            reason=VoiceFailureCode.RUNTIME_UNAVAILABLE,
            detail=self._reason,
            checked_at=datetime.now(UTC),
        )


class EnergyWakeWord:
    """Deterministic synthetic detector for lifecycle tests.

    It "detects" a wake phrase when a tone burst crosses the configured
    sensitivity.  This exercises the suppression/queueing logic; it is NOT an
    acoustic measurement and tests using it are synthetic detector tests.
    """

    def __init__(
        self,
        *,
        phrase: str = DEFAULT_WAKE_PHRASE,
        sensitivity: float = 0.5,
        debounce_seconds: float = 1.0,
        cooldown_seconds: float = 3.0,
        rolling_frames: int = 8,
    ) -> None:
        self._phrase = phrase
        self._sensitivity = sensitivity
        self._suppression = WakeWordSuppression(
            debounce_seconds=debounce_seconds,
            cooldown_seconds=cooldown_seconds,
        )
        self._buffer = RollingAudioBuffer(max_frames=rolling_frames)

    def analyze(self, frame: AudioFrame) -> WakeEvent | None:
        self._buffer.push(frame)
        score = pcm_rms(frame.pcm)
        if not self._suppression.allow(
            frame.captured_at, score=score, sensitivity=self._sensitivity
        ):
            return None
        return WakeEvent(
            event_id=str(uuid4()),
            session_id=frame.session_id,
            phrase=self._phrase,
            detected_at=frame.captured_at,
            score=score,
            sensitivity=self._sensitivity,
            source="wake_word",
            suppressed_as_self_trigger=False,
        )

    def reset(self) -> None:
        """Explicit reset on session replacement: rolling buffer cleared."""
        self._buffer.clear()

    def mark_playback_active(self, active: bool) -> None:
        self._suppression.mark_playback_active(active)

    def health(self) -> RuntimeHealth:
        return RuntimeHealth(
            component="wake_word.synthetic",
            state=RuntimeComponentState.AVAILABLE,
            checked_at=datetime.now(UTC),
        )


#: Real wake-word inference: s16le PCM frame -> model confidence in [0, 1].
WakeInference = Callable[[bytes], float]


def _openwakeword_bridge(model_path: str) -> WakeInference:
    """Real openWakeWord inference through its supported ONNX runtime.

    The model is loaded once and reused across frames.  A missing runtime or
    model fails closed; energy heuristics are NEVER substituted while
    openWakeWord is selected.
    """
    holder: dict[str, object] = {}

    def infer(pcm: bytes) -> float:
        try:
            from openwakeword.model import Model  # type: ignore[import-not-found]
        except ImportError as exc:
            raise WakeWordError(
                VoiceFailure(
                    code=VoiceFailureCode.RECOGNITION_UNAVAILABLE,
                    message="openwakeword runtime is not provisioned",
                    component="wake_word.openwakeword",
                )
            ) from exc
        model = holder.get("model")
        if model is None:
            try:
                model = Model(
                    wakeword_models=[model_path],
                    inference_framework="onnx",
                )
            except Exception as exc:
                raise WakeWordError(
                    VoiceFailure(
                        code=VoiceFailureCode.ASSET_INTEGRITY_FAILED,
                        message="openwakeword model could not be loaded",
                        component="wake_word.openwakeword",
                        detail=type(exc).__name__,
                    )
                ) from exc
            holder["model"] = model
        try:
            import numpy as np  # type: ignore[import-not-found]  # optional numeric dependency

            samples = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
            scores = model.predict(samples)  # type: ignore[attr-defined]
        except WakeWordError:
            raise
        except Exception as exc:
            raise WakeWordError(
                VoiceFailure(
                    code=VoiceFailureCode.RECOGNITION_UNAVAILABLE,
                    message="openwakeword inference failed",
                    component="wake_word.openwakeword",
                    detail=type(exc).__name__,
                )
            ) from exc
        if not scores:
            return 0.0
        return max(float(value) for value in scores.values())

    return infer


class OpenWakeWordDetector:
    """openWakeWord-backed detector with verified-asset gating (WP1.4).

    Requires BOTH:

    * the ``openwakeword`` runtime importable on this machine, and
    * a verified local model asset with a recorded license (the supplied
      pretrained weights are non-commercial-sharealike; the system must not
      assume redistribution eligibility).

    Scores come ONLY from real model inference (or an explicitly injected
    seam in tests).  Otherwise it reports UNAVAILABLE and the service falls
    back to push-to-talk.  No automatic download, ever.
    """

    def __init__(
        self,
        *,
        phrase: str = DEFAULT_WAKE_PHRASE,
        sensitivity: float = 0.5,
        debounce_seconds: float = 1.0,
        cooldown_seconds: float = 3.0,
        rolling_frames: int = 8,
        model_asset_verified: bool = False,
        model_license_recorded: bool = False,
        model_path: str = "",
        inference: WakeInference | None = None,
    ) -> None:
        self._phrase = phrase
        self._sensitivity = sensitivity
        self._suppression = WakeWordSuppression(
            debounce_seconds=debounce_seconds,
            cooldown_seconds=cooldown_seconds,
        )
        self._buffer = RollingAudioBuffer(max_frames=rolling_frames)
        self._model_asset_verified = model_asset_verified
        self._model_license_recorded = model_license_recorded
        self._model_path = model_path
        self._inference = inference
        # ONE persistent inference bridge per detector lifecycle (WP4/WP9).
        self._bridge: WakeInference | None = None

    @staticmethod
    def _runtime_available() -> bool:
        return importlib.util.find_spec("openwakeword") is not None

    def analyze(self, frame: AudioFrame) -> WakeEvent | None:
        health = self.health()
        if health.state is not RuntimeComponentState.AVAILABLE:
            raise WakeWordError(
                VoiceFailure(
                    code=VoiceFailureCode.RECOGNITION_UNAVAILABLE,
                    message="wake-word runtime or verified model asset is unavailable",
                    component="wake_word.openwakeword",
                )
            )
        self._buffer.push(frame)
        if self._inference is not None:
            infer = self._inference
        else:
            if self._bridge is None:
                self._bridge = _openwakeword_bridge(self._model_path)
            infer = self._bridge
        try:
            score = float(infer(frame.pcm))
        except WakeWordError:
            raise
        except Exception as exc:
            raise WakeWordError(
                VoiceFailure(
                    code=VoiceFailureCode.RECOGNITION_UNAVAILABLE,
                    message="openwakeword inference raised unexpectedly",
                    component="wake_word.openwakeword",
                    detail=type(exc).__name__,
                )
            ) from exc
        if not self._suppression.allow(
            frame.captured_at, score=score, sensitivity=self._sensitivity
        ):
            return None
        return WakeEvent(
            event_id=str(uuid4()),
            session_id=frame.session_id,
            phrase=self._phrase,
            detected_at=frame.captured_at,
            score=max(0.0, min(1.0, score)),
            sensitivity=self._sensitivity,
            source="wake_word",
            suppressed_as_self_trigger=False,
        )

    def reset(self) -> None:
        """Explicit reset on session replacement: buffer + model state."""
        self._buffer.clear()
        bridge = getattr(self, "_bridge", None) or getattr(self, "_inference", None)
        reset = getattr(bridge, "reset", None)
        if callable(reset):
            reset()

    def mark_playback_active(self, active: bool) -> None:
        self._suppression.mark_playback_active(active)

    def health(self) -> RuntimeHealth:
        if self._inference is not None:
            return RuntimeHealth(
                component="wake_word.openwakeword",
                state=RuntimeComponentState.AVAILABLE,
                detail="injected inference seam (explicitly synthetic in tests)",
                checked_at=datetime.now(UTC),
            )
        if not self._runtime_available():
            return RuntimeHealth(
                component="wake_word.openwakeword",
                state=RuntimeComponentState.UNAVAILABLE,
                reason=VoiceFailureCode.RUNTIME_UNAVAILABLE,
                detail="openwakeword runtime is not provisioned; push-to-talk fallback active",
                checked_at=datetime.now(UTC),
            )
        if not self._model_asset_verified:
            return RuntimeHealth(
                component="wake_word.openwakeword",
                state=RuntimeComponentState.UNAVAILABLE,
                reason=VoiceFailureCode.ASSET_INTEGRITY_FAILED,
                detail="no verified wake-word model asset is provisioned",
                checked_at=datetime.now(UTC),
            )
        if not self._model_license_recorded:
            return RuntimeHealth(
                component="wake_word.openwakeword",
                state=RuntimeComponentState.UNAVAILABLE,
                reason=VoiceFailureCode.RUNTIME_UNAVAILABLE,
                detail=(
                    "wake-word weights lack a recorded license arrangement "
                    "(openWakeWord supplied weights are non-commercial-sharealike)"
                ),
                checked_at=datetime.now(UTC),
            )
        return RuntimeHealth(
            component="wake_word.openwakeword",
            state=RuntimeComponentState.AVAILABLE,
            checked_at=datetime.now(UTC),
        )


def wake_word_for(
    engine: WakeWordEngine,
    *,
    phrase: str = DEFAULT_WAKE_PHRASE,
    sensitivity: float = 0.5,
    debounce_seconds: float = 1.0,
    cooldown_seconds: float = 3.0,
) -> WakeWordDetector:
    """Factory honouring explicit configuration; no silent substitution."""
    if engine is WakeWordEngine.DISABLED:
        return DisabledWakeWord()
    return OpenWakeWordDetector(
        phrase=phrase,
        sensitivity=sensitivity,
        debounce_seconds=debounce_seconds,
        cooldown_seconds=cooldown_seconds,
    )


__all__ = [
    "DEFAULT_WAKE_PHRASE",
    "DisabledWakeWord",
    "EnergyWakeWord",
    "OpenWakeWordDetector",
    "RollingAudioBuffer",
    "WakeWordDetector",
    "WakeWordError",
    "WakeWordSuppression",
    "wake_word_for",
]
