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
import inspect
import threading
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from aether.voice.audio.frames import AudioFrame, AudioSegment
from aether.voice.audio.microphone import MicrophoneAdapter, MicrophoneError
from aether.voice.audio.payload import PlaybackPhase
from aether.voice.audio.playback import (
    ChunkPlaybackRecord,
    PlaybackEngine,
    PlaybackError,
)
from aether.voice.audio.stt import SpeechToText, SttError
from aether.voice.audio.tts import SpeechSynthesizer, TtsError
from aether.voice.audio.vad import SpeechSegmenter, VadError, make_segmenter
from aether.voice.audio.wake_word import WakeWordDetector
from aether.voice.contracts import (
    AudioSegmentMeta,
    CancellationAck,
    CancellationOutcome,
    CancellationScope,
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
from aether.voice.presentation import (
    AcknowledgementPolicy,
    PresentationLayer,
    ResponseKind,
)
from aether.voice.refinement import RefinementMode, RefinementResult, Vocabulary, refine
from aether.voice.resources import AdmissionDenied, ResourceGovernor
from aether.voice.routing import RouteResult, RouteStatus, VoiceActionGateway, VoiceActionPorts
from aether.voice.workers import (
    CancelledToken,
    CaptureWorker,
    StageExecutor,
    StageJobCancelled,
)

RECOGNITION_WAIT_SECONDS = 30.0

#: Audible ack delay (WP4, P5-N10): short slow-response acknowledgments aim
#: at the ~1 s target where measured hardware permits; 700 ms keeps the ack
#: well clear of fast answers, which skip it entirely.
_ACK_DELAY_SECONDS = 0.7


def _default_ack_scheduler(delay: float, fn: Callable[[], None]) -> object:
    timer = threading.Timer(delay, fn)
    timer.daemon = True
    return timer


class StaleRecognition(Exception):
    """Settled-state marker: recognition output was discarded as stale.

    Carried to completion callbacks WITHOUT being raised: the recognition
    itself ran, but invalidated authority prevented any routing or action.
    """

    stale = True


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
        # Non-effectful ordinary conversation (P5-B02): the model route lives
        # inside this service and never acquires execution authority.
        VoiceIntentKind.CONVERSATIONAL_QUERY,
    }
)

# Informational requests consult the shared conversational model
# runtime through the unified hook (typed and captured alike).
_INFORMATIONAL_CONVERSATION_KINDS = frozenset(
    {
        VoiceIntentKind.STATUS,
        VoiceIntentKind.HELP,
        VoiceIntentKind.CONVERSATIONAL_QUERY,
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
    #: Canonical personalised response text (P5-N06): for non-model outcomes
    #: this is EXACTLY the substantive content spoken by its speech job -
    #: display and speech can never disagree.  ``None`` when a model
    #: operation was opened instead (the answer arrives later).
    response: str | None = None


@dataclass(frozen=True)
class DispatchAdmission:
    """Bounded admission record for one effectful dispatch (item 3).

    Allocated under the authority lock together with the final validation;
    its existence is the dispatch permit.  Revocation, ``cancel_listening``
    and session replacement invalidate permits through the same lock and the
    recognition epoch, so a permit can never outlive its authority unnoticed.
    """

    epoch: int
    session_id: str
    generation: int
    admitted_at: datetime


def _settlement_callback(
    cb: Callable[..., None],
) -> Callable[[BaseException | None, dict[str, object] | None], None]:
    """Normalize settlement callbacks to the P5-N22 two-argument protocol.

    Per-dispatch ``details`` are appended to the protocol; one-argument
    consumers from earlier milestones keep working unchanged and are never
    invoked twice."""
    try:
        params = inspect.signature(cb).parameters
    except (TypeError, ValueError):
        return cb  # type: ignore[return-value]
    positional = [
        param
        for param in params.values()
        if param.kind
        in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    if any(
        param.kind is inspect.Parameter.VAR_POSITIONAL for param in params.values()
    ) or len(positional) >= 2:
        return cb  # type: ignore[return-value]

    def _one(
        error: BaseException | None, details: dict[str, object] | None = None
    ) -> None:
        cb(error)

    return _one


class _CaptureFinalization:
    """One natural-endpointing finalization and its owned recognition
    settlement (P5-N21, P0-2).  Settlement callbacks adopted by the later
    explicit release are held per record, so a superseding capture can
    never strand them."""

    __slots__ = (
        "callbacks",
        "conversation_op",
        "details",
        "error",
        "interval",
        "settled",
    )

    def __init__(self, interval: int | None) -> None:
        self.interval = interval
        self.settled = False
        self.error: BaseException | None = None
        self.details: dict[str, object] | None = None
        self.conversation_op: str | None = None
        self.callbacks: list[
            Callable[[BaseException | None, dict[str, object] | None], None]
        ] = []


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
        ack_scheduler: Callable[[float, Callable[[], None]], object] | None = None,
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
        # WP4 (P5-N10): deterministic acknowledgment policy - phrase
        # bookkeeping only, never model inference, no caching.
        self._ack_policy = AcknowledgementPolicy(
            preferred_address=self._presentation.config.preferred_address
        )
        #: Bounded audible-ack scheduler (injectable for deterministic
        #: tests).  The default is a daemon ``threading.Timer``.
        self._ack_scheduler = ack_scheduler or _default_ack_scheduler
        #: P5-N15 (P0-2): the exact identity of the ONE capture interval
        #: this service currently owns.  Interval-specific release and
        #: cancellation act only on their own interval; stale, duplicate or
        #: superseded identities never touch a newer capture.  Bound to the
        #: authenticated session: session replacement resets it.
        self._capture_interval_id: int | None = None
        self._controlled_capture = False
        #: P5-N15 (P0-3): whether the LAST real capture stop settled (worker
        #: exited and the device closed).  Revocation reporting uses this -
        #: device closure is never claimed as verified while still settling.
        self._last_capture_settlement: bool = True
        self._pending_ack: dict[str, object] | None = None
        self._pending_ack_handle: object | None = None
        #: Admission claim for the ONE ack allowed to speak (correction 4):
        #: checked inside ``_speak``'s dispatch-lock admission.
        self._ack_claim: str | None = None
        #: When set, the lifecycle returns here after the current response
        #: finishes speaking (a clarification prompt is spoken AND the state
        #: still awaits the owner's clarification - P5-N06).
        self._post_speech_state: VoiceLifecycleState | None = None
        self._last_refinement: RefinementResult | None = None
        self._last_presented_text: str | None = None
        # Owned pipeline workers (blocker 3/4): real capture acquisition and
        # bounded recognition stage execution with cancellation + shutdown.
        self._capture: CaptureWorker | None = None
        # P5-N21 (P0-2): a segment finalized by natural endpointing BEFORE
        # the explicit PTT release is owned here until its release adopts
        # the in-flight (or settled) recognition exactly once.
        # P5-N22 (P0-4): True while the capture teardown is in progress;
        # a teardown-race read error never settles the interval.
        self._capture_stopping = False
        self._capture_failed = False
        # P5-N22 (P0-4): the finalization protocol lock is reentrant -
        # the interval handoff is ATOMIC across endpointing and explicit
        # release (no scheduling-dependent polling).
        self._finalization_lock = threading.RLock()
        self._finalization: _CaptureFinalization | None = None
        # Conversation-operation binding for the recognition currently
        # settling (written by the owned recognition worker immediately
        # before its settlement callback; read by VoiceBridge to link model
        # inference and speech to the same recognition lifecycle).
        self._last_recognition_conversation_op: str | None = None
        self._recognition_stage = StageExecutor(name="recognition", workers=1)
        # Synthesis/playback run on their OWN bounded worker so TTS and
        # device I/O never block the authenticated control channel or the
        # shared model inference loop (correction assignment, item 1).
        self._synthesis_stage = StageExecutor(name="synthesis", workers=1)
        self._recognition_epoch = 0
        self._dispatch_lock = threading.RLock()
        self._last_recognition_future: Future[Any] | None = None
        self._last_speech_future: Future[Any] | None = None
        # P5-N04: truthful per-job speech outcomes (bounded store).  The
        # conversational text result is recorded independently of speech;
        # this store reports what synthesis/playback ACTUALLY did - never an
        # inferred or suppressed outcome.
        self._speech_outcomes: dict[str, dict[str, str | None]] = {}
        # Unified conversational boundary: typed AND captured informational
        # requests invoke the shared production model through ONE hook
        # (registered by the channel bridge).  ``None`` keeps the
        # deterministic answers (unit tests, model-less launches).
        self._conversation_submit: Callable[[str, str, int], str | None] | None = None
        self._last_conversation_operation: str | None = None
        #: Canonical text of the most recent DETERMINISTIC response (P5-N06):
        #: exactly the substantive content spoken by its speech job.
        self._last_deterministic_response: str | None = None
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

    def shutdown(self) -> bool:
        self._cancel_pending_ack("shutdown")
        """Controlled shutdown: release device, buffers, sessions, callbacks.

        Returns True only when every owned worker stopped and the capture
        device was released within the deadline.  Cleanup is never reported
        as completed while a worker or device remains active (item 3/6).
        """
        fully_released = True
        try:
            self._playback.shutdown()
        finally:
            try:
                with self._dispatch_lock:
                    # invalidate recognition authority first (item 3)
                    self._recognition_epoch += 1
                    self._segmenter = None
                self._recognition_stage.cancel_all()
                self._synthesis_stage.cancel_all()
                if not self._stop_capture():
                    fully_released = False
                if not self._recognition_stage.shutdown(timeout_seconds=2.0):
                    fully_released = False
                if not self._synthesis_stage.shutdown(timeout_seconds=2.0):
                    fully_released = False
            finally:
                with self._dispatch_lock:
                    self._permissions.disable()
                    self._session = None
                    self._segmenter = None
                    self._lifecycle.force(VoiceLifecycleState.DISABLED)
                self._follow_up.close(reason="shutdown")
                self._started = False
                detail = (
                    "voice pipeline shut down; resources released"
                    if fully_released
                    else "voice pipeline shutdown incomplete; a worker or device may still be active"
                )
                self._record("shutdown", detail)
        return fully_released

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
        with self._dispatch_lock:
            # Session replacement participates in the same authority protocol
            # as dispatch (item 3): grant, worker invalidation and the fresh
            # session are one indivisible step relative to dispatchers.
            if self._lifecycle.state is VoiceLifecycleState.DISABLED:
                self._transition(VoiceLifecycleState.IDLE)
            # Propagate cancellation to active workers of the PREVIOUS
            # microphone configuration before opening the fresh session (F).
            self._recognition_stage.cancel_all()
            self._synthesis_stage.cancel_all()
            # Session replacement resets capture-interval ownership (P5-N15).
            self._capture_interval_id = None
            self._permissions.grant_consent(
                session_id, device_id=device_id, ttl_seconds=ttl_seconds
            )
            self._wake_word.mark_playback_active(False)
            return self._begin_session(session_id)

    def disable_microphone(self) -> None:
        """Immediate privacy disable (R-012, E-22).

        Capture and recognition authority is invalidated BEFORE waiting for
        worker settlement, then active acquisition is stopped and the actual
        device is released (item 3).  Typed interaction remains functional.
        """
        self._playback.revoke(reason="microphone disabled")
        with self._dispatch_lock:
            # Authority invalidation participates in the same protocol as
            # dispatch (item 3): no dispatcher can validate against the old
            # authority and enqueue after this point.
            self._recognition_epoch += 1
            self._permissions.disable()
            self._session = None
            self._segmenter = None
            self._capture_interval_id = None
            self._lifecycle.force(VoiceLifecycleState.DISABLED)
        self._follow_up.close(reason="microphone disabled")
        self._stop_capture()
        # Propagate cancellation to the active voice workers (recognition
        # and synthesis); task/conversation registries are separate authority
        # and are never cancelled here (item F).
        self._recognition_stage.cancel_all()
        self._synthesis_stage.cancel_all()
        self._record("mic_disabled", "microphone capture disabled; typed input unaffected")

    def revoke_consent(self) -> None:
        self._playback.revoke(reason="consent revoked")
        # Consent revocation invalidates capture/recognition authority
        # FIRST (under the dispatch lock, item 3), then closes the ACTUAL
        # capture stream and releases the device; nothing may restart it
        # afterwards (WP-I, item 3).
        with self._dispatch_lock:
            self._recognition_epoch += 1
            self._permissions.revoke()
            self._session = None
            self._segmenter = None
            self._capture_interval_id = None
            self._lifecycle.force(VoiceLifecycleState.DISABLED)
        self._follow_up.close(reason="consent revoked")
        with contextlib.suppress(Exception):
            self._stop_capture()
        # Propagate cancellation to active voice workers; already-admitted
        # effectful operations retain safe-checkpoint semantics but their
        # results are refused at every dispatch boundary (item F).
        self._recognition_stage.cancel_all()
        self._synthesis_stage.cancel_all()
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
        with self._dispatch_lock:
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

    @property
    def capture_interval_id(self) -> int | None:
        """Identity of the owned capture interval (None when idle)."""
        return self._capture_interval_id

    @property
    def last_capture_settlement(self) -> bool:
        """True when the last real capture stop fully settled (P5-N15)."""
        return self._last_capture_settlement

    def ptt_press(self, interval_id: int | None = None) -> None:
        """Begin push-to-talk capture (fallback when wake word is unavailable).

        The caller's bounded interval identity becomes the OWNER of this
        capture (P5-N15, P0-2): interval-specific release and cancellation
        are honoured only for this identity.
        """
        session = self._require_session()
        # P5-N21 (P0-2): claim the interval identity BEFORE opening the
        # capture - the acquisition worker starts inside _open_capture and a
        # fast device can finalize a segment before the claim lands.
        self._capture_interval_id = interval_id
        try:
            self._open_capture(session, controlled=True)
        except Exception:
            self._capture_interval_id = None
            raise
        self._record("ptt_press", "push-to-talk capture started", session.session_id)

    def ptt_release(
        self,
        *,
        interval_id: int | None = None,
        captured_at: datetime | None = None,
        wait: bool = True,
        on_settled: Callable[
            [BaseException | None, dict[str, object] | None], None
        ]
        | None = None,
    ) -> TranscriptionResult | None:
        """End push-to-talk capture: close the segment and recognize it.

        With ``wait=False`` recognition runs on the owned worker and this
        call returns immediately (the authenticated channel stays
        responsive); ``on_settled`` observes the completion outcome.
        """
        if on_settled is not None:
            on_settled = _settlement_callback(on_settled)
        session = self._require_session()
        if (
            interval_id is not None
            and interval_id != self._capture_interval_id
            and not self.finalization_pending_for(interval_id)
        ):
            # P5-N15 (P0-2): a stale, duplicate, mismatched or superseded
            # release must never terminate or transcribe a newer capture.
            raise self._fail(
                VoiceFailureCode.INVALID_STATE_TRANSITION,
                "stale capture interval release",
            )
        segmenter = self._segmenter
        if segmenter is None:
            # P5-N21 (P0-2): natural endpointing may have finalized this
            # capture's segment and dispatched recognition BEFORE this
            # explicit release.  The release ADOPTS that in-flight (or
            # settled) recognition exactly once instead of failing: the
            # owned interval settles truthfully on ONE recognition
            # lifecycle across both paths - never a duplicate dispatch and
            # never an operation left pending forever.
            if self._adopt_finalized_capture(interval_id, on_settled):
                self._capture_interval_id = None
                # P5-N23 (P0-2): the explicit release adopts the failure
                # record WITHOUT bypassing the outstanding device teardown.
                if self._capture_failed:
                    self._capture_stopping = True
                    self._close_capture_stream()
                return None
            raise self._fail(
                VoiceFailureCode.INVALID_STATE_TRANSITION,
                "push-to-talk release without an active capture",
            )
        # Release ends capture exactly at the button: feed a final silent
        # frame so endpointing closes the utterance deterministically.  The
        # interval id is cleared only AFTER the atomic endpointing handoff
        # below, so a racing natural endpoint always binds THIS interval.
        from aether.voice.audio.frames import make_frame, synth_silence

        frame = make_frame(
            session.session_id,
            session.generation,
            0,
            self.config.sample_rate_hz,
            synth_silence(self.config.silence_endpoint_ms, self.config.sample_rate_hz),
            captured_at=captured_at or self._clock(),
        )
        # P5-N22 (P0-4): the endpointing handoff is ATOMIC - this offer and
        # the natural-endpointing offer in _offer_frame share the
        # finalization lock, so whichever side finalizes the segment owns
        # the record BEFORE the other side can observe the closed segment.
        with self._finalization_lock:
            try:
                meta = segmenter.offer(frame)
                if meta is None and self._controlled_capture:
                    # P5-N25 (P1): a controlled manual capture never
                    # endpoints naturally - the second intentional shortcut
                    # CLOSES the bounded utterance at the button and
                    # authorizes recognition of exactly that utterance.
                    meta = segmenter.finish(frame.captured_at)
            except VadError as exc:
                self._segmenter = None
                self._stop_capture(cancel_recognition=False)
                self._to_idle()
                if exc.failure.code is VoiceFailureCode.STALE_EVENT:
                    # The segment was already finalized by natural
                    # endpointing (its dispatch won the atomic handoff).
                    # Adopt that recognition exactly as the already-
                    # finalized path.
                    if self._adopt_finalized_capture(interval_id, on_settled):
                        # P5-N23 (P0-2): a failed capture's teardown is
                        # retried here too - adoption never bypasses it.
                        if self._capture_failed:
                            self._capture_stopping = True
                            self._close_capture_stream()
                        return None
                    raise VoiceServiceError(exc.failure) from exc
                if exc.failure.code in {
                    VoiceFailureCode.UTTERANCE_TOO_SHORT,
                    VoiceFailureCode.UTTERANCE_TOO_LONG,
                }:
                    self._record("segment_rejected", exc.failure.message, session.session_id)
                    # P5-N15 (P0-2): a rejected segment SETTLES the release -
                    # a released capture never leaves its operation pending
                    # forever; the bounded operation result is an honest
                    # unavailable outcome carrying the failure code.
                    if on_settled is not None:
                        on_settled(VoiceServiceError(exc.failure), None)
                    return None
                raise VoiceServiceError(exc.failure) from exc
            self._segmenter = None
            self._capture_interval_id = None
        self._stop_capture(cancel_recognition=False)
        if meta is None:
            self._to_idle()
            if on_settled is not None:
                on_settled(
                    VoiceServiceError(
                        VoiceFailure(
                            code=VoiceFailureCode.NO_UTTERANCE,
                            message="push-to-talk release captured no utterance",
                            component="voice.capture",
                        )
                    ),
                    None,
                )
            return None
        return self._transcribe_and_route(
            session,
            meta,
            _last_segment(segmenter),
            wait=wait,
            on_settled=on_settled,
        )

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
            # P5-N22 (P0-4): a capture read failure settles ITS OWN interval
            # with DEVICE_LOST (structured) - the interval's recognition
            # operation adopts this settlement instead of an unrelated
            # terminal state.  The segmenter is closed with the device so a
            # later release adopts THIS settlement (never a bare
            # no-utterance outcome over a dead device).
            self._segmenter = None
            self._settle_capture_failure(
                VoiceFailure(
                    code=VoiceFailureCode.DEVICE_LOST,
                    message="the capture device failed while recording",
                    component="voice.capture",
                    retriable=True,
                )
            )
            # P5-N23 (P0-2): the physical stream is CLOSED under this
            # service's ownership immediately after the read failure - never
            # deferred to harness shutdown or a later capture.  A failed
            # closure is recorded honestly (never claimed as verified) and
            # the capture stays failed until the closure settles.
            self._capture_failed = True
            self._capture_stopping = True
            self._close_capture_stream()

        self._capture = CaptureWorker(self._microphone, on_frame=self.push_frame, on_error=on_error)
        self._capture.start()

    #: Bounded wait for cancelled recognition jobs to unwind before the
    #: cancellation acknowledgement reports settlement (P5-N16, P0-3).
    #: Kept well under the Stop-responsiveness contract (< 1.0s during a
    #: blocked recognition): an interrupted teardown completes in
    #: milliseconds; a genuinely blocked job is reported REQUESTED after
    #: this bound instead of blocking the Stop.
    RECOGNITION_SETTLE_WAIT_SECONDS = 0.25

    def _await_recognition_settlement(self) -> int:
        """Poll the recognition stage boundedly; return jobs still active.

        Teardown of an interrupted recognition/speech run completes within
        milliseconds; a job still active after the bound is genuinely
        settling and is reported as such (CANCELLATION_REQUESTED), never
        falsely acknowledged.
        """
        import time as _time

        deadline = _time.monotonic() + self.RECOGNITION_SETTLE_WAIT_SECONDS
        while True:
            remaining = self._recognition_stage.active
            if remaining == 0 or _time.monotonic() >= deadline:
                return remaining
            _time.sleep(0.02)

    def _stop_capture(self, *, cancel_recognition: bool = True) -> bool:
        self._capture_stopping = True
        """Stop the capture worker and close the actual capture stream.

        Cancellation is signalled to the recognition stage BEFORE waiting
        for worker settlement (item 3).  Returns True when the capture
        worker stopped and the device closed; False while either is active.

        P5-N21 (P0-2): ending ONE capture at its release or natural
        endpointing must never cancel an EARLIER owned recognition
        (premature cancellation); those paths pass ``cancel_recognition=
        False``.  Privacy/stop teardown keeps the default: recognition is
        cancelled there explicitly and intentionally.
        """
        if cancel_recognition:
            self._recognition_stage.cancel_all()
        self._segmenter = None
        capture = self._capture
        stopped = True
        if capture is not None:
            stopped = capture.stop()
            if stopped:
                self._capture = None
            # A worker that failed to stop is RETAINED so a later stop can
            # retry; dropping the reference here would leave the capture
            # unresolved forever.
        closed = True
        try:
            self._microphone.close()
        except Exception:
            closed = False
        settled = stopped and closed
        if capture is not None:
            # Only a stop that actually had a capture records settlement -
            # a later no-op stop must never mask a still-settling worker.
            self._last_capture_settlement = settled
        else:
            # P5-N16 (P0-3): a no-op stop NEVER converts an unresolved
            # capture into verified closure.  With no active capture the
            # settlement reflects the outstanding state of the last real
            # capture attempt (and this call's device-close result).
            settled = self._last_capture_settlement and closed
            if not closed:
                # A device-close failure on THIS call is a real failure and
                # must be recorded as an unresolved settlement.
                self._last_capture_settlement = False
        return settled

    def _open_capture(self, session: ListeningSession, *, controlled: bool = False) -> None:
        self._capture_stopping = False
        # P5-N25 (P1): a controlled manual capture (push-to-talk) never
        # endpoints naturally; wake captures keep natural endpointing.
        self._controlled_capture = controlled
        self._authorize(session)
        try:
            # P5-N22 (P0-2): a new capture is admitted only after the
            # adapter's previous stream reached VERIFIED closure - close()
            # retries the underlying closure and, when it cannot be
            # verified, the adapter refuses this new capture (fail-closed).
            self._microphone.close()
            self._microphone.open(
                session.session_id,
                session.generation,
                device_id=self._permissions.permission.device_id,
            )
        except MicrophoneError as exc:
            raise VoiceServiceError(exc.failure) from exc
        # P5-N23 (P0-2): the previous capture reached verified closure (the
        # adapter refuses admission otherwise) - the capture is healthy again.
        self._capture_failed = False
        self._segmenter = make_segmenter(
            self.config.vad_engine,
            controlled=controlled,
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

    # ------------------------------------------------------------------
    # P5-N21 (P0-2): capture finalization ownership across BOTH paths.
    # ------------------------------------------------------------------

    @property
    def last_recognition_conversation_op(self) -> str | None:
        """The conversation operation opened by the recognition currently
        settling (or the last one settled)."""
        return self._last_recognition_conversation_op

    def finalization_pending_for(self, interval_id: int | None) -> bool:
        """True when THIS interval owns a finalized capture awaiting its
        explicit release (natural endpointing won the dispatch race)."""
        with self._finalization_lock:
            record = self._finalization
            return record is not None and record.interval == interval_id

    def _begin_finalization(self, interval_id: int | None) -> _CaptureFinalization:
        """Claim ownership of the finalized capture; returns its record.

        P5-N22 (P0-4): an EXISTING record of the same interval is returned
        as-is - ownership is claimed exactly once per interval and a second
        arrival can never orphan the first record's callbacks."""
        with self._finalization_lock:
            existing = self._finalization
            if existing is not None and existing.interval == interval_id:
                return existing
            record = _CaptureFinalization(interval_id)
            self._finalization = record
            return record

    def _close_capture_stream(self) -> None:
        """P5-N23 (P0-2): owned physical-stream teardown for a failed
        capture.  The close is attempted immediately; a failed closure is
        recorded (``capture_close_failed``) and NEVER claimed as verified -
        a later explicit release retries it without bypassing the
        outstanding teardown.  The capture worker is not stopped here (its
        read loop already ended with the failure; no self-join)."""
        microphone = self._microphone
        if microphone is None:
            return
        try:
            microphone.close()
        except Exception as exc:  # recorded honestly, never raised
            self._record(
                "capture_close_failed",
                str(exc)[:200],
                self._session.session_id if self._session else "",
            )

    def _settle_capture_failure(self, failure: VoiceFailure) -> None:
        """Settle the ACTIVE capture interval with a structured device
        failure (P5-N22, P0-4).  When no finalization record exists yet one
        # is created for the interval so the later explicit release adopts
        the failure; when the interval already settled, this is a no-op.
        """
        with self._finalization_lock:
            interval = self._capture_interval_id
            record = self._finalization
            if record is not None and record.interval == interval:
                # This interval already owns a finalized recognition: a late
                # read error (e.g. the teardown race after endpointing) is
                # counted as an event but NEVER clobbers the owned
                # recognition settlement.
                return
            if interval is None or self._capture_stopping:
                # Not a LIVE capture interval (the capture is stopping or
                # already torn down - e.g. the teardown read race after the
                # endpoint handoff): an event only, never a settlement.
                return
            target = self._begin_finalization(interval)
        self._complete_finalization(target, VoiceServiceError(failure), None)

    def _complete_finalization(
        self,
        record: _CaptureFinalization,
        error: BaseException | None,
        details: dict[str, object] | None = None,
    ) -> None:
        """Record the owned recognition settlement and release any adoption
        callbacks registered by the explicit release.  Settlement always
        reaches the record's own callbacks - even when a newer capture has
        superseded it for ADOPTION purposes - and settles the record exactly
        once (a later arrival never re-settles it)."""
        with self._finalization_lock:
            if record.settled:
                return
            record.settled = True
            record.error = error
            record.details = details
            if isinstance(details, dict):
                record.conversation_op = details.get("conversation_op")  # type: ignore[assignment]
            else:
                record.conversation_op = self._last_recognition_conversation_op
            callbacks = list(record.callbacks)
            record.callbacks = []
        for callback in callbacks:
            with contextlib.suppress(Exception):
                callback(error, record.details)

    def _adopt_finalized_capture(
        self,
        interval_id: int | None,
        on_settled: Callable[
            [BaseException | None, dict[str, object] | None], None
        ]
        | None,
    ) -> bool:
        """Adopt the owned finalized capture exactly once (explicit release).

        Returns False when no finalized capture of THIS interval is awaiting
        adoption (P5-N21 (P0-2): a finalization from an earlier interval is
        never adopted by a later release - stale settlement copy).  A
        still-running recognition forwards its settlement to ``on_settled``
        when it completes; an already-settled one is delivered immediately -
        the owned interval always settles truthfully, never twice.
        """
        with self._finalization_lock:
            record = self._finalization
            if record is None or record.interval != interval_id:
                return False
            self._finalization = None  # claim-once
            if record.settled:
                error = record.error
                details = record.details
                settled = True
            else:
                error = None
                details = None
                settled = False
            if not settled and on_settled is not None:
                record.callbacks.append(on_settled)
        if settled and on_settled is not None:
            with contextlib.suppress(Exception):
                on_settled(error, details)
        return True

    def _offer_frame(self, frame: AudioFrame) -> None:
        session = self._require_session()
        # P5-N22 (P0-4): the endpointing handoff is ATOMIC with the explicit
        # release's final offer (shared finalization lock) - whichever side
        # finalizes the segment owns the record BEFORE the other side can
        # observe the closed segment.  No scheduling-dependent polling.
        with self._finalization_lock:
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
                self._stop_capture(cancel_recognition=False)
                if exc.failure.code is VoiceFailureCode.UTTERANCE_TOO_LONG:
                    self._record("segment_rejected", exc.failure.message, session.session_id)
                    self._to_idle()
                    return
                raise VoiceServiceError(exc.failure) from exc
            if meta is None:
                return
            segment = _last_segment(segmenter)
            # Natural endpointing finalizes the segment before the explicit
            # release.  The dispatch is recorded as THIS capture's owned
            # finalization BEFORE teardown, so a racing explicit release
            # always finds its record and adopts the settlement instead of
            # losing it.
            finalized_interval = self._capture_interval_id
            finalization = self._begin_finalization(finalized_interval)
            self._segmenter = None
        self._stop_capture(cancel_recognition=False)

        def _record(
            error: BaseException | None,
            details: dict[str, object] | None = None,
        ) -> None:
            self._complete_finalization(finalization, error, details)

        # Recognition runs on the owned worker: the capture loop must not
        # block inside STT (item 1).  P5-N22 (P0-1): an unexpected
        # finalization exception must never bypass device cleanup or leave
        # the recognition registry permanently pending - the owned record is
        # settled on the error path before it propagates.
        try:
            self._transcribe_and_route(session, meta, segment, wait=False, on_settled=_record)
        except BaseException as exc:
            self._stop_capture(cancel_recognition=False)
            self._complete_finalization(finalization, exc, None)
            raise

    # ------------------------------------------------------------------
    # Recognition and intent (Work Packages B5, C1)
    # ------------------------------------------------------------------

    def submit_utterance(
        self,
        segment: AudioSegment,
        meta: AudioSegmentMeta,
        *,
        mode: CommandMode | None = None,
        wait: bool = True,
    ) -> TranscriptionResult | None:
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
        return self._transcribe_and_route(session, meta, segment, mode=mode, wait=wait)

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
        self._cancel_pending_ack("new request")
        self._post_speech_state = None
        self._last_conversation_operation = None
        self._last_deterministic_response = None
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
            response=self._last_deterministic_response,
        )

    def _transcribe_and_route(
        self,
        session: ListeningSession,
        meta: AudioSegmentMeta,
        segment: AudioSegment,
        *,
        mode: CommandMode | None = None,
        wait: bool = False,
        on_settled: Callable[
            [BaseException | None, dict[str, object] | None], None
        ]
        | None = None,
    ) -> TranscriptionResult | None:
        """Validate, then run recognition on the OWNED recognition worker.

        Cheap validation stays synchronous; the expensive ``transcribe``
        call and everything after it run as ONE bounded stage job so the
        authenticated control channel stays responsive during actual STT
        execution (item 1).  After STT returns, session identity, generation,
        consent and cancellation state are REVALIDATED before refinement,
        intent routing or any computer action (item 3).
        """
        if on_settled is not None:
            on_settled = _settlement_callback(on_settled)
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
        epoch = self._recognition_epoch
        # Consent state at submission: a capture that started under granted
        # consent must STILL have it when recognition completes; privacy
        # invalidation (revoke/disable) is additionally caught by the epoch
        # and session-identity checks below.
        consent_expected = self._permissions.state is MicrophonePermissionState.GRANTED

        dispatched_conversation_op: str | None = None

        def run(token: CancelledToken) -> TranscriptionResult:
            nonlocal dispatched_conversation_op
            error: BaseException | None = None
            result: TranscriptionResult | None = None
            presented_text: str | None = None
            route_value: object | None = None
            try:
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
                # POST-recognition revalidation (item 3): a result produced
                # under revoked consent, a replaced session/generation, a
                # cancellation or an invalidated authority must never reach
                # refinement, intent routing or any computer action.
                if not self._recognition_authority_valid(
                    session, epoch, token, consent_expected=consent_expected
                ):
                    self._record(
                        "stale_recognition_discarded",
                        "recognition result discarded: capture/recognition authority was invalidated",
                        session.session_id,
                    )
                    self._to_idle()
                    error = StaleRecognition()
                    return result
                # WP5 (D): refinement runs between final recognition and
                # semantic intent.  The RAW recognized transcript stays in
                # ``_last_transcript``; the REFINED transcript is what
                # semantic validation sees; every applied operation is
                # recorded and reversible.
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
                dispatched_conversation_op = self._last_conversation_operation
                # P5-N22 (P0-4): per-dispatch presentation capture - the
                # settlement details never read another operation's text.
                presented_text = self._last_presented_text
                route_value = self._last_route
                return result
            except BaseException as exc:
                error = exc
                raise
            finally:
                # P5-N21 (P0-2): publish the conversation operation opened
                # by THIS recognition's routing immediately before its
                # settlement callback (the recognition stage has a single
                # worker, so callbacks observe their own dispatch's binding).
                # P5-N22 (P0-4): the settlement delivers THIS dispatch's
                # details (transcript / presented / conversation_op) - no
                # mutable global recognition/response fields contaminate
                # another operation's adoption.
                self._last_recognition_conversation_op = dispatched_conversation_op
                details = {
                    "transcript": result,
                    "presented": presented_text,
                    "route": route_value,
                    "conversation_op": dispatched_conversation_op,
                }
                if on_settled is not None:
                    with contextlib.suppress(Exception):
                        on_settled(error, details)

        _, future = self._recognition_stage.submit(job_id, session.generation, run)
        self._last_recognition_future = future
        if not wait:
            return None
        recognized: TranscriptionResult | None = future.result(timeout=RECOGNITION_WAIT_SECONDS)
        return recognized

    def _admit_dispatch(self, session: ListeningSession) -> DispatchAdmission | None:
        """Bounded admission record (item 3).

        MUST be called while holding ``_dispatch_lock``: validation and
        permit allocation form the single indivisible dispatch decision
        relative to cancellation.  Work executed later under this permit is
        ALREADY-ADMITTED and settles with safe-checkpoint and receipt
        semantics; it never produces stale speech (the speech boundary
        revalidates separately).
        """
        if not self._final_admission(session):
            return None
        return DispatchAdmission(
            epoch=self._recognition_epoch,
            session_id=session.session_id,
            generation=session.generation,
            admitted_at=self._clock(),
        )

    def _final_admission(self, session: ListeningSession) -> bool:
        """Final admission revalidation at the dispatch boundary (item F).

        Re-reads the exact session/generation identity, cancellation and
        consent state immediately before an effectful dispatch (LLM call,
        task execution, speech scheduling).  Callers hold ``_dispatch_lock``
        across THIS check and the effectful enqueue only - never across
        expensive inference or blocking device I/O.
        """
        if self._permissions.state is MicrophonePermissionState.REVOKED:
            return False
        live = self._session
        if (
            live is None
            or live.session_id != session.session_id
            or live.generation != session.generation
        ):
            return False
        return self._lifecycle.state not in {
            VoiceLifecycleState.DISABLED,
            VoiceLifecycleState.CANCELLING,
        }

    def _recognition_authority_valid(
        self,
        session: ListeningSession,
        epoch: int,
        token: CancelledToken,
        *,
        consent_expected: bool,
    ) -> bool:
        """Post-recognition authority revalidation (item 3)."""
        if token.cancelled:
            return False
        if epoch != self._recognition_epoch:
            return False
        live = self._session
        if (
            live is None
            or live.session_id != session.session_id
            or live.generation != session.generation
        ):
            return False
        if consent_expected and self._permissions.state is not MicrophonePermissionState.GRANTED:
            return False
        if self._permissions.state is MicrophonePermissionState.REVOKED:
            return False
        return self._lifecycle.state not in {
            VoiceLifecycleState.DISABLED,
            VoiceLifecycleState.CANCELLING,
        }

    def await_recognition(self, timeout_seconds: float = 5.0) -> bool:
        """Wait boundedly for the in-flight recognition job (tests/flows)."""
        future = self._last_recognition_future
        if future is None:
            return True
        try:
            future.result(timeout=timeout_seconds)
        except Exception:
            return False
        return True

    def await_speech(self, timeout_seconds: float = 5.0) -> bool:
        """Wait boundedly for the in-flight synthesis/playback job."""
        future = self._last_speech_future
        if future is None:
            return True
        try:
            future.result(timeout=timeout_seconds)
        except Exception:
            return False
        return True

    def _to_clarification_required(self) -> None:
        """Reach CLARIFICATION_REQUIRED through a LEGAL lifecycle path.

        Typed or transcript text can arrive while LISTENING/FOLLOW_UP or
        IDLE; a direct transition from those states is illegal and used to
        surface ``INVALID_STATE_TRANSITION`` to ordinary conversational
        input.  Only well-formed paths are used - transitions are never
        forced.
        """
        state = self._lifecycle.state
        if state in (
            VoiceLifecycleState.LISTENING,
            VoiceLifecycleState.FOLLOW_UP_LISTENING,
        ):
            self._transition(VoiceLifecycleState.TRANSCRIBING)
            self._transition(VoiceLifecycleState.CLARIFICATION_REQUIRED)
        elif state is VoiceLifecycleState.TRANSCRIBING:
            self._transition(VoiceLifecycleState.CLARIFICATION_REQUIRED)
        elif state is VoiceLifecycleState.SPEAKING:
            self._transition(VoiceLifecycleState.IDLE)
            self._transition(VoiceLifecycleState.PROCESSING)
            self._transition(VoiceLifecycleState.CLARIFICATION_REQUIRED)
        elif state is VoiceLifecycleState.PROCESSING:
            self._transition(VoiceLifecycleState.CLARIFICATION_REQUIRED)
        elif state is VoiceLifecycleState.IDLE:
            self._transition(VoiceLifecycleState.PROCESSING)
            self._transition(VoiceLifecycleState.CLARIFICATION_REQUIRED)
        else:
            # Any other state cannot legally carry a clarification now; the
            # transition raises and the caller fails closed (unchanged).
            self._transition(VoiceLifecycleState.CLARIFICATION_REQUIRED)

    def _apply_routing(self, session: ListeningSession, routed: RoutedIntent) -> None:
        if routed.disposition is IntentDisposition.CLARIFICATION_REQUIRED:
            self._to_clarification_required()
            prompt = (
                routed.clarification.clarification_prompt if routed.clarification else None
            ) or "Please clarify."
            self._record("clarification", prompt, session.session_id)
            presented = self.present_conversational(
                prompt, kind=ResponseKind.CLARIFICATION
            )
            # P5-N06: the canonical displayed text IS the spoken content.
            self._last_deterministic_response = presented
            # After the prompt speaks, the state RETURNS to
            # CLARIFICATION_REQUIRED - the request still awaits the owner's
            # clarification (the earlier state only persisted because the
            # prompt's speech failed).
            self._post_speech_state = VoiceLifecycleState.CLARIFICATION_REQUIRED
            self._speak(presented, session)
            return
        if routed.disposition is IntentDisposition.REFUSED:
            self._record(
                "intent_refused",
                routed.failure.message if routed.failure else "intent refused",
                session.session_id,
            )
            # P5-N06: refusals are non-model responses too - the canonical
            # refusal is BOTH displayed and spoken (never silent, never a
            # capability-unavailable chain).
            refusal = (
                routed.failure.message
                if routed.failure is not None
                else "Request refused."
            )
            presented = self.present_conversational(refusal, kind=ResponseKind.ERROR)
            self._last_deterministic_response = presented
            self._speak(presented, session)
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
            presented = self.present_conversational(
                result.detail,
                kind=(
                    ResponseKind.CONVERSATION
                    if routed.intent.kind is VoiceIntentKind.CONVERSATIONAL_QUERY
                    else ResponseKind.TASK_UPDATE
                ),
            )
            # Unified conversational boundary (item 4): an informational
            # request invokes the shared production model runtime through
            # the SAME hook whether it originated from typed input or from
            # actually captured frames.  Exactly ONE canonical response is
            # spoken: the model answer on settle, or the deterministic
            # answer when no model operation was opened.
            operation_id = None
            with self._dispatch_lock:
                admission = self._admit_dispatch(session)
                if (
                    admission is not None
                    and routed.intent.kind in _INFORMATIONAL_CONVERSATION_KINDS
                    and self._conversation_submit is not None
                ):
                    # Validation and model enqueue are indivisible here.
                    operation_id = self._conversation_submit(
                        routed.intent.utterance[:2000],
                        session.session_id,
                        session.generation,
                    )
            if admission is None:
                self._record(
                    "dispatch_refused",
                    "conversation dispatch refused at the final admission",
                    session.session_id,
                )
                self._to_idle()
                return
            self._last_conversation_operation = operation_id
            if operation_id is None:
                # Deterministic outcome (P5-N06/N11): no model operation was
                # opened - an honest fallback is spoken AND displayed as ONE
                # canonical string; never "answering through the model".
                if routed.intent.kind is VoiceIntentKind.CONVERSATIONAL_QUERY:
                    presented = self.present_conversational(
                        "local model runtime is not configured; "
                        "this request was handled deterministically",
                        kind=ResponseKind.CONVERSATION,
                    )
                self._last_deterministic_response = presented
                self._speak(presented, session)
            else:
                self._last_deterministic_response = None
                # WP4: visual ack is immediate (envelope reads
                # pending_ack_text); the audible half is armed for THIS
                # exact operation only.
                self._arm_ack(operation_id, session, routed.intent.utterance)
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
        with self._dispatch_lock:
            admission = self._admit_dispatch(session)
        if admission is None:
            self._record(
                "dispatch_refused",
                "task dispatch refused at the final admission",
                session.session_id,
            )
            self._to_idle()
            return
        # Already-admitted work (bounded admission record, item 3): the
        # dispatch decision was made indivisibly under the authority lock;
        # execution runs outside it with safe-checkpoint and receipt
        # semantics.  Result speech re-admits at the scheduling boundary.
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
        presented = self.present_conversational(self._response_text(result), kind=kind)
        # P5-N06: deterministic route outcomes (including capability
        # refusals) display exactly what they speak.
        self._last_deterministic_response = presented
        self._speak(presented, session)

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
        elif kind is VoiceIntentKind.CONVERSATIONAL_QUERY:
            detail = "answering through the verified local model; no task authority involved"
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

    # ------------------------------------------------------------------
    # WP4 (P5-N10): deterministic contextual acknowledgments.
    # ------------------------------------------------------------------

    @property
    def pending_ack_text(self) -> str | None:
        """Visual ack text for the operation awaiting a model answer.

        Returned synchronously in the submit envelope (target < 200 ms);
        selected from bounded phrase families - never model inference.
        """
        if self._pending_ack is None:
            return None
        return str(self._pending_ack["text"])

    def _arm_ack(self, operation_id: str, session: ListeningSession, utterance: str) -> None:
        """Arm the contextual ack for ONE exact operation.

        The visual half is immediate (envelope); the audible half fires at
        ``_ACK_DELAY_SECONDS`` ONLY if the operation is still awaiting its
        answer - a fast response, Stop, session replacement or shutdown
        cancels it first (exact-operation binding, never a stale ack).
        """
        self._cancel_pending_ack("superseded")
        ack_text = self._ack_policy.select(utterance)
        self._pending_ack = {"operation_id": operation_id, "text": ack_text}
        handle = self._ack_scheduler(
            _ACK_DELAY_SECONDS, lambda: self._fire_ack(operation_id, session)
        )
        self._pending_ack_handle = handle
        # A scheduler may hand back a startable timer.
        if handle is not None and hasattr(handle, "start"):
            handle.start()

    def _cancel_pending_ack(self, reason: str) -> None:
        # The claim is the ack's admission ticket: clearing it here makes
        # every cancellation path (Stop, new request, answer arrival, DND,
        # quiet, shutdown, privacy events) indivisible relative to the ack's
        # speak admission (P5-N14 correction 4).
        self._ack_claim = None
        handle = self._pending_ack_handle
        self._pending_ack_handle = None
        had = self._pending_ack is not None
        self._pending_ack = None
        if handle is not None and hasattr(handle, "cancel"):
            handle.cancel()
        if had and reason != "superseded":
            self._record("ack_cancelled", reason, None)

    def _fire_ack(self, operation_id: str, session: ListeningSession) -> None:
        with self._dispatch_lock:
            pending = self._pending_ack
            if pending is None or pending["operation_id"] != operation_id:
                return
            self._pending_ack = None
            self._pending_ack_handle = None
            # Skip when the answer already arrived (fast responses) or this
            # operation is no longer the one awaiting an answer.
            if self._last_conversation_operation != operation_id:
                return
            # Quiet mode, DND and session replacement suppress audible
            # acknowledgments; the visual half already served the owner.
            if self.do_not_disturb or self.quiet_mode or self._session is not session:
                return
            if self._lifecycle.state is VoiceLifecycleState.SPEAKING:
                return
            # P5-N14 correction 4: the claim is admitted HERE; ``_speak``
            # re-checks it inside its own dispatch-lock admission so a Stop,
            # supersession, shutdown or arriving answer racing the gap can
            # never let a stale acknowledgment speak.
            self._ack_claim = operation_id
        self._speak(
            str(pending["text"]),
            session,
            canonical=False,
            kind="ack",
            ack_operation=operation_id,
        )

    @property
    def presentation(self) -> PresentationLayer:
        """The presentation layer (personality + speech-only pronunciation)."""
        return self._presentation

    def set_pronunciation(self, vocabulary: dict[str, str]) -> None:
        """Install the bounded owner pronunciation vocabulary (P5-N09).

        Speech-only: displayed answers, code, documents and structured
        receipts keep their canonical form and meaning is never changed.
        """
        from dataclasses import replace

        self._presentation = PresentationLayer(
            replace(self._presentation.config, pronunciation=dict(vocabulary))
        )

    @property
    def last_presented_text(self) -> str | None:
        """Canonical personalised text of the most recent response (display)."""
        return self._last_presented_text

    @property
    def refinement(self) -> RefinementResult | None:
        """Refinement operations of the most recent recognition (reversible)."""
        return self._last_refinement

    def set_conversation_submit(self, submit: Callable[[str, str, int], str | None] | None) -> None:
        """Register the unified conversational boundary (item 4).

        The hook receives ``(text, session_id, generation)`` and returns a
        bounded operation id from the shared production model runtime.  It
        is invoked identically for typed input and for informational
        requests originating from actually captured frames.
        """
        self._conversation_submit = submit

    @property
    def last_conversation_operation(self) -> str | None:
        """Operation id opened for the most recent informational request."""
        return self._last_conversation_operation

    def _set_speech_outcome(
        self,
        job_id: str,
        stage: str,
        outcome: str,
        failure: str | None = None,
        detail: str | None = None,
    ) -> None:
        """Record the truthful speech-progress view for one speech job.

        The vocabulary is CLOSED (P5-N04): stages
        ``scheduled|synthesizing|playing|drained|discarded|failed``,
        outcomes ``pending|completed|failed|cancelled``, and failure labels
        are bounded codes only - never raw runtime diagnostics.
        """
        self._speech_outcomes[job_id] = {
            "stage": stage,
            "outcome": outcome,
            "failure": failure,
            "detail": (detail or "")[:128] or None,
        }
        if len(self._speech_outcomes) > 32:
            for stale in list(self._speech_outcomes)[: len(self._speech_outcomes) - 32]:
                self._speech_outcomes.pop(stale, None)

    def speech_outcome(self, job_id: str | None) -> dict[str, str | None] | None:
        """The live truthful speech-progress view for one speech job (P5-N04).

        A software playback receipt ("drained") reports that the device
        stream accepted and drained the frames - it NEVER claims physical
        audibility.
        """
        if not job_id:
            return None
        view = self._speech_outcomes.get(job_id)
        return dict(view) if view is not None else None

    def speak_presented(self, text: str) -> str | None:
        """Speak one ALREADY personalised conversational answer (WP-F).

        WP4 (P5-N10): the arriving answer SUPERSEDES any pending contextual
        acknowledgment - a fast response never leaves a stale ack behind.

        Used when an asynchronous model answer arrives: personalization has
        already happened exactly once in :meth:`present_conversational`, so
        this path never personalizes a second time.  Without an active
        session the typed/display path remains fully functional.

        Returns the speech-job identity whose truthful outcome is reported
        by :meth:`speech_outcome` (P5-N04), or ``None`` when speech was not
        scheduled.  Text presentation is independent of speech completion:
        this method never raises into the conversational settlement.
        """
        self._cancel_pending_ack("answer arrived")
        session = self._session
        if session is None:
            self._last_presented_text = text
            return None
        try:
            # Never block the shared model inference loop with TTS or
            # device playback: synthesis runs on the owned worker (item 1).
            return self._speak(text, session, wait=False)
        except Exception as exc:
            self._record(
                "speech_refused",
                f"speech scheduling failed: {type(exc).__name__}",
                session.session_id,
            )
            return None

    def _speak(
        self,
        text: str,
        session: ListeningSession,
        *,
        wait: bool = False,
        canonical: bool = True,
        kind: str = "response",
        ack_operation: str | None = None,
    ) -> str | None:
        """Synthesize and play a bounded response on the OWNED synthesis worker.

        ``text`` is the canonical personalised response computed exactly once
        by :meth:`present_conversational` at the response site - this method
        never personalizes a second time.  Synthesis and device playback run
        on the bounded synthesis stage so the authenticated control channel
        and the shared model inference loop are never blocked by TTS or
        device I/O (item 1).  Typed output always remains.
        """
        job_id = str(uuid4())
        speech_generation = session.generation

        def run(token: CancelledToken) -> None:
            # Re-validate admission when the worker starts: a cancellation or
            # session replacement racing the enqueue dispatches no effectful
            # synthesis or playback (item F).
            with self._dispatch_lock:
                if not self._final_admission(session):
                    self._record(
                        "speech_discarded",
                        "speech job refused at the worker dispatch boundary",
                        session.session_id,
                    )
                    self._set_speech_outcome(
                        job_id,
                        "discarded",
                        "cancelled",
                        detail="speech job refused at the worker dispatch boundary",
                    )
                    return
            if token.cancelled:
                self._record(
                    "speech_discarded", "speech job cancelled before synthesis", session.session_id
                )
                self._set_speech_outcome(
                    job_id, "discarded", "cancelled", detail="cancelled before synthesis"
                )
                return
            self._set_speech_outcome(job_id, "synthesizing", "pending")
            # Legal lifecycle entry for speech: asynchronous conversational
            # answers may arrive while listening/idle; follow the established
            # LISTENING -> IDLE -> PROCESSING -> SPEAKING path (never force).
            if self._lifecycle.state in {
                VoiceLifecycleState.LISTENING,
                VoiceLifecycleState.FOLLOW_UP_LISTENING,
                VoiceLifecycleState.IDLE,
                # A clarification prompt speaks from CLARIFICATION_REQUIRED
                # through the same legal path (P5-N06 display==spoken).
                VoiceLifecycleState.CLARIFICATION_REQUIRED,
            }:
                self._transition(VoiceLifecycleState.IDLE)
                self._transition(VoiceLifecycleState.PROCESSING)
            elif self._lifecycle.state is VoiceLifecycleState.TRANSCRIBING:
                # Recognition-driven informational responses may speak
                # directly after transcription settles.
                self._transition(VoiceLifecycleState.PROCESSING)
            # WP8/G: the DISPLAYED response keeps the canonical form; only the
            # spoken rendering is normalized (acronyms, units, filenames, IPs).
            # Substantive meaning is never changed.
            from aether.voice.speakable import for_speech, join_sentences, partition_sentences

            # P5-N09: speech-only pronunciation normalization (built-in
            # acronyms + the bounded owner vocabulary); the displayed text
            # keeps the canonical answer unchanged.
            spoken_text = for_speech(
                text, pronunciation=self._presentation.pronunciation()
            )
            base_text = spoken_text[: self.config.tts_max_chars]
            sentences = partition_sentences(base_text) or [base_text]
            admit_id = str(uuid4())
            try:
                self._governor.admit(admit_id, "tts")
            except AdmissionDenied as exc:
                self._record("degraded_typed", exc.failure.message, session.session_id)
                self._set_speech_outcome(
                    job_id,
                    "failed",
                    "failed",
                    failure="admission_denied",
                    detail=exc.failure.message,
                )
                self._to_idle()
                return
            # WP5 (P5-N11): sentence-level incremental synthesis and
            # playback with bounded buffers - first audio starts after the
            # first sentence instead of the complete synthesis.  The
            # partition is exact and the canonical final text stays
            # authoritative; a cancelled operation synthesizes NOTHING
            # further, and a mid-stream failure falls back to a complete
            # single-stream synthesis of the remaining text.
            expected: list[tuple[str, int]] = []
            used_complete_fallback = False
            try:
                for index, sentence in enumerate(sentences):
                    if token.cancelled:
                        self._record(
                            "speech_discarded",
                            "speech job cancelled during synthesis; result discarded",
                            session.session_id,
                        )
                        self._set_speech_outcome(
                            job_id,
                            "discarded",
                            "cancelled",
                            detail="cancelled during synthesis",
                        )
                        return
                    request = SynthesisRequest(
                        request_id=str(uuid4()),
                        session_id=session.session_id,
                        generation=speech_generation,
                        text=sentence,
                        voice_id=self.config.tts_voice_id,
                        created_at=self._clock(),
                    )
                    try:
                        piece = self._tts.synthesize(request)
                    except TtsError:
                        if index == 0:
                            raise
                        # Complete-response fallback (WP5): the REMAINING
                        # text is synthesized as ONE stream so the response
                        # is never omitted halfway.
                        request = SynthesisRequest(
                            request_id=str(uuid4()),
                            session_id=session.session_id,
                            generation=speech_generation,
                            text=join_sentences(sentences[index:]),
                            voice_id=self.config.tts_voice_id,
                            created_at=self._clock(),
                        )
                        piece = self._tts.synthesize(request)
                        used_complete_fallback = True
                    if token.cancelled:
                        # Revocation/cancellation landing mid-synthesis is
                        # revalidated BEFORE any playback (item 3/F).
                        self._record(
                            "speech_discarded",
                            "speech job cancelled during synthesis; result discarded",
                            session.session_id,
                        )
                        self._set_speech_outcome(
                            job_id,
                            "discarded",
                            "cancelled",
                            detail="cancelled during synthesis",
                        )
                        return
                    if index == 0:
                        self._transition(VoiceLifecycleState.SPEAKING)
                        self._set_speech_outcome(job_id, "playing", "pending")
                    # P5-N04: every synthesized chunk is expected accounting
                    # against the ACTUAL receipts - nothing is ever dropped
                    # from the truth table.
                    for chunk in piece:
                        expected.append((chunk.event.chunk_id, chunk.audio.frame_count))
                    # P5-N14 correction 4: ALL produced chunks are drained
                    # in bounded batches - nothing is omitted or duplicated
                    # beyond the queue bound; exact receipt accounting holds.
                    remaining = list(piece)
                    while remaining:
                        batch = remaining[: self.config.max_pending_syntheses]
                        del remaining[: len(batch)]
                        for chunk in batch:
                            try:
                                self._playback.enqueue(chunk)
                            except PlaybackError as exc:
                                self._record(
                                    "playback_error", exc.failure.message, session.session_id
                                )
                                self._set_speech_outcome(
                                    job_id,
                                    "failed",
                                    "failed",
                                    failure="playback_error",
                                    detail=exc.failure.message,
                                )
                                return
                        # Bounded incremental playback: this batch plays
                        # before the next one is enqueued.
                        if not self._drain_playback(session, job_id):
                            return
                    if used_complete_fallback:
                        # The fallback stream already carried every
                        # remaining sentence exactly once - never duplicate.
                        break
            except TtsError as exc:
                self._record("tts_unavailable", exc.failure.message, session.session_id)
                # Missing speech runtime must not disable typed responses.
                # The speech outcome is recorded HONESTLY (P5-N04) with the
                # bounded failure label and our sanitized message.
                self._set_speech_outcome(
                    job_id,
                    "failed",
                    "failed",
                    failure="synthesis_unavailable",
                    detail=exc.failure.message,
                )
                self._to_idle()
                return
            finally:
                self._governor.release(admit_id)
            self._play_next_chunks(
                session,
                job_id=job_id,
                expected=expected,
                token=token,
                open_follow_up=kind != "ack",
            )

        # Final admission and enqueue form ONE indivisible dispatch decision
        # relative to cancellation (item 3): validation is never released
        # before the effectful enqueue.  The lock is not held across
        # inference or device I/O - those run on the owned worker - and the
        # bounded wait below runs outside the lock.
        with self._dispatch_lock:
            if not self._final_admission(session):
                self._record(
                    "speech_refused",
                    "speech not admitted at the dispatch boundary",
                    session.session_id,
                )
                self._set_speech_outcome(
                    job_id,
                    "failed",
                    "failed",
                    failure="admission_denied",
                    detail="speech not admitted at the dispatch boundary",
                )
                return None
            # P5-N14 correction 4: an acknowledgment's admission is
            # INDIVISIBLE with its enqueue relative to cancellation,
            # operation replacement and arriving substantive answers - the
            # claim is re-checked under the SAME dispatch lock.
            if ack_operation is not None and self._ack_claim != ack_operation:
                self._record(
                    "ack_discarded",
                    "acknowledgment superseded before speaking",
                    session.session_id,
                )
                self._set_speech_outcome(
                    job_id,
                    "discarded",
                    "cancelled",
                    detail="acknowledgment superseded before speaking",
                )
                return None
            if canonical:
                # An acknowledgment never overwrites the canonical answer.
                self._last_presented_text = text
            self._set_speech_outcome(job_id, "scheduled", "pending")
            try:
                _, future = self._synthesis_stage.submit(job_id, speech_generation, run)
            except Exception as exc:
                # The owned stage rejected the job (closed, duplicate or
                # saturated): an honest terminal outcome, never a job left
                # pending forever (P5-N04).
                self._set_speech_outcome(
                    job_id,
                    "failed",
                    "failed",
                    failure="scheduling_failed",
                    detail=f"speech worker rejected the job ({type(exc).__name__})",
                )
                return None
            self._last_speech_future = future
            future.add_done_callback(lambda f: self._speech_job_finished(job_id, f))
        if wait:
            with contextlib.suppress(Exception):
                future.result(timeout=RECOGNITION_WAIT_SECONDS)
        return job_id

    # Reasons the playback boundary records when speech is stopped, revoked
    # or invalidated (its own lifecycle story - never a sink's receipt).
    _PLAYBACK_CANCEL_REASONS = frozenset(
        {
            "stopped",
            "consent revoked",
            "session replaced",
            "shutdown",
            # P5-N08/N12: a write aborted by a deliberate Stop/interrupt is
            # verified intentional cancellation - never a playback error.
            "aborted by intentional stop",
        }
    )

    def _derive_playback_outcome(
        self,
        expected: list[tuple[str, int]],
        token: CancelledToken | None,
    ) -> tuple[str, str, str | None, str]:
        """The truthful terminal speech outcome for ONE job (P5-N04).

        Successful completion requires every one of the job's exact chunk
        identities to carry a DRAINED receipt with COMPLETE frame accounting.
        Interrupted, failed, stale, discarded, empty or partially played
        output is never reported as successful completion.
        """
        if not expected:
            return (
                "failed",
                "failed",
                "no_audio_produced",
                "the speech pipeline produced no audio output",
            )
        expected_ids = {chunk_id for chunk_id, _ in expected}
        terminal: dict[str, ChunkPlaybackRecord] = {}
        for record in self._playback.records:
            if record.chunk_id in expected_ids:
                terminal[record.chunk_id] = record
        incomplete: list[ChunkPlaybackRecord | None] = []
        cancelled = bool(token is not None and token.cancelled)
        for chunk_id, frames in expected:
            record = terminal.get(chunk_id)
            if (
                record is not None
                and record.phase is PlaybackPhase.DRAINED
                and record.frames_written == frames
            ):
                continue
            if record is not None and record.detail in self._PLAYBACK_CANCEL_REASONS:
                cancelled = True
            incomplete.append(record)
        if not incomplete:
            # A drained SOFTWARE receipt: the device stream accepted and
            # drained the frames - physical audibility is never claimed.
            return (
                "drained",
                "completed",
                None,
                "device stream drained (software receipt; audibility not verified)",
            )
        if cancelled:
            return ("discarded", "cancelled", None, "cancelled before playback completed")
        if any(
            record is not None and record.phase is PlaybackPhase.FAILED for record in incomplete
        ):
            return ("failed", "failed", "playback_error", "the playback device failed while speaking")
        return (
            "failed",
            "failed",
            "playback_incomplete",
            "playback incomplete (interrupted, partially played or not played)",
        )

    def _speech_job_finished(self, job_id: str, future: Future[Any]) -> None:
        """Honest terminal outcomes for workers that never settled the job.

        A queued worker cancelled before its body ran (``StageJobCancelled``
        or a dropped future) is reported as cancelled/discarded; an
        unexpected worker exception is reported as a bounded failure - never
        a speech job left pending forever (P5-N04).
        """
        current = self._speech_outcomes.get(job_id)
        if current is None or current.get("outcome") != "pending":
            return
        if future.cancelled():
            self._set_speech_outcome(
                job_id, "discarded", "cancelled", detail="cancelled before the speech worker ran"
            )
            return
        with contextlib.suppress(Exception):
            exc = future.exception()
            if exc is None:
                self._set_speech_outcome(
                    job_id,
                    "failed",
                    "failed",
                    failure="scheduling_failed",
                    detail="the speech worker ended without a terminal outcome",
                )
            elif isinstance(exc, StageJobCancelled):
                self._set_speech_outcome(
                    job_id,
                    "discarded",
                    "cancelled",
                    detail="cancelled before the speech worker ran",
                )
            else:
                self._set_speech_outcome(
                    job_id,
                    "failed",
                    "failed",
                    failure="scheduling_failed",
                    detail=f"speech worker failed ({type(exc).__name__})",
                )

    def _drain_playback(self, session: ListeningSession, job_id: str | None = None) -> bool:
        """Play every queued chunk; False when a genuine playback error was
        recorded (its terminal outcome is already set)."""
        while True:
            try:
                played = self._playback.play_next()
            except PlaybackError as exc:
                self._record("playback_error", exc.failure.message, session.session_id)
                if job_id is not None:
                    self._set_speech_outcome(
                        job_id,
                        "failed",
                        "failed",
                        failure="playback_error",
                        detail=exc.failure.message,
                    )
                self._to_idle()
                return False
            if played is None:
                break
        return True

    def _play_next_chunks(
        self,
        session: ListeningSession,
        job_id: str | None = None,
        *,
        expected: list[tuple[str, int]] | None = None,
        token: CancelledToken | None = None,
        open_follow_up: bool = True,
    ) -> None:
        if not self._drain_playback(session, job_id):
            return
        if job_id is not None:
            current = self._speech_outcomes.get(job_id)
            if current is None or current.get("outcome") == "pending":
                # P5-N04: the terminal outcome is derived from the exact
                # job's chunk identities and actual receipts.  An earlier
                # failure is terminal and is never overwritten.
                stage, outcome, failure, detail = self._derive_playback_outcome(
                    expected or [], token
                )
                self._set_speech_outcome(job_id, stage, outcome, failure=failure, detail=detail)
        self._playback_done(session, open_follow_up=open_follow_up)

    def _playback_done(
        self, session: ListeningSession, *, open_follow_up: bool = True
    ) -> None:
        if not open_follow_up:
            # Acknowledgment speech NEVER acquires follow-up capture
            # authority (P5-N14 correction 4).
            self._post_speech_state = None
            self._to_idle()
            return
        if self._lifecycle.state is VoiceLifecycleState.SPEAKING:
            # Open the configurable follow-up window after a response.
            try:
                window = self._follow_up.start(session.session_id, authorized=True)
            except FollowUpError as exc:
                self._record("followup_error", exc.failure.message, session.session_id)
                window = None
            if window is not None:
                self._post_speech_state = None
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
            if self._post_speech_state is VoiceLifecycleState.CLARIFICATION_REQUIRED:
                self._post_speech_state = None
                self._to_idle()
                if self._lifecycle.state is VoiceLifecycleState.IDLE:
                    self._transition(VoiceLifecycleState.PROCESSING)
                    self._transition(VoiceLifecycleState.CLARIFICATION_REQUIRED)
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
        self._cancel_pending_ack("stopped")
        """Barge-in / Stop: stop pending speech only (never task execution).

        In-flight synthesis is signalled cooperatively too: a TTS result
        arriving after the interruption is discarded, never played.
        """
        self._synthesis_stage.cancel_all()
        ack = self._playback.stop()
        self._wake_word.mark_playback_active(False)
        self._record("speech_cancelled", ack.detail or "speech cancelled")
        if self._lifecycle.state is VoiceLifecycleState.SPEAKING:
            self._lifecycle.force(VoiceLifecycleState.IDLE)
        return ack

    def ptt_cancel_interval(self, interval_id: int) -> CancellationAck | None:
        """Cancel ONLY the capture interval owned by ``interval_id``.

        A stale, duplicate or superseded identity returns ``None`` and the
        live capture is untouched (P5-N15, P0-2).  The global Stop and
        privacy revocation keep their intentional cancel-all authority
        through :meth:`cancel_listening` and :meth:`revoke_consent`.
        """
        with self._dispatch_lock:
            if interval_id != self._capture_interval_id:
                return None
            self._capture_interval_id = None
        return self.cancel_listening()

    def cancel_listening(self) -> CancellationAck:
        """Stop control: cancel CAPTURE and recognition, not merely speech.

        PTT/Stop cancellation must cancel capture (item 3/5).  Capture and
        recognition authority is invalidated BEFORE waiting for worker
        settlement so a recognition completing afterwards can never execute
        a stale command.  The acknowledgement distinguishes a REQUESTED
        cancellation (workers may still be settling) from an ACKNOWLEDGED
        one (capture stopped, no owned recognition job remains).
        """
        requested = self._clock()
        # 1. Invalidate capture/recognition authority first, inside the
        #    same authority protocol as dispatch (item 3).
        with self._dispatch_lock:
            self._recognition_epoch += 1
            self._segmenter = None
            self._capture_interval_id = None
        # 2. Signal cooperative cancellation to owned workers, then wait
        #    bounded for capture settlement and release the device.
        self._recognition_stage.cancel_all()
        capture_settled = self._stop_capture()
        # 3. Speech is stopped too (Stop covers speech + listening); task
        #    cancellation authority remains strictly separate.
        self.interrupt_speech()
        self._synthesis_stage.cancel_all()
        # P5-N16 (P0-3): settlement is measured AFTER a bounded wait for the
        # cancelled jobs to actually unwind - a teardown race must never
        # mislabel an acknowledged cancellation as merely requested, and a
        # job that genuinely outlives the bound stays honestly REQUESTED.
        remaining = self._await_recognition_settlement()
        verified = capture_settled and remaining == 0
        return CancellationAck(
            ack_id=str(uuid4()),
            scope=CancellationScope.LISTENING,
            outcome=(
                CancellationOutcome.CANCELLATION_ACKNOWLEDGED
                if verified
                else CancellationOutcome.CANCELLATION_REQUESTED
            ),
            requested_at=requested,
            acknowledged_at=self._clock() if verified else None,
            task_id=None,
            detail=(
                "capture stopped, recognition cancelled and speech interrupted"
                if verified
                else f"cancellation requested; {remaining} recognition job(s) still settling"
            ),
        )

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
            self._cancel_pending_ack("do not disturb enabled")
            self._follow_up.close(reason="do-not-disturb enabled")
            self._record("dnd", "do-not-disturb enabled; follow-up listening closed")
        else:
            self._record("dnd", "do-not-disturb disabled")

    def set_follow_up_runtime(self, *, enabled: bool, window_seconds: float) -> None:
        """Apply follow-up bounds to config AND the LIVE manager (P5-N14).

        The authoritative configuration and the actual operating state are
        updated as ONE step - readback can never describe a stale manager.
        """
        with self._dispatch_lock:
            self.config = self.config.model_copy(
                update={
                    "follow_up_enabled": bool(enabled),
                    "follow_up_window_seconds": float(window_seconds),
                }
            )
            self._follow_up.reconfigure(
                enabled=bool(enabled), window_seconds=float(window_seconds)
            )

    def set_quiet_mode(self, enabled: bool) -> None:
        self._notifications.set_quiet_mode(enabled)
        if enabled:
            self._cancel_pending_ack("quiet mode enabled")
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
            # P5-N02: actual audio-output health is reported separately from
            # component availability - asset verification never implies that
            # synthesis or playback succeeded.
            self._playback.health(),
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
