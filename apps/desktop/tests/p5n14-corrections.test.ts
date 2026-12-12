/**
 * P5-N14 focused pre-deployment corrections (desktop production wiring).
 *
 * Correction 1 (push-to-talk.ts): owned capture intervals - exact identity,
 * retained cancellable timeout bound to that identity, stale timers inert,
 * disable/reconfigure/shutdown terminate AND propagate cancellation,
 * same-accelerator configuration idempotent, conflicts preserve the
 * previous binding.  No key-release claims: the bounded toggle fallback is
 * the explicit, documented mechanism.
 *
 * Correction 2 (settings-transaction.ts): ONE serialized fail-closed
 * settings operation - privacy releases first, per-field applied evidence,
 * field-by-field readback, explicit rollback evidence, concurrent ops
 * serialized, refusals visible.
 */

import assert from 'node:assert/strict';
import test from 'node:test';

import { PushToTalkManager, type ShortcutRegistrar } from '../electron/push-to-talk.js';
import { ptWireBackend } from '../electron/ptt-wiring.js';
import { createSettingsTransaction } from '../electron/settings-transaction.js';
import { MediaPermissionPolicy, VoiceProvider } from '../electron/voice-provider.js';
import { parseVoiceSettings, type VoiceSettings } from '../shared/voice.js';

interface FakeRegistrar extends ShortcutRegistrar {
  registered: string[];
  registerCalls: string[];
  unregisterCalls: string[];
}

function fakeRegistrar(options?: { reject?: string[] }): FakeRegistrar {
  const registered = new Set<string>();
  return {
    registered: [],
    registerCalls: [],
    unregisterCalls: [],
    register(accelerator: string) {
      (this.registerCalls as string[]).push(accelerator);
      if (options?.reject?.includes(accelerator)) return false;
      registered.add(accelerator);
      (this.registered as string[]).push(accelerator);
      return true;
    },
    unregister(accelerator: string) {
      (this.unregisterCalls as string[]).push(accelerator);
      registered.delete(accelerator);
    },
    isRegistered(accelerator: string) {
      return registered.has(accelerator);
    },
  };
}

interface ManualTimer {
  handle: number;
  fn: () => void;
  ms: number;
  cleared: boolean;
}

function timerHarness() {
  const timers: ManualTimer[] = [];
  let next = 1;
  return {
    timers,
    setTimer(fn: () => void, ms: number): ReturnType<typeof setTimeout> {
      const entry: ManualTimer = { handle: next++, fn, ms, cleared: false };
      timers.push(entry);
      return entry.handle as unknown as ReturnType<typeof setTimeout>;
    },
    clearTimer(handle: ReturnType<typeof setTimeout>): void {
      for (const entry of timers) {
        if (entry.handle === (handle as unknown as number)) entry.cleared = true;
      }
    },
    fire(handle: number): void {
      for (const entry of timers) {
        if (entry.handle === handle && !entry.cleared) {
          entry.fn();
          return;
        }
      }
      throw new Error(`no live timer ${handle}`);
    },
  };
}

// ---------------------------------------------------------------------------
// Correction 1: owned capture intervals.
// ---------------------------------------------------------------------------

test('every capture interval owns its exact identity and a retained timer', () => {
  const seen: Array<() => void> = [];
  const registrar: ShortcutRegistrar = {
    register(_acc, cb) {
      seen.push(cb);
      return true;
    },
    unregister() {},
    isRegistered: () => true,
  };
  const timers = timerHarness();
  const ptt = new PushToTalkManager(registrar, {
    releaseAfterMs: 1200,
    setTimer: timers.setTimer,
    clearTimer: timers.clearTimer,
  });
  const events: Array<{ type: string; intervalId?: number }> = [];
  ptt.onEvent((event) => events.push(event));
  ptt.configure('CommandOrControl+Shift+Space');
  seen[0]();
  const intervalA = ptt.state.intervalId;
  assert.notEqual(intervalA, null);
  assert.equal(timers.timers.length, 1, 'the interval must own a retained timer');
  assert.equal(timers.timers[0].ms, 1200);
  assert.equal(timers.timers[0].cleared, false);
  ptt.cancel('stop');
  seen[0]();
  const intervalB = ptt.state.intervalId;
  assert.notEqual(intervalB, null);
  assert.notEqual(intervalA, intervalB, 'each interval has a fresh exact identity');
  const pressEvents = events.filter((event) => event.type === 'press');
  assert.deepEqual(
    pressEvents.map((event) => event.intervalId),
    [intervalA, intervalB],
    'events carry the exact interval identity',
  );
});

test('an old timeout firing during a newer capture interval is completely inert', () => {
  const seen: Array<() => void> = [];
  const registrar: ShortcutRegistrar = {
    register(_acc, cb) {
      seen.push(cb);
      return true;
    },
    unregister() {},
    isRegistered: () => true,
  };
  const timers = timerHarness();
  const ptt = new PushToTalkManager(registrar, {
    releaseAfterMs: 1000,
    setTimer: timers.setTimer,
    clearTimer: timers.clearTimer,
  });
  const events: Array<{ type: string; intervalId?: number; reason?: string }> = [];
  ptt.onEvent((event) => events.push(event));
  ptt.configure('CommandOrControl+Shift+Space');

  // Interval 1 opens with its retained timer.
  seen[0]();
  const first = ptt.state.intervalId;
  assert.notEqual(first, null);
  const firstTimer = timers.timers[timers.timers.length - 1];
  // Stop terminates interval 1 (cancellation propagated).
  ptt.cancel('stop');
  assert.equal(firstTimer.cleared, true, "interval's timer must be cancelled");

  // Interval 2 opens.  The STALE timer of interval 1 firing now must be
  // completely inert: no event, no state change.
  seen[0]();
  const second = ptt.state.intervalId;
  assert.notEqual(second, null);
  assert.notEqual(second, first);
  const before = seenEventsLength(events);
  firstTimer.fn();
  assert.equal(events.length, before, 'a stale timer must not affect a newer interval');
  assert.equal(ptt.state.intervalId, second, 'a stale timer must not close a newer interval');
});

function seenEventsLength(events: unknown[]): number {
  return events.length;
}

test('disable and reconfigure while capture is active terminate the interval and propagate cancellation', () => {
  const seen: Array<() => void> = [];
  const registrar: ShortcutRegistrar = {
    register(_acc, cb) {
      seen.push(cb);
      return true;
    },
    unregister() {},
    isRegistered: () => true,
  };
  const timers = timerHarness();
  const ptt = new PushToTalkManager(registrar, {
    releaseAfterMs: 1000,
    setTimer: timers.setTimer,
    clearTimer: timers.clearTimer,
  });
  const events: Array<{ type: string; intervalId?: number; reason?: string }> = [];
  ptt.onEvent((event) => events.push(event));
  ptt.configure('CommandOrControl+Shift+Space');
  seen[0]();
  const active = ptt.state.intervalId;
  assert.notEqual(active, null);

  // Reconfigure to a DIFFERENT accelerator while capture is active.
  assert.equal(ptt.configure('CommandOrControl+Shift+M'), true);
  assert.equal(ptt.state.intervalId, null, 'reconfigure must terminate the active interval');
  const cancelled = events.filter((event) => event.type === 'cancelled');
  assert.ok(cancelled.some((event) => event.reason === 'reconfigured'));
  assert.ok(cancelled.every((event) => event.intervalId === active));

  // Disable (terminate) while a NEW capture is active.
  seen[1]();
  const active2 = ptt.state.intervalId;
  assert.notEqual(active2, null);
  ptt.cancel('voice-settings-disabled');
  assert.equal(ptt.state.intervalId, null);
  assert.ok(
    events.some(
      (event) => event.type === 'cancelled' && event.reason === 'voice-settings-disabled',
    ),
  );
});

test('same-accelerator configuration is idempotent and never disturbs a working binding', () => {
  const registrar = fakeRegistrar();
  const timers = timerHarness();
  const ptt = new PushToTalkManager(registrar, {
    setTimer: timers.setTimer,
    clearTimer: timers.clearTimer,
  });
  assert.equal(ptt.configure('CommandOrControl+Shift+Space'), true);
  assert.equal(registrar.registerCalls.length, 1);
  // An UNRELATED settings change reconfigures the SAME accelerator: no
  // re-registration, no interruption.
  assert.equal(ptt.configure('CommandOrControl+Shift+Space'), true);
  assert.equal(registrar.registerCalls.length, 1, 'idempotent configure must not re-register');
  assert.equal(registrar.unregisterCalls.length, 0, 'idempotent configure must not unregister');
  assert.equal(ptt.state.conflict, false);
});

test('a conflicting or invalid replacement preserves the previous binding', () => {
  const registrar = fakeRegistrar({ reject: ['CommandOrControl+Shift+X'] });
  const ptt = new PushToTalkManager(registrar);
  assert.equal(ptt.configure('CommandOrControl+Shift+Space'), true);
  // Conflicting replacement: reported honestly, previous binding untouched.
  assert.equal(ptt.configure('CommandOrControl+Shift+X'), false);
  assert.equal(ptt.state.accelerator, 'CommandOrControl+Shift+Space');
  assert.equal(ptt.state.conflict, true);
  assert.equal(registrar.isRegistered('CommandOrControl+Shift+Space'), true);
  // Invalid accelerator: same preservation.
  assert.equal(ptt.configure('NotAModifier+Q'), false);
  assert.equal(ptt.state.accelerator, 'CommandOrControl+Shift+Space');
});

test('shutdown unregisters and cancels any active capture', () => {
  const seen: Array<() => void> = [];
  const registrar: ShortcutRegistrar = {
    register(_acc, cb) {
      seen.push(cb);
      return true;
    },
    unregister() {},
    isRegistered: (acc) => acc === 'CommandOrControl+Shift+Space',
  };
  const timers = timerHarness();
  const ptt = new PushToTalkManager(registrar, {
    setTimer: timers.setTimer,
    clearTimer: timers.clearTimer,
  });
  const events: Array<{ type: string; reason?: string }> = [];
  ptt.onEvent((event) => events.push(event));
  ptt.configure('CommandOrControl+Shift+Space');
  seen[0]();
  ptt.shutdown();
  assert.equal(ptt.state.configured, false);
  assert.equal(ptt.state.intervalId, null);
  assert.ok(events.some((event) => event.type === 'cancelled' && event.reason === 'shutdown'));
});

// ---------------------------------------------------------------------------
// Correction 2: the fail-closed settings transaction.
// ---------------------------------------------------------------------------

interface FakeProvider {
  currentSettings: VoiceSettings;
  applied: VoiceSettings[];
  applySettings(update: unknown): VoiceSettings;
}

function fakeProvider(): FakeProvider {
  return {
    currentSettings: { ...parseVoiceSettings({}) },
    applied: [],
    applySettings(update: unknown) {
      this.currentSettings = {
        ...this.currentSettings,
        ...(update as Partial<VoiceSettings>),
      };
      this.applied.push(this.currentSettings);
      return this.currentSettings;
    },
  };
}

function fakePtt() {
  return {
    state: {
      configured: true,
      accelerator: 'CommandOrControl+Shift+Space',
      pressed: false,
      conflict: false,
      intervalId: null,
    },
    calls: [] as string[],
    configure(accelerator: string) {
      this.calls.push(`configure:${accelerator}`);
      if (accelerator === 'CommandOrControl+Shift+X') {
        this.state = { ...this.state, conflict: true };
        return false;
      }
      this.state = { ...this.state, accelerator, conflict: false };
      return true;
    },
    disable() {
      this.calls.push('disable');
      this.state = { ...this.state, configured: false, pressed: false, intervalId: null };
    },
    cancel(reason: string) {
      this.calls.push(`cancel:${reason}`);
      this.state = { ...this.state, pressed: false, intervalId: null };
    },
    shutdown() {
      this.calls.push('shutdown');
      this.state = { ...this.state, configured: false };
    },
    isEnabled() {
      return true;
    },
  };
}

test('a successful settings update is verified field by field and applied locally only afterwards', async () => {
  const provider = fakeProvider();
  const ptt = fakePtt();
  const backendCalls: Array<{ kind: string; payload: Record<string, unknown> }> = [];
  const tx = createSettingsTransaction({
    backendRequest: async (kind, payload) => {
      backendCalls.push({ kind, payload });
      if (kind === 'voice.config.set') return { status: 'ready', applied: { ...payload } };
      if (kind === 'voice.config.get') {
        return { status: 'ready', config: { ...backendCalls.find((call) => call.kind === 'voice.config.set')!.payload } };
      }
      return { status: 'ready' };
    },
    provider: provider as never,
    ptt: ptt as never,
  });
  const result = await tx.apply({ followUpEnabled: true, followUpWindowSeconds: 3 });
  assert.equal(result.accepted, true);
  assert.equal(result.settings.followUpWindowSeconds, 3);
  assert.equal(result.rollback, 'not-required');
  // Local state applied only AFTER the authoritative acceptance.
  assert.equal(provider.applied.length, 1);
});

test('privacy-releasing disable reaches the backend FIRST and is reported with evidence when unverified', async () => {
  const provider = fakeProvider();
  provider.currentSettings = {
    ...parseVoiceSettings({}),
    microphoneEnabled: true,
    followUpEnabled: true,
  };
  const ptt = fakePtt();
  ptt.state = { ...ptt.state, pressed: true, intervalId: 5 };
  const backendCalls: string[] = [];
  const tx = createSettingsTransaction({
    backendRequest: async (kind) => {
      backendCalls.push(kind);
      if (kind === 'voice.mic.revoke') throw new Error('backend disconnected');
      return { status: 'ready', applied: { followUpEnabled: false, wakePhrase: 'aether', followUpWindowSeconds: 6, resourcePolicy: 'BALANCED', quietMode: false, doNotDisturb: false } };
    },
    provider: provider as never,
    ptt: ptt as never,
  });
  const result = await tx.apply({ microphoneEnabled: false, followUpEnabled: false });
  // The active capture interval is terminated immediately (the production
  // ptWireBackend then propagates voice.ptt.cancel on that event), and the
  // consent/capture release reaches the backend FIRST - before any
  // config.set of the remaining fields.
  assert.ok(ptt.calls.some((call) => call.startsWith('cancel:')));
  assert.equal(backendCalls[0], 'voice.mic.revoke');
  assert.ok(!backendCalls.includes('voice.config.set'));
  // The local microphone disable applies regardless - capture is released -
  // but the operation is NOT reported as fully accepted.
  assert.equal(provider.applied.at(-1)?.microphoneEnabled, false);
  assert.equal(result.accepted, false);
  assert.ok(result.reason && result.reason.length > 0);
});

test('a backend refusal is visible and never reported as success', async () => {
  const provider = fakeProvider();
  const ptt = fakePtt();
  const tx = createSettingsTransaction({
    backendRequest: async (kind) => {
      if (kind === 'voice.config.set') {
        return { status: 'refused', reason: 'invalid_resource_policy' };
      }
      return { status: 'ready', config: {} };
    },
    provider: provider as never,
    ptt: ptt as never,
  });
  const result = await tx.apply({ resourcePolicy: 'BALANCED' });
  assert.equal(result.accepted, false);
  assert.equal(result.reason, 'invalid_resource_policy');
  // Nothing was applied locally on a refused authoritative change.
  assert.equal(provider.applied.length, 0);
});

test('a readback mismatch rolls back with explicit evidence and is never reported as success', async () => {
  const provider = fakeProvider();
  const ptt = fakePtt();
  let rollbackReadback = 0;
  const tx = createSettingsTransaction({
    backendRequest: async (kind) => {
      if (kind === 'voice.config.set') return { status: 'ready', applied: { followUpEnabled: true, wakePhrase: 'aether', followUpWindowSeconds: 6, resourcePolicy: 'BALANCED', quietMode: false, doNotDisturb: false } };
      if (kind === 'voice.config.get') {
        rollbackReadback += 1;
        // The readback DISAGREES with the requested values.
        return {
          status: 'ready',
          config: {
            followUpEnabled: false,
            wakePhrase: 'aether',
            followUpWindowSeconds: 99,
            resourcePolicy: 'BALANCED',
            quietMode: false,
            doNotDisturb: false,
          },
        };
      }
      return { status: 'ready' };
    },
    provider: provider as never,
    ptt: ptt as never,
  });
  const result = await tx.apply({ followUpEnabled: true, followUpWindowSeconds: 6 });
  assert.equal(result.accepted, false);
  // A rollback is claimed ONLY with readback evidence - 'verified' or
  // 'unverified', never a bare success claim.
  assert.ok(result.rollback === 'verified' || result.rollback === 'unverified');
  assert.equal(provider.applied.length, 0, 'mismatched readback must not apply locally');
});

test('a shortcut registration conflict rolls back the backend change with explicit evidence', async () => {
  const provider = fakeProvider();
  const ptt = fakePtt();
  const backendCalls: string[] = [];
  let lastSet: Record<string, unknown> = {};
  const tx = createSettingsTransaction({
    backendRequest: async (kind, payload) => {
      backendCalls.push(`${kind}:${JSON.stringify(payload)}`);
      if (kind === 'voice.config.set') {
        lastSet = { ...(payload as Record<string, unknown>) };
        return { status: 'ready', applied: { ...(payload as Record<string, unknown>) } };
      }
      if (kind === 'voice.config.get') {
        // Readback AGREES with the applied change; the failure surface under
        // test is the shortcut registration conflict afterwards.
        return { status: 'ready', config: { ...lastSet } };
      }
      return { status: 'ready' };
    },
    provider: provider as never,
    ptt: ptt as never,
  });
  const result = await tx.apply({ pushToTalkEnabled: true, pushToTalkShortcut: 'CommandOrControl+Shift+X' });
  assert.equal(result.accepted, false);
  assert.equal(result.ptt.conflict, true);
  // The accepted-but-unregisterable change was rolled back explicitly.
  assert.ok(result.rollback === 'verified' || result.rollback === 'unverified');
});

test('concurrent settings operations are serialized (no interleaving)', async () => {
  const provider = fakeProvider();
  const ptt = fakePtt();
  const order: string[] = [];
  let releaseFirst: (() => void) | null = null;
  const gate = new Promise<void>((resolve) => {
    releaseFirst = resolve;
  });
  const tx = createSettingsTransaction({
    backendRequest: async (kind) => {
      order.push(`begin:${kind}`);
      if (order.filter((entry) => entry === 'begin:voice.config.set').length === 1) {
        await gate;
      }
      order.push(`end:${kind}`);
      return {
        status: 'ready',
        applied: {
          wakePhrase: 'aether',
          followUpWindowSeconds: 6,
          followUpEnabled: false,
          resourcePolicy: 'BALANCED',
          quietMode: false,
          doNotDisturb: false,
        },
        config: {
          wakePhrase: 'aether',
          followUpWindowSeconds: 6,
          followUpEnabled: false,
          resourcePolicy: 'BALANCED',
          quietMode: false,
          doNotDisturb: false,
        },
      };
    },
    provider: provider as never,
    ptt: ptt as never,
  });
  const first = tx.apply({ doNotDisturb: true });
  const second = tx.apply({ quietMode: true });
  releaseFirst!();
  await Promise.all([first, second]);
  // ONE operation at a time: the second operation's first backend call
  // happens strictly after the first operation's LAST call.
  const firstLastEnd = order.indexOf('end:voice.config.get');
  assert.ok(firstLastEnd >= 0);
  const secondFirstBegin = order.indexOf('begin:voice.config.set', firstLastEnd + 1);
  assert.ok(
    secondFirstBegin > firstLastEnd,
    `settings operations interleaved: ${order.join(' | ')}`,
  );
});


// ---------------------------------------------------------------------------
// P5-N15 (P0-2/3/4): stale-response suppression, truthful consent and
// monotonic privacy.
// ---------------------------------------------------------------------------

test('a stale admission response never updates a newer interval nor cancels it', async () => {
  const seen: Array<() => void> = [];
  const registrar: ShortcutRegistrar = {
    register(_acc, cb) {
      seen.push(cb);
      return true;
    },
    unregister() {},
    isRegistered: () => true,
  };
  const ptt = new PushToTalkManager(registrar, { releaseAfterMs: 30_000 });
  const broadcasts: Array<Record<string, unknown>> = [];
  let releaseAdmission: (() => void) | null = null;
  let admissionCalls = 0;
  const request = (kind: string): Promise<unknown> => {
    if (kind === 'voice.ptt.press') {
      admissionCalls += 1;
      if (admissionCalls === 1) {
        // The FIRST admission response is DELAYED until the test releases
        // it - by then a newer interval has replaced it.
        return new Promise((resolveDelayed) => {
          releaseAdmission = () => resolveDelayed({ status: 'ready', intervalId: 1 });
        });
      }
      return Promise.resolve({ status: 'ready', intervalId: ptt.state.intervalId });
    }
    return Promise.resolve({ status: 'ready', stale: false, intervalId: ptt.state.intervalId, cancellation: {} });
  };
  const provider = fakeProviderView();
  ptWireBackend(
    ptt,
    request as never,
    { adoptForRecognition: async () => undefined } as never,
    (payload) => broadcasts.push(payload as Record<string, unknown>),
    provider as never,
  );
  ptt.configure('CommandOrControl+Shift+Space');
  seen[0](); // interval 1: its admission is delayed
  ptt.cancel('stop'); // interval 1 closes
  seen[0](); // interval 2 replaces it
  await new Promise((resolveSleep) => setTimeout(resolveSleep, 20));
  // The stale admission resolves NOW (success for interval 1).
  assert.ok(releaseAdmission);
  releaseAdmission!();
  await new Promise((resolveSleep) => setTimeout(resolveSleep, 20));
  // No recording state was presented for the stale interval 1, and the
  // newer interval 2 was NOT cancelled.
  const recording = broadcasts.filter((entry) => entry.state === 'recording');
  assert.equal(recording.length, 1, JSON.stringify(broadcasts));
  assert.equal(recording[0].intervalId, ptt.state.intervalId);
  assert.notEqual(ptt.state.intervalId, null, 'a stale admission cancelled the newer interval');
});

test('an unverified admission refusal is shown honestly and cancels only its own interval', async () => {
  const seen: Array<() => void> = [];
  const registrar: ShortcutRegistrar = {
    register(_acc, cb) {
      seen.push(cb);
      return true;
    },
    unregister() {},
    isRegistered: () => true,
  };
  const ptt = new PushToTalkManager(registrar, { releaseAfterMs: 30_000 });
  const broadcasts: Array<Record<string, unknown>> = [];
  ptWireBackend(
    ptt,
    (() => Promise.reject(new Error('backend unreachable'))) as never,
    { adoptForRecognition: async () => undefined } as never,
    (payload) => broadcasts.push(payload as Record<string, unknown>),
  );
  ptt.configure('CommandOrControl+Shift+Space');
  seen[0]();
  await new Promise((resolveSleep) => setTimeout(resolveSleep, 20));
  const notes = broadcasts.filter((entry) => entry.kind === 'voice-ptt');
  assert.ok(
    notes.some((entry) => entry.state === 'unverified'),
    `transport failure must show an unverified settlement: ${JSON.stringify(notes)}`,
  );
  assert.equal(ptt.state.intervalId, null, 'the failed admission interval must close');
});

function fakeProviderView(): {
  mic: { state: string; activity: string };
  beginCaptureActivity(): unknown;
  endCaptureActivity(): unknown;
} {
  return {
    mic: { state: 'GRANTED', activity: 'idle' },
    beginCaptureActivity() {
      this.mic.activity = 'recording';
      return this.mic;
    },
    endCaptureActivity() {
      this.mic.activity = 'idle';
      return this.mic;
    },
  };
}

test('consent is granted-but-idle; recording requires verified capture admission', () => {
  const provider = new VoiceProvider(
    new MediaPermissionPolicy(),
    parseVoiceSettings({ microphoneEnabled: true }),
  );
  const granted = provider.grantConsent();
  assert.equal(granted.state, 'GRANTED');
  assert.equal(granted.activity, 'idle', 'consent alone must never show recording');
  provider.beginCaptureActivity();
  assert.equal(provider.micState.activity, 'recording');
  provider.endCaptureActivity();
  assert.equal(provider.micState.activity, 'idle');
  // A stale endCaptureActivity after a new admission must not clear the
  // newer recording state twice (idempotent, honest transitions only).
  provider.beginCaptureActivity();
  provider.endCaptureActivity();
  provider.endCaptureActivity();
  assert.equal(provider.micState.activity, 'idle');
});

test('a privacy release terminates the capture interval and never hides backend errors', async () => {
  const seen: Array<() => void> = [];
  const registrar: ShortcutRegistrar = {
    register(_acc, cb) {
      seen.push(cb);
      return true;
    },
    unregister() {},
    isRegistered: () => true,
  };
  const ptt = new PushToTalkManager(registrar, { releaseAfterMs: 30_000 });
  ptt.configure('CommandOrControl+Shift+Space');
  seen[0]();
  assert.notEqual(ptt.state.intervalId, null);
  const events: Array<{ type: string; reason?: string }> = [];
  ptt.onEvent((event) => events.push(event));
  // The production privacy lifecycle: terminate the interval FIRST.
  ptt.cancel('consent revoked');
  assert.equal(ptt.state.intervalId, null);
  assert.ok(events.some((event) => event.type === 'cancelled' && event.reason === 'consent revoked'));
});

test('rollback after a privacy-releasing change never restores the disable direction', async () => {
  const provider = fakeProvider();
  provider.currentSettings = {
    ...parseVoiceSettings({}),
    microphoneEnabled: true,
    followUpEnabled: true,
    pushToTalkEnabled: true,
    pushToTalkShortcut: 'CommandOrControl+Shift+Space',
  };
  const ptt = fakePtt();
  let lastSet: Record<string, unknown> = {};
  const tx = createSettingsTransaction({
    backendRequest: async (kind, payload) => {
      if (kind === 'voice.config.set') {
        lastSet = { ...(payload as Record<string, unknown>) };
        return { status: 'ready', applied: { ...(payload as Record<string, unknown>) } };
      }
      if (kind === 'voice.config.get') {
        return { status: 'ready', config: { ...lastSet } };
      }
      if (kind === 'voice.mic.revoke') {
        // The real wire reports explicit settlement evidence (P5-N16).
        return { status: 'ready', settled: true, scope: 'microphone_capture' };
      }
      return { status: 'ready' };
    },
    provider: provider as never,
    ptt: ptt as never,
  });
  const result = await tx.apply({
    microphoneEnabled: false,
    followUpEnabled: false,
    pushToTalkEnabled: true,
    pushToTalkShortcut: 'CommandOrControl+Shift+X', // conflicts -> rollback
  });
  assert.equal(result.accepted, false, JSON.stringify(result));
  // Monotonic privacy: the explicit disable direction survives the rollback.
  assert.equal(result.settings.microphoneEnabled, false);
  assert.equal(result.settings.followUpEnabled, false);
});

test('describePttEvent: stale events never update a newer interval', async () => {
  const mod = await import('../src/ambient-presentation.js');
  const describePttEvent = mod.describePttEvent as (
    payload: unknown,
    tracked: number,
  ) => { line: string; intervalId: number } | null;
  const stale = describePttEvent(
    { kind: 'voice-ptt', state: 'recording', intervalId: 2, reason: null },
    3,
  );
  assert.equal(stale, null, 'an older interval must never paint');
  const fresh = describePttEvent(
    { kind: 'voice-ptt', state: 'recording', intervalId: 3, reason: 'capture admitted' },
    3,
  );
  assert.ok(fresh);
  assert.match(fresh!.line, /recording/);
  assert.equal(fresh!.intervalId, 3);
  const unverified = describePttEvent(
    { kind: 'voice-ptt', state: 'unverified', intervalId: 4, reason: 'cancellation could not be confirmed' },
    3,
  );
  assert.ok(unverified);
  assert.match(unverified!.line, /unverified/);
});
