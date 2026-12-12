"""P5-N21 (P0-2): production-like capture-to-conversation regressions.

The REAL capture adapter lifecycle (the production SoundDevice adapter over
a faithful start-before-read stream double), the REAL CaptureWorker-driven
PCM acquisition, the REAL SpeechSegmenter (energy VAD endpointing), the
REAL VoiceService recognition stage and the REAL VoiceBridge operation
registry run end to end.  Controlled injected dependencies (the scripted
physical stream, SyntheticSTT and a scriptable conversation model) are TEST
INFRASTRUCTURE, clearly distinct from production hardware: no claim of
Windows hardware acceptance is made from this synthetic execution.

Every owned interval must settle truthfully - no double dispatch, no stale
transcript adoption and no indefinite pending state across: normal speech
with explicit release; silence before speech; natural endpointing before
explicit release; empty and too-short utterances; capture read failure;
recognition timeout and failure; cancellation during capture and
recognition; revocation and shutdown races; and a subsequent successful
capture without restart.
"""

from __future__ import annotations

import sys
import threading
import time
import types
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from aether.channel.voice_bridge import VoiceBridge
from aether.voice.audio.microphone import SoundDeviceMicrophone
from aether.voice.audio.playback import PlaybackEngine, RecordingOutput
from aether.voice.audio.stt import SyntheticSTT
from aether.voice.audio.tts import SyntheticTTS
from aether.voice.audio.wake_word import EnergyWakeWord
from aether.voice.contracts import (
    SttEngine,
    TtsEngine,
    VadEngine,
    VoiceConfig,
    VoiceFailureCode,
    WakeWordEngine,
)
from aether.voice.followup import FollowUpWindowManager
from aether.voice.notifications import NotificationPolicy
from aether.voice.permissions import MicrophonePermissionController
from aether.voice.routing import VoiceActionGateway, VoiceActionPorts
from aether.voice.service import VoiceService

SAMPLE_RATE = 16_000
BLOCK_MS = 30
BLOCK = SAMPLE_RATE * BLOCK_MS // 1000


class _Clock:
    """Virtual monotonic timeline shared by permissions, service and the
    adapter: every clock call advances 15 ms, so frame timestamps stay in a
    deterministic bounded window regardless of real thread scheduling."""

    def __init__(self) -> None:
        self._now = datetime.now(UTC)

    def __call__(self) -> datetime:
        self._now += timedelta(milliseconds=15)
        return self._now


def speech_blocks(blocks: int = 6) -> list[bytes]:
    """One 30 ms loud block per entry (production pacing)."""
    return [b"\x10\x40" * BLOCK for _ in range(blocks)]


def silence_blocks(blocks: int = 2) -> list[bytes]:
    return [b"\x00\x00" * BLOCK for _ in range(blocks)]


class StreamScript:
    """Shared capture script state: PCM blocks yet to be captured and the
    delivered-block count, surviving device reconnects."""

    def __init__(self, blocks: list[bytes] | None = None, *, fail_read: bool = False) -> None:
        self.blocks = list(blocks or [])
        self.fail_read = fail_read
        self.delivered = 0


class ScriptedStream:
    """SoundDevice-compatible RawInputStream double (read requires start())
    over a shared script; an empty queue yields nothing (the holder keeps
    PTT pressed); an injected OSError models physical device loss.  Each
    RawInputStream construction returns a FRESH stream, like real hardware
    reconnects."""

    def __init__(self, shared: StreamScript) -> None:
        self.shared = shared
        self.started = False
        self.closed = False

    def start(self) -> None:
        if self.closed:
            raise RuntimeError("stream is closed")
        self.started = True

    def read(self, frames: int):
        if not self.started or self.closed:
            raise RuntimeError("stream is not running")
        if self.shared.fail_read:
            raise OSError("physical read failure")
        size = frames * 2
        if not self.shared.blocks:
            # The holder keeps PTT pressed: nothing is captured yet.
            return None
        block = self.shared.blocks.pop(0)
        self.shared.delivered += 1
        return memoryview(block[:size].ljust(size, b"\x00")), False

    def close(self) -> None:
        self.closed = True


def install_stream(monkeypatch: pytest.MonkeyPatch, shared: StreamScript) -> None:
    module = types.ModuleType("sounddevice")
    module.RawInputStream = lambda **_kwargs: ScriptedStream(shared)  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "sounddevice", module)


class ModelDouble:
    """Scriptable conversation model seam matching VerifiedModelPort."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._listener = None
        self._ops: dict[str, dict[str, object]] = {}
        self.submitted: list[str] = []

    @property
    def available(self) -> bool:
        return True

    def set_response_listener(self, listener) -> None:
        self._listener = listener

    def submit(self, text, *, session_id="", generation=0):
        with self._lock:
            operation_id = str(uuid.uuid4())
            self._ops[operation_id] = {
                "state": "pending",
                "text": text,
                "session_id": session_id,
                "generation": generation,
            }
            self.submitted.append(text)
            return operation_id

    def operation_result(self, operation_id):
        with self._lock:
            record = self._ops.get(operation_id)
            if record is None:
                return None
            return types.SimpleNamespace(**record)

    def cancel_operation(self, operation_id):
        with self._lock:
            record = self._ops.get(operation_id)
            if record is None or record["state"] != "pending":
                return False
            record["state"] = "cancelled"
            return True

    def settle(self, operation_id: str, answer: str) -> None:
        with self._lock:
            record = self._ops[operation_id]
            record["state"] = "completed"
            record["answer"] = answer
            outcome = types.SimpleNamespace(
                operation_id=operation_id,
                state="completed",
                answer=answer,
                session_id=record["session_id"],
                generation=record["generation"],
                source_text=record["text"],
                detail=None,
                created_at=None,
            )
            listener = self._listener
        if listener is not None:
            listener(operation_id, outcome)


def eventually(predicate, *, timeout: float = 5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.01)
    return predicate()


class Harness:
    def __init__(self, monkeypatch: pytest.MonkeyPatch, *, stt: SyntheticSTT | None = None,
                 fail_read: bool = False, script: list[bytes] | None = None,
                 min_utterance_ms: int = 60) -> None:
        self.stream = StreamScript(script, fail_read=fail_read)
        install_stream(monkeypatch, self.stream)
        self.clock = _Clock()
        self.permissions = MicrophonePermissionController(clock=self.clock)
        config = VoiceConfig.model_validate(
            {
                "microphone_enabled": True,
                "wake_word_enabled": False,
                "follow_up_enabled": False,
                "wake_word_engine": WakeWordEngine.OPENWAKEWORD,
                "vad_engine": VadEngine.ENERGY,
                "stt_engine": SttEngine.SYNTHETIC,
                "tts_engine": TtsEngine.SYNTHETIC,
                "min_utterance_ms": min_utterance_ms,
                "max_utterance_ms": 900,
                "silence_endpoint_ms": 60,
                "max_recording_ms": 2_000,
            }
        )
        self.output = RecordingOutput()
        self.stt = stt or SyntheticSTT(default_transcript="Aether, explain what a neutron star is.")
        self.model = ModelDouble()
        clock = self.clock
        self.service = VoiceService(
            config,
            microphone=SoundDeviceMicrophone(
                self.permissions,
                sample_rate_hz=SAMPLE_RATE,
                frame_ms=BLOCK_MS,
                clock=self.clock,
            ),
            wake_word=EnergyWakeWord(sensitivity=0.1, cooldown_seconds=0.0),
            stt=self.stt,
            tts=SyntheticTTS(),
            playback=PlaybackEngine(output=self.output),
            gateway=VoiceActionGateway(VoiceActionPorts(navigation=None, tasks=None)),
            permissions=self.permissions,
            follow_up=FollowUpWindowManager(
                enabled=config.follow_up_enabled,
                window_seconds=config.follow_up_window_seconds,
                max_extensions=config.follow_up_max_extensions,
                max_total_seconds=config.follow_up_max_total_seconds,
                clock=clock,
            ),
            notifications=NotificationPolicy(clock=clock),
            acquire_frames=True,
            clock=clock,
        )
        self.service.start()
        self.bridge = VoiceBridge(self.service, model=self.model)
        ack = self.bridge.mic_authorize({"scope": "microphone_capture", "deviceId": "1"})
        assert ack["status"] == "ready", ack

    def drain(self, blocks: int) -> None:
        """Wait until the capture worker has consumed the scripted blocks
        (production holders keep PTT pressed while speaking)."""
        assert eventually(lambda: self.stream.delivered >= blocks or None, timeout=6.0)

    def press(self, interval: int) -> dict:
        return self.bridge.ptt_press({"intervalId": interval})

    def release(self, interval: int) -> dict:
        return self.bridge.ptt_release({"intervalId": interval})

    def conversation(self, operation_id: str) -> dict:
        return self.bridge.conversation_result({"operationId": operation_id})

    def shutdown(self) -> None:
        self.service.shutdown()



TERMINAL_STATES = {"completed", "failed", "cancelled", "unavailable"}


def settled_entry(harness: Harness, operation_id: str) -> dict | None:
    entry = harness.conversation(operation_id)
    if isinstance(entry, dict) and entry.get("state") in TERMINAL_STATES:
        return entry
    return None


def test_normal_speech_explicit_release_settles_to_the_model_answer(monkeypatch):
    harness = Harness(monkeypatch, script=speech_blocks(6))
    try:
        assert harness.press(1)["status"] == "ready"
        assert eventually(lambda: harness.stream.delivered >= 1 or None)
        harness.drain(6)
        released = harness.release(1)
        assert released["status"] == "ready"
        assert released["processing"] is True
        recognition_op = str(released["operationId"])
        assert eventually(lambda: harness.model.submitted or None), "model receives the utterance"
        harness.model.settle(model_ops(harness.model)[0], "A neutron star is the collapsed core of a massive star.")
        settled = eventually(lambda: settled_entry(harness, recognition_op))
        assert settled["state"] == "completed"
        assert "neutron star" in (settled.get("response") or "")
        assert isinstance(settled.get("speech"), dict)
    finally:
        harness.shutdown()


def model_ops(model: ModelDouble) -> list[str]:
    with model._lock:
        return list(model._ops)


def test_silence_before_speech_still_recognizes(monkeypatch):
    harness = Harness(monkeypatch, script=silence_blocks(2) + speech_blocks(6))
    try:
        assert harness.press(2)["status"] == "ready"
        harness.drain(8)
        released = harness.release(2)
        recognition_op = str(released["operationId"])
        assert eventually(lambda: harness.model.submitted or None)
        harness.model.settle(model_ops(harness.model)[0], "Answer.")
        settled = eventually(lambda: settled_entry(harness, recognition_op))
        assert settled["state"] == "completed"
    finally:
        harness.shutdown()


def test_natural_endpointing_before_explicit_release_adopts_once(monkeypatch):
    """NON-PTT (wake) captures keep natural endpointing (P5-N25): the
    natural endpoint dispatches recognition once WITHOUT any shortcut, and
    a late explicit release ADOPTS that dispatch - the answer arrives under
    the RELEASE operation id (lost-adoption fix), never twice.  Controlled
    manual PTT captures no longer dispatch at a natural endpoint - see
    test_phase5_p5n25_manual_ptt_endpointing."""
    from aether.voice.audio.frames import make_frame, synth_silence

    harness = Harness(monkeypatch, min_utterance_ms=30)
    try:
        session = harness.service.session
        assert session is not None
        sid, gen = session.session_id, session.generation
        t0 = datetime.now(UTC)
        index = 0

        def feed(pcm: bytes) -> None:
            nonlocal index
            harness.service.push_frame(
                make_frame(sid, gen, index, 16_000, pcm, captured_at=t0 + timedelta(milliseconds=30 * index))
            )
            index += 1

        # Wake energy, speech, then an ordinary pause: the natural endpoint
        # dispatches recognition once by the service (no bridge release yet).
        for _ in range(3):
            feed(b"\x10\x40" * 480)
        for _ in range(4):
            feed(synth_silence(30))
        assert eventually(lambda: harness.model.submitted or None, timeout=6.0)
        assert len(harness.model.submitted) == 1, "no double dispatch"
        released = harness.release(None)
        recognition_op = str(released["operationId"])
        harness.model.settle(model_ops(harness.model)[0], "Answer.")
        # The release adopts the already-dispatched recognition: the answer
        # must arrive under the RELEASE operation id (lost-adoption fix).
        settled = eventually(lambda: settled_entry(harness, recognition_op), timeout=6.0)
        assert settled is not None
        assert settled["state"] == "completed"
        assert "answer" in (settled.get("response") or "").lower()
        assert harness.stt.calls == 1, "exactly one recognition dispatch"
    finally:
        harness.shutdown()


def test_empty_utterance_settles_as_no_utterance(monkeypatch):
    harness = Harness(monkeypatch, script=silence_blocks(4))
    try:
        assert harness.press(4)["status"] == "ready"
        harness.drain(4)
        released = harness.release(4)
        recognition_op = str(released["operationId"])
        settled = eventually(lambda: settled_entry(harness, recognition_op))
        assert settled is not None
        assert settled["failureCode"] == VoiceFailureCode.NO_UTTERANCE.value
        assert not harness.model.submitted
    finally:
        harness.shutdown()


def test_too_short_utterance_settles_as_utterance_too_short(monkeypatch):
    # The span (30 ms speech + the release's 60 ms final silence) must fall
    # below the configured minimum to exercise the too-short settlement.
    harness = Harness(monkeypatch, script=speech_blocks(1), min_utterance_ms=300)
    try:
        assert harness.press(5)["status"] == "ready"
        harness.drain(1)
        released = harness.release(5)
        recognition_op = str(released["operationId"])
        settled = eventually(lambda: settled_entry(harness, recognition_op))
        assert settled is not None
        assert settled["failureCode"] == VoiceFailureCode.UTTERANCE_TOO_SHORT.value
    finally:
        harness.shutdown()


def test_recognition_timeout_and_failure_settle_with_structured_codes(monkeypatch):
    for code in (VoiceFailureCode.RECOGNITION_TIMEOUT, VoiceFailureCode.RECOGNITION_UNAVAILABLE):
        harness = Harness(
            monkeypatch,
            stt=SyntheticSTT(default_transcript="x", fail_with=code),
            script=speech_blocks(6),
        )
        try:
            assert harness.press(6)["status"] == "ready"
            harness.drain(6)
            released = harness.release(6)
            recognition_op = str(released["operationId"])
            settled = eventually(
                lambda h=harness, op=recognition_op: settled_entry(h, op)
            )
            # P0-3: structured VoiceFailure.code drives the presentation -
            # not error.code + model-runtime classification.
            assert settled is not None
            assert settled["failureCode"] == code.value
        finally:
            harness.shutdown()


def test_cancellation_during_recognition_settles_cancelled(monkeypatch):
    gate = threading.Event()

    class GatedSTT(SyntheticSTT):
        def transcribe(self, *args, **kwargs):
            gate.wait(timeout=5.0)
            return super().transcribe(*args, **kwargs)

    harness = Harness(
        monkeypatch, stt=GatedSTT(default_transcript="explain something"), script=speech_blocks(6)
    )
    try:
        assert harness.press(7)["status"] == "ready"
        harness.drain(6)
        released = harness.release(7)
        recognition_op = str(released["operationId"])
        # Global Stop mid-recognition: cancels capture and recognition.
        cancelled = harness.bridge.ptt_cancel({})
        assert cancelled["stale"] is False
        gate.set()
        settled = eventually(lambda: settled_entry(harness, recognition_op), timeout=6.0)
        assert settled is not None
        assert settled["state"] in {"cancelled", "failed", "unavailable"}
        assert not settled.get("response"), "no stale transcript adoption"
    finally:
        harness.shutdown()


def test_revocation_during_recognition_rejects_stale_transcripts(monkeypatch):
    gate = threading.Event()

    class GatedSTT(SyntheticSTT):
        def transcribe(self, *args, **kwargs):
            gate.wait(timeout=5.0)
            return super().transcribe(*args, **kwargs)

    harness = Harness(
        monkeypatch, stt=GatedSTT(default_transcript="explain something"), script=speech_blocks(6)
    )
    try:
        assert harness.press(8)["status"] == "ready"
        harness.drain(6)
        released = harness.release(8)
        recognition_op = str(released["operationId"])
        harness.permissions.revoke()
        harness.service.disable_microphone()
        gate.set()
        settled = eventually(lambda: settled_entry(harness, recognition_op), timeout=6.0)
        assert settled is not None
        assert settled["state"] in {"cancelled", "failed", "unavailable"}
        assert not settled.get("response"), "no stale transcript adoption after revocation"
    finally:
        harness.shutdown()


def test_capture_read_failure_settles_the_interval_truthfully(monkeypatch):
    harness = Harness(monkeypatch, fail_read=True, script=speech_blocks(2))
    try:
        assert harness.press(9)["status"] == "ready"
        released = harness.release(9)
        recognition_op = str(released["operationId"])
        # The interval must reach a terminal settlement - never hang.
        settled = eventually(lambda: settled_entry(harness, recognition_op), timeout=6.0)
        assert settled is not None
        assert settled["state"] in TERMINAL_STATES
    finally:
        harness.shutdown()


def test_subsequent_capture_succeeds_without_restart(monkeypatch):
    harness = Harness(monkeypatch, script=speech_blocks(6))
    try:
        assert harness.press(10)["status"] == "ready"
        harness.drain(6)
        released = harness.release(10)
        op_one = str(released["operationId"])
        assert eventually(lambda: harness.model.submitted or None)
        harness.model.settle(model_ops(harness.model)[0], "One.")
        assert eventually(lambda: settled_entry(harness, op_one))
        # Let cycle 1's speech and lifecycle fully settle (the service
        # returns to IDLE) before the next capture - the restart-free
        # guarantee is about the RUNNING service, not about overlapping
        # capture and speech teardown.
        assert eventually(lambda: harness.service.state.value == "IDLE" or None)
        # A second capture on the SAME running service: subsequent
        # successful capture without restart.
        harness.stream.blocks.extend(speech_blocks(6))
        assert harness.press(11)["status"] == "ready"
        harness.drain(12)
        released_two = harness.release(11)
        op_two = str(released_two["operationId"])
        assert eventually(lambda: len(harness.model.submitted) >= 2 or None, timeout=6.0)
        harness.model.settle(model_ops(harness.model)[-1], "Two.")
        settled = eventually(lambda: settled_entry(harness, op_two))
        assert settled is not None
        assert settled["state"] == "completed"
    finally:
        harness.shutdown()
