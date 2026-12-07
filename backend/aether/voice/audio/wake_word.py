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

    def mark_playback_active(self, active: bool) -> None:
        self._suppression.mark_playback_active(active)

    def health(self) -> RuntimeHealth:
        return RuntimeHealth(
            component="wake_word.synthetic",
            state=RuntimeComponentState.AVAILABLE,
            checked_at=datetime.now(UTC),
        )


class OpenWakeWordDetector:
    """openWakeWord-backed detector with verified-asset gating.

    Requires BOTH:

    * the ``openwakeword`` runtime importable on this machine, and
    * a verified local model asset with a recorded license (the supplied
      pretrained weights are non-commercial-sharealike; the system must not
      assume redistribution eligibility).

    Otherwise it reports UNAVAILABLE and the service falls back to
    push-to-talk.  No automatic download, ever.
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
        # The real inference call would run here against the verified model.
        # Until the runtime and asset are provisioned on this machine the
        # health gate above keeps this path closed.
        self._buffer.push(frame)
        return None

    def mark_playback_active(self, active: bool) -> None:
        self._suppression.mark_playback_active(active)

    def health(self) -> RuntimeHealth:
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
