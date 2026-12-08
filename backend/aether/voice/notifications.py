"""Notification and focus policy (Phase 5, Work Package G).

Levels: ``SILENT``, ``NORMAL``, ``IMPORTANT``, ``CRITICAL``.  Explicit Do
Not Disturb and quiet mode are supported.  Fullscreen/meeting-aware
suppression uses only trusted, consented observations — meeting state is
never inferred from microphone activity, and when context is unavailable or
uncertain the policy behaves conservatively (queue or non-audio surface).

Bounded queues, expiry, deduplication and cancellation are enforced.
Notification delivery never grants task authority.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from enum import StrEnum
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

from aether.voice.contracts import StrictContract


class NotificationLevel(StrEnum):
    SILENT = "SILENT"
    NORMAL = "NORMAL"
    IMPORTANT = "IMPORTANT"
    CRITICAL = "CRITICAL"


class NotificationPresentation(StrEnum):
    AUDIO = "AUDIO"
    VISUAL = "VISUAL"
    QUEUED = "QUEUED"
    SUPPRESSED = "SUPPRESSED"


class NotificationRequest(StrictContract):
    schema_version: str = "1.0"
    notification_id: str = Field(default="", max_length=128)
    level: NotificationLevel
    title: str = Field(min_length=1, max_length=200)
    body: str = Field(max_length=1_000)
    dedupe_key: str = Field(min_length=1, max_length=128)
    created_at: datetime
    expires_at: datetime
    # Delivery of a notification never carries or grants task authority.
    grants_task_authority: bool = False

    @model_validator(mode="after")
    def _check_authority(self) -> NotificationRequest:
        if self.grants_task_authority:
            raise ValueError("notification delivery can never grant task authority")
        return self


class NotificationDecision(StrictContract):
    schema_version: str = "1.0"
    notification_id: str = Field(max_length=128)
    level: NotificationLevel
    presentation: NotificationPresentation
    reason: str = Field(min_length=1, max_length=256)
    delivered_at: datetime


class FocusObservation(BaseModel):
    """Trusted, consented observation of the desktop context.

    ``consent`` must be True and ``certainty`` must be ``observed`` for
    suppression decisions; otherwise the policy stays conservative.
    """

    model_config = ConfigDict(extra="forbid", strict=True)

    consent: bool = False
    fullscreen: bool | None = None
    meeting_likely: bool | None = None
    certainty: Literal["observed", "uncertain", "unknown"] = "unknown"

    @property
    def trusted(self) -> bool:
        return self.consent and self.certainty == "observed"


class NotificationPolicy:
    """Deterministic, bounded notification decisions."""

    def __init__(
        self,
        *,
        max_queue: int = 32,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._max_queue = max_queue
        self._clock = clock or _now
        self._dnd = False
        self._quiet = False
        self._queue: list[NotificationRequest] = []
        self._delivered: dict[str, NotificationDecision] = {}
        self._decisions: list[NotificationDecision] = []

    # -- explicit user controls ------------------------------------------------

    @property
    def dnd_enabled(self) -> bool:
        return self._dnd

    @property
    def quiet_enabled(self) -> bool:
        return self._quiet

    def set_do_not_disturb(self, enabled: bool) -> None:
        self._dnd = enabled

    def set_quiet_mode(self, enabled: bool) -> None:
        self._quiet = enabled

    # -- delivery decisions -----------------------------------------------------

    def decide(
        self,
        request: NotificationRequest,
        *,
        focus: FocusObservation | None = None,
    ) -> NotificationDecision:
        now = self._clock()
        if request.grants_task_authority:
            raise ValueError("notification delivery can never grant task authority")
        if now >= request.expires_at:
            return self._record(
                request,
                NotificationPresentation.SUPPRESSED,
                "notification expired before delivery",
                now,
            )
        if request.dedupe_key in self._delivered:
            return self._record(
                request, NotificationPresentation.SUPPRESSED, "duplicate notification", now
            )

        if request.level is NotificationLevel.CRITICAL:
            # Critical approval requests remain visually accessible even in
            # DND; speech is still withheld during quiet/DND.
            presentation = (
                NotificationPresentation.VISUAL
                if (self._dnd or self._quiet)
                else NotificationPresentation.AUDIO
            )
            return self._finish(request, presentation, "critical notifications stay visible", now)

        if self._dnd:
            return self._queue_or_visual(request, now, reason="do-not-disturb is active")

        suppressed_by_context = self._context_suppresses(focus)
        if request.level is NotificationLevel.SILENT:
            return self._finish(
                request, NotificationPresentation.VISUAL, "silent level is visual-only", now
            )
        if self._quiet or suppressed_by_context:
            reason = (
                "quiet mode active"
                if self._quiet
                else "fullscreen or meeting context suppresses audio"
            )
            return self._queue_or_visual(request, now, reason=reason)
        return self._finish(request, NotificationPresentation.AUDIO, "normal delivery", now)

    def _context_suppresses(self, focus: FocusObservation | None) -> bool:
        if focus is None or not focus.trusted:
            # Unknown or unconsented context: behave conservatively.
            return True
        if focus.fullscreen is True:
            return True
        return focus.meeting_likely is True

    def _queue_or_visual(
        self, request: NotificationRequest, now: datetime, *, reason: str
    ) -> NotificationDecision:
        if request.level in {NotificationLevel.SILENT, NotificationLevel.NORMAL}:
            if len(self._queue) >= self._max_queue:
                return self._finish(
                    request,
                    NotificationPresentation.SUPPRESSED,
                    "bounded queue exhausted; low-priority event dropped",
                    now,
                )
            self._queue.append(request)
            return self._finish(request, NotificationPresentation.QUEUED, reason, now)
        # IMPORTANT events surface non-audio but stay visible.
        return self._finish(request, NotificationPresentation.VISUAL, reason, now)

    def drain_queue(self) -> tuple[NotificationRequest, ...]:
        """Deliver queued low-priority events when context normalises."""
        now = self._clock()
        live = [request for request in self._queue if now < request.expires_at]
        self._queue = []
        return tuple(live)

    def cancel(self, dedupe_key: str) -> bool:
        before = len(self._queue)
        self._queue = [request for request in self._queue if request.dedupe_key != dedupe_key]
        return len(self._queue) != before

    @property
    def queued_count(self) -> int:
        return len(self._queue)

    @property
    def decisions(self) -> tuple[NotificationDecision, ...]:
        return tuple(self._decisions)

    # -- internals ----------------------------------------------------------------

    def _finish(
        self,
        request: NotificationRequest,
        presentation: NotificationPresentation,
        reason: str,
        now: datetime,
    ) -> NotificationDecision:
        return self._record(request, presentation, reason, now)

    def _record(
        self,
        request: NotificationRequest,
        presentation: NotificationPresentation,
        reason: str,
        now: datetime,
    ) -> NotificationDecision:
        decision = NotificationDecision(
            notification_id=request.notification_id or str(uuid4()),
            level=request.level,
            presentation=presentation,
            reason=reason,
            delivered_at=now,
        )
        if presentation is not NotificationPresentation.SUPPRESSED:
            self._delivered[request.dedupe_key] = decision
        self._decisions.append(decision)
        if len(self._decisions) > 256:
            del self._decisions[: len(self._decisions) - 256]
        return decision


def _now() -> datetime:
    return datetime.now(UTC)


__all__ = [
    "FocusObservation",
    "NotificationDecision",
    "NotificationLevel",
    "NotificationPolicy",
    "NotificationPresentation",
    "NotificationRequest",
]
