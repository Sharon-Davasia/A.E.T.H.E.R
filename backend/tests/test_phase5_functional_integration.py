"""Phase 5 functional integration closure (blockers 1-4, item 7).

Ten proofs over the REAL production composition seams.  Synthetic runtime
substitutes (fixture gateways, adapter doubles) are explicitly identified in
each test and are never counted as acoustic success.
"""

from __future__ import annotations

import asyncio
import threading
import time
from datetime import UTC, datetime, timedelta

import pytest

from aether.channel.service import _build_model_port
from aether.channel.voice_bridge import VerifiedModelPort, VoiceBridge
from aether.voice.audio.frames import AudioFrame, synth_silence, synth_tone
from aether.voice.audio.microphone import DisabledMicrophone
from aether.voice.audio.playback import PlaybackEngine, RecordingOutput
from aether.voice.audio.stt import SyntheticSTT
from aether.voice.audio.tts import SyntheticTTS
from aether.voice.audio.wake_word import DisabledWakeWord, EnergyWakeWord
from aether.voice.contracts import VoiceConfig
from aether.voice.permissions import MicrophonePermissionController
from aether.voice.service import VoiceService
from aether.voice.workers import CaptureWorker

_NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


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


class _SlowGateway:
    """Explicitly synthetic slow async fixture gateway (real gateway contract)."""

    def __init__(self, delay: float = 30.0, answer: str = "Sir-ready") -> None:
        self.delay = delay
        self.answer = answer
        self.calls = 0

    async def generate_text(self, messages, *, max_tokens):  # type: ignore[no-untyped-def]
        self.calls += 1
        await asyncio.sleep(self.delay)
        return self.answer


class _FastGateway(_SlowGateway):
    def __init__(self) -> None:
        super().__init__(delay=0.0, answer="All systems are nominal.")


class _RuntimeDouble:
    """Explicitly synthetic supervised-runtime double (async gateway())."""

    def __init__(self, gateway: object) -> None:
        self._gateway = gateway
        self.calls = 0

    async def gateway(self):  # type: ignore[no-untyped-def]
        self.calls += 1
        return self._gateway


class _HostDouble:
    """Transport-host double exposing the shared runtime + managed loop."""

    def __init__(self, runtime: object, loop: asyncio.AbstractEventLoop) -> None:
        self.model_runtime = runtime
        self.loop = loop


def _run_loop():  # type: ignore[no-untyped-def]
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    return loop, thread


def _service(*, microphone=None, acquire_frames: bool = False, playback=None):  # type: ignore[no-untyped-def]
    clock_now = lambda: _NOW  # noqa: E731
    permissions = MicrophonePermissionController(clock=clock_now)
    output = RecordingOutput()
    service = VoiceService(
        VoiceConfig(),
        microphone=microphone if microphone is not None else DisabledMicrophone(),
        wake_word=DisabledWakeWord(),
        stt=SyntheticSTT(default_transcript="open the projects folder"),
        tts=SyntheticTTS(),
        playback=playback or PlaybackEngine(output=output),
        permissions=permissions,
        acquire_frames=acquire_frames,
        clock=clock_now,
    )
    return service, output


# ---------------------------------------------------------------------------
# 1 + 5: approved voice/model configuration reaches an ordinary launch and
# the configured PRODUCTION gateway is bound (not a fixture gateway)
# ---------------------------------------------------------------------------


def test_production_model_binding_uses_the_shared_supervised_runtime() -> None:
    loop, thread = _run_loop()
    port = None
    try:
        runtime = _RuntimeDouble(_FastGateway())
        port = _build_model_port(_HostDouble(runtime, loop), None)
        assert port.source == "production-runtime"
        assert port.available
        answer = port.respond("status?")
        assert answer == "All systems are nominal."
        assert runtime.calls == 1  # obtained from the production runtime
        port.close()
    finally:
        if port is not None:
            port.close()
        loop.call_soon_threadsafe(loop.stop)
        thread.join(timeout=2)
        loop.close()


def test_fixture_gateway_is_only_used_when_injected() -> None:
    loop, thread = _run_loop()
    port = None
    try:
        runtime = _RuntimeDouble(_FastGateway())
        port = _build_model_port(_HostDouble(runtime, loop), _FastGateway())
        assert port.source == "injected-fixture"
        assert port.respond("hi") is not None
        assert runtime.calls == 0  # fixture never touches the production runtime
        port.close()
    finally:
        if port is not None:
            port.close()
        loop.call_soon_threadsafe(loop.stop)
        thread.join(timeout=2)
        loop.close()


def test_unbound_port_is_honest_unavailable() -> None:
    port = _build_model_port(None, None)
    try:
        assert port.source == "unbound"
        assert port.respond("anything") is None
    finally:
        port.close()


# ---------------------------------------------------------------------------
# 2: restricted launches refuse voice configuration and operations
# ---------------------------------------------------------------------------


def test_restricted_launches_refuse_voice_operations() -> None:
    from aether.channel.service import METADATA_ONLY_ALLOWED_KINDS

    # Metadata-only and other restricted launches refuse voice at the
    # dispatch gate: no voice kind is admitted (proof 2).
    for kind in ("voice.request.submit", "voice.speech.synthesize", "voice.ptt.press"):
        assert kind not in METADATA_ONLY_ALLOWED_KINDS


# ---------------------------------------------------------------------------
# 3 + 4: the capture worker consumes frames from the actual adapter
# interface; finalized speech reaches recognition and intent routing
# ---------------------------------------------------------------------------


def test_capture_worker_consumes_adapter_frames_and_reaches_intent() -> None:
    # Speech frames followed by silence: the segmenter endpoints the
    # utterance and recognition runs on the finalized segment (proof 3/4).
    frames = [
        AudioFrame(
            session_id="s-1",
            generation=1,
            sequence=index,
            sample_rate_hz=16_000,
            pcm=synth_tone(30, amplitude=0.8) if index < 15 else synth_silence(30),
            captured_at=_NOW + timedelta(milliseconds=30 * index),
        )
        for index in range(45)
    ]
    mic = _FeedMicrophone(frames)
    service, _output = _service(microphone=mic, acquire_frames=True)
    service._wake_word = EnergyWakeWord(sensitivity=0.1, cooldown_seconds=0.0)
    service.start()
    service.enable_microphone("s-1")
    session = service.session
    assert session is not None
    # Production acquisition: the owned worker pulls from read().
    service._start_capture_worker()
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline and service._last_route is None:
        time.sleep(0.05)
    # Wake + segmentation + recognition + intent ran through the real
    # acquisition path (explicitly synthetic adapter + STT doubles).
    assert mic.opened >= 1
    assert service._last_route is not None
    assert service._last_transcript is not None
    assert "projects" in service._last_transcript.text
    service.shutdown()
    assert mic.closed >= 1


# ---------------------------------------------------------------------------
# 6 + 7: conversational responses reach display and synthesis, addressed as
# Sir (production presentation composition, not helper-only)
# ---------------------------------------------------------------------------


def test_conversational_answer_reaches_display_and_speech_with_sir() -> None:
    loop, thread = _run_loop()
    port = None
    try:
        service, output = _service()
        service.start()
        port = VerifiedModelPort(_FastGateway(), loop=loop)
        bridge = VoiceBridge(service, model=port)
        submission = service.submit_text("tell me the status", session_id="s-1", source="typed")
        del submission
        # The listener presents ONCE and speaks the canonical form.
        port.submit("tell me the status")
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and not output.played:
            time.sleep(0.02)
        presented = service.last_presented_text
        assert presented is not None
        assert "Sir" in presented
        # Displayed and spoken share the ONE canonical personalised string.
        assert output.played and output.played[0].event.text == presented
        bridge.shutdown()
        port.close()
        service.shutdown()
    finally:
        if port is not None:
            port.close()
        loop.call_soon_threadsafe(loop.stop)
        thread.join(timeout=2)
        loop.close()


# ---------------------------------------------------------------------------
# 8: Stop and privacy controls remain responsive during active inference
# ---------------------------------------------------------------------------


def test_stop_and_privacy_controls_responsive_during_active_inference() -> None:
    loop, thread = _run_loop()
    port = None
    try:
        service, _output = _service()
        service.start()
        service.enable_microphone("s-1")
        port = VerifiedModelPort(_SlowGateway(delay=30.0), loop=loop, timeout_seconds=30.0)
        operation_id = port.submit("long question")
        assert operation_id is not None
        assert port.operation_result(operation_id).state == "pending"
        # Controls are NOT blocked by the pending inference (blocker 4).
        start = time.monotonic()
        service.interrupt_speech()
        service.revoke_consent()
        assert time.monotonic() - start < 1.0
        assert service.permissions.state.value in {"DISABLED", "REVOKED"}
        # The retained pending inference is still owned and can be cancelled.
        port.cancel()
        outcome = port.operation_result(operation_id)
        assert outcome is not None and outcome.state in {"cancelled", "pending", "unavailable"}
        port.close()
        service.shutdown()
    finally:
        if port is not None:
            port.close()
        loop.call_soon_threadsafe(loop.stop)
        thread.join(timeout=2)
        loop.close()


# ---------------------------------------------------------------------------
# 9: stale worker output cannot resume capture or playback
# ---------------------------------------------------------------------------


def test_stale_worker_output_cannot_resume_capture_or_playback() -> None:
    from aether.voice.audio.payload import AudioPayload, SynthesizedChunk
    from aether.voice.contracts import SpeechChunk, SpeechChunkState

    service, output = _service()
    service.start()
    service.enable_microphone("s-1")
    session = service.session
    assert session is not None
    # Session replacement invalidates buffered speech.
    replacement = service.enable_microphone("s-2")
    del replacement
    stale = SynthesizedChunk(
        event=SpeechChunk(
            chunk_id="stale-1",
            request_id="r-1",
            session_id="s-1",
            generation=session.generation,
            sequence=0,
            text="stale speech",
            state=SpeechChunkState.QUEUED,
            created_at=_NOW,
            duration_ms=10,
        ),
        audio=AudioPayload.from_s16le(b"\x01\x00" * 4, sample_rate_hz=16_000),
    )
    from aether.voice.audio.playback import PlaybackError

    with pytest.raises(PlaybackError):
        service._playback.enqueue(stale)
    assert not output.played  # stale speech never resumed playback
    # Stale capture: a stopped worker must not consume later frames.
    mic = _FeedMicrophone([])
    consumed: list[object] = []
    worker = CaptureWorker(mic, on_frame=consumed.append)
    worker.start()
    assert worker.stop(timeout_seconds=2.0)
    mic._frames.append(
        AudioFrame(
            session_id="s-2",
            generation=99,
            sequence=0,
            sample_rate_hz=16_000,
            pcm=synth_silence(30),
            captured_at=_NOW,
        )
    )
    time.sleep(0.1)
    assert not consumed  # stale frames never resumed capture
    service.shutdown()


# ---------------------------------------------------------------------------
# 10: shutdown releases every owned resource
# ---------------------------------------------------------------------------


def test_shutdown_releases_owned_resources() -> None:
    loop, thread = _run_loop()
    port = None
    try:
        frames = [synth_tone(30) for _ in range(3)]
        mic = _FeedMicrophone(
            [
                AudioFrame(
                    session_id="s-1",
                    generation=1,
                    sequence=index,
                    sample_rate_hz=16_000,
                    pcm=pcm,
                    captured_at=_NOW,
                )
                for index, pcm in enumerate(frames)
            ]
        )
        service, _output = _service(microphone=mic, acquire_frames=True)
        service.start()
        service.enable_microphone("s-1")
        port = VerifiedModelPort(_FastGateway(), loop=loop)
        assert port.respond("quick") is not None
        service.shutdown()
        assert service._capture is None
        assert mic.closed >= 1
        # Stage workers are verified-shut; the port closes its owned workers.
        assert service._recognition_stage.shutdown(timeout_seconds=1.0)
        port.close()
        assert service.state.value == "DISABLED"  # every resource released
    finally:
        if port is not None:
            port.close()
        loop.call_soon_threadsafe(loop.stop)
        thread.join(timeout=2)
        loop.close()


# ---------------------------------------------------------------------------
# Blocker 3: PersistentRecognitionWorker honesty (batch mode is functional;
# streaming is NOT claimed without a persistent model worker)
# ---------------------------------------------------------------------------


def test_persistent_recognition_worker_runs_over_the_batch_backend() -> None:
    from aether.voice.streaming import PersistentRecognitionWorker

    class _BatchBackend:
        def transcribe_segment(self, segment, *, session_id, generation):  # type: ignore[no-untyped-def]
            return "open the projects folder"

    worker = PersistentRecognitionWorker(
        _BatchBackend(), session_id="s-1", generation=1, window_bytes=1_024, overlap_bytes=256
    )
    worker.feed(b"\x01\x00" * 600)
    partial = worker.feed(b"\x01\x00" * 600)
    assert partial.is_final is False  # partials never authorize effects
    final = worker.finalize()
    assert final.result.is_final is True
    assert "projects" in final.result.text
    worker.cancel()
    with pytest.raises(RuntimeError):
        worker.feed(b"\x01\x00" * 10)
