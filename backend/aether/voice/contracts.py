"""Versioned, strictly validated voice contracts (Phase 5, Work Package A2).

Spec refs: Voice/speech interface, Privacy and retention defaults, Task
orchestration.  These contracts describe *voice pipeline* state only.  They
are deliberately separate from the authoritative task-state vocabulary: a
voice session reaching a terminal voice state never implies that any
computer action succeeded.

Every message is size-bounded and extra fields are forbidden.  Nothing in
this module is an authorization token: transcripts are untrusted input with
evidence of their origin (see :mod:`aether.voice.intent`).
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

VOICE_CONTRACT_VERSION = "1.0"

_HEX_SHA256 = r"^[0-9a-fA-F]{64}$"
_ID = r"^[A-Za-z0-9._:-]{1,128}$"


class StrictContract(BaseModel):
    """Base for all voice contracts: strict fields, no silent coercion."""

    model_config = ConfigDict(extra="forbid", strict=True)


# ---------------------------------------------------------------------------
# Structured failure reasons (Work Package A2)
# ---------------------------------------------------------------------------


class VoiceFailureCode(StrEnum):
    """Bounded, machine-readable failure vocabulary for the voice stack."""

    MICROPHONE_DISABLED = "MICROPHONE_DISABLED"
    MICROPHONE_PERMISSION_DENIED = "MICROPHONE_PERMISSION_DENIED"
    DEVICE_UNAVAILABLE = "DEVICE_UNAVAILABLE"
    DEVICE_LOST = "DEVICE_LOST"
    SESSION_EXPIRED = "SESSION_EXPIRED"
    SESSION_REPLACED = "SESSION_REPLACED"
    STALE_EVENT = "STALE_EVENT"
    DUPLICATE_SUBMISSION = "DUPLICATE_SUBMISSION"
    QUEUE_FULL = "QUEUE_FULL"
    MALFORMED_AUDIO = "MALFORMED_AUDIO"
    NO_UTTERANCE = "NO_UTTERANCE"
    UTTERANCE_TOO_SHORT = "UTTERANCE_TOO_SHORT"
    UTTERANCE_TOO_LONG = "UTTERANCE_TOO_LONG"
    RECOGNITION_TIMEOUT = "RECOGNITION_TIMEOUT"
    RECOGNITION_UNAVAILABLE = "RECOGNITION_UNAVAILABLE"
    TRANSCRIPT_REFUSED = "TRANSCRIPT_REFUSED"
    SYNTHESIS_UNAVAILABLE = "SYNTHESIS_UNAVAILABLE"
    SYNTHESIS_TIMEOUT = "SYNTHESIS_TIMEOUT"
    PLAYBACK_DEVICE_FAILURE = "PLAYBACK_DEVICE_FAILURE"
    PLAYBACK_REVOKED = "PLAYBACK_REVOKED"
    RUNTIME_UNAVAILABLE = "RUNTIME_UNAVAILABLE"
    ASSET_INTEGRITY_FAILED = "ASSET_INTEGRITY_FAILED"
    BOUND_EXCEEDED = "BOUND_EXCEEDED"
    INVALID_STATE_TRANSITION = "INVALID_STATE_TRANSITION"
    PRIVACY_REVOKED = "PRIVACY_REVOKED"
    CANCELLED = "CANCELLED"
    INTERNAL_ERROR = "INTERNAL_ERROR"
    UNAUTHORIZED_ACTION = "UNAUTHORIZED_ACTION"
    AMBIGUOUS_REQUEST = "AMBIGUOUS_REQUEST"
    CLARIFICATION_REQUIRED = "CLARIFICATION_REQUIRED"


class VoiceFailure(StrictContract):
    """Structured failure detail; never carries raw audio or secrets."""

    schema_version: str = VOICE_CONTRACT_VERSION
    code: VoiceFailureCode
    message: str = Field(min_length=1, max_length=512)
    component: str = Field(min_length=1, max_length=64, pattern=_ID)
    retriable: bool = False
    detail: str | None = Field(default=None, max_length=1024)


# ---------------------------------------------------------------------------
# Voice configuration (Work Package A2)
# ---------------------------------------------------------------------------


class VoiceResourcePolicy(StrEnum):
    """Resource profiles consistent with the Master Specification (WP H)."""

    QUIET = "QUIET"
    BALANCED = "BALANCED"
    PERFORMANCE = "PERFORMANCE"


class SttEngine(StrEnum):
    WHISPER_CPP = "whisper_cpp"
    SYNTHETIC = "synthetic"


class TtsEngine(StrEnum):
    KOKORO = "kokoro"
    PIPER = "piper"
    SYNTHETIC = "synthetic"


class WakeWordEngine(StrEnum):
    OPENWAKEWORD = "openwakeword"
    DISABLED = "disabled"


class VadEngine(StrEnum):
    SILERO = "silero"
    ENERGY = "energy"


class CommandMode(StrEnum):
    """Explicit command-versus-dictation separation (Work Package B5)."""

    COMMAND = "COMMAND"
    DICTATION = "DICTATION"
    CONVERSATION = "CONVERSATION"


class VoiceConfig(StrictContract):
    """Runtime voice configuration.

    Microphone capture is disabled by default (R-012, E-22).  The wake phrase
    is configurable and never authenticates anything.
    """

    schema_version: str = VOICE_CONTRACT_VERSION

    # Privacy defaults: capture off until explicit opt-in.
    microphone_enabled: bool = False

    # Wake word.
    wake_word_enabled: bool = False
    wake_word_engine: WakeWordEngine = WakeWordEngine.DISABLED
    wake_phrase: str = Field(default="Hey Aether", min_length=2, max_length=64)
    wake_sensitivity: float = Field(default=0.5, ge=0.0, le=1.0)
    wake_debounce_seconds: float = Field(default=1.0, ge=0.0, le=30.0)
    wake_cooldown_seconds: float = Field(default=3.0, ge=0.0, le=120.0)
    wake_rolling_buffer_seconds: float = Field(default=2.5, ge=0.1, le=10.0)

    # Push-to-talk fallback.  A shortcut is only registered after the user
    # explicitly configures one; an empty value means "no global shortcut".
    push_to_talk_shortcut: str = Field(default="", max_length=64)
    push_to_talk_enabled: bool = False

    # VAD / segmentation bounds.
    vad_engine: VadEngine = VadEngine.ENERGY
    sample_rate_hz: int = Field(default=16_000, ge=8_000, le=48_000)
    frame_ms: int = Field(default=30, ge=10, le=100)
    min_utterance_ms: int = Field(default=250, ge=10, le=5_000)
    max_utterance_ms: int = Field(default=15_000, ge=100, le=120_000)
    silence_endpoint_ms: int = Field(default=700, ge=20, le=5_000)
    # Hard recording deadline so a failed silence detector can never record
    # indefinitely (Work Package B4).
    max_recording_ms: int = Field(default=30_000, ge=1_000, le=300_000)

    # Recognition.
    stt_engine: SttEngine = SttEngine.WHISPER_CPP
    stt_language: str = Field(default="en", min_length=2, max_length=16)
    stt_detect_language: bool = False
    stt_deadline_seconds: float = Field(default=30.0, ge=1.0, le=300.0)
    command_mode: CommandMode = CommandMode.COMMAND

    # Synthesis.
    tts_engine: TtsEngine = TtsEngine.KOKORO
    tts_voice_id: str = Field(default="default", min_length=1, max_length=64, pattern=_ID)
    tts_deadline_seconds: float = Field(default=30.0, ge=1.0, le=300.0)
    tts_max_chars: int = Field(default=4_000, ge=1, le=32_000)

    # Follow-up window (Work Package E): 6 second default per the Master
    # Specification, separately configurable and disableable.
    follow_up_enabled: bool = False
    follow_up_window_seconds: float = Field(default=6.0, ge=0.5, le=60.0)
    follow_up_max_extensions: int = Field(default=3, ge=0, le=10)
    follow_up_max_total_seconds: float = Field(default=60.0, ge=1.0, le=600.0)

    # Bounded queues and outstanding operations.
    max_queued_events: int = Field(default=64, ge=4, le=1_024)
    max_pending_syntheses: int = Field(default=8, ge=1, le=64)
    max_playback_chunks: int = Field(default=32, ge=2, le=256)
    max_session_seconds: int = Field(default=1_800, ge=30, le=14_400)

    # Resource policy (Work Package H).
    resource_policy: VoiceResourcePolicy = VoiceResourcePolicy.BALANCED
    max_concurrent_heavy_jobs: int = Field(default=1, ge=1, le=4)

    @model_validator(mode="after")
    def _check_consistency(self) -> VoiceConfig:
        if self.wake_word_enabled and self.wake_word_engine is WakeWordEngine.DISABLED:
            raise ValueError("wake_word_enabled requires a concrete wake-word engine")
        if self.push_to_talk_enabled and not self.push_to_talk_shortcut.strip():
            raise ValueError("push_to_talk_enabled requires an explicitly configured shortcut")
        if self.min_utterance_ms > self.max_utterance_ms:
            raise ValueError("min_utterance_ms must not exceed max_utterance_ms")
        if self.silence_endpoint_ms > self.max_utterance_ms:
            raise ValueError("silence_endpoint_ms must not exceed max_utterance_ms")
        if self.max_utterance_ms > self.max_recording_ms:
            raise ValueError("max_utterance_ms must not exceed max_recording_ms")
        if self.follow_up_window_seconds > self.follow_up_max_total_seconds:
            raise ValueError("follow-up window must fit inside the follow-up total bound")
        return self


# ---------------------------------------------------------------------------
# Microphone permission state (Work Packages A2, B1)
# ---------------------------------------------------------------------------


class MicrophonePermissionState(StrEnum):
    DISABLED = "DISABLED"
    REQUESTED = "REQUESTED"
    GRANTED = "GRANTED"
    DENIED = "DENIED"
    REVOKED = "REVOKED"
    DEVICE_UNAVAILABLE = "DEVICE_UNAVAILABLE"


class MicrophonePermission(StrictContract):
    """Session-scoped microphone consent.  Granting it confers nothing else."""

    schema_version: str = VOICE_CONTRACT_VERSION
    state: MicrophonePermissionState = MicrophonePermissionState.DISABLED
    device_id: str | None = Field(default=None, max_length=128)
    granted_at: datetime | None = None
    expires_at: datetime | None = None
    # The only scope a microphone grant ever carries.
    scope: Literal["microphone_capture"] = "microphone_capture"
    revoked_reason: VoiceFailureCode | None = None

    @property
    def may_capture(self) -> bool:
        return self.state is MicrophonePermissionState.GRANTED


# ---------------------------------------------------------------------------
# Listening sessions (Work Packages A2, B1, E)
# ---------------------------------------------------------------------------


class ListeningSession(StrictContract):
    """Identity and bounds of one authorized listening session."""

    schema_version: str = VOICE_CONTRACT_VERSION
    session_id: str = Field(min_length=1, max_length=128, pattern=_ID)
    generation: int = Field(ge=1)
    started_at: datetime
    expires_at: datetime
    mode: CommandMode = CommandMode.COMMAND
    project_id: str | None = Field(default=None, max_length=128)
    active: bool = True

    @model_validator(mode="after")
    def _check_bounds(self) -> ListeningSession:
        if self.expires_at <= self.started_at:
            raise ValueError("listening session expiry must be after start")
        return self


# ---------------------------------------------------------------------------
# Wake events and audio metadata (Work Packages A2, B3, B4)
# ---------------------------------------------------------------------------


class WakeEvent(StrictContract):
    """A wake-word (or push-to-talk) activation.  Never authentication."""

    schema_version: str = VOICE_CONTRACT_VERSION
    event_id: str = Field(min_length=1, max_length=128, pattern=_ID)
    session_id: str = Field(min_length=1, max_length=128, pattern=_ID)
    phrase: str = Field(min_length=1, max_length=64)
    detected_at: datetime
    score: float = Field(ge=0.0, le=1.0)
    sensitivity: float = Field(ge=0.0, le=1.0)
    source: Literal["wake_word", "push_to_talk", "follow_up", "typed"] = "wake_word"
    suppressed_as_self_trigger: bool = False


class AudioSegmentMeta(StrictContract):
    """Metadata for one captured utterance segment.  Raw PCM is referenced
    by id in memory only; it is never persisted (raw audio persistence is
    disabled by default, Work Package E)."""

    schema_version: str = VOICE_CONTRACT_VERSION
    segment_id: str = Field(min_length=1, max_length=128, pattern=_ID)
    session_id: str = Field(min_length=1, max_length=128, pattern=_ID)
    generation: int = Field(ge=1)
    started_at: datetime
    ended_at: datetime
    sample_rate_hz: int = Field(ge=8_000, le=48_000)
    channels: int = Field(ge=1, le=2)
    frame_count: int = Field(ge=1, le=100_000)
    pcm_bytes: int = Field(ge=1, le=16_000_000)
    pcm_sha256: str = Field(pattern=_HEX_SHA256)

    @model_validator(mode="after")
    def _check_times(self) -> AudioSegmentMeta:
        if self.ended_at <= self.started_at:
            raise ValueError("audio segment end must be after start")
        return self


# ---------------------------------------------------------------------------
# Transcription (Work Packages A2, B5)
# ---------------------------------------------------------------------------


class ConfidenceReport(StrictContract):
    """Confidence as reported by the recognition runtime.

    ``value`` is ``None`` whenever the runtime does not expose a calibrated
    confidence signal.  The system must never fabricate one.
    """

    schema_version: str = VOICE_CONTRACT_VERSION
    value: float | None = Field(default=None, ge=0.0, le=1.0)
    source: Literal["runtime", "none"] = "none"
    #: Raw decoder metrics with their ACTUAL meanings (WP6): avg_logprob is
    #: an average log probability, no_speech_prob a per-segment probability,
    #: compression_ratio a repetition anomaly indicator.  They are preserved
    #: unmapped and are NEVER presented as calibrated confidence.
    decoder_metrics: dict[str, float] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _check_metrics(self) -> ConfidenceReport:
        allowed = {"avg_logprob", "no_speech_prob", "compression_ratio"}
        for key, item in self.decoder_metrics.items():
            if key not in allowed:
                raise ValueError("decoder metric is not recognised")
            if isinstance(item, bool) or not isinstance(item, int | float):
                raise ValueError("decoder metric must be numeric")
        if (
            "avg_logprob" in self.decoder_metrics
            and not -30.0 <= self.decoder_metrics["avg_logprob"] <= 1.0
        ):
            raise ValueError("avg_logprob is out of its decoder range")
        if (
            "no_speech_prob" in self.decoder_metrics
            and not 0.0 <= self.decoder_metrics["no_speech_prob"] <= 1.0
        ):
            raise ValueError("no_speech_prob is out of range")
        return self

    @model_validator(mode="after")
    def _check_source(self) -> ConfidenceReport:
        if self.value is not None and self.source != "runtime":
            raise ValueError("a numeric confidence must come from the runtime")
        if self.value is None and self.source == "runtime":
            raise ValueError("runtime confidence source requires a value")
        return self


class AmbiguityReport(StrictContract):
    schema_version: str = VOICE_CONTRACT_VERSION
    is_ambiguous: bool = False
    candidates: tuple[str, ...] = Field(default=(), max_length=8)
    clarification_prompt: str | None = Field(default=None, max_length=512)

    @model_validator(mode="after")
    def _check_shape(self) -> AmbiguityReport:
        if self.is_ambiguous and not self.clarification_prompt:
            raise ValueError("ambiguous results must carry a clarification prompt")
        if not self.is_ambiguous and self.candidates:
            raise ValueError("candidate list only applies to ambiguous results")
        return self


class TranscriptionResult(StrictContract):
    """One recognition result.  A transcript is untrusted input with
    evidence of its origin, never an authorization token."""

    schema_version: str = VOICE_CONTRACT_VERSION
    result_id: str = Field(min_length=1, max_length=128, pattern=_ID)
    segment_id: str = Field(min_length=1, max_length=128, pattern=_ID)
    session_id: str = Field(min_length=1, max_length=128, pattern=_ID)
    generation: int = Field(ge=1)
    text: str = Field(max_length=8_000)
    language: str = Field(default="en", min_length=2, max_length=16)
    language_detected: bool = False
    mode: CommandMode = CommandMode.COMMAND
    is_final: bool = True
    confidence: ConfidenceReport = Field(default_factory=ConfidenceReport)
    ambiguity: AmbiguityReport = Field(default_factory=AmbiguityReport)
    created_at: datetime
    refused: bool = False
    refusal_reason: VoiceFailureCode | None = None

    @model_validator(mode="after")
    def _check_refusal(self) -> TranscriptionResult:
        if self.refused and self.refusal_reason is None:
            raise ValueError("refused transcripts must state a refusal reason")
        if self.refused and self.text:
            raise ValueError("refused transcripts must not carry usable text")
        return self


# ---------------------------------------------------------------------------
# Voice intents (Work Packages A2, C1, C3)
# ---------------------------------------------------------------------------


class VoiceIntentKind(StrEnum):
    """Bounded intent vocabulary routed into the ordinary planning boundary."""

    OPEN_REGISTERED_FOLDER = "OPEN_REGISTERED_FOLDER"
    CODE_INSPECTION = "CODE_INSPECTION"
    INTERRUPT_SPEECH = "INTERRUPT_SPEECH"
    PAUSE_TASK = "PAUSE_TASK"
    STOP_TASK = "STOP_TASK"
    RESUME_TASK = "RESUME_TASK"
    NOTIFICATION_SUPPRESS = "NOTIFICATION_SUPPRESS"
    DND_ENABLE = "DND_ENABLE"
    DND_DISABLE = "DND_DISABLE"
    HELP = "HELP"
    STATUS = "STATUS"
    # Non-effectful ordinary conversation: presented from the verified local
    # model only; it can never carry or acquire execution authority.
    CONVERSATIONAL_QUERY = "CONVERSATIONAL_QUERY"
    DICTATION_TEXT = "DICTATION_TEXT"
    CLARIFICATION_ANSWER = "CLARIFICATION_ANSWER"
    UNKNOWN = "UNKNOWN"


class VoiceIntent(StrictContract):
    """A parsed, validated voice intent.

    ``authorization_weight`` is permanently ``none``: recognition is not
    identity verification and a spoken confirmation can never authorize a
    T2/T3 effect (Work Package C3).
    """

    schema_version: str = VOICE_CONTRACT_VERSION
    intent_id: str = Field(min_length=1, max_length=128, pattern=_ID)
    session_id: str = Field(min_length=1, max_length=128, pattern=_ID)
    source_result_id: str = Field(min_length=1, max_length=128, pattern=_ID)
    kind: VoiceIntentKind
    utterance: str = Field(max_length=8_000)
    parameters: dict[str, str] = Field(default_factory=dict)
    created_at: datetime
    expires_at: datetime
    confidence: ConfidenceReport = Field(default_factory=ConfidenceReport)
    ambiguity: AmbiguityReport = Field(default_factory=AmbiguityReport)
    authorization_weight: Literal["none"] = "none"

    @model_validator(mode="after")
    def _check_expiry(self) -> VoiceIntent:
        if self.expires_at <= self.created_at:
            raise ValueError("intent expiry must be after creation")
        if len(self.parameters) > 16:
            raise ValueError("intent parameter count exceeds its bound")
        return self


# ---------------------------------------------------------------------------
# Synthesis and playback (Work Packages A2, D1, D2)
# ---------------------------------------------------------------------------


class SynthesisRequest(StrictContract):
    schema_version: str = VOICE_CONTRACT_VERSION
    request_id: str = Field(min_length=1, max_length=128, pattern=_ID)
    session_id: str = Field(min_length=1, max_length=128, pattern=_ID)
    generation: int = Field(ge=1)
    text: str = Field(min_length=1, max_length=32_000)
    voice_id: str = Field(default="default", min_length=1, max_length=64, pattern=_ID)
    priority: Literal["low", "normal", "high"] = "normal"
    created_at: datetime


class SpeechChunkState(StrEnum):
    QUEUED = "QUEUED"
    PLAYING = "PLAYING"
    PLAYED = "PLAYED"
    STOPPED = "STOPPED"
    STALE = "STALE"
    FAILED = "FAILED"


class SpeechChunk(StrictContract):
    """One cancellable unit of synthesized speech."""

    schema_version: str = VOICE_CONTRACT_VERSION
    chunk_id: str = Field(min_length=1, max_length=128, pattern=_ID)
    request_id: str = Field(min_length=1, max_length=128, pattern=_ID)
    session_id: str = Field(min_length=1, max_length=128, pattern=_ID)
    generation: int = Field(ge=1)
    sequence: int = Field(ge=0, le=10_000)
    text: str = Field(max_length=4_000)
    state: SpeechChunkState = SpeechChunkState.QUEUED
    created_at: datetime
    duration_ms: int = Field(ge=0, le=600_000)


class SpeechPlaybackState(StrEnum):
    IDLE = "IDLE"
    PLAYING = "PLAYING"
    STOPPED = "STOPPED"
    DEVICE_FAILED = "DEVICE_FAILED"
    REVOKED = "REVOKED"


class PlaybackStatus(StrictContract):
    schema_version: str = VOICE_CONTRACT_VERSION
    state: SpeechPlaybackState = SpeechPlaybackState.IDLE
    active_chunk_id: str | None = Field(default=None, max_length=128)
    queued_chunks: int = Field(ge=0, le=1_024)
    updated_at: datetime


# ---------------------------------------------------------------------------
# Cancellation (Work Packages A2, D3, D4)
# ---------------------------------------------------------------------------


class CancellationScope(StrEnum):
    SPEECH = "SPEECH"
    LISTENING = "LISTENING"
    VOICE_SESSION = "VOICE_SESSION"
    TASK = "TASK"


class CancellationOutcome(StrEnum):
    """Explicit cancellation vocabulary (Master spec: interrupt, pause and
    cancellation).  Speech cancellation is kept strictly separate from task
    cancellation."""

    CANCELLATION_REQUESTED = "CANCELLATION_REQUESTED"
    CANCELLATION_ACKNOWLEDGED = "CANCELLATION_ACKNOWLEDGED"
    TASK_SAFELY_PAUSED = "TASK_SAFELY_PAUSED"
    TASK_CANCELLED = "TASK_CANCELLED"
    PARTIAL_COMPLETION = "PARTIAL_COMPLETION"
    RECOVERY_REQUIRED = "RECOVERY_REQUIRED"
    UNVERIFIED_OUTCOME = "UNVERIFIED_OUTCOME"


class CancellationAck(StrictContract):
    schema_version: str = VOICE_CONTRACT_VERSION
    ack_id: str = Field(min_length=1, max_length=128, pattern=_ID)
    scope: CancellationScope
    outcome: CancellationOutcome
    requested_at: datetime
    acknowledged_at: datetime | None = None
    task_id: str | None = Field(default=None, max_length=128)
    detail: str | None = Field(default=None, max_length=512)

    @model_validator(mode="after")
    def _check_ack(self) -> CancellationAck:
        if (
            self.outcome is not CancellationOutcome.CANCELLATION_REQUESTED
            and self.acknowledged_at is None
        ):
            raise ValueError("settled cancellation outcomes must be acknowledged")
        return self


# ---------------------------------------------------------------------------
# Follow-up conversation (Work Package E)
# ---------------------------------------------------------------------------


class FollowUpSession(StrictContract):
    """A bounded post-response follow-up window."""

    schema_version: str = VOICE_CONTRACT_VERSION
    follow_up_id: str = Field(min_length=1, max_length=128, pattern=_ID)
    session_id: str = Field(min_length=1, max_length=128, pattern=_ID)
    started_at: datetime
    expires_at: datetime
    extension_count: int = Field(default=0, ge=0, le=10)
    open: bool = True

    @model_validator(mode="after")
    def _check_window(self) -> FollowUpSession:
        if self.expires_at <= self.started_at:
            raise ValueError("follow-up expiry must be after start")
        return self


class ReferenceScope(StrEnum):
    ACTIVE_PROJECT = "ACTIVE_PROJECT"
    LAST_TASK = "LAST_TASK"
    SELECTED_RESOURCE = "SELECTED_RESOURCE"
    RECENT_CONVERSATION = "RECENT_CONVERSATION"


class ConversationalReference(StrictContract):
    """Short-lived conversational reference with source, scope and expiry."""

    schema_version: str = VOICE_CONTRACT_VERSION
    ref_id: str = Field(min_length=1, max_length=128, pattern=_ID)
    scope: ReferenceScope
    source: str = Field(min_length=1, max_length=256)
    value: str = Field(min_length=1, max_length=512)
    created_at: datetime
    expires_at: datetime
    invalidated: bool = False
    invalidation_reason: str | None = Field(default=None, max_length=256)

    @model_validator(mode="after")
    def _check_ref(self) -> ConversationalReference:
        if self.expires_at <= self.created_at:
            raise ValueError("reference expiry must be after creation")
        return self


# ---------------------------------------------------------------------------
# Privacy events (Work Packages A2, B1, E)
# ---------------------------------------------------------------------------


class PrivacyEventKind(StrEnum):
    MICROPHONE_CONSENT_GRANTED = "MICROPHONE_CONSENT_GRANTED"
    MICROPHONE_DISABLED = "MICROPHONE_DISABLED"
    CONSENT_REVOKED = "CONSENT_REVOKED"
    RAW_AUDIO_PERSISTENCE_DISABLED = "RAW_AUDIO_PERSISTENCE_DISABLED"
    QUIET_MODE_ENABLED = "QUIET_MODE_ENABLED"
    SESSION_TERMINATED = "SESSION_TERMINATED"
    FOLLOW_UP_CLOSED = "FOLLOW_UP_CLOSED"
    PLAYBACK_REVOKED = "PLAYBACK_REVOKED"


class PrivacyEvent(StrictContract):
    schema_version: str = VOICE_CONTRACT_VERSION
    event_id: str = Field(min_length=1, max_length=128, pattern=_ID)
    kind: PrivacyEventKind
    occurred_at: datetime
    session_id: str | None = Field(default=None, max_length=128)
    detail: str | None = Field(default=None, max_length=512)


# ---------------------------------------------------------------------------
# Runtime health (Work Packages A2, H)
# ---------------------------------------------------------------------------


class RuntimeComponentState(StrEnum):
    AVAILABLE = "AVAILABLE"
    UNAVAILABLE = "UNAVAILABLE"
    DEGRADED = "DEGRADED"
    STOPPED = "STOPPED"
    FAULTED = "FAULTED"


class RuntimeHealth(StrictContract):
    """Truthful per-component runtime health.  Dependencies that are not
    provisioned report UNAVAILABLE with a machine reason; the system never
    fabricates readiness and never auto-downloads anything."""

    schema_version: str = VOICE_CONTRACT_VERSION
    component: str = Field(min_length=1, max_length=64, pattern=_ID)
    state: RuntimeComponentState = RuntimeComponentState.UNAVAILABLE
    reason: VoiceFailureCode | None = None
    detail: str | None = Field(default=None, max_length=512)
    checked_at: datetime
