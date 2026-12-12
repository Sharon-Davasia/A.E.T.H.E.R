"""P5-N25 (P1, backend): controlled manual push-to-talk endpointing contract.

The FIRST intentional shortcut starts a bounded capture; ordinary pauses -
even longer than the natural VAD endpoint interval - must NOT dispatch
recognition; speech resumed after a pause joins the released utterance; the
SECOND intentional shortcut closes capture and authorizes recognition of
that bounded utterance exactly once.  VAD remains useful (speech detection
and honest empty rejection).  Stop, revocation, disablement, device failure,
shutdown and duration limits terminate capture safely - a timeout never
silently authorizes a partial command.  Existing non-PTT (wake) endpointing
stays unchanged.

Production service and adapter paths with faithful injected frames and
devices; no claim of Windows hardware acceptance is made from this synthetic
execution.
"""

from __future__ import annotations

import contextlib
import time
from datetime import UTC, datetime, timedelta

from test_phase5_capture_to_conversation import (
    Harness,
    eventually,
    model_ops,
    settled_entry,
    silence_blocks,
    speech_blocks,
)

from aether.voice.audio.frames import make_frame, synth_silence
from aether.voice.audio.stt import SyntheticSTT
from aether.voice.contracts import VoiceFailureCode


class RecordingSTT(SyntheticSTT):
    """SyntheticSTT that records every segment it was asked to recognize."""

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self.segments = []

    def transcribe(self, segment, **kwargs):
        self.segments.append(segment)
        return super().transcribe(segment, **kwargs)


def drain_tolerant(harness: Harness, blocks: int) -> None:
    """Wait for the scripted blocks to be delivered; tolerate an early
    capture stop (the uncorrected natural endpointing stops the worker at
    the first pause) so regressions fail at the CONTRACT assertion."""
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline and harness.stream.delivered < blocks:
        time.sleep(0.01)
    time.sleep(0.1)


def settle_model(harness: Harness, answer: str = "Answer.") -> str:
    assert eventually(lambda: harness.model.submitted or None), "model receives the utterance"
    op = model_ops(harness.model)[0]
    harness.model.settle(op, answer)
    return op


def test_pause_beyond_endpoint_never_dispatches_before_release(monkeypatch):
    """A pause longer than the natural endpoint interval must not dispatch;
    speech resumed after the pause joins the RELEASED utterance."""
    stt = RecordingSTT(default_transcript="Aether, take a note.")
    harness = Harness(
        monkeypatch,
        stt=stt,
        script=speech_blocks(4) + silence_blocks(8) + speech_blocks(4),
        min_utterance_ms=30,
    )
    try:
        assert harness.press(1)["status"] == "ready"
        drain_tolerant(harness, 16)
        # The holder keeps the shortcut pressed through the long pause:
        # NOTHING may be dispatched before the release.
        time.sleep(0.25)
        assert stt.calls == 0, "a pause must never dispatch during a manual capture"
        assert not harness.model.submitted

        released = harness.release(1)
        assert released["status"] == "ready"
        recognition_op = str(released["operationId"])
        settle_model(harness, "Both halves recorded.")
        settled = eventually(lambda: settled_entry(harness, recognition_op), timeout=8.0)
        assert settled is not None
        assert settled["state"] == "completed"
        assert stt.calls == 1, "exactly one recognition dispatch per released interval"
        # The released utterance includes the speech before AND after the pause.
        segment = stt.segments[0]
        assert segment.duration_ms >= (4 + 8 + 4) * 30, (
            f"pause and resumed speech must join the released utterance; got {segment.duration_ms} ms"
        )
    finally:
        harness.shutdown()


def test_second_shortcut_closes_and_authorizes_exactly_once(monkeypatch):
    """The release (second shortcut) closes the bounded capture and
    authorizes recognition exactly once; a duplicate release never
    dispatches again."""
    stt = RecordingSTT(default_transcript="Aether, take a note.")
    harness = Harness(monkeypatch, stt=stt, script=speech_blocks(6), min_utterance_ms=30)
    try:
        assert harness.press(2)["status"] == "ready"
        drain_tolerant(harness, 6)
        time.sleep(0.15)
        assert stt.calls == 0, "nothing dispatches before the closing shortcut"
        released = harness.release(2)
        assert released["status"] == "ready"
        recognition_op = str(released["operationId"])
        settle_model(harness)
        settled = eventually(lambda: settled_entry(harness, recognition_op), timeout=8.0)
        assert settled is not None
        assert settled["state"] == "completed"
        assert stt.calls == 1
        # A duplicate release of the same interval never starts another dispatch.
        duplicate = harness.release(2)
        assert duplicate.get("status") != "ready" or duplicate.get("processing") is not True
        time.sleep(0.1)
        assert stt.calls == 1, "exactly one dispatch per released interval"
    finally:
        harness.shutdown()


def test_empty_speech_rejected_honestly(monkeypatch):
    """Silence only: the release rejects the empty utterance honestly and
    never invents a transcript or confidence."""
    stt = RecordingSTT(default_transcript="Aether, take a note.")
    harness = Harness(monkeypatch, stt=stt, script=silence_blocks(6), min_utterance_ms=30)
    try:
        assert harness.press(3)["status"] == "ready"
        drain_tolerant(harness, 6)
        released = harness.release(3)
        recognition_op = str(released["operationId"])
        settled = eventually(lambda: settled_entry(harness, recognition_op))
        assert settled is not None
        assert settled["failureCode"] == VoiceFailureCode.NO_UTTERANCE.value
        assert not harness.model.submitted
        assert stt.calls == 0
    finally:
        harness.shutdown()


def test_stop_before_release_never_dispatches(monkeypatch):
    """Stop during the held capture (after a pause) terminates it safely -
    no unauthorized dispatch, and the later release never resurrects one."""
    stt = RecordingSTT(default_transcript="Aether, take a note.")
    harness = Harness(
        monkeypatch,
        stt=stt,
        script=speech_blocks(4) + silence_blocks(6),
        min_utterance_ms=30,
    )
    try:
        assert harness.press(4)["status"] == "ready"
        drain_tolerant(harness, 10)
        # Stop (the assistant-side cancellation) BEFORE the closing shortcut.
        harness.service.ptt_cancel_interval(4)
        time.sleep(0.15)
        assert stt.calls == 0, "Stop before release must never dispatch"
        # An honest refusal is acceptable; a dispatch is not.
        with contextlib.suppress(Exception):
            harness.release(4)
        time.sleep(0.15)
        assert stt.calls == 0, "a late release must never resurrect recognition"
        assert not harness.model.submitted
    finally:
        harness.shutdown()


def test_revocation_or_disable_before_release_never_dispatches(monkeypatch):
    """Consent revocation / assistant disablement before the closing
    shortcut terminates capture safely: no unauthorized dispatch."""
    stt = RecordingSTT(default_transcript="Aether, take a note.")
    harness = Harness(
        monkeypatch,
        stt=stt,
        script=speech_blocks(4) + silence_blocks(6),
        min_utterance_ms=30,
    )
    try:
        assert harness.press(5)["status"] == "ready"
        drain_tolerant(harness, 10)
        harness.service.revoke_consent()
        time.sleep(0.15)
        assert stt.calls == 0, "revocation before release must never dispatch"
        with contextlib.suppress(Exception):
            harness.release(5)
        time.sleep(0.15)
        assert stt.calls == 0
        assert not harness.model.submitted
    finally:
        harness.shutdown()


def test_duration_timeout_before_release_never_authorizes(monkeypatch):
    """A duration limit reached while the shortcut is still held terminates
    capture honestly: the timeout never silently authorizes a partial
    command (no dispatch), and the release never resurrects one."""
    stt = RecordingSTT(default_transcript="Aether, take a note.")
    harness = Harness(monkeypatch, stt=stt, script=speech_blocks(40), min_utterance_ms=30)
    try:
        assert harness.press(6)["status"] == "ready"
        drain_tolerant(harness, 40)
        time.sleep(0.2)
        assert stt.calls == 0, "a timeout must never authorize a partial command"
        with contextlib.suppress(Exception):
            harness.release(6)
        time.sleep(0.15)
        assert stt.calls == 0, "the release after a timeout never resurrects recognition"
        assert not harness.model.submitted
    finally:
        harness.shutdown()


def test_non_ptt_wake_endpointing_still_dispatches(monkeypatch):
    """Non-PTT (wake) captures keep their natural endpointing behaviour: the
    natural endpoint dispatches recognition WITHOUT any shortcut, and a late
    explicit release adopts the already-dispatched recognition exactly once
    (the answer settles under the release operation id)."""
    stt = RecordingSTT(default_transcript="Aether, explain stars.")
    harness = Harness(monkeypatch, stt=stt, min_utterance_ms=30)
    try:
        session = harness.service.session
        assert session is not None
        sid, gen = session.session_id, session.generation
        index = 0
        timeline = [datetime.now(UTC)]

        def feed(pcm: bytes) -> None:
            nonlocal index
            captured_at = timeline[0] + timedelta(milliseconds=30 * index)
            harness.service.push_frame(
                make_frame(sid, gen, index, 16_000, pcm, captured_at=captured_at)
            )
            index += 1

        # Wake-phrase energy, speech, then an ordinary pause: natural
        # endpointing dispatches (unchanged non-PTT behaviour).
        feed(b"\x10\x40" * 480)
        for _ in range(6):
            feed(b"\x10\x40" * 480)
        for _ in range(4):
            feed(synth_silence(30))
        assert eventually(lambda: harness.model.submitted or None, timeout=8.0), (
            "non-PTT natural endpointing must still dispatch"
        )
        assert stt.calls == 1
        # The late explicit release adopts the already-dispatched recognition
        # exactly once: the answer arrives under the RELEASE operation id.
        released = harness.release(None)
        assert released["status"] == "ready"
        recognition_op = str(released["operationId"])
        settle_model(harness, "A star is a luminous sphere of plasma.")
        settled = eventually(lambda: settled_entry(harness, recognition_op), timeout=8.0)
        assert settled is not None
        assert settled["state"] == "completed"
        assert stt.calls == 1, "no double dispatch across the adoption"
    finally:
        harness.shutdown()
