"""Provider-independent, fail-closed contracts for isolated coding runs.

This module deliberately contains no subprocess implementation. A real native
provider must separately prove its host/guest boundary, resource limits and
teardown before any composition selects it. With no verified provider,
``RunnerCoordinator`` persists an explicit UNAVAILABLE result and never starts
project code.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import re
import sqlite3
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Protocol
from uuid import UUID, uuid4

MAX_FILES = 500
MAX_SNAPSHOT_BYTES = 32 * 1024 * 1024
MAX_OUTPUT_BYTES = 1_048_576
MAX_OUTPUT_EXCERPT = 8_192


class RunnerError(ValueError):
    """Invalid snapshot, command profile or provider result."""


class ExecutionProfile(StrEnum):
    """Typed command intent; no profile accepts user-authored command text."""

    PYTHON_TESTS = "python_tests"
    NODE_TESTS = "node_tests"


PROFILE_ARGV: dict[ExecutionProfile, tuple[str, ...]] = {
    ExecutionProfile.PYTHON_TESTS: ("python", "-I", "-B", "-m", "pytest", "-q"),
    ExecutionProfile.NODE_TESTS: ("node", "--test"),
}


class RunState(StrEnum):
    CREATED = "CREATED"
    SNAPSHOTTING = "SNAPSHOTTING"
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    CANCELLING = "CANCELLING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    TIMED_OUT = "TIMED_OUT"
    CANCELLED = "CANCELLED"
    UNAVAILABLE = "UNAVAILABLE"
    CLEANUP_PENDING = "CLEANUP_PENDING"
    COMPLETE = "COMPLETE"


_TRANSITIONS: dict[RunState, frozenset[RunState]] = {
    RunState.CREATED: frozenset({RunState.SNAPSHOTTING, RunState.UNAVAILABLE, RunState.CANCELLED}),
    RunState.SNAPSHOTTING: frozenset({RunState.QUEUED, RunState.FAILED, RunState.CANCELLED}),
    RunState.QUEUED: frozenset({RunState.RUNNING, RunState.CANCELLED, RunState.UNAVAILABLE}),
    RunState.RUNNING: frozenset(
        {
            RunState.CANCELLING,
            RunState.SUCCEEDED,
            RunState.FAILED,
            RunState.TIMED_OUT,
            RunState.CLEANUP_PENDING,
        }
    ),
    RunState.CANCELLING: frozenset(
        {RunState.CANCELLED, RunState.TIMED_OUT, RunState.FAILED, RunState.CLEANUP_PENDING}
    ),
    RunState.SUCCEEDED: frozenset({RunState.CLEANUP_PENDING}),
    RunState.FAILED: frozenset({RunState.CLEANUP_PENDING}),
    RunState.TIMED_OUT: frozenset({RunState.CLEANUP_PENDING}),
    RunState.CANCELLED: frozenset({RunState.CLEANUP_PENDING}),
    RunState.UNAVAILABLE: frozenset({RunState.COMPLETE}),
    RunState.CLEANUP_PENDING: frozenset({RunState.COMPLETE}),
    RunState.COMPLETE: frozenset(),
}


@dataclass(frozen=True, slots=True)
class SnapshotEntry:
    path: str
    size: int
    sha256: str


@dataclass(frozen=True, slots=True)
class SnapshotManifest:
    entries: tuple[SnapshotEntry, ...]
    total_bytes: int
    digest: str
    content: tuple[tuple[str, bytes], ...]

    @classmethod
    def build(cls, files: dict[str, bytes]) -> SnapshotManifest:
        if not files or len(files) > MAX_FILES:
            raise RunnerError("snapshot_file_count_invalid")
        entries: list[SnapshotEntry] = []
        canonical_content: list[tuple[str, bytes]] = []
        seen_paths: set[str] = set()
        total = 0
        for name, content in sorted(files.items()):
            relative = _validate_snapshot_path(name)
            if relative in seen_paths:
                raise RunnerError("snapshot_path_collision")
            seen_paths.add(relative)
            if not isinstance(content, bytes):
                raise RunnerError("snapshot_content_invalid")
            total += len(content)
            if total > MAX_SNAPSHOT_BYTES:
                raise RunnerError("snapshot_size_exceeded")
            entries.append(
                SnapshotEntry(relative, len(content), hashlib.sha256(content).hexdigest())
            )
            canonical_content.append((relative, content))
        body = {
            "entries": [{"path": e.path, "size": e.size, "sha256": e.sha256} for e in entries],
            "total_bytes": total,
            "version": 1,
        }
        digest = hashlib.sha256(
            json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        return cls(tuple(entries), total, digest, tuple(canonical_content))


def _validate_snapshot_path(raw: str) -> str:
    if not isinstance(raw, str) or not raw or len(raw) > 1_000 or "\\" in raw or "\x00" in raw:
        raise RunnerError("snapshot_path_invalid")
    parts = raw.split("/")
    if raw.startswith("/") or any(part in {"", ".", ".."} for part in parts):
        raise RunnerError("snapshot_path_invalid")
    if any(part.casefold() == ".git" for part in parts):
        raise RunnerError("snapshot_repository_metadata_denied")
    return "/".join(parts)


@dataclass(frozen=True, slots=True)
class RunRequest:
    run_id: UUID
    task_id: UUID
    profile: ExecutionProfile
    snapshot: SnapshotManifest
    timeout_seconds: int
    max_output_bytes: int = MAX_OUTPUT_BYTES

    @classmethod
    def create(
        cls,
        *,
        task_id: UUID,
        profile: ExecutionProfile,
        snapshot: SnapshotManifest,
        timeout_seconds: int = 60,
        max_output_bytes: int = MAX_OUTPUT_BYTES,
    ) -> RunRequest:
        if not 1 <= timeout_seconds <= 600 or not 1 <= max_output_bytes <= MAX_OUTPUT_BYTES:
            raise RunnerError("run_limits_invalid")
        return cls(uuid4(), task_id, profile, snapshot, timeout_seconds, max_output_bytes)

    @property
    def argv(self) -> tuple[str, ...]:
        return PROFILE_ARGV[self.profile]


@dataclass(frozen=True, slots=True)
class ProviderResult:
    status: RunState
    return_code: int | None
    stdout: bytes
    stderr: bytes
    duration_ms: int
    reason_code: str | None = None


@dataclass(frozen=True, slots=True)
class RunReceipt:
    run_id: UUID
    task_id: UUID
    state: RunState
    profile: ExecutionProfile
    snapshot_digest: str
    return_code: int | None
    stdout_excerpt: str
    stderr_excerpt: str
    duration_ms: int
    reason_code: str | None
    created_at: datetime


@dataclass(frozen=True, slots=True)
class CleanupReceipt:
    run_id: UUID
    provider_id: str | None
    cleaned: bool
    detail_code: str
    created_at: datetime


class IsolationProvider(Protocol):
    """Native-provider contract; absence or unverified state always refuses."""

    @property
    def provider_id(self) -> str: ...

    @property
    def verified_native(self) -> bool: ...

    async def run(self, request: RunRequest) -> ProviderResult: ...

    async def cancel(self, run_id: UUID) -> None: ...

    async def cleanup(self, run_id: UUID) -> CleanupReceipt: ...


class ReceiptStore(Protocol):
    def append_run(self, receipt: RunReceipt) -> None: ...

    def append_cleanup(self, receipt: CleanupReceipt) -> None: ...


class SQLiteRunnerReceiptStore:
    """Append-only durable runner receipt tables in the private app store."""

    def __init__(self, database: Path) -> None:
        if not database.is_absolute() or (database.exists() and database.is_symlink()):
            raise RunnerError("runner_receipt_store_path_invalid")
        database.parent.mkdir(parents=True, exist_ok=True)
        self._database = database
        self._lock = threading.RLock()
        connection = self._connect()
        try:
            connection.executescript(
                "CREATE TABLE IF NOT EXISTS coding_run_receipts ("
                "run_id TEXT PRIMARY KEY, task_id TEXT NOT NULL, state TEXT NOT NULL, "
                "profile TEXT NOT NULL, snapshot_digest TEXT NOT NULL, return_code INTEGER, "
                "stdout_excerpt TEXT NOT NULL, stderr_excerpt TEXT NOT NULL, duration_ms INTEGER NOT NULL, "
                "reason_code TEXT, created_at TEXT NOT NULL);"
                "CREATE TABLE IF NOT EXISTS coding_cleanup_receipts ("
                "run_id TEXT PRIMARY KEY, provider_id TEXT, cleaned INTEGER NOT NULL, "
                "detail_code TEXT NOT NULL, created_at TEXT NOT NULL);"
            )
            connection.commit()
        finally:
            connection.close()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self._database, timeout=5, isolation_level="IMMEDIATE")
        connection.execute("PRAGMA busy_timeout=5000")
        connection.execute("PRAGMA journal_mode=WAL")
        return connection

    def append_run(self, receipt: RunReceipt) -> None:
        with self._lock, self._connect() as connection:
            connection.execute(
                "INSERT INTO coding_run_receipts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    str(receipt.run_id),
                    str(receipt.task_id),
                    receipt.state.value,
                    receipt.profile.value,
                    receipt.snapshot_digest,
                    receipt.return_code,
                    receipt.stdout_excerpt,
                    receipt.stderr_excerpt,
                    receipt.duration_ms,
                    receipt.reason_code,
                    receipt.created_at.astimezone(UTC).isoformat(),
                ),
            )

    def append_cleanup(self, receipt: CleanupReceipt) -> None:
        with self._lock, self._connect() as connection:
            connection.execute(
                "INSERT INTO coding_cleanup_receipts VALUES (?, ?, ?, ?, ?)",
                (
                    str(receipt.run_id),
                    receipt.provider_id,
                    int(receipt.cleaned),
                    receipt.detail_code,
                    receipt.created_at.astimezone(UTC).isoformat(),
                ),
            )


class RunStateMachine:
    def __init__(self) -> None:
        self.state = RunState.CREATED

    def move(self, state: RunState) -> None:
        if state not in _TRANSITIONS[self.state]:
            raise RunnerError("runner_state_transition_invalid")
        self.state = state


class RunnerCoordinator:
    """Validate provider results and persist outcomes; never falls back."""

    def __init__(self, *, provider: IsolationProvider | None, receipts: ReceiptStore) -> None:
        self._provider = provider
        self._receipts = receipts

    async def run(self, request: RunRequest) -> RunReceipt:
        machine = RunStateMachine()
        now = datetime.now(UTC)
        provider = self._provider
        if provider is None or not provider.verified_native:
            machine.move(RunState.UNAVAILABLE)
            receipt = self._receipt(
                request, machine.state, None, b"", b"", 0, "strong_isolation_unavailable", now
            )
            self._receipts.append_run(receipt)
            machine.move(RunState.COMPLETE)
            self._receipts.append_cleanup(
                CleanupReceipt(
                    request.run_id, None, True, "no_provider_resources_created", datetime.now(UTC)
                )
            )
            return receipt
        assert provider is not None
        machine.move(RunState.SNAPSHOTTING)
        machine.move(RunState.QUEUED)
        machine.move(RunState.RUNNING)
        try:
            result = await asyncio.wait_for(provider.run(request), timeout=request.timeout_seconds)
            _validate_provider_result(result, request)
            if result.status is RunState.CANCELLED:
                machine.move(RunState.CANCELLING)
                machine.move(RunState.CANCELLED)
            else:
                machine.move(result.status)
            receipt = self._receipt(
                request,
                result.status,
                result.return_code,
                result.stdout,
                result.stderr,
                result.duration_ms,
                result.reason_code,
                now,
            )
        except asyncio.CancelledError:
            machine.move(RunState.CANCELLING)
            with contextlib.suppress(Exception):
                await asyncio.shield(provider.cancel(request.run_id))
            machine.move(RunState.CANCELLED)
            receipt = self._receipt(
                request, RunState.CANCELLED, None, b"", b"", 0, "cancelled", now
            )
            self._receipts.append_run(receipt)
            machine.move(RunState.CLEANUP_PENDING)
            await self._cleanup(request.run_id, provider, machine)
            raise
        except TimeoutError:
            machine.move(RunState.CANCELLING)
            with contextlib.suppress(Exception):
                await provider.cancel(request.run_id)
            machine.move(RunState.TIMED_OUT)
            receipt = self._receipt(
                request, RunState.TIMED_OUT, None, b"", b"", 0, "provider_timeout", now
            )
        except Exception:
            machine.move(RunState.CANCELLING)
            with contextlib.suppress(Exception):
                await provider.cancel(request.run_id)
            machine.move(RunState.FAILED)
            receipt = self._receipt(
                request, RunState.FAILED, 1, b"", b"", 0, "provider_result_invalid", now
            )
        self._receipts.append_run(receipt)
        machine.move(RunState.CLEANUP_PENDING)
        await self._cleanup(request.run_id, provider, machine)
        return receipt

    async def _cleanup(
        self,
        run_id: UUID,
        provider: IsolationProvider,
        machine: RunStateMachine,
    ) -> None:
        try:
            cleanup = await asyncio.shield(provider.cleanup(run_id))
        except Exception:
            cleanup = CleanupReceipt(
                run_id, provider.provider_id, False, "provider_cleanup_failed", datetime.now(UTC)
            )
        if (
            not isinstance(cleanup, CleanupReceipt)
            or cleanup.run_id != run_id
            or cleanup.provider_id != provider.provider_id
            or type(cleanup.cleaned) is not bool
            or not isinstance(cleanup.detail_code, str)
            or re.fullmatch(r"[a-z0-9_]{1,128}", cleanup.detail_code) is None
        ):
            cleanup = CleanupReceipt(
                run_id,
                provider.provider_id,
                False,
                "provider_cleanup_receipt_invalid",
                datetime.now(UTC),
            )
        self._receipts.append_cleanup(cleanup)
        machine.move(RunState.COMPLETE)
        if not cleanup.cleaned:
            raise RunnerError("runner_cleanup_unverified")

    @staticmethod
    def _receipt(
        request: RunRequest,
        state: RunState,
        return_code: int | None,
        stdout: bytes,
        stderr: bytes,
        duration_ms: int,
        reason_code: str | None,
        created_at: datetime,
    ) -> RunReceipt:
        return RunReceipt(
            request.run_id,
            request.task_id,
            state,
            request.profile,
            request.snapshot.digest,
            return_code,
            _excerpt(stdout),
            _excerpt(stderr),
            duration_ms,
            reason_code,
            created_at,
        )


def _validate_provider_result(result: ProviderResult, request: RunRequest) -> None:
    if result.status not in {
        RunState.SUCCEEDED,
        RunState.FAILED,
        RunState.TIMED_OUT,
        RunState.CANCELLED,
    }:
        raise RunnerError("runner_result_state_invalid")
    if not isinstance(result.stdout, bytes) or not isinstance(result.stderr, bytes):
        raise RunnerError("runner_output_type_invalid")
    if result.return_code is not None and type(result.return_code) is not int:
        raise RunnerError("runner_return_code_invalid")
    if result.reason_code is not None and (
        not isinstance(result.reason_code, str)
        or re.fullmatch(r"[a-z0-9_]{1,128}", result.reason_code) is None
    ):
        raise RunnerError("runner_reason_code_invalid")
    if len(result.stdout) + len(result.stderr) > request.max_output_bytes:
        raise RunnerError("runner_output_bound_exceeded")
    if result.duration_ms < 0 or result.duration_ms > request.timeout_seconds * 1_000 + 30_000:
        raise RunnerError("runner_duration_invalid")
    if result.status is RunState.SUCCEEDED and result.return_code != 0:
        raise RunnerError("runner_success_return_code_mismatch")
    if result.status is RunState.FAILED and (result.return_code is None or result.return_code == 0):
        raise RunnerError("runner_failure_return_code_mismatch")


def _excerpt(value: bytes) -> str:
    return value[:MAX_OUTPUT_EXCERPT].decode("utf-8", errors="replace")


__all__ = [
    "CleanupReceipt",
    "ExecutionProfile",
    "IsolationProvider",
    "ProviderResult",
    "ReceiptStore",
    "RunReceipt",
    "RunRequest",
    "RunState",
    "RunStateMachine",
    "RunnerCoordinator",
    "RunnerError",
    "SQLiteRunnerReceiptStore",
    "SnapshotEntry",
    "SnapshotManifest",
]
