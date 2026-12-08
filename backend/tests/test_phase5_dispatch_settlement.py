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

from aether.channel.voice_bridge import ConversationOperation, VerifiedModelPort, VoiceBridge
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


class _HangingGateway:
    """Cancellable hanging generation (await-based: cancellation is prompt)."""

    def __init__(self) -> None:
        self.calls: list[object] = []
        self.release = threading.Event()
        self.started = threading.Event()

    async def generate_text(self, **kwargs: object) -> str:
        self.calls.append(kwargs)
        self.started.set()
        for _ in range(400):
            if self.release.is_set():
                return "a model answer"
            await asyncio.sleep(0.025)
        return "a model answer"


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
        if issubclass(w.category, RuntimeWarning) and "never awaited" in str(w.message)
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


def test_immediate_cancellation_settles_without_coroutine_warning() -> None:
    with _no_unawaited_coroutines():
        port = _owned_port(_HangingGateway())
        operation_id = port.submit("hello", session_id="s", generation=1)
        assert operation_id is not None
        assert port.cancel_operation(operation_id) is True
        outcome = port.operation_result(operation_id)
        assert outcome is not None and outcome.state == "cancelled"
        port.close()
    assert port.available is False


def test_shutdown_settles_submitted_coroutines_before_loop_close() -> None:
    with _no_unawaited_coroutines():
        port = _owned_port(_HangingGateway())
        operation_id = port.submit("hello", session_id="s", generation=1)
        assert operation_id is not None
        # Shutdown races the in-flight generation deterministically.
        port.close()
    assert port.available is False
    outcome = port.operation_result(operation_id)
    assert outcome is None or outcome.state != "completed"


def test_submit_after_shutdown_is_deterministically_unavailable() -> None:
    with _no_unawaited_coroutines():
        port = _owned_port(_HangingGateway())
        port.close()
        assert port.submit("hello", session_id="s", generation=1) is None
        assert port.submit("hello", session_id="s", generation=1) is None


def test_shared_loop_port_close_leaves_shared_loop_running() -> None:
    with _no_unawaited_coroutines():
        loop = asyncio.new_event_loop()
        ready = threading.Event()

        def _run() -> None:
            asyncio.set_event_loop(loop)
            ready.set()
            loop.run_forever()

        thread = threading.Thread(target=_run, daemon=True)
        thread.start()
        assert ready.wait(timeout=5.0)
        port = VerifiedModelPort(_HangingGateway(), loop=loop)
        assert port.submit("hello", session_id="s", generation=1) is not None
        port.close()  # shared loop: never stopped by the port
        loop.call_soon_threadsafe(loop.stop)
        thread.join(timeout=5.0)
        assert not thread.is_alive()
        for task in list(asyncio.all_tasks(loop)):
            task.cancel()
        loop.close()
    assert port.available is False


def test_concurrent_submit_cancel_close_storm_leaks_no_coroutine() -> None:
    with _no_unawaited_coroutines():
        port = _owned_port(_HangingGateway())
        errors: list[BaseException] = []

        def _storm() -> None:
            try:
                for index in range(20):
                    operation_id = port.submit(f"t-{index}", session_id="s", generation=1)
                    if operation_id is not None:
                        port.cancel_operation(operation_id)
            except BaseException as exc:
                errors.append(exc)

        workers = [threading.Thread(target=_storm, daemon=True) for _ in range(3)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(timeout=10.0)
        port.close()
    assert errors == []
    assert port.available is False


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
