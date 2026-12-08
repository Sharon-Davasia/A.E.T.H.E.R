"""Deterministic StageExecutor tests (correction assignment, item 2).

Covers immediate completion, cooperative cancellation of a RUNNING job,
cancellation of a QUEUED job, duplicate active job identity rejection,
generation isolation, and verified shutdown completion/timeout.
"""

from __future__ import annotations

import threading
import time

import pytest

from aether.voice.workers import StageExecutor


def test_immediate_completion_is_recorded_and_released() -> None:
    stage = StageExecutor(name="t-imm", workers=1)
    try:
        job, future = stage.submit("job-1", 1, lambda token: "done")
        assert future.result(timeout=2.0) == "done"
        assert job.token.cancelled is False
        # Completion releases the owned identity.
        deadline = time.monotonic() + 2.0
        while stage.active and time.monotonic() < deadline:
            time.sleep(0.01)
        assert stage.active == 0
    finally:
        assert stage.shutdown(timeout_seconds=2.0)


def test_running_cancellation_signals_the_cooperative_token() -> None:
    stage = StageExecutor(name="t-run", workers=1)
    started = threading.Event()
    proceed = threading.Event()
    observed: list[bool] = []

    def blocking(token):  # type: ignore[no-untyped-def]
        started.set()
        proceed.wait(timeout=5.0)
        observed.append(token.cancelled)
        return "finished"

    try:
        job, future = stage.submit("job-run", 1, blocking)
        assert started.wait(timeout=2.0)
        assert stage.cancel("job-run", generation=1) is True
        # The already-running job observes cooperative cancellation.
        proceed.set()
        assert future.result(timeout=2.0) == "finished"
        assert observed == [True]
        assert job.token.cancelled is True
    finally:
        assert stage.shutdown(timeout_seconds=2.0)


def test_queued_job_is_cancelled_before_execution() -> None:
    stage = StageExecutor(name="t-queue", workers=1)
    started = threading.Event()
    proceed = threading.Event()

    def blocking(token):  # type: ignore[no-untyped-def]
        started.set()
        proceed.wait(timeout=5.0)
        return 1

    def never_runs(token):  # type: ignore[no-untyped-def]
        raise AssertionError("cancelled queued job must not execute")

    try:
        _, first = stage.submit("job-first", 1, blocking)
        assert started.wait(timeout=2.0)
        _, second = stage.submit("job-second", 1, never_runs)
        assert stage.cancel("job-second", generation=1) is True
        proceed.set()
        assert first.result(timeout=2.0) == 1
        assert second.cancelled() is True
    finally:
        assert stage.shutdown(timeout_seconds=2.0)


def test_duplicate_active_job_identity_is_rejected() -> None:
    stage = StageExecutor(name="t-dup", workers=1)
    started = threading.Event()
    proceed = threading.Event()

    def blocking(token):  # type: ignore[no-untyped-def]
        started.set()
        proceed.wait(timeout=5.0)
        return 1

    try:
        stage.submit("job-dup", 1, blocking)
        assert started.wait(timeout=2.0)
        with pytest.raises(RuntimeError, match="duplicate active job identity"):
            stage.submit("job-dup", 1, blocking)
    finally:
        proceed.set()
        assert stage.shutdown(timeout_seconds=2.0)


def test_generation_isolation_cancels_only_matching_jobs() -> None:
    stage = StageExecutor(name="t-gen", workers=1)
    started = threading.Event()
    proceed = threading.Event()

    def blocking(token):  # type: ignore[no-untyped-def]
        started.set()
        proceed.wait(timeout=5.0)
        return 1

    try:
        stage.submit("job-gen-a", 1, blocking)
        assert started.wait(timeout=2.0)
        stage.submit("job-gen-b", 2, blocking)
        # A generation-filtered cancel must not touch generation 2.
        assert stage.cancel("job-gen-a", generation=2) is False
        assert stage.cancel("job-gen-b", generation=2) is True
        assert stage.cancel_all(generation=1) == 1
        assert stage.cancel_all(generation=2) == 0
    finally:
        proceed.set()
        assert stage.shutdown(timeout_seconds=2.0)


def test_shutdown_is_verified_and_reports_timeout_honestly() -> None:
    stage = StageExecutor(name="t-shut", workers=1)
    started = threading.Event()
    release = threading.Event()

    def stubborn(token):  # type: ignore[no-untyped-def]
        started.set()
        release.wait(timeout=10.0)
        return "late"

    future = None
    try:
        _, future = stage.submit("job-stubborn", 1, stubborn)
        assert started.wait(timeout=2.0)
        # The job ignores cancellation: shutdown must NOT claim success.
        assert stage.shutdown(timeout_seconds=0.3) is False
    finally:
        release.set()
        if future is not None:
            future.result(timeout=5.0)
    # After the worker actually finishes, a fresh stage shuts down cleanly.
    clean = StageExecutor(name="t-shut-clean", workers=1)
    _, done = clean.submit("job-done", 1, lambda token: None)
    done.result(timeout=2.0)
    assert clean.shutdown(timeout_seconds=2.0) is True
