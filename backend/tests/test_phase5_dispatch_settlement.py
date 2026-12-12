"""Item E/F regression closure (Phase 5 Windows Part A assignment).

E: ``VerifiedModelPort`` coroutine settlement - submitted coroutines and
   cancellation tasks settle BEFORE the owned event loop closes; immediate
   cancellation and shutdown races leak no never-awaited coroutine.  The
   ``RuntimeWarning: coroutine ... was never awaited`` is treated as a TEST
   FAILURE in this coverage.

F: authority/cancellation linearization at the dispatch boundary - cancelled
   or revoked requests dispatch no new effects and no stale speech; exact
   operation identity and session freshness are revalidated at the speech
   scheduling boundary; microphone disable/consent revoke propagate
   cancellation to active workers.  Already-admitted effectful operations
   retain safe-checkpoint semantics.
"""

from __future__ import annotations

import asyncio
import contextlib
import gc
import threading
import time
import warnings
from datetime import UTC, datetime, timedelta

from aether.channel.voice_bridge import (
    CONVERSATION_MAX_PENDING,
    CONVERSATION_OP_TTL_SECONDS,
    ConversationOperation,
    VerifiedModelPort,
    VoiceBridge,
)
from aether.voice.audio.frames import AudioFrame, synth_silence, synth_tone
from aether.voice.audio.microphone import DisabledMicrophone
from aether.voice.audio.playback import PlaybackEngine, RecordingOutput
from aether.voice.audio.stt import SyntheticSTT
from aether.voice.audio.tts import SyntheticTTS
from aether.voice.audio.wake_word import DisabledWakeWord
from aether.voice.contracts import VoiceConfig
from aether.voice.permissions import MicrophonePermissionController
from aether.voice.routing import VoiceActionGateway, VoiceActionPorts
from aether.voice.service import VoiceService

_NOW = datetime(2026, 12, 8, 12, 0, 0, tzinfo=UTC)


class _FeedMicrophone:
    """Explicitly synthetic adapter double with the REAL read() interface."""

    def __init__(self, frames: list) -> None:
        self._frames = list(frames)
        self.opened = 0
        self.closed = 0

    def open(self, session_id: str, generation: int, *, device_id: str | None = None) -> None:
        self.opened += 1

    def read(self):
        return self._frames.pop(0) if self._frames else None

    def close(self) -> None:
        self.closed += 1


class _GatedSTT(SyntheticSTT):
    """Synthetic STT that blocks deterministically until released (item F)."""

    def __init__(self, release: threading.Event) -> None:
        super().__init__(default_transcript="what time is it")
        self.release = release
        self.started = threading.Event()

    def transcribe(self, segment, **kwargs):  # type: ignore[no-untyped-def]
        self.started.set()
        self.release.wait(timeout=10.0)
        return super().transcribe(segment, **kwargs)


class _ReleaseGate:
    """Thread-settable release gate awaited without polling (deterministic)."""

    def __init__(self) -> None:
        self._flag = threading.Event()
        self._waiters: list[tuple[asyncio.AbstractEventLoop, asyncio.Event]] = []

    def is_set(self) -> bool:
        return self._flag.is_set()

    def set(self) -> None:
        self._flag.set()
        for loop, wake in list(self._waiters):
            loop.call_soon_threadsafe(wake.set)

    def wait(self, timeout: float | None = None) -> bool:
        return self._flag.wait(timeout=timeout)

    async def wait_async(self) -> None:
        if self._flag.is_set():
            return
        loop = asyncio.get_running_loop()
        wake = asyncio.Event()
        self._waiters.append((loop, wake))
        try:
            await wake.wait()
        finally:
            self._waiters.remove((loop, wake))


class _HangingGateway:
    """Protocol-CONFORMANT hanging generation with deterministic gates.

    The REAL ``ModelGateway.generate_text`` receives ``messages`` as a
    POSITIONAL argument and ``max_tokens`` as a KEYWORD argument; a double
    accepting only ``**kwargs`` raises an immediate TypeError instead of
    establishing a cancellable pending generation (the regression this file
    guards).  Cancellation is prompt at the awaited gate.
    """

    def __init__(self) -> None:
        self.calls: list[tuple[list[dict[str, str]], int]] = []
        self.release = _ReleaseGate()
        self.started = threading.Event()

    async def generate_text(self, messages: list[dict[str, str]], *, max_tokens: int) -> str:
        self.calls.append((list(messages), max_tokens))
        self.started.set()
        await self.release.wait_async()
        return "a model answer"


class _LateCompletionGateway(_HangingGateway):
    """Generation that COMPLETES even after cancellation (late completion)."""

    def __init__(self) -> None:
        super().__init__()
        self.completed = threading.Event()

    async def generate_text(self, messages: list[dict[str, str]], *, max_tokens: int) -> str:
        self.calls.append((list(messages), max_tokens))
        self.started.set()
        while not self.release.is_set():
            try:
                await self.release.wait_async()
            except asyncio.CancelledError:
                # Swallow cancellation deterministically: this coroutine
                # demonstrably CONTINUES after its future was cancelled and
                # completes late - a cancelled future is not proof it stopped.
                continue
        self.completed.set()
        return "late answer"


class _InstantGateway:
    """Protocol-conformant immediate generation (completion-race half)."""

    def __init__(self, answer: str = "an instant answer") -> None:
        self.answer = answer
        self.started = threading.Event()

    async def generate_text(self, messages: list[dict[str, str]], *, max_tokens: int) -> str:
        self.started.set()
        return self.answer


class _LoopBlock:
    """Deterministic barrier: BLOCKS the loop thread until released.

    While this task is entered, no queued callback on that loop can run, so
    a submission made behind it is provably not yet materialized.  This is a
    barrier, never a sleep count.
    """

    def __init__(self) -> None:
        self.gate = threading.Event()
        self.entered = threading.Event()

    async def block(self) -> str:
        self.entered.set()
        self.gate.wait(timeout=10.0)
        return "released"


class _CountingModel:
    """Model double that counts submissions (never runs inference)."""

    def __init__(self) -> None:
        self.submit_calls: list[tuple[str, int]] = []
        self.cancels = 0

    def submit(self, text: str, *, session_id: str = "", generation: int = 0) -> str:
        self.submit_calls.append((session_id, generation))
        return "op-1"

    def cancel_operation(self, operation_id: str) -> bool:
        self.cancels += 1
        return True

    def operation_result(self, operation_id: str, *, wait_seconds: float = 0.0):
        return None

    def cancel(self) -> int:
        self.cancels += 1
        return 0

    def shutdown(self) -> bool:
        return True


@contextlib.contextmanager
def _no_unawaited_coroutines():
    """Fail the test if a submitted coroutine is ever leaked (item E)."""
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        yield caught
        gc.collect()
    leaked = [
        w
        for w in caught
        if issubclass(w.category, RuntimeWarning)
        and (
            "never awaited" in str(w.message) or "was destroyed but it is pending" in str(w.message)
        )
    ]
    assert leaked == [], f"coroutine leak detected: {[str(w.message) for w in leaked]}"


def _owned_port(gateway: object) -> VerifiedModelPort:
    """Construct a port with its OWNED loop (must happen off the main thread)."""
    holder: dict[str, VerifiedModelPort] = {}

    def _build() -> None:
        holder["port"] = VerifiedModelPort(gateway)

    thread = threading.Thread(target=_build, daemon=True)
    thread.start()
    thread.join(timeout=5.0)
    assert "port" in holder
    return holder["port"]


def _voice(
    *,
    stt: SyntheticSTT | None = None,
    model: _CountingModel | None = None,
    microphone=None,
    tts=None,
    output=None,
):
    clock_now = lambda: _NOW  # noqa: E731
    service = VoiceService(
        VoiceConfig(),
        microphone=microphone if microphone is not None else DisabledMicrophone(),
        wake_word=DisabledWakeWord(),
        stt=stt if stt is not None else SyntheticSTT(default_transcript="what time is it"),
        tts=tts if tts is not None else SyntheticTTS(),
        playback=PlaybackEngine(output=output if output is not None else RecordingOutput()),
        permissions=MicrophonePermissionController(clock=clock_now),
        gateway=VoiceActionGateway(VoiceActionPorts()),
        acquire_frames=False,
        clock=clock_now,
    )
    if model is not None:
        service._conversation_submit = (  # type: ignore[attr-defined]
            lambda text, session_id, generation: model.submit(
                text, session_id=session_id, generation=generation
            )
        )
    return service


# ---------------------------------------------------------------------------
# E: coroutine settlement across immediate cancellation and shutdown.
# ---------------------------------------------------------------------------


def _shared_loop() -> tuple[asyncio.AbstractEventLoop, threading.Thread]:
    """A managed shared inference loop running in its own thread."""
    loop = asyncio.new_event_loop()
    ready = threading.Event()

    def _run() -> None:
        asyncio.set_event_loop(loop)
        ready.set()
        loop.run_forever()

    thread = threading.Thread(target=_run, daemon=True)
    thread.start()
    assert ready.wait(timeout=5.0)
    return loop, thread


def test_immediate_cancellation_settles_without_coroutine_warning() -> None:
    # Regression (item 1): the double conforms to the REAL ModelGateway
    # protocol and the test establishes an ACTUAL cancellable pending
    # generation via the gateway's started event - never a racing TypeError.
    with _no_unawaited_coroutines():
        gateway = _HangingGateway()
        port = _owned_port(gateway)
        try:
            operation_id = port.submit("hello", session_id="s", generation=1)
            assert operation_id is not None
            assert gateway.started.wait(timeout=5.0), "generation never began"
            assert len(gateway.calls) == 1
            messages, max_tokens = gateway.calls[0]
            assert messages[-1]["content"] == "hello"
            assert isinstance(max_tokens, int) and max_tokens > 0
            assert port.cancel_operation(operation_id) is True
            outcome = port.operation_result(operation_id)
            assert outcome is not None and outcome.state == "cancelled"
        finally:
            port.close()
    assert port.available is False


def test_cancellation_before_coroutine_execution_settles_cleanly() -> None:
    # Scenario 1: cancellation BEFORE the coroutine begins execution - issued
    # while the submission is provably still queued.  The loop thread is
    # deterministically blocked, so the submission callback cannot run before
    # the cancellation is recorded.  (CPython chains the task cancellation
    # through call_soon_threadsafe, so the coroutine may reach its first
    # suspension before the cancellation lands there; in every ordering the
    # request settles CANCELLED with no answer and no completed record.)
    with _no_unawaited_coroutines():
        loop, thread = _shared_loop()
        barrier = _LoopBlock()
        gateway = _HangingGateway()
        port: VerifiedModelPort | None = None
        try:
            blocker = asyncio.run_coroutine_threadsafe(barrier.block(), loop)
            assert barrier.entered.wait(timeout=5.0), "loop barrier never engaged"
            port = VerifiedModelPort(gateway, loop=loop)
            operation_id = port.submit("hello", session_id="s", generation=1)
            assert operation_id is not None
            assert port.cancel_operation(operation_id) is True
            outcome = port.operation_result(operation_id)
            assert outcome is not None and outcome.state == "cancelled"
            assert outcome.answer is None
            assert outcome.detail == "cancelled by request"
            # Only now may the loop process the queued submission callback.
            barrier.gate.set()
            assert blocker.result(timeout=5.0) == "released"
            final = port.operation_result(operation_id, wait_seconds=2.0)
            assert final is not None and final.state == "cancelled"
            assert final.answer is None, "cancelled request produced an answer"
            assert gateway.release.is_set() is False
        finally:
            barrier.gate.set()
            if port is not None:
                port.close()
            loop.call_soon_threadsafe(loop.stop)
            thread.join(timeout=5.0)
            loop.close()


def test_completion_racing_cancellation_never_overwrites_cancellation() -> None:
    # Scenario 3: both deterministic orderings of the race.  (a) cancellation
    # first: the LATE completion must never overwrite the cancelled record;
    # (b) completion first: a later cancel is refused for the exact identity.
    with _no_unawaited_coroutines():
        gateway = _LateCompletionGateway()
        instant = _InstantGateway()
        port = _owned_port(gateway)
        port2 = _owned_port(instant)
        try:
            operation_id = port.submit("hello", session_id="s", generation=1)
            assert operation_id is not None and gateway.started.wait(timeout=5.0)
            assert port.cancel_operation(operation_id) is True
            gateway.release.set()
            assert gateway.completed.wait(timeout=5.0), "late completion never landed"
            outcome = port.operation_result(operation_id, wait_seconds=1.0)
            assert outcome is not None and outcome.state == "cancelled", (
                "late completion overwrote the cancellation record"
            )
            op2 = port2.submit("hi", session_id="s", generation=1)
            assert op2 is not None
            outcome2 = port2.operation_result(op2, wait_seconds=5.0)
            assert outcome2 is not None and outcome2.state == "completed"
            assert port2.cancel_operation(op2) is False
        finally:
            port.close()
            port2.close()


def test_shutdown_settles_submitted_coroutines_before_loop_close() -> None:
    with _no_unawaited_coroutines():
        port = _owned_port(_HangingGateway())
        owned_loop = port._loop
        try:
            operation_id = port.submit("hello", session_id="s", generation=1)
            assert operation_id is not None
            # Shutdown races the in-flight generation deterministically.
            port.close()
            outcome = port.operation_result(operation_id)
            assert outcome is None or outcome.state != "completed"
            assert port._loop is None
            assert owned_loop is not None and owned_loop.is_closed()
        finally:
            port.close()
    assert port.available is False


def test_submit_after_shutdown_is_deterministically_unavailable() -> None:
    with _no_unawaited_coroutines():
        port = _owned_port(_HangingGateway())
        try:
            port.close()
            assert port.submit("hello", session_id="s", generation=1) is None
            assert port.submit("hello", session_id="s", generation=1) is None
        finally:
            port.close()
    assert port.available is False


def test_shared_loop_port_close_leaves_shared_loop_running() -> None:
    with _no_unawaited_coroutines():
        loop, thread = _shared_loop()
        port: VerifiedModelPort | None = None
        try:
            port = VerifiedModelPort(_HangingGateway(), loop=loop)
            assert port.submit("hello", session_id="s", generation=1) is not None
            port.close()  # shared loop: never stopped by the port
            assert loop.is_running()
        finally:
            if port is not None:
                port.close()
            loop.call_soon_threadsafe(loop.stop)
            thread.join(timeout=5.0)
            assert not thread.is_alive()
            for task in list(asyncio.all_tasks(loop)):
                task.cancel()
            loop.close()
    assert port is not None and port.available is False


def test_shared_loop_settlement_leaves_unrelated_tasks_operational() -> None:
    # Scenario 5: settling this port's OWN work never stops or cancels
    # unrelated tasks on the shared inference loop.
    with _no_unawaited_coroutines():
        loop, thread = _shared_loop()
        unrelated_release = asyncio.Event()

        async def _unrelated() -> str:
            await unrelated_release.wait()
            return "unrelated-done"

        keepalive = asyncio.run_coroutine_threadsafe(_unrelated(), loop)
        gateway = _HangingGateway()
        port: VerifiedModelPort | None = None
        try:
            port = VerifiedModelPort(gateway, loop=loop)
            op1 = port.submit("one", session_id="s", generation=1)
            op2 = port.submit("two", session_id="s", generation=2)
            assert op1 is not None and op2 is not None
            assert gateway.started.wait(timeout=5.0)
            port.close()
            assert port.available is False
            for operation_id in (op1, op2):
                outcome = port.operation_result(operation_id)
                assert outcome is not None and outcome.state == "cancelled"
            assert keepalive.done() is False, "unrelated task was disturbed"
            loop.call_soon_threadsafe(unrelated_release.set)
            assert keepalive.result(timeout=5.0) == "unrelated-done"
        finally:
            loop.call_soon_threadsafe(unrelated_release.set)
            with contextlib.suppress(Exception):
                keepalive.result(timeout=5.0)
            if port is not None:
                port.close()
            loop.call_soon_threadsafe(loop.stop)
            thread.join(timeout=5.0)
            loop.close()


def test_owned_loop_settlement_and_verified_closure() -> None:
    # Scenario 6: owned-loop settlement closes the loop only after every
    # submitted coroutine is verified settled.
    with _no_unawaited_coroutines():
        gateway = _HangingGateway()
        port = _owned_port(gateway)
        owned_loop = port._loop
        assert owned_loop is not None
        ids: list[str] = []
        try:
            for index in range(3):
                operation_id = port.submit(f"q{index}", session_id="s", generation=1)
                assert operation_id is not None
                ids.append(operation_id)
            assert gateway.started.wait(timeout=5.0)
            port.close()
            assert port.available is False
            for operation_id in ids:
                outcome = port.operation_result(operation_id)
                assert outcome is not None
                assert outcome.state != "pending"
                assert outcome.state in {"cancelled", "completed", "unavailable"}
            assert port._loop is None
            assert owned_loop.is_closed(), "owned loop must close after verified settlement"
        finally:
            port.close()


def test_expired_operation_cancellation_without_deadlock() -> None:
    # Scenario 7: expiry cancels the exact operation identity without ever
    # calling Future.cancel() under the lock its done callback acquires.
    #
    # Deterministic fixture: the expired operation's RECORDED submission
    # timestamp is backdated, under the registry lock, to strictly older
    # than the ACTUAL configured expiry TTL plus a positive margin - the
    # expiry comparison is then decided by the fixture, never by clock
    # resolution or thread scheduling.  A second, UNEXPIRED operation proves
    # the pending-preserving side of the same production comparison.
    with _no_unawaited_coroutines():
        gateway = _HangingGateway()
        port = _owned_port(gateway)
        try:
            expired_id = port.submit("hello", session_id="s", generation=1)
            assert expired_id is not None and gateway.started.wait(timeout=5.0)
            fresh_id = port.submit("still young", session_id="s", generation=2)
            assert fresh_id is not None
            ttl = CONVERSATION_OP_TTL_SECONDS
            margin = 10.0
            with port._lock:
                port._op_times[expired_id] = time.monotonic() - (ttl + margin)
            holder: dict[str, object] = {}

            def _poll() -> None:
                holder["outcome"] = port.operation_result(expired_id)

            worker = threading.Thread(target=_poll, daemon=True)
            worker.start()
            worker.join(timeout=5.0)
            assert not worker.is_alive(), (
                "expiry cancellation deadlocked: Future.cancel() ran under the "
                "lock its synchronous done callback acquires"
            )
            outcome = holder.get("outcome")
            assert isinstance(outcome, ConversationOperation)
            assert outcome.state == "cancelled"
            assert outcome.detail == "operation expired"
            # Already-cancelled identity: an idempotent successful answer.
            assert port.cancel_operation(expired_id) is True
            # The UNEXPIRED side of the same production comparison: a young
            # operation remains pending and is undisturbed by the idempotent
            # cancel above.  Observed last on purpose - registry-bound
            # hygiene retires aged SETTLED records on later registry passes,
            # after the exact-identity assertions immediately above.
            fresh = port.operation_result(fresh_id)
            assert fresh is not None and fresh.state == "pending"
        finally:
            port.close()


def test_no_leaked_never_awaited_or_pending_task_warnings_under_load() -> None:
    # Scenario 8: settlement load across OWNED and SHARED loops leaks no
    # never-awaited coroutine and no destroyed-pending task (either is a
    # failure for the whole test).
    with _no_unawaited_coroutines() as caught:
        for _ in range(3):
            port = _owned_port(_HangingGateway())
            try:
                for index in range(4):
                    assert port.submit(f"q{index}", session_id="s", generation=1) is not None
            finally:
                port.close()
        for _ in range(3):
            loop, thread = _shared_loop()
            port = None
            try:
                port = VerifiedModelPort(_HangingGateway(), loop=loop)
                for index in range(4):
                    assert port.submit(f"q{index}", session_id="s", generation=1) is not None
            finally:
                if port is not None:
                    port.close()
                loop.call_soon_threadsafe(loop.stop)
                thread.join(timeout=5.0)
                loop.close()
        gc.collect()
    leaks = [
        w
        for w in caught
        if "never awaited" in str(w.message) or "was destroyed but it is pending" in str(w.message)
    ]
    assert leaks == [], f"leaked work detected: {[str(w.message) for w in leaks]}"


def test_unverified_settlement_is_reported_honestly(monkeypatch) -> None:
    # A loop jammed by an uncancellable synchronous block cannot settle this
    # port's work; close() must REPORT the unverified shutdown within its
    # bounded deadline instead of reporting a clean one.
    with _no_unawaited_coroutines():
        monkeypatch.setattr("aether.channel.voice_bridge.SETTLE_TIMEOUT_SECONDS", 0.5)
        loop, thread = _shared_loop()
        barrier = _LoopBlock()
        gateway = _HangingGateway()
        port: VerifiedModelPort | None = None
        try:
            blocker = asyncio.run_coroutine_threadsafe(barrier.block(), loop)
            assert barrier.entered.wait(timeout=5.0), "loop barrier never engaged"
            port = VerifiedModelPort(gateway, loop=loop)
            operation_id = port.submit("hello", session_id="s", generation=1)
            assert operation_id is not None
            raised: list[BaseException] = []
            try:
                port.close()
            except RuntimeError as exc:
                raised.append(exc)
            assert raised, "close() claimed a verified settlement while the loop was jammed"
            assert "coroutine_settlement_unverified" in str(raised[0])
        finally:
            barrier.gate.set()
            if port is not None:
                port.close()
            with contextlib.suppress(Exception):
                blocker.result(timeout=5.0)
            loop.call_soon_threadsafe(loop.stop)
            thread.join(timeout=5.0)
            loop.close()


def test_concurrent_submit_cancel_close_storm_leaks_no_coroutine() -> None:
    # Scenario 4: submission racing shutdown - every admitted operation
    # settles to a terminal record and nothing is leaked or dropped.
    with _no_unawaited_coroutines():
        port = _owned_port(_HangingGateway())
        errors: list[BaseException] = []
        submitted: list[str] = []

        def _storm() -> None:
            try:
                for index in range(20):
                    operation_id = port.submit(f"t-{index}", session_id="s", generation=1)
                    if operation_id is not None:
                        submitted.append(operation_id)
                        port.cancel_operation(operation_id)
            except BaseException as exc:
                errors.append(exc)

        workers = [threading.Thread(target=_storm, daemon=True) for _ in range(3)]
        try:
            for worker in workers:
                worker.start()
            for worker in workers:
                worker.join(timeout=10.0)
        finally:
            port.close()
    assert errors == []
    assert port.available is False
    assert submitted != []
    # Registry-bound pruning may retire SETTLED records; nothing may remain
    # pending and no operation may be dropped while unsettled.
    for operation_id in submitted:
        outcome = port.operation_result(operation_id)
        assert outcome is None or outcome.state != "pending", (
            f"operation {operation_id} was never settled"
        )
    remaining = [op for op in port._ops.values() if op.state == "pending"]
    assert remaining == [], f"{len(remaining)} operation(s) left pending after close"


async def _await_submission_task(task: object) -> None:
    await asyncio.gather(task, return_exceptions=True)  # type: ignore[arg-type]


def test_submission_registry_is_bounded_by_live_work_only() -> None:
    """Phase 5 Part B WP3: the submission registry retains NO settled work.

    A settled entry is removed the moment its coroutine stops - natural
    completion, exception, or a late completion after the concurrent future
    was cancelled - so a long-running port's ``_submissions`` is bounded by
    LIVE owned work and never accumulates settled records.  Cancellation
    alone does NOT prune: while the coroutine may still be alive the entry
    stays registered (ownership), and only demonstrated completion removes
    it.
    """
    with _no_unawaited_coroutines():
        port = _owned_port(_InstantGateway())
        try:
            for index in range(6):
                operation_id = port.submit(f"done-{index}", session_id="s", generation=1)
                assert operation_id is not None
                with port._lock:
                    future = port._futures.get(operation_id)
                if future is not None:
                    assert future.result(timeout=5.0) == "an instant answer"
                # The concurrent future resolves only after the coroutine's
                # finally ran: the settled entry is provably already pruned.
                with port._lock:
                    assert operation_id not in port._submissions
            with port._lock:
                assert port._submissions == {}
        finally:
            port.close()
        with port._lock:
            assert port._submissions == {}

        # A cancelled submission whose coroutine demonstrably completes LATE
        # also self-prunes: ownership is held while the coroutine is alive and
        # released exactly when it stops.
        late = _LateCompletionGateway()
        port = _owned_port(late)
        try:
            operation_id = port.submit("late", session_id="s", generation=1)
            assert operation_id is not None
            assert late.started.wait(timeout=5.0)
            with port._lock:
                entry = port._submissions.get(operation_id)
                task = entry.task if entry is not None else None
                future = port._futures.get(operation_id)
            assert entry is not None and entry.settled is False
            assert future is not None and future.cancel() is True
            with port._lock:
                # Cancellation proves nothing about the coroutine: the entry
                # is RETAINED while the work may still be running.
                assert operation_id in port._submissions
                assert entry.settled is False
            late.release.set()
            assert late.completed.wait(timeout=5.0)
            assert task is not None
            joined = asyncio.run_coroutine_threadsafe(
                _await_submission_task(task), port._loop
            )
            joined.result(timeout=5.0)
            with port._lock:
                # The late completion settled the coroutine: pruned, nothing
                # retained.
                assert port._submissions == {}
                assert entry.settled is True
        finally:
            port.close()
        with port._lock:
            assert port._submissions == {}


# ---------------------------------------------------------------------------
# F: authority linearization at the dispatch boundary.
# ---------------------------------------------------------------------------


def test_revocation_refuses_dispatch_and_speech_at_final_admission() -> None:
    model = _CountingModel()
    service = _voice(model=model)
    service.start()
    session = service.enable_microphone("s-1")
    service.revoke_consent()
    # Adversarial: the effectful dispatch request arrives exactly after the
    # revocation raced past any earlier authority check (item F).
    assert service._final_admission(session) is False  # type: ignore[attr-defined]
    service._speak("Yes, Sir. stale answer", session)
    assert model.submit_calls == [], "revoked request dispatched model work"
    assert service._last_presented_text != "Yes, Sir. stale answer"
    service.shutdown()


def _speech_frames(session_id: str, generation: int) -> list[AudioFrame]:
    return [
        AudioFrame(
            session_id=session_id,
            generation=generation,
            sequence=index,
            sample_rate_hz=16_000,
            pcm=synth_tone(30, amplitude=0.8) if index < 15 else synth_silence(30),
            captured_at=_NOW + timedelta(milliseconds=30 * index),
        )
        for index in range(45)
    ]


def test_microphone_disable_propagates_cancellation_to_active_workers() -> None:
    release = threading.Event()
    stt = _GatedSTT(release)
    service = _voice(stt=stt, microphone=_FeedMicrophone([]))
    service.start()
    service.enable_microphone("s-1")
    assert service.session is not None
    session = service.session
    # Real capture path: an active recognition worker blocks inside STT.
    service.ptt_press()
    for frame in _speech_frames(session.session_id, session.generation):
        service.push_frame(frame)
    # P5-N25 (P1): the release closes and authorizes the bounded utterance.
    service.ptt_release(wait=False)
    assert stt.started.wait(timeout=5.0), "recognition did not start"
    started = time.monotonic()
    service.disable_microphone()
    assert time.monotonic() - started < 2.0, "microphone disable blocked on the active worker"
    release.set()
    assert service.await_recognition(timeout_seconds=5.0), "recognition worker never settled"
    assert service.session is None, "session must be invalidated before settlement"
    service.shutdown()


def test_exact_operation_cancellation_is_revalidated_at_speech_boundary() -> None:
    # The conversation result settles exactly when its operation was already
    # cancelled: the speech scheduling boundary must refuse both speech and
    # any completed record (deterministic injection of the racing callback).
    service = _voice()
    service.start()
    session = service.enable_microphone("s-1")
    bridge = VoiceBridge(service=service)
    settled = ConversationOperation(
        operation_id="op-cancelled-race",
        state="completed",
        answer="a model answer",
        detail="",
        session_id=session.session_id,
        generation=session.generation,
        source_text="what time is it",
    )
    # No model operation exists for this id (exactly the cancelled-and-deleted
    # case): final admission must refuse at the speech scheduling boundary.
    bridge._on_conversation_settled("op-cancelled-race", settled)  # type: ignore[attr-defined]
    entry = bridge._conversation_results.get("op-cancelled-race")  # type: ignore[attr-defined]
    assert entry is None or entry.get("state") != "completed"
    assert service.state.value not in {"SPEAKING", "PROCESSING", "TRANSCRIBING"}
    service.shutdown()


def test_stale_session_completion_never_speaks_after_replacement() -> None:
    service = _voice()
    service.start()
    session = service.enable_microphone("s-1")
    bridge = VoiceBridge(service=service)
    service.enable_microphone("s-2")  # exact session replacement
    settled = ConversationOperation(
        operation_id="op-stale",
        state="completed",
        answer="a model answer",
        detail="",
        session_id=session.session_id,
        generation=session.generation,
        source_text="what time is it",
    )
    bridge._on_conversation_settled("op-stale", settled)  # type: ignore[attr-defined]
    entry = bridge._conversation_results.get("op-stale")  # type: ignore[attr-defined]
    assert entry is None or entry.get("state") != "completed"
    service.shutdown()


# ---------------------------------------------------------------------------
# Item 3: authority protocol linearization at the dispatch boundary.
# Deterministic barrier-controlled races that revoke authority between the
# last validation and dispatch.
# ---------------------------------------------------------------------------


class _GatedTTS(SyntheticTTS):
    """TTS that blocks inside synthesis until released (deterministic)."""

    def __init__(self, started: threading.Event, release: threading.Event) -> None:
        super().__init__()
        self.started = started
        self.release = release

    def synthesize(self, request):  # type: ignore[no-untyped-def]
        self.started.set()
        self.release.wait(timeout=10.0)
        return super().synthesize(request)


def _informational_route(session) -> object:
    from aether.voice.contracts import VoiceIntent, VoiceIntentKind
    from aether.voice.intent import IntentDisposition, RoutedIntent

    intent = VoiceIntent(
        intent_id="i-barrier-1",
        session_id=session.session_id,
        source_result_id="r-barrier-1",
        kind=VoiceIntentKind.STATUS,
        utterance="what time is it",
        created_at=_NOW,
        expires_at=_NOW + timedelta(minutes=5),
    )
    return RoutedIntent(disposition=IntentDisposition.INFORMATIONAL, intent=intent)


def test_revocation_before_dispatch_refuses_the_effect() -> None:
    model = _CountingModel()
    service = _voice(model=model)
    service.start()
    session = service.enable_microphone("s-1")
    service.revoke_consent()
    spoke: list[str] = []
    service._speak = lambda text, session_, **kwargs: spoke.append(text)  # type: ignore[attr-defined]
    service._apply_routing(session, _informational_route(session))  # type: ignore[attr-defined]
    assert model.submit_calls == [], "revoked request dispatched model work"
    assert spoke == [], "revoked request scheduled speech"
    service.shutdown()


def test_revocation_cannot_slip_between_validation_and_enqueue() -> None:
    """Revocation attempted while validation->dispatch runs is linearized:
    the dispatch decision is indivisible (already-admitted), never a
    dispatch that revocation already ruled out."""
    service = _voice()
    service.start()
    session = service.enable_microphone("s-1")
    entered = threading.Event()
    revoke_attempted = threading.Event()
    calls: list[tuple[str, int]] = []

    def blocking_submit(text, session_id, generation):  # type: ignore[no-untyped-def]
        # Runs INSIDE the dispatch critical section (the authority lock is
        # held across validation and this enqueue, item 3).
        calls.append((session_id, generation))
        entered.set()
        assert revoke_attempted.wait(timeout=5.0)
        return "op-1"

    service._conversation_submit = blocking_submit  # type: ignore[attr-defined]

    def attempt_revocation() -> None:
        revoke_attempted.set()
        service.revoke_consent()

    revocation = threading.Thread(target=attempt_revocation, daemon=True)
    dispatch = threading.Thread(
        target=lambda: service._apply_routing(session, _informational_route(session)),  # type: ignore[attr-defined]
        daemon=True,
    )
    dispatch.start()
    assert entered.wait(timeout=5.0), "dispatch never entered the critical section"
    revocation.start()
    dispatch.join(timeout=5.0)
    revocation.join(timeout=5.0)
    assert not dispatch.is_alive() and not revocation.is_alive()
    # The dispatch decision was indivisible: it landed exactly once, before
    # the revocation flip (already-admitted work).
    assert calls == [(session.session_id, session.generation)]
    # The revocation is effective afterwards: no new effect can be admitted.
    assert service._final_admission(session) is False  # type: ignore[attr-defined]
    service._apply_routing(session, _informational_route(session))  # type: ignore[attr-defined]
    assert calls == [(session.session_id, session.generation)], "post-revocation dispatch leaked"
    service.shutdown()


def test_cancel_listening_participates_in_the_authority_protocol() -> None:
    service = _voice()
    service.start()
    session = service.enable_microphone("s-1")
    stale_epoch = service._recognition_epoch  # type: ignore[attr-defined]
    entered = threading.Event()
    cancel_attempted = threading.Event()
    calls: list[tuple[str, int]] = []

    def blocking_submit(text, session_id, generation):  # type: ignore[no-untyped-def]
        calls.append((session_id, generation))
        entered.set()
        assert cancel_attempted.wait(timeout=5.0)
        return "op-1"

    service._conversation_submit = blocking_submit  # type: ignore[attr-defined]

    def attempt_cancel() -> None:
        cancel_attempted.set()
        service.cancel_listening()

    cancel = threading.Thread(target=attempt_cancel, daemon=True)
    dispatch = threading.Thread(
        target=lambda: service._apply_routing(session, _informational_route(session)),  # type: ignore[attr-defined]
        daemon=True,
    )
    dispatch.start()
    assert entered.wait(timeout=5.0)
    cancel.start()
    dispatch.join(timeout=5.0)
    cancel.join(timeout=5.0)
    assert not dispatch.is_alive() and not cancel.is_alive()
    assert calls == [(session.session_id, session.generation)]
    # Cancellation invalidated recognition authority in the SAME protocol.
    assert service._recognition_epoch != stale_epoch  # type: ignore[attr-defined]
    from aether.voice.workers import CancelledToken

    token = CancelledToken()
    assert (
        service._recognition_authority_valid(  # type: ignore[attr-defined]
            session, stale_epoch, token, consent_expected=True
        )
        is False
    )
    service.shutdown()


def test_admitted_speech_job_dispatches_no_stale_speech_after_revocation() -> None:
    """An already-admitted synthesis job settles with safe-checkpoint
    semantics when revocation lands mid-synthesis, and never plays stale
    speech."""
    from aether.voice.audio.playback import RecordingOutput

    synth_started = threading.Event()
    synth_release = threading.Event()
    output = RecordingOutput()
    service = _voice(tts=_GatedTTS(synth_started, synth_release), output=output)
    service.start()
    session = service.enable_microphone("s-1")
    service._speak("Yes, Sir. the local answer", session)  # type: ignore[attr-defined]
    assert synth_started.wait(timeout=5.0), "admitted synthesis job never started"
    # Revocation lands while the already-admitted job is mid-synthesis.
    service.revoke_consent()
    synth_release.set()
    assert service.await_speech(timeout_seconds=5.0)
    assert output.played == [], "revoked request played stale speech"
    service.shutdown()


# ---------------------------------------------------------------------------
# Part B executable provisioning closure: admission bounds and pre-start
# cancellation settlement.
# ---------------------------------------------------------------------------


class _CountingLateGateway(_LateCompletionGateway):
    """Late-completion gateway signalling when N generations are in flight."""

    def __init__(self, expected: int) -> None:
        super().__init__()
        self.expected = expected
        self.all_started = threading.Event()

    async def generate_text(self, messages: list[dict[str, str]], *, max_tokens: int) -> str:
        self.calls.append((list(messages), max_tokens))
        self.started.set()
        if len(self.calls) >= self.expected:
            self.all_started.set()
        while not self.release.is_set():
            try:
                await self.release.wait_async()
            except asyncio.CancelledError:
                continue
        self.completed.set()
        return "late answer"


def test_admission_bounds_count_cancelled_but_unterminated_live_work() -> None:
    """Cancelled operations whose coroutines demonstrably continue are LIVE
    work and still count against the bounded admission limit."""
    with _no_unawaited_coroutines():
        gateway = _CountingLateGateway(CONVERSATION_MAX_PENDING)
        port = _owned_port(gateway)
        submitted: list[str] = []
        try:
            for index in range(CONVERSATION_MAX_PENDING):
                operation_id = port.submit(f"live-{index}", session_id="s", generation=1)
                assert operation_id is not None
                submitted.append(operation_id)
            assert gateway.all_started.wait(timeout=5.0)
            for operation_id in submitted:
                assert port.cancel_operation(operation_id) is True
            # Cancellation proves nothing about the coroutines - each one
            # demonstrably continues (the gateway swallows cancellation), so
            # the unsettled live work still fills the bound.
            with port._lock:
                live = sum(
                    1 for entry in port._submissions.values() if not entry.settled
                )
            assert live == CONVERSATION_MAX_PENDING
            assert port.submit("over-bound", session_id="s", generation=1) is None
        finally:
            gateway.release.set()
            port.close()
        with port._lock:
            assert port._submissions == {}


def test_pre_start_cancellation_dispatches_no_inference_work() -> None:
    """A submission cancelled before its first loop turn performs NO
    inference work and settles on the pre-start path."""
    with _no_unawaited_coroutines():
        loop, thread = _shared_loop()
        barrier = _LoopBlock()
        gateway = _HangingGateway()
        port: VerifiedModelPort | None = None
        try:
            blocker = asyncio.run_coroutine_threadsafe(barrier.block(), loop)
            assert barrier.entered.wait(timeout=5.0), "loop barrier never engaged"
            port = VerifiedModelPort(gateway, loop=loop)
            operation_id = port.submit("hello", session_id="s", generation=1)
            assert operation_id is not None
            assert port.cancel_operation(operation_id) is True
            # Release the loop: the queued coroutine runs its single
            # pre-start step behind the settled future and stops there.
            barrier.gate.set()
            assert blocker.result(timeout=5.0) == "released"

            async def _turn_barrier() -> None:
                return None

            # One further loop turn orders every earlier callback (the
            # submission's first step) before this assertion point.
            asyncio.run_coroutine_threadsafe(_turn_barrier(), loop).result(timeout=5.0)
            assert gateway.calls == []
            final = port.operation_result(operation_id, wait_seconds=2.0)
            assert final is not None and final.state == "cancelled"
            with port._lock:
                assert port._submissions == {}
        finally:
            barrier.gate.set()
            if port is not None:
                port.close()
            loop.call_soon_threadsafe(loop.stop)
            thread.join(timeout=5.0)
            loop.close()
