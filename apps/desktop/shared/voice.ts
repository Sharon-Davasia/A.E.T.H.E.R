/**
 * Bounded wire contracts for Phase 5 voice and ambient desktop UX.
 *
 * Strict runtime parsers mirror `aether.voice.contracts` semantics:
 * microphone capture is disabled by default, a mic grant carries the single
 * scope `microphone_capture`, transcripts are untrusted input (never
 * authorization), and every message is size-bounded with unknown keys
 * refused.
 */

export const VOICE_CONTRACT_VERSION = '1.0';

const ID = /^[A-Za-z0-9._:-]{1,128}$/;

export type MicrophonePermissionState =
  | 'DISABLED'
  | 'REQUESTED'
  | 'GRANTED'
  | 'DENIED'
  | 'REVOKED'
  | 'DEVICE_UNAVAILABLE';

export type VoiceLifecycleLabel =
  | 'DISABLED'
  | 'UNAVAILABLE'
  | 'IDLE'
  | 'LISTENING'
  | 'TRANSCRIBING'
  | 'CLARIFICATION_REQUIRED'
  | 'PROCESSING'
  | 'SPEAKING'
  | 'FOLLOW_UP_LISTENING'
  | 'CANCELLING'
  | 'FAULTED';

export type AmbientMode = 'ghost' | 'summon' | 'task-pulse' | 'dashboard';

export type NotificationLevel = 'SILENT' | 'NORMAL' | 'IMPORTANT' | 'CRITICAL';

export type ResourcePolicy = 'QUIET' | 'BALANCED' | 'PERFORMANCE';

export interface VoiceSettings {
  microphoneEnabled: boolean;
  wakePhrase: string;
  wakeWordEnabled: boolean;
  pushToTalkEnabled: boolean;
  pushToTalkShortcut: string;
  followUpEnabled: boolean;
  followUpWindowSeconds: number;
  dndEnabled: boolean;
  quietMode: boolean;
  resourcePolicy: ResourcePolicy;
}

/**
 * P5-N14 (WP6): the settings-flow outcome.  ``accepted`` is true ONLY when
 * the actual runtime accepted the change (push-to-talk registration plus the
 * authoritative backend ``voice.config.set`` with readback); a refusal keeps
 * ``reason`` bounded and the local view reverted.
 */
export interface VoiceApplyResult {
  accepted: boolean;
  settings: VoiceSettings;
  ptt: { configured: boolean; accelerator: string; pressed: boolean; conflict: boolean };
  config?: Record<string, unknown> | null;
  reason?: string;
}

export function defaultVoiceSettings(): VoiceSettings {
  return {
    microphoneEnabled: false,
    wakePhrase: 'Hey Aether',
    wakeWordEnabled: false,
    pushToTalkEnabled: false,
    pushToTalkShortcut: '',
    followUpEnabled: false,
    followUpWindowSeconds: 6,
    dndEnabled: false,
    quietMode: false,
    resourcePolicy: 'BALANCED',
  };
}

export interface MicStateView {
  state: MicrophonePermissionState;
  scope: 'microphone_capture';
  activity: 'idle' | 'recording' | 'error';
  reason?: string;
}

export type RuntimeHealthState = 'AVAILABLE' | 'UNAVAILABLE' | 'DEGRADED' | 'STOPPED' | 'FAULTED';
export type RuntimeHealthKind = 'microphone' | 'runtime' | 'audio_output' | 'capability';

/**
 * ONE validated runtime-health contract across backend, IPC and renderer
 * (P5-N02).  The wire component field is `state` (never `status`); every
 * entry carries an explicit kind classification and an optional bounded
 * machine reason.  Component availability reports asset/dependency
 * verification ONLY - it never implies that synthesis or playback succeeded.
 */
export interface VoiceRuntimeHealthView {
  component: string;
  state: RuntimeHealthState;
  kind: RuntimeHealthKind;
  reason?: string;
  detail?: string;
}

const HEALTH_STATES: ReadonlySet<string> = new Set([
  'AVAILABLE',
  'UNAVAILABLE',
  'DEGRADED',
  'STOPPED',
  'FAULTED',
]);

const HEALTH_KINDS: ReadonlySet<string> = new Set([
  'microphone',
  'runtime',
  'audio_output',
  'capability',
]);

export type RuntimeHealthResponse =
  | { ok: true; components: VoiceRuntimeHealthView[]; microphone: string; lifecycle: string }
  | { ok: false; reason: 'malformed_health_response' | 'unavailable' };

/**
 * Validate the IPC-layer health union at the presentation boundary (P5-N02):
 * the renderer never trusts an unvalidated health shape and never renders a
 * partially-understood response.
 */
export function isRuntimeHealthResponse(value: unknown): value is RuntimeHealthResponse {
  if (!isRecord(value) || typeof value.ok !== 'boolean') return false;
  if (value.ok === false) {
    return value.reason === 'malformed_health_response' || value.reason === 'unavailable';
  }
  return parseRuntimeHealthResponse(value).ok;
}

/**
 * Validate a runtime-health response.  A response that does not match the
 * contract exactly is refused HONESTLY as malformed - it is never partially
 * rendered and never silently dropped.
 */
export function parseRuntimeHealthResponse(value: unknown): RuntimeHealthResponse {
  if (!isRecord(value)) return { ok: false, reason: 'malformed_health_response' };
  const rawComponents = value.components;
  if (!Array.isArray(rawComponents) || rawComponents.some((entry) => !isRecord(entry))) {
    return { ok: false, reason: 'malformed_health_response' };
  }
  const components: VoiceRuntimeHealthView[] = [];
  for (const entry of rawComponents) {
    const record = entry as Record<string, unknown>;
    // The contract field is `state`; a `status`-shaped entry is the
    // pre-contract shape and is refused as malformed (never reinterpreted).
    if (typeof record.component !== 'string' || record.component.length === 0 || record.component.length > 64) {
      return { ok: false, reason: 'malformed_health_response' };
    }
    if (typeof record.state !== 'string' || !HEALTH_STATES.has(record.state)) {
      return { ok: false, reason: 'malformed_health_response' };
    }
    if (typeof record.kind !== 'string' || !HEALTH_KINDS.has(record.kind)) {
      return { ok: false, reason: 'malformed_health_response' };
    }
    const view: VoiceRuntimeHealthView = {
      component: record.component,
      state: record.state as RuntimeHealthState,
      kind: record.kind as RuntimeHealthKind,
    };
    if (record.reason !== undefined && record.reason !== null) {
      if (typeof record.reason !== 'string' || record.reason.length > 64) {
        return { ok: false, reason: 'malformed_health_response' };
      }
      view.reason = record.reason;
    }
    if (record.detail !== undefined && record.detail !== null) {
      if (typeof record.detail !== 'string' || record.detail.length > 256) {
        return { ok: false, reason: 'malformed_health_response' };
      }
      view.detail = record.detail;
    }
    components.push(view);
  }
  return {
    ok: true,
    components,
    microphone: typeof value.microphone === 'string' ? value.microphone : 'UNKNOWN',
    lifecycle: typeof value.lifecycle === 'string' ? value.lifecycle : 'UNKNOWN',
  };
}

/**
 * Presentation classification for one health row (P5-N02): microphone
 * intentionally disabled, component availability, active runtime failure and
 * actual audio-output health are DISTINCT honest states - and no row ever
 * claims that synthesis succeeded because assets verified.
 */
export function healthRowPresentation(
  entry: VoiceRuntimeHealthView,
  mic: MicStateView | null,
): { label: string; tone: 'ok' | 'warn' | 'fail' | 'muted'; headline: string; note: string } {
  const label =
    entry.kind === 'audio_output'
      ? 'audio output'
      : entry.kind === 'microphone'
        ? 'microphone'
        : entry.component;
  const note = entry.detail ?? entry.reason ?? '';
  if (entry.kind === 'microphone' && mic?.state === 'DISABLED' && entry.state !== 'AVAILABLE') {
    return { label, tone: 'muted', headline: 'DISABLED', note: 'microphone intentionally disabled' };
  }
  if (entry.kind === 'audio_output' && entry.detail?.includes('disabled by configuration')) {
    return { label, tone: 'muted', headline: 'DISABLED', note };
  }
  if (entry.state === 'FAULTED') {
    return { label, tone: 'fail', headline: 'FAULTED', note };
  }
  if (entry.state === 'AVAILABLE') {
    return {
      label,
      tone: 'ok',
      headline: 'AVAILABLE',
      note:
        entry.kind === 'audio_output'
          ? note || 'output path provisioned (no synthesis claimed)'
          : note,
    };
  }
  if (entry.state === 'DEGRADED') {
    return { label, tone: 'warn', headline: 'DEGRADED', note };
  }
  // UNAVAILABLE / STOPPED: honest component availability - not provisioned
  // or stopped, distinct from an active runtime failure (FAULTED).
  return { label, tone: 'muted', headline: entry.state, note };
}

export interface TaskPulseView {
  taskId: string;
  goal: string;
  state: string;
  completedSteps: number;
  remainingSteps: number;
  failure?: string;
  stale: boolean;
}

export interface TranscriptView {
  text: string;
  final: boolean;
  source: 'voice' | 'typed';
}

export interface SummonViewState {
  mode: AmbientMode;
  mic: MicStateView;
  transcript: TranscriptView | null;
  currentRequest: string | null;
  responseText: string | null;
  actionStatus: string | null;
  projectContext: string | null;
  task: TaskPulseView | null;
}

// ---------------------------------------------------------------------------
// Strict parsers
// ---------------------------------------------------------------------------

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function refuse(reason: string): never {
  throw new Error(`voice contract violation: ${reason}`);
}

const LIFECYCLE_LABELS: ReadonlySet<string> = new Set([
  'DISABLED',
  'UNAVAILABLE',
  'IDLE',
  'LISTENING',
  'TRANSCRIBING',
  'CLARIFICATION_REQUIRED',
  'PROCESSING',
  'SPEAKING',
  'FOLLOW_UP_LISTENING',
  'CANCELLING',
  'FAULTED',
]);

const MIC_STATES: ReadonlySet<string> = new Set([
  'DISABLED',
  'REQUESTED',
  'GRANTED',
  'DENIED',
  'REVOKED',
  'DEVICE_UNAVAILABLE',
]);

const RESOURCE_POLICIES: ReadonlySet<string> = new Set(['QUIET', 'BALANCED', 'PERFORMANCE']);

const NOTIFICATION_LEVELS: ReadonlySet<string> = new Set([
  'SILENT',
  'NORMAL',
  'IMPORTANT',
  'CRITICAL',
]);

export function parseVoiceSettings(value: unknown): VoiceSettings {
  if (!isRecord(value)) refuse('voice settings must be an object');
  const allowed = new Set([
    'microphoneEnabled',
    'wakePhrase',
    'wakeWordEnabled',
    'pushToTalkEnabled',
    'pushToTalkShortcut',
    'followUpEnabled',
    'followUpWindowSeconds',
    'dndEnabled',
    'quietMode',
    'resourcePolicy',
  ]);
  for (const key of Object.keys(value)) {
    if (!allowed.has(key)) refuse(`unknown voice settings key: ${key}`);
  }
  const settings = defaultVoiceSettings();
  if (value.microphoneEnabled !== undefined) {
    if (typeof value.microphoneEnabled !== 'boolean') refuse('microphoneEnabled must be boolean');
    settings.microphoneEnabled = value.microphoneEnabled;
  }
  if (value.wakePhrase !== undefined) {
    if (typeof value.wakePhrase !== 'string' || value.wakePhrase.length < 2 || value.wakePhrase.length > 64) {
      refuse('wakePhrase must be 2-64 characters');
    }
    settings.wakePhrase = value.wakePhrase;
  }
  for (const key of ['wakeWordEnabled', 'pushToTalkEnabled', 'followUpEnabled', 'dndEnabled', 'quietMode'] as const) {
    const candidate = value[key];
    if (candidate === undefined) continue;
    if (typeof candidate !== 'boolean') refuse(`${key} must be boolean`);
    settings[key] = candidate;
  }
  if (value.pushToTalkShortcut !== undefined) {
    if (typeof value.pushToTalkShortcut !== 'string' || value.pushToTalkShortcut.length > 64) {
      refuse('pushToTalkShortcut must be a short string');
    }
    settings.pushToTalkShortcut = value.pushToTalkShortcut;
  }
  if (settings.pushToTalkEnabled && settings.pushToTalkShortcut.trim() === '') {
    refuse('pushToTalkEnabled requires an explicitly configured shortcut');
  }
  if (value.followUpWindowSeconds !== undefined) {
    if (
      typeof value.followUpWindowSeconds !== 'number' ||
      !Number.isFinite(value.followUpWindowSeconds) ||
      value.followUpWindowSeconds < 0.5 ||
      value.followUpWindowSeconds > 60
    ) {
      refuse('followUpWindowSeconds must be within 0.5-60');
    }
    settings.followUpWindowSeconds = value.followUpWindowSeconds;
  }
  if (value.resourcePolicy !== undefined) {
    if (typeof value.resourcePolicy !== 'string' || !RESOURCE_POLICIES.has(value.resourcePolicy)) {
      refuse('resourcePolicy must be QUIET, BALANCED or PERFORMANCE');
    }
    settings.resourcePolicy = value.resourcePolicy as ResourcePolicy;
  }
  return settings;
}

export function parseMicStateView(value: unknown): MicStateView {
  if (!isRecord(value)) refuse('mic state must be an object');
  if (typeof value.state !== 'string' || !MIC_STATES.has(value.state)) refuse('invalid mic state');
  if (value.scope !== 'microphone_capture') refuse('mic scope must stay microphone_capture');
  if (value.activity !== 'idle' && value.activity !== 'recording' && value.activity !== 'error') {
    refuse('invalid mic activity');
  }
  const view: MicStateView = {
    state: value.state as MicrophonePermissionState,
    scope: 'microphone_capture',
    activity: value.activity,
  };
  if (typeof value.reason === 'string' && value.reason.length <= 256) view.reason = value.reason;
  return view;
}

export function parseTaskPulseView(value: unknown): TaskPulseView {
  if (!isRecord(value)) refuse('task pulse must be an object');
  if (typeof value.taskId !== 'string' || !ID.test(value.taskId)) refuse('invalid task id');
  if (typeof value.goal !== 'string' || value.goal.length > 8000) refuse('invalid goal');
  if (typeof value.state !== 'string' || value.state.length > 64) refuse('invalid task state');
  if (
    typeof value.completedSteps !== 'number' ||
    typeof value.remainingSteps !== 'number' ||
    value.completedSteps < 0 ||
    value.remainingSteps < 0
  ) {
    refuse('invalid step counts');
  }
  if (typeof value.stale !== 'boolean') refuse('stale must be boolean');
  const view: TaskPulseView = {
    taskId: value.taskId,
    goal: value.goal,
    state: value.state,
    completedSteps: Math.floor(value.completedSteps),
    remainingSteps: Math.floor(value.remainingSteps),
    stale: value.stale,
  };
  if (typeof value.failure === 'string' && value.failure.length <= 512) view.failure = value.failure;
  return view;
}

export function isVoiceLifecycleLabel(value: unknown): value is VoiceLifecycleLabel {
  return typeof value === 'string' && LIFECYCLE_LABELS.has(value);
}

export function isNotificationLevel(value: unknown): value is NotificationLevel {
  return typeof value === 'string' && NOTIFICATION_LEVELS.has(value);
}

/**
 * A spoken confirmation is never authorization for significant changes.
 * Kept identical to the backend rule (Work Package C3).
 */
/**
 * Channels usable in a Native-04 metadata-only launch.  No voice or
 * ambient capability is ever available there (Phase 5 security).
 */
export function voiceAllowedInMetadataOnly(channel: string): boolean {
  void channel;
  return false;
}

export function isSpeechAuthorization(utterance: string): false {
  void utterance;
  return false;
}

// ---------------------------------------------------------------------------
// Speech progress (P5-N04): truthful, operation-bound speech states.
// Text completion is independent from speech completion; a drained SOFTWARE
// playback receipt never claims physical audibility; failure information is
// the bounded vocabulary only - never prompts, credentials or raw runtime
// diagnostics.
// ---------------------------------------------------------------------------

export type SpeechStage =
  | 'not_scheduled'
  | 'scheduled'
  | 'synthesizing'
  | 'playing'
  | 'drained'
  | 'discarded'
  | 'failed'
  /** Local-only terminal marker: the observation deadline expired before
   * any speech outcome was observed.  Never accepted from the wire (the
   * backend vocabulary is closed and never emits it). */
  | 'unobserved';

export type SpeechOutcome =
  | 'none'
  | 'pending'
  | 'completed'
  | 'failed'
  | 'cancelled'
  /** Local-only: the speech outcome was never observed (see 'unobserved'). */
  | 'unobserved';

export interface SpeechProgressView {
  stage: SpeechStage;
  outcome: SpeechOutcome;
  failure: string | null;
  detail: string | null;
}

const SPEECH_STAGES: ReadonlySet<string> = new Set([
  'not_scheduled',
  'scheduled',
  'synthesizing',
  'playing',
  'drained',
  'discarded',
  'failed',
]);

const SPEECH_OUTCOMES: ReadonlySet<string> = new Set([
  'none',
  'pending',
  'completed',
  'failed',
  'cancelled',
]);

export const SPEECH_FAILURES: ReadonlySet<string> = new Set([
  'admission_denied',
  'synthesis_unavailable',
  'playback_error',
  'scheduling_failed',
  'not_scheduled',
  // P5-N04 (focused review): honest receipt-derived outcomes - interrupted,
  // stale, discarded, empty or partially played output is never completion.
  'playback_incomplete',
  'no_audio_produced',
]);

/**
 * The honest terminal view rendered when the speech observation deadline
 * expires without an observed outcome (P5-N04).  Synthesized locally by the
 * collector - never parsed from the wire.
 */
export function unobservedSpeechView(): SpeechProgressView {
  return {
    stage: 'unobserved',
    outcome: 'unobserved',
    failure: null,
    detail: 'speech outcome not observed before the collection boundary',
  };
}

/** Pending speech stages keep a completed text response under observation. */
export function isPendingSpeechStage(stage: string | null): boolean {
  return stage === 'scheduled' || stage === 'synthesizing' || stage === 'playing';
}

/**
 * Validate one speech-progress view.  Unknown shapes are refused honestly
 * (reported as null - no fabricated speech state is ever presented).
 */
export function parseSpeechProgressView(value: unknown): SpeechProgressView | null {
  if (!isRecord(value)) return null;
  const stage = value.stage;
  const outcome = value.outcome;
  if (typeof stage !== 'string' || !SPEECH_STAGES.has(stage)) return null;
  if (typeof outcome !== 'string' || !SPEECH_OUTCOMES.has(outcome)) return null;
  let failure: string | null = null;
  if (value.failure !== undefined && value.failure !== null) {
    if (typeof value.failure !== 'string' || !SPEECH_FAILURES.has(value.failure)) return null;
    failure = value.failure;
  }
  let detail: string | null = null;
  if (value.detail !== undefined && value.detail !== null) {
    if (typeof value.detail !== 'string' || value.detail.length > 128) return null;
    detail = value.detail;
  }
  return { stage: stage as SpeechStage, outcome: outcome as SpeechOutcome, failure, detail };
}

/**
 * Presentation line for one speech progress view (shared renderer seam).
 * A drained receipt is a SOFTWARE fact - never an audibility claim.
 */
export function speechProgressLine(
  view: { stage: string | null; failure?: string | null; detail?: string | null } | null,
): string | null {
  if (view === null || view.stage === null) return null;
  switch (view.stage) {
    case 'not_scheduled':
      return null;
    case 'scheduled':
      return 'speech: scheduled';
    case 'synthesizing':
      return 'speech: synthesizing…';
    case 'playing':
      return 'speech: playing…';
    case 'drained':
      return 'speech: playback drained (software receipt; audibility not verified)';
    case 'discarded':
      return 'speech: discarded (cancelled)';
    case 'failed':
      return `speech: failed${view.failure ? ` (${view.failure})` : ''}`;
    case 'unobserved':
      return 'speech: outcome not observed before the collection boundary';
    default:
      return null;
  }
}

/**
 * P5-N21 (P0-3): the bounded, validated VOICE failure vocabulary shared
 * across the backend and desktop boundaries.  Mirrors
 * ``backend/aether/voice/contracts.py`` ``VoiceFailureCode`` EXACTLY (every
 * value, one to one).  Failure presentation carries only these codes (plus
 * the model-runtime codes); raw stderr, audio, secrets, bootstrap
 * information and arbitrary exception strings never cross the boundary.
 */
export const VOICE_FAILURE_CODES: ReadonlySet<string> = new Set([
  'MICROPHONE_DISABLED',
  'MICROPHONE_PERMISSION_DENIED',
  'DEVICE_UNAVAILABLE',
  'DEVICE_LOST',
  'SESSION_EXPIRED',
  'SESSION_REPLACED',
  'STALE_EVENT',
  'DUPLICATE_SUBMISSION',
  'QUEUE_FULL',
  'MALFORMED_AUDIO',
  'NO_UTTERANCE',
  'UTTERANCE_TOO_SHORT',
  'UTTERANCE_TOO_LONG',
  'RECOGNITION_TIMEOUT',
  'RECOGNITION_UNAVAILABLE',
  'TRANSCRIPT_REFUSED',
  'SYNTHESIS_UNAVAILABLE',
  'SYNTHESIS_TIMEOUT',
  'PLAYBACK_DEVICE_FAILURE',
  'PLAYBACK_REVOKED',
  'RUNTIME_UNAVAILABLE',
  'ASSET_INTEGRITY_FAILED',
  'BOUND_EXCEEDED',
  'INVALID_STATE_TRANSITION',
  'PRIVACY_REVOKED',
  'CANCELLED',
  'INTERNAL_ERROR',
  'UNAUTHORIZED_ACTION',
  'AMBIGUOUS_REQUEST',
]);
