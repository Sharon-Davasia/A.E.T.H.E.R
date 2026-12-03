from __future__ import annotations

import asyncio
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest

from aether.coding.runner import (
    CleanupReceipt,
    ExecutionProfile,
    RunnerCoordinator,
    RunnerError,
    RunRequest,
    RunState,
    RunStateMachine,
    SnapshotManifest,
    SQLiteRunnerReceiptStore,
)


class Receipts:
    def __init__(self) -> None:
        self.runs: list[object] = []
        self.cleanups: list[object] = []

    def append_run(self, receipt) -> None:
        self.runs.append(receipt)

    def append_cleanup(self, receipt) -> None:
        self.cleanups.append(receipt)


class UnverifiedProvider:
    provider_id = "not-verified"
    verified_native = False

    async def run(self, request):
        raise AssertionError("unverified providers must never start")

    async def cancel(self, run_id) -> None:
        raise AssertionError("no provider run should exist")

    async def cleanup(self, run_id):
        raise AssertionError("no provider resources should exist")


class SlowVerifiedProvider:
    provider_id = "test-only-verified-contract"
    verified_native = True

    def __init__(self) -> None:
        self.cancelled = False
        self.cleaned = False

    async def run(self, request):
        await asyncio.sleep(5)
        raise AssertionError("coordinator timeout should cancel this run")

    async def cancel(self, run_id) -> None:
        self.cancelled = True

    async def cleanup(self, run_id):
        self.cleaned = True
        return CleanupReceipt(
            run_id, self.provider_id, True, "fixture_cleanup_ok", datetime.now(UTC)
        )


def test_snapshot_manifest_is_exact_bounded_and_rejects_traversal() -> None:
    manifest = SnapshotManifest.build(
        {"src/main.py": b"print('fixture')\n", "README.md": b"fixture"}
    )
    assert manifest.total_bytes == 24
    assert dict(manifest.content)["src/main.py"] == b"print('fixture')\n"
    assert [item.path for item in manifest.entries] == ["README.md", "src/main.py"]
    assert len(manifest.digest) == 64
    for unsafe in (
        "../escape.py",
        "/absolute.py",
        "src\\escape.py",
        ".git/config",
        "src/./escape.py",
        "src//escape.py",
    ):
        with pytest.raises(RunnerError):
            SnapshotManifest.build({unsafe: b"no"})


def test_typed_profiles_never_accept_caller_command_strings() -> None:
    manifest = SnapshotManifest.build({"test_sample.py": b"assert True\n"})
    request = RunRequest.create(
        task_id=uuid4(), profile=ExecutionProfile.PYTHON_TESTS, snapshot=manifest
    )
    assert request.argv == ("python", "-I", "-B", "-m", "pytest", "-q")
    assert not hasattr(request, "command")
    with pytest.raises(ValueError):
        ExecutionProfile("python -c dangerous")


def test_run_state_machine_rejects_skipping_snapshot_and_cancel_phases() -> None:
    state = RunStateMachine()
    with pytest.raises(RunnerError, match="transition_invalid"):
        state.move(RunState.SUCCEEDED)
    state.move(RunState.SNAPSHOTTING)
    state.move(RunState.QUEUED)
    state.move(RunState.RUNNING)
    state.move(RunState.CANCELLING)
    state.move(RunState.CANCELLED)


@pytest.mark.asyncio
async def test_no_verified_provider_persists_unavailable_and_no_resource_cleanup(
    tmp_path: Path,
) -> None:
    receipts = Receipts()
    request = RunRequest.create(
        task_id=uuid4(),
        profile=ExecutionProfile.PYTHON_TESTS,
        snapshot=SnapshotManifest.build({"test_sample.py": b"assert True\n"}),
    )
    result = await RunnerCoordinator(provider=UnverifiedProvider(), receipts=receipts).run(request)
    assert result.state is RunState.UNAVAILABLE
    assert result.reason_code == "strong_isolation_unavailable"
    assert len(receipts.runs) == 1
    cleanup = receipts.cleanups[0]
    assert isinstance(cleanup, CleanupReceipt)
    assert cleanup.cleaned is True
    assert cleanup.detail_code == "no_provider_resources_created"


@pytest.mark.asyncio
async def test_provider_timeout_cancels_and_persists_cleanup_receipt() -> None:
    provider = SlowVerifiedProvider()
    receipts = Receipts()
    request = RunRequest.create(
        task_id=uuid4(),
        profile=ExecutionProfile.PYTHON_TESTS,
        snapshot=SnapshotManifest.build({"test_sample.py": b"assert True\n"}),
        timeout_seconds=1,
    )
    result = await RunnerCoordinator(provider=provider, receipts=receipts).run(request)
    assert result.state is RunState.TIMED_OUT
    assert result.reason_code == "provider_timeout"
    assert provider.cancelled is True
    assert provider.cleaned is True
    assert len(receipts.runs) == len(receipts.cleanups) == 1


def test_runner_receipt_store_is_append_only_and_durable(tmp_path: Path) -> None:
    path = tmp_path / "private" / "runner.sqlite3"
    store = SQLiteRunnerReceiptStore(path)
    request = RunRequest.create(
        task_id=uuid4(),
        profile=ExecutionProfile.NODE_TESTS,
        snapshot=SnapshotManifest.build({"test.js": b"process.exit(0)\n"}),
    )
    result = asyncio.run(RunnerCoordinator(provider=None, receipts=store).run(request))
    assert result.state is RunState.UNAVAILABLE
    with sqlite3.connect(path) as connection:
        row = connection.execute(
            "SELECT state, reason_code, snapshot_digest FROM coding_run_receipts WHERE run_id = ?",
            (str(request.run_id),),
        ).fetchone()
        cleanup = connection.execute(
            "SELECT cleaned, detail_code FROM coding_cleanup_receipts WHERE run_id = ?",
            (str(request.run_id),),
        ).fetchone()
    assert row == ("UNAVAILABLE", "strong_isolation_unavailable", request.snapshot.digest)
    assert cleanup == (1, "no_provider_resources_created")
