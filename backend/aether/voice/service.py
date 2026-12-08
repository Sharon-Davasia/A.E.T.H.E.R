"""Voice service orchestration (Phase 5, Work Packages A1, A3).

One cohesive voice module with typed interfaces, runtime configuration,
explicit lifecycle states and dependency injection.  Lightweight listening
is separated from expensive on-demand recognition and synthesis; every
dependency is injected so tests run fully synthetic and production
adapters report truthful unavailable states.

Hard rules enforced here:

* a voice session completing NEVER implies a computer action succeeded —
  task outcomes come only from the authoritative workflow boundary;
* voice lifecycle stays separate from task execution;
* bounded queues, explicit ownership and controlled shutdown: no leaked
  microphone streams, subprocesses, audio buffers or callbacks;
* raw audio persistence is disabled; captured PCM lives only inside the
  processing call.
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from aether.voice.audio.frames import AudioFrame, AudioSegment
from aether.voice.audio.microphone import MicrophoneAdapter, MicrophoneError
from aether.voice.audio.playback import PlaybackEngine, PlaybackError
from aether.voice.audio.stt import SpeechToText, SttError
from aether.voice.audio.tts import SpeechSynthesizer, TtsError
from aether.voice.audio.vad import SpeechSegmenter, VadError, make_segmenter
from aether.voice.audio.wake_word import WakeWordDetector
from aether.voice.contracts import (
    AudioSegmentMeta,
    CancellationAck,
    CommandMode,
    ConfidenceReport,
    ListeningSession,
    RuntimeHealth,
    SynthesisRequest,
    TranscriptionResult,
    VoiceConfig,
    VoiceFailure,
    VoiceFailureCode,
    VoiceIntent,
    VoiceIntentKind,
    WakeEvent,
)
from aether.voice.followup import FollowUpError, FollowUpWindowManager
from aether.voice.intent import IntentDisposition, RoutedIntent, VoiceIntentRouter
from aether.voice.lifecycle import (
    IllegalVoiceTransition,
    VoiceLifecycle,
    VoiceLifecycleState,
)
from aether.voice.notifications import (
    FocusObservation,
    NotificationDecision,
    NotificationLevel,
    NotificationPolicy,
    NotificationRequest,
)
from aether.voice.permissions import (
    MicrophonePermissionController,
    MicrophonePermissionError,
    MicrophonePermissionState,
)
from aether.voice.presentation import PresentationLayer, ResponseKind
from aether.voice.refinement import RefinementMode, RefinementResult, Vocabulary, refine
from aether.voice.resources import AdmissionDenied, ResourceGovernor
from aether.voice.routing import RouteResult, RouteStatus, VoiceActionGateway, VoiceActionPorts
from aether.voice.workers import CaptureWorker, StageExecutor


@dataclass(frozen=True, slots=True)
class VoiceEvent:
    """One observable voice pipeline event (bounded event log)."""

    event_id: str
    kind: str
    occurred_at: datetime
    detail: str
    session_id: str | None = None
    data: dict[str, str] = field(default_factory=dict)


class VoiceServiceError(Exception):
    def __init__(self, failure: VoiceFailure) -> None:
        super().__init__(failure.message)
        self.failure = failure


_SERVICE_SCOPED_KINDS = frozenset(
    {
        VoiceIntentKind.INTERRUPT_SPEECH,
        VoiceIntentKind.DND_ENABLE,
        VoiceIntentKind.DND_DISABLE,
        VoiceIntentKind.NOTIFICATION_SUPPRESS,
        VoiceIntentKind.HELP,
        VoiceIntentKind.STATUS,
    }
)


@dataclass(frozen=True, slots=True)
class TextSubmission:
    """Honest outcome of one typed or transcript text submission."""

    disposition: IntentDisposition
    route: RouteResult | None
    detail: str
    clarification_prompt: str | None = None
    session_id: str | None = None


class VoiceService:
    """Injected, deterministic voice pipeline orchestrator."""

    def __init__(
        self,
        config: VoiceConfig,
        *,
        microphone: MicrophoneAdapter,
        wake_word: WakeWordDetector,
        stt: SpeechToText,
        tts: SpeechSynthesizer,
        playback: PlaybackEngine,
        router: VoiceIntentRouter | None = None,
        gateway: VoiceActionGateway | None = None,
        permissions: MicrophonePermissionController | None = None,
        follow_up: FollowUpWindowManager | None = None,
        notifications: NotificationPolicy | None = None,
        governor: ResourceGovernor | None = None,
        vad_model_verified: bool = False,
        vad_detector_factory: Callable[[], object] | None = None,
        vocabulary: Vocabulary | None = None,
        presentation: PresentationLayer | None = None,
        acquire_frames: bool = True,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.config = config
        self._microphone = microphone
        self._wake_word = wake_word
        self._stt = stt
        self._tts = tts
        self._playback = playback
        self._router = router or VoiceIntentRouter()
        self._gateway = gateway or VoiceActionGateway(VoiceActionPorts())
        self._permissions = permissions or MicrophonePermissionController(
            max_session_seconds=config.max_session_seconds
        )
        self._follow_up = follow_up or FollowUpWindowManager(
            enabled=config.follow_up_enabled,
            window_seconds=config.follow_up_window_seconds,
            max_extensions=config.follow_up_max_extensions,
            max_total_seconds=config.follow_up_max_total_seconds,
        )
        self._notifications = notifications or NotificationPolicy()
        self._governor = governor or ResourceGovernor(config.resource_policy)
        self._vad_model_verified = vad_model_verified
        self._vad_detector_factory = vad_detector_factory
        self._vocabulary = vocabulary or Vocabulary()
        self._presentation = presentation or PresentationLayer()
        self._last_refinement: RefinementResult | None = None
        self._last_presented_text: str | None = None
        # Owned pipeline workers (blocker 3/4): real capture acquisition and
        # bounded recognition stage execution with cancellation + shutdown.
        self._capture: CaptureWorker | None = None
        self._recognition_stage = StageExecutor(name="recognition")
        # Production acquires frames from the REAL adapter on the owned
        # capture worker.  Deterministic unit tests may set
        # ``acquire_frames=False`` to drive the explicit ``push_frame`` seam
        # instead; production composition never does.
        self._acquire_frames = acquire_frames
        self._capture_errors = 0
        self._clock = clock or (lambda: datetime.now(UTC))
        self._lifecycle = VoiceLifecycle(clock=self._clock)
        self._session: ListeningSession | None = None
        self._session_era = 0
        self._segmenter: SpeechSegmenter | None = None
        self._mode: CommandMode = config.command_mode
        self._events: list[VoiceEvent] = []
        self._processed_segments: set[str] = set()
        self._processed_frames = 0
        self._started = False
        self._last_transcript: TranscriptionResult | None = None
        self._last_route: RouteResult | None = None
        self._task_success_claimed = False  # never set True anywhere.

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    @property
    def state(self) -> VoiceLifecycleState:
        return self._lifecycle.state

    @property
    def generation(self) -> int:
        return self._lifecycle.generation

    @property
    def session(self) -> ListeningSession | None:
        return self._session

    def start(self) -> VoiceLifecycleState:
        """Bring the pipeline to IDLE (or stay DISABLED) without leaking work."""
        if self._started:
            return self._lifecycle.state
        self._started = True
        if self.config.microphone_enabled:
            # Config enabling is not consent; capture still requires the
            # explicit session-bound opt-in through the permissions gate.
            self._transition(VoiceLifecycleState.IDLE)
        return self._lifecycle.state

    def shutdown(self) -> None:
        """Controlled shutdown: release device, buffers, sessions, callbacks."""
        try:
            self._playback.shutdown()
        finally:
            try:
                self._stop_capture()
                self._recognition_stage.shutdown(timeout_seconds=2.0)
            finally:
                self._permissions.disable()
                self._session = None
                self._segmenter = None
                self._follow_up.close(reason="shutdown")
                self._lifecycle.force(VoiceLifecycleState.DISABLED)
                self._started = False
                self._record("shutdown", "voice pipeline shut down; resources released")

    # ------------------------------------------------------------------
    # Microphone / sessions (Work Packages B1, A3)
    # ------------------------------------------------------------------

    def request_microphone_consent(self) -> str:
        self._permissions.request_consent()
        self._record("mic_consent_requested", "microphone consent requested")
        return self._permissions.state.value

    def enable_microphone(
        self,
        session_id: str,
        *,
        device_id: str | None = None,
        ttl_seconds: float | None = None,
    ) -> ListeningSession:
        """Explicit opt-in: grant session-bound consent and open a session."""
        if self._lifecycle.state is VoiceLifecycleState.DISABLED:
            self._transition(VoiceLifecycleState.IDLE)
        self._permissions.grant_consent(session_id, device_id=device_id, ttl_seconds=ttl_seconds)
        self._wake_word.mark_playback_active(False)
        return self._begin_session(session_id)

    def disable_microphone(self) -> None:
        """Immediate privacy disable (R-012, E-22)."""
        self._playback.revoke(reason="microphone disabled")
        self._permissions.disable()
        self._session = None
        self._segmenter = None
        self._follow_up.close(reason="microphone disabled")
        self._lifecycle.force(VoiceLifecycleState.DISABLED)
        self._record("mic_disabled", "microphone capture disabled; typed input unaffected")

    def revoke_consent(self) -> None:
        self._playback.revoke(reason="consent revoked")
        # Consent revocation closes the ACTUAL capture stream immediately and
        # clears buffered audio; nothing may restart it afterwards (WP-I).
        with contextlib.suppress(Exception):
            self._stop_capture()
        self._permissions.revoke()
        self._session = None
        self._segmenter = None
        self._follow_up.close(reason="consent revoked")
        self._lifecycle.force(VoiceLifecycleState.DISABLED)
        self._record("privacy_revoke", "microphone consent revoked immediately")

    @property
    def do_not_disturb(self) -> bool:
        return self._notifications.dnd_enabled

    @property
    def quiet_mode(self) -> bool:
        return self._notifications.quiet_enabled

    def open_session(self, session_id: str) -> ListeningSession:
        """Open the session *identity* without granting capture consent.

        Typed interaction, notifications and routing run under this identity
        with the microphone disabled — WP10-14: a disabled microphone leaves
        typed interaction fully functional.  Capture authorization remains a
        separate, explicit opt-in (:meth:`enable_microphone`).
        """
        if self._session is not None and self._session.session_id == session_id:
            return self._session
        return self._begin_session(session_id)

    def _begin_session(self, session_id: str) -> ListeningSession:
        now = self._clock()
        # Session-identity generation: bumped per session so frames,
        # transcripts and synthesis chunks from a replaced session are
        # rejected as stale, independent of pipeline state transitions.
        self._session_era += 1
        generation = self._session_era
        session = ListeningSession(
            session_id=session_id,
            generation=generation,
            started_at=now,
            expires_at=now + timedelta(seconds=self.config.max_session_seconds),
            mode=self._mode,
        )
        self._session = session
        # Session replacement invalidates every buffered speech chunk.
        self._playback.bind_session(session_id, generation)
        if self._lifecycle.state is VoiceLifecycleState.DISABLED:
            self._transition(VoiceLifecycleState.IDLE)
        if self._lifecycle.state is VoiceLifecycleState.IDLE:
            self._transition(VoiceLifecycleState.LISTENING)
        self._record(
            "session_started",
            f"listening session {session_id} opened",
            session_id=session_id,
        )
        return session

    # ------------------------------------------------------------------
    # Push-to-talk and frame intake (Work Packages B2, B3, B4)
    # ------------------------------------------------------------------

    def ptt_press(self) -> None:
        """Begin push-to-talk capture (fallback when wake word is unavailable)."""
        session = self._require_session()
        self._open_capture(session)
        self._record("ptt_press", "push-to-talk capture started", session.session_id)

    def ptt_release(self, *, captured_at: datetime | None = None) -> TranscriptionResult | None:
        """End push-to-talk capture: close the segment and recognize it."""
        session = self._require_session()
        segmenter = self._segmenter
        if segmenter is None:
            raise self._fail(
                VoiceFailureCode.INVALID_STATE_TRANSITION,
                "push-to-talk release without an active capture",
            )
        # Release ends capture exactly at the button: feed a final silent
        # frame so endpointing closes the utterance deterministically.
        from aether.voice.audio.frames import make_frame, synth_silence

        frame = make_frame(
            session.session_id,
            session.generation,
            0,
            self.config.sample_rate_hz,
            synth_silence(self.config.silence_endpoint_ms, self.config.sample_rate_hz),
            captured_at=captured_at or self._clock(),
        )
        try:
            meta = segmenter.offer(frame)
        except VadError as exc:
            self._segmenter = None
            self._stop_capture()
            self._to_idle()
            if exc.failure.code in {
                VoiceFailureCode.UTTERANCE_TOO_SHORT,
                VoiceFailureCode.UTTERANCE_TOO_LONG,
            }:
                self._record("segment_rejected", exc.failure.message, session.session_id)
                return None
            raise VoiceServiceError(exc.failure) from exc
        self._segmenter = None
        self._stop_capture()
        if meta is None:
            self._to_idle()
            return None
        return self._transcribe_and_route(session, meta, _last_segment(segmenter))

    def push_frame(self, frame: AudioFrame) -> WakeEvent | None:
        """Feed one captured frame through wake word / segmentation."""
        session = self._require_session()
        self._authorize(session)
        self._processed_frames += 1
        if self._processed_frames > 2_000_000:
            raise self._fail(VoiceFailureCode.BOUND_EXCEEDED, "frame intake bound exceeded")

        # Playback self-trigger mitigation: while the assistant speaks,
        # wake-word analysis is suppressed to prevent response loops.
        self._wake_word.mark_playback_active(self._lifecycle.state is VoiceLifecycleState.SPEAKING)

        if self._segmenter is not None:
            self._offer_frame(frame)
            return None

        wake = self._wake_word.analyze(frame)
        if wake is None:
            return None
        self._record("wake", f"wake phrase '{wake.phrase}' detected", session.session_id)
        if self._lifecycle.state is VoiceLifecycleState.SPEAKING:
            # Authorized barge-in: stop pending speech first.
            self.interrupt_speech()
        self._open_capture(session)
        return wake

    def _start_capture_worker(self) -> None:
        """Start the owned capture worker over the REAL adapter (blocker 3)."""
        if not self._acquire_frames:
            return
        if self._capture is not None and self._capture.running:
            return

        def on_error(exc: Exception) -> None:
            self._capture_errors += 1
            self._record(
                "capture_error", str(exc)[:200], self._session.session_id if self._session else ""
            )

        self._capture = CaptureWorker(self._microphone, on_frame=self.push_frame, on_error=on_error)
        self._capture.start()

    def _stop_capture(self) -> None:
        """Stop the capture worker and close the actual capture stream."""
        capture = self._capture
        self._capture = None
        if capture is not None:
            capture.stop()
        self._recognition_stage.cancel_all()
        with contextlib.suppress(Exception):
            self._microphone.close()

    def _open_capture(self, session: ListeningSession) -> None:
        self._authorize(session)
        try:
            self._microphone.open(
                session.session_id,
                session.generation,
                device_id=self._permissions.permission.device_id,
            )
        except MicrophoneError as exc:
            raise VoiceServiceError(exc.failure) from exc
        self._segmenter = make_segmenter(
            self.config.vad_engine,
            session_id=session.session_id,
            generation=session.generation,
            sample_rate_hz=self.config.sample_rate_hz,
            min_utterance_ms=self.config.min_utterance_ms,
            max_utterance_ms=self.config.max_utterance_ms,
            silence_endpoint_ms=self.config.silence_endpoint_ms,
            max_recording_ms=self.config.max_recording_ms,
            detector_factory=self._vad_detector_factory,  # type: ignore[arg-type]
            model_asset_verified=self._vad_model_verified,
            clock=self._clock,
        )
        if self._lifecycle.state is VoiceLifecycleState.IDLE:
            self._transition(VoiceLifecycleState.LISTENING)
        # Production frame acquisition runs on the owned capture worker
        # (blocker 3) — never through manually injected push_frame calls.
        self._start_capture_worker()

    def _offer_frame(self, frame: AudioFrame) -> None:
        session = self._require_session()
        segmenter = self._segmenter
        if segmenter is None:
            raise self._fail(
                VoiceFailureCode.INVALID_STATE_TRANSITION,
                "no active segmenter for captured frame",
            )
        try:
            meta = segmenter.offer(frame)
        except VadError as exc:
            self._segmenter = None
            self._stop_capture()
            if exc.failure.code is VoiceFailureCode.UTTERANCE_TOO_LONG:
                self._record("segment_rejected", exc.failure.message, session.session_id)
                self._to_idle()
                return
            raise VoiceServiceError(exc.failure) from exc
        if meta is None:
            return
        segment = _last_segment(segmenter)
        self._segmenter = None
        self._stop_capture()
        self._transcribe_and_route(session, meta, segment)

    # ------------------------------------------------------------------
    # Recognition and intent (Work Packages B5, C1)
    # ------------------------------------------------------------------

    def submit_utterance(
        self,
        segment: AudioSegment,
        meta: AudioSegmentMeta,
        *,
        mode: CommandMode | None = None,
    ) -> TranscriptionResult:
        """Submit one closed audio segment for recognition.

        Duplicate submissions of the same segment are rejected, and results
        from a replaced session generation are rejected as stale.
        """
        session = self._require_session()
        if meta.segment_id in self._processed_segments:
            raise self._fail(
                VoiceFailureCode.DUPLICATE_SUBMISSION,
                "this audio segment was already submitted",
            )
        self._processed_segments.add(meta.segment_id)
        if len(self._processed_segments) > 4_096:
            raise self._fail(VoiceFailureCode.BOUND_EXCEEDED, "processed-segment bound exceeded")
        return self._transcribe_and_route(session, meta, segment, mode=mode)

    def submit_text(
        self,
        text: str,
        *,
        session_id: str,
        source: str = "typed",
        mode: CommandMode = CommandMode.COMMAND,
        confidence: float | None = None,
    ) -> TextSubmission:
        """Typed and transcript text enter the SAME validated intent boundary.

        ``source="voice"`` text is wrapped as untrusted evidence
        (:class:`TranscriptionResult`) and routed through
        ``route_transcript`` — dictation/command separation, injection
        refusal and ambiguity detection all apply exactly as for captured
        audio.  Text can never carry authorization weight.
        """
        session = self._session if self._session is not None else self._begin_session(session_id)
        if source == "voice":
            report = ConfidenceReport()
            if isinstance(confidence, int | float):
                report = ConfidenceReport(
                    value=max(0.0, min(1.0, float(confidence))), source="runtime"
                )
            transcript = TranscriptionResult(
                result_id=str(uuid4()),
                segment_id=str(uuid4()),
                session_id=session.session_id,
                generation=session.generation,
                text=text,
                mode=mode,
                is_final=True,
                confidence=report,
                created_at=self._clock(),
            )
            routed = self._router.route_transcript(transcript)
        else:
            routed = self._router.route_typed(text, session_id=session.session_id)
        self._last_route = None
        self._apply_routing(session, routed)
        detail = ""
        if routed.failure is not None:
            detail = routed.failure.message
        elif routed.clarification is not None:
            detail = routed.clarification.clarification_prompt or "clarification required"
        elif self._last_route is not None:
            detail = self._last_route.detail
        return TextSubmission(
            disposition=routed.disposition,
            route=self._last_route,
            detail=detail,
            clarification_prompt=(
                routed.clarification.clarification_prompt
                if routed.clarification is not None
                else None
            ),
            session_id=session.session_id,
        )

    def _transcribe_and_route(
        self,
        session: ListeningSession,
        meta: AudioSegmentMeta,
        segment: AudioSegment,
        *,
        mode: CommandMode | None = None,
    ) -> TranscriptionResult:
        if self._lifecycle.state not in {
            VoiceLifecycleState.LISTENING,
            VoiceLifecycleState.TRANSCRIBING,
            VoiceLifecycleState.FOLLOW_UP_LISTENING,
            VoiceLifecycleState.PROCESSING,
        }:
            raise self._fail(
                VoiceFailureCode.INVALID_STATE_TRANSITION,
                f"cannot transcribe from voice state {self._lifecycle.state.value}",
            )
        if meta.session_id != session.session_id or meta.generation != session.generation:
            raise self._fail(
                VoiceFailureCode.STALE_EVENT,
                "audio segment belongs to a replaced session or stale generation",
            )
        live = self._session
        if (
            live is None
            or live.session_id != session.session_id
            or live.generation != session.generation
        ):
            raise self._fail(
                VoiceFailureCode.SESSION_REPLACED,
                "the listening session was replaced before recognition",
            )
        self._transition(VoiceLifecycleState.TRANSCRIBING)
        effective_mode = mode or self._mode
        job_id = str(uuid4())
        try:
            self._governor.admit(job_id, "stt")
        except AdmissionDenied as exc:
            self._record("degraded_typed", exc.failure.message, session.session_id)
            self._to_idle()
            raise VoiceServiceError(exc.failure) from exc
        try:
            result = self._stt.transcribe(
                segment,
                session_id=session.session_id,
                generation=session.generation,
                mode=effective_mode,
                language=self.config.stt_language,
                detect_language=self.config.stt_detect_language,
            )
        except SttError as exc:
            self._to_idle()
            raise VoiceServiceError(exc.failure) from exc
        finally:
            self._governor.release(job_id)
        self._last_transcript = result
        self._record(
            "transcription",
            "transcription refused" if result.refused else "transcription completed",
            session.session_id,
            {"result_id": result.result_id},
        )
        # WP5 (D): refinement runs between final recognition and semantic
        # intent.  The RAW recognized transcript stays in ``_last_transcript``;
        # the REFINED transcript is what semantic validation sees; every
        # applied operation is recorded and reversible.
        effective_refinement = {
            CommandMode.COMMAND: RefinementMode.CONVERSATIONAL_COMMAND,
            CommandMode.DICTATION: RefinementMode.VERBATIM,
        }.get(effective_mode, RefinementMode.CLEAN)
        refinement = refine(result.text, effective_refinement, vocabulary=self._vocabulary)
        self._last_refinement = refinement
        result_for_intent = result
        if refinement.steps:
            self._record(
                "refinement",
                "refinement applied between recognition and intent",
                session.session_id,
                {"operations": ",".join(step.operation for step in refinement.steps)},
            )
            result_for_intent = result.model_copy(update={"text": refinement.refined})
        routed = self._router.route_transcript(result_for_intent)
        self._apply_routing(session, routed)
        return result

    def _apply_routing(self, session: ListeningSession, routed: RoutedIntent) -> None:
        if routed.disposition is IntentDisposition.CLARIFICATION_REQUIRED:
            self._transition(VoiceLifecycleState.CLARIFICATION_REQUIRED)
            prompt = (
                routed.clarification.clarification_prompt if routed.clarification else None
            ) or "Please clarify."
            self._record("clarification", prompt, session.session_id)
            self._speak(
                self.present_conversational(prompt, kind=ResponseKind.CLARIFICATION),
                session,
            )
            return
        if routed.disposition is IntentDisposition.REFUSED:
            self._record(
                "intent_refused",
                routed.failure.message if routed.failure else "intent refused",
                session.session_id,
            )
            self._to_idle()
            return
        if routed.disposition is IntentDisposition.DICTATION:
            self._record(
                "dictation",
                "dictation text captured; never routed as a command",
                session.session_id,
            )
            self._to_idle()
            return
        if routed.intent is None:
            self._to_idle()
            return
        if routed.intent.kind in _SERVICE_SCOPED_KINDS:
            result = self._service_scoped(routed.intent)
            self._last_route = result
            self._record(
                "route",
                f"{result.status.value}: {result.detail}",
                session.session_id,
                {"intent_id": result.intent_id, "kind": result.kind.value},
            )
            self._speak(
                self.present_conversational(result.detail, kind=ResponseKind.TASK_UPDATE),
                session,
            )
            return
        if self._lifecycle.state in (
            VoiceLifecycleState.LISTENING,
            VoiceLifecycleState.FOLLOW_UP_LISTENING,
        ):
            # Text input while (follow-up) listening: pause listening first —
            # the lifecycle requires an explicit path to PROCESSING, and typed
            # interaction must remain functional with the microphone disabled.
            self._transition(VoiceLifecycleState.IDLE)
        self._transition(VoiceLifecycleState.PROCESSING)
        result = self._gateway.route(routed.intent)
        self._last_route = result
        self._record(
            "route",
            f"{result.status.value}: {result.detail}",
            session.session_id,
            {"intent_id": result.intent_id, "kind": result.kind.value},
        )
        # A completed voice route is NOT a task success claim; verified task
        # receipts in the authoritative workflow are the only success source.
        self._task_success_claimed = False
        kind = (
            ResponseKind.COMPLETION
            if result.status.value == "COMPLETED"
            else ResponseKind.ERROR
            if result.status.value == "UNAVAILABLE"
            else ResponseKind.TASK_UPDATE
        )
        self._speak(
            self.present_conversational(self._response_text(result), kind=kind),
            session,
        )

    def _service_scoped(self, intent: VoiceIntent) -> RouteResult:
        """Speech/notification-scoped intents execute inside this service.

        These change the authoritative voice/notification state (DND, quiet,
        speech interruption) and never touch task execution or grant any
        authority.  ``STATUS``/``HELP`` are deterministic informational
        answers — never fabricated model reasoning.
        """
        kind = intent.kind
        detail = "handled inside the voice pipeline; no task authority involved"
        if kind is VoiceIntentKind.INTERRUPT_SPEECH:
            ack = self.interrupt_speech()
            detail = ack.detail or "speech interrupted"
        elif kind is VoiceIntentKind.DND_ENABLE:
            self.set_do_not_disturb(True)
            detail = "do-not-disturb enabled"
        elif kind is VoiceIntentKind.DND_DISABLE:
            self.set_do_not_disturb(False)
            detail = "do-not-disturb disabled"
        elif kind is VoiceIntentKind.NOTIFICATION_SUPPRESS:
            self.set_quiet_mode(True)
            detail = "notifications suppressed (quiet mode)"
        elif kind is VoiceIntentKind.STATUS:
            detail = f"voice pipeline is {self._lifecycle.state.value}"
        elif kind is VoiceIntentKind.HELP:
            detail = (
                "voice commands: open a registered folder, inspect code, "
                "pause/stop/resume a task, do not disturb, status, help"
            )
        return RouteResult(
            intent_id=intent.intent_id,
            kind=kind,
            status=RouteStatus.INFORMATIONAL,
            detail=detail,
        )

    def _response_text(self, result: RouteResult) -> str:
        if result.status.value == "COMPLETED":
            return f"Done: {result.detail}"
        if result.status.value == "PROPOSED":
            return f"I plan to continue: {result.detail} Review in the approval window."
        if result.status.value == "UNAVAILABLE":
            return f"That capability is unavailable: {result.detail}"
        return result.detail

    def present_conversational(
        self, text: str, *, kind: ResponseKind = ResponseKind.CONVERSATION
    ) -> str:
        """The ONE canonical personalised conversational response (WP14).

        Displayed text and spoken synthesis share this exact string; the
        personalization happens exactly once and survives unavailable models
        because it lives outside inference.  Structured receipts and raw
        content never pass through here.
        """
        return self._presentation.conversational(text, kind=kind)

    @property
    def last_presented_text(self) -> str | None:
        """Canonical personalised text of the most recent response (display)."""
        return self._last_presented_text

    @property
    def refinement(self) -> RefinementResult | None:
        """Refinement operations of the most recent recognition (reversible)."""
        return self._last_refinement

    def speak_presented(self, text: str) -> bool:
        """Speak one ALREADY personalised conversational answer (WP-F).

        Used when an asynchronous model answer arrives: personalization has
        already happened exactly once in :meth:`present_conversational`, so
        this path never personalizes a second time.  Without an active
        session the typed/display path remains fully functional.
        """
        session = self._session
        if session is None:
            self._last_presented_text = text
            return False
        try:
            self._speak(text, session)
        except Exception:
            return False
        return True

    def _speak(self, text: str, session: ListeningSession) -> None:
        """Synthesize and play a bounded response; typed output always remains.

        ``text`` is the canonical personalised response computed exactly once
        by :meth:`present_conversational` at the response site - this method
        never personalizes a second time.
        """
        self._last_presented_text = text
        # Legal lifecycle entry for speech: asynchronous conversational
        # answers may arrive while listening/idle; follow the established
        # LISTENING -> IDLE -> PROCESSING -> SPEAKING path (never force).
        if self._lifecycle.state in {
            VoiceLifecycleState.LISTENING,
            VoiceLifecycleState.FOLLOW_UP_LISTENING,
            VoiceLifecycleState.IDLE,
        }:
            self._transition(VoiceLifecycleState.IDLE)
            self._transition(VoiceLifecycleState.PROCESSING)
        # WP8/G: the DISPLAYED response keeps the canonical form; only the
        # spoken rendering is normalized (acronyms, units, filenames, IPs).
        # Substantive meaning is never changed.
        from aether.voice.speakable import for_speech

        spoken_text = for_speech(text)
        request = SynthesisRequest(
            request_id=str(uuid4()),
            session_id=session.session_id,
            generation=session.generation,
            text=spoken_text[: self.config.tts_max_chars],
            voice_id=self.config.tts_voice_id,
            created_at=self._clock(),
        )
        job_id = str(uuid4())
        try:
            self._governor.admit(job_id, "tts")
        except AdmissionDenied as exc:
            self._record("degraded_typed", exc.failure.message, session.session_id)
            self._to_idle()
            return
        try:
            chunks = self._tts.synthesize(request)
        except TtsError as exc:
            self._record("tts_unavailable", exc.failure.message, session.session_id)
            # Missing speech runtime must not disable typed responses.
            self._to_idle()
            return
        finally:
            self._governor.release(job_id)
        self._transition(VoiceLifecycleState.SPEAKING)
        for chunk in chunks[: self.config.max_pending_syntheses]:
            try:
                self._playback.enqueue(chunk)
            except PlaybackError as exc:
                self._record("playback_error", exc.failure.message, session.session_id)
                break
        self._play_next_chunks(session)

    def _play_next_chunks(self, session: ListeningSession) -> None:
        while True:
            try:
                played = self._playback.play_next()
            except PlaybackError as exc:
                self._record("playback_error", exc.failure.message, session.session_id)
                self._to_idle()
                return
            if played is None:
                break
        self._playback_done(session)

    def _playback_done(self, session: ListeningSession) -> None:
        if self._lifecycle.state is VoiceLifecycleState.SPEAKING:
            # Open the configurable follow-up window after a response.
            try:
                window = self._follow_up.start(session.session_id, authorized=True)
            except FollowUpError as exc:
                self._record("followup_error", exc.failure.message, session.session_id)
                window = None
            if window is not None:
                self._transition(VoiceLifecycleState.FOLLOW_UP_LISTENING)
                # The follow-up window runs REAL authorized capture (WP-I):
                # transitioning the state without an open capture stream would
                # listen to nothing.  Revoked consent is never restarted.
                if self._permissions.state is not MicrophonePermissionState.GRANTED:
                    self._follow_up.close(reason="consent no longer granted")
                    self._to_idle()
                    return
                try:
                    self._microphone.open(
                        session.session_id,
                        session.generation,
                        device_id=self._permissions.permission.device_id,
                    )
                except MicrophoneError as exc:
                    self._follow_up.close(reason=exc.failure.message)
                    self._record("followup_error", exc.failure.message, session.session_id)
                    self._to_idle()
                    return
                self._record(
                    "followup_open",
                    f"follow-up window open for {self.config.follow_up_window_seconds}s",
                    session.session_id,
                )
                return
            self._to_idle()
        elif self._lifecycle.state not in {
            VoiceLifecycleState.IDLE,
            VoiceLifecycleState.DISABLED,
            VoiceLifecycleState.CANCELLING,
        }:
            self._to_idle()

    # ------------------------------------------------------------------
    # Interruption and task control (Work Packages D2, D3, D4)
    # ------------------------------------------------------------------

    def interrupt_speech(self) -> CancellationAck:
        """Barge-in / Stop: stop pending speech only (never task execution)."""
        ack = self._playback.stop()
        self._wake_word.mark_playback_active(False)
        self._record("speech_cancelled", ack.detail or "speech cancelled")
        if self._lifecycle.state is VoiceLifecycleState.SPEAKING:
            self._lifecycle.force(VoiceLifecycleState.IDLE)
        return ack

    def pause_task(self, task_hint: str) -> RouteResult:
        return self._task_control(VoiceIntentKind.PAUSE_TASK, task_hint)

    def stop_task(self, task_hint: str) -> RouteResult:
        return self._task_control(VoiceIntentKind.STOP_TASK, task_hint)

    def resume_task(self, task_hint: str) -> RouteResult:
        return self._task_control(VoiceIntentKind.RESUME_TASK, task_hint)

    def _task_control(self, kind: VoiceIntentKind, task_hint: str) -> RouteResult:
        intent = VoiceIntent(
            intent_id=str(uuid4()),
            session_id=self._session.session_id if self._session else "system",
            source_result_id="system",
            kind=kind,
            utterance=task_hint[:256],
            parameters={"task_hint": task_hint[:256]},
            created_at=self._clock(),
            expires_at=self._clock() + timedelta(seconds=60),
        )
        result = self._gateway.route(intent)
        self._record(f"task_{kind.value.lower()}", result.detail)
        return result

    # ------------------------------------------------------------------
    # Notifications and focus policy (Work Package G)
    # ------------------------------------------------------------------

    def notify(
        self,
        level: NotificationLevel,
        title: str,
        body: str,
        *,
        dedupe_key: str,
        focus: FocusObservation | None = None,
        ttl_seconds: float = 600.0,
    ) -> NotificationDecision:
        now = self._clock()
        request = NotificationRequest(
            level=level,
            title=title,
            body=body,
            dedupe_key=dedupe_key,
            created_at=now,
            expires_at=now + timedelta(seconds=ttl_seconds),
        )
        decision = self._notifications.decide(request, focus=focus)
        self._record(
            "notification",
            f"{level.value} -> {decision.presentation.value}: {decision.reason}",
        )
        return decision

    def set_do_not_disturb(self, enabled: bool) -> None:
        self._notifications.set_do_not_disturb(enabled)
        if enabled:
            self._follow_up.close(reason="do-not-disturb enabled")
            self._record("dnd", "do-not-disturb enabled; follow-up listening closed")
        else:
            self._record("dnd", "do-not-disturb disabled")

    def set_quiet_mode(self, enabled: bool) -> None:
        self._notifications.set_quiet_mode(enabled)
        if enabled:
            self._playback.stop()
            self._follow_up.close(reason="quiet mode enabled")
            self._record("quiet", "quiet mode enabled")
        else:
            self._record("quiet", "quiet mode disabled")

    # ------------------------------------------------------------------
    # Timers, health, events
    # ------------------------------------------------------------------

    def poll(self) -> None:
        """Advance timers: follow-up expiry and session staleness."""
        if (
            self._follow_up.poll() is None
            and self._lifecycle.state is VoiceLifecycleState.FOLLOW_UP_LISTENING
        ):
            self._record("followup_closed", "follow-up window expired")
            self._to_idle()

    def runtime_health(self) -> tuple[RuntimeHealth, ...]:
        return (
            self._microphone.health(),
            self._wake_word.health(),
            self._stt.health(),
            self._tts.health(),
        )

    @property
    def events(self) -> tuple[VoiceEvent, ...]:
        return tuple(self._events)

    @property
    def notifications(self) -> NotificationPolicy:
        return self._notifications

    @property
    def follow_up(self) -> FollowUpWindowManager:
        return self._follow_up

    @property
    def permissions(self) -> MicrophonePermissionController:
        return self._permissions

    @property
    def last_transcript(self) -> TranscriptionResult | None:
        return self._last_transcript

    @property
    def last_route(self) -> RouteResult | None:
        return self._last_route

    def action_succeeded(self) -> bool:
        """Permanently False here: success lives in verified task receipts only."""
        return self._task_success_claimed

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _require_session(self) -> ListeningSession:
        session = self._session
        if session is None:
            raise self._fail(
                VoiceFailureCode.SESSION_EXPIRED,
                "no active listening session",
            )
        if self._clock() >= session.expires_at:
            self._session = None
            raise self._fail(
                VoiceFailureCode.SESSION_EXPIRED,
                "the listening session has expired",
            )
        return session

    def _authorize(self, session: ListeningSession) -> None:
        """Session-bound capture authorization with structured failures."""
        try:
            self._permissions.authorize_capture(session.session_id)
        except MicrophonePermissionError as exc:
            raise VoiceServiceError(exc.failure) from exc

    def _transition(self, to_state: VoiceLifecycleState) -> None:
        if self._lifecycle.state is to_state:
            return
        try:
            self._lifecycle.transition(to_state)
        except IllegalVoiceTransition as exc:
            raise self._fail(
                VoiceFailureCode.INVALID_STATE_TRANSITION,
                str(exc),
            ) from exc

    def _to_idle(self) -> None:
        current = self._lifecycle.state
        if current in {VoiceLifecycleState.IDLE, VoiceLifecycleState.DISABLED}:
            return
        if current is VoiceLifecycleState.CANCELLING:
            self._lifecycle.transition(VoiceLifecycleState.IDLE)
            return
        if self._lifecycle.can_transition(VoiceLifecycleState.IDLE):
            self._lifecycle.transition(VoiceLifecycleState.IDLE)
        else:
            # Cancel first, then settle at idle; still an explicit path.
            self._lifecycle.force(VoiceLifecycleState.IDLE)

    def _fail(self, code: VoiceFailureCode, message: str) -> VoiceServiceError:
        return VoiceServiceError(
            VoiceFailure(code=code, message=message, component="voice.service")
        )

    def _record(
        self,
        kind: str,
        detail: str,
        session_id: str | None = None,
        data: dict[str, str] | None = None,
    ) -> None:
        self._events.append(
            VoiceEvent(
                event_id=str(uuid4()),
                kind=kind,
                occurred_at=self._clock(),
                detail=detail[:512],
                session_id=session_id,
                data=data or {},
            )
        )
        if len(self._events) > 512:
            del self._events[: len(self._events) - 512]


def _last_segment(segmenter: SpeechSegmenter) -> AudioSegment:
    """Return the most recently completed :class:`AudioSegment` to recognize."""
    segment = segmenter.last_segment
    if segment is None:
        raise VoiceServiceError(
            VoiceFailure(
                code=VoiceFailureCode.INTERNAL_ERROR,
                message="segmenter has no completed segment to recognize",
                component="voice.service",
            )
        )
    return segment


__all__ = ["VoiceEvent", "VoiceService", "VoiceServiceError"]
