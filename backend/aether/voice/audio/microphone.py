"""Microphone capture adapters (Phase 5, Work Package B1).

Two adapters:

* :class:`SyntheticMicrophone` — deterministic scripted capture for tests;
* :class:`SoundDeviceMicrophone` — real capture via the optional
  ``sounddevice`` dependency.  When that dependency (or a device) is absent
  the adapter reports a truthful UNAVAILABLE health state.  There is no
  automatic download and no cloud fallback.

Capture authority is bound to the trusted voice session: every read is
gated on live, session-bound consent from
:class:`aether.voice.permissions.MicrophonePermissionController`.
"""

from __future__ import annotations

import contextlib
import importlib
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from types import ModuleType
from typing import Protocol, runtime_checkable

from aether.voice.audio.frames import (
    AudioFrame,
    MalformedAudioError,
    make_frame,
)
from aether.voice.contracts import (
    RuntimeComponentState,
    RuntimeHealth,
    VoiceFailure,
    VoiceFailureCode,
)
from aether.voice.permissions import MicrophonePermissionController, MicrophonePermissionError


class MicrophoneError(Exception):
    """Raised for capture failures with structured detail."""

    def __init__(self, failure: VoiceFailure) -> None:
        super().__init__(failure.message)
        self.failure = failure


@runtime_checkable
class MicrophoneAdapter(Protocol):
    """Minimal capture contract used by the voice service."""

    def open(self, session_id: str, generation: int, *, device_id: str | None = None) -> None: ...

    def read(self) -> AudioFrame | None:
        """Return the next frame, or ``None`` at the end of available audio."""

    def close(self) -> None: ...

    def health(self) -> RuntimeHealth: ...


class DisabledMicrophone:
    """Capture disabled by configuration; typed interaction is unaffected."""

    def __init__(self, *, reason: str = "microphone capture is disabled") -> None:
        self._reason = reason

    def open(self, session_id: str, generation: int, *, device_id: str | None = None) -> None:
        del session_id, generation, device_id
        raise MicrophoneError(
            VoiceFailure(
                code=VoiceFailureCode.MICROPHONE_PERMISSION_DENIED,
                message=self._reason,
                component="voice.microphone.disabled",
            )
        )

    def read(self) -> AudioFrame | None:
        return None

    def close(self) -> None:
        return None

    def health(self) -> RuntimeHealth:
        return RuntimeHealth(
            component="voice.microphone.disabled",
            state=RuntimeComponentState.UNAVAILABLE,
            reason=VoiceFailureCode.MICROPHONE_PERMISSION_DENIED,
            detail=self._reason,
            checked_at=datetime.now(UTC),
        )


class SyntheticMicrophone:
    """Scripted microphone producing deterministic frames.

    Used for automated lifecycle tests; it never touches a real device.
    """

    def __init__(
        self,
        permissions: MicrophonePermissionController,
        frames: Sequence[bytes],
        *,
        sample_rate_hz: int = 16_000,
        frame_ms: int = 30,
        device_available: bool = True,
    ) -> None:
        self._permissions = permissions
        self._scripted = list(frames)
        self._sample_rate_hz = sample_rate_hz
        self._frame_ms = frame_ms
        self._device_available = device_available
        self._session_id: str | None = None
        self._generation = 0
        self._cursor = 0
        self._sequence = 0
        self._open = False
        self._started_at: datetime | None = None

    def open(self, session_id: str, generation: int, *, device_id: str | None = None) -> None:
        del device_id
        if not self._device_available:
            self._permissions.note_device_unavailable(detail="synthetic device unavailable")
            raise MicrophoneError(
                VoiceFailure(
                    code=VoiceFailureCode.DEVICE_UNAVAILABLE,
                    message="the configured capture device is unavailable",
                    component="voice.microphone.synthetic",
                )
            )
        self._permissions.authorize_capture(session_id)
        self._session_id = session_id
        self._generation = generation
        self._cursor = 0
        self._sequence = 0
        self._started_at = datetime.now(UTC)
        self._open = True

    def read(self) -> AudioFrame | None:
        if not self._open or self._session_id is None:
            raise MicrophoneError(
                VoiceFailure(
                    code=VoiceFailureCode.INVALID_STATE_TRANSITION,
                    message="microphone adapter is not open",
                    component="voice.microphone.synthetic",
                )
            )
        self._permissions.authorize_capture(self._session_id)
        if self._cursor >= len(self._scripted):
            return None
        pcm = self._scripted[self._cursor]
        self._cursor += 1
        # Deterministic timeline: frames advance by the configured frame
        # duration so segmentation bounds are reproducible in tests.
        started = self._started_at or datetime.now(UTC)
        captured_at = started + timedelta(milliseconds=self._frame_ms * self._cursor)
        try:
            frame = make_frame(
                self._session_id,
                self._generation,
                self._sequence,
                self._sample_rate_hz,
                pcm,
                captured_at=captured_at,
            )
        except MalformedAudioError:
            raise
        self._sequence += 1
        return frame

    def close(self) -> None:
        self._open = False
        self._session_id = None

    def health(self) -> RuntimeHealth:
        state = (
            RuntimeComponentState.AVAILABLE
            if self._device_available
            else RuntimeComponentState.UNAVAILABLE
        )
        return RuntimeHealth(
            component="microphone.synthetic",
            state=state,
            checked_at=datetime.now(UTC),
        )


class SoundDeviceMicrophone:
    """Real capture through the optional ``sounddevice`` dependency.

    The dependency is *not* a required install; when it is missing the
    adapter is honestly unavailable and the voice service degrades to typed
    interaction and push-to-talk configuration.
    """

    def __init__(
        self,
        permissions: MicrophonePermissionController,
        *,
        sample_rate_hz: int = 16_000,
        frame_ms: int = 30,
        clock: Callable[[], datetime] = datetime.now,
    ) -> None:
        self._permissions = permissions
        self._sample_rate_hz = sample_rate_hz
        self._frame_ms = frame_ms
        self._clock = clock
        self._session_id: str | None = None
        self._generation = 0
        self._stream: object | None = None

    @staticmethod
    def _module() -> ModuleType | None:
        try:
            return importlib.import_module("sounddevice")
        except ImportError:
            return None

    def open(self, session_id: str, generation: int, *, device_id: str | None = None) -> None:
        module = self._module()
        if module is None:
            self._permissions.note_device_unavailable(
                detail="sounddevice runtime dependency is not provisioned"
            )
            raise MicrophoneError(
                VoiceFailure(
                    code=VoiceFailureCode.RUNTIME_UNAVAILABLE,
                    message="local audio capture runtime (sounddevice) is not provisioned",
                    component="voice.microphone.sounddevice",
                    retriable=False,
                )
            )
        self._permissions.authorize_capture(session_id)
        # Construction and startup are INDEPENDENT failure domains (P5-N21,
        # P0-1): the physical input stream is only reported as open - and
        # capture admission is only ever published - AFTER the real stream
        # has been started (sounddevice's start() calls Pa_StartStream).  A
        # partially constructed stream is closed on every failure path and
        # nothing is leaked: self._stream stays unset until startup
        # succeeds, so a failed startup can never produce reads, a false
        # open state or false closure evidence.
        stream: object | None = None
        try:
            stream = module.RawInputStream(
                samplerate=self._sample_rate_hz,
                channels=1,
                dtype="int16",
                blocksize=int(self._sample_rate_hz * self._frame_ms / 1000),
                device=device_id,
            )
        except Exception as exc:  # device open can fail for many OS reasons
            self._permissions.note_device_unavailable(detail=str(exc)[:512])
            raise MicrophoneError(
                VoiceFailure(
                    code=VoiceFailureCode.DEVICE_UNAVAILABLE,
                    message="the configured capture device could not be opened",
                    component="voice.microphone.sounddevice",
                    retriable=True,
                )
            ) from exc
        try:
            start = getattr(stream, "start", None)
            if not callable(start):
                raise RuntimeError("capture stream does not support start()")
            start()
        except Exception as exc:  # startup failure: independent and safe
            close = getattr(stream, "close", None)
            if callable(close):
                # cleanup must never mask the startup failure
                with contextlib.suppress(Exception):
                    close()
            self._permissions.note_device_unavailable(detail=str(exc)[:512])
            raise MicrophoneError(
                VoiceFailure(
                    code=VoiceFailureCode.DEVICE_UNAVAILABLE,
                    message="the configured capture device could not be started",
                    component="voice.microphone.sounddevice",
                    retriable=True,
                )
            ) from exc
        self._stream = stream
        self._session_id = session_id
        self._generation = generation

    def read(self) -> AudioFrame | None:
        if self._stream is None or self._session_id is None:
            raise MicrophoneError(
                VoiceFailure(
                    code=VoiceFailureCode.INVALID_STATE_TRANSITION,
                    message="microphone adapter is not open",
                    component="voice.microphone.sounddevice",
                )
            )
        self._permissions.authorize_capture(self._session_id)
        frames_per_block = int(self._sample_rate_hz * self._frame_ms / 1000)
        try:
            result = self._stream.read(frames_per_block)  # type: ignore[attr-defined]
        except Exception as exc:
            self._permissions.note_device_unavailable(detail=str(exc)[:512])
            raise MicrophoneError(
                VoiceFailure(
                    code=VoiceFailureCode.DEVICE_LOST,
                    message="the capture device was lost during recording",
                    component="voice.microphone.sounddevice",
                    retriable=True,
                )
            ) from exc
        if result is None:
            # Adapter contract: None when no frame is available within the
            # poll (real sounddevice always returns a full block; this maps
            # a stream-level no-data result onto the documented contract).
            return None
        data, _overflowed = result
        pcm = bytes(data)
        return make_frame(
            self._session_id,
            self._generation,
            0,
            self._sample_rate_hz,
            pcm,
            captured_at=self._clock(),
        )

    def close(self) -> None:
        stream = self._stream
        self._stream = None
        self._session_id = None
        if stream is not None:
            close = getattr(stream, "close", None)
            if callable(close):
                close()

    def health(self) -> RuntimeHealth:
        module = self._module()
        if module is None:
            return RuntimeHealth(
                component="microphone.sounddevice",
                state=RuntimeComponentState.UNAVAILABLE,
                reason=VoiceFailureCode.RUNTIME_UNAVAILABLE,
                detail="sounddevice is not installed; capture unavailable",
                checked_at=datetime.now(UTC),
            )
        return RuntimeHealth(
            component="microphone.sounddevice",
            state=RuntimeComponentState.AVAILABLE,
            checked_at=datetime.now(UTC),
        )


__all__ = [
    "MicrophoneAdapter",
    "MicrophoneError",
    "MicrophonePermissionError",
    "SoundDeviceMicrophone",
    "SyntheticMicrophone",
]
