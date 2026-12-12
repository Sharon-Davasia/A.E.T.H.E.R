"""Authenticated production voice boundary for the trusted channel service.

This module composes the real :class:`~aether.voice.service.VoiceService`
inside the backend channel application and routes every voice request
through the same persisted, authoritative workflow paths the typed desktop
already uses.  It is the opposite of the synthetic scenario doubles in
``aether.voice.scenarios``: every port here derives its result from an
existing trusted capability and its verifier, or answers an honest
``UNAVAILABLE``.

Design rules enforced here:

* No unauthenticated auxiliary server.  Voice requests arrive only as
  HMAC-authenticated channel kinds (see ``aether.channel.service``), and
  metadata-only launches refuse every voice kind before this module is
  even constructed.
* A transcript is untrusted evidence, never authorization.  Routing goes
  through :class:`~aether.voice.intent.VoiceIntentRouter` and
  :class:`~aether.voice.routing.VoiceActionGateway`; no voice path may
  issue grants or bypass plan binding.
* One consent authority: the backend voice session owns microphone
  consent.  Consent revocation invalidates capture authority, stops the
  active capture adapter, discards pending audio and stops playback.
* Controlled shutdown: :meth:`VoiceBridge.shutdown` releases capture,
  playback, workers and event subscriptions; the channel service calls it
  from its exit stack.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import contextlib
import threading
import time
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol, runtime_checkable
from uuid import UUID, uuid4

from aether.model_gateway.base import classify_runtime_failure
from aether.voice.contracts import (
    CancellationAck,
    CancellationOutcome,
    CancellationScope,
    RuntimeHealth,
    VoiceFailureCode,
    VoiceIntentKind,
    VoiceResourcePolicy,
)
from aether.voice.routing import RouteResult, RouteStatus
from aether.voice.service import TextSubmission, VoiceService, VoiceServiceError

VOICE_BRIDGE_VERSION = "voice-bridge/1"

_MAX_TEXT = 4000
_MAX_EVENTS_PER_DRAIN = 32
_MAX_QUEUE_EVENTS = 256
_VALID_POLICIES = frozenset({"QUIET", "BALANCED", "PERFORMANCE"})


class VoiceBridgeRefused(ValueError):
    """One bounded, validated refusal reason for a malformed request."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


@runtime_checkable
class RegisteredRootLike(Protocol):
    @property
    def root_id(self) -> UUID: ...

    @property
    def alias(self) -> str: ...

    @property
    def canonical_root(self) -> Any: ...


@runtime_checkable
class ResourceRegistryLike(Protocol):
    def known_roots(self) -> tuple[RegisteredRootLike, ...]: ...


@runtime_checkable
class TaskStoreLike(Protocol):
    """The persisted task store surface used for authoritative state."""

    def get_task(self, task_id: UUID) -> Any: ...


@runtime_checkable
class Phase3TaskControlLike(Protocol):
    def pause_task(self, payload: object) -> dict[str, object]: ...

    def cancel_task(self, payload: object) -> dict[str, object]: ...

    def resume_task(self, payload: object) -> dict[str, object]: ...


# ---------------------------------------------------------------------------
# Production ports (derived from existing trusted capabilities)
# ---------------------------------------------------------------------------


@runtime_checkable
class LiveNavigationCapability(Protocol):
    """The LiveBridge surface used for registered-root navigation."""

    def resolve_resource(self, payload: object) -> dict[str, object]: ...

    def create_task(self, payload: object) -> dict[str, object]: ...

    def plan_task(self, payload: object) -> dict[str, object]: ...

    def execute_read(self, payload: object) -> dict[str, object]: ...


class TrustedNavigationPort:
    """Real ``fs.open_folder`` navigation through the trusted live workflow.

    The result is derived from the existing navigation capability and its
    postcondition verifier (:meth:`session.open` via ``execute_read``).
    Nothing here fabricates success: an unregistered folder, a restricted
    capability or a failed verifier all answer ``UNAVAILABLE``.
    """

    def __init__(
        self,
        live: LiveNavigationCapability,
        registry: ResourceRegistryLike,
        *,
        on_task: Callable[[str, str], None] | None = None,
    ) -> None:
        self._live = live
        self._registry = registry
        self._on_task = on_task

    def open_registered_folder(self, query: str) -> RouteResult:
        root = self._match_root(query)
        if root is None:
            return RouteResult(
                intent_id="navigation",
                kind=VoiceIntentKind.OPEN_REGISTERED_FOLDER,
                status=RouteStatus.UNAVAILABLE,
                detail="no registered root matches the request",
            )
        if isinstance(root, tuple):
            # Ambiguous: never pick arbitrarily (Master Spec E-07).
            names = ", ".join(sorted(root))
            return RouteResult(
                intent_id="navigation",
                kind=VoiceIntentKind.OPEN_REGISTERED_FOLDER,
                status=RouteStatus.CLARIFICATION_REQUIRED,
                detail=f"multiple registered folders match: {names}",
            )
        try:
            root_id = root.root_id
            alias = root.alias
            resolved = self._live.resolve_resource({"rootId": str(root_id), "relativePath": ""})
            resource_id = resolved.get("resourceId")
            if not isinstance(resource_id, str) or not resource_id:
                raise VoiceBridgeRefused("navigation_resource_unresolvable")
            created = self._live.create_task({"goal": f"Open folder {alias}"})
            task_id = created.get("taskId")
            if not isinstance(task_id, str) or not task_id:
                raise VoiceBridgeRefused("navigation_task_unavailable")
            if self._on_task is not None:
                self._on_task(task_id, f"Open folder {alias}")
            planned = self._live.plan_task(
                {
                    "taskId": task_id,
                    "goal": "open_folder",
                    "resourceId": resource_id,
                    "arguments": {},
                }
            )
            if "preview" not in planned:
                raise VoiceBridgeRefused("navigation_plan_refused")
            executed = self._live.execute_read({"taskId": task_id})
        except VoiceBridgeRefused as exc:
            return RouteResult(
                intent_id="navigation",
                kind=VoiceIntentKind.OPEN_REGISTERED_FOLDER,
                status=RouteStatus.UNAVAILABLE,
                detail=exc.reason,
            )
        except Exception:
            return RouteResult(
                intent_id="navigation",
                kind=VoiceIntentKind.OPEN_REGISTERED_FOLDER,
                status=RouteStatus.UNAVAILABLE,
                detail="navigation capability unavailable",
            )
        if executed.get("succeeded") is True:
            return RouteResult(
                intent_id="navigation",
                kind=VoiceIntentKind.OPEN_REGISTERED_FOLDER,
                status=RouteStatus.COMPLETED,
                detail=f"opened registered folder {alias}",
                task_id=task_id if isinstance(task_id, str) else None,
                evidence=("fs.open_folder verified",),
            )
        return RouteResult(
            intent_id="navigation",
            kind=VoiceIntentKind.OPEN_REGISTERED_FOLDER,
            status=RouteStatus.UNAVAILABLE,
            detail="navigation verifier did not confirm the folder opened",
            task_id=task_id if isinstance(task_id, str) else None,
        )

    def _match_root(self, query: str) -> RegisteredRootLike | tuple[str, ...] | None:
        """One registered root, an ambiguity tuple, or None.

        Matching accepts an exact alias or an exact folder name.  It never
        guesses: partial, fuzzy or substring matches are not enough to act.
        """
        text = query.strip().strip("\"'")
        if not text:
            return None
        try:
            roots = self._registry.known_roots()
        except Exception:
            return None
        exact = [r for r in roots if getattr(r, "alias", "") == text]
        if len(exact) == 1:
            return exact[0]
        if len(exact) > 1:
            return tuple(str(getattr(r, "alias", "")) for r in exact)
        named = [
            r for r in roots if getattr(getattr(r, "canonical_root", None), "name", "") == text
        ]
        if len(named) == 1:
            return named[0]
        if len(named) > 1:
            return tuple(
                str(getattr(getattr(r, "canonical_root", None), "name", "")) for r in named
            )
        return None


@runtime_checkable
class CodingInspectionCapability(Protocol):
    """The authenticated VS Code inspection surface (paired transport host)."""

    def context_sessions(self) -> dict[str, object]: ...

    def inspect_repository(self, session_id: str, root_id: str) -> dict[str, object]: ...


class ScopedCodingReviewPort:
    """Real code inspection through the scoped, consented review workflow.

    The request enters the existing authenticated VS Code companion path
    (pairing + explicit context authorization + reviewed evidence).  When
    any of those prerequisites is restricted the result is ``UNAVAILABLE``
    with the honest reason — never a fabricated inspection.
    """

    def __init__(self, coding: CodingInspectionCapability, registry: ResourceRegistryLike) -> None:
        self._coding = coding
        self._registry = registry

    def request_code_inspection(self, subject: str) -> RouteResult:
        kind = VoiceIntentKind.CODE_INSPECTION
        root = self._match_registered_root(subject)
        if root is None:
            return RouteResult(
                intent_id="code-inspection",
                kind=kind,
                status=RouteStatus.UNAVAILABLE,
                detail="no registered project matches the request",
            )
        try:
            sessions = self._coding.context_sessions()
        except Exception:
            sessions = {"status": "unavailable"}
        session_id = self._first_session_id(sessions)
        if session_id is None:
            return RouteResult(
                intent_id="code-inspection",
                kind=kind,
                status=RouteStatus.UNAVAILABLE,
                detail="vscode_companion_not_paired",
            )
        root_id = str(root.root_id)
        try:
            evidence = self._coding.inspect_repository(session_id, root_id)
        except Exception as exc:
            reason = getattr(exc, "args", [None])[0]
            detail = reason if isinstance(reason, str) else "inspection_unavailable"
            return RouteResult(
                intent_id="code-inspection",
                kind=kind,
                status=RouteStatus.UNAVAILABLE,
                detail=str(detail)[:256],
            )
        if evidence.get("status") == "unavailable":
            return RouteResult(
                intent_id="code-inspection",
                kind=kind,
                status=RouteStatus.UNAVAILABLE,
                detail=str(evidence.get("reason", "inspection_unavailable"))[:256],
            )
        return RouteResult(
            intent_id="code-inspection",
            kind=kind,
            status=RouteStatus.COMPLETED,
            detail="scoped repository inspection completed",
            evidence=("coding.repository.inspect verified",),
        )

    def _match_registered_root(self, subject: str) -> RegisteredRootLike | None:
        text = subject.strip().strip("\"'")
        if not text:
            return None
        try:
            roots = self._registry.known_roots()
        except Exception:
            return None
        for root in roots:
            name = str(getattr(root.canonical_root, "name", ""))
            if text in {root.alias, name}:
                return root
        return None

    @staticmethod
    def _first_session_id(sessions: dict[str, object]) -> str | None:
        listed = sessions.get("sessions")
        if isinstance(listed, list):
            for entry in listed:
                if isinstance(entry, dict):
                    candidate = entry.get("sessionId") or entry.get("session_id")
                    if isinstance(candidate, str) and candidate:
                        return candidate
        return None


class AuthoritativeTaskPort:
    """Safe interruption through the authoritative persistent task owner.

    Pause/stop/resume are delegated to the Phase 3 recovery mechanism (the
    same one the trusted desktop uses) over the persisted task store.  A
    missing task, an unavailable mechanism or an unverified outcome is
    reported exactly as such — never as a successful pause — and
    persistence failures are surfaced instead of suppressed.
    """

    #: Bounded registry of tasks observed through this channel.
    MAX_OBSERVED = 32

    def __init__(self, phase3: Phase3TaskControlLike, store: TaskStoreLike | None = None) -> None:
        self._phase3 = phase3
        self._store = store
        self._observed: list[tuple[str, str]] = []

    def observe_task(self, task_id: str, summary: str = "") -> None:
        """Record an authoritative task identity seen on this channel."""
        entry = (task_id, summary[:128])
        if entry in self._observed:
            return
        self._observed.append(entry)
        del self._observed[: -self.MAX_OBSERVED]

    def pause_task(self, task_hint: str) -> CancellationAck:
        return self._interrupt("pause", task_hint)

    def stop_task(self, task_hint: str) -> CancellationAck:
        return self._interrupt("stop", task_hint)

    def resume_task(self, task_hint: str) -> RouteResult:
        task_id = self._resolve_task_id(task_hint)
        if task_id is None:
            return RouteResult(
                intent_id="task-resume",
                kind=VoiceIntentKind.RESUME_TASK,
                status=RouteStatus.UNAVAILABLE,
                detail="no matching task",
            )
        try:
            result = self._phase3.resume_task({"taskId": task_id})
        except Exception:
            return RouteResult(
                intent_id="task-resume",
                kind=VoiceIntentKind.RESUME_TASK,
                status=RouteStatus.UNAVAILABLE,
                detail="task resume mechanism unavailable",
                task_id=task_id,
            )
        if isinstance(result, dict) and result.get("status") == "ready":
            return RouteResult(
                intent_id="task-resume",
                kind=VoiceIntentKind.RESUME_TASK,
                status=RouteStatus.COMPLETED,
                detail="task resumed through fresh planning",
                task_id=task_id,
            )
        reason = "resume_refused"
        if isinstance(result, dict):
            reason = str(result.get("reason", reason))[:256]
        return RouteResult(
            intent_id="task-resume",
            kind=VoiceIntentKind.RESUME_TASK,
            status=RouteStatus.UNAVAILABLE,
            detail=reason,
            task_id=task_id,
        )

    def _interrupt(self, action: str, task_hint: str) -> CancellationAck:
        requested = datetime.now(UTC)
        task_id = self._resolve_task_id(task_hint)
        if task_id is None:
            return self._ack(
                requested,
                CancellationOutcome.UNVERIFIED_OUTCOME,
                "no matching task",
            )
        method = "pause_task" if action == "pause" else "cancel_task"
        try:
            result = getattr(self._phase3, method)({"taskId": task_id})
        except Exception:
            return self._ack(
                requested,
                CancellationOutcome.RECOVERY_REQUIRED,
                "task interruption mechanism unavailable",
                task_id,
            )
        if not isinstance(result, dict) or result.get("status") != "ready":
            reason = "interruption_refused"
            if isinstance(result, dict):
                reason = str(result.get("reason", reason))[:256]
            return self._ack(requested, CancellationOutcome.UNVERIFIED_OUTCOME, reason, task_id)
        classification = str(result.get("classification", ""))
        reason = str(result.get("reason", ""))[:256]
        outcome = self._classify_outcome(classification, reason, action)
        return self._ack(requested, outcome, reason or classification, task_id)

    @staticmethod
    def _classify_outcome(classification: str, reason: str, action: str) -> CancellationOutcome:
        if classification == "SAFE_PRE_EFFECT_PAUSE" and reason in {"paused", ""}:
            return CancellationOutcome.TASK_SAFELY_PAUSED
        if classification == "SAFE_PRE_EFFECT_PAUSE" and action == "stop":
            return CancellationOutcome.TASK_CANCELLED
        if classification == "SAFE_PRE_EFFECT_PAUSE":
            # Paused but not for the requested reason: do not claim success.
            return CancellationOutcome.UNVERIFIED_OUTCOME
        if "partial" in classification.lower():
            return CancellationOutcome.PARTIAL_COMPLETION
        if "intervention" in classification.lower() or "recovery" in classification.lower():
            return CancellationOutcome.RECOVERY_REQUIRED
        return CancellationOutcome.UNVERIFIED_OUTCOME

    def _resolve_task_id(self, task_hint: str) -> str | None:
        text = task_hint.strip()
        if not text:
            return None
        for task_id, summary in self._observed:
            if text == task_id or text.lower() in summary.lower():
                return task_id
        if text.lower() in {"latest", "current", "the task", "running task", "batch"}:
            return self._observed[-1][0] if self._observed else None
        # An exact identifier is authoritative only when the persisted store
        # actually knows the task; anything else is honestly unresolvable.
        if self._store is not None and len(text) <= 64:
            try:
                self._store.get_task(UUID(text))
            except Exception:
                return None
            return text
        return None

    def newest_task(self) -> tuple[str, str] | None:
        return self._observed[-1] if self._observed else None

    def authoritative_state(self, task_id: str) -> dict[str, object] | None:
        """Verified state from the persisted store, or None (never invented)."""
        if self._store is None:
            return None
        try:
            task = self._store.get_task(UUID(task_id))
        except Exception:
            return None
        return {
            "taskId": str(getattr(task, "task_id", task_id)),
            "goal": str(getattr(task, "summary", ""))[:200],
            "state": str(getattr(getattr(task, "state", ""), "value", getattr(task, "state", ""))),
            "verified": True,
        }

    @staticmethod
    def _ack(
        requested: datetime,
        outcome: CancellationOutcome,
        detail: str,
        task_id: str | None = None,
    ) -> CancellationAck:
        return CancellationAck(
            ack_id=f"voice-task-{requested.strftime('%Y%m%d%H%M%S%f')}",
            scope=CancellationScope.TASK,
            outcome=outcome,
            requested_at=requested,
            acknowledged_at=datetime.now(UTC),
            task_id=task_id,
            detail=detail or None,
        )


#: Bounded inline wait for a conversational answer on the command path.
CONVERSATION_INLINE_WAIT_SECONDS = 2.5

# Bounded settlement deadline for coroutine shutdown verification.
SETTLE_TIMEOUT_SECONDS = 5.0
#: Bound for the pending/completed operation registries (item 4).
CONVERSATION_MAX_PENDING = 16
CONVERSATION_MAX_OPS = 32
#: Operation expiry: entries older than this are pruned (item 4).
CONVERSATION_OP_TTL_SECONDS = 600.0


@dataclass(frozen=True, slots=True)
class ConversationOperation:
    """One in-flight conversational inference operation (pollable).

    Operations are bound to the originating session and generation so a
    completion callback from a replaced session can never speak (item 4).
    """

    operation_id: str
    state: str  # "pending" | "completed" | "unavailable" | "cancelled"
    answer: str | None = None
    detail: str = ""
    session_id: str = ""
    generation: int = 0
    source_text: str = ""


@dataclass
class _Submission:
    """One admitted coroutine submission, queued or materialized.

    Tracking BOTH stages is required for deterministic settlement: a
    cancelled ``concurrent.futures.Future`` is never proof that the actual
    coroutine stopped (its ``run_coroutine_threadsafe`` callback may still
    be queued), and a materialized task must be cancelled AND awaited.
    """

    operation_id: str
    coro: Coroutine[Any, Any, str] | None
    future: concurrent.futures.Future[Any] | None = None
    task: asyncio.Task[Any] | None = None
    settled: bool = False


class VerifiedModelPort:
    """Conversational responses from the shared supervised model runtime.

    Production binding (blocker 1): voice and coding share ONE supervised
    model runtime (:class:`CodingModelRuntime` — a single llama.cpp server,
    lazily started under its verified manifest pin) and ONE inference
    ownership boundary: the transport host's managed event loop.  No second
    server, no unrelated event loops.  An injected gateway is accepted only
    for explicitly identified fixture/testing use.

    Execution: ``submit`` schedules inference on the shared loop and returns
    an operation id immediately; ``respond`` waits BOUNDED inline and the
    caller may then poll ``operation_result``.  A timeout RETAINS ownership
    of the pending future (it can still be cancelled) instead of silently
    dropping it.  Conversational context is bounded; ``cancel`` and
    ``reset_context`` are generation-safe.  Local model output is untrusted
    input: it is presented, never executed, and can never grant permissions
    or claim action completion.  With no verified gateway the port reports
    honest unavailable results and no provider/RSI fallback ever runs.
    """

    def __init__(
        self,
        gateway: object | None = None,
        *,
        runtime: object | None = None,
        loop: asyncio.AbstractEventLoop | None = None,
        max_context_messages: int = 8,
        timeout_seconds: float = 20.0,
        max_tokens: int = 256,
    ) -> None:
        self._gateway = gateway
        self._runtime = runtime
        self._max_context = max(2, max_context_messages)
        self._timeout = timeout_seconds
        self._max_tokens = min(max_tokens, 512)
        self._context: list[dict[str, str]] = []
        self._lock = threading.Lock()
        self._ops: dict[str, ConversationOperation] = {}
        self._op_times: dict[str, float] = {}
        self._op_order: list[str] = []
        self._futures: dict[str, concurrent.futures.Future[Any]] = {}
        self._pending: set[concurrent.futures.Future[Any]] = set()
        self._submissions: dict[str, _Submission] = {}
        self._closed = False
        self._owns_loop = False
        self._on_response: Callable[[str, ConversationOperation], None] | None = None
        self._ready = threading.Event()
        if loop is not None:
            self._loop: asyncio.AbstractEventLoop | None = loop
            self._thread: threading.Thread | None = None
            self._ready.set()
        elif gateway is not None or runtime is not None:
            self._thread = threading.Thread(
                target=self._thread_main, name="aether-inference-loop", daemon=True
            )
            self._thread.start()
            self._ready.wait(timeout=5.0)
        else:
            self._loop = None
            self._thread = None

    def _thread_main(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        self._owns_loop = True
        self._ready.set()
        loop.run_forever()
        # Backstop settlement (bounded): close() settles every registered
        # submission deterministically BEFORE stopping the loop; this covers
        # only the honest-unverified path.  Unmaterialized coroutines are
        # reclaimed outright (close() suppresses the never-awaited warning);
        # materialized tasks are cancelled and COLLECTED so the owned loop is
        # CLOSED, never abandoned.
        self._reclaim_unstarted_locked_free()
        pending = [task for task in asyncio.all_tasks(loop) if not task.done()]
        for task in pending:
            task.cancel()
        if pending:
            with contextlib.suppress(Exception):
                loop.run_until_complete(
                    asyncio.wait_for(
                        asyncio.gather(*pending, return_exceptions=True),
                        timeout=SETTLE_TIMEOUT_SECONDS,
                    )
                )
        loop.close()

    @property
    def source(self) -> str:
        """Identity of the bound model source (never guessed)."""
        if self._gateway is not None:
            return "injected-fixture"
        if self._runtime is not None:
            return "production-runtime"
        return "unbound"

    @property
    def available(self) -> bool:
        return (self._gateway is not None or self._runtime is not None) and not self._closed

    def reset_context(self) -> None:
        """Bounded conversational context reset (session replacement)."""
        with self._lock:
            self._context.clear()

    def _prune_ops(self) -> list[concurrent.futures.Future[Any]]:
        """Registry bound + expiry enforcement (caller holds the lock).

        Returns the expired futures so the CALLER cancels them AFTER
        releasing the lock: ``Future.cancel()`` invokes its synchronous done
        callbacks on the cancelling thread, and those callbacks acquire this
        lock - cancelling while holding it deadlocks (expiry settlement).
        """
        now = time.monotonic()
        expired: list[concurrent.futures.Future[Any]] = []
        for op_id in list(self._op_order):
            op = self._ops.get(op_id)
            if op is None:
                self._op_order.remove(op_id)
                self._op_times.pop(op_id, None)
                continue
            age = now - self._op_times.get(op_id, now)
            if age <= CONVERSATION_OP_TTL_SECONDS and len(self._op_order) < CONVERSATION_MAX_OPS:
                continue
            if op.state == "pending":
                if age <= CONVERSATION_OP_TTL_SECONDS:
                    # Bound reached with pending work: never silently drop
                    # an active future — leave it owned until it settles.
                    continue
                # Expiry: explicit cancellation retains ownership semantics.
                future = self._futures.get(op_id)
                if future is not None:
                    expired.append(future)
                self._ops[op_id] = ConversationOperation(
                    operation_id=op_id,
                    state="cancelled",
                    detail="operation expired",
                    session_id=op.session_id,
                    generation=op.generation,
                    source_text=op.source_text,
                )
                continue
            self._ops.pop(op_id, None)
            self._op_times.pop(op_id, None)
            self._op_order.remove(op_id)
        return expired

    def cancel_operation(self, operation_id: str) -> bool:
        """Cancel ONE exact operation identity (item 4/5)."""
        with self._lock:
            op = self._ops.get(operation_id)
            if op is None:
                return False
            if op.state != "pending":
                return op.state == "cancelled"
            self._ops[operation_id] = ConversationOperation(
                operation_id=operation_id,
                state="cancelled",
                detail="cancelled by request",
                session_id=op.session_id,
                generation=op.generation,
                source_text=op.source_text,
            )
            future = self._futures.get(operation_id)
        if future is not None:
            future.cancel()
        return True

    def cancel(self) -> None:
        """Cancel every outstanding inference operation (retained ownership)."""
        with self._lock:
            op_ids = [k for k, op in self._ops.items() if op.state == "pending"]
        for op_id in op_ids:
            self.cancel_operation(op_id)

    def _reclaim_unstarted(self, submissions: list[_Submission]) -> None:
        """Reclaim coroutines that never materialized as tasks (no warning)."""
        for entry in submissions:
            if not entry.settled and entry.task is None and entry.coro is not None:
                entry.coro.close()
                entry.settled = True

    def _reclaim_unstarted_locked_free(self) -> None:
        with self._lock:
            strays = [
                entry
                for entry in self._submissions.values()
                if not entry.settled and entry.task is None and entry.coro is not None
            ]
        self._reclaim_unstarted(strays)

    async def _settle_submissions(self, submissions: list[_Submission]) -> None:
        """Settle exactly THIS port's submissions; never unrelated loop tasks.

        This coroutine is scheduled AFTER every admitted submission callback
        (submission admission is closed under the same lock before the
        schedule, and ``call_soon_threadsafe`` callbacks run FIFO), so on its
        first step every admitted coroutine has already materialized its
        task: deterministic, with no sleep counting.  Each materialized task
        is cancelled AND awaited - a cancelled ``concurrent`` future alone is
        never treated as proof the coroutine stopped.
        """
        current = asyncio.current_task()
        tasks: list[asyncio.Task[Any]] = []
        for entry in submissions:
            task = entry.task
            if task is None or task is current:
                continue
            if not task.done():
                task.cancel()
                tasks.append(task)
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        for entry in submissions:
            entry.settled = True

    def close(self) -> None:
        """Deterministic settlement of this port's OWN submitted work.

        Submission admission is closed ATOMICALLY against shutdown: every
        coroutine registered before the gate closed - queued submissions as
        well as materialized tasks - is settled before the corresponding
        loop is closed (owned loops) or left running untouched (shared
        loops).  Unrelated tasks on a shared inference loop are never
        stopped or cancelled.  Settlement is BOUNDED; when it cannot be
        verified this raises instead of reporting a clean shutdown.
        """
        with self._lock:
            if self._closed:
                return
            self._closed = True
            loop = self._loop
            owns_loop = self._owns_loop
            thread = self._thread
            submissions = [entry for entry in self._submissions.values() if not entry.settled]
        # Mark-and-cancel every pending operation (futures are cancelled
        # OUTSIDE the lock: their done callbacks acquire it).
        self.cancel()
        if loop is None:
            self._reclaim_unstarted(submissions)
            self._loop = None
            return
        if not loop.is_running():
            # The loop already stopped: unmaterialized coroutines are still
            # reclaimed deterministically; materialized tasks cannot settle
            # and are reported honestly below.
            self._reclaim_unstarted(submissions)
            stuck = [
                entry for entry in submissions if entry.task is not None and not entry.task.done()
            ]
            self._loop = None
            if stuck:
                raise RuntimeError(
                    "coroutine_settlement_unverified: loop already stopped with "
                    f"{len(stuck)} materialized coroutine(s) unsettled"
                )
            return
        settlement = asyncio.run_coroutine_threadsafe(self._settle_submissions(submissions), loop)
        try:
            settlement.result(timeout=SETTLE_TIMEOUT_SECONDS)
        except Exception as exc:
            with contextlib.suppress(Exception):
                settlement.cancel()
            self._reclaim_unstarted(submissions)
            if owns_loop:
                self._force_stop_owned(loop, thread)
            self._loop = None
            raise RuntimeError(
                f"coroutine_settlement_unverified: {type(exc).__name__}: {exc}"
            ) from exc
        self._reclaim_unstarted(submissions)
        if owns_loop:
            self._force_stop_owned(loop, thread)
        self._loop = None

    def _force_stop_owned(
        self,
        loop: asyncio.AbstractEventLoop,
        thread: threading.Thread | None,
    ) -> None:
        loop.call_soon_threadsafe(loop.stop)
        if thread is not None:
            thread.join(timeout=2.0)
            if thread.is_alive():
                raise RuntimeError(
                    "coroutine_settlement_unverified: owned loop thread did not stop"
                )

    def submit(
        self,
        text: str,
        *,
        session_id: str = "",
        generation: int = 0,
    ) -> str | None:
        """Schedule conversational inference; return the operation id.

        Returns None when no verified gateway is bound (honest unavailable)
        or the bounded pending registry is full.  The operation is bound to
        the originating session and generation (item 4).
        """
        operation_id = str(uuid4())
        with self._lock:
            history = list(self._context[-self._max_context :])
        messages = [
            {
                "role": "system",
                "content": (
                    "AETHER local assistant. Answer briefly and factually. "
                    "You may not grant permissions or claim completed actions."
                ),
            },
            *history,
            {"role": "user", "content": text[:_MAX_TEXT]},
        ]
        expired: list[concurrent.futures.Future[Any]] = []
        admitted = False
        future: concurrent.futures.Future[Any] | None = None
        entry: _Submission | None = None

        async def run(submission: _Submission) -> str:
            # Exact identity binding: the materialized task is recorded here,
            # on its first step, so settlement can await the REAL coroutine.
            submission.task = asyncio.current_task()
            try:
                # Pre-start cancellation (Phase 5 Part B): a submission whose
                # future already settled while this coroutine waited for its
                # first loop turn performs NO inference work and settles
                # immediately on this path.
                if submission.future is not None and submission.future.done():
                    raise RuntimeError("operation cancelled")
                gateway = self._gateway
                if gateway is None and self._runtime is not None:
                    gateway = await self._runtime.gateway()  # type: ignore[attr-defined]
                if gateway is None:
                    raise RuntimeError("verified model runtime is not bound")
                generate = getattr(gateway, "generate_text", None)
                if not callable(generate):
                    raise RuntimeError("gateway does not provide generate_text")
                return str(await generate(messages, max_tokens=self._max_tokens) or "")
            finally:
                # The coroutine stops on every exit path (result, exception or
                # late post-cancellation completion): its registry entry is
                # settled and removed HERE, so ``_submissions`` is bounded by
                # LIVE owned work only and retains nothing after completion
                # (Phase 5 Part B WP3 - submission-registry retention).
                submission.settled = True
                with self._lock:
                    if self._submissions.get(operation_id) is submission:
                        self._submissions.pop(operation_id, None)

        # Atomic admission against shutdown: the submission is registered -
        # coroutine included - inside the SAME lock hold that checks the
        # closed gate, so close() either settles it or this call is refused;
        # there is no window where a queued coroutine is unowned.
        with self._lock:
            if self._closed:
                return None
            loop = self._loop
            if loop is None or not loop.is_running():
                return None
            expired = self._prune_ops()
            # Admission bounds UNSETTLED LIVE WORK (Phase 5 Part B): the
            # registry holds exactly the submissions whose coroutines have
            # not demonstrably stopped - including cancelled operations that
            # have not actually terminated - so a storm of cancel-and-resubmit
            # cannot exceed the bounded concurrency.
            if (
                sum(1 for entry in self._submissions.values() if not entry.settled)
                >= CONVERSATION_MAX_PENDING
            ):
                pass  # refused below after the lock: no operation admitted
            else:
                self._ops[operation_id] = ConversationOperation(
                    operation_id=operation_id,
                    state="pending",
                    session_id=session_id,
                    generation=generation,
                    source_text=text[:_MAX_TEXT],
                )
                self._op_times[operation_id] = time.monotonic()
                self._op_order.append(operation_id)
                entry = _Submission(operation_id=operation_id, coro=None)
                coro = run(entry)
                entry.coro = coro
                self._submissions[operation_id] = entry
                try:
                    future = asyncio.run_coroutine_threadsafe(coro, loop)
                except RuntimeError:
                    # The loop closed between the running check and the
                    # submission: close the coroutine explicitly or Python
                    # warns it was never awaited, and record an honest
                    # unavailable operation.
                    entry.settled = True
                    entry.coro = None
                    coro.close()
                    self._submissions.pop(operation_id, None)
                    self._ops[operation_id] = ConversationOperation(
                        operation_id=operation_id,
                        state="unavailable",
                        detail="model loop is shutting down",
                        session_id=session_id,
                        generation=generation,
                        source_text=text[:_MAX_TEXT],
                    )
                    self._op_times[operation_id] = time.monotonic()
                else:
                    entry.future = future
                    self._pending.add(future)
                    self._futures[operation_id] = future
                    admitted = True
        for stale in expired:
            stale.cancel()
        if not admitted or future is None:
            return None

        def _settle(done: concurrent.futures.Future[Any]) -> None:
            with self._lock:
                self._pending.discard(done)
                self._futures.pop(operation_id, None)
                current = self._ops.get(operation_id)
                submission = self._submissions.get(operation_id)
            if not done.cancelled() and submission is not None:
                # The coroutine ran to a real completion (value or exception):
                # it is settled.  A CANCELLED future proves nothing about the
                # coroutine itself - settlement verifies that separately.
                submission.settled = True
            # Stale-completion race (item 4): a cancelled/replaced operation
            # never receives a completion record and its result is dropped.
            if current is None or current.state != "pending":
                return
            if done.cancelled():
                settled: ConversationOperation = ConversationOperation(
                    operation_id=operation_id,
                    state="cancelled",
                    detail="cancelled",
                    session_id=session_id,
                    generation=generation,
                    source_text=text[:_MAX_TEXT],
                )
            elif done.exception() is not None:
                # P5-B05: the SPECIFIC bounded failure code (e.g.
                # runtime_version_mismatch) is preserved alongside its
                # canonical class; raw exception text never travels.
                failure = done.exception()
                specific = str(getattr(failure, "code", "") or "") or "runtime_unavailable"
                settled = ConversationOperation(
                    operation_id=operation_id,
                    state="unavailable",
                    detail=classify_runtime_failure(specific)
                    if specific == "runtime_unavailable"
                    else specific[:64],
                    session_id=session_id,
                    generation=generation,
                    source_text=text[:_MAX_TEXT],
                )
            else:
                answer = str(done.result() or "")[:_MAX_TEXT]
                settled = ConversationOperation(
                    operation_id=operation_id,
                    state="completed" if answer else "unavailable",
                    answer=answer or None,
                    detail="" if answer else "model returned no answer",
                    session_id=session_id,
                    generation=generation,
                    source_text=text[:_MAX_TEXT],
                )
                if answer:
                    with self._lock:
                        self._context.append({"role": "user", "content": text[:_MAX_TEXT]})
                        self._context.append({"role": "assistant", "content": answer})
                        if len(self._context) > self._max_context:
                            self._context = self._context[-self._max_context :]
            with self._lock:
                # Re-check under the lock: cancellation may have raced the
                # computation above; never overwrite a cancelled record.
                again = self._ops.get(operation_id)
                if again is not None and again.state == "cancelled":
                    return
                self._ops[operation_id] = settled
                self._op_times[operation_id] = time.monotonic()
            if self._on_response is not None:
                with contextlib.suppress(Exception):
                    self._on_response(operation_id, settled)

        future.add_done_callback(_settle)
        return operation_id

    def set_response_listener(
        self, listener: Callable[[str, ConversationOperation], None] | None
    ) -> None:
        """Register the async completion listener (display + synthesis)."""
        self._on_response = listener

    def operation_result(
        self, operation_id: str, *, wait_seconds: float = 0.0
    ) -> ConversationOperation | None:
        """Poll one operation; optionally wait bounded for its completion."""
        future: concurrent.futures.Future[Any] | None
        with self._lock:
            expired = self._prune_ops()
            current = self._ops.get(operation_id)
            future = self._futures.get(operation_id)
        for stale in expired:
            stale.cancel()
        if current is None:
            return None
        if current.state == "pending" and future is not None and wait_seconds > 0:
            with contextlib.suppress(Exception):
                future.result(timeout=wait_seconds)
            with self._lock:
                current = self._ops.get(operation_id)
        return current

    def respond(
        self, text: str, *, wait_seconds: float = CONVERSATION_INLINE_WAIT_SECONDS
    ) -> str | None:
        """Bounded conversational response; None keeps the caller responsive.

        Timeout does NOT drop the inference: ownership is retained in the
        operation registry and it can be cancelled or polled later.
        """
        operation_id = self.submit(text)
        if operation_id is None:
            return None
        outcome = self.operation_result(operation_id, wait_seconds=wait_seconds)
        if outcome is not None and outcome.state == "completed":
            return outcome.answer
        return None


# ---------------------------------------------------------------------------
# The channel-facing voice boundary
# ---------------------------------------------------------------------------


class VoiceBridge:
    """Validated, bounded voice operations for one authenticated channel."""

    def __init__(
        self,
        service: VoiceService,
        *,
        navigation: TrustedNavigationPort | None = None,
        coding: ScopedCodingReviewPort | None = None,
        tasks: AuthoritativeTaskPort | None = None,
        model: VerifiedModelPort | None = None,
    ) -> None:
        self._service = service
        self._model = model if model is not None else VerifiedModelPort(None)
        # Async conversational answers: presented ONCE (Sir), spoken through
        # the service, and retained for polling (blocker 4/5).
        self._model.set_response_listener(self._on_conversation_settled)
        self._conversation_results: dict[str, dict[str, object]] = {}
        self._conversation_meta: dict[str, tuple[str, int, float, str]] = {}
        # P5-N04: operation -> speech-job identity (truthful speech outcome).
        self._conversation_speech_jobs: dict[str, str] = {}
        # P5-N21 (P0-2): model operation -> recognition operation adopting
        # it.  Model inference and subsequent speech settle into the SAME
        # recognition lifecycle opened at the PTT release.
        self._conversation_adoptions: dict[str, str] = {}
        self._conversation_lock = threading.Lock()
        # Unified conversational boundary (item 4): typed input AND captured
        # informational requests reach the shared production model through
        # this one hook (see VoiceService._apply_routing).
        self._service.set_conversation_submit(self._submit_conversation)
        # Production composition must not fall back to synthetic doubles:
        # absent ports mean honest UNAVAILABLE results inside the gateway.
        from aether.voice.routing import VoiceActionGateway, VoiceActionPorts

        self._service._gateway = VoiceActionGateway(
            VoiceActionPorts(navigation=navigation, coding=coding, tasks=tasks)
        )
        self._navigation = navigation
        self._coding = coding
        self._tasks = tasks
        self._event_cursor = 0
        self._queued: list[dict[str, object]] = []
        self._closed = False
        self._session_id = f"voice-channel-{uuid4()}"

    # -- lifecycle -----------------------------------------------------

    def shutdown(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._queued.clear()
        with contextlib.suppress(Exception):
            self._service.shutdown()
        # Settle the conversation model port's OWN submitted coroutines
        # before the shared inference loop is closed by its owner.  This is
        # NOT suppressed: an unverified settlement is reported honestly
        # instead of being swallowed by cleanup.
        self._model.close()

    # -- request surface ----------------------------------------------

    @staticmethod
    def _component_kind(name: str) -> str:
        """Health-contract component classification (P5-N02)."""
        if "microphone" in name:
            return "microphone"
        if "output" in name or "playback" in name:
            return "audio_output"
        if name in {
            "intent_routing",
            "navigation_capability",
            "coding_review",
            "task_interruption",
            "local_model",
        }:
            return "capability"
        return "runtime"

    def health(self, payload: object) -> dict[str, object]:
        self._require(payload, set())
        components: list[dict[str, object]] = []
        for entry in self._service.runtime_health():
            if isinstance(entry, RuntimeHealth):
                components.append(
                    {
                        "component": entry.component,
                        # ONE validated health contract (P5-N02): the wire
                        # component field is `state` (matching the desktop
                        # VoiceRuntimeHealthView), plus an explicit kind
                        # classification and the bounded machine reason.
                        "state": entry.state.value,
                        "kind": self._component_kind(entry.component),
                        "reason": entry.reason.value if entry.reason is not None else None,
                        "detail": (entry.detail or "")[:256],
                    }
                )
        components.append(
            {
                "component": "intent_routing",
                "state": "AVAILABLE",
                "kind": "capability",
                "reason": None,
                "detail": "typed and voice share one validated boundary",
            }
        )
        components.append(
            {
                "component": "navigation_capability",
                "state": "AVAILABLE" if self._navigation else "UNAVAILABLE",
                "kind": "capability",
                "reason": None,
                "detail": "registered-root navigation via trusted verifier",
            }
        )
        components.append(
            {
                "component": "coding_review",
                "state": "AVAILABLE" if self._coding else "UNAVAILABLE",
                "kind": "capability",
                "reason": None,
                "detail": "scoped VS Code review workflow",
            }
        )
        components.append(
            {
                "component": "task_interruption",
                "state": "AVAILABLE" if self._tasks else "UNAVAILABLE",
                "kind": "capability",
                "reason": None,
                "detail": "authoritative persistent task lifecycle",
            }
        )
        components.append(
            {
                "component": "local_model",
                "state": "AVAILABLE" if self._model.available else "UNAVAILABLE",
                "kind": "capability",
                "reason": None,
                "detail": "verified model gateway bound"
                if self._model.available
                else "no verified model runtime configured",
            }
        )
        states = {str(c["state"]) for c in components}
        overall = "AVAILABLE" if "AVAILABLE" in states else "UNAVAILABLE"
        return {
            "status": overall.lower(),
            "components": components,
            "lifecycle": self._service.state.value,
            "microphone": self._service.permissions.state.value,
        }

    @staticmethod
    def _interval_evidence(value: object) -> int | None:
        """The ONE bounded capture-interval identity (P5-N15 P0-1).

        A JSON number: a positive integer in ``[1, 2**31-1]``.  The desktop
        PTT manager produces these identities; the protocol, this backend,
        the events and the tests all use this one representation - strings,
        booleans, zero, negatives and out-of-range values are refused.
        """
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, int):
            raise VoiceBridgeRefused("invalid_interval_id")
        if not 1 <= value <= 2**31 - 1:
            raise VoiceBridgeRefused("invalid_interval_id")
        return value

    @staticmethod
    def _follow_up_wire_value(value: float | int) -> float | int:
        """Response-boundary serialisation of the follow-up duration.

        The canonical JSON wire form of a whole-number duration is the JSON
        integer (6.0 -> 6) so the production TypeScript parser, whose numbers
        round-trip whole values as integers, verifies the frame byte-for-byte
        in the established canonical-byte/MAC checks.  Supported fractional
        durations are preserved (0.5 -> 0.5).  Internal duration semantics
        stay floating-point; only the wire representation of the response is
        normalised.
        """
        numeric = float(value)
        return int(numeric) if numeric.is_integer() else numeric

    def config_get(self, payload: object) -> dict[str, object]:
        self._require(payload, set())
        config = self._service.config
        return {
            "status": "ready",
            "config": {
                "wakePhrase": config.wake_phrase,
                "followUpWindowSeconds": self._follow_up_wire_value(
                    self._service.follow_up.window_seconds
                ),
                "followUpEnabled": self._service.follow_up.enabled,
                "resourcePolicy": config.resource_policy.value,
                "microphonePermission": self._service.permissions.state.value,
                "language": getattr(config, "stt_language", "en"),
                "doNotDisturb": self._service.do_not_disturb,
                "quietMode": self._service.quiet_mode,
                "pronunciation": dict(self._service.presentation.pronunciation()),
            },
        }

    def config_set(self, payload: object) -> dict[str, object]:
        allowed = {
            "wakePhrase",
            "followUpWindowSeconds",
            "followUpEnabled",
            "resourcePolicy",
            "quietMode",
            "doNotDisturb",
            "pronunciation",
        }
        data = self._require(payload, allowed, required=set())
        applied: dict[str, object] = {}
        wake = data.get("wakePhrase")
        if wake is not None:
            if not isinstance(wake, str) or not 2 <= len(wake) <= 64:
                raise VoiceBridgeRefused("invalid_wake_phrase")
            self._service.config = self._service.config.model_copy(update={"wake_phrase": wake})
            applied["wakePhrase"] = wake
        window = data.get("followUpWindowSeconds")
        follow = data.get("followUpEnabled")
        if window is not None and (
            not isinstance(window, (int, float)) or not 0.5 <= float(window) <= 60
        ):
            raise VoiceBridgeRefused("invalid_follow_up_window")
        if follow is not None and not isinstance(follow, bool):
            raise VoiceBridgeRefused("invalid_follow_up_enabled")
        if window is not None or follow is not None:
            # P5-N14 correction 3: the LIVE FollowUpWindowManager and the
            # authoritative configuration update as ONE step - the window
            # manager owns live windows; reconfiguration closes the current
            # window and the new bounds apply from the next one.  Readback
            # therefore represents actual operating state.
            next_window = (
                float(window)
                if window is not None
                else self._service.config.follow_up_window_seconds
            )
            next_enabled = (
                bool(follow) if follow is not None else self._service.follow_up.enabled
            )
            self._service.set_follow_up_runtime(
                enabled=next_enabled, window_seconds=next_window
            )
            if window is not None:
                applied["followUpWindowSeconds"] = self._follow_up_wire_value(window)
            if follow is not None:
                applied["followUpEnabled"] = bool(follow)
        policy = data.get("resourcePolicy")
        if policy is not None:
            if not isinstance(policy, str) or policy not in _VALID_POLICIES:
                raise VoiceBridgeRefused("invalid_resource_policy")
            # P5-N14 correction 2: the policy change is ACTUALLY APPLIED to
            # the runtime configuration - never reported without effect.
            self._service.config = self._service.config.model_copy(
                update={"resource_policy": VoiceResourcePolicy(policy)}
            )
            applied["resourcePolicy"] = policy
        if data.get("quietMode") is not None:
            self._service.set_quiet_mode(bool(data["quietMode"]))
            applied["quietMode"] = bool(data["quietMode"])
        if data.get("doNotDisturb") is not None:
            self._service.set_do_not_disturb(bool(data["doNotDisturb"]))
            applied["doNotDisturb"] = bool(data["doNotDisturb"])
        if data.get("pronunciation") is not None:
            # P5-N09: bounded owner pronunciation vocabulary (speech-only).
            value = data["pronunciation"]
            if not isinstance(value, dict) or len(value) > 32:
                raise VoiceBridgeRefused("invalid_pronunciation")
            for word, spoken in value.items():
                if (
                    not isinstance(word, str)
                    or not 1 <= len(word.strip()) <= 32
                    or not isinstance(spoken, str)
                    or not 1 <= len(spoken) <= 64
                    or any(ord(ch) < 32 for ch in spoken)
                ):
                    raise VoiceBridgeRefused("invalid_pronunciation")
            self._service.set_pronunciation(
                {str(k).strip().lower(): str(v) for k, v in value.items()}
            )
            applied["pronunciation"] = dict(self._service.presentation.pronunciation())
        return {"status": "ready", "applied": applied}

    def mic_authorize(self, payload: object) -> dict[str, object]:
        data = self._require(payload, {"scope", "deviceId"}, required=set())
        scope = data.get("scope", "microphone_capture")
        if scope != "microphone_capture":
            raise VoiceBridgeRefused("unsupported_permission_scope")
        device = data.get("deviceId")
        if device is not None and not isinstance(device, str):
            raise VoiceBridgeRefused("invalid_device")
        try:
            self._service.request_microphone_consent()
            session = self._service.enable_microphone(self._session_id, device_id=device)
        except VoiceServiceError as exc:
            return {
                "status": "unavailable",
                "reason": exc.failure.code.value
                if hasattr(exc.failure.code, "value")
                else str(exc.failure.code),
            }
        return {
            "status": "ready",
            "state": self._service.permissions.state.value,
            "sessionId": session.session_id,
            "scope": "microphone_capture",
        }

    def mic_revoke(self, payload: object) -> dict[str, object]:
        self._require(payload, set())
        # Revocation invalidates capture authority, stops the active stream,
        # discards pending audio and stops playback (VoiceService enforces
        # all four); this is not a Boolean flip.
        self._service.revoke_consent()
        self._service.disable_microphone()
        return {
            "status": "ready",
            "state": self._service.permissions.state.value,
            "scope": "microphone_capture",
            # P5-N15 (P0-3): device closure is reported truthfully - a
            # still-settling capture is never claimed as verified.
            "settled": self._service.last_capture_settlement,
        }

    def session_start(self, payload: object) -> dict[str, object]:
        data = self._require(payload, {"mode"}, required=set())
        mode = data.get("mode")
        if mode is not None and mode not in {"COMMAND", "DICTATION", "MIXED"}:
            raise VoiceBridgeRefused("invalid_mode")
        self._service.start()
        # Session identity only: typed interaction and notifications run under
        # it even with the microphone disabled.  Capture consent is a separate
        # explicit opt-in (``voice.mic.authorize``).
        session = self._service.open_session(self._session_id)
        return {
            "status": "ready",
            "state": self._service.state.value,
            "sessionId": str(session.session_id),
            "generation": self._service.generation,
        }

    def session_stop(self, payload: object) -> dict[str, object]:
        self._require(payload, set())
        self._service.revoke_consent()
        self._service.disable_microphone()
        return {"status": "ready", "state": self._service.state.value}

    def ptt_press(self, payload: object) -> dict[str, object]:
        data = self._require(payload, {"intervalId"}, required=set())
        interval = self._interval_evidence(data.get("intervalId"))
        self._service.ptt_press(interval)
        return {
            "status": "ready",
            "state": self._service.state.value,
            "intervalId": interval,
        }

    def ptt_release(self, payload: object) -> dict[str, object]:
        """Release PTT: recognition runs on the owned worker (item 1/3).

        The authenticated channel returns immediately; recognized text,
        assistant response and speech state are delivered through the
        bounded operation registry (``voice.conversation.result``).
        """
        data = self._require(payload, {"intervalId"}, required=set())
        interval = self._interval_evidence(data.get("intervalId"))
        service = self._service
        # P5-N15 (P0-2): capture-interval ownership.  A stale, duplicate,
        # mismatched or superseded release must not terminate or transcribe
        # a newer capture - and never opens a conversation operation.
        if (
            interval is not None
            and interval != service.capture_interval_id
            and not service.finalization_pending_for(interval)
        ):
            return {
                "status": "refused",
                "reason": "stale_interval",
                "processing": False,
                "operationId": None,
                "intervalId": interval,
                "transcription": None,
            }
        session = service.session
        generation = session.generation if session is not None else 0
        operation_id = self._open_operation(
            session.session_id if session is not None else self._session_id,
            generation,
            "recognition",
        )

        def on_settled(
            error: BaseException | None,
            details: dict[str, object] | None = None,
        ) -> None:
            self._settle_recognition(operation_id, error, details)

        try:
            service.ptt_release(interval_id=interval, wait=False, on_settled=on_settled)
        except VoiceServiceError as exc:
            with self._conversation_lock:
                # P5-N21 (P0-3): the structured failure code is part of the
                # bounded vocabulary - never a raw exception string.
                self._conversation_results[operation_id] = {
                    "status": "unavailable",
                    "state": "unavailable",
                    "text": None,
                    "response": None,
                    "speech": service.state.value,
                    "failureCode": (
                        exc.failure.code.value
                        if hasattr(exc.failure.code, "value")
                        else str(exc.failure.code)
                    ),
                    "detail": exc.failure.message[:256],
                }
            return {
                "status": "ready",
                "processing": False,
                "operationId": operation_id,
                "intervalId": interval,
                "transcription": None,
                "route": self._route_payload(service.last_route),
            }
        return {
            "status": "ready",
            "processing": True,
            "operationId": operation_id,
            "intervalId": interval,
            "transcription": None,
            "route": self._route_payload(service.last_route),
        }

    def ptt_cancel(self, payload: object) -> dict[str, object]:
        """Stop control: cancel CAPTURE and recognition, not merely speech.

        P5-N15 (P0-2): WITH an interval identity this is INTERVAL-SPECIFIC -
        it cancels only the capture interval it owns, and a stale, duplicate
        or superseded identity never terminates or transcribes a newer
        capture.  WITHOUT an identity this is the GLOBAL Stop: the distinct
        authority that intentionally cancels all applicable listening and
        speech (and privacy revocation keeps the same cancel-all scope).
        """
        data = self._require(payload, {"intervalId"}, required=set())
        interval = self._interval_evidence(data.get("intervalId"))
        if interval is not None:
            ack = self._service.ptt_cancel_interval(interval)
            if ack is None:
                # Stale/mismatched: the live capture is untouched.
                return {
                    "status": "ready",
                    "intervalId": interval,
                    "stale": True,
                    "reason": "stale_interval",
                    "cancellation": None,
                }
        else:
            ack = self._service.cancel_listening()
        return {
            "status": "ready",
            "intervalId": interval,
            "stale": False,
            "cancellation": self._ack_payload(ack),
        }

    def _submit_conversation(self, text: str, session_id: str, generation: int) -> str | None:
        """The ONE conversational boundary shared by typed and captured input."""
        if not self._model.available:
            return None
        return self._model.submit(text, session_id=session_id, generation=generation)

    def _prune_conversation_registry(self) -> None:
        """Bound + expiry for the completed/pending operation registry."""
        now = time.monotonic()
        for op_id, meta in list(self._conversation_meta.items()):
            _, _, created, _scope = meta
            entry = self._conversation_results.get(op_id)
            pending = entry is None or entry.get("state") == "pending"
            expired = now - created > CONVERSATION_OP_TTL_SECONDS
            over_bound = len(self._conversation_meta) >= CONVERSATION_MAX_OPS
            if pending:
                if not expired:
                    # Pending work is never silently dropped while fresh,
                    # even when the registry is full (ownership is retained).
                    continue
                with contextlib.suppress(Exception):
                    self._model.cancel_operation(op_id)
            elif not expired and not over_bound:
                continue
            self._conversation_meta.pop(op_id, None)
            self._conversation_results.pop(op_id, None)
            self._conversation_speech_jobs.pop(op_id, None)
            self._conversation_adoptions.pop(op_id, None)

    def _open_operation(self, session_id: str, generation: int, scope: str) -> str:
        operation_id = str(uuid4())
        with self._conversation_lock:
            self._prune_conversation_registry()
            self._conversation_meta[operation_id] = (
                session_id,
                generation,
                time.monotonic(),
                scope,
            )
            self._conversation_results[operation_id] = {
                "status": "ready",
                "state": "pending",
                "text": None,
                "response": None,
                "speech": self._service.state.value,
            }
        return operation_id

    def _settle_recognition(
        self,
        operation_id: str,
        error: BaseException | None,
        details: dict[str, object] | None = None,
    ) -> None:
        """Deliver recognized text, assistant response and speech state.

        Runs when the owned recognition worker settles (item 4): the payload
        is an authenticated bounded operation result polled through
        ``voice.conversation.result``.  A cancelled/replaced operation is
        never updated (stale-completion races are rejected).
        """
        service = self._service
        # P5-N22 (P0-4): THIS dispatch's details are authoritative - the
        # mutable global recognition/response fields can carry ANOTHER
        # operation's values and must not contaminate this settlement.
        details = details or {}
        transcript = details.get("transcript")
        route = details.get("route")
        with self._conversation_lock:
            meta = self._conversation_meta.get(operation_id)
            current = self._conversation_results.get(operation_id)
            if meta is None or current is None or current.get("state") != "pending":
                return
            session_id, generation, _, _ = meta
        live = service.session
        stale_result = isinstance(error, BaseException) and bool(getattr(error, "stale", False))
        if (
            stale_result
            or (
                live is not None
                and (live.session_id != session_id or live.generation != generation)
            )
            or (live is None and error is None)
        ):
            with self._conversation_lock:
                self._conversation_results[operation_id] = {
                    "status": "unavailable",
                    "state": "cancelled",
                    "text": transcript.text if transcript else None,
                    "response": None,
                    "speech": service.state.value,
                }
            return
        with self._conversation_lock:
            entry: dict[str, object] = {
                "status": "unavailable" if error is not None else "ready",
                "state": "unavailable" if error is not None else "completed",
                # P5-N21 (P0-2): a FAILED recognition adopts NOTHING from
                # the global service fields - a previous operation's
                # transcript or presented answer must never appear as this
                # operation's outcome (stale transcript/response adoption).
                "text": (transcript.text if transcript else None) if error is None else None,
                "response": (details.get("presented") if error is None else None),
                "route": VoiceBridge._route_payload(route)["route"],
                "speech": service.state.value,
            }
            if error is not None:
                # P5-N21 (P0-3): the STRUCTURED failure is authoritative.
                # VoiceServiceError/MicrophoneError carry ``.failure`` with a
                # bounded VoiceFailureCode; the model-runtime classifier is
                # NOT applied to voice failures (it collapsed every one of
                # them to ``runtime_unavailable``).  Cancellation and
                # internal failures stay distinguishable, and only bounded
                # codes/our own messages are ever recorded - never raw
                # exception strings.
                failure = getattr(error, "failure", None)
                code = getattr(failure, "code", None)
                if code is not None:
                    entry["failureCode"] = (
                        code.value if hasattr(code, "value") else str(code)
                    )
                    entry["detail"] = (
                        str(getattr(failure, "message", "") or "")[:64] or None
                    )
                elif type(error).__name__ == "CancelledError":
                    entry["failureCode"] = VoiceFailureCode.CANCELLED.value
                    entry["detail"] = None
                else:
                    entry["failureCode"] = VoiceFailureCode.INTERNAL_ERROR.value
                    entry["detail"] = None
            # No speech was scheduled on this path: report that honestly
            # instead of a lifecycle label that could imply speech state.
            entry["speech"] = None
            self._conversation_results[operation_id] = entry
            if error is None:
                # P5-N21 (P0-2): model inference and subsequent speech stay
                # linked to THIS recognition lifecycle.  When the routing
                # opened a conversation operation, its terminal outcome is
                # adopted into this recognition operation (the identity the
                # desktop polls); if it already settled, adopt immediately.
                conversation_op = service.last_recognition_conversation_op
                if conversation_op:
                    settled = self._conversation_results.get(conversation_op)
                    if (
                        settled is not None
                        and settled.get("state") not in (None, "pending")
                    ):
                        adopted = dict(settled)
                        adopted["responsePending"] = False
                        self._conversation_results[operation_id] = adopted
                        speech_job = self._conversation_speech_jobs.get(conversation_op)
                        if speech_job is not None:
                            self._conversation_speech_jobs[operation_id] = speech_job
                    else:
                        # The recognition settled but its conversation is
                        # still in flight: the entry stays PENDING (never
                        # 'completed' with an empty response) until the
                        # adopted operation settles.
                        entry["state"] = "pending"
                        entry["response"] = None
                        entry["responsePending"] = True
                        entry["adoptedOperationId"] = conversation_op
                        self._conversation_adoptions[conversation_op] = operation_id

    def _on_conversation_settled(self, operation_id: str, outcome: object) -> None:
        """Completion of one conversational inference operation.

        The answer is untrusted input: presented (canonical "Sir" form) and
        spoken as conversational speech; it never executes anything.  The
        result is bound to its originating session and generation: a
        replaced session or a cancelled operation is never spoken (item 4).
        """
        answer = getattr(outcome, "answer", None)
        state = getattr(outcome, "state", "")
        session_id = str(getattr(outcome, "session_id", "") or "")
        generation = int(getattr(outcome, "generation", 0) or 0)
        source_text = str(getattr(outcome, "source_text", "") or "")
        if state != "completed" or not answer:
            detail = str(getattr(outcome, "detail", "") or "")
            failure_code = classify_runtime_failure(detail)
            with self._conversation_lock:
                self._prune_conversation_registry()
                self._conversation_results[operation_id] = {
                    "status": "unavailable",
                    "state": state or "unavailable",
                    "text": source_text[:256] or None,
                    "response": self._service.present_conversational(
                        "the local model did not produce a conversational answer"
                    ),
                    # Model failure: no speech was attempted (P5-N04).
                    "speech": None,
                    # Bounded, sanitized observability (P5-B05): never raw
                    # stderr, prompts, keys or bootstrap data - only codes.
                    "failureCode": failure_code,
                    "detail": detail[:64] or None,
                }
                self._conversation_meta.setdefault(
                    operation_id, (session_id, generation, time.monotonic(), "conversation")
                )
                self._publish_to_adopters(operation_id)
            return
        # Revalidate against the LIVE session before presenting or speaking.
        live = self._service.session
        stale = session_id and (
            live is None or live.session_id != session_id or live.generation != generation
        )
        if stale:
            with self._conversation_lock:
                self._conversation_results[operation_id] = {
                    "status": "unavailable",
                    "state": "cancelled",
                    "text": source_text[:256] or None,
                    "response": None,
                    "speech": None,
                }
                self._conversation_meta.setdefault(
                    operation_id, (session_id, generation, time.monotonic(), "conversation")
                )
                self._publish_to_adopters(operation_id)
            return
        presented = self._service.present_conversational(str(answer))
        # Genuine conversational responses reach speech synthesis
        # (blocker 5), not only deterministic route messages.  Exactly ONE
        # canonical response string is displayed and spoken ("Sir").
        # Final admission at the speech scheduling boundary (item F): exact
        # session identity, operation identity and cancellation are
        # revalidated ATOMICALLY with the completion record, so a racing
        # exact-op cancellation or session replacement never speaks or
        # resurrects a stale result.
        with self._conversation_lock:
            live_now = self._service.session
            current = self._model.operation_result(operation_id)
            if (
                current is None
                or current.state != "completed"
                or live_now is None
                or live_now.session_id != session_id
                or live_now.generation != generation
            ):
                return
            # P5-N04: text completion is INDEPENDENT from speech completion.
            # The response is presented and recorded completed; speech is
            # scheduled without exception suppression, and its truthful
            # operation-bound outcome is reported alongside - never inferred,
            # never a lifecycle label, never a physical-audibility claim.
            try:
                speech_job = self._service.speak_presented(presented)
            except Exception as exc:  # speak_presented is total; belt only
                speech_job = None
                speech_view: dict[str, object] = {
                    "stage": "failed",
                    "outcome": "failed",
                    "failure": "scheduling_failed",
                    "detail": type(exc).__name__[:64],
                }
            else:
                if speech_job is not None:
                    self._conversation_speech_jobs[operation_id] = speech_job
                    speech_view = dict(self._service.speech_outcome(speech_job) or {
                        "stage": "scheduled",
                        "outcome": "pending",
                        "failure": None,
                        "detail": None,
                    })
                else:
                    speech_view = {
                        "stage": "not_scheduled",
                        "outcome": "none",
                        "failure": None,
                        "detail": "speech was not scheduled",
                    }
            self._conversation_results[operation_id] = {
                "status": "ready",
                "state": "completed",
                "text": source_text[:256] or None,
                "response": presented,
                "speech": speech_view,
            }
            self._conversation_meta.setdefault(
                operation_id, (session_id, generation, time.monotonic(), "conversation")
            )
            self._publish_to_adopters(operation_id)

    def _publish_to_adopters(self, operation_id: str) -> None:
        """P5-N21 (P0-2): settle a conversation outcome into the RECOGNITION
        operation that adopted it (the lifecycle the desktop polls).  The
        speech-job identity is shared so the live speech view refreshes
        under the recognition operation as well."""
        # NOTE: callers invoke this while ALREADY holding
        # ``self._conversation_lock`` (the original contract) - the lock is
        # not reentrant, so it is never re-acquired here.
        adopter = self._conversation_adoptions.pop(operation_id, None)
        if adopter is None:
            return
        entry = self._conversation_results.get(operation_id)
        if entry is None:
            return
        target = self._conversation_results.get(adopter)
        # P5-N22 (P0-4): the publication boundary REVALIDATES the adopter's
        # pending state and authority before copying the source outcome.
        # A cancelled, expired, replaced or privacy-invalidated operation
        # must NEVER be resurrected by a late source settlement.
        if target is None or target.get("state") != "pending":
            return
        meta = self._conversation_meta.get(adopter)
        live = self._service.session
        if meta is not None:
            if live is None:
                # No live session authority: the adopter's operation
                # authority (mic/session) is invalid or gone.
                return
            if meta[0] != live.session_id or meta[1] != live.generation:
                # Superseded session/generation: stale authority.
                return
        adopted = dict(entry)
        adopted["responsePending"] = False
        self._conversation_results[adopter] = adopted
        speech_job = self._conversation_speech_jobs.get(operation_id)
        if speech_job is not None:
            self._conversation_speech_jobs[adopter] = speech_job

    def conversation_status(self, payload: object) -> dict[str, object]:
        data = self._require(payload, {"operationId"}, required={"operationId"})
        operation_id = data["operationId"]
        if not isinstance(operation_id, str):
            raise VoiceBridgeRefused("invalid_operation")
        with self._conversation_lock:
            self._prune_conversation_registry()
            entry = self._conversation_results.get(operation_id)
        if entry is not None:
            return {
                "status": "ready",
                "operationId": operation_id,
                "state": entry.get("state", "pending"),
            }
        outcome = self._model.operation_result(operation_id)
        if outcome is None:
            raise VoiceBridgeRefused("unknown_operation")
        return {"status": "ready", "operationId": operation_id, "state": outcome.state}

    def conversation_result(self, payload: object) -> dict[str, object]:
        data = self._require(payload, {"operationId"}, required={"operationId"})
        operation_id = data["operationId"]
        if not isinstance(operation_id, str):
            raise VoiceBridgeRefused("invalid_operation")
        with self._conversation_lock:
            self._prune_conversation_registry()
            settled = self._conversation_results.get(operation_id)
            speech_job = self._conversation_speech_jobs.get(operation_id)
        if settled is not None:
            entry = dict(settled)
            # P5-N04: the speech view is refreshed from the LIVE outcome of
            # the operation's own speech job at every retrieval - synthesis,
            # playback and completion are reported truthfully as they settle.
            if speech_job is not None and isinstance(entry.get("speech"), dict):
                live = self._service.speech_outcome(speech_job)
                if live is not None:
                    entry["speech"] = live
            return entry
        outcome = self._model.operation_result(operation_id)
        if outcome is None:
            raise VoiceBridgeRefused("unknown_operation")
        return {"status": "ready", "operationId": operation_id, "state": outcome.state}

    def conversation_cancel(self, payload: object) -> dict[str, object]:
        data = self._require(payload, {"operationId"}, required={"operationId"})
        operation_id = data["operationId"]
        if not isinstance(operation_id, str):
            raise VoiceBridgeRefused("invalid_operation")
        # Exact operation identity (item 4/5): only the named operation is
        # cancelled; other pending work keeps its ownership.
        known = False
        with self._conversation_lock:
            known = (
                operation_id in self._conversation_meta
                or operation_id in self._conversation_results
            )
            current = self._conversation_results.get(operation_id)
            if current is not None and current.get("state") == "pending":
                self._conversation_results[operation_id] = {
                    **current,
                    "status": "unavailable",
                    "state": "cancelled",
                }
        # P5-N21 (P0-2): cancelling the recognition operation cancels the
        # model operation it adopted - one recognition lifecycle.
        model_op = operation_id
        with self._conversation_lock:
            for candidate, adopter in self._conversation_adoptions.items():
                if adopter == operation_id:
                    model_op = candidate
                    break
        cancelled = self._model.cancel_operation(model_op)
        if not known and not cancelled:
            raise VoiceBridgeRefused("unknown_operation")
        return {
            "status": "ready",
            "cancellation": {
                "ackId": str(uuid4()),
                "scope": "conversation",
                "outcome": "CANCELLATION_REQUESTED",
                "taskId": None,
                "detail": "conversational inference cancellation requested",
            },
        }

    def request_submit(self, payload: object) -> dict[str, object]:
        """Typed and voice requests enter the SAME validated boundary."""
        data = self._require(payload, {"text", "mode", "source"}, required={"text"})
        text = data["text"]
        if not isinstance(text, str) or not text.strip() or len(text) > _MAX_TEXT:
            raise VoiceBridgeRefused("invalid_text")
        source = data.get("source", "typed")
        if source not in {"typed", "voice", "summon"}:
            raise VoiceBridgeRefused("invalid_source")
        submission = self._submit_text(text, source=str(source))
        payload_out = self._submission_payload(submission)
        # UNIFIED conversational path (item 4): the model operation is opened
        # by VoiceService._apply_routing through ONE hook — identically for
        # typed input and for informational requests from captured frames.
        # Non-blocking (item 1): the command loop returns immediately and the
        # answer is polled via voice.conversation.result and spoken on
        # arrival exactly once (canonical "Sir" form).
        operation_id = self._service.last_conversation_operation
        if operation_id is not None:
            payload_out["responsePending"] = True
            payload_out["operationId"] = operation_id
            # WP4 (P5-N10): immediate visual acknowledgment, selected from
            # bounded phrase families (never model inference) and bound to
            # THIS exact operation.
            ack = self._service.pending_ack_text
            if ack:
                payload_out["ack"] = str(ack)[:200]
        elif submission.response:
            # P5-N06: deterministic outcomes (conversation fallback, status,
            # help, clarifications, refusals and capability refusals) carry
            # the ONE canonical response - the exact substantive content the
            # speech job speaks.  Displayed text and spoken content can never
            # disagree, and the desktop never sees an empty response.
            payload_out["response"] = submission.response
        return {"status": "ready", **payload_out}

    def transcript_submit(self, payload: object) -> dict[str, object]:
        """A transcript is untrusted evidence, never authorization."""
        data = self._require(
            payload,
            {"text", "confidence", "sessionId", "language"},
            required={"text"},
        )
        text = data["text"]
        if not isinstance(text, str) or not text.strip() or len(text) > _MAX_TEXT:
            raise VoiceBridgeRefused("invalid_text")
        confidence = data.get("confidence")
        if confidence is not None and (
            not isinstance(confidence, (int, float)) or not 0 <= float(confidence) <= 1
        ):
            raise VoiceBridgeRefused("invalid_confidence")
        submission = self._submit_text(text, source="voice", confidence=confidence)
        return {"status": "ready", **self._submission_payload(submission)}

    def speech_synthesize(self, payload: object) -> dict[str, object]:
        data = self._require(payload, {"text"}, required={"text"})
        text = data["text"]
        if not isinstance(text, str) or not text.strip() or len(text) > _MAX_TEXT:
            raise VoiceBridgeRefused("invalid_text")
        session = self._service.session
        if session is None:
            state = self._service.start()
            session = self._service.session
            if session is None:
                return {"status": "unavailable", "reason": f"voice_state_{state.value}"}
        self._service._speak(text, session)
        return {
            "status": "ready",
            "state": self._service.state.value,
            "generation": self._service.generation,
        }

    def speech_cancel(self, payload: object) -> dict[str, object]:
        self._require(payload, set())
        ack = self._service.interrupt_speech()
        return {"status": "ready", "cancellation": self._ack_payload(ack)}

    def events_drain(self, payload: object) -> dict[str, object]:
        data = self._require(payload, {"cursor"}, required=set())
        cursor = data.get("cursor", self._event_cursor)
        if not isinstance(cursor, int) or cursor < 0:
            raise VoiceBridgeRefused("invalid_cursor")
        events = self._service.events
        selected = events[cursor : cursor + _MAX_EVENTS_PER_DRAIN]
        wire = [
            {
                "seq": cursor + index,
                "kind": event.kind,
                "at": event.occurred_at.isoformat(),
                "detail": str(getattr(event, "detail", ""))[:256],
            }
            for index, event in enumerate(selected)
        ]
        return {
            "status": "ready",
            "events": wire,
            "cursor": cursor + len(wire),
            "hasMore": cursor + len(wire) < len(events),
        }

    def notify(self, payload: object) -> dict[str, object]:
        data = self._require(
            payload,
            {"level", "title", "body", "dedupeKey", "expiresInSeconds"},
            required={"level", "title"},
        )
        level = data["level"]
        if level not in {"SILENT", "NORMAL", "IMPORTANT", "CRITICAL"}:
            raise VoiceBridgeRefused("invalid_level")
        from aether.voice.notifications import NotificationLevel

        title = str(data["title"])[:200]
        body = str(data.get("body", ""))[:1000]
        dedupe = data.get("dedupeKey")
        decision = self._service.notify(
            NotificationLevel(str(level)),
            title,
            body,
            dedupe_key=str(dedupe)[:128] if dedupe is not None else title[:128],
        )
        return {
            "status": "ready",
            "presentation": decision.presentation.value,
            "reason": decision.reason[:256],
        }

    def task_pulse(self, payload: object) -> dict[str, object]:
        """Authoritative task state for the ambient Task Pulse surface.

        State is read from the persisted task store (verified events only —
        never invented percentages or timer-based completion).  A missing or
        unknown task is reported as such instead of a fabricated pulse.
        """
        data = self._require(payload, {"taskId"}, required=set())
        requested = data.get("taskId")
        if self._tasks is None:
            return {"status": "ready", "task": None, "note": "no task lifecycle bound"}
        task_id: str | None
        if isinstance(requested, str) and requested:
            task_id = requested
        else:
            newest = self._tasks.newest_task()
            task_id = newest[0] if newest else None
        if task_id is None:
            return {"status": "ready", "task": None, "note": "no tracked task"}
        state = self._tasks.authoritative_state(task_id)
        if state is None:
            return {
                "status": "ready",
                "task": None,
                "note": "task not found in the authoritative store",
            }
        return {"status": "ready", "task": {**state, "stale": False}}

    # -- helpers -------------------------------------------------------

    def _submit_text(
        self, text: str, *, source: str, confidence: float | None = None
    ) -> TextSubmission:
        from aether.voice.contracts import CommandMode

        try:
            return self._service.submit_text(
                text,
                session_id=self._session_id,
                source=source,
                mode=CommandMode.COMMAND,
                confidence=confidence,
            )
        except VoiceServiceError as exc:
            raise VoiceBridgeRefused(
                exc.failure.code.value
                if hasattr(exc.failure.code, "value")
                else str(exc.failure.code)
            ) from exc

    @staticmethod
    def _submission_payload(submission: TextSubmission) -> dict[str, object]:
        disposition = submission.disposition
        route = submission.route
        detail = str(submission.detail)[:256]
        prompt = submission.clarification_prompt
        out: dict[str, object] = {
            "disposition": str(getattr(disposition, "value", disposition)),
            "detail": detail,
        }
        if prompt:
            out["clarificationPrompt"] = str(prompt)[:256]
        if route is not None:
            out["route"] = VoiceBridge._route_payload(route)["route"]
        return out

    @staticmethod
    def _require(
        payload: object,
        allowed: set[str],
        *,
        required: set[str] | None = None,
    ) -> dict[str, object]:
        if not isinstance(payload, dict):
            raise VoiceBridgeRefused("invalid_request")
        if not set(payload) <= allowed:
            raise VoiceBridgeRefused("invalid_request")
        if required is not None and not required <= set(payload):
            raise VoiceBridgeRefused("invalid_request")
        return dict(payload)

    @staticmethod
    def _ack_payload(ack: CancellationAck | None) -> dict[str, object] | None:
        if ack is None:
            return None
        return {
            "ackId": ack.ack_id,
            "scope": ack.scope.value,
            "outcome": ack.outcome.value,
            "taskId": ack.task_id,
            "detail": (ack.detail or "")[:256],
        }

    @staticmethod
    def _transcription_payload(result: object | None) -> dict[str, object] | None:
        if result is None:
            return None
        text = getattr(result, "text", "")
        return {
            "text": str(text)[:_MAX_TEXT],
            "confidence": getattr(result, "confidence", None),
            "language": getattr(result, "language", None),
        }

    @staticmethod
    def _route_payload(result: RouteResult | None) -> dict[str, object]:
        if result is None:
            return {"route": None}
        return {
            "route": {
                "status": result.status.value,
                "detail": result.detail[:256],
                "taskId": result.task_id,
                "requiresTrustedApproval": result.requires_trusted_approval,
                "evidence": list(result.evidence)[:8],
                "kind": result.kind.value,
            }
        }


__all__ = [
    "VOICE_BRIDGE_VERSION",
    "AuthoritativeTaskPort",
    "CodingInspectionCapability",
    "LiveNavigationCapability",
    "ScopedCodingReviewPort",
    "TrustedNavigationPort",
    "VerifiedModelPort",
    "VoiceBridge",
    "VoiceBridgeRefused",
]
