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
