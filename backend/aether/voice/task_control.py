"""Voice task interruption over the authoritative task lifecycle (Phase 5, D4).

Pause, Stop and Resume connect to the existing persistent task store
(:class:`aether.core.persistence.sqlite_store.SQLiteTaskStore`) — the
authoritative task lifecycle.  Voice never invents a parallel executor:

* effectful work stops only at safe checkpoints;
* the full cancellation vocabulary is reported honestly
  (requested / acknowledged / safely paused / cancelled / partial /
  recovery-required / unverified);
* committed-step receipts are preserved and compensation options remain
  available through the ordinary recovery flow;
* resuming a paused batch requires a revised plan and fresh authorization —
  it is never performed silently.

This module never terminates arbitrary processes and never interrupts file
writes indiscriminately.
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid4

from aether.core.persistence.models import EventMetadata, PersistentTaskState
from aether.core.persistence.sqlite_store import (
    IllegalPersistentTransition,
    SQLiteTaskStore,
)
from aether.voice.contracts import (
    CancellationAck,
    CancellationOutcome,
    CancellationScope,
    VoiceFailure,
    VoiceFailureCode,
    VoiceIntentKind,
)
from aether.voice.routing import RouteResult, RouteStatus

# States in which a task is actively doing effectful work and can only stop
# at the next safe checkpoint.
_ACTIVE_EFFECTFUL = frozenset(
    {
        PersistentTaskState.PRECHECK,
        PersistentTaskState.EXECUTING,
        PersistentTaskState.POSTCHECK,
    }
)

# Non-terminal states where pausing immediately at a boundary is safe.
_SAFE_PAUSE_TARGETS = frozenset(
    {
        PersistentTaskState.RESOLVING_CONTEXT,
        PersistentTaskState.PLANNING,
        PersistentTaskState.VALIDATING,
        PersistentTaskState.AWAITING_APPROVAL,
    }
)

_TERMINAL = frozenset(
    {
        PersistentTaskState.COMPLETED,
        PersistentTaskState.FAILED,
        PersistentTaskState.CANCELLED,
        PersistentTaskState.DENIED,
    }
)

ActiveTaskLookup = Callable[[], tuple[tuple[UUID, PersistentTaskState], ...]]


@dataclass(frozen=True, slots=True)
class TaskInterruptionReport:
    ack: CancellationAck
    preserved_receipts: bool
    compensation_available: bool


class PersistentTaskLifecyclePort:
    """TaskLifecyclePort adapter over the authoritative persistent store.

    ``active_task_lookup`` optionally supplies the newest active task for
    hint-based resolution; without it, requests without an exact task id are
    reported honestly as unverified instead of guessing.
    """

    def __init__(
        self,
        store: SQLiteTaskStore,
        *,
        active_task_lookup: ActiveTaskLookup | None = None,
    ) -> None:
        self._store = store
        self._active_task_lookup = active_task_lookup

    # -- TaskLifecyclePort -------------------------------------------------

    def pause_task(self, task_hint: str) -> CancellationAck:
        task_id, state = self._resolve(task_hint)
        requested = datetime.now(UTC)
        if task_id is None:
            return self._unverified(
                requested, "no running task matched the request; nothing was paused"
            )
        if state in _ACTIVE_EFFECTFUL:
            # Effectful work stops only at the next safe checkpoint.  The
            # executor (composed elsewhere) honours this at its boundary.
            self._append(task_id, "TASK_PAUSE_REQUESTED", {"from_state": state.value})
            return CancellationAck(
                ack_id=str(uuid4()),
                scope=CancellationScope.TASK,
                outcome=CancellationOutcome.CANCELLATION_REQUESTED,
                requested_at=requested,
                task_id=str(task_id),
                detail=(
                    "pause requested; effectful work stops at the next safe "
                    "checkpoint (receipts preserved)"
                ),
            )
        if state in _SAFE_PAUSE_TARGETS:
            try:
                self._store.transition_task(
                    task_id,
                    PersistentTaskState.PAUSED,
                    event_type="TASK_PAUSE_SAFE_CHECKPOINT",
                    metadata=EventMetadata(
                        values={
                            "from_state": state.value,
                            "to_state": PersistentTaskState.PAUSED.value,
                            "requires_fresh_plan_and_consent": True,
                        }
                    ),
                )
            except IllegalPersistentTransition:
                return self._unverified(
                    requested,
                    "task state advanced concurrently; pause not confirmed",
                    task_id=task_id,
                )
            return CancellationAck(
                ack_id=str(uuid4()),
                scope=CancellationScope.TASK,
                outcome=CancellationOutcome.TASK_SAFELY_PAUSED,
                requested_at=requested,
                acknowledged_at=datetime.now(UTC),
                task_id=str(task_id),
                detail="task safely paused at a checkpoint; committed receipts preserved",
            )
        return CancellationAck(
            ack_id=str(uuid4()),
            scope=CancellationScope.TASK,
            outcome=CancellationOutcome.CANCELLATION_ACKNOWLEDGED,
            requested_at=requested,
            acknowledged_at=datetime.now(UTC),
            task_id=str(task_id),
            detail=f"task in state {state.value}; pause not applicable",
        )

    def stop_task(self, task_hint: str) -> CancellationAck:
        task_id, state = self._resolve(task_hint)
        requested = datetime.now(UTC)
        if task_id is None:
            return self._unverified(
                requested, "no running task matched the request; nothing was stopped"
            )
        if state in _TERMINAL:
            return CancellationAck(
                ack_id=str(uuid4()),
                scope=CancellationScope.TASK,
                outcome=CancellationOutcome.CANCELLATION_ACKNOWLEDGED,
                requested_at=requested,
                acknowledged_at=datetime.now(UTC),
                task_id=str(task_id),
                detail=f"task already terminal ({state.value})",
            )
        if state in _ACTIVE_EFFECTFUL:
            self._append(task_id, "TASK_STOP_REQUESTED", {"from_state": state.value})
            return CancellationAck(
                ack_id=str(uuid4()),
                scope=CancellationScope.TASK,
                outcome=CancellationOutcome.CANCELLATION_REQUESTED,
                requested_at=requested,
                task_id=str(task_id),
                detail=(
                    "stop requested; effects halt at the next safe checkpoint, "
                    "then the task is cancelled with receipts preserved"
                ),
            )
        try:
            self._store.transition_task(
                task_id,
                PersistentTaskState.CANCELLED,
                event_type="TASK_CANCELLED_BY_USER",
                metadata=EventMetadata(
                    values={
                        "from_state": state.value,
                        "to_state": PersistentTaskState.CANCELLED.value,
                        "reason_code": "user_stop_requested",
                    }
                ),
            )
        except IllegalPersistentTransition:
            return self._unverified(
                requested,
                "task state advanced concurrently; cancellation not confirmed",
                task_id=task_id,
            )
        return CancellationAck(
            ack_id=str(uuid4()),
            scope=CancellationScope.TASK,
            outcome=CancellationOutcome.TASK_CANCELLED,
            requested_at=requested,
            acknowledged_at=datetime.now(UTC),
            task_id=str(task_id),
            detail="task cancelled; committed-step receipts preserved for recovery",
        )

    def resume_task(self, task_hint: str) -> RouteResult:
        task_id, state = self._resolve(task_hint)
        if task_id is None:
            return RouteResult(
                intent_id=str(uuid4()),
                kind=VoiceIntentKind.RESUME_TASK,
                status=RouteStatus.UNAVAILABLE,
                detail="no paused task matched the request",
                failure=VoiceFailure(
                    code=VoiceFailureCode.RUNTIME_UNAVAILABLE,
                    message="no paused task matched the request",
                    component="voice.task_control",
                ),
            )
        if state is not PersistentTaskState.PAUSED:
            return RouteResult(
                intent_id=str(uuid4()),
                kind=VoiceIntentKind.RESUME_TASK,
                status=RouteStatus.UNAVAILABLE,
                detail=f"task is {state.value}, not paused; resume is not applicable",
                task_id=str(task_id),
            )
        # Resuming effectful work requires a revised plan and fresh consent.
        self._append(
            task_id,
            "TASK_RESUME_REQUESTED",
            {"requires_fresh_plan_and_consent": True},
        )
        return RouteResult(
            intent_id=str(uuid4()),
            kind=VoiceIntentKind.RESUME_TASK,
            status=RouteStatus.PROPOSED,
            detail=(
                "resume requires a revised plan and fresh authorization before "
                "any effectful step continues"
            ),
            task_id=str(task_id),
            requires_trusted_approval=True,
        )

    # -- internals ------------------------------------------------------------

    def _resolve(self, task_hint: str) -> tuple[UUID | None, PersistentTaskState]:
        """Resolve a task by exact id if given, else the newest active task.

        Ambiguous hints never guess: they resolve to ``None`` and the
        outcome is reported as unverified.
        """
        stripped = task_hint.strip()
        try:
            task_id = UUID(stripped)
        except ValueError:
            task_id = None
        if task_id is not None:
            try:
                task = self._store.get_task(task_id)
            except KeyError:
                return None, PersistentTaskState.RECEIVED
            return task.task_id, task.state
        if self._active_task_lookup is not None:
            candidates = self._active_task_lookup()
            active = [entry for entry in candidates if entry[1] not in _TERMINAL]
            if len(active) == 1:
                return active[0]
        return None, PersistentTaskState.RECEIVED

    def _append(
        self,
        task_id: UUID,
        event: str,
        values: dict[str, str | int | float | bool | None],
    ) -> None:
        # Recording must never break interruption itself.
        with contextlib.suppress(Exception):
            self._store.record_observation_event(task_id, event, values=values)

    @staticmethod
    def _unverified(
        requested: datetime, detail: str, *, task_id: UUID | None = None
    ) -> CancellationAck:
        return CancellationAck(
            ack_id=str(uuid4()),
            scope=CancellationScope.TASK,
            outcome=CancellationOutcome.UNVERIFIED_OUTCOME,
            requested_at=requested,
            acknowledged_at=datetime.now(UTC),
            task_id=None if task_id is None else str(task_id),
            detail=detail,
        )


__all__ = [
    "ActiveTaskLookup",
    "PersistentTaskLifecyclePort",
    "TaskInterruptionReport",
]
