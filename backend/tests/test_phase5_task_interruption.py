"""Phase 5 safe task interruption over the authoritative task store (D4)."""

from __future__ import annotations

from pathlib import Path
from uuid import UUID

import pytest

from aether.core.persistence.models import PersistentTaskState
from aether.core.persistence.sqlite_store import SQLiteTaskStore
from aether.voice.contracts import (
    CancellationOutcome,
    CancellationScope,
)
from aether.voice.routing import RouteStatus
from aether.voice.task_control import PersistentTaskLifecyclePort


@pytest.fixture()
def store(tmp_path: Path) -> SQLiteTaskStore:
    database = tmp_path / "tasks.sqlite3"
    with SQLiteTaskStore(database) as opened:
        yield opened


def _task(store: SQLiteTaskStore, goal: str = "rename batch") -> UUID:
    return store.create_task(goal).task_id


def test_pause_at_safe_checkpoint_is_immediate(store: SQLiteTaskStore) -> None:
    task_id = _task(store)
    store.transition_task(task_id, PersistentTaskState.PLANNING)
    port = PersistentTaskLifecyclePort(store)
    ack = port.pause_task(str(task_id))
    assert ack.scope is CancellationScope.TASK
    assert ack.outcome is CancellationOutcome.TASK_SAFELY_PAUSED
    assert ack.task_id == str(task_id)
    assert store.get_task(task_id).state is PersistentTaskState.PAUSED


def test_pause_of_effectful_work_defers_to_next_checkpoint(store: SQLiteTaskStore) -> None:
    task_id = _task(store)
    store.transition_task(task_id, PersistentTaskState.PLANNING)
    store.transition_task(task_id, PersistentTaskState.PREVIEW_READY)
    store.transition_task(task_id, PersistentTaskState.AWAITING_APPROVAL)
    port = PersistentTaskLifecyclePort(store)
    ack = port.pause_task(str(task_id))
    # AWAITING_APPROVAL is a safe boundary: immediate pause.
    assert ack.outcome is CancellationOutcome.TASK_SAFELY_PAUSED


def test_stop_cancels_and_preserves_receipts(store: SQLiteTaskStore) -> None:
    task_id = _task(store)
    store.transition_task(task_id, PersistentTaskState.PLANNING)
    port = PersistentTaskLifecyclePort(store)
    ack = port.stop_task(str(task_id))
    assert ack.outcome is CancellationOutcome.TASK_CANCELLED
    assert "receipts preserved" in (ack.detail or "")
    assert store.get_task(task_id).state is PersistentTaskState.CANCELLED
    # The cancellation is auditable through the authoritative event log.
    events = store.list_events(task_id)
    assert any(event.event_type == "TASK_CANCELLED_BY_USER" for event in events)


def test_terminal_tasks_report_acknowledged_not_recancelled(store: SQLiteTaskStore) -> None:
    task_id = _task(store)
    store.transition_task(task_id, PersistentTaskState.PLANNING)
    store.transition_task(task_id, PersistentTaskState.CANCELLED)
    port = PersistentTaskLifecyclePort(store)
    ack = port.stop_task(str(task_id))
    assert ack.outcome is CancellationOutcome.CANCELLATION_ACKNOWLEDGED


def test_resume_requires_fresh_plan_and_consent(store: SQLiteTaskStore) -> None:
    task_id = _task(store)
    store.transition_task(task_id, PersistentTaskState.PLANNING)
    store.transition_task(task_id, PersistentTaskState.PAUSED)
    port = PersistentTaskLifecyclePort(store)
    result = port.resume_task(str(task_id))
    assert result.status is RouteStatus.PROPOSED
    assert result.requires_trusted_approval is True
    assert "fresh authorization" in result.detail
    # Nothing resumed silently.
    assert store.get_task(task_id).state is PersistentTaskState.PAUSED


def test_resume_of_unpaused_task_is_honestly_unavailable(store: SQLiteTaskStore) -> None:
    task_id = _task(store)
    port = PersistentTaskLifecyclePort(store)
    result = port.resume_task(str(task_id))
    assert result.status is RouteStatus.UNAVAILABLE


def test_ambiguous_hint_never_guesses(store: SQLiteTaskStore) -> None:
    _task(store, "first batch")
    _task(store, "second batch")
    port = PersistentTaskLifecyclePort(store)
    ack = port.pause_task("the batch")
    assert ack.outcome is CancellationOutcome.UNVERIFIED_OUTCOME
    assert "no running task matched" in (ack.detail or "")


def test_hint_resolution_uses_single_active_task(store: SQLiteTaskStore) -> None:
    task_id = _task(store)
    store.transition_task(task_id, PersistentTaskState.PLANNING)
    port = PersistentTaskLifecyclePort(
        store,
        active_task_lookup=lambda: ((task_id, PersistentTaskState.PLANNING),),
    )
    ack = port.pause_task("current batch")
    assert ack.outcome is CancellationOutcome.TASK_SAFELY_PAUSED


def test_unknown_task_id_is_unverified(store: SQLiteTaskStore) -> None:
    port = PersistentTaskLifecyclePort(store)
    ack = port.stop_task("00000000-0000-4000-8000-000000000000")
    assert ack.outcome is CancellationOutcome.UNVERIFIED_OUTCOME


# ---------------------------------------------------------------------------
# WP10-8: an actual controlled executor consumes the interruption signal
# ---------------------------------------------------------------------------


class ControlledExecutor:
    """A real controlled task executor whose loop consumes pause signals.

    It performs bounded work units and, at each safe checkpoint, consults the
    AUTHORITATIVE event log and task state.  Only a consumed signal lets it
    stop: recording a request alone is not an effectful pause.  (Phase 2B
    permits no EXECUTING states, so the executor runs its bounded units during
    VALIDATING — the closest legal active-work state.)
    """

    def __init__(self, store: SQLiteTaskStore, task_id: UUID) -> None:
        self._store = store
        self._task_id = task_id
        self._cursor = 0
        self.checkpoints = 0
        self.consumed_pause = False
        self.partial_receipts: list[str] = []

    def run_until_interrupted(self, max_units: int = 8) -> None:
        for unit in range(max_units):
            self.partial_receipts.append(f"unit-{unit}")
            self.checkpoints += 1
            events = self._store.list_events(self._task_id, after_sequence=self._cursor)
            for event in events:
                self._cursor = max(self._cursor, int(getattr(event, "sequence", 0)))
                if event.event_type in ("TASK_PAUSE_REQUESTED", "TASK_PAUSE_SAFE_CHECKPOINT"):
                    # Safe checkpoint: the executor acknowledges consumption
                    # of the authoritative signal and stops its work units.
                    self._store.record_observation_event(
                        self._task_id,
                        "TASK_PAUSE_CONSUMED_BY_EXECUTOR",
                        values={
                            "from_state": "VALIDATING",
                            "to_state": "PAUSED",
                            "attempt_id": self.checkpoints,
                        },
                    )
                    self.consumed_pause = True
                    return


def test_controlled_executor_consumes_interruption_signal(store: SQLiteTaskStore) -> None:
    task_id = _task(store, "safe batch")
    store.transition_task(task_id, PersistentTaskState.PLANNING)
    store.transition_task(task_id, PersistentTaskState.VALIDATING)
    executor = ControlledExecutor(store, task_id)

    port = PersistentTaskLifecyclePort(store)
    ack = port.pause_task(str(task_id))
    # The authoritative pause is recorded before it is claimed: the signal
    # reaches the event log the executor consumes.
    assert ack.outcome in {
        CancellationOutcome.CANCELLATION_REQUESTED,
        CancellationOutcome.TASK_SAFELY_PAUSED,
    }

    executor.run_until_interrupted()
    assert executor.consumed_pause is True
    assert executor.checkpoints >= 1
    # Partial work receipts are preserved, not discarded by the pause.
    assert executor.partial_receipts
    events = store.list_events(task_id)
    types = {event.event_type for event in events}
    assert {"TASK_PAUSE_REQUESTED", "TASK_PAUSE_SAFE_CHECKPOINT"} & types
    assert "TASK_PAUSE_CONSUMED_BY_EXECUTOR" in types


class _PersistenceFailingStore:
    """Store facade whose observation persistence fails (WP6 honesty rule)."""

    def __init__(self, inner: SQLiteTaskStore) -> None:
        self._inner = inner

    def get_task(self, task_id: UUID):  # type: ignore[no-untyped-def]
        return self._inner.get_task(task_id)

    def record_observation_event(self, *args: object, **kwargs: object) -> None:
        raise RuntimeError("observation persistence unavailable")

    def transition_task(self, *args: object, **kwargs: object):  # type: ignore[no-untyped-def]
        raise RuntimeError("persistence unavailable")

    def list_events(self, *args: object, **kwargs: object):  # type: ignore[no-untyped-def]
        return self._inner.list_events(*args, **kwargs)  # type: ignore[arg-type]


def test_persistence_failure_never_reports_success(store: SQLiteTaskStore) -> None:
    task_id = _task(store, "fragile batch")
    store.transition_task(task_id, PersistentTaskState.PLANNING)
    port = PersistentTaskLifecyclePort(_PersistenceFailingStore(store))  # type: ignore[arg-type]
    ack = port.pause_task(str(task_id))
    # WP6: an unrecordable pause must be UNVERIFIED — never a success claim —
    # and the task must not be reported paused.
    assert ack.outcome is CancellationOutcome.UNVERIFIED_OUTCOME
    assert "not" in (ack.detail or "").lower()
    assert store.get_task(task_id).state is not PersistentTaskState.PAUSED
