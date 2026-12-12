"""Phase 5 final worker and conversation corrections (correction assignment).

Deliberately BLOCKED STT and TTS adapters exercise the owned worker
execution; the authenticated channel request boundary is exercised through
the real signed child-process protocol.  Synthetic substitutes are
explicitly identified and never counted as acoustic success.
"""

from __future__ import annotations

import threading
import time
from datetime import UTC, datetime, timedelta

from aether.channel.voice_bridge import VerifiedModelPort, VoiceBridge
from aether.voice.audio.frames import AudioFrame, synth_silence, synth_tone
from aether.voice.audio.microphone import DisabledMicrophone
from aether.voice.audio.playback import PlaybackEngine, RecordingOutput
from aether.voice.audio.stt import SyntheticSTT
from aether.voice.audio.tts import SyntheticTTS
from aether.voice.audio.wake_word import DisabledWakeWord, EnergyWakeWord
from aether.voice.contracts import CancellationOutcome, CancellationScope, VoiceConfig
from aether.voice.permissions import MicrophonePermissionController
from aether.voice.routing import RouteStatus, VoiceActionGateway, VoiceActionPorts
from aether.voice.service import VoiceService

_NOW = datetime(2026, 12, 11, 9, 0, tzinfo=UTC)


class _BlockingSTT(SyntheticSTT):
    """Deliberately blocked recognition adapter (explicitly synthetic)."""

    def __init__(self, transcript: str = "open the projects folder") -> None:
        super().__init__(default_transcript=transcript)
        self.started = threading.Event()
        self.release = threading.Event()
        self.invocations = 0

    def transcribe(self, segment, **kwargs):  # type: ignore[no-untyped-def]
        self.invocations += 1
        self.started.set()
        self.release.wait(timeout=10.0)
        return super().transcribe(segment, **kwargs)


class _BlockingTTS(SyntheticTTS):
    """Deliberately blocked synthesis adapter (explicitly synthetic)."""

    def __init__(self) -> None:
        super().__init__()
        self.started = threading.Event()
        self.release = threading.Event()

    def synthesize(self, request):  # type: ignore[no-untyped-def]
        self.started.set()
        self.release.wait(timeout=10.0)
        return super().synthesize(request)


class _FeedMicrophone:
    """Explicitly synthetic adapter double with the REAL read() interface."""

    def __init__(self, frames: list[AudioFrame]) -> None:
        self._frames = list(frames)
        self.opened = 0
        self.closed = 0

    def open(self, session_id: str, generation: int, *, device_id: str | None = None) -> None:
        self.opened += 1

    def read(self) -> AudioFrame | None:
        return self._frames.pop(0) if self._frames else None

    def close(self) -> None:
        self.closed += 1


class _RecordingNavigation:
    """Effectful route recorder: proves stale commands never execute."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def open_registered_folder(self, query: str) -> object:
        from aether.voice.contracts import VoiceIntentKind
        from aether.voice.routing import RouteResult

        self.calls.append(str(query))
        return RouteResult(
            intent_id="route-1",
            kind=VoiceIntentKind.OPEN_REGISTERED_FOLDER,
            status=RouteStatus.COMPLETED,
            detail="opened",
        )


class _SlowGateway:
    """Explicitly synthetic slow async fixture gateway (real contract)."""

    def __init__(self, answer: str = "All systems are nominal, Sir-ready.") -> None:
        self.answer = answer
        self.calls = 0
        self.started = threading.Event()
        self.release = threading.Event()
        self.messages: list[object] = []

    async def generate_text(self, messages, *, max_tokens):  # type: ignore[no-untyped-def]
        self.calls += 1
        self.messages.append(messages)
        self.started.set()
        self.release.wait(timeout=10.0)
        return self.answer


def _service(  # type: ignore[no-untyped-def]
    *,
    microphone=None,
    acquire_frames: bool = False,
    playback=None,
    stt=None,
    tts=None,
    navigation=None,
):
    clock_now = lambda: _NOW  # noqa: E731
    permissions = MicrophonePermissionController(clock=clock_now)
    output = RecordingOutput()
    ports = VoiceActionPorts(navigation=navigation)
    service = VoiceService(
        VoiceConfig(),
        microphone=microphone if microphone is not None else DisabledMicrophone(),
        wake_word=DisabledWakeWord(),
        stt=stt if stt is not None else SyntheticSTT(default_transcript="open the projects folder"),
        tts=tts if tts is not None else SyntheticTTS(),
        playback=playback or PlaybackEngine(output=output),
        permissions=permissions,
        gateway=VoiceActionGateway(ports),
        acquire_frames=acquire_frames,
        clock=clock_now,
    )
    return service, output


def _speech_frames(session_id: str, generation: int) -> list[AudioFrame]:
    frames = [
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
    return frames


# ---------------------------------------------------------------------------
# Stop remains responsive during recognition; a cancelled recognition can
# never execute a stale command (item 3/6).
# ---------------------------------------------------------------------------


def test_stop_is_responsive_during_recognition_and_stale_command_is_discarded() -> None:
    stt = _BlockingSTT()
    navigation = _RecordingNavigation()
    mic = _FeedMicrophone([])
    service, _output = _service(microphone=mic, stt=stt, navigation=navigation)
    service.start()
    service.enable_microphone("s-1")
    service.ptt_press()
    for frame in _speech_frames("s-1", service.session.generation):  # type: ignore[union-attr]
        service.push_frame(frame)
    # P5-N25 (P1): a controlled manual capture never dispatches during the
    # held interval - the release closes and authorizes the bounded utterance.
    service.ptt_release(wait=False)
    assert stt.started.wait(timeout=5.0), "recognition did not start"

    started = time.monotonic()
    ack = service.cancel_listening()
    assert time.monotonic() - started < 1.0, "Stop blocked during recognition"
    assert ack.scope is CancellationScope.LISTENING
    assert ack.outcome in {
        CancellationOutcome.CANCELLATION_REQUESTED,
        CancellationOutcome.CANCELLATION_ACKNOWLEDGED,
    }
    if ack.outcome is CancellationOutcome.CANCELLATION_ACKNOWLEDGED:
        assert ack.acknowledged_at is not None

    stt.release.set()
    assert service.await_recognition()
    # The recognition ran but its authority was invalidated: it must never
    # reach refinement, intent routing or any computer action.
    assert stt.invocations == 1
    assert navigation.calls == []
    assert service.last_route is None
    kinds = [event.kind for event in service.events]
    assert "stale_recognition_discarded" in kinds
    service.shutdown()


def test_recognition_cancelled_by_consent_revocation_never_routes() -> None:
    stt = _BlockingSTT()
    navigation = _RecordingNavigation()
    mic = _FeedMicrophone([])
    service, _output = _service(microphone=mic, stt=stt, navigation=navigation)
    service.start()
    service.enable_microphone("s-1")
    service.ptt_press()
    for frame in _speech_frames("s-1", service.session.generation):  # type: ignore[union-attr]
        service.push_frame(frame)
    # P5-N25 (P1): a controlled manual capture never dispatches during the
    # held interval - the release closes and authorizes the bounded utterance.
    service.ptt_release(wait=False)
    assert stt.started.wait(timeout=5.0)

    service.revoke_consent()
    stt.release.set()
    assert service.await_recognition()
    assert navigation.calls == []
    assert service.last_route is None
    service.shutdown()


# ---------------------------------------------------------------------------
# Stop remains responsive during synthesis; cancelled speech is discarded
# (item 4/6).
# ---------------------------------------------------------------------------


def test_stop_is_responsive_during_synthesis_and_cancelled_speech_is_discarded() -> None:
    tts = _BlockingTTS()
    service, output = _service(tts=tts)
    service.start()
    service.enable_microphone("s-1")
    speech_job = service.speak_presented("Certainly, Sir.")
    assert speech_job is not None, "a scheduled speech job returns its job identity (P5-N04 contract)"
    assert tts.started.wait(timeout=5.0), "synthesis did not start"

    started = time.monotonic()
    ack = service.interrupt_speech()
    assert time.monotonic() - started < 1.0, "Stop blocked during synthesis"
    assert ack.scope is CancellationScope.SPEECH

    tts.release.set()
    assert service.await_speech()
    assert output.played == []  # cancelled synthesis result was discarded
    service.shutdown()


# ---------------------------------------------------------------------------
# Microphone disable and consent revocation reliably release the capture
# device and stop active acquisition (item 3/6).
# ---------------------------------------------------------------------------


def test_microphone_disable_stops_acquisition_and_releases_device() -> None:
    mic = _FeedMicrophone([])
    service, _output = _service(microphone=mic, acquire_frames=True)
    service._wake_word = EnergyWakeWord(sensitivity=0.1, cooldown_seconds=0.0)
    service.start()
    service.enable_microphone("s-1")
    service.ptt_press()
    worker = service._capture
    assert worker is not None and worker.running

    service.disable_microphone()
    assert mic.closed >= 1, "capture device was not released"
    assert service._capture is None
    assert worker.running is False, "capture worker still active after disable"
    service.shutdown()


def test_consent_revocation_stops_acquisition_and_releases_device() -> None:
    mic = _FeedMicrophone([])
    service, _output = _service(microphone=mic, acquire_frames=True)
    service._wake_word = EnergyWakeWord(sensitivity=0.1, cooldown_seconds=0.0)
    service.start()
    service.enable_microphone("s-1")
    service.ptt_press()
    worker = service._capture
    assert worker is not None and worker.running

    service.revoke_consent()
    assert mic.closed >= 1, "capture device was not released"
    assert service._capture is None
    assert worker.running is False, "capture worker still active after revocation"
    service.shutdown()


# ---------------------------------------------------------------------------
# Captured conversational speech reaches the configured model gateway
# through the SAME boundary as typed input; display and speech share one
# canonical "Sir" response (item 4/6).
# ---------------------------------------------------------------------------


def test_captured_conversational_speech_reaches_model_gateway_with_sir() -> None:
    gateway = _SlowGateway()
    port = VerifiedModelPort(gateway)  # explicitly identified fixture gateway
    stt = SyntheticSTT(default_transcript="what is the system status")
    mic = _FeedMicrophone([])
    service, output = _service(microphone=mic, stt=stt)
    service._wake_word = EnergyWakeWord(sensitivity=0.1, cooldown_seconds=0.0)
    bridge = VoiceBridge(service, model=port)  # registers the unified hook
    try:
        service.start()
        session = service.enable_microphone("s-1")
        for frame in _speech_frames("s-1", session.generation):
            service.push_frame(frame)
        assert service.await_recognition()
        # The informational request originating from ACTUALLY CAPTURED
        # frames invoked the shared model through the unified boundary.
        assert gateway.started.wait(timeout=5.0), (
            "captured informational request bypassed the model"
        )
        assert gateway.calls >= 1

        # The typed path uses the identical boundary (item 4).
        response = bridge.request_submit(
            {"text": "what is the system status", "mode": "COMMAND", "source": "typed"}
        )
        assert response["status"] == "ready"
        pending = response.get("responsePending")
        assert pending is True, "typed informational request must share the boundary"
        assert isinstance(response.get("operationId"), str)

        gateway.release.set()
        deadline = time.monotonic() + 5.0
        while service.last_presented_text is None and time.monotonic() < deadline:
            time.sleep(0.02)
        # Exactly ONE canonical response is displayed AND spoken, with the
        # mandatory "Sir" address exactly once.
        presented = service.last_presented_text
        assert presented is not None
        assert presented.count("Sir") == 1
        assert service.await_speech()
        assert output.played, "conversational answer never reached speech synthesis"
        assert output.played[-1].event.text == presented
    finally:
        port.close()
        bridge.shutdown()
        service.shutdown()


def test_cancelled_conversation_result_is_never_spoken() -> None:
    gateway = _SlowGateway()
    port = VerifiedModelPort(gateway)
    service, output = _service()
    bridge = VoiceBridge(service, model=port)
    try:
        service.start()
        service.enable_microphone("s-1")
        response = bridge.request_submit(
            {"text": "what is the system status", "mode": "COMMAND", "source": "typed"}
        )
        operation_id = response.get("operationId")
        assert isinstance(operation_id, str)
        assert gateway.started.wait(timeout=5.0)

        cancelled = bridge.conversation_cancel({"operationId": operation_id})
        assert cancelled["cancellation"]["outcome"] == "CANCELLATION_REQUESTED"

        gateway.release.set()
        time.sleep(0.3)
        assert output.played == [], "a cancelled conversation result was spoken"
        result = bridge.conversation_result({"operationId": operation_id})
        assert result["state"] == "cancelled"
    finally:
        port.close()
        bridge.shutdown()
        service.shutdown()


def test_replaced_session_never_speaks_stale_conversation_result() -> None:
    gateway = _SlowGateway()
    port = VerifiedModelPort(gateway)
    service, output = _service()
    bridge = VoiceBridge(service, model=port)
    try:
        service.start()
        service.enable_microphone("s-1")
        response = bridge.request_submit(
            {"text": "what is the system status", "mode": "COMMAND", "source": "typed"}
        )
        operation_id = response.get("operationId")
        assert isinstance(operation_id, str)
        assert gateway.started.wait(timeout=5.0)

        # Session replacement invalidates the operation binding (item 4).
        service.disable_microphone()
        service.open_session("s-2")

        gateway.release.set()
        deadline = time.monotonic() + 3.0
        state = "pending"
        while state == "pending" and time.monotonic() < deadline:
            time.sleep(0.05)
            polled = bridge.conversation_result({"operationId": operation_id})
            state = str(polled.get("state"))
        assert state == "cancelled"
        assert output.played == [], "a stale replaced-session result was spoken"
    finally:
        port.close()
        bridge.shutdown()
        service.shutdown()


# ---------------------------------------------------------------------------
# Shutdown never falsely reports resource release (item 6).
# ---------------------------------------------------------------------------


def test_shutdown_does_not_falsely_report_resource_release() -> None:
    stt = _BlockingSTT()
    mic = _FeedMicrophone([])
    service, _output = _service(microphone=mic, stt=stt)
    service.start()
    service.enable_microphone("s-1")
    service.ptt_press()
    for frame in _speech_frames("s-1", service.session.generation):  # type: ignore[union-attr]
        service.push_frame(frame)
    # P5-N25 (P1): a controlled manual capture never dispatches during the
    # held interval - the release closes and authorizes the bounded utterance.
    service.ptt_release(wait=False)
    assert stt.started.wait(timeout=5.0)

    released = service.shutdown()
    assert released is False, "shutdown claimed release while a worker was still active"
    shutdown_events = [e for e in service.events if e.kind == "shutdown"]
    assert shutdown_events
    assert "incomplete" in shutdown_events[-1].detail

    stt.release.set()
    # A clean pipeline verifies a successful release honestly.
    clean, _ = _service()
    clean.start()
    assert clean.shutdown() is True
    ok_events = [e for e in clean.events if e.kind == "shutdown"]
    assert "resources released" in ok_events[-1].detail


# ---------------------------------------------------------------------------
# The authenticated channel request boundary (item 6).
# ---------------------------------------------------------------------------


def test_authenticated_channel_stop_ack_is_accurate() -> None:
    import tempfile
    from pathlib import Path

    from test_phase5_channel_voice import ChannelProcess

    with tempfile.TemporaryDirectory() as tmp:
        channel = ChannelProcess(Path(tmp))
        try:
            # Stop works even when PTT is not pressed: speech + listening
            # cancellation are explicit backend operations.
            speech = channel.request("voice.speech.cancel", {})
            assert speech["payload"]["cancellation"]["scope"] == "SPEECH"
            listening = channel.request("voice.ptt.cancel", {})
            ack = listening["payload"]["cancellation"]
            assert ack["scope"] == "LISTENING"
            assert ack["outcome"] in {"CANCELLATION_REQUESTED", "CANCELLATION_ACKNOWLEDGED"}
            assert ack["taskId"] is None, "Stop must not carry task-cancellation authority"

            # Exact conversation cancellation: unknown operation identities
            # are refused (bounded registries, item 4).
            refused = channel.request("voice.conversation.cancel", {"operationId": "nope"})
            assert refused["kind"] == "voice.error"
        finally:
            # Verified settlement BEFORE temporary storage removal (item A).
            channel.close()


def test_task_cancellation_authority_stays_separate_from_stop() -> None:
    service, _output = _service()
    service.start()
    service.enable_microphone("s-1")
    ack = service.cancel_listening()
    assert ack.scope is CancellationScope.LISTENING
    assert ack.task_id is None
    # Speech-only interruption never carries a task scope either.
    speech_ack = service.interrupt_speech()
    assert speech_ack.scope is CancellationScope.SPEECH
    assert speech_ack.task_id is None
    service.shutdown()
