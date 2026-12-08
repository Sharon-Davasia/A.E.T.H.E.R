"""Microphone permission and privacy control (Phase 5, Work Package B1).

Capture is disabled by default.  Consent is explicit, session-bound and
immediately revocable.  A microphone grant carries the single scope
``microphone_capture`` and never confers unrelated permissions.

This module is deliberately framework-free: the Electron layer maps its
media-permission decisions onto these states and never globally enables
Chromium media permissions.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from aether.voice.contracts import (
    MicrophonePermission,
    MicrophonePermissionState,
    PrivacyEvent,
    PrivacyEventKind,
    VoiceFailure,
    VoiceFailureCode,
)

__all__ = [
    "MicrophonePermissionController",
    "MicrophonePermissionError",
    "MicrophonePermissionState",
]


class MicrophonePermissionError(Exception):
    """Raised when capture is attempted without live session-bound consent."""

    def __init__(self, failure: VoiceFailure) -> None:
        super().__init__(failure.message)
        self.failure = failure


class MicrophonePermissionController:
    """Session-bound microphone consent state machine.

    Guarantees:

    * default state is ``DISABLED`` — no capture until explicit opt-in;
    * consent is bound to one listening-session id and an expiry;
    * revocation is immediate and clears device selection;
    * device loss/unavailability is reported truthfully, not swallowed;
    * shutdown releases the device.
    """

    def __init__(
        self,
        *,
        clock: Callable[[], datetime] | None = None,
        max_session_seconds: int = 1_800,
    ) -> None:
        if max_session_seconds < 30:
            raise ValueError("max_session_seconds must be at least 30")
        self._clock = clock or (lambda: datetime.now(UTC))
        self._max_session_seconds = max_session_seconds
        self._permission = MicrophonePermission()
        self._bound_session_id: str | None = None
        self._events: list[PrivacyEvent] = []
        self._device_released = True

    # -- introspection -----------------------------------------------------

    @property
    def permission(self) -> MicrophonePermission:
        return self._permission

    @property
    def state(self) -> MicrophonePermissionState:
        return self._permission.state

    @property
    def privacy_events(self) -> tuple[PrivacyEvent, ...]:
        return tuple(self._events)

    @property
    def device_released(self) -> bool:
        return self._device_released

    # -- consent lifecycle ---------------------------------------------------

    def request_consent(self) -> MicrophonePermission:
        """Record that consent has been requested.  Capture stays blocked."""
        if self._permission.state is MicrophonePermissionState.GRANTED:
            return self._permission
        self._permission = MicrophonePermission(
            state=MicrophonePermissionState.REQUESTED,
            device_id=self._permission.device_id,
        )
        return self._permission

    def grant_consent(
        self,
        session_id: str,
        *,
        device_id: str | None = None,
        ttl_seconds: float | None = None,
    ) -> MicrophonePermission:
        """Explicit user opt-in bound to one listening session."""
        if not session_id or len(session_id) > 128:
            raise ValueError("session_id must be a bounded non-empty identity")
        ttl = ttl_seconds if ttl_seconds is not None else float(self._max_session_seconds)
        if ttl <= 0 or ttl > self._max_session_seconds:
            raise ValueError("consent ttl outside configured bounds")
        now = self._clock()
        self._permission = MicrophonePermission(
            state=MicrophonePermissionState.GRANTED,
            device_id=device_id,
            granted_at=now,
            expires_at=now + timedelta(seconds=ttl),
        )
        self._bound_session_id = session_id
        self._device_released = False
        self._record(PrivacyEventKind.MICROPHONE_CONSENT_GRANTED, session_id=session_id)
        return self._permission

    def deny_consent(self) -> MicrophonePermission:
        self._permission = MicrophonePermission(
            state=MicrophonePermissionState.DENIED,
            device_id=None,
            revoked_reason=VoiceFailureCode.MICROPHONE_PERMISSION_DENIED,
        )
        self._bound_session_id = None
        self._release_device()
        return self._permission

    def revoke(self, *, reason: str = "user revoked microphone consent") -> MicrophonePermission:
        """Immediate privacy disable: capture and playback of captured audio
        stop at once."""
        self._permission = MicrophonePermission(
            state=MicrophonePermissionState.REVOKED,
            device_id=None,
            revoked_reason=VoiceFailureCode.PRIVACY_REVOKED,
        )
        self._bound_session_id = None
        self._release_device()
        self._record(
            PrivacyEventKind.CONSENT_REVOKED,
            detail=reason[:512],
        )
        return self._permission

    def disable(self) -> MicrophonePermission:
        """Return to the safe default: microphone disabled."""
        self._permission = MicrophonePermission(
            state=MicrophonePermissionState.DISABLED,
            device_id=None,
        )
        self._bound_session_id = None
        self._release_device()
        self._record(PrivacyEventKind.MICROPHONE_DISABLED)
        return self._permission

    def note_device_unavailable(self, *, detail: str = "capture device unavailable") -> None:
        self._permission = MicrophonePermission(
            state=MicrophonePermissionState.DEVICE_UNAVAILABLE,
            device_id=None,
            granted_at=self._permission.granted_at,
            expires_at=self._permission.expires_at,
            revoked_reason=VoiceFailureCode.DEVICE_UNAVAILABLE,
        )
        self._release_device()
        self._record(PrivacyEventKind.CONSENT_REVOKED, detail=detail[:512])

    def note_device_reconnected(self, device_id: str) -> MicrophonePermission:
        """Reconnection re-requests consent; it never silently re-grants."""
        del device_id
        return self.request_consent()

    # -- capture gating ------------------------------------------------------

    def authorize_capture(self, session_id: str, *, now: datetime | None = None) -> None:
        """Raise unless live, unexpired, session-bound consent exists."""
        current = now or self._clock()
        if self._permission.state is MicrophonePermissionState.DISABLED:
            raise MicrophonePermissionError(
                VoiceFailure(
                    code=VoiceFailureCode.MICROPHONE_DISABLED,
                    message="microphone capture is disabled by default; explicit opt-in required",
                    component="voice.microphone",
                )
            )
        if self._permission.state is MicrophonePermissionState.DENIED:
            raise MicrophonePermissionError(
                VoiceFailure(
                    code=VoiceFailureCode.MICROPHONE_PERMISSION_DENIED,
                    message="microphone permission was denied",
                    component="voice.microphone",
                )
            )
        if self._permission.state is MicrophonePermissionState.REVOKED:
            raise MicrophonePermissionError(
                VoiceFailure(
                    code=VoiceFailureCode.PRIVACY_REVOKED,
                    message="microphone consent has been revoked",
                    component="voice.microphone",
                )
            )
        if self._permission.state is MicrophonePermissionState.DEVICE_UNAVAILABLE:
            raise MicrophonePermissionError(
                VoiceFailure(
                    code=VoiceFailureCode.DEVICE_UNAVAILABLE,
                    message="no usable capture device is available",
                    component="voice.microphone",
                )
            )
        if self._permission.state is not MicrophonePermissionState.GRANTED:
            raise MicrophonePermissionError(
                VoiceFailure(
                    code=VoiceFailureCode.MICROPHONE_PERMISSION_DENIED,
                    message="microphone consent has not been granted",
                    component="voice.microphone",
                )
            )
        assert self._permission.expires_at is not None
        if current >= self._permission.expires_at:
            self.disable()
            raise MicrophonePermissionError(
                VoiceFailure(
                    code=VoiceFailureCode.SESSION_EXPIRED,
                    message="microphone consent has expired",
                    component="voice.microphone",
                )
            )
        if self._bound_session_id != session_id:
            raise MicrophonePermissionError(
                VoiceFailure(
                    code=VoiceFailureCode.SESSION_REPLACED,
                    message="microphone consent is bound to a different listening session",
                    component="voice.microphone",
                )
            )

    def _release_device(self) -> None:
        self._device_released = True

    def _record(
        self,
        kind: PrivacyEventKind,
        *,
        session_id: str | None = None,
        detail: str | None = None,
    ) -> None:
        self._events.append(
            PrivacyEvent(
                event_id=str(uuid4()),
                kind=kind,
                occurred_at=self._clock(),
                session_id=session_id,
                detail=detail,
            )
        )
        # Bounded privacy log; events are metadata only.
        if len(self._events) > 256:
            del self._events[: len(self._events) - 256]
