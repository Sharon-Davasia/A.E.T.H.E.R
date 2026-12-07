"""Explicit voice lifecycle states (Phase 5, Work Package A3).

These labels describe the *voice pipeline* only.  They are NOT a replacement
for the authoritative task-state vocabulary (``PersistentTaskState`` /
``TaskState``).  A voice session completing never implies that an associated
computer action succeeded.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from enum import StrEnum

from aether.voice.contracts import VoiceFailure, VoiceFailureCode


class VoiceLifecycleState(StrEnum):
    DISABLED = "DISABLED"
    UNAVAILABLE = "UNAVAILABLE"
    IDLE = "IDLE"
    LISTENING = "LISTENING"
    TRANSCRIBING = "TRANSCRIBING"
    CLARIFICATION_REQUIRED = "CLARIFICATION_REQUIRED"
    PROCESSING = "PROCESSING"
    SPEAKING = "SPEAKING"
    FOLLOW_UP_LISTENING = "FOLLOW_UP_LISTENING"
    CANCELLING = "CANCELLING"
    FAULTED = "FAULTED"


# Legal voice lifecycle transitions.  Anything absent is illegal.
LEGAL_VOICE_TRANSITIONS: dict[VoiceLifecycleState, frozenset[VoiceLifecycleState]] = {
    VoiceLifecycleState.DISABLED: frozenset(
        {VoiceLifecycleState.IDLE, VoiceLifecycleState.UNAVAILABLE}
    ),
    VoiceLifecycleState.UNAVAILABLE: frozenset(
        {VoiceLifecycleState.DISABLED, VoiceLifecycleState.IDLE}
    ),
    VoiceLifecycleState.IDLE: frozenset(
        {
            VoiceLifecycleState.LISTENING,
            VoiceLifecycleState.PROCESSING,
            VoiceLifecycleState.SPEAKING,
            VoiceLifecycleState.DISABLED,
            VoiceLifecycleState.UNAVAILABLE,
            VoiceLifecycleState.CANCELLING,
            VoiceLifecycleState.FAULTED,
        }
    ),
    VoiceLifecycleState.LISTENING: frozenset(
        {
            VoiceLifecycleState.TRANSCRIBING,
            VoiceLifecycleState.CANCELLING,
            VoiceLifecycleState.IDLE,
            VoiceLifecycleState.FOLLOW_UP_LISTENING,
            VoiceLifecycleState.DISABLED,
            VoiceLifecycleState.FAULTED,
        }
    ),
    VoiceLifecycleState.TRANSCRIBING: frozenset(
        {
            VoiceLifecycleState.CLARIFICATION_REQUIRED,
            VoiceLifecycleState.PROCESSING,
            VoiceLifecycleState.IDLE,
            VoiceLifecycleState.CANCELLING,
            VoiceLifecycleState.FAULTED,
            VoiceLifecycleState.LISTENING,
        }
    ),
    VoiceLifecycleState.CLARIFICATION_REQUIRED: frozenset(
        {
            VoiceLifecycleState.LISTENING,
            VoiceLifecycleState.FOLLOW_UP_LISTENING,
            VoiceLifecycleState.IDLE,
            VoiceLifecycleState.CANCELLING,
            VoiceLifecycleState.DISABLED,
            VoiceLifecycleState.FAULTED,
        }
    ),
    VoiceLifecycleState.PROCESSING: frozenset(
        {
            VoiceLifecycleState.SPEAKING,
            VoiceLifecycleState.CLARIFICATION_REQUIRED,
            VoiceLifecycleState.IDLE,
            VoiceLifecycleState.CANCELLING,
            VoiceLifecycleState.FAULTED,
            VoiceLifecycleState.FOLLOW_UP_LISTENING,
        }
    ),
    VoiceLifecycleState.SPEAKING: frozenset(
        {
            VoiceLifecycleState.FOLLOW_UP_LISTENING,
            VoiceLifecycleState.IDLE,
            VoiceLifecycleState.CANCELLING,
            VoiceLifecycleState.LISTENING,
            VoiceLifecycleState.FAULTED,
        }
    ),
    VoiceLifecycleState.FOLLOW_UP_LISTENING: frozenset(
        {
            VoiceLifecycleState.TRANSCRIBING,
            VoiceLifecycleState.LISTENING,
            VoiceLifecycleState.IDLE,
            VoiceLifecycleState.CANCELLING,
            VoiceLifecycleState.DISABLED,
            VoiceLifecycleState.FAULTED,
        }
    ),
    VoiceLifecycleState.CANCELLING: frozenset(
        {
            VoiceLifecycleState.IDLE,
            VoiceLifecycleState.LISTENING,
            VoiceLifecycleState.DISABLED,
            VoiceLifecycleState.FAULTED,
        }
    ),
    VoiceLifecycleState.FAULTED: frozenset(
        {VoiceLifecycleState.IDLE, VoiceLifecycleState.DISABLED, VoiceLifecycleState.UNAVAILABLE}
    ),
}


class IllegalVoiceTransition(ValueError):
    """Raised when a requested voice lifecycle transition is not permitted."""


class VoiceLifecycle:
    """Guarded voice lifecycle with stale-event protection.

    Every state change increments a monotonic ``generation``.  Adapters and
    sessions carry the generation they were created under; results stamped
    with an older generation are rejected as stale (Work Package A2:
    "prevent stale events, duplicate submissions and cross-session leakage").
    """

    def __init__(
        self,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._state = VoiceLifecycleState.DISABLED
        self._generation = 1
        self._clock = clock or (lambda: datetime.now(UTC))
        self._last_failure: VoiceFailure | None = None
        self._changed_at = self._clock()

    @property
    def state(self) -> VoiceLifecycleState:
        return self._state

    @property
    def generation(self) -> int:
        return self._generation

    @property
    def changed_at(self) -> datetime:
        return self._changed_at

    @property
    def last_failure(self) -> VoiceFailure | None:
        return self._last_failure

    def can_transition(self, to_state: VoiceLifecycleState) -> bool:
        return to_state in LEGAL_VOICE_TRANSITIONS.get(self._state, frozenset())

    def transition(
        self,
        to_state: VoiceLifecycleState,
        *,
        failure: VoiceFailure | None = None,
    ) -> int:
        """Move to ``to_state`` and return the new generation."""
        if to_state not in LEGAL_VOICE_TRANSITIONS.get(self._state, frozenset()):
            raise IllegalVoiceTransition(
                f"illegal voice lifecycle transition: {self._state.value} -> {to_state.value}"
            )
        if failure is not None and to_state is not VoiceLifecycleState.FAULTED:
            raise ValueError("failure details may only be attached to a FAULTED transition")
        self._state = to_state
        self._generation += 1
        self._changed_at = self._clock()
        if to_state is VoiceLifecycleState.FAULTED:
            self._last_failure = failure or VoiceFailure(
                code=VoiceFailureCode.INTERNAL_ERROR,
                message="voice pipeline faulted without detail",
                component="voice.lifecycle",
            )
        else:
            self._last_failure = None
        return self._generation

    def is_current(self, generation: int) -> bool:
        """True when ``generation`` matches the live generation."""
        return generation == self._generation

    def force(self, to_state: VoiceLifecycleState) -> int:
        """Privileged settle transition for privacy/shutdown/fault paths.

        Privacy disable and controlled shutdown must always succeed even
        from an unexpected state.  The generation still advances so stale
        events from the abandoned state are rejected.
        """
        self._state = to_state
        self._generation += 1
        self._changed_at = self._clock()
        self._last_failure = None
        return self._generation

    def reject_if_stale(self, generation: int, *, component: str) -> None:
        if generation != self._generation:
            raise StaleVoiceEvent(
                VoiceFailure(
                    code=VoiceFailureCode.STALE_EVENT,
                    message="event generation is stale for the current voice lifecycle",
                    component=component,
                    retriable=False,
                )
            )


class StaleVoiceEvent(Exception):
    """Raised when an event or result references an older generation."""

    def __init__(self, failure: VoiceFailure) -> None:
        super().__init__(failure.message)
        self.failure = failure
