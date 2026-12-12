"""P5-N14 focused pre-deployment corrections (production-wiring evidence).

Correction 4: acknowledgment admission is indivisible with its enqueue
relative to Stop, operation replacement and arriving answers; an ack never
overwrites the canonical answer and never acquires follow-up capture
authority; multi-chunk synthesis drains EVERY produced chunk in bounded
batches (no omission or duplication beyond the queue bound).

Correction 3: config_set updates the LIVE FollowUpWindowManager; readback
represents actual operating state.

Correction 1 (backend half): ptt_press/release/cancel accept and echo the
exact capture-interval identity as evidence.

Correction 2 (backend half): config_set resourcePolicy is actually applied
to the runtime configuration.

All execution evidence is Linux-only; never a native Windows claim.
"""

from __future__ import annotations

import pytest
from test_phase5_acknowledgements import _RecordingScheduler
from test_phase5_intent_recognition import _service

from aether.channel.voice_bridge import VoiceBridge, VoiceBridgeRefused
from aether.voice.speakable import for_speech, join_sentences

# ---------------------------------------------------------------------------
# Correction 4: the ack admission race, deterministically reproduced.
# ---------------------------------------------------------------------------

def test_ack_fires_normally_without_a_racing_stop() -> None:
    # CONTROL: the fix must not suppress legitimate acknowledgments.
    service, tts, _ = _service()
    scheduler = _RecordingScheduler()
    service._ack_scheduler = scheduler
    service.set_conversation_submit(lambda text, session_id, generation: "op-1")
    service.start()
    service.submit_text("explain how photosynthesis works", session_id="session-1")
    _delay, fire = scheduler.calls[0]
    ack_text = service.pending_ack_text
    assert ack_text is not None
    fire()
    assert service.await_speech()
    assert join_sentences(tts.spoken) == for_speech(ack_text)


def test_ack_racing_stop_at_the_speak_admission_is_refused() -> None:
    # DETERMINISTIC reproducer for the post-lock _speak race: a Stop lands in
    # EXACTLY the gap between the ack's claim and its speak admission.  The
    # production seam is the instance's _speak entry - the racing Stop is
    # injected there so the interleaving happens on every run.
    service, tts, _ = _service()
    scheduler = _RecordingScheduler()
    service._ack_scheduler = scheduler
    original_speak = service._speak

    def racing_speak(text, session, **kwargs):  # type: ignore[no-untyped-def]
        if kwargs.get("kind") == "ack":
            service.interrupt_speech()  # the Stop races the admission gap
        return original_speak(text, session, **kwargs)

    service._speak = racing_speak  # type: ignore[method-assign]
    service.set_conversation_submit(lambda text, session_id, generation: "op-1")
    service.start()
    service.submit_text("explain how photosynthesis works", session_id="session-1")
    _delay, fire = scheduler.calls[0]
    ack_text = service.pending_ack_text
    assert ack_text is not None
    fire()
    service.await_speech()
    # The stale acknowledgment must NEVER speak after the Stop.
    assert all(text != ack_text for text in tts.spoken), "ack survived Stop at the admission gap"
    assert service.last_presented_text != ack_text


def test_ack_racing_answer_arrival_is_refused() -> None:
    # The answer arriving in the admission gap supersedes the ack the same
    # way: the claim is cleared before the enqueue, so the ack is refused.
    service, tts, _ = _service()
    scheduler = _RecordingScheduler()
    service._ack_scheduler = scheduler
    original_speak = service._speak

    def racing_speak(text, session, **kwargs):  # type: ignore[no-untyped-def]
        if kwargs.get("kind") == "ack":
            service.speak_presented("The substantive answer arrives right now.")
        return original_speak(text, session, **kwargs)

    service._speak = racing_speak  # type: ignore[method-assign]
    service.set_conversation_submit(lambda text, session_id, generation: "op-1")
    service.start()
    service.submit_text("explain how photosynthesis works", session_id="session-1")
    _delay, fire = scheduler.calls[0]
    ack_text = service.pending_ack_text
    fire()
    assert service.await_speech()
    # The substantive answer speaks; the superseded ack does not.
    assert join_sentences(tts.spoken) == for_speech("The substantive answer arrives right now.")
    assert all(text != ack_text for text in tts.spoken)


def test_ack_never_overwrites_the_canonical_answer() -> None:
    service, tts, _ = _service()
    scheduler = _RecordingScheduler()
    service._ack_scheduler = scheduler
    service.set_conversation_submit(lambda text, session_id, generation: "op-1")
    service.start()
    service.submit_text("explain how photosynthesis works", session_id="session-1")
    _delay, fire = scheduler.calls[0]
    ack_text = service.pending_ack_text
    fire()
    assert service.await_speech()
    # The ack spoke (audible feedback) but the canonical presented text is
    # NEVER the acknowledgment.
    assert join_sentences(tts.spoken) == for_speech(ack_text)
    assert service.last_presented_text != ack_text
    answer = "Sir, photosynthesis converts light into chemical energy."
    service.speak_presented(answer)
    assert service.await_speech()
    assert service.last_presented_text == answer


def test_ack_speech_never_acquires_follow_up_capture_authority() -> None:
    service, _, _ = _service()
    service.config = service.config.model_copy(update={"follow_up_enabled": True})
    scheduler = _RecordingScheduler()
    service._ack_scheduler = scheduler
    service.set_conversation_submit(lambda text, session_id, generation: "op-1")
    service.start()
    service.submit_text("explain how photosynthesis works", session_id="session-1")
    _delay, fire = scheduler.calls[0]
    fire()
    assert service.await_speech()
    # Ack speech must leave NO follow-up window open (no capture authority).
    assert service.follow_up.current is None


# ---------------------------------------------------------------------------
# Correction 4: multi-chunk synthesis beyond the queue bound.
# ---------------------------------------------------------------------------

def test_fallback_multi_chunk_piece_drains_all_beyond_the_queue_bound() -> None:
    # The complete-response fallback synthesizes a MULTI-CHUNK piece (every
    # remaining sentence in one call).  With max_pending_syntheses=1 the piece
    # exceeds the queue bound: every produced chunk must still play exactly
    # once (bounded batches, no omission or duplication).
    from test_phase5_sentence_synthesis import _RecordingTTS

    tts = _RecordingTTS(fail_on_call=2)
    service, _, _ = _service()
    service._tts = tts
    service.config = service.config.model_copy(update={"max_pending_syntheses": 1})
    service.start()
    service.enable_microphone("session-1")
    job = service.speak_presented(
        "Alpha sentence. Beta sentence. Gamma sentence. Delta sentence."
    )
    assert isinstance(job, str)
    assert service.await_speech()
    outcome = service.speech_outcome(job)
    assert outcome is not None
    assert outcome["outcome"] in {"completed", "drained"}, outcome
    # Exact receipt accounting: every produced chunk (1 + the 3-chunk
    # fallback piece) is drained exactly once - no omission, no duplication.
    played = service._playback._output.played
    ids = [chunk.event.chunk_id for chunk in played]
    assert len(ids) == len(set(ids)), f"duplicated chunk playback: {ids}"
    assert len(ids) == 4, f"chunks omitted beyond the queue bound: {ids}"


# ---------------------------------------------------------------------------
# Correction 3: config_set drives the LIVE follow-up manager + readback.
# ---------------------------------------------------------------------------

def test_config_set_updates_the_live_followup_manager_and_readback() -> None:
    service, _, _ = _service()
    bridge = VoiceBridge(service, model=None)  # config surface needs no model
    try:
        service.start()
        result = bridge.config_set(
            {"followUpEnabled": False, "followUpWindowSeconds": 3}
        )
        assert result["applied"]["followUpEnabled"] is False
        assert result["applied"]["followUpWindowSeconds"] == 3
        # The LIVE manager - not just config - reflects the change.
        assert service.follow_up.enabled is False
        assert service.follow_up.window_seconds == 3
        # Readback represents actual operating state.
        read = bridge.config_get({})
        assert read["config"]["followUpEnabled"] is False
        assert read["config"]["followUpWindowSeconds"] == 3
    finally:
        service.shutdown()


def test_config_set_resource_policy_is_actually_applied() -> None:
    service, _, _ = _service()
    bridge = VoiceBridge(service, model=None)
    try:
        service.start()
        result = bridge.config_set({"resourcePolicy": "QUIET"})
        assert result["applied"]["resourcePolicy"] == "QUIET"
        assert service.config.resource_policy.value == "QUIET", (
            "resourcePolicy reported as applied without taking effect"
        )
    finally:
        service.shutdown()


# ---------------------------------------------------------------------------
# Corrections 1+2 (P5-N15 P0-1/P0-2): the ONE interval identity contract and
# authoritative backend capture-interval ownership.
# ---------------------------------------------------------------------------

def test_ptt_interval_identity_is_accepted_and_echoed() -> None:
    # The unified representation is a bounded positive integer (JSON number).
    service, _, _ = _service()
    bridge = VoiceBridge(service, model=None)
    try:
        service.start()
        service.enable_microphone("session-1")
        pressed = bridge.ptt_press({"intervalId": 1})
        assert pressed["intervalId"] == 1
        assert service.capture_interval_id == 1
        released = bridge.ptt_release({"intervalId": 1})
        assert released["intervalId"] == 1
        cancelled = bridge.ptt_cancel({"intervalId": 2})
        assert cancelled["intervalId"] == 2
    finally:
        service.shutdown()


def test_ptt_interval_identity_is_validated() -> None:
    # Strings, booleans, zero, negatives and out-of-range values are refused
    # at the production validator.
    service, _, _ = _service()
    bridge = VoiceBridge(service, model=None)
    try:
        service.start()
        for bad in ("iv-1", "1", 0, -1, True, 1.5, 2**31, None if False else [1]):
            with pytest.raises(VoiceBridgeRefused) as excinfo:
                bridge.ptt_press({"intervalId": bad})
            assert excinfo.value.reason == "invalid_interval_id", bad
    finally:
        service.shutdown()


def test_stale_interval_release_never_transcribes_a_newer_capture() -> None:
    service, _, _ = _service()
    bridge = VoiceBridge(service, model=None)
    try:
        service.start()
        service.enable_microphone("session-1")
        bridge.ptt_press({"intervalId": 1})
        # Interval 1 is superseded: interval 2 owns the capture now.
        service.ptt_cancel_interval(1)
        bridge.ptt_press({"intervalId": 2})
        assert service.capture_interval_id == 2
        # A stale release for interval 1 is refused and MUST NOT transcribe.
        stale = bridge.ptt_release({"intervalId": 1})
        assert stale["status"] == "refused"
        assert stale["reason"] == "stale_interval"
        assert stale["operationId"] is None
        assert service.capture_interval_id == 2, "stale release touched the newer capture"
    finally:
        service.shutdown()


def test_stale_interval_cancellation_leaves_the_live_capture() -> None:
    service, _, _ = _service()
    bridge = VoiceBridge(service, model=None)
    try:
        service.start()
        service.enable_microphone("session-1")
        bridge.ptt_press({"intervalId": 1})
        service.ptt_cancel_interval(1)
        bridge.ptt_press({"intervalId": 2})
        # A stale cancellation for interval 1 must not terminate interval 2.
        stale = bridge.ptt_cancel({"intervalId": 1})
        assert stale["stale"] is True
        assert stale["reason"] == "stale_interval"
        assert service.capture_interval_id == 2, "stale cancel terminated the newer capture"
    finally:
        service.shutdown()


def test_interval_cancellation_and_global_stop_keep_distinct_authority() -> None:
    service, _, _ = _service()
    bridge = VoiceBridge(service, model=None)
    try:
        service.start()
        service.enable_microphone("session-1")
        bridge.ptt_press({"intervalId": 7})
        # Interval-specific cancellation cancels exactly its own interval.
        scoped = bridge.ptt_cancel({"intervalId": 7})
        assert scoped["stale"] is False
        assert scoped["cancellation"] is not None
        assert service.capture_interval_id is None
        # The GLOBAL Stop (no identity) keeps its intentional cancel-all
        # authority over all applicable listening and speech.
        bridge.ptt_press({"intervalId": 8})
        global_stop = bridge.ptt_cancel({})
        assert global_stop["stale"] is False
        assert global_stop["cancellation"] is not None
        assert service.capture_interval_id is None
    finally:
        service.shutdown()
