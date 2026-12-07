"""Harness for the proposal-operation lifecycle (WP03 CP13, part C).

The proposal lifetime lives in ``_CodingTransportHost`` inside
``aether.channel.service``. It is driven by the authenticated coding
transport, which needs a paired extension. Rather than stand up a real
WebSocket for every assertion, these helpers run the *real* operation methods
on a *real* asyncio loop and replace only the two things that reach outside
the process:

* the model gateway (a controllable fake with a real ``generate_structured``),
* the extension bridge calls that would need a paired editor.

Everything under test - admission, capacity accounting, cancellation,
delivery, staleness, eviction, settlement - is the production code path.
"""

from __future__ import annotations

import asyncio
import contextlib
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID, uuid4

from aether.channel import service as service_module
from aether.channel.service import _CodingTransportHost
from aether.coding.contracts import CodingPatchProposal


class _FakeTransport:
    """Minimal stand-in for the paired coding transport."""

    def __init__(self) -> None:
        self.connected = True

    def session(self, session_id: str) -> Any:
        if not self.connected:
            raise RuntimeError("session unavailable")
        return _FakeExtensionSession(session_id)


@dataclass
class _FakeExtensionSession:
    session_id: str
    connected: bool = True
    workspace_id: str = "workspace-1"


class _FakeBridge:
    """Records scrubbing without needing evidence to exist."""

    def __init__(self) -> None:
        self.scrubbed: list[tuple[str, str]] = []
        self.discarded: list[tuple[str, tuple[str, ...]]] = []
        self.consume_calls = 0
        self.fresh = True
        self._listeners: list[Any] = []
        self._observation_listeners: list[Any] = []

    # -- freshness control ------------------------------------------------
    def context_for_proposal(
        self,
        session: Any,
        *,
        observation_id: str,
        observation_revision: int,
        observation_digest: str,
    ) -> Any:
        if not self.fresh or not self.connected(session):
            raise RuntimeError("context_not_authorized")
        return object()

    @staticmethod
    def connected(session: Any) -> bool:
        return bool(getattr(session, "connected", False))

    # -- evidence lifecycle ----------------------------------------------
    def consume_source_contexts(self, session: Any, refs: tuple[str, ...]) -> tuple[Any, ...]:
        self.consume_calls += 1
        return ()

    def discard_source_contexts(self, session_id: str, refs: tuple[str, ...]) -> None:
        if refs:
            self.discarded.append((session_id, tuple(refs)))

    def scrub_proposal_evidence(self, session_id: str, observation_id: str) -> None:
        self.scrubbed.append((session_id, observation_id))

    def add_session_clear_listener(self, listener: Any) -> None:
        self._listeners.append(listener)

    def add_observation_change_listener(self, listener: Any) -> None:
        self._observation_listeners.append(listener)


class _FakeAssistant:
    """Stands in for CodingAssistantService with controllable timing."""

    def __init__(self, store: Any, *, gate: threading.Event | None = None) -> None:
        self.store = store
        self.cancelled: list[tuple[str, str]] = []
        self.gate = gate
        self._post_images: dict[str, dict[str, bytes]] = {}

    async def propose(
        self,
        *,
        goal: str,
        session_id: str,
        evidence_raw: Any,
        include_source: bool,
        additional_sources: Any,
        repository_evidence: Any,
        context_is_current: Any,
        on_inference_start: Any,
    ) -> tuple[UUID, Any, str, str]:
        on_inference_start()
        if self.gate is not None:
            while self.gate.is_set():
                await asyncio.sleep(0.01)
        task = self.store.create_task(goal)
        # The real assistant persists a planned revision; settlement records
        # its identity, so the fake must supply a real one.
        plan_hash = "b" * 64
        self.store._connection.execute(
            "UPDATE tasks SET plan_revision = 1, plan_hash = ? WHERE id = ?",
            (plan_hash, str(task.task_id)),
        )
        self.store._connection.commit()
        self._post_images[str(task.task_id)] = {"file:x": b"proposed"}
        return task.task_id, object(), "explanation", "fake-model"

    def cancel_proposal(self, task_id: UUID, *, reason: str, operation_id: str) -> None:
        self.cancelled.append((str(task_id), reason))

    def take_post_images(self, task_id: UUID) -> dict[str, bytes]:
        return self._post_images.pop(str(task_id), {})

    @property
    def cancelled_count(self) -> int:
        return len(self.cancelled)


class _FakeGateway:
    def __init__(self, *, confirms_cancellation: bool = True) -> None:
        self.cancellation_is_confirmed = confirms_cancellation


@dataclass
class _FakeRuntime:
    gateway_value: Any

    async def gateway(self) -> Any:
        return self.gateway_value


@dataclass
class HostFixture:
    """A real ``_CodingTransportHost`` with outside edges replaced."""

    host: _CodingTransportHost
    loop: asyncio.AbstractEventLoop
    bridge: _FakeBridge
    store: Any
    assistant_factory: Any
    runtime: _FakeRuntime
    settings: dict[str, Any] = field(default_factory=dict)

    def start(self, **kwargs: Any) -> dict[str, object]:
        defaults: dict[str, Any] = {
            "owner_session_id": "code-session",
            "owner_channel_session_id": "channel-session",
            "owner_request_id": str(uuid4()),
            "goal": "apply_edit",
            "observation_id": "obs-1",
            "observation_revision": 1,
            "observation_digest": "d" * 64,
            "source_refs": ("source-a",),
            "repository_refs": (),
        }
        defaults.update(kwargs)
        return self.host.start_proposal_operation(**defaults)

    def status(self, operation_id: str) -> dict[str, object]:
        return self.host.proposal_operation_status(
            session_id="code-session",
            channel_session_id="channel-session",
            operation_id=operation_id,
        )

    def cancel(self, operation_id: str) -> dict[str, object]:
        return self.host.cancel_proposal_operation(
            session_id="code-session",
            channel_session_id="channel-session",
            operation_id=operation_id,
        )

    def take(self, operation_id: str) -> Any:
        return self.host.take_proposal_operation_result(
            session_id="code-session",
            channel_session_id="channel-session",
            operation_id=operation_id,
        )

    def operation(self, operation_id: str) -> Any:
        return self.host._proposal_operations[operation_id]

    def assistant_for(self, operation_id: str) -> _FakeAssistant | None:
        """The fake bound to an operation, via its retained `__self__`."""

        invalidator = self.host._proposal_operations[operation_id].invalidator
        return getattr(invalidator, "__self__", None)

    def drain(self, timeout: float = 5.0) -> None:
        async def settle() -> None:
            for operation in list(self.host._proposal_operations.values()):
                if operation.task is not None:
                    with contextlib.suppress(TimeoutError, asyncio.CancelledError):
                        await asyncio.wait_for(asyncio.shield(operation.task), timeout=timeout)

        self._run(settle())

    def _run(self, coroutine: Any) -> Any:
        return asyncio.run_coroutine_threadsafe(coroutine, self.loop).result(timeout=20)


_loop: asyncio.AbstractEventLoop | None = None
_loop_thread: threading.Thread | None = None


def _ensure_loop() -> asyncio.AbstractEventLoop:
    global _loop, _loop_thread
    if _loop is None or not _loop.is_running():
        ready = threading.Event()

        def run() -> None:
            global _loop
            _loop = asyncio.new_event_loop()
            asyncio.set_event_loop(_loop)
            _loop.call_soon(ready.set)
            _loop.run_forever()

        _loop_thread = threading.Thread(target=run, name="wp03-proposal-loop", daemon=True)
        _loop_thread.start()
        ready.wait(5)
    assert _loop is not None
    return _loop


@contextmanager
def proposal_host(
    store: Any,
    *,
    gate: threading.Event | None = None,
    confirms_cancellation: bool = True,
    assistant_kwargs: dict[str, Any] | None = None,
):
    """Yield a HostFixture and restore the patched seams afterwards."""

    loop = _ensure_loop()
    bridge = _FakeBridge()
    assistant_kwargs = assistant_kwargs or {}

    created: list[_FakeAssistant] = []

    def factory(*args: Any, **kwargs: Any) -> _FakeAssistant:
        assistant = _FakeAssistant(store, gate=gate, **assistant_kwargs)
        created.append(assistant)
        # Expose each assistant through the instance so a test can inspect the
        # one a specific operation used.
        factory.last = assistant  # type: ignore[attr-defined]
        return assistant

    original_assistant = service_module.CodingAssistantService
    host = _CodingTransportHost.__new__(_CodingTransportHost)
    host._fixture_model = False
    # Reproduce __init__ exactly except for the transport thread.
    host._bridge = bridge
    host._composition = _FakeComposition(store)
    host._model_runtime = _FakeRuntime(_FakeGateway(confirms_cancellation=confirms_cancellation))
    host._thread = threading.Thread(target=lambda: None, daemon=True)
    host._ready = threading.Event()
    host._ready.set()
    host._loop = loop
    host._transport = _FakeTransport()
    host._startup_error = None
    host._repository_inspections = {}
    host._authorized_repository_evidence = {}
    host._proposal_operations = {}
    host._provider_reservations = {}
    host._git_inspection_slots = None
    host._git_inspections_in_flight = set()

    service_module.CodingAssistantService = factory  # type: ignore[misc]
    try:
        fixture = HostFixture(
            host=host,
            loop=loop,
            bridge=bridge,
            store=store,
            assistant_factory=lambda: created[-1] if created else None,
            runtime=host._model_runtime,
        )
        yield fixture
    finally:
        service_module.CodingAssistantService = original_assistant  # type: ignore[misc]


@dataclass
class _FakeComposition:
    store: Any
    registry: Any = field(default_factory=object)
    narratives: Any = field(default_factory=object)

    def clock(self) -> Any:
        from datetime import UTC, datetime

        return datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)


__all__ = [
    "CodingPatchProposal",
    "HostFixture",
    "proposal_host",
]
