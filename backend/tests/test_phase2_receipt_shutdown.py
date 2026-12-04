"""Receipt-store shutdown must not tear down a live transaction.

WP03 Checkpoint 13, part B(iii).

Checkpoint 12 serialized ``ReceiptStore``'s shared SQLite connection with a
re-entrant lock, because two threads interleaving ``BEGIN IMMEDIATE`` on one
connection produced a lost spend. Shutdown was left unlocked:

    def close(self) -> None:
        self._connection.close()

Closing a connection while another thread is inside a transaction raises
``ProgrammingError: Cannot operate on a closed database`` and rolls the write
back - exactly the lost-verified-receipt failure the lock was added to
prevent, just arriving through the shutdown path instead of concurrency.

These tests pin the corrected contract:

* ``close()`` acquires the same lock, so it waits for in-flight work;
* every public operation refuses after shutdown with a diagnosable
  ``receipt_store_closed`` error rather than a raw sqlite3 error;
* ``close()`` is idempotent;
* deterministic concurrent writers still all land (the CP12 regression is
  preserved, not replaced).
"""

from __future__ import annotations

import threading
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest

from aether.core.edits.receipts import ActionReceiptRecord, ReceiptError, ReceiptStore


def _receipt(task_id: str, *, label: str = "one") -> ActionReceiptRecord:
    now = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
    return ActionReceiptRecord(
        receipt_id=uuid4(),
        task_id=task_id,
        step_id=str(uuid4()),
        approval_id=str(uuid4()),
        capability_id="fs.apply_approved_edit",
        resource_id=f"file:{label}",
        attempted_path="sample.txt",
        pre_sha256="a" * 64,
        post_sha256="b" * 64,
        snapshot_id=str(uuid4()),
        status="SUCCEEDED",
        recovery_class="REVERSIBLE",
        warnings=(),
        detail={"label": label},
        created_at=now,
        verified_at=now,
    )


def test_close_waits_for_an_inflight_transaction(tmp_path: Path) -> None:
    """Shutdown must not close the connection mid-write."""

    store = ReceiptStore(tmp_path / "receipts.sqlite3")
    inside = threading.Event()
    release = threading.Event()
    outcome: dict[str, object] = {}

    original = store._record_locked

    def slow_record(receipt):
        # Hold the lock's critical section open, like a slow verified write.
        inside.set()
        release.wait(10)
        return original(receipt)

    store._record_locked = slow_record  # type: ignore[method-assign]

    def writer() -> None:
        try:
            store.record(_receipt("task-slow"))
            outcome["written"] = True
        except BaseException as exc:  # recorded for the assertion
            outcome["error"] = f"{type(exc).__name__}: {exc}"

    thread = threading.Thread(target=writer)
    thread.start()
    assert inside.wait(5), "the writer never entered its transaction"

    # Shutdown is requested while the write is in flight.
    closer = threading.Thread(target=store.close)
    closer.start()
    # Give close() a fair chance to (incorrectly) barge in.
    closer.join(0.2)
    assert closer.is_alive(), "close() did not wait for the in-flight transaction"

    release.set()
    thread.join(10)
    closer.join(10)
    assert not thread.is_alive()
    assert not closer.is_alive()

    assert outcome.get("error") is None, outcome
    assert outcome.get("written") is True, outcome

    # The verified receipt survived the shutdown.
    reopened = ReceiptStore(tmp_path / "receipts.sqlite3")
    try:
        assert len(reopened.for_task("task-slow")) == 1
    finally:
        reopened.close()


def test_operations_refuse_after_shutdown(tmp_path: Path) -> None:
    store = ReceiptStore(tmp_path / "receipts.sqlite3")
    record = _receipt("task-closed")
    store.record(record)
    store.close()

    with pytest.raises(ReceiptError) as raised:
        store.record(_receipt("task-closed", label="late"))
    assert raised.value.reason_code == "receipt_store_closed"

    with pytest.raises(ReceiptError) as fetched:
        store.get(record.receipt_id)
    assert fetched.value.reason_code == "receipt_store_closed"

    with pytest.raises(ReceiptError):
        store.for_task("task-closed")
    with pytest.raises(ReceiptError):
        store.unresolved()


def test_close_is_idempotent(tmp_path: Path) -> None:
    store = ReceiptStore(tmp_path / "receipts.sqlite3")
    store.close()
    store.close()
    with pytest.raises(ReceiptError):
        store.for_task("anything")


def test_concurrent_writers_all_land(tmp_path: Path) -> None:
    """Preserve the Checkpoint 12 guarantee alongside the shutdown fix."""

    store = ReceiptStore(tmp_path / "receipts.sqlite3")
    threads: list[threading.Thread] = []
    statuses: list[str] = []
    lock = threading.Lock()

    def writer(index: int) -> None:
        try:
            store.record(_receipt("task-concurrent", label=f"w{index}"))
            with lock:
                statuses.append("ok")
        except BaseException as exc:
            with lock:
                statuses.append(f"{type(exc).__name__}: {exc}")

    for index in range(8):
        threads.append(threading.Thread(target=writer, args=(index,)))
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)

    try:
        assert statuses == ["ok"] * 8, statuses
        assert len(store.for_task("task-concurrent")) == 8
    finally:
        store.close()
