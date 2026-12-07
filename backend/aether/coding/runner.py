"""Provider-independent, fail-closed contracts for isolated coding runs.

This module deliberately contains no subprocess implementation. A real native
provider must separately prove its host/guest boundary, resource limits and
teardown before any composition selects it. With no verified provider,
``RunnerCoordinator`` persists an explicit UNAVAILABLE result and never starts
project code.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import sqlite3
import stat
import threading
import unicodedata
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol
from uuid import UUID, uuid4

from aether.core.resources.path_safety import PathSafetyError, reject_reparse_components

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


PROFILE_ARGUMENTS: dict[ExecutionProfile, tuple[str, ...]] = {
    # Executable identities are deliberately not encoded as command names.
    # A future trusted provider must map each profile to an absolute,
    # signature/hash-verified runtime before it can construct a process.
    ExecutionProfile.PYTHON_TESTS: ("-I", "-B", "-m", "pytest", "-q"),
    ExecutionProfile.NODE_TESTS: ("--test",),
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
    CLEANUP_UNCERTAIN = "CLEANUP_UNCERTAIN"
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
    RunState.CLEANUP_PENDING: frozenset({RunState.COMPLETE, RunState.CLEANUP_UNCERTAIN}),
    RunState.CLEANUP_UNCERTAIN: frozenset(),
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
        seen_windows_paths: set[str] = set()
        total = 0
        for name, content in sorted(files.items()):
            relative = _validate_snapshot_path(name)
            folded = unicodedata.normalize("NFC", relative).casefold()
            folded_parts = folded.split("/")
            prefixes = ["/".join(folded_parts[:index]) for index in range(1, len(folded_parts))]
            if (
                relative in seen_paths
                or folded in seen_windows_paths
                or any(prefix in seen_windows_paths for prefix in prefixes)
                or any(existing.startswith(folded + "/") for existing in seen_windows_paths)
            ):
                raise RunnerError("snapshot_path_collision")
            seen_paths.add(relative)
            seen_windows_paths.add(folded)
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
    if raw.startswith("/") or len(parts) > 64 or any(part in {"", ".", ".."} for part in parts):
        raise RunnerError("snapshot_path_invalid")
    if any(unicodedata.normalize("NFC", part) != part for part in parts):
        raise RunnerError("snapshot_unicode_normalization_ambiguous")
    reserved = {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        "CONIN$",
        "CONOUT$",
        "CLOCK$",
        *(f"COM{index}" for index in range(1, 10)),
        *(f"LPT{index}" for index in range(1, 10)),
        *(f"COM{digit}" for digit in ("¹", "²", "³")),
        *(f"LPT{digit}" for digit in ("¹", "²", "³")),
    }
    for part in parts:
        stem = part.split(".", 1)[0].upper()
        if (
            len(part) > 255
            or part.endswith((".", " "))
            or any(char in '<>:"|?*' or ord(char) < 32 for char in part)
            or stem in reserved
        ):
            raise RunnerError("snapshot_windows_path_alias")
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
        return PROFILE_ARGUMENTS[self.profile]


@dataclass(frozen=True, slots=True)
class ProviderActivationEvidence:
    """Trusted-composition attestation bound to one exact run request.

    This is not provider self-attestation. A verifier owned by the trusted
    application composition must authenticate the evidence and independently
    bind it to the selected in-process provider instance, reviewed candidate,
    executable/runtime/environment digests, task, profile and snapshot. No
    production issuer/verifier is currently wired, so the runner stays off.
    """

    provider_instance: object
    provider_id: str
    candidate_id: str
    executable_sha256: str
    runtime_sha256: str
    environment_sha256: str
    review_sha256: str
    run_id: UUID
    task_id: UUID
    profile: ExecutionProfile
    snapshot_digest: str
    issued_at: datetime
    expires_at: datetime
    signature: bytes


class ProviderActivationVerifier(Protocol):
    """Trusted composition verifier; never implemented by the provider."""

    def verify(self, evidence: ProviderActivationEvidence) -> bool: ...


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

    async def run(self, request: RunRequest) -> ProviderResult: ...

    async def cancel(self, run_id: UUID) -> None: ...

    async def cleanup(self, run_id: UUID) -> CleanupReceipt: ...


class ReceiptStore(Protocol):
    def has_run(self, run_id: UUID) -> bool: ...

    def append_run(self, receipt: RunReceipt) -> None: ...

    def append_cleanup(self, receipt: CleanupReceipt) -> None: ...

    def append_lifecycle(
        self, run_id: UUID, state: RunState, detail_code: str, created_at: datetime
    ) -> None: ...

    def unresolved_runs(self) -> tuple[tuple[UUID, RunState], ...]: ...


class SQLiteRunnerReceiptStore:
    """Append-only durable runner receipt tables in the private app store."""

    def __init__(self, database: Path) -> None:
        if os.name == "nt":
            raise RunnerError("runner_receipt_store_windows_acl_unverified")
        if not database.is_absolute() or ".." in database.parts:
            raise RunnerError("runner_receipt_store_path_invalid")
        try:
            reject_reparse_components(database)
            parent_was_present = database.parent.exists()
            database_was_present = database.exists()
            database.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            reject_reparse_components(database)
            parent = database.parent.stat()
            if not stat.S_ISDIR(parent.st_mode):
                raise RunnerError("runner_receipt_store_parent_invalid")
            if not parent_was_present:
                database.parent.chmod(0o700)
            elif stat.S_IMODE(parent.st_mode) & 0o077:
                raise RunnerError("runner_receipt_store_parent_not_private")
            if database.exists():
                target = database.lstat()
                if not stat.S_ISREG(target.st_mode) or target.st_nlink != 1:
                    raise RunnerError("runner_receipt_store_target_invalid")
                if stat.S_IMODE(target.st_mode) & 0o077:
                    raise RunnerError("runner_receipt_store_target_not_private")
        except (OSError, PathSafetyError) as exc:
            raise RunnerError("runner_receipt_store_path_invalid") from exc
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
                "cleanup_id TEXT PRIMARY KEY, run_id TEXT NOT NULL, attempt INTEGER NOT NULL, "
                "provider_id TEXT, cleaned INTEGER NOT NULL, detail_code TEXT NOT NULL, "
                "created_at TEXT NOT NULL, UNIQUE(run_id, attempt));"
                "CREATE TABLE IF NOT EXISTS coding_run_lifecycle ("
                "run_id TEXT NOT NULL, sequence INTEGER NOT NULL, state TEXT NOT NULL, "
                "detail_code TEXT NOT NULL, created_at TEXT NOT NULL, "
                "PRIMARY KEY(run_id, sequence));"
                "CREATE TRIGGER IF NOT EXISTS coding_run_lifecycle_no_update "
                "BEFORE UPDATE ON coding_run_lifecycle BEGIN "
                "SELECT RAISE(ABORT, 'runner lifecycle is append-only'); END;"
                "CREATE TRIGGER IF NOT EXISTS coding_run_lifecycle_no_delete "
                "BEFORE DELETE ON coding_run_lifecycle BEGIN "
                "SELECT RAISE(ABORT, 'runner lifecycle is append-only'); END;"
                "CREATE TRIGGER IF NOT EXISTS coding_run_receipts_no_update "
                "BEFORE UPDATE ON coding_run_receipts BEGIN "
                "SELECT RAISE(ABORT, 'runner receipts are append-only'); END;"
                "CREATE TRIGGER IF NOT EXISTS coding_run_receipts_no_delete "
                "BEFORE DELETE ON coding_run_receipts BEGIN "
                "SELECT RAISE(ABORT, 'runner receipts are append-only'); END;"
                "CREATE TRIGGER IF NOT EXISTS coding_cleanup_receipts_no_update "
                "BEFORE UPDATE ON coding_cleanup_receipts BEGIN "
                "SELECT RAISE(ABORT, 'runner cleanup receipts are append-only'); END;"
                "CREATE TRIGGER IF NOT EXISTS coding_cleanup_receipts_no_delete "
                "BEFORE DELETE ON coding_cleanup_receipts BEGIN "
                "SELECT RAISE(ABORT, 'runner cleanup receipts are append-only'); END;"
            )
            connection.commit()
        finally:
            connection.close()
        if not database_was_present:
            self._database.chmod(0o600)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self._database, timeout=5, isolation_level="IMMEDIATE")
        connection.execute("PRAGMA busy_timeout=5000")
        connection.execute("PRAGMA synchronous=FULL")
        connection.execute("PRAGMA secure_delete=ON")
        connection.execute("PRAGMA journal_mode=WAL")
        return connection

    def has_run(self, run_id: UUID) -> bool:
        with self._lock, self._connect() as connection:
            row = connection.execute(
                "SELECT 1 FROM coding_run_lifecycle WHERE run_id = ? LIMIT 1",
                (str(run_id),),
            ).fetchone()
        return row is not None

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
            row = connection.execute(
                "SELECT COALESCE(MAX(attempt), 0) + 1 FROM coding_cleanup_receipts WHERE run_id = ?",
                (str(receipt.run_id),),
            ).fetchone()
            connection.execute(
                "INSERT INTO coding_cleanup_receipts VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    str(uuid4()),
                    str(receipt.run_id),
                    int(row[0]),
                    receipt.provider_id,
                    int(receipt.cleaned),
                    receipt.detail_code,
                    receipt.created_at.astimezone(UTC).isoformat(),
                ),
            )

    def append_lifecycle(
        self, run_id: UUID, state: RunState, detail_code: str, created_at: datetime
    ) -> None:
        with self._lock, self._connect() as connection:
            row = connection.execute(
                "SELECT COALESCE(MAX(sequence), 0) + 1 FROM coding_run_lifecycle WHERE run_id = ?",
                (str(run_id),),
            ).fetchone()
            connection.execute(
                "INSERT INTO coding_run_lifecycle VALUES (?, ?, ?, ?, ?)",
                (
                    str(run_id),
                    int(row[0]),
                    state.value,
                    detail_code,
                    created_at.astimezone(UTC).isoformat(),
                ),
            )

    def unresolved_runs(self) -> tuple[tuple[UUID, RunState], ...]:
        with self._lock, self._connect() as connection:
            rows = connection.execute(
                "SELECT latest.run_id, latest.state FROM coding_run_lifecycle AS latest "
                "WHERE latest.sequence = (SELECT MAX(recent.sequence) "
                "FROM coding_run_lifecycle AS recent WHERE recent.run_id = latest.run_id) "
                "AND latest.state != ? ORDER BY latest.run_id",
                (RunState.COMPLETE.value,),
            ).fetchall()
        return tuple((UUID(row[0]), RunState(row[1])) for row in rows)


class RunStateMachine:
    def __init__(self) -> None:
        self.state = RunState.CREATED

    def move(self, state: RunState) -> None:
        if state not in _TRANSITIONS[self.state]:
            raise RunnerError("runner_state_transition_invalid")
        self.state = state


class RunnerCoordinator:
    """Validate provider results and persist outcomes; never falls back."""

    def __init__(
        self,
        *,
        provider: IsolationProvider | None,
        receipts: ReceiptStore,
        activation_evidence: ProviderActivationEvidence | None = None,
        activation_verifier: ProviderActivationVerifier | None = None,
    ) -> None:
        self._provider = provider
        self._receipts = receipts
        self._activation_evidence = activation_evidence
        self._activation_verifier = activation_verifier
        self._pending_tasks: set[asyncio.Task[Any]] = set()
        self._activation_lock = threading.Lock()
        self._consumed_activation_keys: set[str] = set()

    def reconcile_abandoned(self) -> tuple[tuple[UUID, RunState], ...]:
        """Mark unfinished prior runs uncertain; never assume cleanup on restart."""
        unresolved = self._receipts.unresolved_runs()
        now = datetime.now(UTC)
        for run_id, state in unresolved:
            if state is not RunState.CLEANUP_UNCERTAIN:
                self._receipts.append_lifecycle(
                    run_id,
                    RunState.CLEANUP_UNCERTAIN,
                    "restart_cleanup_unverified",
                    now,
                )
        return unresolved

    async def run(self, request: RunRequest) -> RunReceipt:
        machine = RunStateMachine()
        now = datetime.now(UTC)
        provider = self._provider
        if self._receipts.has_run(request.run_id):
            raise RunnerError("runner_request_replayed")
        try:
            unresolved = self._receipts.unresolved_runs()
        except Exception:
            unresolved = ((request.run_id, RunState.CLEANUP_UNCERTAIN),)
        self._record_state(request.run_id, machine.state)
        if unresolved:
            self._move(machine, request.run_id, RunState.UNAVAILABLE)
            receipt = self._receipt(
                request,
                RunState.UNAVAILABLE,
                None,
                b"",
                b"",
                0,
                "cleanup_reconciliation_required",
                now,
            )
            self._receipts.append_run(receipt)
            self._move(machine, request.run_id, RunState.COMPLETE)
            self._receipts.append_cleanup(
                CleanupReceipt(
                    request.run_id, None, True, "no_provider_resources_created", datetime.now(UTC)
                )
            )
            return receipt
        try:
            authorized = provider is not None and self._activation_authorizes(
                provider, request, now
            )
        except Exception:
            authorized = False
        if not authorized:
            self._move(machine, request.run_id, RunState.UNAVAILABLE)
            reason = (
                "strong_isolation_unavailable"
                if provider is None
                else "provider_activation_unverified"
            )
            receipt = self._receipt(request, machine.state, None, b"", b"", 0, reason, now)
            self._receipts.append_run(receipt)
            self._move(machine, request.run_id, RunState.COMPLETE)
            self._receipts.append_cleanup(
                CleanupReceipt(
                    request.run_id, None, True, "no_provider_resources_created", datetime.now(UTC)
                )
            )
            return receipt
        assert provider is not None
        self._move(machine, request.run_id, RunState.SNAPSHOTTING)
        self._move(machine, request.run_id, RunState.QUEUED)
        self._move(machine, request.run_id, RunState.RUNNING)
        run_task: asyncio.Task[ProviderResult] | None = None
        try:
            run_task = asyncio.create_task(provider.run(request))
            done, _pending = await asyncio.wait({run_task}, timeout=request.timeout_seconds)
            if not done:
                run_task.cancel()
                self._track_pending(run_task)
                run_task = None
                raise TimeoutError
            result = run_task.result()
            _validate_provider_result(result, request)
            if result.status is RunState.CANCELLED:
                self._move(machine, request.run_id, RunState.CANCELLING)
                self._move(machine, request.run_id, RunState.CANCELLED)
            else:
                self._move(machine, request.run_id, result.status)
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
            self._move(machine, request.run_id, RunState.CANCELLING)
            if run_task is not None and not run_task.done():
                run_task.cancel()
                self._track_pending(run_task)
            await self._bounded_cancel(provider, request.run_id)
            self._move(machine, request.run_id, RunState.CANCELLED)
            receipt = self._receipt(
                request, RunState.CANCELLED, None, b"", b"", 0, "cancelled", now
            )
            self._receipts.append_run(receipt)
            self._move(machine, request.run_id, RunState.CLEANUP_PENDING)
            await self._cleanup(request.run_id, provider, machine)
            raise
        except TimeoutError:
            self._move(machine, request.run_id, RunState.CANCELLING)
            await self._bounded_cancel(provider, request.run_id)
            self._move(machine, request.run_id, RunState.TIMED_OUT)
            receipt = self._receipt(
                request, RunState.TIMED_OUT, None, b"", b"", 0, "provider_timeout", now
            )
        except Exception:
            self._move(machine, request.run_id, RunState.CANCELLING)
            await self._bounded_cancel(provider, request.run_id)
            self._move(machine, request.run_id, RunState.FAILED)
            receipt = self._receipt(
                request, RunState.FAILED, 1, b"", b"", 0, "provider_result_invalid", now
            )
        self._receipts.append_run(receipt)
        self._move(machine, request.run_id, RunState.CLEANUP_PENDING)
        await self._cleanup(request.run_id, provider, machine)
        return receipt

    def _record_state(self, run_id: UUID, state: RunState, detail: str = "") -> None:
        self._receipts.append_lifecycle(
            run_id, state, detail or state.value.lower(), datetime.now(UTC)
        )

    def _move(self, machine: RunStateMachine, run_id: UUID, state: RunState) -> None:
        machine.move(state)
        self._record_state(run_id, state)

    def _activation_authorizes(
        self, provider: IsolationProvider, request: RunRequest, now: datetime
    ) -> bool:
        evidence = self._activation_evidence
        verifier = self._activation_verifier
        if not isinstance(evidence, ProviderActivationEvidence) or verifier is None:
            return False
        if (
            evidence.provider_instance is not provider
            or not isinstance(provider.provider_id, str)
            or evidence.provider_id != provider.provider_id
            or evidence.run_id != request.run_id
            or evidence.task_id != request.task_id
            or evidence.profile is not request.profile
            or evidence.snapshot_digest != request.snapshot.digest
            or not isinstance(evidence.signature, bytes)
            or len(evidence.signature) < 32
            or not isinstance(evidence.issued_at, datetime)
            or not isinstance(evidence.expires_at, datetime)
            or evidence.issued_at.tzinfo is None
            or evidence.expires_at.tzinfo is None
            or evidence.issued_at > now
            or evidence.expires_at <= now
            or not isinstance(evidence.candidate_id, str)
            or re.fullmatch(r"[A-Za-z0-9._-]{1,128}", evidence.candidate_id) is None
            or any(
                re.fullmatch(r"[a-f0-9]{64}", digest) is None
                for digest in (
                    evidence.executable_sha256,
                    evidence.runtime_sha256,
                    evidence.environment_sha256,
                    evidence.review_sha256,
                )
            )
        ):
            return False
        activation_key = hashlib.sha256(
            evidence.signature + evidence.run_id.bytes + evidence.candidate_id.encode("utf-8")
        ).hexdigest()
        with self._activation_lock:
            if activation_key in self._consumed_activation_keys:
                return False
        try:
            verified = verifier.verify(evidence) is True
        except Exception:
            return False
        if not verified:
            return False
        with self._activation_lock:
            if activation_key in self._consumed_activation_keys:
                return False
            self._consumed_activation_keys.add(activation_key)
        return True

    def _track_pending(self, task: asyncio.Task[Any]) -> None:
        self._pending_tasks.add(task)
        task.add_done_callback(self._pending_tasks.discard)

    async def _bounded_cancel(self, provider: IsolationProvider, run_id: UUID) -> bool:
        try:
            task = asyncio.create_task(provider.cancel(run_id))
            done, _pending = await asyncio.wait({task}, timeout=5.0)
            if not done:
                task.cancel()
                self._track_pending(task)
                return False
            task.result()
            return True
        except Exception:
            return False

    async def _cleanup(
        self,
        run_id: UUID,
        provider: IsolationProvider,
        machine: RunStateMachine,
    ) -> None:
        task: asyncio.Task[CleanupReceipt] | None = None
        try:
            task = asyncio.create_task(provider.cleanup(run_id))
            done, _pending = await asyncio.wait({task}, timeout=15.0)
            if not done:
                task.cancel()
                self._track_pending(task)
                raise TimeoutError("provider cleanup deadline exceeded")
            cleanup = task.result()
        except asyncio.CancelledError:
            if task is not None and not task.done():
                task.cancel()
                self._track_pending(task)
            cleanup = CleanupReceipt(
                run_id,
                provider.provider_id,
                False,
                "cleanup_cancelled_unverified",
                datetime.now(UTC),
            )
            self._receipts.append_cleanup(cleanup)
            self._move(machine, run_id, RunState.CLEANUP_UNCERTAIN)
            raise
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
        if not cleanup.cleaned:
            self._move(machine, run_id, RunState.CLEANUP_UNCERTAIN)
            raise RunnerError("runner_cleanup_unverified")
        self._move(machine, run_id, RunState.COMPLETE)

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
    "ProviderActivationEvidence",
    "ProviderActivationVerifier",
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
