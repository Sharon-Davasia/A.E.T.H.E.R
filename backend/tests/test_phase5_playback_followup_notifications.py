"""Phase 5 playback lifecycle, barge-in, follow-up windows and notifications."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from aether.voice.audio.payload import AudioPayload, SynthesizedChunk
from aether.voice.audio.playback import PlaybackEngine, PlaybackError, RecordingOutput
from aether.voice.contracts import (
    CancellationOutcome,
    CancellationScope,
    ReferenceScope,
    SpeechChunk,
    SpeechChunkState,
    SpeechPlaybackState,
    VoiceFailureCode,
)
from aether.voice.followup import FollowUpError, FollowUpWindowManager
from aether.voice.notifications import (
    FocusObservation,
    NotificationLevel,
    NotificationPolicy,
    NotificationPresentation,
    NotificationRequest,
)

_NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)


class _Clock:
    def __init__(self) -> None:
        self.now = _NOW

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


def _chunk(
    chunk_id: str,
    *,
    session_id: str = "s-1",
    generation: int = 1,
    state: SpeechChunkState = SpeechChunkState.QUEUED,
    pcm: bytes | None = None,
) -> SynthesizedChunk:
    event = SpeechChunk(
        chunk_id=chunk_id,
        request_id="req-1",
        session_id=session_id,
        generation=generation,
        sequence=0,
        text="hello",
        state=state,
        created_at=_NOW,
        duration_ms=200,
    )
    audio = AudioPayload.from_s16le(
        pcm if pcm is not None else b"\x01\x00" * 160, sample_rate_hz=16_000
    )
    return SynthesizedChunk(event=event, audio=audio)


# ---------------------------------------------------------------------------
# Playback ring buffer (Work Packages D2, D3)
# ---------------------------------------------------------------------------


def test_playback_queue_is_bounded() -> None:
    engine = PlaybackEngine(max_chunks=2)
    engine.bind_session("s-1", 1)
    engine.enqueue(_chunk("c-1"))
    engine.enqueue(_chunk("c-2"))
    with pytest.raises(PlaybackError) as excinfo:
        engine.enqueue(_chunk("c-3"))
    assert excinfo.value.failure.code is VoiceFailureCode.QUEUE_FULL


def test_playback_rejects_stale_and_replaced_session_chunks() -> None:
    engine = PlaybackEngine()
    engine.bind_session("s-1", 1)
    with pytest.raises(PlaybackError) as excinfo:
        engine.enqueue(_chunk("c-old", session_id="s-0"))
    assert excinfo.value.failure.code is VoiceFailureCode.STALE_EVENT
    # Session replacement invalidates buffered chunks.
    engine.enqueue(_chunk("c-1"))
    engine.bind_session("s-2", 2)
    assert engine.queued == 0  # old chunk retired as stale on replacement
    played = engine.play_next()
    assert played is None  # the old chunk is stale, never played


def test_playback_rejects_non_queued_chunks() -> None:
    engine = PlaybackEngine()
    engine.bind_session("s-1", 1)
    with pytest.raises(PlaybackError):
        engine.enqueue(_chunk("c-1", state=SpeechChunkState.PLAYED))


def test_playback_stop_clears_buffers_and_acknowledges_speech_scope() -> None:
    output = RecordingOutput()
    engine = PlaybackEngine(output=output)
    engine.bind_session("s-1", 1)
    engine.enqueue(_chunk("c-1"))
    ack = engine.stop()
    assert ack.scope is CancellationScope.SPEECH
    assert ack.outcome is CancellationOutcome.CANCELLATION_ACKNOWLEDGED
    assert engine.queued == 0
    assert output.played == []


def test_playback_device_failure_is_reported() -> None:
    engine = PlaybackEngine(output=RecordingOutput(fail_after=0))
    engine.bind_session("s-1", 1)
    engine.enqueue(_chunk("c-1"))
    with pytest.raises(PlaybackError) as excinfo:
        engine.play_next()
    assert excinfo.value.failure.code is VoiceFailureCode.PLAYBACK_DEVICE_FAILURE
    assert engine.progress().state is SpeechPlaybackState.DEVICE_FAILED


def test_playback_after_revocation_never_plays() -> None:
    output = RecordingOutput()
    engine = PlaybackEngine(output=output)
    engine.bind_session("s-1", 1)
    engine.enqueue(_chunk("c-1"))
    engine.revoke()
    with pytest.raises(PlaybackError) as excinfo:
        engine.enqueue(_chunk("c-2"))
    assert excinfo.value.failure.code is VoiceFailureCode.PLAYBACK_REVOKED
    assert engine.play_next() is None
    assert output.played == []


def test_playback_plays_and_marks_played() -> None:
    output = RecordingOutput()
    engine = PlaybackEngine(output=output)
    engine.bind_session("s-1", 1)
    engine.enqueue(_chunk("c-1"))
    engine.enqueue(_chunk("c-2"))
    first = engine.play_next()
    second = engine.play_next()
    assert first is not None and first.event.state is SpeechChunkState.PLAYED
    assert second is not None and second.event.state is SpeechChunkState.PLAYED
    assert len(output.played) == 2
    assert engine.play_next() is None
    assert engine.progress().state is SpeechPlaybackState.IDLE


# ---------------------------------------------------------------------------
# Follow-up windows (Work Package E)
# ---------------------------------------------------------------------------


def test_followup_default_matches_master_spec() -> None:
    clock = _Clock()
    manager = FollowUpWindowManager(clock=clock)
    window = manager.start("s-1", authorized=True)
    assert window is not None
    assert (window.expires_at - window.started_at) == timedelta(seconds=6.0)


def test_followup_requires_authorized_active_session() -> None:
    manager = FollowUpWindowManager()
    with pytest.raises(FollowUpError):
        manager.start("s-1", authorized=False)


def test_followup_can_be_disabled() -> None:
    manager = FollowUpWindowManager(enabled=False)
    assert manager.start("s-1", authorized=True) is None


def test_followup_expires_automatically() -> None:
    clock = _Clock()
    manager = FollowUpWindowManager(clock=clock)
    manager.start("s-1", authorized=True)
    clock.advance(7.0)
    assert manager.poll() is None


def test_followup_extension_is_bounded() -> None:
    clock = _Clock()
    manager = FollowUpWindowManager(
        clock=clock, window_seconds=6.0, max_extensions=1, max_total_seconds=60.0
    )
    manager.start("s-1", authorized=True)
    extended = manager.extend_for_question("s-1")
    assert extended.extension_count == 1
    with pytest.raises(FollowUpError):
        manager.extend_for_question("s-1")


def test_followup_closes_on_privacy_events() -> None:
    manager = FollowUpWindowManager()
    manager.start("s-1", authorized=True)
    manager.close(reason="consent revoked")
    assert manager.current is None


def test_references_carry_source_scope_expiry_and_invalidation() -> None:
    clock = _Clock()
    manager = FollowUpWindowManager(clock=clock)
    ref = manager.add_reference(
        scope=ReferenceScope.SELECTED_RESOURCE,
        source="transcript:r-1",
        value="report.docx",
        ttl_seconds=6.0,
    )
    assert ref.scope is ReferenceScope.SELECTED_RESOURCE
    assert len(manager.live_references()) == 1
    clock.advance(7.0)
    assert manager.live_references() == ()
    ref2 = manager.add_reference(
        scope=ReferenceScope.ACTIVE_PROJECT,
        source="session:s-1",
        value="AETHER",
        ttl_seconds=60.0,
    )
    assert manager.invalidate_scope(ReferenceScope.ACTIVE_PROJECT, reason="project changed") == 1
    assert manager.live_references() == ()
    assert ref2.invalidated is True


def test_ambiguous_pronouns_require_clarification() -> None:
    manager = FollowUpWindowManager()
    assert manager.resolve_pronoun("that file", scope=ReferenceScope.SELECTED_RESOURCE) is None
    manager.add_reference(
        scope=ReferenceScope.SELECTED_RESOURCE,
        source="t",
        value="a.txt",
        ttl_seconds=60.0,
    )
    single = manager.resolve_pronoun("that file", scope=ReferenceScope.SELECTED_RESOURCE)
    assert single is not None and single.value == "a.txt"
    manager.add_reference(
        scope=ReferenceScope.SELECTED_RESOURCE,
        source="t",
        value="b.txt",
        ttl_seconds=60.0,
    )
    assert manager.resolve_pronoun("that file", scope=ReferenceScope.SELECTED_RESOURCE) is None


# ---------------------------------------------------------------------------
# Notifications (Work Package G)
# ---------------------------------------------------------------------------


def _request(
    level: NotificationLevel,
    *,
    key: str,
    clock: _Clock,
    ttl: float = 600.0,
    grants: bool = False,
) -> NotificationRequest:
    return NotificationRequest(
        level=level,
        title="title",
        body="body",
        dedupe_key=key,
        created_at=clock(),
        expires_at=clock() + timedelta(seconds=ttl),
        grants_task_authority=grants,
    )


def test_notification_delivery_never_grants_task_authority() -> None:
    clock = _Clock()
    with pytest.raises(ValueError):
        _request(NotificationLevel.NORMAL, key="k", clock=clock, grants=True)


def test_dnd_queues_low_priority_but_critical_stays_visible() -> None:
    clock = _Clock()
    policy = NotificationPolicy(clock=clock)
    policy.set_do_not_disturb(True)
    low = policy.decide(_request(NotificationLevel.NORMAL, key="low", clock=clock))
    assert low.presentation in {
        NotificationPresentation.QUEUED,
        NotificationPresentation.SUPPRESSED,
    }
    critical = policy.decide(_request(NotificationLevel.CRITICAL, key="crit", clock=clock))
    assert critical.presentation in {
        NotificationPresentation.VISUAL,
        NotificationPresentation.AUDIO,
    }


def test_quiet_mode_and_unknown_context_are_conservative() -> None:
    clock = _Clock()
    policy = NotificationPolicy(clock=clock)
    policy.set_quiet_mode(True)
    decision = policy.decide(_request(NotificationLevel.NORMAL, key="k1", clock=clock))
    assert decision.presentation in {
        NotificationPresentation.QUEUED,
        NotificationPresentation.SUPPRESSED,
        NotificationPresentation.VISUAL,
    }
    policy.set_quiet_mode(False)
    # Unknown (unconsented) context: conservative suppression of audio.
    conservative = policy.decide(
        _request(NotificationLevel.IMPORTANT, key="k2", clock=clock),
        focus=FocusObservation(consent=False, certainty="unknown"),
    )
    assert conservative.presentation is not NotificationPresentation.AUDIO


def test_fullscreen_suppression_requires_trusted_observation() -> None:
    clock = _Clock()
    policy = NotificationPolicy(clock=clock)
    trusted = FocusObservation(consent=True, certainty="observed", fullscreen=True)
    decision = policy.decide(
        _request(NotificationLevel.NORMAL, key="k", clock=clock), focus=trusted
    )
    assert decision.presentation in {
        NotificationPresentation.QUEUED,
        NotificationPresentation.SUPPRESSED,
        NotificationPresentation.VISUAL,
    }
    # Never inferred from microphone activity: meeting_likely is an explicit,
    # consented observation field; unconsented input stays conservative.
    untrusted = FocusObservation(consent=False, certainty="observed", meeting_likely=True)
    decision2 = policy.decide(
        _request(NotificationLevel.NORMAL, key="k2", clock=clock), focus=untrusted
    )
    assert decision2.presentation is not NotificationPresentation.AUDIO


def test_queue_expiry_dedupe_and_cancellation() -> None:
    clock = _Clock()
    policy = NotificationPolicy(clock=clock, max_queue=2)
    policy.set_quiet_mode(True)
    policy.decide(_request(NotificationLevel.NORMAL, key="dup", clock=clock))
    duplicate = policy.decide(_request(NotificationLevel.NORMAL, key="dup", clock=clock))
    assert duplicate.presentation is NotificationPresentation.SUPPRESSED
    policy.decide(_request(NotificationLevel.SILENT, key="silent", clock=clock))
    assert policy.queued_count >= 1
    assert policy.cancel("dup") is True
    clock.advance(700)
    assert policy.drain_queue() == ()


def test_queue_bounds_drop_low_priority() -> None:
    clock = _Clock()
    policy = NotificationPolicy(clock=clock, max_queue=1)
    policy.set_quiet_mode(True)
    policy.decide(_request(NotificationLevel.NORMAL, key="a", clock=clock))
    overflow = policy.decide(_request(NotificationLevel.NORMAL, key="b", clock=clock))
    assert overflow.presentation is NotificationPresentation.SUPPRESSED


def test_expired_notifications_are_suppressed() -> None:
    clock = _Clock()
    policy = NotificationPolicy(clock=clock)
    request = _request(NotificationLevel.NORMAL, key="old", clock=clock, ttl=1.0)
    clock.advance(2.0)
    decision = policy.decide(request)
    assert decision.presentation is NotificationPresentation.SUPPRESSED
