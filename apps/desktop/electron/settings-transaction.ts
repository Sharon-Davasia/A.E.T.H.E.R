/**
 * Authoritative settings transaction (P5-N14 correction 2).
 *
 * ONE serialized, fail-closed settings operation:
 *
 * 1. validate the requested values WITHOUT mutating anything;
 * 2. privacy-releasing changes (microphone/follow-up disable) terminate any
 *    active capture interval and reach the authoritative backend FIRST;
 * 3. apply the backend-owned fields (`voice.config.set`) and require the
 *    `applied` evidence for every requested field;
 * 4. verify the authoritative readback (`voice.config.get`) FIELD BY FIELD;
 * 5. only after authoritative acceptance, apply the local provider state and
 *    the actual shortcut registration.
 *
 * Partial failure, backend disconnection, registration conflict and readback
 * mismatch are handled explicitly.  Success and successful rollback are
 * reported ONLY with evidence.  Concurrent calls are serialized.
 */

import { parseVoiceSettings, type VoiceSettings } from '../shared/voice.js';
import type { PushToTalkManager, PttState } from './push-to-talk.js';

export interface SettingsTransactionDeps {
  backendRequest: (kind: string, payload: Record<string, unknown>) => Promise<unknown>;
  provider: {
    readonly currentSettings: VoiceSettings;
    applySettings(update: unknown): VoiceSettings;
    /** P5-N17: a verified privacy reconciliation settles its own pending
     * operation (older tokens settle nothing). */
    settlePrivacyPending?(token: number): void;
    /** P5-N17: nothing applies locally or binds shortcuts after shutdown. */
    readonly shutdownPending?: boolean;
  };
  ptt: PushToTalkManager;
}

export interface SettingsTransactionResult {
  accepted: boolean;
  settings: VoiceSettings;
  ptt: PttState;
  /** The authoritative readback (evidence) when it was obtained. */
  config?: Record<string, unknown> | null;
  /** Rollback evidence: never claimed without a verified readback. */
  rollback?: 'verified' | 'not-required' | 'unverified';
  reason?: string;
}

const BACKEND_FIELDS = [
  'wakePhrase',
  'followUpWindowSeconds',
  'followUpEnabled',
  'resourcePolicy',
  'quietMode',
  'doNotDisturb',
] as const;

function backendPayload(settings: VoiceSettings): Record<string, unknown> {
  return {
    wakePhrase: settings.wakePhrase,
    followUpWindowSeconds: settings.followUpWindowSeconds,
    followUpEnabled: settings.followUpEnabled,
    resourcePolicy: settings.resourcePolicy,
    quietMode: settings.quietMode,
    doNotDisturb: settings.dndEnabled,
  };
}

function numbersAgree(requested: unknown, observed: unknown): boolean {
  if (typeof requested !== 'number' || typeof observed !== 'number') return false;
  return Math.abs(requested - observed) < 1e-6;
}

function fieldsAgree(
  requested: Record<string, unknown>,
  observed: Record<string, unknown>,
): string[] {
  const mismatched: string[] = [];
  for (const field of BACKEND_FIELDS) {
    const want = requested[field];
    const got = observed[field];
    const agree = field === 'followUpWindowSeconds' ? numbersAgree(want, got) : want === got;
    if (!agree) mismatched.push(field);
  }
  return mismatched;
}

export function createSettingsTransaction(
  deps: SettingsTransactionDeps,
): { apply(update: unknown, privacyToken?: number): Promise<SettingsTransactionResult> } {
  // ONE serialized settings operation at a time (explicit concurrency).
  let chain: Promise<unknown> = Promise.resolve();

  async function applyConfigSet(payload: Record<string, unknown>): Promise<void> {
    const applied = (await deps.backendRequest('voice.config.set', payload)) as
      | { status?: string; applied?: Record<string, unknown> }
      | undefined;
    if (!applied || applied.status !== 'ready') {
      // Refusals are VISIBLE: the authoritative reason surfaces verbatim.
      const reason = (applied as { reason?: string } | undefined)?.reason;
      throw new Error(
        reason && reason.length > 0 ? reason : 'backend refused the settings change',
      );
    }
    const evidence = applied.applied ?? {};
    for (const field of Object.keys(payload)) {
      if (!(field in evidence)) throw new Error(`backend applied no evidence for ${field}`);
    }
  }

  async function readback(): Promise<Record<string, unknown>> {
    const response = (await deps.backendRequest('voice.config.get', {})) as
      | { status?: string; config?: Record<string, unknown> }
      | undefined;
    if (!response || response.status !== 'ready' || !response.config) {
      throw new Error('backend configuration readback unavailable');
    }
    return response.config;
  }

  /**
   * P5-N15 (P0-4): the rollback target is the ACTUAL authoritative baseline
   * (obtained by readback BEFORE applying) where obtainable - local settings
   * are never assumed identical to backend state.  The user's explicit
   * privacy-disable direction is monotonic: a rollback never re-enables
   * follow-up capture that this operation disabled.
   */
  async function rollbackTo(
    baseline: Record<string, unknown> | null,
    previous: VoiceSettings,
    privacy: { followUp: boolean },
  ): Promise<'verified' | 'unverified'> {
    const source: Record<string, unknown> = {
      ...(baseline ?? backendPayload(previous)),
    };
    // The authoritative readback carries reporting-only fields; the
    // rollback target is exactly the applied configuration surface.
    const target: Record<string, unknown> = {};
    for (const field of BACKEND_FIELDS) {
      if (field in source) target[field] = source[field];
    }
    if (privacy.followUp) target.followUpEnabled = false;
    try {
      await applyConfigSet(target);
      const observed = await readback();
      return fieldsAgree(target, observed).length === 0 ? 'verified' : 'unverified';
    } catch {
      return 'unverified';
    }
  }

  /** Monotonic privacy on the local restore: never against the disable direction. */
  function privacyRestored(previous: VoiceSettings, privacy: { capture: boolean; followUp: boolean }): VoiceSettings {
    return {
      ...previous,
      microphoneEnabled: privacy.capture ? false : previous.microphoneEnabled,
      followUpEnabled: privacy.followUp ? false : previous.followUpEnabled,
    };
  }

  async function perform(
    update: unknown,
    privacyToken?: number,
  ): Promise<SettingsTransactionResult> {
    const before = deps.provider.currentSettings;
    // 1. Validate WITHOUT mutating anything.
    let candidate: VoiceSettings;
    try {
      candidate = parseVoiceSettings({ ...before, ...(update as Record<string, unknown>) });
    } catch (err) {
      return {
        accepted: false,
        settings: before,
        ptt: deps.ptt.state,
        rollback: 'not-required',
        reason: err instanceof Error ? err.message : 'invalid settings',
      };
    }

    // 2. Privacy-releasing CHANGES reach the authoritative backend FIRST and
    //    terminate any active capture interval immediately.
    const disablingCapture = before.microphoneEnabled && !candidate.microphoneEnabled;
    const disablingFollowUp = before.followUpEnabled && !candidate.followUpEnabled;
    if ((disablingCapture || disablingFollowUp) && deps.ptt.state.pressed) {
      deps.ptt.cancel(disablingCapture ? 'microphone disabled' : 'follow-up disabled');
    }
    if (disablingCapture) {
      // Release of active capture, pending audio and recognition authority.
      const released = (await deps.backendRequest('voice.mic.revoke', {}).catch(
        () => undefined,
      )) as { status?: string; settled?: boolean } | undefined;
      // P5-N16 (P0-3): verified device closure requires EXPLICIT
      // ``settled: true`` evidence.  A missing settlement field is never
      // success; requested/unavailable/malformed/still-settling outcomes
      // stay distinguishable in the refusal reason.
      const ok = released?.status === 'ready' && released?.settled === true;
      // P5-N17: a VERIFIED reconciliation settles the pending privacy
      // operation it owns; an older token settles nothing.
      if (ok && privacyToken !== undefined) {
        deps.provider.settlePrivacyPending?.(privacyToken);
      }
      // Privacy direction: the LOCAL disable applies even when the backend
      // release cannot be verified; success is never claimed without it.
      deps.provider.applySettings({ microphoneEnabled: false });
      if (!ok) {
        return {
          accepted: false,
          settings: deps.provider.currentSettings,
          ptt: deps.ptt.state,
          rollback: 'not-required',
          reason:
            released?.status === 'ready'
              ? 'microphone release settled state is not verified; device closure not confirmed'
              : 'microphone release could not be verified with the backend',
        };
      }
    }
    if (disablingFollowUp) {
      // P5-N15 (P0-4) monotonic privacy: the follow-up disable direction
      // applies locally IMMEDIATELY and is never undone by a later
      // rollback - capture authority is never re-established against the
      // user's explicit privacy-disable direction.
      deps.provider.applySettings({ followUpEnabled: false });
    }

    // 3.-4. Actual backend application with evidence, then field-by-field
    //       authoritative readback verification.
    //
    // P5-N15 (P0-4): the AUTHORITATIVE configuration is the rollback
    // baseline (read BEFORE applying - local settings are never assumed
    // identical to backend state), and every potentially applied-but-
    // unverified outcome carries explicit rollback evidence: 'not-required'
    // is reported ONLY when nothing was ever applied.
    const privacy = {
      capture: disablingCapture,
      followUp: disablingFollowUp,
    };
    let baseline: Record<string, unknown> | null = null;
    try {
      baseline = await readback();
    } catch {
      baseline = null;
    }
    let observed: Record<string, unknown> | null = null;
    let applyError: string | null = null;
    try {
      await applyConfigSet(backendPayload(candidate));
      observed = await readback();
    } catch (err) {
      applyError = err instanceof Error ? err.message : 'backend unavailable';
    }
    if (applyError !== null || observed === null) {
      // The authoritative state MAY already have changed (applied but
      // unverified): reconcile with explicit rollback evidence.
      const rollback = await rollbackTo(baseline, before, privacy);
      return {
        accepted: false,
        settings: deps.provider.currentSettings,
        ptt: deps.ptt.state,
        rollback,
        reason: applyError ?? 'authoritative readback unavailable',
      };
    }
    const mismatched = fieldsAgree(backendPayload(candidate), observed);
    if (mismatched.length > 0) {
      const rollback = await rollbackTo(baseline, before, privacy);
      return {
        accepted: false,
        settings: deps.provider.currentSettings,
        ptt: deps.ptt.state,
        config: observed,
        rollback,
        reason: `authoritative readback mismatch: ${mismatched.join(', ')}`,
      };
    }

    // P5-N17 (Correction 3): a transaction that resumes after shutdown must
    // never re-register global shortcuts, re-establish capture authority or
    // publish new active microphone state.  The authoritative change is
    // rolled back with explicit evidence and nothing is applied locally.
    if (deps.provider.shutdownPending === true) {
      const rollback = await rollbackTo(baseline, before, privacy);
      return {
        accepted: false,
        settings: deps.provider.currentSettings,
        ptt: deps.ptt.state,
        rollback,
        reason: 'shutdown in progress; settings were not applied locally',
      };
    }

    // 5. Only NOW do local state and actual shortcut registration change.
    const local = deps.provider.applySettings(candidate);
    let pttState = deps.ptt.state;
    const wantShortcut =
      candidate.pushToTalkEnabled && candidate.pushToTalkShortcut.trim() !== '';
    if (wantShortcut) {
      const bound = deps.ptt.configure(candidate.pushToTalkShortcut);
      pttState = deps.ptt.state;
      if (!bound) {
        // Registration conflict/invalid: previous binding stays; the
        // backend settings transaction is rolled back with evidence.  The
        // user's privacy-disable direction is monotonic (P5-N15 P0-4):
        // rollback never re-enables what this operation disabled.
        deps.provider.applySettings(privacyRestored(before, privacy));
        const rollback = await rollbackTo(baseline, before, privacy);
        return {
          accepted: false,
          settings: deps.provider.currentSettings,
          ptt: pttState,
          config: observed,
          rollback,
          reason: 'push-to-talk accelerator could not be registered (invalid or conflicting)',
        };
      }
    } else if (deps.ptt.state.configured) {
      deps.ptt.disable();
      pttState = deps.ptt.state;
    }
    return { accepted: true, settings: local, ptt: pttState, config: observed, rollback: 'not-required' };
  }

  return {
    apply(update: unknown, privacyToken?: number): Promise<SettingsTransactionResult> {
      const run = chain.then(() => perform(update, privacyToken));
      chain = run.then(() => undefined, () => undefined);
      return run;
    },
  };
}
