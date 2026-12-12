"""P5-N22: production clock, capture closure and recognition ownership regressions.

Authority: docs/architecture/MASTER_SPEC.md.  These regressions cover the
focused acceptance-blocker corrections of P5-N22 (P0-1..P0-4, P1) on top of
the accepted P5-N21 work: the production-default capture clock contract,
verified stream closure lifecycle, read-failure DEVICE_LOST settlement, the
atomic interval finalization shared by natural endpointing and explicit
release, publication-boundary revalidation (no resurrection of cancelled
operations), per-dispatch settlement details (no global-field
contamination) and truthful worker self-stop.

Controlled injected dependencies (scripted physical streams, SyntheticSTT,
scriptable conversation model) are TEST INFRASTRUCTURE, clearly distinct
from production hardware; no claim of Windows hardware acceptance is made
from this synthetic execution.
"""

from __future__ import annotations

import sys
import threading
import time
import types
from datetime import UTC, datetime, timedelta

import pytest
from test_phase5_capture_to_conversation import (
    BLOCK,
    Harness,
    ModelDouble,
    StreamScript,
    eventually,
    install_stream,
)

from aether.voice.audio.microphone import SoundDeviceMicrophone
from aether.voice.contracts import VoiceFailureCode
from aether.voice.workers import CaptureWorker


def model_ops(model: ModelDouble) -> list[str]:
    with model._lock:
        return list(model._ops)

TERMINAL_STATES = {"completed", "failed", "cancelled", "unavailable"}


def settled(harness: Harness, operation_id: str) -> dict | None:
    entry = harness.conversation(operation_id)
    if isinstance(entry, dict) and entry.get("state") in TERMINAL_STATES:
        return entry
    return None


# ---------------------------------------------------------------------------
# P0-1: production clock - UTC-aware default adapter timestamps.
# ---------------------------------------------------------------------------


def test_production_default_adapter_clock_is_utc_aware(monkeypatch):
    """The adapter's DEFAULT clock (no injected clock at all) must produce
    UTC-aware timestamps - the exact production-default contract a virtual
    clock would have concealed."""
    script = StreamScript()
    install_stream(monkeypatch, script)
    from aether.voice.permissions import MicrophonePermissionController

    permissions = MicrophonePermissionController()
    permissions.request_consent()
    permissions.grant_consent("session")
    permissions.note_device_reconnected("1")
    microphone = SoundDeviceMicrophone(permissions)
    stamped = microphone._clock()
    assert stamped.tzinfo is not None
    from datetime import UTC, datetime

    # Subtraction against a UTC-aware timestamp must never raise TypeError.
    delta = datetime.now(UTC) - stamped
    assert delta.total_seconds() < 60


def test_production_default_clock_flow_never_mixes_naive_and_aware(monkeypatch):
    """Capture -> segmentation -> explicit-release timestamps on the
    ADAPTER'S PRODUCTION DEFAULT CLOCK (nothing virtual injected anywhere).

    The P5-N21 defect raised ``TypeError: can't subtract offset-naive and
    offset-aware datetimes`` exactly here: default-clock frame timestamps
    met UTC-aware segmentation/release timestamps when the segment closed.
    This regression drives the REAL adapter, the REAL SpeechSegmenter and a
    release-style final offer over the default clock contract."""
    from datetime import UTC, datetime

    from aether.voice.audio.frames import make_frame, synth_silence
    from aether.voice.audio.vad import EnergyVAD, SpeechSegmenter
    from aether.voice.permissions import MicrophonePermissionController

    script = StreamScript(
        [b"\x10\x40" * BLOCK for _ in range(6)] + [b"\x00\x00" * BLOCK for _ in range(3)]
    )
    install_stream(monkeypatch, script)
    permissions = MicrophonePermissionController()
    permissions.request_consent()
    permissions.grant_consent("session", device_id="1")
    permissions.note_device_reconnected("1")
    microphone = SoundDeviceMicrophone(permissions)  # PRODUCTION DEFAULT CLOCK
    microphone.open("session", 1)
    try:
        frames = []
        for index in range(9):
            if index:
                # Production reads are WALL-PACED (one block per frame
                # period): pace so the real-timestamp spans are physical.
                time.sleep(0.035)
            frame = microphone.read()
            if frame is not None:
                frames.append(frame)
        assert frames, "the default-clock adapter produced captured frames"
        for frame in frames:
            assert frame.captured_at.tzinfo is not None, frame.captured_at
        segmenter = SpeechSegmenter(
            EnergyVAD(energy_threshold=0.02),
            session_id="session",
            generation=1,
            sample_rate_hz=16_000,
            min_utterance_ms=60,
            max_utterance_ms=900,
            silence_endpoint_ms=60,
            max_recording_ms=2_000,
            clock=lambda: datetime.now(UTC),
        )
        meta = None
        for frame in frames:
            if meta is not None:
                break  # segment closed at its natural endpoint
            meta = segmenter.offer(frame)
        if meta is None:
            # Explicit-release style final offer (UTC-aware service clock).
            release_frame = make_frame(
                "session",
                1,
                len(frames),
                16_000,
                synth_silence(60, 16_000),
                captured_at=datetime.now(UTC),
            )
            meta = segmenter.offer(release_frame)
        # Closing the segment subtracts DEFAULT-CLOCK frame timestamps from
        # UTC-aware segment timestamps - the exact P5-N21 TypeError site.
        assert meta is not None, "the segment closed over default-clock timestamps"
    finally:
        microphone.close()


# ---------------------------------------------------------------------------
# P0-2: verified closure lifecycle.
# ---------------------------------------------------------------------------


class _ClosingScript:
    """Stream script with a controllable close() failure."""

    def __init__(self) -> None:
        self.close_failures = 0
        self.close_calls = 0
        self.start_failures = 0
        self.streams: list[object] = []


class _ClosableStream:
    def __init__(self, control: _ClosableStream | None = None, script: _ClosingScript | None = None) -> None:
        self.script = script if script is not None else control
        self.started = False
        self.closed = False

    def start(self) -> None:
        if self.script.start_failures > 0:
            self.script.start_failures -= 1
            raise RuntimeError("startup failure")
        self.started = True

    def read(self, frames: int):
        if not self.started or self.closed:
            raise RuntimeError("stream is not running")
        return memoryview(b"\x00\x00" * (frames)), False

    def close(self) -> None:
        self.script.close_calls += 1
        if self.script.close_failures > 0:
            self.script.close_failures -= 1
            raise OSError("close failure")
        self.closed = True


def install_closable(monkeypatch, script: _ClosingScript) -> None:
    module = types.ModuleType("sounddevice")

    def factory(**_kwargs):
        stream = _ClosableStream(script=script)
        script.streams.append(stream)
        return stream

    module.RawInputStream = factory  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "sounddevice", module)


def test_successful_closure_is_verified_before_reuse(monkeypatch):
    script = _ClosingScript()
    install_closable(monkeypatch, script)
    from aether.voice.permissions import MicrophonePermissionController

    permissions = MicrophonePermissionController()
    permissions.request_consent()
    permissions.grant_consent("session")
    permissions.note_device_reconnected("1")
    microphone = SoundDeviceMicrophone(permissions)
    microphone.open("session", 1)
    assert microphone._stream is not None
    microphone.close()
    # Verified closure: the underlying close ran AND ownership released.
    assert script.close_calls == 1
    assert microphone._stream is None
    # New capture is only possible AFTER verified closure.
    microphone.open("session", 2)
    assert microphone._stream is not None
    microphone.close()


def test_failed_closure_retains_ownership_and_refuses_new_capture(monkeypatch):
    script = _ClosingScript()
    install_closable(monkeypatch, script)
    from aether.voice.permissions import MicrophonePermissionController

    permissions = MicrophonePermissionController()
    permissions.request_consent()
    permissions.grant_consent("session")
    permissions.note_device_reconnected("1")
    microphone = SoundDeviceMicrophone(permissions)
    microphone.open("session", 1)
    script.close_failures = 1
    with pytest.raises(Exception) as excinfo:
        microphone.close()
    failure = getattr(excinfo.value, "failure", None)
    assert failure is not None and failure.code is VoiceFailureCode.DEVICE_LOST
    # Ownership RETAINED: closure is unresolved and never falsely reported.
    assert microphone._stream is not None
    with pytest.raises(Exception) as refused:
        microphone.open("session", 2)
    refused_failure = getattr(refused.value, "failure", None)
    assert refused_failure is not None
    assert refused_failure.code is VoiceFailureCode.INVALID_STATE_TRANSITION
    # Repeated closure attempts eventually verify closure (recovery) ...
    microphone.close()
    assert script.close_calls == 2
    assert microphone._stream is None
    # ... the device recovers (the honest post-loss production path: the
    # controller requires a FRESH explicit consent after a device loss) ...
    permissions.request_consent()
    permissions.grant_consent("session")
    permissions.note_device_reconnected("1")
    # ... and only then is new capture admitted.
    microphone.open("session", 3)
    assert microphone._stream is not None
    microphone.close()


def test_startup_failure_combined_with_closure_failure_retains_ownership(monkeypatch):
    script = _ClosingScript()
    install_closable(monkeypatch, script)
    from aether.voice.permissions import MicrophonePermissionController

    permissions = MicrophonePermissionController()
    permissions.request_consent()
    permissions.grant_consent("session")
    permissions.note_device_reconnected("1")
    microphone = SoundDeviceMicrophone(permissions)
    script.start_failures = 1
    script.close_failures = 1
    with pytest.raises(Exception) as excinfo:
        microphone.open("session", 1)
    failure = getattr(excinfo.value, "failure", None)
    assert failure is not None and failure.code is VoiceFailureCode.DEVICE_UNAVAILABLE
    # The combined failure is reported honestly (startup + unresolved cleanup).
    assert "cleanup" in failure.message or "partially started" in failure.message
    # Ownership of the partially started stream is RETAINED.
    assert microphone._stream is not None
    # Closure retry verifies closure; new capture stays refused until then.
    microphone.close()
    assert microphone._stream is None
    permissions.request_consent()
    permissions.grant_consent("session")
    permissions.note_device_reconnected("1")
    microphone.open("session", 2)
    assert microphone._stream is not None
    microphone.close()


def test_worker_self_stop_never_falsely_establishes_thread_termination():
    """A stop() from inside the worker loop returns False - the thread is
    still running and termination is never claimed."""
    results: list[bool] = []
    started = threading.Event()
    holder = types.SimpleNamespace(worker=None)

    class OneShotStream:
        def __init__(self) -> None:
            self.started = False

        def start(self) -> None:
            self.started = True

        def read(self, frames: int | None = None):
            frames = frames if frames is not None else 480
            if not started.is_set():
                started.set()
                return memoryview(b"\x10\x40" * frames), False
            started.wait(2.0)
            return None

        def close(self) -> None:
            pass

    def on_frame(_frame) -> None:
        results.append(holder.worker.stop())

    worker = CaptureWorker(OneShotStream(), on_frame=on_frame)
    holder.worker = worker
    worker.start()
    assert started.wait(5.0)
    assert eventually(lambda: bool(results), timeout=5.0)
    assert results[0] is False
    worker.stop()
    assert eventually(lambda: worker.stop() is True, timeout=5.0)


# ---------------------------------------------------------------------------
# P0-4: read failure DEVICE_LOST, atomic finalization, adoption revalidation,
# per-dispatch details.
# ---------------------------------------------------------------------------


def test_capture_read_failure_settles_interval_with_device_lost(monkeypatch):
    harness = Harness(monkeypatch, fail_read=True)
    assert harness.press(1)["status"] == "ready"
    assert eventually(lambda: harness.service._capture_errors > 0, timeout=5.0)
    response = harness.release(1)
    assert response["status"] == "ready", response
    operation_id = response["operationId"]
    entry = eventually(lambda: settled(harness, operation_id), timeout=8.0)
    assert entry is not None
    assert entry["status"] == "unavailable"
    # The interval settles with the STRUCTURED device-lost failure - never an
    # unrelated terminal state.
    assert entry.get("failureCode") == "DEVICE_LOST", entry
    harness.shutdown()


def test_subsequent_successful_capture_after_read_failure(monkeypatch):
    harness = Harness(monkeypatch, fail_read=True)
    assert harness.press(1)["status"] == "ready"
    assert eventually(lambda: harness.service._capture_errors > 0, timeout=5.0)
    harness.release(1)
    # Device recovered: consent is re-established on the honest post-loss
    # path and a fresh capture completes normally without restart.
    session_id = harness.service.session.session_id
    harness.permissions.request_consent()
    harness.permissions.grant_consent(session_id)
    harness.permissions.note_device_reconnected("1")
    harness.stream.fail_read = False
    harness.stream.blocks = [b"\x10\x40" * BLOCK for _ in range(6)] + [
        b"\x00\x00" * BLOCK for _ in range(2)
    ]
    harness.stream.delivered = 0
    assert harness.press(2)["status"] == "ready"
    harness.drain(8)
    response = harness.release(2)
    assert response["status"] == "ready", response
    assert eventually(lambda: harness.model.submitted or None, timeout=8.0)
    harness.model.settle(model_ops(harness.model)[-1], "recovered answer")
    entry = eventually(lambda: settled(harness, response["operationId"]), timeout=8.0)
    assert entry is not None
    assert entry["state"] == "completed", entry
    harness.shutdown()


def test_endpointing_then_release_settles_exactly_once(monkeypatch):
    """Non-PTT (wake) natural endpointing and the late explicit release
    share the ATOMIC interval finalization (P5-N25 rework): exactly ONE
    recognition dispatch and exactly ONE settlement delivery for the owned
    interval.  Controlled manual PTT captures dispatch only at their
    release - see test_phase5_p5n25_manual_ptt_endpointing."""
    from aether.voice.audio.frames import make_frame, synth_silence

    harness = Harness(monkeypatch, min_utterance_ms=30)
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

    for _ in range(6):
        feed(b"\x10\x40" * 480)
    for _ in range(2):
        feed(synth_silence(30))
    # Natural endpointing fires during the wake capture; the explicit
    # release adopts.
    assert eventually(
        lambda: harness.service.finalization_pending_for(None) or None, timeout=6.0
    )
    deliveries: list[object] = []

    def on_settled(error, details=None):
        deliveries.append((error, details))

    result = harness.service.ptt_release(interval_id=None, wait=False, on_settled=on_settled)
    assert result is None  # adoption path: the dispatch is already owned
    assert eventually(lambda: len(deliveries) == 1, timeout=8.0)
    assert len(deliveries) == 1
    error, details = deliveries[0]
    assert error is None
    assert isinstance(details, dict)
    assert details["transcript"].text == "Aether, explain what a neutron star is."
    assert harness.stt.calls == 1
    harness.shutdown()


def test_cancellation_before_adoption_is_never_resurrected(monkeypatch):
    harness = Harness(monkeypatch)
    assert harness.press(1)["status"] == "ready"
    harness.stream.blocks = [b"\x10\x40" * BLOCK for _ in range(6)] + [
        b"\x00\x00" * BLOCK for _ in range(2)
    ]
    harness.stream.delivered = 0
    harness.drain(8)
    response = harness.release(1)
    operation_id = response["operationId"]
    conversation_op = eventually(
        lambda: (harness.bridge._conversation_adoptions and next(iter(harness.bridge._conversation_adoptions))) or None,
        timeout=8.0,
    )
    assert conversation_op is not None
    # Cancel the RECOGNITION operation BEFORE its adoption completes.
    cancelled = harness.bridge.conversation_cancel({"operationId": operation_id})
    assert cancelled.get("status") in {"ready", "refused"}, cancelled
    # The source conversation settles LATE - the cancelled adopter must not
    # be resurrected by the publication boundary.
    harness.model.settle(conversation_op, "late answer")
    entry = harness.conversation(operation_id)
    assert entry.get("state") == "cancelled", entry
    assert entry.get("response") in (None, "late answer") and entry.get("state") == "cancelled"
    harness.shutdown()


def test_late_worker_settlement_never_contaminates_another_operation(monkeypatch):
    """Per-dispatch settlement details (P0-4): each dispatch's settlement
    delivers ITS OWN transcript/presented/conversation-op - a second
    recognition can never adopt a previous operation's values from mutable
    global fields."""
    from aether.voice.audio.stt import SyntheticSTT

    harness = Harness(
        monkeypatch,
        stt=SyntheticSTT(default_transcript="first transcript"),
    )
    try:
        deliveries: list[tuple[object, dict | None]] = []

        def run_capture(interval: int) -> dict | None:
            harness.stream.blocks = [b"\x10\x40" * BLOCK for _ in range(6)] + [
                b"\x00\x00" * BLOCK for _ in range(2)
            ]
            harness.stream.delivered = 0
            assert eventually(
                lambda: harness.service._lifecycle.state.name in {"LISTENING", "IDLE"} or None,
                timeout=6.0,
            )
            assert harness.press(interval)["status"] == "ready"
            harness.drain(8)

            def on_settled(error, details=None):
                deliveries.append((error, details))

            # P5-N25 (P1): the release closes the bounded utterance and
            # dispatches its recognition (never a natural pause).
            harness.service.ptt_release(interval_id=interval, wait=False, on_settled=on_settled)
            assert eventually(lambda: len(deliveries) >= interval or None, timeout=8.0)
            return deliveries[-1][1]

        first = run_capture(1)
        assert first is not None
        assert first["transcript"].text == "first transcript", first
        harness.stt._default = "second transcript"
        second = run_capture(2)
        assert second is not None
        # The SECOND dispatch carries ITS OWN transcript - never the first's.
        assert second["transcript"].text == "second transcript", second
    finally:
        harness.shutdown()
