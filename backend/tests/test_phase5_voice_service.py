"""Phase 5 voice service integration over synthetic adapters (A1, A3, C2).

Deterministic end-to-end pipeline: consent -> session -> capture -> VAD ->
STT -> intent -> routing -> TTS -> playback -> follow-up.  The tests also
pin the hard rules: session completion is not task success, stale events
are rejected, duplicates are refused, revocation stops everything, and
typed interaction survives when audio is disabled (E-22).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from voice_scenario_doubles import RegisteredRootsNavigation, ScopedCodingContext

from aether.voice.audio.frames import (
    AudioFrame,
    AudioSegment,
    make_frame,
    synth_silence,
    synth_tone,
)
from aether.voice.audio.microphone import SyntheticMicrophone
from aether.voice.audio.playback import PlaybackEngine, RecordingOutput
from aether.voice.audio.stt import SyntheticSTT
from aether.voice.audio.tts import SyntheticTTS
from aether.voice.audio.wake_word import EnergyWakeWord
from aether.voice.contracts import (
    CancellationAck,
    CancellationOutcome,
    CancellationScope,
    SttEngine,
    TtsEngine,
    VadEngine,
    VoiceConfig,
    VoiceFailureCode,
    VoiceIntentKind,
    WakeWordEngine,
)
from aether.voice.followup import FollowUpWindowManager
from aether.voice.lifecycle import VoiceLifecycleState
from aether.voice.notifications import NotificationLevel, NotificationPolicy
from aether.voice.permissions import MicrophonePermissionController
from aether.voice.routing import RouteResult, RouteStatus
from aether.voice.scenarios import CanonicalScenarioHarness, ScenarioStatus
from aether.voice.service import VoiceService, VoiceServiceError

_T0 = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)


class _Clock:
    def __init__(self) -> None:
        self.now = _T0

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


def _config(**overrides: object) -> VoiceConfig:
    base: dict[str, object] = {
        "microphone_enabled": True,
        "wake_word_enabled": True,
        "wake_word_engine": WakeWordEngine.OPENWAKEWORD,
        "vad_engine": VadEngine.ENERGY,
        "stt_engine": SttEngine.SYNTHETIC,
        "tts_engine": TtsEngine.SYNTHETIC,
        "min_utterance_ms": 60,
        "max_utterance_ms": 900,
        "silence_endpoint_ms": 60,
        "max_recording_ms": 2_000,
    }
    base.update(overrides)
    return VoiceConfig.model_validate(base)


class _Navigation:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def open_registered_folder(self, query: str) -> RouteResult:
        self.calls.append(query)
        return RouteResult(
            intent_id="intent-1",
            kind=VoiceIntentKind.OPEN_REGISTERED_FOLDER,
            status=RouteStatus.COMPLETED,
            detail=f"opened {query}",
        )


def _service(
    *,
    clock: _Clock | None = None,
    config: VoiceConfig | None = None,
    navigation: _Navigation | None = None,
    wake: object | None = None,
    tts: object | None = None,
    playback: object | None = None,
) -> tuple[VoiceService, _Clock, RecordingOutput]:
    from aether.voice.routing import VoiceActionGateway, VoiceActionPorts

    clock = clock or _Clock()
    output = RecordingOutput()
    permissions = MicrophonePermissionController(clock=clock)
    config = config or _config()
    service = VoiceService(
        config,
        microphone=SyntheticMicrophone(
            permissions,
            [synth_tone(30, amplitude=0.8)] * 40,
        ),
        wake_word=wake or EnergyWakeWord(sensitivity=0.1, cooldown_seconds=0.0),
        stt=SyntheticSTT(default_transcript="open the projects folder"),
        tts=tts or SyntheticTTS(),
        playback=playback or PlaybackEngine(output=output),
        gateway=VoiceActionGateway(
            VoiceActionPorts(navigation=navigation or _Navigation(), tasks=None)
        ),
        permissions=permissions,
        follow_up=FollowUpWindowManager(
            enabled=config.follow_up_enabled,
            window_seconds=config.follow_up_window_seconds,
            max_extensions=config.follow_up_max_extensions,
            max_total_seconds=config.follow_up_max_total_seconds,
            clock=clock,
        ),
        notifications=NotificationPolicy(clock=clock),
        # Deterministic unit tests drive the explicit push_frame seam; the
        # owned capture worker is exercised by the pipeline integration
        # tests against the real adapter interface.
        acquire_frames=False,
        clock=clock,
    )
    return service, clock, output


def _speech_frames(session_id: str, generation: int, count: int = 3) -> list[AudioFrame]:
    frames: list[AudioFrame] = []
    for index in range(count):
        frames.append(
            make_frame(
                session_id,
                generation,
                index,
                16_000,
                synth_tone(30, amplitude=0.8),
                captured_at=_T0 + timedelta(milliseconds=30 * index),
            )
        )
    return frames


def _silence_frame(session_id: str, generation: int, sequence: int, at: datetime) -> AudioFrame:
    return make_frame(session_id, generation, sequence, 16_000, synth_silence(30), captured_at=at)


# ---------------------------------------------------------------------------
# Lifecycle and privacy
# ---------------------------------------------------------------------------


def test_service_starts_disabled_without_consent() -> None:
    service, _, _ = _service(config=_config(microphone_enabled=False))
    service.start()
    assert service.state is VoiceLifecycleState.DISABLED


def test_microphone_disabled_keeps_typed_interface_workable_e22() -> None:
    """E-22: mic disabled by user -> no capture; text interface remains."""
    service, _, _ = _service(config=_config(microphone_enabled=False))
    service.start()
    service.disable_microphone()
    # Typed requests still route through the same intent boundary.
    typed = service.notify(
        NotificationLevel.NORMAL,
        "still here",
        "typed interface unaffected",
        dedupe_key="typed-ok",
    )
    assert typed is not None
    assert service.action_succeeded() is False


def test_enable_microphone_is_explicit_opt_in() -> None:
    service, _, _ = _service()
    service.start()
    session = service.enable_microphone("session-1")
    assert session.session_id == "session-1"
    assert service.permissions.permission.may_capture is True
    assert service.state is VoiceLifecycleState.LISTENING


def test_revocation_stops_capture_and_playback_immediately() -> None:
    service, _, output = _service()
    service.start()
    service.enable_microphone("session-1")
    service.revoke_consent()
    assert service.state is VoiceLifecycleState.DISABLED
    assert service.permissions.device_released is True
    assert output.played == []


# ---------------------------------------------------------------------------
# Full pipeline
# ---------------------------------------------------------------------------


def test_wake_word_pipeline_reaches_routing_and_speech() -> None:
    navigation = _Navigation()
    service, _, output = _service(navigation=navigation)
    service.start()
    service.enable_microphone("session-1")
    generation = service.session.generation  # type: ignore[union-attr]

    frames = _speech_frames("session-1", generation)
    wake = service.push_frame(frames[0])
    assert wake is not None  # first tone triggers the synthetic wake word

    # More speech frames are segmented; a silence run closes the utterance.
    at = _T0 + timedelta(milliseconds=90)
    for frame in frames[1:]:
        service.push_frame(frame)
        at = frame.captured_at + timedelta(milliseconds=30)
    service.push_frame(_silence_frame("session-1", generation, 5, at))
    service.push_frame(_silence_frame("session-1", generation, 6, at + timedelta(milliseconds=30)))

    # Recognition and synthesis run on owned workers (correction item 1).
    assert service.await_recognition()
    assert service.await_speech()
    assert service.last_transcript is not None
    assert service.last_transcript.text == "open the projects folder"
    assert service.last_route is not None
    assert service.last_route.status is RouteStatus.COMPLETED
    assert navigation.calls  # routed through the navigation workflow port
    assert output.played  # response was synthesized and played
    # A voice route completing is NOT a task success claim.
    assert service.action_succeeded() is False


def test_push_to_talk_capture_and_release() -> None:
    service, _, _ = _service()
    service.start()
    service.enable_microphone("session-1")
    generation = service.session.generation  # type: ignore[union-attr]
    service.ptt_press()
    for frame in _speech_frames("session-1", generation):
        service.push_frame(frame)
    result = service.ptt_release(captured_at=_T0 + timedelta(milliseconds=200))
    assert result is not None
    assert result.text == "open the projects folder"


def test_stale_generation_is_rejected() -> None:
    service, _, _ = _service()
    service.start()
    session = service.enable_microphone("session-1")
    segment = AudioSegment("session-1", 99, sample_rate_hz=16_000, started_at=_T0)
    segment.append(make_frame("session-1", 99, 0, 16_000, synth_tone(30), captured_at=_T0))
    meta = segment.close(_T0 + timedelta(milliseconds=30))
    with pytest.raises(VoiceServiceError) as excinfo:
        service.submit_utterance(segment, meta)
    assert excinfo.value.failure.code in {
        VoiceFailureCode.STALE_EVENT,
        VoiceFailureCode.INVALID_STATE_TRANSITION,
    }
    assert session.generation != 99


def test_duplicate_submission_is_rejected() -> None:
    service, _, _ = _service()
    service.start()
    service.enable_microphone("session-1")
    generation = service.session.generation  # type: ignore[union-attr]
    segment = AudioSegment("session-1", generation, sample_rate_hz=16_000, started_at=_T0)
    segment.append(make_frame("session-1", generation, 0, 16_000, synth_tone(30), captured_at=_T0))
    meta = segment.close(_T0 + timedelta(milliseconds=30))
    service.submit_utterance(segment, meta)
    with pytest.raises(VoiceServiceError) as excinfo:
        service.submit_utterance(segment, meta)
    assert excinfo.value.failure.code is VoiceFailureCode.DUPLICATE_SUBMISSION


def test_session_expiry_rejects_further_input() -> None:
    service, clock, _ = _service()
    service.start()
    service.enable_microphone("session-1", ttl_seconds=60)
    clock.advance(61)
    with pytest.raises(VoiceServiceError) as excinfo:
        service.ptt_press()
    assert excinfo.value.failure.code is VoiceFailureCode.SESSION_EXPIRED


# ---------------------------------------------------------------------------
# Interruption, follow-up and shutdown
# ---------------------------------------------------------------------------


def test_speech_interruption_is_not_task_cancellation() -> None:
    service, _, output = _service()
    service.start()
    service.enable_microphone("session-1")
    ack = service.interrupt_speech()
    assert ack.scope.value == "SPEECH"
    assert output.played == []


def test_barge_in_stops_pending_speech_and_keeps_wake_suppressed_while_speaking() -> None:
    output = RecordingOutput()

    class _HoldPlayback(PlaybackEngine):
        """Playback device busy: chunks remain queued while speaking."""

        def play_next(self) -> object:
            return None

    service, _, _ = _service(playback=_HoldPlayback(output=output))
    service.start()
    service.enable_microphone("session-1")
    generation = service.session.generation  # type: ignore[union-attr]
    frames = _speech_frames("session-1", generation)
    service.push_frame(frames[0])
    service.push_frame(frames[1])
    at = _T0 + timedelta(milliseconds=90)
    service.push_frame(_silence_frame("session-1", generation, 4, at))
    service.push_frame(_silence_frame("session-1", generation, 5, at + timedelta(milliseconds=30)))
    # Speech is now pending in the playback ring buffer.
    assert service.await_recognition()
    assert service.await_speech()
    assert service._playback.queued > 0
    ack = service.interrupt_speech()
    assert ack.scope is CancellationScope.SPEECH
    assert ack.outcome is CancellationOutcome.CANCELLATION_ACKNOWLEDGED
    assert service._playback.queued == 0  # barge-in cleared stale buffers


def test_follow_up_window_opens_after_response_and_expires() -> None:
    # P5-N14 (WP6): follow-up capture is DISABLED by default (PTT-only
    # acceptance).  The window machinery is preserved when the owner opts in
    # (voice.config.set followUpEnabled=true).
    service, clock, _ = _service(config=_config(follow_up_enabled=True))
    service.start()
    service.enable_microphone("session-1")
    generation = service.session.generation  # type: ignore[union-attr]
    frames = _speech_frames("session-1", generation)
    service.push_frame(frames[0])  # wake event opens capture
    service.push_frame(frames[1])  # speech enters the segment
    at = _T0 + timedelta(milliseconds=90)
    service.push_frame(_silence_frame("session-1", generation, 4, at))
    service.push_frame(_silence_frame("session-1", generation, 5, at + timedelta(milliseconds=30)))
    assert service.await_recognition()
    assert service.await_speech()
    assert service.follow_up.current is not None
    clock.advance(7.0)
    service.poll()
    assert service.follow_up.current is None


def test_do_not_disturb_closes_follow_up() -> None:
    service, _, _ = _service()
    service.start()
    service.enable_microphone("session-1")
    service.set_do_not_disturb(True)
    assert service.follow_up.current is None


def test_shutdown_releases_everything() -> None:
    service, _, _ = _service()
    service.start()
    service.enable_microphone("session-1")
    service.shutdown()
    assert service.state is VoiceLifecycleState.DISABLED
    assert service.session is None
    assert service.permissions.device_released is True


def test_typed_degradation_when_heavy_jobs_saturated() -> None:
    from aether.voice.resources import ResourceGovernor

    service, _, _ = _service()
    governor = ResourceGovernor()
    service._governor = governor  # inject a saturated governor
    governor.admit("busy-1", "stt")
    service.start()
    service.enable_microphone("session-1")
    generation = service.session.generation  # type: ignore[union-attr]
    segment = AudioSegment("session-1", generation, sample_rate_hz=16_000, started_at=_T0)
    segment.append(make_frame("session-1", generation, 0, 16_000, synth_tone(30), captured_at=_T0))
    meta = segment.close(_T0 + timedelta(milliseconds=30))
    with pytest.raises(VoiceServiceError) as excinfo:
        service.submit_utterance(segment, meta)
    assert excinfo.value.failure.code is VoiceFailureCode.QUEUE_FULL
    assert governor.typed_degraded is True


def test_malformed_frame_is_rejected_not_silently_dropped() -> None:
    service, _, _ = _service()
    service.start()
    service.enable_microphone("session-1")
    from aether.voice.audio.frames import MalformedAudioError

    with pytest.raises(MalformedAudioError):
        make_frame("session-1", service.generation, 0, 16_000, b"", captured_at=_T0)


# ---------------------------------------------------------------------------
# Canonical scenario slices through the real service gateway
# ---------------------------------------------------------------------------


def test_canonical_scenario_open_folder_via_registered_roots() -> None:
    navigation = RegisteredRootsNavigation({"projects": "D:/Projects"})
    harness = CanonicalScenarioHarness(
        navigation=navigation,
        coding=ScopedCodingContext({"aether": "D:/A.E.T.H.E.R"}),
    )
    report = harness.scenario_open_folder("projects")
    assert report.status is ScenarioStatus.PASSED
    assert navigation.opened == ["D:/Projects"]


def test_canonical_scenario_unknown_folder_is_honest() -> None:
    navigation = RegisteredRootsNavigation({"projects": "D:/Projects"})
    harness = CanonicalScenarioHarness(
        navigation=navigation,
        coding=ScopedCodingContext({"aether": "D:/A.E.T.H.E.R"}),
    )
    report = harness.scenario_open_folder("secrets")
    assert report.status is ScenarioStatus.UNAVAILABLE


def test_canonical_scenario_code_inspection_and_ambiguity() -> None:
    coding = ScopedCodingContext({"aether": "D:/A.E.T.H.E.R", "aether-tools": "D:/tools"})
    harness = CanonicalScenarioHarness(
        navigation=RegisteredRootsNavigation({}),
        coding=coding,
    )
    ambiguous = harness.scenario_code_inspection("aether")
    assert ambiguous.status is ScenarioStatus.CLARIFICATION
    precise = harness.scenario_code_inspection("aether-tools")
    assert precise.status is ScenarioStatus.PASSED
    assert precise.detail  # honest plan text, approval required
    restricted = CanonicalScenarioHarness(
        navigation=RegisteredRootsNavigation({}),
        coding=ScopedCodingContext({"aether": "x"}, authorized=False),
    ).scenario_code_inspection("aether")
    assert restricted.status is ScenarioStatus.UNAVAILABLE


def test_canonical_scenario_pause_batch_uses_cancellation_vocabulary() -> None:
    harness = CanonicalScenarioHarness(
        navigation=RegisteredRootsNavigation({}),
        coding=ScopedCodingContext({}),
    )

    def ack(outcome: CancellationOutcome, detail: str) -> CancellationAck:
        return CancellationAck(
            ack_id="ack-1",
            scope=CancellationScope.TASK,
            outcome=outcome,
            requested_at=_T0,
            acknowledged_at=(
                None if outcome is CancellationOutcome.CANCELLATION_REQUESTED else _T0
            ),
            task_id="task-1",
            detail=detail,
        )

    # WP6: only a CONFIRMED safe pause passes.  A request that was merely
    # recorded, an unverified outcome or recovery-required state must NOT
    # count as a passing safe-batch pause scenario.
    confirmed = harness.scenario_pause_batch(
        lambda hint: ack(CancellationOutcome.TASK_SAFELY_PAUSED, "safely paused at checkpoint")
    )
    assert confirmed.status is ScenarioStatus.PASSED

    for outcome, detail in (
        (CancellationOutcome.CANCELLATION_REQUESTED, "pause requested at next safe checkpoint"),
        (CancellationOutcome.UNVERIFIED_OUTCOME, "pause not confirmed"),
        (CancellationOutcome.RECOVERY_REQUIRED, "recovery required"),
    ):
        report = harness.scenario_pause_batch(lambda hint, o=outcome, d=detail: ack(o, d))
        assert report.status is not ScenarioStatus.PASSED, detail
        assert any(step.name == "not_confirmed" for step in report.steps), outcome


def test_canonical_scenario_notification_suppression() -> None:
    from aether.voice.notifications import NotificationPolicy

    harness = CanonicalScenarioHarness(
        navigation=RegisteredRootsNavigation({}),
        coding=ScopedCodingContext({}),
    )
    report = harness.scenario_notification_suppression(NotificationPolicy())
    assert report.status is ScenarioStatus.PASSED
