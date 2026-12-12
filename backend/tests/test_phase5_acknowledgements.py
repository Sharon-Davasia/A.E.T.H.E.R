"""WP4 (P5-N10): deterministic contextual acknowledgments.

Sentence-length acks selected from bounded phrase families keyed by request
shape - NEVER model inference, no caching, no cloud, no false claims of
research/execution/approval/completed work.  The visual half is immediate
(submit envelope); the audible half is bound to the EXACT operation and is
cancelled by Stop, session replacement, shutdown or an arriving answer
(fast responses skip it).  Quiet mode and DND suppress the audible half.
"""

from __future__ import annotations

import threading
import time

from test_phase5_intent_recognition import _service

from aether.channel.voice_bridge import VerifiedModelPort, VoiceBridge
from aether.voice.presentation import (
    _ACK_FAMILIES,
    AcknowledgementPolicy,
)
from aether.voice.speakable import for_speech, join_sentences


class _RecordingScheduler:
    """Deterministic ack scheduler: records (delay, callback, cancelled)."""

    def __init__(self) -> None:
        self.calls: list[tuple[float, callable]] = []
        self.cancelled = 0

    def __call__(self, delay, fn):  # type: ignore[no-untyped-def]
        self.calls.append((delay, fn))
        handle = self
        return handle

    def start(self) -> None:
        pass

    def cancel(self) -> None:
        self.cancelled += 1


class _PendingGateway:
    """Explicitly synthetic slow async gateway (real contract shape)."""

    def __init__(self, answer: str = "Photosynthesis converts light into chemical energy.") -> None:
        self.answer = answer
        self.calls = 0
        self.started = threading.Event()
        self.release = threading.Event()

    async def generate_text(self, messages, *, max_tokens):  # type: ignore[no-untyped-def]
        self.calls += 1
        self.started.set()
        self.release.wait(timeout=10.0)
        return self.answer


# ---------------------------------------------------------------------------
# Phrase policy: deterministic families, rotation, address, no false claims.
# ---------------------------------------------------------------------------

_SHAPES = (
    ("Aether, explain how photosynthesis works.", "explain"),
    ("describe the architecture", "explain"),
    ("tell me about the review process", "explain"),
    ("compare open source and proprietary software", "compare"),
    ("what is the difference between the two", "compare"),
    ("why does the sky look blue", "causes"),
    ("what is the capital of France", "fact"),
    ("where is the config file", "fact"),
    ("artificial intelligence fascinates me", "think"),
)


def test_ack_families_are_keyed_by_request_shape() -> None:
    policy = AcknowledgementPolicy()
    for utterance, family in _SHAPES:
        phrase = policy.select(utterance)
        assert phrase in _ACK_FAMILIES[family] or phrase.replace("Sir", "{address}") in _ACK_FAMILIES[family], (
            utterance,
            phrase,
        )


def test_ack_phrases_rotate_and_vary_the_address() -> None:
    policy = AcknowledgementPolicy()
    first = policy.select("explain something")
    second = policy.select("explain something else")
    assert first != second, "consecutive acknowledgments must rotate"
    assert "Sir" in first or "Sir" in second
    # The owner's preferred address fills the slot.
    other = AcknowledgementPolicy(preferred_address="Madam")
    assert "Madam" in other.select("explain something")


def test_ack_phrases_never_claim_research_execution_or_approval() -> None:
    banned = ("research", "searched", "downloaded", "executed", "ran the", "approved", "completed", "file")
    for phrases in _ACK_FAMILIES.values():
        for phrase in phrases:
            lowered = phrase.lower()
            for word in banned:
                assert word not in lowered, (phrase, word)


def test_ack_selection_needs_no_model() -> None:
    # Pure phrase bookkeeping: construct + select without any model port.
    policy = AcknowledgementPolicy()
    assert policy.select("what is love") != ""


# ---------------------------------------------------------------------------
# Visual ack: immediate, bounded, in the submit envelope for the exact op.
# ---------------------------------------------------------------------------

def test_visual_ack_is_returned_synchronously_in_the_envelope() -> None:
    service, _tts, _ = _service()
    gateway = _PendingGateway()
    # The bridge registers the REAL unified hook (an explicit fixture model).
    bridge = VoiceBridge(service, model=VerifiedModelPort(gateway))
    try:
        service.start()
        started = time.monotonic()
        envelope = bridge.request_submit(
            {"text": "explain how photosynthesis works", "mode": "COMMAND", "source": "typed"}
        )
        elapsed = time.monotonic() - started
        assert elapsed < 0.2, f"visual ack not immediate ({elapsed:.3f}s)"
        assert envelope["responsePending"] is True
        assert isinstance(envelope["operationId"], str) and envelope["operationId"]
        assert envelope["operationId"] == service.last_conversation_operation
        ack = envelope.get("ack")
        assert isinstance(ack, str) and 0 < len(ack) <= 200
        assert ack == service.pending_ack_text
        gateway.release.set()
    finally:
        service.shutdown()


# ---------------------------------------------------------------------------
# Audible ack: exact-operation binding, cancellation, quiet/DND, fast skip.
# ---------------------------------------------------------------------------

def test_audible_ack_fires_only_while_the_operation_is_pending() -> None:
    service, tts, _ = _service()
    scheduler = _RecordingScheduler()
    service._ack_scheduler = scheduler
    service.set_conversation_submit(lambda text, session_id, generation: "op-1")
    service.start()
    service.submit_text("explain how photosynthesis works", session_id="session-1")
    assert scheduler.calls, "ack was never armed"
    delay, fire = scheduler.calls[0]
    assert abs(delay - 0.7) < 1e-6
    ack_text = service.pending_ack_text
    assert ack_text is not None
    fire()
    assert service.await_speech()
    # The spoken rendering is the speech-normalized ack (sentence-level
    # pieces join exactly); the display keeps the canonical phrase.
    assert join_sentences(tts.spoken) == for_speech(ack_text)


def test_fast_response_skips_the_ack() -> None:
    service, tts, _ = _service()
    scheduler = _RecordingScheduler()
    service._ack_scheduler = scheduler
    service.set_conversation_submit(lambda text, session_id, generation: "op-1")
    service.start()
    service.submit_text("explain how photosynthesis works", session_id="session-1")
    _delay, fire = scheduler.calls[0]
    # The answer arrives BEFORE the deadline: speak_presented disarms the ack.
    service.speak_presented("Sir, photosynthesis converts light into chemical energy.")
    assert service.await_speech()
    fire()  # late timer tick must be a no-op
    assert all("Let me" not in text for text in tts.spoken)


def test_ack_is_cancelled_by_stop_new_request_and_dnd() -> None:
    service, tts, _ = _service()
    scheduler = _RecordingScheduler()
    service._ack_scheduler = scheduler
    service.set_conversation_submit(lambda text, session_id, generation: "op-1")
    service.start()
    service.submit_text("explain how photosynthesis works", session_id="session-1")
    assert service.pending_ack_text is not None
    # Stop: deliberate cancellation releases the pending ack (never stale).
    service.interrupt_speech()
    assert service.pending_ack_text is None
    assert scheduler.cancelled >= 1

    service.submit_text("explain how volcanoes work", session_id="session-1")
    assert service.pending_ack_text is not None
    # A NEW request supersedes any earlier ack (exact-operation binding).
    service.submit_text("explain how tides work", session_id="session-1")
    assert scheduler.cancelled >= 2

    service.submit_text("explain how rain works", session_id="session-1")
    _delay, fire = scheduler.calls[-1]
    service.set_do_not_disturb(True)
    fire()
    assert all("Let me" not in text for text in tts.spoken), "ack spoke under DND"
