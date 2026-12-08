"""Phase 5 voice lifecycle and microphone privacy (Work Packages A3, B1)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from aether.voice.contracts import (
    MicrophonePermissionState,
    PrivacyEventKind,
    VoiceFailureCode,
)
from aether.voice.lifecycle import (
    IllegalVoiceTransition,
    StaleVoiceEvent,
    VoiceLifecycle,
    VoiceLifecycleState,
)
from aether.voice.permissions import MicrophonePermissionController, MicrophonePermissionError


def test_lifecycle_starts_disabled() -> None:
    lifecycle = VoiceLifecycle()
    assert lifecycle.state is VoiceLifecycleState.DISABLED
    assert lifecycle.generation == 1


def test_lifecycle_legal_walk() -> None:
    lifecycle = VoiceLifecycle()
    lifecycle.transition(VoiceLifecycleState.IDLE)
    lifecycle.transition(VoiceLifecycleState.LISTENING)
    lifecycle.transition(VoiceLifecycleState.TRANSCRIBING)
    lifecycle.transition(VoiceLifecycleState.PROCESSING)
    lifecycle.transition(VoiceLifecycleState.SPEAKING)
    lifecycle.transition(VoiceLifecycleState.FOLLOW_UP_LISTENING)
    lifecycle.transition(VoiceLifecycleState.TRANSCRIBING)
    lifecycle.transition(VoiceLifecycleState.CLARIFICATION_REQUIRED)
    lifecycle.transition(VoiceLifecycleState.CANCELLING)
    lifecycle.transition(VoiceLifecycleState.IDLE)
    assert lifecycle.state is VoiceLifecycleState.IDLE


def test_lifecycle_rejects_illegal_transitions() -> None:
    lifecycle = VoiceLifecycle()
    with pytest.raises(IllegalVoiceTransition):
        lifecycle.transition(VoiceLifecycleState.SPEAKING)
    lifecycle.transition(VoiceLifecycleState.IDLE)
    with pytest.raises(IllegalVoiceTransition):
        lifecycle.transition(VoiceLifecycleState.FOLLOW_UP_LISTENING)


def test_lifecycle_generation_rejects_stale_events() -> None:
    lifecycle = VoiceLifecycle()
    generation = lifecycle.generation
    lifecycle.transition(VoiceLifecycleState.IDLE)
    with pytest.raises(StaleVoiceEvent):
        lifecycle.reject_if_stale(generation, component="voice.test")
    lifecycle.reject_if_stale(lifecycle.generation, component="voice.test")


def test_lifecycle_fault_carries_failure() -> None:
    from aether.voice.contracts import VoiceFailure

    lifecycle = VoiceLifecycle()
    lifecycle.transition(VoiceLifecycleState.IDLE)
    failure = VoiceFailure(
        code=VoiceFailureCode.INTERNAL_ERROR,
        message="boom",
        component="voice.test",
    )
    lifecycle.transition(VoiceLifecycleState.FAULTED, failure=failure)
    assert lifecycle.last_failure is failure
    with pytest.raises(ValueError):
        lifecycle.transition(VoiceLifecycleState.IDLE, failure=failure)


def test_lifecycle_force_settles_privacy_paths() -> None:
    lifecycle = VoiceLifecycle()
    lifecycle.transition(VoiceLifecycleState.IDLE)
    lifecycle.transition(VoiceLifecycleState.LISTENING)
    before = lifecycle.generation
    lifecycle.force(VoiceLifecycleState.DISABLED)
    assert lifecycle.state is VoiceLifecycleState.DISABLED
    assert lifecycle.generation > before


# ---------------------------------------------------------------------------
# Microphone permission and privacy (B1)
# ---------------------------------------------------------------------------


class _Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


def test_capture_is_disabled_by_default() -> None:
    permissions = MicrophonePermissionController()
    with pytest.raises(MicrophonePermissionError) as excinfo:
        permissions.authorize_capture("session-1")
    assert excinfo.value.failure.code is VoiceFailureCode.MICROPHONE_DISABLED
    assert permissions.device_released is True


def test_explicit_opt_in_grants_session_bound_consent() -> None:
    permissions = MicrophonePermissionController()
    permissions.request_consent()
    assert permissions.state is MicrophonePermissionState.REQUESTED
    with pytest.raises(MicrophonePermissionError):
        permissions.authorize_capture("session-1")
    permissions.grant_consent("session-1", device_id="mic-0")
    permissions.authorize_capture("session-1")
    # Consent is bound to exactly one listening session.
    with pytest.raises(MicrophonePermissionError) as excinfo:
        permissions.authorize_capture("session-2")
    assert excinfo.value.failure.code is VoiceFailureCode.SESSION_REPLACED
    assert permissions.device_released is False


def test_revocation_is_immediate() -> None:
    permissions = MicrophonePermissionController()
    permissions.grant_consent("session-1")
    permissions.revoke()
    assert permissions.state is MicrophonePermissionState.REVOKED
    assert permissions.device_released is True
    with pytest.raises(MicrophonePermissionError) as excinfo:
        permissions.authorize_capture("session-1")
    assert excinfo.value.failure.code is VoiceFailureCode.PRIVACY_REVOKED
    kinds = [event.kind for event in permissions.privacy_events]
    assert PrivacyEventKind.CONSENT_REVOKED in kinds


def test_consent_expiry_reverts_to_disabled() -> None:
    clock = _Clock()
    permissions = MicrophonePermissionController(clock=clock, max_session_seconds=60)
    permissions.grant_consent("session-1", ttl_seconds=30)
    clock.advance(31)
    with pytest.raises(MicrophonePermissionError) as excinfo:
        permissions.authorize_capture("session-1")
    assert excinfo.value.failure.code is VoiceFailureCode.SESSION_EXPIRED
    assert permissions.state is MicrophonePermissionState.DISABLED


def test_device_loss_is_truthful_and_reconnect_requires_new_consent() -> None:
    permissions = MicrophonePermissionController()
    permissions.grant_consent("session-1", device_id="mic-0")
    permissions.note_device_unavailable()
    assert permissions.state is MicrophonePermissionState.DEVICE_UNAVAILABLE
    with pytest.raises(MicrophonePermissionError) as excinfo:
        permissions.authorize_capture("session-1")
    assert excinfo.value.failure.code is VoiceFailureCode.DEVICE_UNAVAILABLE
    permissions.note_device_reconnected("mic-1")
    assert permissions.state is MicrophonePermissionState.REQUESTED
    with pytest.raises(MicrophonePermissionError):
        permissions.authorize_capture("session-1")


def test_denied_consent_blocks_capture() -> None:
    permissions = MicrophonePermissionController()
    permissions.request_consent()
    permissions.deny_consent()
    with pytest.raises(MicrophonePermissionError) as excinfo:
        permissions.authorize_capture("session-1")
    assert excinfo.value.failure.code is VoiceFailureCode.MICROPHONE_PERMISSION_DENIED


def test_microphone_grant_carries_no_other_permissions() -> None:
    permissions = MicrophonePermissionController()
    permission = permissions.grant_consent("session-1")
    assert permission.scope == "microphone_capture"
    extra = permission.model_dump()
    assert set(extra.keys()) == {
        "schema_version",
        "state",
        "device_id",
        "granted_at",
        "expires_at",
        "scope",
        "revoked_reason",
    }


def test_privacy_event_log_is_bounded() -> None:
    permissions = MicrophonePermissionController()
    for index in range(300):
        permissions.grant_consent(f"session-{index}")
        permissions.disable()
    assert len(permissions.privacy_events) <= 256


def test_grant_ttl_bounds_enforced() -> None:
    permissions = MicrophonePermissionController(max_session_seconds=60)
    with pytest.raises(ValueError):
        permissions.grant_consent("session-1", ttl_seconds=3_600)
    with pytest.raises(ValueError):
        permissions.grant_consent("", ttl_seconds=30)
