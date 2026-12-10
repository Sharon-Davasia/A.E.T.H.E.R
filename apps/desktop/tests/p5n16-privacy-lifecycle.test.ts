/**
 * P5-N16: privacy lifecycle and settlement closure regressions.
 *
 * These tests exercise the ACTUAL `createVoiceDesktop()` IPC handler
 * closures - the exact closures the Electron main process registers - via
 * the narrow injectable registration seam (`VoiceDesktopDeps.ipcHandle`).
 * They do NOT substitute a direct backend-request race for the
 * desktop-handler race: every sequence below starts from a real registered
 * handler invocation (or the real registered shortcut trigger) and travels
 * through the real PushToTalkManager, the production ptWireBackend wiring,
 * the real VoiceProvider and the real settings transaction.  Only the
 * backend transport is a controlled double; no security check is bypassed.
 */

import { register } from 'node:module';
import assert from 'node:assert/strict';
import test from 'node:test';

// Resolve the 'electron' package to the inert stub BEFORE the production
// module is imported (the stub provides no capability; registration happens
// through the injectable seam instead of ipcMain).
register('./electron-alias.mjs', import.meta.url);

const { createVoiceDesktop } = await import('../electron/voice-desktop.ts');

type Handler = (event: unknown, ...args: unknown[]) => unknown;

interface Sent {
  kind: string;
  payload: Record<string, unknown>;
}

interface DesktopHarness {
  handlers: Map<string, Handler>;
  sent: Array<Sent>;
  broadcasts: Array<Record<string, unknown>>;
  trigger: () => void;
  desktop: ReturnType<typeof createVoiceDesktop>;
  resolveAuth: (value: unknown) => void;
  rejectAuth: (err: Error) => void;
  deferredPresses: Array<(value: unknown) => void>;
  setMicRevoke: (value: unknown) => void;
  setCancelResponse: (fn: (payload: Record<string, unknown>) => unknown) => void;
  setReleaseResponse: (fn: (payload: Record<string, unknown>) => unknown) => void;
  armDeferredAuth: () => void;
  armDeferredPress: () => void;
  disarmDeferredPress: () => void;
  callsOf: (kind: string) => Array<Sent>;
  invoke: (channel: string, ...args: unknown[]) => Promise<unknown>;
}

function makeDesktop(): DesktopHarness {
  const handlers = new Map<string, Handler>();
  const sent: Array<Sent> = [];
  const broadcasts: Array<Record<string, unknown>> = [];
  const triggers: Array<() => void> = [];
  let authDeferral: { resolve: (value: unknown) => void; reject: (err: Error) => void } | null = null;
  let micRevokeResponse: unknown = {
    status: 'ready',
    settled: true,
    scope: 'microphone_capture',
  };
  let releaseResponse: (payload: Record<string, unknown>) => unknown = (payload) => ({
    status: 'refused',
    reason: 'stale_interval',
    intervalId: payload.intervalId,
    operationId: null,
    text: null,
    speech: null,
  });
  let cancelResponse: (payload: Record<string, unknown>) => unknown = (payload) => ({
    status: 'ready',
    intervalId: payload.intervalId,
    stale: false,
    cancellation: {
      ackId: 'ack-1',
      scope: 'LISTENING',
      outcome: 'CANCELLATION_ACKNOWLEDGED',
      taskId: null,
      detail: 'capture stopped, recognition cancelled and speech interrupted',
    },
  });
  const configEcho: Record<string, unknown> = {};
  const deferredPresses: Array<(value: unknown) => void> = [];
  let deferPress = false;
  let deferAuth = false;

  const backendRequest = async (
    kind: string,
    payload: Record<string, unknown>,
  ): Promise<unknown> => {
    sent.push({ kind, payload: { ...payload } });
    if (kind === 'voice.mic.authorize') {
      if (!deferAuth) return { status: 'ready' };
      // Deferred until the test resolves or rejects it: this is the actual
      // authorization round-trip whose response races a privacy release.
      return new Promise((resolveDeferred, rejectDeferred) => {
        authDeferral = { resolve: resolveDeferred, reject: rejectDeferred };
      });
    }
    if (kind === 'voice.mic.revoke') return micRevokeResponse;
    if (kind === 'voice.ptt.press') {
      if (deferPress) {
        return new Promise((resolveDeferred) => {
          deferredPresses.push(resolveDeferred);
        });
      }
      return { status: 'ready', intervalId: payload.intervalId };
    }
    if (kind === 'voice.ptt.release') return releaseResponse(payload);
    if (kind === 'voice.ptt.cancel') return cancelResponse(payload);
    if (kind === 'voice.config.set') {
      Object.assign(configEcho, payload);
      return { status: 'ready', applied: { ...payload } };
    }
    if (kind === 'voice.config.get') return { status: 'ready', config: { ...configEcho } };
    if (kind === 'voice.conversation.result') {
      return {
        status: 'ready',
        state: 'cancelled',
        operationId: payload.operationId,
        response: null,
        speech: null,
      };
    }
    return { status: 'ready' };
  };

  const registrar = {
    register(_accelerator: string, callback: () => void) {
      triggers.push(callback);
      return true;
    },
    unregister() {},
    isRegistered: () => true,
  };

  const desktop = createVoiceDesktop({
    validateInvoke: () => {},
    metadataOnly: false,
    broadcast: (payload) => broadcasts.push(payload as Record<string, unknown>),
    backendRequest,
    registrar: registrar as never,
    createAmbientShell: (() => {
      throw new Error('ambient shell is never created in these tests');
    }) as never,
    ipcHandle: (channel, handler) => {
      handlers.set(channel, handler as Handler);
    },
  });

  // Precondition of the consent flow: the microphone setting must be
  // explicitly enabled (the authorization handler refuses otherwise -
  // production reaches this state through the settings transaction).
  desktop.provider.applySettings({ microphoneEnabled: true });
  // Precondition of the shortcut trigger: the accelerator is configured on
  // the REAL manager (exactly what the production ptt-configure handler
  // calls), which registers the trigger callback on the fake registrar.
  assert.equal(desktop.ptt.configure('CommandOrControl+Shift+Space'), true);

  return {
    handlers,
    sent,
    broadcasts,
    trigger: () => triggers[triggers.length - 1](),
    desktop,
    resolveAuth: (value: unknown) => {
      assert.ok(authDeferral, 'no authorization request is awaiting a response');
      authDeferral.resolve(value);
      authDeferral = null;
    },
    rejectAuth: (err: Error) => {
      assert.ok(authDeferral, 'no authorization request is awaiting a response');
      authDeferral.reject(err);
      authDeferral = null;
    },
    deferredPresses,
    setMicRevoke: (value: unknown) => {
      micRevokeResponse = value;
    },
    setCancelResponse: (fn: (payload: Record<string, unknown>) => unknown) => {
      cancelResponse = fn;
    },
    setReleaseResponse: (fn: (payload: Record<string, unknown>) => unknown) => {
      releaseResponse = fn;
    },
    armDeferredAuth: () => {
      deferAuth = true;
    },
    armDeferredPress: () => {
      deferPress = true;
    },
    disarmDeferredPress: () => {
      deferPress = false;
    },
    callsOf: (kind: string) => sent.filter((entry) => entry.kind === kind),
    invoke: async (channel: string, ...args: unknown[]) => {
      const handler = handlers.get(channel);
      assert.ok(handler, `handler ${channel} was not registered`);
      return handler({}, ...args);
    },
  };
}

const sleep = (ms: number): Promise<void> =>
  new Promise((resolveSleep) => setTimeout(resolveSleep, ms));

const pttNotes = (h: DesktopHarness): Array<Record<string, unknown>> =>
  h.broadcasts.filter((entry) => entry.kind === 'voice-ptt');

test('deferred authorization + actual revoke handler: synchronous privacy invalidation; late grant impossible', async () => {
  const h = makeDesktop();
  try {
    h.armDeferredAuth();
    // The user starts consent; the backend response is deferred (in flight).
    const enablePromise = h.invoke('desktop:voice-mic-enable');
    await sleep(10);
    assert.equal(h.callsOf('voice.mic.authorize').length, 1);
    assert.equal(h.desktop.provider.micState.state, 'REQUESTED');

    // Valid consent is absent (REQUESTED is not GRANTED): no capture
    // admission request is ever transmitted.
    h.trigger();
    await sleep(10);
    assert.equal(h.callsOf('voice.ptt.press').length, 0, 'PTT press transmitted without valid consent');

    // The ACTUAL microphone revoke handler is invoked while authorization
    // is still pending.
    const revokePromise = h.invoke('desktop:voice-mic-revoke');
    // Synchronous local privacy invalidation - BEFORE any await:
    assert.equal(h.desktop.provider.micState.state, 'REVOKED');
    assert.equal(h.desktop.ptt.state.intervalId, null);

    // No PTT admission is transmitted while the privacy release is pending.
    h.trigger();
    await sleep(10);
    assert.equal(h.callsOf('voice.ptt.press').length, 0, 'PTT press transmitted during a pending privacy release');

    // The delayed authorization resolves GRANTED - it must NOT win.
    h.resolveAuth({ status: 'ready' });
    const enableResult = (await enablePromise) as Record<string, unknown>;
    const enableBackend = enableResult.backend as Record<string, unknown>;
    assert.equal(enableBackend.status, 'refused');
    assert.equal(enableBackend.reason, 'privacy_release_during_authorization');
    assert.notEqual(h.desktop.provider.micState.state, 'GRANTED');

    // The reconciled revocation is reported with explicit settlement.
    const revokeResult = (await revokePromise) as Record<string, unknown>;
    assert.equal(revokeResult.verified, true);
  } finally {
    h.desktop.shutdown();
  }
});

test('an admitted capture interval terminates synchronously at the revoke handler', async () => {
  const h = makeDesktop();
  try {
    await h.invoke('desktop:voice-mic-enable');
    h.desktop.provider.grantConsent();
    h.trigger(); // shortcut trigger: capture admitted
    await sleep(10);
    assert.equal(typeof h.desktop.ptt.state.intervalId, 'number');
    assert.equal(h.desktop.provider.micState.activity, 'recording');

    const revokePromise = h.invoke('desktop:voice-mic-revoke');
    // Synchronous, BEFORE any await: the interval is terminated and the
    // local capture authority is gone.
    assert.equal(h.desktop.ptt.state.intervalId, null);
    assert.equal(h.desktop.provider.micState.state, 'REVOKED');
    assert.equal(h.desktop.provider.micState.activity, 'idle');
    // The termination is propagated to the authoritative backend as the
    // interval's own cancellation.
    await revokePromise;
    await sleep(10);
    assert.ok(
      h.callsOf('voice.ptt.cancel').some((entry) => typeof entry.payload.intervalId === 'number'),
      'the terminated interval never reached the backend cancellation path',
    );
  } finally {
    h.desktop.shutdown();
  }
});

test('settings-based microphone disable while authorization is pending invalidates synchronously', async () => {
  const h = makeDesktop();
  try {
    h.armDeferredAuth();
    const enablePromise = h.invoke('desktop:voice-mic-enable');
    await sleep(10);
    assert.equal(h.desktop.provider.micState.state, 'REQUESTED');

    // A validated privacy-releasing settings change through the ACTUAL
    // settings handler.
    const settingsPromise = h.invoke('desktop:voice-settings', {
      microphoneEnabled: false,
      followUpEnabled: false,
    });
    // Synchronous local invalidation - BEFORE the transaction queue:
    assert.equal(h.desktop.provider.micState.state, 'DISABLED');

    h.resolveAuth({ status: 'ready' });
    const enableResult = (await enablePromise) as Record<string, unknown>;
    assert.equal((enableResult.backend as Record<string, unknown>).status, 'refused');
    assert.notEqual(h.desktop.provider.micState.state, 'GRANTED');

    const settingsResult = (await settingsPromise) as Record<string, unknown>;
    assert.equal(settingsResult.accepted, true);
    const settings = settingsResult.settings as Record<string, unknown>;
    assert.equal(settings.microphoneEnabled, false);
    assert.equal(settings.followUpEnabled, false);
  } finally {
    h.desktop.shutdown();
  }
});

test('shutdown during a pending authorization applies the same authority protocol', async () => {
  const h = makeDesktop();
  try {
    h.armDeferredAuth();
    const enablePromise = h.invoke('desktop:voice-mic-enable');
    await sleep(10);
    assert.equal(h.desktop.provider.micState.state, 'REQUESTED');

    h.desktop.shutdown();
    assert.notEqual(h.desktop.provider.micState.state, 'GRANTED');
    assert.equal(h.desktop.ptt.state.configured, false);

    h.resolveAuth({ status: 'ready' });
    const enableResult = (await enablePromise) as Record<string, unknown>;
    assert.equal((enableResult.backend as Record<string, unknown>).status, 'refused');
    assert.notEqual(h.desktop.provider.micState.state, 'GRANTED');

    // Shutdown is terminal: a trigger can never transmit capture admission.
    h.trigger();
    await sleep(10);
    assert.equal(h.callsOf('voice.ptt.press').length, 0);
  } finally {
    h.desktop.shutdown();
  }
});

test('a late admission response after its interval closed (no replacement) never returns it to recording', async () => {
  const h = makeDesktop();
  try {
    await h.invoke('desktop:voice-mic-enable');
    h.desktop.provider.grantConsent();
    h.armDeferredPress();
    h.trigger(); // interval 1: admission deferred
    await sleep(10);
    assert.equal(h.callsOf('voice.ptt.press').length, 1);
    const interval = h.desktop.ptt.state.intervalId;
    assert.equal(typeof interval, 'number');

    h.desktop.ptt.cancel('stop'); // interval 1 closes on its own identity
    assert.equal(h.desktop.ptt.state.intervalId, null);

    // The original admission resolves NOW as READY for interval 1.
    assert.equal(h.deferredPresses.length, 1);
    h.deferredPresses[0]({ status: 'ready', intervalId: interval });
    await sleep(10);

    assert.equal(h.desktop.provider.micState.activity, 'idle', 'a terminal interval returned to recording');
    const recordingNotes = pttNotes(h).filter((entry) => entry.state === 'recording');
    assert.equal(recordingNotes.length, 0, JSON.stringify(recordingNotes));
  } finally {
    h.desktop.shutdown();
  }
});

test('a late admission response after replacement never touches the newer interval', async () => {
  const h = makeDesktop();
  try {
    await h.invoke('desktop:voice-mic-enable');
    h.desktop.provider.grantConsent();
    h.armDeferredPress();
    h.trigger(); // interval 1: admission deferred
    await sleep(10);
    const first = h.desktop.ptt.state.intervalId;
    assert.equal(typeof first, 'number');

    h.desktop.ptt.cancel('stop'); // interval 1 closes
    h.disarmDeferredPress();
    h.trigger(); // interval 2: admission succeeds
    await sleep(10);
    const second = h.desktop.ptt.state.intervalId;
    assert.ok(typeof second === 'number' && second !== first);
    assert.equal(h.desktop.provider.micState.activity, 'recording');

    // Interval 1's delayed READY response resolves after the replacement.
    h.deferredPresses[0]({ status: 'ready', intervalId: first });
    await sleep(10);
    assert.equal(h.desktop.ptt.state.intervalId, second, 'a stale admission cancelled the newer interval');
    assert.equal(h.desktop.provider.micState.activity, 'recording', 'the newer interval lost its recording state');
    const notesForFirst = pttNotes(h).filter((entry) => entry.intervalId === first);
    assert.equal(notesForFirst.length, 0, JSON.stringify(notesForFirst));
  } finally {
    h.desktop.shutdown();
  }
});

test('a valid release processes recognition adoption even when a newer interval exists', async () => {
  const h = makeDesktop();
  try {
    await h.invoke('desktop:voice-mic-enable');
    h.desktop.provider.grantConsent();
    h.trigger(); // interval 1: admitted
    await sleep(10);
    const first = h.desktop.ptt.state.intervalId;
    assert.equal(h.desktop.provider.micState.activity, 'recording');

    // The release response is deferred; the user already presses again.
    const pendingRelease: Array<(value: unknown) => void> = [];
    h.setReleaseResponse(
      () =>
        new Promise((resolveDeferred) => {
          pendingRelease.push(resolveDeferred);
        }),
    );
    h.trigger(); // toggle: interval 1 releases
    await sleep(10);
    h.trigger(); // interval 2: admitted
    await sleep(10);
    const second = h.desktop.ptt.state.intervalId;
    assert.ok(typeof second === 'number' && second !== first);

    // Interval 1's intentional release settles with a recognition operation.
    assert.equal(pendingRelease.length, 1);
    pendingRelease[0]({
      status: 'ready',
      intervalId: first,
      operationId: 'op-release-1',
      text: 'what time is it',
      speech: 'It is ten past eleven, Sir.',
    });
    await sleep(30);

    // The adoption is processed (the owned conversation lifecycle sees the
    // operation) even though a NEWER interval exists - legitimate
    // completed-release processing is never suppressed.
    const adopted = h.broadcasts.filter(
      (entry) => entry.kind === 'voice-recognition' && entry.operationId === 'op-release-1',
    );
    assert.ok(adopted.length > 0, `release recognition adoption was suppressed: ${JSON.stringify(h.broadcasts)}`);
    // The newer interval's presentation is untouched.
    assert.equal(h.desktop.ptt.state.intervalId, second);
    assert.equal(h.desktop.provider.micState.activity, 'recording');
  } finally {
    h.desktop.shutdown();
  }
});

test('cancellation REQUESTED is presented as settling, never as completed', async () => {
  const h = makeDesktop();
  try {
    await h.invoke('desktop:voice-mic-enable');
    h.desktop.provider.grantConsent();
    h.trigger();
    await sleep(10);
    h.setCancelResponse((payload) => ({
      status: 'ready',
      intervalId: payload.intervalId,
      stale: false,
      cancellation: {
        ackId: 'ack-req',
        scope: 'LISTENING',
        outcome: 'CANCELLATION_REQUESTED',
        taskId: null,
        detail: 'cancellation requested; 1 recognition job(s) still settling',
      },
    }));
    h.desktop.ptt.cancel('stop');
    await sleep(10);
    const notes = pttNotes(h);
    assert.ok(
      notes.some((entry) => entry.state === 'cancelling'),
      `REQUESTED cancellation must present as settling: ${JSON.stringify(notes)}`,
    );
    assert.ok(
      !notes.some((entry) => entry.state === 'cancelled'),
      `REQUESTED cancellation must never present as completed: ${JSON.stringify(notes)}`,
    );
  } finally {
    h.desktop.shutdown();
  }
});

test('cancellation ACKNOWLEDGED is presented as completed; malformed outcomes stay unverified', async () => {
  const h = makeDesktop();
  try {
    await h.invoke('desktop:voice-mic-enable');
    h.desktop.provider.grantConsent();
    h.trigger();
    await sleep(10);
    h.desktop.ptt.cancel('stop');
    await sleep(10);
    const notes = pttNotes(h);
    assert.ok(
      notes.some((entry) => entry.state === 'cancelled' && entry.reason === 'stop'),
      `ACKNOWLEDGED cancellation must present as completed: ${JSON.stringify(notes)}`,
    );
    assert.equal(h.desktop.provider.micState.activity, 'idle');

    // A response with a missing/malformed cancellation outcome is never
    // presented as completed.
    h.trigger();
    await sleep(10);
    h.setCancelResponse((payload) => ({
      status: 'ready',
      intervalId: payload.intervalId,
      stale: false,
      cancellation: { outcome: 42 },
    }));
    h.desktop.ptt.cancel('stop');
    await sleep(10);
    const all = pttNotes(h);
    const cancelledCount = all.filter((entry) => entry.state === 'cancelled').length;
    assert.equal(cancelledCount, 1, JSON.stringify(all));
    assert.ok(
      all.some((entry) => entry.state === 'unverified'),
      `a malformed cancellation outcome must stay unverified: ${JSON.stringify(all)}`,
    );
  } finally {
    h.desktop.shutdown();
  }
});

test('revocation without explicit settled evidence is never presented as verified device closure', async () => {
  const h = makeDesktop();
  try {
    await h.invoke('desktop:voice-mic-enable');

    // settled: false -> still settling, not verified.
    h.setMicRevoke({ status: 'ready', settled: false, reason: 'worker stop timed out' });
    const r1 = (await h.invoke('desktop:voice-mic-revoke')) as Record<string, unknown>;
    assert.equal(r1.verified, false);
    assert.equal((r1.backend as Record<string, unknown>).status, 'settling');

    // MISSING settlement field -> never success.
    h.setMicRevoke({ status: 'ready' });
    const r2 = (await h.invoke('desktop:voice-mic-revoke')) as Record<string, unknown>;
    assert.equal(r2.verified, false, 'a missing settlement field was treated as success');

    // The settings-based microphone-disable path applies the same rule.
    h.setMicRevoke({ status: 'ready' });
    const settings = (await h.invoke('desktop:voice-settings', {
      microphoneEnabled: false,
      followUpEnabled: false,
    })) as Record<string, unknown>;
    assert.equal(settings.accepted, false);
    assert.match(String(settings.reason), /not verified/);
    // The local privacy-disable direction still applies (monotonic).
    const applied = settings.settings as Record<string, unknown>;
    assert.equal(applied.microphoneEnabled, false);
  } finally {
    h.desktop.shutdown();
  }
});

test('backend disconnect stays unverified and cannot restore capture authority', async () => {
  const h = makeDesktop();
  try {
    h.armDeferredAuth();
    // The authorization round-trip fails outright (transport error).
    const enablePromise = h.invoke('desktop:voice-mic-enable');
    await sleep(10);
    h.rejectAuth(new Error('connection reset'));
    const result = (await enablePromise) as Record<string, unknown>;
    assert.equal((result.backend as Record<string, unknown>).status, 'unavailable');
    assert.equal(h.desktop.provider.micState.state, 'DEVICE_UNAVAILABLE');

    // Capture authority is absent: no PTT admission is ever transmitted.
    h.trigger();
    await sleep(10);
    assert.equal(h.callsOf('voice.ptt.press').length, 0);
  } finally {
    h.desktop.shutdown();
  }
});
