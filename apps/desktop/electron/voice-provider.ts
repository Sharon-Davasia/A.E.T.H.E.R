/**
 * Voice provider: microphone consent state and scoped media permissions
 * (Phase 5, Work Packages B1, F5).
 *
 * Deny-by-default is preserved.  The ONLY exception is microphone capture
 * inside the specifically trusted capture context: the exact dashboard
 * window, the exact renderer file origin, the `media` permission, and an
 * active main-side explicit consent.  Dashboard, approval windows and
 * arbitrary renderers never gain microphone privileges by inheritance.
 *
 * A microphone setting never grants unrelated permissions.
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

/** Identity of the one window role permitted to request microphone capture. */
export interface TrustedCaptureContext {
  webContentsId: number;
  expectedOrigin: string;
}

export class MediaPermissionPolicy {
  private consentActive = false;
  private trusted: TrustedCaptureContext | null = null;

  /** Deny-by-default with one consent-gated microphone exception. */
  decide(request: PermissionRequest): PermissionDecision {
    if (!this.trusted) return 'deny';
    if (request.webContentsId !== this.trusted.webContentsId) return 'deny';
    if (request.origin !== this.trusted.expectedOrigin) return 'deny';
    if (request.permission !== 'media') return 'deny';
    if (request.mediaType !== undefined && request.mediaType !== 'audio') return 'deny';
    return this.consentActive ? 'allow' : 'deny';
  }

  setTrustedCaptureContext(context: TrustedCaptureContext | null): void {
    this.trusted = context;
    if (context === null) this.consentActive = false;
  }

  setConsentActive(active: boolean): void {
    this.consentActive = active;
  }

  get consent(): boolean {
    return this.consentActive;
  }

  check(permission: MediaPermission): PermissionDecision {
    // Permission *checks* never report availability without live consent.
    if (permission === 'media' && this.consentActive && this.trusted) return 'allow';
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
    this.mic = { state: 'GRANTED', scope: 'microphone_capture', activity: 'recording' };
    this.policy.setConsentActive(true);
    this.emit({ type: 'mic-state', state: this.mic });
    return this.mic;
  }

  /** Immediate privacy disable (R-012, E-22). */
  disableMicrophone(reason = 'user disabled microphone'): MicStateView {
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
    this.disableMicrophone('shutdown');
    this.policy.setTrustedCaptureContext(null);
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
