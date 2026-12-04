"""WP03 CP14 part F(ii): a cancelled await does not free a worker slot.

`asyncio.to_thread` runs on a real thread, and `RepositoryInspector` spawns a
Git subprocess from it. `async with semaphore:` releases on the way out of the
block, including on cancellation - so a cancelled inspection used to release
the one slot while the thread and its subprocess were still running. The limit
would then be honoured on paper with unbounded work behind it.

The slot is now acquired explicitly and released by a done-callback on the
inspection future, so cancellation of the *waiter* cannot release it.
"""

from __future__ import annotations

import asyncio
import threading
from typing import Any

import pytest


def test_slot_is_released_by_the_worker_not_by_the_await() -> None:
    """Cancelling the await must not release the semaphore."""

    async def scenario() -> tuple[int, int]:
        slots = asyncio.Semaphore(1)
        in_flight: set[asyncio.Future[Any]] = set()
        started = threading.Event()
        finish = threading.Event()

        def slow_inspection() -> int:
            started.set()
            # The thread keeps working after its awaiter is cancelled.
            finish.wait(timeout=5.0)
            return 1

        await slots.acquire()
        inspection = asyncio.ensure_future(asyncio.to_thread(slow_inspection))
        in_flight.add(inspection)

        def _release(task: asyncio.Future[Any]) -> None:
            in_flight.discard(task)
            slots.release()

        inspection.add_done_callback(_release)

        waiter = asyncio.ensure_future(asyncio.shield(inspection))
        # Give the loop control so the task can actually submit to the
        # executor; blocking it with started.wait() would deadlock here.
        for _ in range(200):
            if started.is_set():
                break
            await asyncio.sleep(0.01)
        assert started.is_set(), "the worker never started"
        waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter

        # The waiter is gone but the worker is still running: the slot must
        # still be taken.
        held_while_running = slots.locked()
        finish.set()
        await asyncio.wait_for(inspection, timeout=5.0)
        # Only after the worker actually finished is the slot free.
        await asyncio.wait_for(slots.acquire(), timeout=5.0)
        return int(held_while_running), len(in_flight)

    held, remaining = asyncio.run(scenario())
    assert held == 1, (
        "the semaphore was released by the cancelled await while the worker "
        "was still running"
    )
    assert remaining == 0, "the in-flight set must be cleaned up by the callback"


def test_release_happens_exactly_once() -> None:
    """A double release would silently widen the limit to two workers."""

    async def scenario() -> int:
        slots = asyncio.Semaphore(1)
        await slots.acquire()
        task = asyncio.ensure_future(asyncio.to_thread(lambda: None))
        releases = []

        def _release(inner: asyncio.Future[Any]) -> None:
            releases.append(inner)
            slots.release()

        task.add_done_callback(_release)
        await asyncio.wait_for(task, timeout=5.0)
        # Let the callback run.
        await asyncio.sleep(0)
        assert len(releases) == 1
        return 1 if slots.locked() else 0

    # After exactly one release the semaphore is free, not over-released.
    assert asyncio.run(scenario()) == 0


def test_production_path_holds_the_slot_until_the_thread_finishes() -> None:
    """The real code must use shield + done-callback, not `async with`."""

    from pathlib import Path

    source = (
        Path(__file__).parents[1] / "aether" / "channel" / "service.py"
    ).read_text(encoding="utf-8")

    assert "async with self._git_inspection_slots:" not in source, (
        "`async with` releases the slot when the await is cancelled, while the "
        "thread and its Git subprocess keep running"
    )
    assert "await self._git_inspection_slots.acquire()" in source
    assert "add_done_callback" in source
    assert "asyncio.shield(" in source
    assert "_git_inspections_in_flight" in source, (
        "a pending future with no reference can be collected, and its "
        "done-callback would never release the slot"
    )
