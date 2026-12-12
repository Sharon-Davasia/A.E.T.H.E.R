"""Follow-up conversation windows (Phase 5, Work Package E).

The Master Specification's configurable six-second default follow-up window:

* separately configurable and disableable;
* starts only during an explicitly authorized active voice session;
* supports bounded extension when AETHER asks a question;
* expires automatically;
* closes on privacy disable, quiet mode, session termination and relevant
  privacy events;
* never creates indefinite background recording.

Conversational references are short-lived, carry source, scope and expiry,
are invalidated on relevant focus/project changes, and ambiguous pronouns
("that file") require clarification instead of silent guessing.  Phase 7
persistent memory is deliberately out of scope here, and raw audio
persistence stays disabled.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from aether.voice.contracts import (
    ConversationalReference,
    FollowUpSession,
    ReferenceScope,
    VoiceFailure,
    VoiceFailureCode,
)

MAX_LIVE_REFERENCES = 32


class FollowUpError(Exception):
    def __init__(self, failure: VoiceFailure) -> None:
        super().__init__(failure.message)
        self.failure = failure


class FollowUpWindowManager:
    """Bounded follow-up window + short-lived reference store."""

    def __init__(
        self,
        *,
        enabled: bool = True,
        window_seconds: float = 6.0,
        max_extensions: int = 3,
        max_total_seconds: float = 60.0,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if window_seconds <= 0:
            raise ValueError("window_seconds must be positive")
        if max_total_seconds < window_seconds:
            raise ValueError("max_total_seconds must cover at least one window")
        self._enabled = enabled
        self._window_seconds = window_seconds
        self._max_extensions = max_extensions
        self._max_total_seconds = max_total_seconds
        self._clock = clock or (lambda: datetime.now(UTC))
        self._current: FollowUpSession | None = None
        self._references: list[ConversationalReference] = []

    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def window_seconds(self) -> float:
        return self._window_seconds

    def reconfigure(self, *, enabled: bool, window_seconds: float) -> None:
        """Apply new bounds to the LIVE manager (P5-N14 correction 3).

        The authoritative configuration and the actual operating state can
        never disagree: a reconfiguration closes any current window and the
        new bounds apply from the next one.
        """
        if window_seconds <= 0:
            raise ValueError("window_seconds must be positive")
        self._enabled = enabled
        self._window_seconds = window_seconds
        self.close(reason="follow-up window reconfigured")

    @property
    def current(self) -> FollowUpSession | None:
        return self._current

    def start(self, session_id: str, *, authorized: bool) -> FollowUpSession | None:
        """Open the follow-up window.  Only for an authorized active session."""
        if not self._enabled:
            return None
        if not authorized:
            raise FollowUpError(
                VoiceFailure(
                    code=VoiceFailureCode.PRIVACY_REVOKED,
                    message="follow-up listening requires an explicitly authorized session",
                    component="voice.followup",
                )
            )
        now = self._clock()
        session = FollowUpSession(
            follow_up_id=str(uuid4()),
            session_id=session_id,
            started_at=now,
            expires_at=now + timedelta(seconds=self._window_seconds),
            extension_count=0,
            open=True,
        )
        self._current = session
        return session

    def extend_for_question(self, session_id: str) -> FollowUpSession:
        """Bounded extension when AETHER itself asks a question."""
        current = self._current
        if current is None or not current.open or current.session_id != session_id:
            raise FollowUpError(
                VoiceFailure(
                    code=VoiceFailureCode.SESSION_EXPIRED,
                    message="no open follow-up window to extend",
                    component="voice.followup",
                )
            )
        if current.extension_count >= self._max_extensions:
            raise FollowUpError(
                VoiceFailure(
                    code=VoiceFailureCode.BOUND_EXCEEDED,
                    message="follow-up extension bound reached",
                    component="voice.followup",
                )
            )
        now = self._clock()
        new_expiry = now + timedelta(seconds=self._window_seconds)
        hard_stop = current.started_at + timedelta(seconds=self._max_total_seconds)
        if new_expiry > hard_stop:
            new_expiry = hard_stop
        if new_expiry <= now:
            self.close(reason="follow-up total bound reached")
            raise FollowUpError(
                VoiceFailure(
                    code=VoiceFailureCode.BOUND_EXCEEDED,
                    message="follow-up window reached its total time bound",
                    component="voice.followup",
                )
            )
        updated = current.model_copy(
            update={
                "expires_at": new_expiry,
                "extension_count": current.extension_count + 1,
            }
        )
        self._current = updated
        return updated

    def poll(self) -> FollowUpSession | None:
        """Return the live window, closing it when expired."""
        current = self._current
        if current is None:
            return None
        if self._clock() >= current.expires_at:
            self.close(reason="follow-up window expired")
            return None
        return current

    def close(self, *, reason: str) -> None:
        if self._current is not None:
            self._current = self._current.model_copy(update={"open": False})
        self._current = None
        del reason

    # -- conversational references -------------------------------------------

    def add_reference(
        self,
        *,
        scope: ReferenceScope,
        source: str,
        value: str,
        ttl_seconds: float,
        now: datetime | None = None,
    ) -> ConversationalReference:
        if ttl_seconds <= 0 or ttl_seconds > self._max_total_seconds:
            raise ValueError("reference ttl outside configured bounds")
        created = now or self._clock()
        ref = ConversationalReference(
            ref_id=str(uuid4()),
            scope=scope,
            source=source[:256],
            value=value[:512],
            created_at=created,
            expires_at=created + timedelta(seconds=ttl_seconds),
        )
        self._references.append(ref)
        self._prune_references(created)
        return ref

    def live_references(
        self, *, scope: ReferenceScope | None = None, now: datetime | None = None
    ) -> tuple[ConversationalReference, ...]:
        current = now or self._clock()
        self._prune_references(current)
        return tuple(
            ref
            for ref in self._references
            if not ref.invalidated and (scope is None or ref.scope is scope)
        )

    def invalidate_scope(self, scope: ReferenceScope, *, reason: str) -> int:
        """Invalidate references on focus/project/resource changes."""
        count = 0
        for ref in self._references:
            if ref.scope is scope and not ref.invalidated:
                # In-place invalidation so holders of the reference observe it.
                ref.invalidated = True
                ref.invalidation_reason = reason[:256]
                count += 1
        return count

    def resolve_pronoun(
        self,
        phrase: str,
        *,
        scope: ReferenceScope,
        now: datetime | None = None,
    ) -> ConversationalReference | None:
        """Resolve short conversational references; refuse ambiguity.

        A single live reference of the requested scope resolves; zero or
        several candidates return ``None`` so the caller must ask for
        clarification (Work Package E: "clarify ambiguous pronouns such as
        'that file'").
        """
        candidates = self.live_references(scope=scope, now=now)
        if len(candidates) != 1:
            return None
        del phrase  # resolution is scope-based; wording is the model's job
        return candidates[0]

    def _prune_references(self, now: datetime) -> None:
        self._references = [
            ref for ref in self._references if not ref.invalidated and ref.expires_at > now
        ]
        if len(self._references) > MAX_LIVE_REFERENCES:
            del self._references[: len(self._references) - MAX_LIVE_REFERENCES]


__all__ = ["FollowUpError", "FollowUpWindowManager"]
