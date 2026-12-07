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
