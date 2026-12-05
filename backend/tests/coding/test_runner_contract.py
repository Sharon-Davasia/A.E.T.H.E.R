from __future__ import annotations

import asyncio
import os
import sqlite3
import stat
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest

from aether.coding.runner import (
    CleanupReceipt,
    ExecutionProfile,
    ProviderActivationEvidence,
    ProviderResult,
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
        self.lifecycle: list[tuple[object, RunState]] = []

    def has_run(self, run_id) -> bool:
        return any(getattr(receipt, "run_id", None) == run_id for receipt in self.runs)

    def append_run(self, receipt) -> None:
        self.runs.append(receipt)

    def append_cleanup(self, receipt) -> None:
        self.cleanups.append(receipt)

    def append_lifecycle(self, run_id, state, detail_code, created_at) -> None:
        self.lifecycle.append((run_id, state))

    def unresolved_runs(self):
        latest = {}
        for run_id, state in self.lifecycle:
            latest[run_id] = state
        return tuple(
            (run_id, state) for run_id, state in latest.items() if state is not RunState.COMPLETE
        )


class UnverifiedProvider:
    provider_id = "provider-claims-native-but-has-no-composition-evidence"
    verified_native = True

    async def run(self, request):
        raise AssertionError("unverified providers must never start")

    async def cancel(self, run_id) -> None:
        raise AssertionError("no provider run should exist")

    async def cleanup(self, run_id):
        raise AssertionError("no provider resources should exist")


class TestOnlyActivationVerifier:
    def verify(self, evidence) -> bool:
        return evidence.signature == b"test-only-attestation" * 2


class UncleanVerifiedProvider:
    provider_id = "test-only-unclean-provider"

    async def run(self, request):
        return ProviderResult(RunState.SUCCEEDED, 0, b"", b"", 1)

    async def cancel(self, run_id) -> None:
        return None

    async def cleanup(self, run_id):
        return CleanupReceipt(
            run_id, self.provider_id, False, "cleanup_incomplete", datetime.now(UTC)
        )


class SlowVerifiedProvider:
    provider_id = "test-only-contract-provider"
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
        "src/CON.txt",
        "src/name.",
        "src/name ",
        "src/file.txt:secret",
    ):
        with pytest.raises(RunnerError):
            SnapshotManifest.build({unsafe: b"no"})
    with pytest.raises(RunnerError, match="snapshot_path_collision"):
        SnapshotManifest.build({"src/Alpha.py": b"a", "src/alpha.py": b"b"})
    with pytest.raises(RunnerError, match="snapshot_path_collision"):
        SnapshotManifest.build({"pkg": b"file", "pkg/module.py": b"child"})
    with pytest.raises(RunnerError, match="snapshot_unicode_normalization_ambiguous"):
        SnapshotManifest.build({"src/cafe\u0301.py": b"nfd"})


def test_typed_profiles_never_accept_caller_command_strings() -> None:
    manifest = SnapshotManifest.build({"test_sample.py": b"assert True\n"})
    request = RunRequest.create(
        task_id=uuid4(), profile=ExecutionProfile.PYTHON_TESTS, snapshot=manifest
    )
    assert request.argv == ("-I", "-B", "-m", "pytest", "-q")
    assert "python" not in request.argv and "node" not in request.argv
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
    assert result.reason_code == "provider_activation_unverified"
    assert len(receipts.runs) == 1
    cleanup = receipts.cleanups[0]
    assert isinstance(cleanup, CleanupReceipt)
    assert cleanup.cleaned is True
    assert cleanup.detail_code == "no_provider_resources_created"


@pytest.mark.asyncio
async def test_cleanup_uncertainty_never_returns_a_complete_success() -> None:
    provider = UncleanVerifiedProvider()
    receipts = Receipts()
    request = RunRequest.create(
        task_id=uuid4(),
        profile=ExecutionProfile.PYTHON_TESTS,
        snapshot=SnapshotManifest.build({"test_sample.py": b"assert True\n"}),
    )
    now = datetime.now(UTC)
    evidence = ProviderActivationEvidence(
        provider_instance=provider,
        provider_id=provider.provider_id,
        candidate_id="unit-test-only-not-native",
        executable_sha256="a" * 64,
        runtime_sha256="b" * 64,
        environment_sha256="c" * 64,
        review_sha256="d" * 64,
        run_id=request.run_id,
        task_id=request.task_id,
        profile=request.profile,
        snapshot_digest=request.snapshot.digest,
        issued_at=now,
        expires_at=now + timedelta(minutes=1),
        signature=b"test-only-attestation" * 2,
    )
    coordinator = RunnerCoordinator(
        provider=provider,
        receipts=receipts,
        activation_evidence=evidence,
        activation_verifier=TestOnlyActivationVerifier(),
    )
    with pytest.raises(RunnerError, match="cleanup_unverified"):
        await coordinator.run(request)
    assert receipts.runs[0].state is RunState.SUCCEEDED
    assert receipts.cleanups[0].cleaned is False
    assert receipts.unresolved_runs() == ((request.run_id, RunState.CLEANUP_UNCERTAIN),)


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
    now = datetime.now(UTC)
    evidence = ProviderActivationEvidence(
        provider_instance=provider,
        provider_id=provider.provider_id,
        candidate_id="unit-test-only-not-native",
        executable_sha256="a" * 64,
        runtime_sha256="b" * 64,
        environment_sha256="c" * 64,
        review_sha256="d" * 64,
        run_id=request.run_id,
        task_id=request.task_id,
        profile=request.profile,
        snapshot_digest=request.snapshot.digest,
        issued_at=now,
        expires_at=now + timedelta(minutes=1),
        signature=b"test-only-attestation" * 2,
    )
    result = await RunnerCoordinator(
        provider=provider,
        receipts=receipts,
        activation_evidence=evidence,
        activation_verifier=TestOnlyActivationVerifier(),
    ).run(request)
    assert result.state is RunState.TIMED_OUT
    assert result.reason_code == "provider_timeout"
    assert provider.cancelled is True
    assert provider.cleaned is True
    assert len(receipts.runs) == len(receipts.cleanups) == 1


def test_runner_receipt_store_refuses_insecure_parent_permissions(tmp_path: Path) -> None:
    if os.name == "nt":
        pytest.skip("Windows receipt ACLs are not implemented in the standalone test store")
    parent = tmp_path / "world-readable"
    parent.mkdir(mode=0o755)
    parent.chmod(0o755)
    with pytest.raises(RunnerError, match="parent_not_private"):
        SQLiteRunnerReceiptStore(parent / "runner.sqlite3")


def test_restart_reconciliation_marks_nonterminal_runs_uncertain() -> None:
    # The reconciliation contract is a property of the coordinator acting on a
    # ``ReceiptStore``, not of any one storage engine. Exercising it through the
    # synthetic store keeps the assertion portable: the durable SQLite backend
    # is deliberately unavailable on Windows (see the refusal test below), and
    # using it here would have tested the platform gate rather than restart
    # reconciliation. Durable reconciliation is still covered on the platforms
    # where that store is permitted, by the append-only test that follows.
    store = Receipts()
    run_id = uuid4()
    store.append_lifecycle(run_id, RunState.CREATED, "created", datetime.now(UTC))
    store.append_lifecycle(run_id, RunState.RUNNING, "running", datetime.now(UTC))
    coordinator = RunnerCoordinator(provider=None, receipts=store)

    assert coordinator.reconcile_abandoned() == ((run_id, RunState.RUNNING),)
    assert store.unresolved_runs() == ((run_id, RunState.CLEANUP_UNCERTAIN),)


def test_restart_reconciliation_is_idempotent_for_already_uncertain_runs() -> None:
    store = Receipts()
    run_id = uuid4()
    store.append_lifecycle(run_id, RunState.RUNNING, "running", datetime.now(UTC))
    coordinator = RunnerCoordinator(provider=None, receipts=store)
    before = list(store.lifecycle)

    assert coordinator.reconcile_abandoned() == ((run_id, RunState.RUNNING),)
    after_first = list(store.lifecycle)
    assert store.unresolved_runs() == ((run_id, RunState.CLEANUP_UNCERTAIN),)
    # The first reconciliation must have appended exactly one transition, and it
    # must be the CLEANUP_UNCERTAIN one -- not a rewrite of the original state.
    assert len(after_first) == len(before) + 1
    assert after_first[:-1] == before
    assert after_first[-1] == (run_id, RunState.CLEANUP_UNCERTAIN)

    # A second restart over an already-uncertain run must append *nothing*. A
    # state-only assertion cannot see a redundant transition, because the final
    # state is identical either way; the append count is what proves idempotence.
    assert coordinator.reconcile_abandoned() == (
        (run_id, RunState.CLEANUP_UNCERTAIN),
    )
    assert store.lifecycle == after_first, "reconciliation appended a duplicate transition"
    assert len(store.lifecycle) == len(before) + 1
    assert store.unresolved_runs() == ((run_id, RunState.CLEANUP_UNCERTAIN),)


def test_durable_sqlite_reconciliation_marks_nonterminal_runs_uncertain(
    tmp_path: Path,
) -> None:
    if os.name == "nt":
        pytest.skip("standalone runner receipt storage is deliberately disabled on Windows")
    store = SQLiteRunnerReceiptStore(tmp_path / "private" / "runner.sqlite3")
    run_id = uuid4()
    store.append_lifecycle(run_id, RunState.CREATED, "created", datetime.now(UTC))
    store.append_lifecycle(run_id, RunState.RUNNING, "running", datetime.now(UTC))
    coordinator = RunnerCoordinator(provider=None, receipts=store)

    assert coordinator.reconcile_abandoned() == ((run_id, RunState.RUNNING),)
    assert store.unresolved_runs() == ((run_id, RunState.CLEANUP_UNCERTAIN),)


def test_standalone_receipt_store_refuses_to_open_on_windows(tmp_path: Path) -> None:
    if os.name != "nt":
        pytest.skip("Windows-only refusal: the ACL posture is unverified elsewhere")
    # This refusal is the security boundary, not an inconvenience to route
    # around. It is asserted, never bypassed: an unverified ACL posture on the
    # standalone store would let runner receipts be read or rewritten by other
    # principals, so the store must decline to exist at all.
    with pytest.raises(RunnerError, match="runner_receipt_store_windows_acl_unverified"):
        SQLiteRunnerReceiptStore(tmp_path / "private" / "runner.sqlite3")


def test_runner_receipt_store_is_append_only_and_durable(tmp_path: Path) -> None:
    if os.name == "nt":
        pytest.skip("standalone runner receipt storage is deliberately disabled on Windows")
    path = tmp_path / "private" / "runner.sqlite3"
    store = SQLiteRunnerReceiptStore(path)
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    request = RunRequest.create(
        task_id=uuid4(),
        profile=ExecutionProfile.NODE_TESTS,
        snapshot=SnapshotManifest.build({"test.js": b"process.exit(0)\n"}),
    )
    assert store.has_run(request.run_id) is False
    result = asyncio.run(RunnerCoordinator(provider=None, receipts=store).run(request))
    assert result.state is RunState.UNAVAILABLE
    assert store.has_run(request.run_id) is True
    with pytest.raises(RunnerError, match="runner_request_replayed"):
        asyncio.run(RunnerCoordinator(provider=None, receipts=store).run(request))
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

    recovery_id = uuid4()
    store.append_cleanup(
        CleanupReceipt(
            recovery_id, "future-provider", False, "cleanup_incomplete", datetime.now(UTC)
        )
    )
    store.append_cleanup(
        CleanupReceipt(recovery_id, "future-provider", True, "cleanup_verified", datetime.now(UTC))
    )
    with sqlite3.connect(path) as connection:
        attempts = connection.execute(
            "SELECT attempt, cleaned FROM coding_cleanup_receipts "
            "WHERE run_id = ? ORDER BY attempt",
            (str(recovery_id),),
        ).fetchall()
    assert attempts == [(1, 0), (2, 1)]
