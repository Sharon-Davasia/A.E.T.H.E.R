"""WP5 (P5-N11): sentence-level incremental synthesis and playback.

Bounded sentence buffers; natural sentence boundaries; partition-exact
speech (nothing duplicated or omitted); the canonical final text stays
authoritative; cancelled operations synthesize nothing further; complete-
response fallback preserves the whole answer; per-chunk receipt accounting
and immediate interruption are unchanged.  Measurements are Linux-only
evidence - NEVER native Windows performance claims.
"""

from __future__ import annotations

import threading
import time

from test_phase5_intent_recognition import _service

from aether.voice.audio.payload import PlaybackPhase, PlaybackReceipt
from aether.voice.speakable import for_speech, join_sentences, partition_sentences


class _RecordingTTS:
    """Records each synthesis request's text (sentence-level evidence)."""

    def __init__(self, fail_on_call: int | None = None, *, block_second: bool = False) -> None:
        self.calls: list[str] = []
        self.call_times: list[float] = []
        self.fail_on_call = fail_on_call
        self.block_second = block_second
        self.entered_second = threading.Event()
        self.release_second = threading.Event()

    def synthesize(self, request):  # type: ignore[no-untyped-def]
        from aether.voice.audio.tts import SyntheticTTS

        self.calls.append(request.text)
        self.call_times.append(time.monotonic())
        if len(self.calls) == 2:
            self.entered_second.set()
            if self.block_second:
                self.release_second.wait(timeout=5.0)
        if self.fail_on_call is not None and len(self.calls) == self.fail_on_call:
            from aether.voice.audio.tts import TtsError
            from aether.voice.contracts import VoiceFailure, VoiceFailureCode

            raise TtsError(
                VoiceFailure(
                    code=VoiceFailureCode.SYNTHESIS_UNAVAILABLE,
                    message="synthetic synthesis refusal",
                    component="tts",
                )
            )
        return SyntheticTTS().synthesize(request)


class _TimingSink:
    """Records first play time (time-to-first-audio evidence)."""

    def __init__(self) -> None:
        self.play_times: list[float] = []

    def __call__(self, chunk):  # type: ignore[no-untyped-def]
        self.play_times.append(time.monotonic())
        return PlaybackReceipt(
            phase=PlaybackPhase.DRAINED,
            frames_written=chunk.audio.frame_count,
            detail="device stream drained",
        )


def test_sentence_partition_is_exact_and_natural() -> None:
    for text in (
        "One sentence. Two sentence? Three!",
        "The A. I. model works. Next one.",
        "Short",
        "Ends with an acronym A. P. I.. Next.",
    ):
        parts = partition_sentences(text)
        assert join_sentences(parts) == text, text
    parts = partition_sentences("One. Two. Three.")
    assert len(parts) == 3


def test_incremental_synthesis_speaks_every_sentence_exactly_once() -> None:
    tts = _RecordingTTS()
    service, _, _ = _service()
    service._tts = tts
    service.start()
    service.enable_microphone("session-1")
    text = "The first sentence. The second sentence? The third sentence!"
    job = service.speak_presented(text)
    assert isinstance(job, str)
    assert service.await_speech()
    assert len(tts.calls) == 3, tts.calls
    assert join_sentences(tts.calls) == for_speech(text)
    outcome = service.speech_outcome(job)
    assert outcome is not None
    assert outcome["outcome"] == "completed"
    # The canonical final text is authoritative regardless of partitioning.
    assert service.last_presented_text == text


def test_first_audio_starts_before_the_complete_synthesis() -> None:
    # Linux measurement evidence ONLY (never a native Windows claim):
    # incremental playback starts while later sentences still synthesize.
    tts = _RecordingTTS()
    sink = _TimingSink()
    service, _, _ = _service()
    service._tts = tts
    service._playback._output = sink
    service._playback._sink = None
    service.start()
    service.enable_microphone("session-1")
    job = service.speak_presented("Alpha sentence. Beta sentence. Gamma sentence.")
    assert isinstance(job, str)
    assert service.await_speech()
    assert sink.play_times, "nothing played"
    assert tts.call_times, "nothing synthesized"
    assert sink.play_times[0] < tts.call_times[-1], (
        "first audio did not start before the complete synthesis"
    )


def test_cancelled_operation_synthesizes_nothing_further() -> None:
    tts = _RecordingTTS(block_second=True)
    service, _, _ = _service()
    service._tts = tts
    service.start()
    service.enable_microphone("session-1")
    job = service.speak_presented("Alpha sentence. Beta sentence. Gamma sentence.")
    assert isinstance(job, str)
    assert tts.entered_second.wait(timeout=5.0), "second sentence never started"
    service.interrupt_speech()
    tts.release_second.set()
    assert service.await_speech()
    final = service.speech_outcome(job)
    assert final is not None
    assert final["outcome"] in {"cancelled", "failed"}
    assert final["outcome"] != "completed"
    # The third sentence was NEVER synthesized after cancellation.
    assert len(tts.calls) == 2, tts.calls


def test_complete_response_fallback_never_omits_the_answer() -> None:
    tts = _RecordingTTS(fail_on_call=2)
    service, _, _ = _service()
    service._tts = tts
    service.start()
    service.enable_microphone("session-1")
    text = "Alpha sentence. Beta sentence. Gamma sentence!"
    job = service.speak_presented(text)
    assert isinstance(job, str)
    assert service.await_speech()
    # Call 1: first sentence; call 2: refused; call 3: the complete
    # fallback stream carrying the REMAINING text in one request.
    assert len(tts.calls) == 3, tts.calls
    assert tts.calls[2] == for_speech("Beta sentence. Gamma sentence!") or join_sentences(
        [tts.calls[0], tts.calls[2]]
    ) == for_speech(text)
    outcome = service.speech_outcome(job)
    assert outcome is not None
    assert outcome["outcome"] == "completed"
