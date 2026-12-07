"""Voice intent routing into existing workflow authority (Phase 5, C1/C2/D4).

Voice transcripts never touch filesystem writers, OS automation or
application adapters directly.  Validated intents cross this gateway into
the *existing* authoritative boundaries:

* known-folder requests -> the permitted navigation workflow over
  registered resource roots;
* code inspection -> the scoped coding-context and trusted review
  workflow, with source/diagnostics disclosure keeping separate consent;
* pause/stop/resume -> the authoritative persistent task lifecycle, with
  safe checkpoints and the full cancellation vocabulary.

When an underlying capability remains restricted the gateway returns an
honest unavailable result.  It never activates an unfinished Phase 3/4
capability to make a Phase 5 scenario pass.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Protocol, runtime_checkable

from aether.voice.contracts import (
    CancellationAck,
    CancellationOutcome,
    CancellationScope,
    VoiceFailure,
    VoiceFailureCode,
    VoiceIntent,
    VoiceIntentKind,
)


class RouteStatus(StrEnum):
    COMPLETED = "COMPLETED"  # routed through an authoritative workflow
    PROPOSED = "PROPOSED"  # awaits trusted approval / planning
    CLARIFICATION_REQUIRED = "CLARIFICATION_REQUIRED"
    UNAVAILABLE = "UNAVAILABLE"  # capability honestly restricted
    REFUSED = "REFUSED"
    INFORMATIONAL = "INFORMATIONAL"


@dataclass(frozen=True, slots=True)
class RouteResult:
    """Honest outcome document for one routed intent."""

    intent_id: str
    kind: VoiceIntentKind
    status: RouteStatus
    detail: str
    task_id: str | None = None
    failure: VoiceFailure | None = None
    requires_trusted_approval: bool = False
    evidence: tuple[str, ...] = field(default_factory=tuple)


@runtime_checkable
class NavigationPort(Protocol):
    """The existing permitted navigation workflow (registered roots only)."""

    def open_registered_folder(self, query: str) -> RouteResult: ...


@runtime_checkable
class CodingContextPort(Protocol):
    """The existing scoped coding-context + trusted review workflow."""

    def request_code_inspection(self, subject: str) -> RouteResult: ...


@runtime_checkable
class TaskLifecyclePort(Protocol):
    """The authoritative persistent task lifecycle."""

    def pause_task(self, task_hint: str) -> CancellationAck: ...

    def stop_task(self, task_hint: str) -> CancellationAck: ...

    def resume_task(self, task_hint: str) -> RouteResult: ...


@dataclass(frozen=True, slots=True)
class VoiceActionPorts:
    navigation: NavigationPort | None = None
    coding: CodingContextPort | None = None
    tasks: TaskLifecyclePort | None = None


class VoiceActionGateway:
    """Routes validated voice intents into existing workflow authority."""

    def __init__(self, ports: VoiceActionPorts) -> None:
        self._ports = ports

    def route(self, intent: VoiceIntent) -> RouteResult:
        if intent.authorization_weight != "none":
            # Defensive: nothing in this gateway accepts authorization from voice.
            return self._refused(
                intent,
                "voice intents can never carry authorization weight",
            )
        kind = intent.kind
        if kind is VoiceIntentKind.OPEN_REGISTERED_FOLDER:
            return self._open_folder(intent)
        if kind is VoiceIntentKind.CODE_INSPECTION:
            return self._code_inspection(intent)
        if kind is VoiceIntentKind.PAUSE_TASK:
            return self._task_cancellation(intent, pause=True)
        if kind is VoiceIntentKind.STOP_TASK:
            return self._task_cancellation(intent, pause=False)
        if kind is VoiceIntentKind.RESUME_TASK:
            return self._resume(intent)
        if kind in {
            VoiceIntentKind.INTERRUPT_SPEECH,
            VoiceIntentKind.DND_ENABLE,
            VoiceIntentKind.DND_DISABLE,
            VoiceIntentKind.NOTIFICATION_SUPPRESS,
            VoiceIntentKind.HELP,
            VoiceIntentKind.STATUS,
        }:
            # Handled by the voice service itself (speech/notification scope).
            return RouteResult(
                intent_id=intent.intent_id,
                kind=kind,
                status=RouteStatus.INFORMATIONAL,
                detail="handled inside the voice pipeline; no task authority involved",
            )
        return self._refused(intent, "this intent kind cannot perform computer actions")

    # -- canonical routes -------------------------------------------------------

    def _open_folder(self, intent: VoiceIntent) -> RouteResult:
        target = intent.parameters.get("target", "")
        if not target:
            return RouteResult(
                intent_id=intent.intent_id,
                kind=intent.kind,
                status=RouteStatus.CLARIFICATION_REQUIRED,
                detail="no folder named in the request",
            )
        port = self._ports.navigation
        if port is None:
            return RouteResult(
                intent_id=intent.intent_id,
                kind=intent.kind,
                status=RouteStatus.UNAVAILABLE,
                detail="registered-folder navigation is not available in this configuration",
                failure=VoiceFailure(
                    code=VoiceFailureCode.RUNTIME_UNAVAILABLE,
                    message="the permitted navigation workflow is not composed",
                    component="voice.routing",
                ),
            )
        return port.open_registered_folder(target)

    def _code_inspection(self, intent: VoiceIntent) -> RouteResult:
        subject = intent.parameters.get("subject", "")
        if not subject:
            return RouteResult(
                intent_id=intent.intent_id,
                kind=intent.kind,
                status=RouteStatus.CLARIFICATION_REQUIRED,
                detail="no project or file named for inspection",
            )
        port = self._ports.coding
        if port is None:
            return RouteResult(
                intent_id=intent.intent_id,
                kind=intent.kind,
                status=RouteStatus.UNAVAILABLE,
                detail="scoped coding inspection is not available in this configuration",
                failure=VoiceFailure(
                    code=VoiceFailureCode.RUNTIME_UNAVAILABLE,
                    message="the scoped coding-context workflow is not composed",
                    component="voice.routing",
                ),
            )
        return port.request_code_inspection(subject)

    def _task_cancellation(self, intent: VoiceIntent, *, pause: bool) -> RouteResult:
        port = self._ports.tasks
        if port is None:
            return RouteResult(
                intent_id=intent.intent_id,
                kind=intent.kind,
                status=RouteStatus.UNAVAILABLE,
                detail="the authoritative task lifecycle is not composed",
                failure=VoiceFailure(
                    code=VoiceFailureCode.RUNTIME_UNAVAILABLE,
                    message="task interruption requires the persistent task lifecycle",
                    component="voice.routing",
                ),
            )
        hint = intent.parameters.get("task_hint", intent.utterance)
        ack = port.pause_task(hint) if pause else port.stop_task(hint)
        status = RouteStatus.COMPLETED
        if ack.outcome in {
            CancellationOutcome.RECOVERY_REQUIRED,
            CancellationOutcome.UNVERIFIED_OUTCOME,
        }:
            status = RouteStatus.PROPOSED
        return RouteResult(
            intent_id=intent.intent_id,
            kind=intent.kind,
            status=status,
            detail=ack.detail or ack.outcome.value,
            task_id=ack.task_id,
            evidence=(ack.ack_id,),
        )

    def _resume(self, intent: VoiceIntent) -> RouteResult:
        port = self._ports.tasks
        if port is None:
            return RouteResult(
                intent_id=intent.intent_id,
                kind=intent.kind,
                status=RouteStatus.UNAVAILABLE,
                detail="the authoritative task lifecycle is not composed",
                failure=VoiceFailure(
                    code=VoiceFailureCode.RUNTIME_UNAVAILABLE,
                    message="task resumption requires the persistent task lifecycle",
                    component="voice.routing",
                ),
            )
        return port.resume_task(intent.parameters.get("task_hint", intent.utterance))

    def _refused(self, intent: VoiceIntent, detail: str) -> RouteResult:
        return RouteResult(
            intent_id=intent.intent_id,
            kind=intent.kind,
            status=RouteStatus.REFUSED,
            detail=detail,
            failure=VoiceFailure(
                code=VoiceFailureCode.UNAUTHORIZED_ACTION,
                message=detail,
                component="voice.routing",
            ),
        )


def speech_cancellation_ack(
    ack_id: str,
    requested_at: datetime,
    acknowledged_at: datetime,
    *,
    detail: str = "speech cancelled; task execution untouched",
) -> CancellationAck:
    """Speech cancellation is a CancellationAck in the SPEECH scope only.

    It is deliberately NOT a task cancellation (Work Package D3/D4).
    """
    return CancellationAck(
        ack_id=ack_id,
        scope=CancellationScope.SPEECH,
        outcome=CancellationOutcome.CANCELLATION_ACKNOWLEDGED,
        requested_at=requested_at,
        acknowledged_at=acknowledged_at,
        detail=detail,
    )


__all__ = [
    "CodingContextPort",
    "NavigationPort",
    "RouteResult",
    "RouteStatus",
    "TaskLifecyclePort",
    "VoiceActionGateway",
    "VoiceActionPorts",
    "speech_cancellation_ack",
]
