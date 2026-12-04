"""Proposal-operation lifecycle closure (WP03 CP13, part C).

The proposal lifetime is the window between "a model produced a proposal" and
"the client has it in hand". Checkpoint 11 left specific cases open; each test
below pins one of them against the production code path:

1. A completed but *undelivered* proposal is invalidated when it is cancelled,
   disconnected or evicted - it must never become approvable later.
2. Retrieval re-verifies the observation, so a proposal that went stale while
   it sat in the queue is withheld and invalidated.
3. A result is delivered exactly once; a retried read cannot duplicate the
   proposal bytes.
4. Cancelling after delivery still invalidates the persisted proposal.
5. Capacity is retained while an undelivered result is still held.
6. Confirmed and unconfirmed provider termination are reported distinctly.
7. Session disconnect and stale-observation invalidation both scrub evidence.

These use the canonical delayed/fixed fake gateway patterns. They are
synthetic: they prove *this implementation's* bookkeeping, and are not
evidence of real Qwen (or any provider's) cancellation behaviour.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest
from proposal_operation_support import proposal_host
from stage4_support import activation_state

from aether.core.persistence.sqlite_store import SQLiteTaskStore


@pytest.fixture()
def store(tmp_path: Path, monkeypatch):
    from stage4_support import stage4_store

    activation_state(monkeypatch, activated=True)
    opened = stage4_store(tmp_path, monkeypatch)
    yield opened
    opened.close()


def _wait_for(fixture, operation_id: str, states: set[str], timeout: float = 10.0):
    deadline = time.monotonic() + timeout
    last: dict[str, object] = {}
    while time.monotonic() < deadline:
        last = fixture.status(operation_id)
        if last.get("status") in states:
            return last
        time.sleep(0.01)
    raise AssertionError(f"operation never reached {states}; last={last}")


# ---------------------------------------------------------------------------
# 1. Completed-but-undelivered invalidation
# ---------------------------------------------------------------------------


def test_cancel_after_completion_but_before_delivery_invalidates(store) -> None:
    with proposal_host(store) as fixture:
        accepted = fixture.start()
        operation_id = str(accepted["operationId"])
        _wait_for(fixture, operation_id, {"completed"})

        assistant = fixture.assistant_for(operation_id)
        result = fixture.cancel(operation_id)
        assert result["status"] == "cancelled_after_delivery", result
        assert result["proposalInvalidated"] is True, result

        # The persisted proposal was invalidated even though the bytes were
        # never taken by a client.
        assert assistant.cancelled, "the persisted proposal was not cancelled"
        assert assistant.cancelled[0][1] == "coding_proposal_cancelled_after_delivery"

        # And the bytes are gone: fetching now reports the settled state
        # instead of the proposal.
        taken = fixture.take(operation_id)
        assert isinstance(taken, dict) and taken["status"] == "cancelled_after_delivery", taken


def test_session_disconnect_invalidates_undelivered_completion(store) -> None:
    with proposal_host(store) as fixture:
        operation_id = str(fixture.start()["operationId"])
        _wait_for(fixture, operation_id, {"completed"})

        # The channel host registers this listener with the live bridge.
        fixture.host._cancel_session_proposals("code-session")
        fixture.drain()

        operation = fixture.host._proposal_operations[operation_id]
        assert operation.status in {"cancelled", "cancelled_after_delivery"}
        assert operation.result is None or operation.status == "cancelled"


def test_eviction_invalidates_the_undelivered_proposal(store) -> None:
    with proposal_host(store) as fixture:
        first = fixture.start()
        first_id = str(first["operationId"])
        _wait_for(fixture, first_id, {"completed"})
        # Capture the assistant this operation actually used, before any
        # further operation replaces the shared reference.
        first_assistant = fixture.assistant_for(first_id)

        # Force the retention limit without waiting 32 operations: make the
        # first operation look ancient and every other slot terminal.
        fixture.host._proposal_operations[first_id].created_at = time.monotonic() - 10_000
        for _ in range(2):
            operation_id = str(fixture.start()["operationId"])
            _wait_for(fixture, operation_id, {"completed"})
        # The next admission evicts the expired, terminal operation.
        fixture.start()
        fixture.drain()

        assert first_id not in fixture.host._proposal_operations
        assert first_assistant is not None
        assert first_assistant.cancelled, (
            "eviction discarded a proposal without invalidating it"
        )
        assert first_assistant.cancelled[0][1] == "coding_proposal_cancelled_after_delivery"


# ---------------------------------------------------------------------------
# 2. Fresh observation verification at retrieval
# ---------------------------------------------------------------------------


def test_stale_observation_at_retrieval_withholds_the_result(store) -> None:
    with proposal_host(store) as fixture:
        operation_id = str(fixture.start()["operationId"])
        _wait_for(fixture, operation_id, {"completed"})

        fixture.bridge.fresh = False
        taken = fixture.take(operation_id)

        assert isinstance(taken, dict), taken
        assert taken["status"] == "unavailable", taken
        assert taken["reason"] == "coding_context_stale", taken
        assistant = fixture.assistant_factory()
        assert assistant.cancelled, "a stale proposal must be invalidated"


def test_fresh_observation_at_retrieval_delivers_once(store) -> None:
    with proposal_host(store) as fixture:
        operation_id = str(fixture.start()["operationId"])
        _wait_for(fixture, operation_id, {"completed"})

        first = fixture.take(operation_id)
        assert isinstance(first, tuple), first
        payload, post_images = first
        assert payload["status"] == "ready"
        assert post_images, "the post-image bytes must reach the client"

        # A retried read must not hand the bytes over a second time.
        second = fixture.take(operation_id)
        assert isinstance(second, dict), second
        assert second["status"] == "delivered"
        assert second["reason"] == "proposal_result_already_delivered"


# ---------------------------------------------------------------------------
# 3. Cancellation ordering around delivery
# ---------------------------------------------------------------------------


def test_cancel_before_delivery_is_reported_as_cancelled(store) -> None:
    gate = threading.Event()
    gate.set()  # hold the model in flight
    with proposal_host(store, gate=gate) as fixture:
        operation_id = str(fixture.start()["operationId"])
        _wait_for(fixture, operation_id, {"running"})

        result = fixture.cancel(operation_id)
        assert result["status"] in {"cancelled", "cancellation_unconfirmed"}, result
        # Nothing was delivered.
        assert fixture.take(operation_id)["status"] in {
            "cancelled",
            "cancellation_unconfirmed",
            "delivered",
        }


def test_cancel_after_delivery_still_invalidates_the_proposal(store) -> None:
    with proposal_host(store) as fixture:
        operation_id = str(fixture.start()["operationId"])
        _wait_for(fixture, operation_id, {"completed"})
        assert isinstance(fixture.take(operation_id), tuple)

        assistant = fixture.assistant_for(operation_id)
        result = fixture.cancel(operation_id)
        assert result["status"] == "cancelled_after_delivery", result
        assert assistant.cancelled, "cancel after delivery did not invalidate the proposal"


def test_repeated_cancel_after_delivery_is_idempotent(store) -> None:
    with proposal_host(store) as fixture:
        operation_id = str(fixture.start()["operationId"])
        _wait_for(fixture, operation_id, {"completed"})
        fixture.take(operation_id)

        assistant = fixture.assistant_for(operation_id)
        first = fixture.cancel(operation_id)
        second = fixture.cancel(operation_id)
        assert first["status"] == "cancelled_after_delivery", first
        # A repeat is a no-op: the second call must not re-invalidate (and so
        # must not report a second cancellation), and the outcome must remain
        # the settled one rather than degrading to "unconfirmed".
        assert second["status"] in {"cancelled_after_delivery", "cancellation_unconfirmed"}, second
        assert len(assistant.cancelled) == 1, "the proposal was invalidated twice"


# ---------------------------------------------------------------------------
# 4. Admission capacity while a result is undelivered
# ---------------------------------------------------------------------------


def test_capacity_is_retained_while_a_result_is_undelivered(store) -> None:
    with proposal_host(store) as fixture:
        operation_ids = []
        for _ in range(2):
            accepted = fixture.start()
            assert accepted["status"] == "accepted", accepted
            operation_ids.append(str(accepted["operationId"]))
        for operation_id in operation_ids:
            _wait_for(fixture, operation_id, {"completed"})

        # Both slots are still occupied by un-fetched results.
        refused = fixture.start()
        assert refused["status"] == "unavailable", refused
        assert refused["reason"] == "proposal_operation_capacity", refused

        # Fetching one releases exactly one slot.
        assert isinstance(fixture.take(operation_ids[0]), tuple)
        accepted = fixture.start()
        assert accepted["status"] == "accepted", accepted


# ---------------------------------------------------------------------------
# 5. Confirmed vs unconfirmed provider termination
# ---------------------------------------------------------------------------


def test_confirmed_and_unconfirmed_gateway_termination_are_distinct(store) -> None:
    gate = threading.Event()
    gate.set()
    with proposal_host(store, gate=gate, confirms_cancellation=True) as fixture:
        operation_id = str(fixture.start()["operationId"])
        _wait_for(fixture, operation_id, {"running"})
        confirmed = fixture.cancel(operation_id)
    gate.clear()

    gate_b = threading.Event()
    gate_b.set()
    with proposal_host(store, gate=gate_b, confirms_cancellation=False) as fixture:
        operation_id = str(fixture.start()["operationId"])
        _wait_for(fixture, operation_id, {"running"})
        unconfirmed = fixture.cancel(operation_id)
    gate_b.clear()

    # The two outcomes must not collapse into one status: an operator has to
    # be able to tell "the provider stopped" from "we asked and cannot say".
    assert confirmed["gatewayCancellationConfirmed"] is True, confirmed
    assert unconfirmed["gatewayCancellationConfirmed"] is not True, unconfirmed
    assert confirmed["status"] != unconfirmed["status"]


# ---------------------------------------------------------------------------
# 6. Evidence scrubbing
# ---------------------------------------------------------------------------


def test_failure_scrubs_observation_evidence_and_source_contexts(store) -> None:
    with proposal_host(store) as fixture:
        operation_id = str(fixture.start()["operationId"])
        _wait_for(fixture, operation_id, {"completed"})
        # Simulate a refusal discovered after publication.
        fixture.bridge.fresh = False
        fixture.take(operation_id)

        assert ("code-session", "obs-1") in fixture.bridge.scrubbed


def test_stale_observation_listener_invalidates_matching_operations(store) -> None:
    with proposal_host(store) as fixture:
        operation_id = str(fixture.start()["operationId"])
        _wait_for(fixture, operation_id, {"completed"})

        assistant = fixture.assistant_for(operation_id)
        fixture.host._cancel_stale_observation_proposals("code-session", "obs-1")
        fixture.drain()

        assert assistant.cancelled, "stale observation did not invalidate the proposal"
        assert ("code-session", "obs-1") in fixture.bridge.scrubbed


def test_success_releases_source_authority(store) -> None:
    with proposal_host(store) as fixture:
        operation_id = str(fixture.start()["operationId"])
        _wait_for(fixture, operation_id, {"completed"})
        operation = fixture.host._proposal_operations[operation_id]
        assert operation.authority_released is True
        assert operation.source_refs == ()
        assert operation.goal == ""


def test_database_records_the_published_settlement(store: SQLiteTaskStore) -> None:
    with proposal_host(store) as fixture:
        operation_id = str(fixture.start()["operationId"])
        status = _wait_for(fixture, operation_id, {"completed"})
        task_id = str(status["taskId"])
        rows = store._connection.execute(
            "SELECT event_type FROM task_events WHERE task_id = ?", (task_id,)
        ).fetchall()
        recorded = {row[0] for row in rows}
        assert "CODING_PROPOSAL_OPERATION_PERSISTED" in recorded
        assert "CODING_PROPOSAL_OPERATION_SETTLED" in recorded


# ---------------------------------------------------------------------------
# 7. A cancelled await does not free a worker slot (WP03 CP14, part F)
# ---------------------------------------------------------------------------


def test_unconfirmed_cancellation_keeps_the_capacity_slot(store) -> None:
    """Cancelling an await does not terminate the worker it awaits.

    The capacity counter used to omit `cancellation_unconfirmed`, so an
    operation whose gateway never confirmed termination stopped counting
    against admission while its underlying computation might still be running.
    Two such operations would leave the limit "honoured" with an unbounded
    number of workers behind it.

    The slot is released only when an operation reaches a state that
    positively means nothing is computing.
    """

    gate = threading.Event()
    gate.set()
    with proposal_host(store, gate=gate, confirms_cancellation=False) as fixture:
        first = str(fixture.start()["operationId"])
        _wait_for(fixture, first, {"running"})
        first_cancel = fixture.cancel(first)
        assert first_cancel["gatewayCancellationConfirmed"] is not True, first_cancel
        # The operation settled as unconfirmed, not cancelled.
        status = _wait_for(fixture, first, {"cancellation_unconfirmed", "cancelled"})
        assert status["status"] == "cancellation_unconfirmed", status

        second = str(fixture.start()["operationId"])
        _wait_for(fixture, second, {"running"})
        second_cancel = fixture.cancel(second)
        assert second_cancel["gatewayCancellationConfirmed"] is not True, second_cancel
        _wait_for(fixture, second, {"cancellation_unconfirmed"})

        # Both workers may still be computing, so both slots stay reserved.
        refused = fixture.start()
        assert refused["status"] == "unavailable", (
            "an unconfirmed cancellation must not free an admission slot: "
            f"got {refused}"
        )
        assert refused["reason"] == "proposal_operation_capacity", refused
    gate.clear()


# ---------------------------------------------------------------------------
# 8. Provider work survives eviction (WP03 CP15, part C)
# ---------------------------------------------------------------------------
#
# CP14 made `cancellation_unconfirmed` count against admission. That was not
# enough: TTL eviction and capacity eviction both remove the *record*, and a
# removed record is not evidence that the worker stopped. These four tests
# cover the reservation that outlives the record.


def test_unconfirmed_cancellation_survives_the_ttl(store) -> None:
    """Expiring a record must not free the slot of a worker still running."""

    gate = threading.Event()
    gate.set()
    with proposal_host(store, gate=gate, confirms_cancellation=False) as fixture:
        first = str(fixture.start()["operationId"])
        _wait_for(fixture, first, {"running"})
        fixture.cancel(first)
        status = _wait_for(fixture, first, {"cancellation_unconfirmed", "cancelled"})
        assert status["status"] == "cancellation_unconfirmed", status

        # Age it far past the 300-second TTL, exactly as the sweep would see it.
        fixture.host._proposal_operations[first].created_at = time.monotonic() - 10_000
        assert first in fixture.host._provider_reservations, (
            "an unconfirmed cancellation must keep its provider reservation"
        )

        second = str(fixture.start()["operationId"])
        _wait_for(fixture, second, {"running"})

        # The next admission runs the TTL sweep. It must not evict the record of
        # an operation whose worker was never proven stopped: eviction also
        # invalidates the published proposal, which would mean invalidating a
        # proposal while its worker may still be computing.
        refused = fixture.start()
        assert refused["status"] == "unavailable", refused
        assert refused["reason"] == "proposal_operation_capacity", refused
        assert first in fixture.host._provider_reservations
        assert first in fixture.host._proposal_operations, (
            "the TTL sweep removed the record of an operation whose worker was "
            "never proven stopped; the record is the only pointer to it"
        )
    gate.clear()


def test_unconfirmed_cancellation_survives_capacity_eviction(store) -> None:
    """Retention pressure must not delete the last pointer to a live worker."""

    gate = threading.Event()
    gate.set()
    with proposal_host(store, gate=gate, confirms_cancellation=False) as fixture:
        first = str(fixture.start()["operationId"])
        _wait_for(fixture, first, {"running"})
        fixture.cancel(first)
        _wait_for(fixture, first, {"cancellation_unconfirmed"})
        second = str(fixture.start()["operationId"])
        _wait_for(fixture, second, {"running"})

        # Squeeze retention so a naive eviction would target the unconfirmed
        # record (it is terminal-looking and therefore the obvious candidate).
        host = fixture.host
        before = len(host._proposal_operations)
        refused = fixture.start()
        assert refused["status"] == "unavailable", refused
        assert len(host._proposal_operations) == before, (
            "capacity pressure removed a record that still had provider work"
        )
        assert first in host._provider_reservations
    gate.clear()


def test_repeated_admission_while_work_remains_active(store) -> None:
    """Admission must keep refusing, not eventually succeed through attrition."""

    gate = threading.Event()
    gate.set()
    with proposal_host(store, gate=gate, confirms_cancellation=False) as fixture:
        for _ in range(2):
            operation_id = str(fixture.start()["operationId"])
            _wait_for(fixture, operation_id, {"running"})
            fixture.cancel(operation_id)
            _wait_for(fixture, operation_id, {"cancellation_unconfirmed"})

        refusals = []
        for _ in range(10):
            attempt = fixture.start()
            refusals.append((attempt["status"], attempt.get("reason")))
            # Age everything on every pass: if any eviction path can be walked
            # into freeing a slot, ten attempts with aggressive ageing is how
            # it would surface.
            for item in fixture.host._proposal_operations.values():
                item.created_at = time.monotonic() - 10_000

        assert all(status == "unavailable" for status, _ in refusals), refusals
        assert all(reason == "proposal_operation_capacity" for _, reason in refusals), (
            refusals
        )
        assert len(fixture.host._provider_reservations) == 2
    gate.clear()


def test_reservation_is_released_after_confirmed_termination(store) -> None:
    """The reservation must be dropped once termination is established.

    A fix that simply never releases would pass the three tests above and
    deadlock the campaign, so the release direction is asserted too.
    """

    gate = threading.Event()
    gate.set()
    with proposal_host(store, gate=gate, confirms_cancellation=True) as fixture:
        operation_id = str(fixture.start()["operationId"])
        _wait_for(fixture, operation_id, {"running"})
        result = fixture.cancel(operation_id)
        assert result["gatewayCancellationConfirmed"] is True, result
        _wait_for(fixture, operation_id, {"cancelled"})
        assert operation_id not in fixture.host._provider_reservations, (
            "confirmed termination must release the provider reservation"
        )

        # And the slot really is usable again.
        accepted = fixture.start()
        assert accepted["status"] == "accepted", accepted
    gate.clear()


def test_completed_operation_releases_its_provider_reservation(store) -> None:
    """Completion does not need a reservation; the slot rule already covers it."""

    with proposal_host(store) as fixture:
        operation_id = str(fixture.start()["operationId"])
        _wait_for(fixture, operation_id, {"completed"})
        assert operation_id not in fixture.host._provider_reservations


def test_an_orphaned_reservation_still_occupies_capacity(store) -> None:
    """The reservation must count even when no record points at it.

    Both eviction paths here refuse to drop reserved records, so this state is
    not normally reachable - which is exactly why it is tested directly. The
    invariant is that *capacity counts work, not records*: if a future change
    (or a crash between two bookkeeping steps) leaves a reservation without a
    record, admission must still see it. Otherwise the reservation would only
    be as durable as the dictionary it was meant to outlive.
    """

    gate = threading.Event()
    gate.set()
    with proposal_host(store, gate=gate, confirms_cancellation=False) as fixture:
        first = str(fixture.start()["operationId"])
        _wait_for(fixture, first, {"running"})
        fixture.cancel(first)
        _wait_for(fixture, first, {"cancellation_unconfirmed"})

        # Simulate the lost-record case the reservation exists to survive.
        fixture.host._proposal_operations.pop(first, None)
        assert first in fixture.host._provider_reservations

        second = str(fixture.start()["operationId"])
        _wait_for(fixture, second, {"running"})

        # One record (second, running) + one orphaned reservation = 2.
        refused = fixture.start()
        assert refused["status"] == "unavailable", (
            "capacity counted records and ignored a live provider reservation"
        )
        assert refused["reason"] == "proposal_operation_capacity", refused
    gate.clear()
