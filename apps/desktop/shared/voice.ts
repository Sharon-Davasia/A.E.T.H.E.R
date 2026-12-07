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

export function defaultVoiceSettings(): VoiceSettings {
  return {
    microphoneEnabled: false,
    wakePhrase: 'Hey Aether',
    wakeWordEnabled: false,
    pushToTalkEnabled: false,
    pushToTalkShortcut: '',
    followUpEnabled: true,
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

export interface VoiceRuntimeHealthView {
  component: string;
  state: 'AVAILABLE' | 'UNAVAILABLE' | 'DEGRADED' | 'STOPPED' | 'FAULTED';
  detail?: string;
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
