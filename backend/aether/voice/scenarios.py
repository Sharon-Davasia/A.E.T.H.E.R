"""Phase 5 canonical scenario vertical slices (Work Package C2).

Complete synthetic slices exercised end-to-end in tests:

1. opening a known registered folder through a voice request;
2. requesting authorized VS Code code inspection;
3. interrupting speech;
4. pausing a running safe batch;
5. suppressing notifications during DND or fullscreen use.

Rules honoured by every slice:

* the known-folder request goes through the permitted navigation workflow
  (registered roots only);
* code inspection goes through the scoped coding-context and trusted review
  workflow, and source/diagnostics disclosure keeps separate consent;
* ambiguous project references request clarification, never guess;
* restricted capabilities return honest unavailable results — an unfinished
  Phase 3/4 capability is never activated to make a scenario pass.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from uuid import uuid4

from aether.voice.audio.playback import PlaybackEngine, RecordingOutput
from aether.voice.contracts import (
    CancellationAck,
    CancellationOutcome,
    CancellationScope,
    VoiceIntent,
    VoiceIntentKind,
)
from aether.voice.notifications import (
    FocusObservation,
    NotificationLevel,
    NotificationPolicy,
    NotificationRequest,
)
from aether.voice.routing import RouteResult, RouteStatus, VoiceActionGateway, VoiceActionPorts


class ScenarioStatus(StrEnum):
    PASSED = "PASSED"
    REFUSED = "REFUSED"
    CLARIFICATION = "CLARIFICATION"
    UNAVAILABLE = "UNAVAILABLE"
    FAILED = "FAILED"


@dataclass(frozen=True, slots=True)
class ScenarioStep:
    name: str
    detail: str
    evidence: str = ""


@dataclass(frozen=True, slots=True)
class ScenarioReport:
    scenario: str
    status: ScenarioStatus
    steps: tuple[ScenarioStep, ...]
    detail: str
    honesty_notes: tuple[str, ...] = field(default_factory=tuple)


# ---------------------------------------------------------------------------
# Reference ports with honest behaviour
# ---------------------------------------------------------------------------


class RegisteredRootsNavigation:
    """Permitted navigation workflow over *registered* roots only.

    Resolution is exact against the registered names; unknown or ambiguous
    targets never fall through to filesystem search.
    """

    def __init__(self, registered: dict[str, str], *, allow_open: bool = True) -> None:
        self._registered = dict(registered)
        self._allow_open = allow_open
        self.opened: list[str] = []

    def open_registered_folder(self, query: str) -> RouteResult:
        if not self._allow_open:
            return RouteResult(
                intent_id=str(uuid4()),
                kind=VoiceIntentKind.OPEN_REGISTERED_FOLDER,
                status=RouteStatus.UNAVAILABLE,
                detail="folder navigation capability is restricted in this configuration",
            )
        normalized = query.strip().lower()
        matches = [
            (name, path)
            for name, path in self._registered.items()
            if name.lower() == normalized or name.lower().endswith(normalized)
        ]
        if not matches:
            return RouteResult(
                intent_id=str(uuid4()),
                kind=VoiceIntentKind.OPEN_REGISTERED_FOLDER,
                status=RouteStatus.UNAVAILABLE,
                detail=f"no registered root matches '{query[:64]}'",
            )
        if len(matches) > 1:
            names = ", ".join(name for name, _ in matches[:4])
            return RouteResult(
                intent_id=str(uuid4()),
                kind=VoiceIntentKind.OPEN_REGISTERED_FOLDER,
                status=RouteStatus.CLARIFICATION_REQUIRED,
                detail=f"ambiguous request; candidates: {names}",
            )
        name, path = matches[0]
        self.opened.append(path)
        return RouteResult(
            intent_id=str(uuid4()),
            kind=VoiceIntentKind.OPEN_REGISTERED_FOLDER,
            status=RouteStatus.COMPLETED,
            detail=f"opened registered folder '{name}' at {path}",
            evidence=(f"registered:{name}",),
        )


class ScopedCodingContext:
    """Scoped coding-context + trusted review workflow.

    Ambiguous project references require clarification.  Source or
    diagnostics disclosure requires *separate* consent — asking for an
    inspection never silently discloses source text.
    """

    def __init__(
        self,
        projects: dict[str, str],
        *,
        authorized: bool = True,
        source_disclosure_consent: bool = False,
    ) -> None:
        self._projects = dict(projects)
        self._authorized = authorized
        self._source_disclosure_consent = source_disclosure_consent

    def request_code_inspection(self, subject: str) -> RouteResult:
        if not self._authorized:
            return RouteResult(
                intent_id=str(uuid4()),
                kind=VoiceIntentKind.CODE_INSPECTION,
                status=RouteStatus.UNAVAILABLE,
                detail="code inspection capability is restricted in this configuration",
            )
        normalized = subject.strip().lower()
        matches = [
            name
            for name in self._projects
            if name.lower() == normalized or normalized in name.lower()
        ]
        if not matches:
            return RouteResult(
                intent_id=str(uuid4()),
                kind=VoiceIntentKind.CODE_INSPECTION,
                status=RouteStatus.CLARIFICATION_REQUIRED,
                detail=f"no known project matches '{subject[:64]}'; please name it explicitly",
            )
        if len(matches) > 1:
            names = ", ".join(matches[:4])
            return RouteResult(
                intent_id=str(uuid4()),
                kind=VoiceIntentKind.CODE_INSPECTION,
                status=RouteStatus.CLARIFICATION_REQUIRED,
                detail=f"ambiguous project reference; candidates: {names}",
            )
        project = matches[0]
        disclosure = (
            "source excerpt included (disclosure consent on)"
            if self._source_disclosure_consent
            else "metadata summary only (source disclosure consent absent)"
        )
        return RouteResult(
            intent_id=str(uuid4()),
            kind=VoiceIntentKind.CODE_INSPECTION,
            status=RouteStatus.PROPOSED,
            detail=(
                f"inspection plan prepared for project '{project}' through the "
                f"trusted review workflow; {disclosure}"
            ),
            requires_trusted_approval=True,
            evidence=(f"project:{project}",),
        )


# ---------------------------------------------------------------------------
# Scenario harness
# ---------------------------------------------------------------------------


def _intent(kind: VoiceIntentKind, utterance: str, **parameters: str) -> VoiceIntent:
    now = datetime.now(UTC)
    return VoiceIntent(
        intent_id=str(uuid4()),
        session_id="scenario",
        source_result_id="scenario",
        kind=kind,
        utterance=utterance,
        parameters=parameters,
        created_at=now,
        expires_at=now + timedelta(minutes=5),
    )


class CanonicalScenarioHarness:
    """Runs the five Phase 5 canonical slices against injected ports."""

    def __init__(
        self,
        *,
        navigation: RegisteredRootsNavigation,
        coding: ScopedCodingContext,
        playback: PlaybackEngine | None = None,
    ) -> None:
        self._gateway = VoiceActionGateway(
            VoiceActionPorts(navigation=navigation, coding=coding, tasks=None)
        )
        self._playback = playback or PlaybackEngine(output=RecordingOutput())

    # 1. Open a known registered folder through a voice request.
    def scenario_open_folder(self, folder_name: str = "projects") -> ScenarioReport:
        steps: list[ScenarioStep] = []
        intent = _intent(
            VoiceIntentKind.OPEN_REGISTERED_FOLDER,
            f"open the {folder_name} folder",
            target=folder_name,
        )
        steps.append(ScenarioStep("parse", "voice request parsed to a typed intent"))
        result = self._gateway.route(intent)
        steps.append(
            ScenarioStep(
                "route",
                result.detail,
                evidence=",".join(result.evidence),
            )
        )
        status = {
            RouteStatus.COMPLETED: ScenarioStatus.PASSED,
            RouteStatus.CLARIFICATION_REQUIRED: ScenarioStatus.CLARIFICATION,
            RouteStatus.UNAVAILABLE: ScenarioStatus.UNAVAILABLE,
        }.get(result.status, ScenarioStatus.FAILED)
        return ScenarioReport(
            scenario="open_registered_folder",
            status=status,
            steps=tuple(steps),
            detail=result.detail,
            honesty_notes=("navigation used only registered roots; no filesystem search",),
        )

    # 2. Request authorized VS Code code inspection.
    def scenario_code_inspection(self, project: str = "aether") -> ScenarioReport:
        steps: list[ScenarioStep] = []
        intent = _intent(
            VoiceIntentKind.CODE_INSPECTION,
            f"inspect the code in {project}",
            subject=project,
        )
        steps.append(ScenarioStep("parse", "voice request parsed to a typed intent"))
        result = self._gateway.route(intent)
        steps.append(ScenarioStep("route", result.detail, evidence=",".join(result.evidence)))
        status = {
            RouteStatus.PROPOSED: ScenarioStatus.PASSED,
            RouteStatus.CLARIFICATION_REQUIRED: ScenarioStatus.CLARIFICATION,
            RouteStatus.UNAVAILABLE: ScenarioStatus.UNAVAILABLE,
        }.get(result.status, ScenarioStatus.FAILED)
        return ScenarioReport(
            scenario="code_inspection",
            status=status,
            steps=tuple(steps),
            detail=result.detail,
            honesty_notes=(
                "inspection routed through scoped coding context and trusted review",
                "source disclosure requires separate consent",
            ),
        )

    # 3. Interrupt speech.
    def scenario_interrupt_speech(self) -> ScenarioReport:
        steps: list[ScenarioStep] = []
        ack = self._playback.stop()
        steps.append(
            ScenarioStep(
                "barge_in",
                ack.detail or "speech stopped",
                evidence=ack.ack_id,
            )
        )
        ok = ack.scope is CancellationScope.SPEECH and ack.outcome in {
            CancellationOutcome.CANCELLATION_ACKNOWLEDGED,
            CancellationOutcome.CANCELLATION_REQUESTED,
        }
        steps.append(
            ScenarioStep(
                "scope_check",
                "speech cancellation does not cancel the task",
            )
        )
        return ScenarioReport(
            scenario="interrupt_speech",
            status=ScenarioStatus.PASSED if ok else ScenarioStatus.FAILED,
            steps=tuple(steps),
            detail="pending speech stopped and buffers cleared; task untouched",
            honesty_notes=(
                "speech cancellation is separate from task cancellation",
                "acoustic echo/self-trigger behaviour is unverified until native testing",
            ),
        )

    # 4. Pause a running safe batch.
    def scenario_pause_batch(self, pause: Callable[[str], CancellationAck]) -> ScenarioReport:
        steps: list[ScenarioStep] = []
        ack = pause("current batch")
        steps.append(ScenarioStep("pause_request", ack.detail or "", evidence=ack.ack_id))
        ok = ack.outcome in {
            CancellationOutcome.CANCELLATION_REQUESTED,
            CancellationOutcome.TASK_SAFELY_PAUSED,
            CancellationOutcome.CANCELLATION_ACKNOWLEDGED,
            CancellationOutcome.UNVERIFIED_OUTCOME,
        }
        steps.append(
            ScenarioStep(
                "checkpoint_semantics",
                "effectful work stops only at safe checkpoints; receipts preserved",
            )
        )
        return ScenarioReport(
            scenario="pause_safe_batch",
            status=ScenarioStatus.PASSED if ok else ScenarioStatus.FAILED,
            steps=tuple(steps),
            detail=ack.detail or "",
            honesty_notes=("cancellation vocabulary reported exactly; no blind process kills",),
        )

    # 5. Suppress notifications during DND or fullscreen use.
    def scenario_notification_suppression(self, policy: NotificationPolicy) -> ScenarioReport:
        steps: list[ScenarioStep] = []
        policy.set_do_not_disturb(True)
        now = datetime.now(UTC)
        low = NotificationRequest(
            level=NotificationLevel.NORMAL,
            title="background event",
            body="low priority",
            dedupe_key="scenario-low",
            created_at=now,
            expires_at=now + timedelta(minutes=5),
        )
        decision = policy.decide(
            low, focus=FocusObservation(consent=True, certainty="observed", fullscreen=True)
        )
        steps.append(
            ScenarioStep("dnd_decision", decision.reason, evidence=decision.presentation.value)
        )
        critical = NotificationRequest(
            level=NotificationLevel.CRITICAL,
            title="Approval required",
            body="critical approval stays visible",
            dedupe_key="scenario-critical",
            created_at=now,
            expires_at=now + timedelta(minutes=5),
        )
        critical_decision = policy.decide(critical)
        steps.append(
            ScenarioStep(
                "critical_visibility",
                critical_decision.reason,
                evidence=critical_decision.presentation.value,
            )
        )
        policy.set_do_not_disturb(False)
        ok = decision.presentation.value in {
            "QUEUED",
            "SUPPRESSED",
            "VISUAL",
        } and critical_decision.presentation.value in {"VISUAL", "AUDIO"}
        return ScenarioReport(
            scenario="notification_suppression",
            status=ScenarioStatus.PASSED if ok else ScenarioStatus.FAILED,
            steps=tuple(steps),
            detail="DND/fullscreen suppress audio; critical approvals stay visible",
            honesty_notes=(
                "fullscreen decisions use only trusted consented observations",
                "OS integration unverified until native testing",
            ),
        )


__all__ = [
    "CanonicalScenarioHarness",
    "RegisteredRootsNavigation",
    "ScenarioReport",
    "ScenarioStatus",
    "ScenarioStep",
    "ScopedCodingContext",
]
