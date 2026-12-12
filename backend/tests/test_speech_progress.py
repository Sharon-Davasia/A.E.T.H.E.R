"""P5-N04 - truthful, operation-bound conversational speech outcomes.

Text completion is independent from speech completion: a successful text
response stays visible when speech fails.  Synthesis, playback, completion,
failure and cancellation are reported with their REAL outcomes - never
suppressed exceptions, never a lifecycle label, never a physical-audibility
claim inferred from a software playback receipt.  Failure information is
the bounded sanitized vocabulary only.
"""

from __future__ import annotations

from datetime import UTC, datetime

from aether.channel.voice_bridge import ConversationOperation, VoiceBridge
from aether.voice.audio.microphone import DisabledMicrophone
from aether.voice.audio.playback import PlaybackEngine, RecordingOutput
from aether.voice.audio.stt import SyntheticSTT
from aether.voice.audio.tts import TtsError
from aether.voice.audio.wake_word import DisabledWakeWord
from aether.voice.contracts import (
    VoiceConfig,
    VoiceFailure,
    VoiceFailureCode,
)
from aether.voice.permissions import MicrophonePermissionController
from aether.voice.routing import VoiceActionGateway, VoiceActionPorts
from aether.voice.service import VoiceService

_NOW = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)


class _FailingTTS:
    """Synthesis adapter that fails honestly (P5-N03-style bounded failure)."""

    def synthesize(self, request):  # type: ignore[no-untyped-def]
        raise TtsError(
            VoiceFailure(
                code=VoiceFailureCode.SYNTHESIS_UNAVAILABLE,
                message="requested voice is not available in the provisioned voice package",
                component="tts.kokoro",
                detail="voice:zz_unknown",
            )
        )

    def health(self):  # type: ignore[no-untyped-def]
        from aether.voice.audio.tts import SyntheticTTS

        return SyntheticTTS().health()


class _BrokenOutput(RecordingOutput):
    """Playback sink that fails at the device (real playback error)."""

    def play(self, chunk):  # type: ignore[no-untyped-def]
        from aether.voice.audio.playback import PlaybackError

        raise PlaybackError(
            VoiceFailure(
                code=VoiceFailureCode.PLAYBACK_DEVICE_FAILURE,
                message="audio device write failed",
                component="voice.playback",
            )
        )


class _Model:
    """Minimal completed-operation registry for the speech-scheduling gate."""

    def __init__(self) -> None:
        self.completed: set[str] = set()

    @property
    def available(self) -> bool:
        return True

    def operation_result(self, operation_id: str):  # type: ignore[no-untyped-def]
        if operation_id in self.completed:
            return ConversationOperation(
                operation_id=operation_id,
                state="completed",
                answer="an answer",
                detail="",
                session_id="",
                generation=0,
                source_text="",
            )
        return None

    def cancel_operation(self, operation_id: str) -> bool:  # type: ignore[no-untyped-def]
        return False

    def set_response_listener(self, listener) -> None:  # type: ignore[no-untyped-def]
        self.listener = listener

    def close(self) -> None:  # type: ignore[no-untyped-def]
        return None


def _voice(*, tts=None, output=None):  # type: ignore[no-untyped-def]
    clock_now = lambda: _NOW  # noqa: E731
    service = VoiceService(
        VoiceConfig(),
        microphone=DisabledMicrophone(),
        wake_word=DisabledWakeWord(),
        stt=SyntheticSTT(default_transcript="what time is it"),
        tts=tts if tts is not None else _SyntheticTTS(),
        playback=PlaybackEngine(output=output if output is not None else RecordingOutput()),
        permissions=MicrophonePermissionController(clock=clock_now),
        gateway=VoiceActionGateway(VoiceActionPorts()),
        acquire_frames=False,
        clock=clock_now,
    )
    return service


def _SyntheticTTS():  # type: ignore[no-untyped-def]
    from aether.voice.audio.tts import SyntheticTTS

    return SyntheticTTS()


# ---------------------------------------------------------------------------
# Service-level: the truthful speech-outcome lifecycle
# ---------------------------------------------------------------------------


def test_speech_outcome_reports_drained_software_receipt_without_audibility_claim() -> None:
    service = _voice()
    service.start()
    service.enable_microphone("s-1")
    job = service.speak_presented("Hello there. Sir")
    assert isinstance(job, str)
    assert service.await_speech(timeout_seconds=5.0)
    outcome = service.speech_outcome(job)
    assert outcome is not None
    assert outcome["stage"] == "drained"
    assert outcome["outcome"] == "completed"
    assert outcome["failure"] is None
    # A drained receipt is a SOFTWARE fact - audibility is never claimed.
    detail = outcome["detail"] or ""
    assert "software receipt" in detail
    assert "audibility not verified" in detail
    assert "audible" not in detail.replace("audibility", "")
    service.shutdown()


def test_speech_failure_never_retracts_the_text_and_is_reported_honestly() -> None:
    service = _voice(tts=_FailingTTS())
    service.start()
    service.enable_microphone("s-1")
    job = service.speak_presented("Hello there. Sir")
    assert isinstance(job, str)
    assert service.await_speech(timeout_seconds=5.0)
    outcome = service.speech_outcome(job)
    assert outcome is not None
    assert outcome["stage"] == "failed"
    assert outcome["outcome"] == "failed"
    assert outcome["failure"] == "synthesis_unavailable"
    # Bounded sanitized detail only: OUR message, never the raw diagnostic.
    detail = outcome["detail"] or ""
    assert "not available in the provisioned voice package" in detail
    assert "Traceback" not in detail
    # The typed/display path remains fully functional (text independence).
    assert service.last_presented_text == "Hello there. Sir"
    service.shutdown()


def test_playback_device_failure_is_reported_honestly() -> None:
    service = _voice(output=_BrokenOutput())
    service.start()
    service.enable_microphone("s-1")
    job = service.speak_presented("Hello there. Sir")
    assert isinstance(job, str)
    assert service.await_speech(timeout_seconds=5.0)
    outcome = service.speech_outcome(job)
    assert outcome is not None
    assert outcome["stage"] == "failed"
    assert outcome["outcome"] == "failed"
    assert outcome["failure"] == "playback_error"
    # Bounded sanitized detail (the engine's honest wrap) - never raw
    # device diagnostics.
    detail = outcome["detail"] or ""
    assert "playback device failed" in detail
    assert "Traceback" not in detail
    service.shutdown()


def test_no_session_schedules_no_speech_and_reports_none() -> None:
    service = _voice()
    service.start()
    job = service.speak_presented("Hello there. Sir")
    assert job is None
    assert service.speech_outcome(None) is None
    service.shutdown()


# ---------------------------------------------------------------------------
# Bridge-level: conversation results carry the truthful speech view and the
# text result is completed INDEPENDENTLY of the speech outcome (P5-N04)
# ---------------------------------------------------------------------------


def _settled(operation_id: str, session_id: str, generation: int) -> ConversationOperation:
    return ConversationOperation(
        operation_id=operation_id,
        state="completed",
        answer="a model answer",
        detail="",
        session_id=session_id,
        generation=generation,
        source_text="what time is it",
    )


def test_conversation_result_keeps_completed_text_when_speech_fails() -> None:
    service = _voice(tts=_FailingTTS())
    service.start()
    session = service.enable_microphone("s-1")
    model = _Model()
    bridge = VoiceBridge(service=service, model=model)  # type: ignore[arg-type]
    operation_id = "op-speech-fails"
    model.completed.add(operation_id)
    bridge._on_conversation_settled(operation_id, _settled(operation_id, session.session_id, session.generation))  # type: ignore[attr-defined]
    entry = bridge._conversation_results[operation_id]  # type: ignore[attr-defined]
    # Text completion is independent: the completed answer stands.
    assert entry["state"] == "completed"
    assert entry["response"]
    assert entry["status"] == "ready"
    # The speech view is truthful and bounded - no suppression, no claims.
    speech = entry["speech"]
    assert isinstance(speech, dict)
    assert speech["stage"] in {"scheduled", "synthesizing", "playing", "failed", "drained"}
    assert service.await_speech(timeout_seconds=5.0)
    live = bridge.conversation_result({"operationId": operation_id})
    assert live["state"] == "completed"
    assert live["response"]
    assert live["speech"]["stage"] == "failed"
    assert live["speech"]["failure"] == "synthesis_unavailable"
    assert "not available in the provisioned voice package" in (live["speech"]["detail"] or "")
    service.shutdown()


def test_conversation_result_merges_live_speech_outcome_until_drained() -> None:
    service = _voice()
    service.start()
    session = service.enable_microphone("s-1")
    model = _Model()
    bridge = VoiceBridge(service=service, model=model)  # type: ignore[arg-type]
    operation_id = "op-speech-drains"
    model.completed.add(operation_id)
    bridge._on_conversation_settled(operation_id, _settled(operation_id, session.session_id, session.generation))  # type: ignore[attr-defined]
    entry = bridge._conversation_results[operation_id]  # type: ignore[attr-defined]
    assert entry["state"] == "completed"
    assert isinstance(entry["speech"], dict)
    assert service.await_speech(timeout_seconds=5.0)
    live = bridge.conversation_result({"operationId": operation_id})
    assert live["speech"]["stage"] == "drained"
    assert live["speech"]["outcome"] == "completed"
    # The software receipt wording is preserved on the wire.
    assert "software receipt" in (live["speech"]["detail"] or "")
    service.shutdown()


def test_model_failure_reports_no_speech_and_bounded_failure_code() -> None:
    service = _voice()
    service.start()
    session = service.enable_microphone("s-1")
    model = _Model()
    bridge = VoiceBridge(service=service, model=model)  # type: ignore[arg-type]
    operation_id = "op-model-fails"
    failed = ConversationOperation(
        operation_id=operation_id,
        state="failed",
        answer="",
        detail="runtime_startup_timeout",
        session_id=session.session_id,
        generation=session.generation,
        source_text="what time is it",
    )
    bridge._on_conversation_settled(operation_id, failed)  # type: ignore[attr-defined]
    entry = bridge._conversation_results[operation_id]  # type: ignore[attr-defined]
    assert entry["state"] == "failed"
    assert entry["speech"] is None
    assert entry["failureCode"] in {
        "runtime_startup_timeout",
        "operation_failed",
    }
    service.shutdown()


# ---------------------------------------------------------------------------
# P5-N04 fix (focused review): a FALSE successful playback outcome is never
# reported.  The terminal job outcome is derived from the exact job's chunk
# identities and the sinks' ACTUAL receipts - interrupted, failed, stale,
# discarded, empty or partially played output must never become successful
# completion, and cancelled queued workers / unexpected worker exceptions
# receive honest terminal speech outcomes.
# ---------------------------------------------------------------------------


def _await_terminal(service, job, timeout_seconds=5.0):  # type: ignore[no-untyped-def]
    """Poll the speech outcome until it leaves 'pending' (bounded)."""
    import time

    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        outcome = service.speech_outcome(job)
        if outcome is not None and outcome["outcome"] != "pending":
            return outcome
        time.sleep(0.02)
    return service.speech_outcome(job)


class _ReceiptSink:
    """Scripted sink returning a FIXED receipt for every chunk."""

    def __init__(self, phase, frames_written, *, fixed_frames=None, detail="scripted"):  # type: ignore[no-untyped-def]
        from aether.voice.audio.payload import PlaybackPhase

        self.played: list[object] = []
        self._phase = phase
        self._frames = frames_written
        self._fixed_frames = fixed_frames
        self._detail = detail
        self._phase_ref = PlaybackPhase

    def __call__(self, chunk):  # type: ignore[no-untyped-def]
        from aether.voice.audio.payload import PlaybackReceipt

        frames = (
            self._fixed_frames
            if self._fixed_frames is not None
            else (
                self._frames
                if self._frames >= 0
                else chunk.audio.frame_count
            )
        )
        if self._phase is self._phase_ref.DRAINED and frames == chunk.audio.frame_count:
            self.played.append(chunk)
        return PlaybackReceipt(phase=self._phase, frames_written=frames, detail=self._detail)


class _EmptyTTS:
    """Synthesis adapter that produces NO audio (empty output)."""

    def synthesize(self, request):  # type: ignore[no-untyped-def]
        return []

    def health(self):  # type: ignore[no-untyped-def]
        return _SyntheticTTS().health()


class _CrashingTTS:
    """Synthesis adapter raising an UNEXPECTED worker exception."""

    def synthesize(self, request):  # type: ignore[no-untyped-def]
        raise ValueError("raw internals must never leak")

    def health(self):  # type: ignore[no-untyped-def]
        return _SyntheticTTS().health()


class _BlockingTTS:
    """Synthesis adapter that blocks until released (cancellation races)."""

    def __init__(self) -> None:
        import threading

        self.entered = threading.Event()
        self.release = threading.Event()
        self._inner = _SyntheticTTS()

    def synthesize(self, request):  # type: ignore[no-untyped-def]
        self.entered.set()
        self.release.wait(timeout=5.0)
        return self._inner.synthesize(request)

    def health(self):  # type: ignore[no-untyped-def]
        return self._inner.health()


class _BlockingSink:
    """Playback sink that blocks in play() until interrupted (barge-in)."""

    def __init__(self) -> None:
        import threading

        self.entered = threading.Event()
        self.release = threading.Event()
        self.played: list[object] = []

    def __call__(self, chunk):  # type: ignore[no-untyped-def]
        from aether.voice.audio.payload import PlaybackPhase, PlaybackReceipt

        self.entered.set()
        self.release.wait(timeout=5.0)
        return PlaybackReceipt(
            phase=PlaybackPhase.INTERRUPTED, frames_written=0, detail="interrupted by stop"
        )

    def interrupt(self) -> bool:
        self.release.set()
        return True


def test_interrupted_receipt_never_reports_successful_completion() -> None:
    """Exact reviewer repro: a sink returning INTERRUPTED(frames=0) must not
    settle the job as drained/completed."""
    from aether.voice.audio.payload import PlaybackPhase

    sink = _ReceiptSink(PlaybackPhase.INTERRUPTED, 0)
    service = _voice(output=sink)
    service.start()
    service.enable_microphone("s-1")
    job = service.speak_presented("Hello there. Sir")
    assert isinstance(job, str)
    assert service.await_speech(timeout_seconds=5.0)
    outcome = service.speech_outcome(job)
    assert outcome is not None
    assert outcome["stage"] != "drained"
    assert outcome["outcome"] != "completed"
    assert outcome["outcome"] == "failed"
    assert outcome["failure"] == "playback_incomplete"
    assert sink.played == [], "interrupted frames were never played"
    service.shutdown()


def test_failed_receipt_never_reports_successful_completion() -> None:
    from aether.voice.audio.payload import PlaybackPhase

    sink = _ReceiptSink(PlaybackPhase.FAILED, 0, detail="device refused")
    service = _voice(output=sink)
    service.start()
    service.enable_microphone("s-1")
    job = service.speak_presented("Hello there. Sir")
    assert isinstance(job, str)
    assert service.await_speech(timeout_seconds=5.0)
    outcome = service.speech_outcome(job)
    assert outcome is not None
    assert outcome["stage"] == "failed"
    assert outcome["outcome"] == "failed"
    assert outcome["failure"] == "playback_error"
    service.shutdown()


def test_partial_frame_accounting_never_reports_drained() -> None:
    """A drained receipt with FEWER frames than the payload requires is
    partial playback - successful completion is never reported."""
    from aether.voice.audio.payload import PlaybackPhase

    sink = _ReceiptSink(PlaybackPhase.DRAINED, -1, fixed_frames=3)  # short of any real payload
    service = _voice(output=sink)
    service.start()
    service.enable_microphone("s-1")
    job = service.speak_presented("Hello there. Sir")
    assert isinstance(job, str)
    assert service.await_speech(timeout_seconds=5.0)
    outcome = service.speech_outcome(job)
    assert outcome is not None
    assert outcome["outcome"] != "completed"
    assert outcome["failure"] == "playback_incomplete"
    service.shutdown()


def test_zero_chunks_never_report_successful_completion() -> None:
    """Empty synthesis output is honest failure - never drained/completed."""
    service = _voice(tts=_EmptyTTS())
    service.start()
    service.enable_microphone("s-1")
    job = service.speak_presented("Hello there. Sir")
    assert isinstance(job, str)
    assert service.await_speech(timeout_seconds=5.0)
    outcome = service.speech_outcome(job)
    assert outcome is not None
    assert outcome["stage"] == "failed"
    assert outcome["outcome"] == "failed"
    assert outcome["failure"] == "no_audio_produced"
    service.shutdown()


def test_cancellation_during_playback_reports_cancelled_not_completed() -> None:
    sink = _BlockingSink()
    service = _voice(output=sink)
    service.start()
    service.enable_microphone("s-1")
    job = service.speak_presented("Hello there. Sir")
    assert isinstance(job, str)
    assert sink.entered.wait(timeout=5.0), "playback did not start"
    ack = service.interrupt_speech()
    assert ack is not None
    outcome = _await_terminal(service, job)
    assert outcome is not None
    assert outcome["outcome"] != "completed"
    assert outcome["outcome"] == "cancelled"
    assert outcome["stage"] == "discarded"
    service.shutdown()


def test_cancelled_queued_worker_receives_honest_terminal_outcome() -> None:
    """A queued speech job cancelled before its worker runs is reported as
    cancelled/discarded - never left pending, never a failure, never
    completed."""
    tts = _BlockingTTS()
    service = _voice(tts=tts, output=RecordingOutput())
    service.start()
    service.enable_microphone("s-1")
    first = service.speak_presented("first answer")
    assert isinstance(first, str)
    assert tts.entered.wait(timeout=5.0), "first synthesis did not start"
    second = service.speak_presented("second answer")
    assert isinstance(second, str)
    service.interrupt_speech()
    tts.release.set()
    first_outcome = _await_terminal(service, first)
    second_outcome = _await_terminal(service, second)
    assert first_outcome is not None and second_outcome is not None
    assert first_outcome["outcome"] == "cancelled"
    assert second_outcome["outcome"] == "cancelled"
    assert second_outcome["detail"] == "cancelled before the speech worker ran"
    service.shutdown()


def test_unexpected_worker_exception_receives_honest_terminal_outcome() -> None:
    service = _voice(tts=_CrashingTTS())
    service.start()
    service.enable_microphone("s-1")
    job = service.speak_presented("Hello there. Sir")
    assert isinstance(job, str)
    outcome = _await_terminal(service, job)
    assert outcome is not None
    assert outcome["stage"] == "failed"
    assert outcome["outcome"] == "failed"
    assert outcome["failure"] == "scheduling_failed"
    assert outcome["detail"] is not None
    assert "ValueError" in outcome["detail"]
    # Sanitized: the raw exception message never reaches the outcome.
    assert "raw internals" not in outcome["detail"]
    service.shutdown()


class _RaisingAbortSink:
    """SoundDevice-like sink: an interrupted write RAISES (P5-N08/N12)."""

    def __init__(self, *, raise_on_interrupt: bool = True) -> None:
        import threading

        self.entered = threading.Event()
        self.release = threading.Event()
        self.raise_on_interrupt = raise_on_interrupt
        self.interrupted = False
        self.plays = 0

    def __call__(self, chunk):  # type: ignore[no-untyped-def]
        self.entered.set()
        self.release.wait(timeout=5.0)
        self.plays += 1
        if self.raise_on_interrupt and self.interrupted:
            raise RuntimeError("device write aborted")
        from aether.voice.audio.payload import PlaybackPhase, PlaybackReceipt

        return PlaybackReceipt(
            phase=PlaybackPhase.DRAINED,
            frames_written=chunk.audio.frame_count,
            detail="device stream drained",
        )

    def interrupt(self) -> bool:
        self.interrupted = True
        self.release.set()
        return True


def test_deliberate_stop_mid_write_is_intentional_cancellation_not_playback_error() -> None:
    """P5-N08/N12: a deliberate Stop aborting the active device write is
    verified intentional cancellation ("aborted by intentional stop") -
    never a generic playback_error failure."""
    sink = _RaisingAbortSink()
    service = _voice(output=sink)
    service.start()
    service.enable_microphone("s-1")
    job = service.speak_presented("Hello there. Sir")
    assert isinstance(job, str)
    assert sink.entered.wait(timeout=5.0), "playback did not start"
    ack = service.interrupt_speech()
    assert ack is not None
    outcome = _await_terminal(service, job)
    assert outcome is not None
    assert outcome["stage"] == "discarded"
    assert outcome["outcome"] == "cancelled"
    assert outcome["failure"] is None
    records = [r for r in service._playback.records if r.detail == "aborted by intentional stop"]
    assert records, "intentional abort was not retired with its exact reason"
    service.shutdown()


class _UnexpectedFailureSink:
    """SoundDevice-like sink failing unexpectedly (no interruption at all)."""

    def __init__(self) -> None:
        self.plays = 0

    def __call__(self, chunk):  # type: ignore[no-untyped-def]
        self.plays += 1
        raise RuntimeError("device write failed unexpectedly")


def test_unexpected_write_failure_still_reports_playback_error() -> None:
    """A GENUINE unexpected device failure keeps the playback_error outcome -
    only verified intentional cancellation is reclassified (P5-N08/N12)."""
    sink = _UnexpectedFailureSink()
    service = _voice(output=sink)
    service.start()
    service.enable_microphone("s-1")
    job = service.speak_presented("Hello there. Sir")
    assert isinstance(job, str)
    outcome = _await_terminal(service, job)
    assert outcome is not None
    assert outcome["stage"] == "failed"
    assert outcome["outcome"] == "failed"
    assert outcome["failure"] == "playback_error"
    service.shutdown()
