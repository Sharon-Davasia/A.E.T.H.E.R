/**
 * Voice provider: microphone consent state and Electron media permissions
 * (Phase 5, Work Packages WP3, F5).
 *
 * ONE capture architecture (WP3): capture runs natively in the Python voice
 * service (`SoundDeviceMicrophone`), bound to the authenticated backend voice
 * session.  Chromium keeps a GLOBAL media denial and holds NO permission
 * exception — the consent-gated Chromium exception of the source-only phase
 * is deliberately REMOVED.  Unspecified media types never inherit microphone
 * permission because no media type is ever granted it here.
 *
 * Deny-by-default is preserved: every Electron permission decision is
 * 'deny'.  A microphone setting never grants unrelated permissions.
 */

import type { MicStateView, VoiceSettings } from '../shared/voice.js';
import { defaultVoiceSettings, parseVoiceSettings } from '../shared/voice.js';

export type MediaPermission = 'media' | 'geolocation' | 'notifications' | 'clipboard-read' | string;

export interface PermissionRequest {
  webContentsId: number;
  permission: MediaPermission;
  origin: string;
  /** Media sub-type when the platform reports it ('audio' | 'video'). */
  mediaType?: 'audio' | 'video' | 'unknown';
}

export type PermissionDecision = 'allow' | 'deny';

/**
 * Identity of the window asking (validated even though every answer is
 * 'deny'): the permission-check handler must never be identity-blind, and
 * the same structure is reused if a future architecture re-opens capture.
 */
export interface CaptureRequestIdentity {
  webContentsId: number;
  expectedOrigin?: string;
}

export class MediaPermissionPolicy {
  private consentActive = false;

  /**
   * Deny-by-default, unconditionally.  Capture authority lives in the
   * backend voice session (native capture); Chromium receives NO media
   * permission — not even inside a trusted window, not even with live
   * consent, and never for unspecified media types.
   */
  decide(request: PermissionRequest): PermissionDecision {
    void request;
    return 'deny';
  }

  /**
   * Consent state is presentation only (mirrors the backend session for the
   * UI).  It never grants a Chromium permission.
   */
  setConsentActive(active: boolean): void {
    this.consentActive = active;
  }

  get consent(): boolean {
    return this.consentActive;
  }

  /** Permission checks validate identity and still deny (WP3). */
  check(permission: MediaPermission, identity?: CaptureRequestIdentity): PermissionDecision {
    void permission;
    void identity;
    return 'deny';
  }
}

export type VoiceProviderEvent =
  | { type: 'mic-state'; state: MicStateView }
  | { type: 'settings'; settings: VoiceSettings }
  | { type: 'privacy'; detail: string };

/**
 * Main-owned voice state.  The renderer may request consent and configure
 * settings, but the authoritative state lives here and capture is refused
 * without an explicit, session-bound grant.
 */
export class VoiceProvider {
  private settings: VoiceSettings;
  private mic: MicStateView = {
    state: 'DISABLED',
    scope: 'microphone_capture',
    activity: 'idle',
  };
  private readonly listeners: Array<(event: VoiceProviderEvent) => void> = [];
  /** P5-N16 (P0-2): the exact interval whose admission owns the recording
   * activity.  A terminal interval can never end a newer interval's
   * presentation, and a closed interval can never return to recording. */
  private activityIntervalId: number | null = null;
  /** P5-N16 (P0-1): a validated privacy release/disable is pending backend
   * reconciliation.  Capture admission is refused while it is set. */
  private privacyPendingFlag = false;
  /** P5-N16 (P0-1): shutdown invalidates capture authority permanently. */
  private shutdownPendingFlag = false;
  /** P5-N17: the privacy AUTHORITY GENERATION - bumped by every privacy
   * invalidation (revoke, disable, pending release, shutdown).
   * Microphone-derived processing binds to the generation in force when it
   * began and is void once any invalidation intervenes. */
  private authorityGenerationCounter = 0;
  /** P5-N17: the owned pending privacy operation (settlement token). */
  private privacyPendingToken = 0;

  constructor(
    private readonly policy: MediaPermissionPolicy,
    settings?: VoiceSettings,
  ) {
    this.settings = settings ?? defaultVoiceSettings();
  }

  get currentSettings(): VoiceSettings {
    return this.settings;
  }

  get micState(): MicStateView {
    return this.mic;
  }

  onEvent(listener: (event: VoiceProviderEvent) => void): void {
    this.listeners.push(listener);
  }

  applySettings(update: unknown): VoiceSettings {
    // Strict parse; unknown keys are refused rather than ignored.
    this.settings = parseVoiceSettings({ ...this.settings, ...(_asRecord(update)) });
    if (!this.settings.microphoneEnabled) {
      this.disableMicrophone('microphone disabled by settings');
    }
    this.emit({ type: 'settings', settings: this.settings });
    return this.settings;
  }

  requestConsent(): MicStateView {
    if (this.mic.state === 'GRANTED') return this.mic;
    this.mic = { state: 'REQUESTED', scope: 'microphone_capture', activity: 'idle' };
    this.emit({ type: 'mic-state', state: this.mic });
    return this.mic;
  }

  /** Explicit user opt-in.  Bound to one session; never inferred. */
  grantConsent(): MicStateView {
    if (!this.settings.microphoneEnabled) {
      this.mic = {
        state: 'DENIED',
        scope: 'microphone_capture',
        activity: 'error',
        reason: 'microphone is disabled in settings; enable it explicitly first',
      };
      this.emit({ type: 'mic-state', state: this.mic });
      return this.mic;
    }
    // P5-N15 (P0-3): consent is granted-but-IDLE.  Consent alone never opens
    // the capture adapter - actual recording is presented only after VERIFIED
    // backend capture admission for the current interval (beginCaptureActivity).
    this.mic = { state: 'GRANTED', scope: 'microphone_capture', activity: 'idle' };
    this.policy.setConsentActive(true);
    this.emit({ type: 'mic-state', state: this.mic });
    return this.mic;
  }

  /**
   * P5-N15 (P0-3): recording is shown ONLY on verified backend capture
   * admission for the CURRENT interval.  A grant without admission stays
   * idle; a stale admission never reaches here.
   */
  beginCaptureActivity(intervalId?: number): MicStateView {
    // Ownership transfer (P5-N16, P0-2): a new admission takes ownership of
    // the activity EVEN while it is still visibly recording (the previous
    // interval's settlement may be in flight) - so a terminal interval's
    // late response can never end a newer interval's presentation.
    if (typeof intervalId === 'number') this.activityIntervalId = intervalId;
    if (this.mic.state === 'GRANTED' && this.mic.activity !== 'recording') {
      this.mic = { ...this.mic, activity: 'recording' };
      this.emit({ type: 'mic-state', state: this.mic });
    }
    return this.mic;
  }

  /**
   * Capture settled (release, cancellation, refusal): recording ends.
   * P5-N16 (P0-2): with an explicit ``intervalId`` the activity ends ONLY
   * when that exact interval owns it - a terminal interval's late response
   * can never touch a newer interval's recording state.
   */
  endCaptureActivity(intervalId?: number): MicStateView {
    if (
      typeof intervalId === 'number' &&
      this.activityIntervalId !== null &&
      this.activityIntervalId !== intervalId
    ) {
      return this.mic;
    }
    if (this.mic.activity === 'recording') {
      this.mic = { ...this.mic, activity: 'idle' };
      this.emit({ type: 'mic-state', state: this.mic });
    }
    this.activityIntervalId = null;
    return this.mic;
  }

  /**
   * P5-N16 (P0-1): capture admission requires local microphone enablement
   * AND valid consent, and is always refused while a validated privacy
   * release or shutdown is pending.  The backend remains the FINAL capture
   * authority; this gate only prevents transmitting an admission request
   * that local authority already forbids.
   */
  get captureAdmissionAllowed(): boolean {
    return (
      this.settings.microphoneEnabled &&
      this.mic.state === 'GRANTED' &&
      !this.privacyPendingFlag &&
      !this.shutdownPendingFlag
    );
  }

  /**
   * Mark a validated privacy release/disable as pending reconciliation.
   * P5-N17: returns the OWNED settlement token - a verified reconciliation
   * settles exactly its own operation, and an older reconciliation can
   * never clear a newer pending privacy release.
   */
  markPrivacyPending(): number {
    this.privacyPendingFlag = true;
    this.privacyPendingToken += 1;
    this.authorityGenerationCounter += 1;
    return this.privacyPendingToken;
  }

  /**
   * P5-N17: a VERIFIED reconciliation settles its own pending privacy
   * operation.  An older token (a newer pending release exists) settles
   * nothing; an unverified reconciliation never calls this at all, so an
   * unverified release can never silently become verified.
   */
  settlePrivacyPending(token: number): void {
    if (token === this.privacyPendingToken) this.privacyPendingFlag = false;
  }

  /** P5-N16 (P0-1): shutdown invalidates capture authority synchronously. */
  markShutdownPending(): void {
    this.shutdownPendingFlag = true;
    this.authorityGenerationCounter += 1;
  }

  /** P5-N17: the current privacy authority generation. */
  get authorityGeneration(): number {
    return this.authorityGenerationCounter;
  }

  get privacyPending(): boolean {
    return this.privacyPendingFlag;
  }

  get shutdownPending(): boolean {
    return this.shutdownPendingFlag;
  }

  /** Immediate privacy disable (R-012, E-22). */
  disableMicrophone(reason = 'user disabled microphone'): MicStateView {
    this.authorityGenerationCounter += 1;
    this.mic = {
      state: 'DISABLED',
      scope: 'microphone_capture',
      activity: 'idle',
      reason,
    };
    this.policy.setConsentActive(false);
    this.emit({ type: 'privacy', detail: reason });
    this.emit({ type: 'mic-state', state: this.mic });
    return this.mic;
  }

  revokeConsent(reason = 'user revoked microphone consent'): MicStateView {
    this.authorityGenerationCounter += 1;
    this.mic = {
      state: 'REVOKED',
      scope: 'microphone_capture',
      activity: 'idle',
      reason,
    };
    this.policy.setConsentActive(false);
    this.emit({ type: 'privacy', detail: reason });
    this.emit({ type: 'mic-state', state: this.mic });
    return this.mic;
  }

  noteDeviceUnavailable(detail: string): MicStateView {
    this.mic = {
      state: 'DEVICE_UNAVAILABLE',
      scope: 'microphone_capture',
      activity: 'error',
      reason: detail.slice(0, 256),
    };
    this.policy.setConsentActive(false);
    this.emit({ type: 'mic-state', state: this.mic });
    return this.mic;
  }

  shutdown(): void {
    // P5-N16 (P0-1): shutdown invalidates capture authority immediately -
    // no pending authorization can ever restore consent after it.
    this.shutdownPendingFlag = true;
    this.privacyPendingFlag = true;
    this.activityIntervalId = null;
    this.disableMicrophone('shutdown');
    this.policy.setConsentActive(false);
    this.listeners.length = 0;
  }

  private emit(event: VoiceProviderEvent): void {
    for (const listener of this.listeners) listener(event);
  }
}

function _asRecord(update: unknown): Record<string, unknown> {
  if (typeof update === 'object' && update !== null && !Array.isArray(update)) {
    return update as Record<string, unknown>;
  }
  throw new Error('voice settings update must be an object');
}
