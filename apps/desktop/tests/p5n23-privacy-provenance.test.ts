/**
 * P5-N23 (P0-1 + P1): immutable operation-bound microphone provenance and
 * non-vacuous presentation coverage.
 *
 * The mandatory actual-IPC race: grant -> admit recognition (deferred
 * conversation.result) -> revoke -> snapshot denied -> fresh grant ->
 * resolve the OLD deferred response -> no old broadcast, no old snapshot.
 * Plus: initial generating-state provenance, overlapping typed/recognition
 * collectors, shutdown, disablement, delayed snapshot retrieval, and the
 * real registered PTT callback through admission and authenticated release.
 *
 * The tests invoke the ACTUAL desktop IPC closures exactly as the
 * renderer/Summon surfaces reach them (trusted `ipcHandle` seam).
 */
import { register } from 'node:module';
import assert from 'node:assert/strict';
import test from 'node:test';

register('./electron-alias.mjs', import.meta.url);
const { createVoiceDesktop } = await import('../electron/voice-desktop.ts');

type Handler = (event: unknown, ...args: unknown[]) => unknown;

const goodHealth = {
  microphone: 'DISABLED',
  lifecycle: 'DISABLED',
  components: [
    { component: 'wake_word.disabled', state: 'UNAVAILABLE', kind: 'runtime' },
    { component: 'microphone.sounddevice', state: 'AVAILABLE', kind: 'microphone' },
  ],
};

function harness() {
  const handlers = new Map<string, Handler>();
  const sent: Array<{ kind: string; payload: Record<string, unknown> }> = [];
  const broadcasts: Array<Record<string, unknown>> = [];
  const config: Record<string, unknown> = {
    wakePhrase: 'Hey Aether',
    followUpEnabled: false,
    followUpWindowSeconds: 6,
    resourcePolicy: 'balanced',
    quietMode: false,
    doNotDisturb: false,
  };
  type Defer = { consume: () => Promise<unknown>; resolve: (v: unknown) => void };
  const defers = new Map<string, Array<Defer>>();
  let registered = '';
  let shortcutCallback: (() => void) | null = null;

  const maybeDefer = (kind: string): Promise<unknown> | null => {
    const queue = defers.get(kind);
    if (queue !== undefined && queue.length > 0) {
      return queue.shift()!.consume();
    }
    return null;
  };

  const desktop = createVoiceDesktop({
    metadataOnly: false,
    pttOnlyDeviceSelector: 'Microphone (Realtek(R) Audio), MME',
    validateInvoke: () => {},
    broadcast: (payload: unknown) => {
      broadcasts.push(payload as Record<string, unknown>);
    },
    registrar: {
      register(accelerator: string, callback: () => void) {
        registered = accelerator;
        shortcutCallback = callback;
        return true;
      },
      unregister(accelerator: string) {
        if (registered === accelerator) {
          registered = '';
          shortcutCallback = null;
        }
      },
      isRegistered(accelerator: string) {
        return registered === accelerator;
      },
    },
    createAmbientShell: () => {
      throw new Error('No ambient window required');
    },
    ipcHandle: (channel: string, handler: Handler) => {
      handlers.set(channel, handler);
    },
    backendRequest: async (kind: string, payload: Record<string, unknown>) => {
      if (process.env.P5N23_DEBUG) console.log('BR', kind, JSON.stringify(payload).slice(0, 60));
      sent.push({ kind, payload: { ...payload } });
      const deferred = maybeDefer(kind);
      if (deferred !== null) return deferred;
      switch (kind) {
        case 'voice.config.get':
          return { status: 'ready', config: { ...config } };
        case 'voice.config.set':
          Object.assign(config, payload);
          return { status: 'ready', applied: { ...payload } };
        case 'voice.health':
          return goodHealth;
        case 'voice.mic.authorize':
          return {
            status: 'ready',
            state: 'GRANTED',
            scope: 'microphone_capture',
            sessionId: 'test-session',
          };
        case 'voice.mic.revoke':
          return { status: 'ready', state: 'DISABLED', settled: true, scope: 'microphone_capture' };
        case 'voice.ptt.press':
          return { status: 'ready', state: 'TRANSCRIBING', intervalId: payload.intervalId };
        case 'voice.ptt.cancel':
        case 'voice.conversation.cancel':
          return { status: 'ready' };
        case 'voice.conversation.resume':
          return { status: 'ready', session_id: 'test-session' };
        case 'voice.ptt.release':
          return {
            status: 'ready',
            processing: true,
            intervalId: payload.intervalId,
            operationId: 'recog-op-1',
            text: 'bound transcript',
            speech: null,
          };
        case 'voice.request.submit':
          return { status: 'ready', operationId: 'typed-op', state: 'pending' };
        case 'voice.conversation.status':
        case 'voice.conversation.result': {
          const operationId = String(payload.operationId ?? '');
          return {
            status: 'ready',
            state: 'completed',
            operationId,
            text: operationId,
            response: `answer for ${operationId}`,
            route: null,
            speech: null,
            responsePending: false,
          };
        }
        default:
          throw new Error(`Unexpected backend request: ${kind}`);
      }
    },
  });

  return {
    desktop,
    handlers,
    broadcasts,
    sent,
    get shortcut() {
      return shortcutCallback;
    },
    deferNext(kind: string) {
      // Retroactive: resolving before the call is consumed settles it on
      // arrival, so the race is deterministic regardless of await depth.
      let resolver: ((v: unknown) => void) | null = null;
      let settled = false;
      let value: unknown;
      const promise = new Promise<unknown>((resolve) => {
        resolver = resolve;
      });
      const entry: Defer = {
        consume: () => {
          if (settled) return Promise.resolve(value);
          return promise;
        },
        resolve: (v: unknown) => {
          settled = true;
          value = v;
          resolver?.(v);
        },
      };
      const queue = defers.get(kind) ?? [];
      queue.push(entry);
      defers.set(kind, queue);
      return entry;
    },
    invoke: (channel: string, ...args: unknown[]) => {
      const handler = handlers.get(channel);
      assert.ok(handler, `handler registered: ${channel}`);
      return handler({}, ...args);
    },
  };
}

type Harness = ReturnType<typeof harness>;

const tick = async (): Promise<void> => {
  await new Promise((resolve) => setTimeout(resolve, 0));
  await new Promise((resolve) => setImmediate(resolve));
};

async function grant(h: Harness): Promise<void> {
  const settings = await h.invoke('desktop:voice-settings', {
    microphoneEnabled: true,
    pushToTalkEnabled: true,
    pushToTalkShortcut: 'CommandOrControl+Shift+Space',
    wakeWordEnabled: false,
    followUpEnabled: false,
  });
  assert.equal(settings.accepted, true, JSON.stringify(settings).slice(0, 400));
  const enable = await h.invoke('desktop:voice-mic-enable');
  assert.equal(enable.state, 'GRANTED');
}

const completedRecord = (operationId: string) => ({
  status: 'ready',
  state: 'completed',
  operationId,
  text: operationId,
  response: `answer for ${operationId}`,
  route: null,
  speech: null,
  responsePending: false,
});

function recognitionBroadcasts(h: Harness, operationId: string): Record<string, unknown>[] {
  return h.broadcasts.filter(
    (b) => b.kind === 'voice-recognition' && b.operationId === operationId,
  );
}

test('P0-1 mandatory repro: deferred old-generation recognition is never rehabilitated', async () => {
  const h = harness();
  await grant(h); // generation 1

  // Admit the microphone recognition operation and HOLD its actual
  // conversation.result response (the deferred race the review reproduced).
  const deferred = h.deferNext('voice.conversation.result');
  const adoption = h.desktop.conversationOps.adoptForRecognition('old-mic-op', {
    text: 'old generation transcript',
  });
  await tick();

  // The INITIAL generating view is microphone-derived and bound to
  // generation 1 (the review's first reproduction step).
  const snap1 = await h.invoke('desktop:voice-recognition-snapshot');
  assert.equal(snap1.view?.state, 'generating');
  assert.equal(snap1.provenance, 'voice-microphone');
  assert.equal(snap1.operationId, 'old-mic-op');
  const generation1 = snap1.privacyGeneration;

  // Revoke: generation 2 - the generating view is invalidated immediately.
  await h.invoke('desktop:voice-mic-revoke');
  const snap2 = await h.invoke('desktop:voice-recognition-snapshot');
  assert.equal(snap2.view, null, 'revoked: the generating microphone view is gone');

  // Fresh consent: generation 3 - old operations are NOT rehabilitated.
  await grant(h);
  const snap3 = await h.invoke('desktop:voice-recognition-snapshot');
  assert.equal(snap3.view, null, 'fresh consent cannot recover the old operation');

  // Resolve the ORIGINAL deferred response now - late completion must not
  // broadcast and must not become recoverable.
  deferred.resolve(completedRecord('old-mic-op'));
  await adoption;
  await tick();

  const completions = recognitionBroadcasts(h, 'old-mic-op').filter(
    (b) => b.state !== 'generating',
  );
  assert.deepEqual(completions, [], 'no old broadcast after the invalidated generation');
  const snap4 = await h.invoke('desktop:voice-recognition-snapshot');
  assert.equal(snap4.view, null, 'no old snapshot after late resolution');
  assert.notEqual(generation1, snap4.privacyGeneration);
});

test('P0-1: overlapping typed and recognition collectors keep independent provenance', async () => {
  const h = harness();
  await grant(h);

  // A typed submission is IN FLIGHT ...
  const typedAck = h.deferNext('voice.request.submit');
  const typedSubmission = h.desktop.conversationOps.submit('list my tasks');
  await tick();
  const snapTyped = await h.invoke('desktop:voice-recognition-snapshot');
  assert.equal(snapTyped.provenance, 'typed', 'typed loading emission is typed');

  // ... when a microphone recognition SUPERSEDES it: the two collectors
  // now overlap asynchronously and must never share provenance.
  const micDeferred = h.deferNext('voice.conversation.result');
  const micAdoption = h.desktop.conversationOps.adoptForRecognition('mic-op', {
    text: 'mic transcript',
  });
  await tick();
  const snapMic = await h.invoke('desktop:voice-recognition-snapshot');
  assert.equal(snapMic.operationId, 'mic-op');
  assert.equal(
    snapMic.provenance,
    'voice-microphone',
    'the initial generating emission is microphone-derived',
  );

  // The superseded typed collector's late acknowledgement NEVER re-emits
  // (superseded views are internal markers) and never corrupts provenance.
  typedAck.resolve({ status: 'ready', operationId: 'typed-op', state: 'pending' });
  const lateTyped = await typedSubmission;
  assert.equal(lateTyped.superseded, true);

  await h.invoke('desktop:voice-mic-revoke');
  // The in-flight microphone view is dropped at invalidation.
  const snapAfterRevoke = await h.invoke('desktop:voice-recognition-snapshot');
  assert.equal(snapAfterRevoke.view, null);

  // The parked collector's late response is DROPPED and its ownership
  // releases without any presentation - never rehabilitated.
  micDeferred.resolve(completedRecord('mic-op'));
  await micAdoption;
  await tick();
  assert.deepEqual(
    recognitionBroadcasts(h, 'mic-op').filter((b) => b.state !== 'generating'),
    [],
  );

  // Typed interaction stays FULLY FUNCTIONAL after microphone invalidation.
  const typedAfter = h.desktop.conversationOps.submit('another task list');
  await tick();
  const snapTyped2 = await h.invoke('desktop:voice-recognition-snapshot');
  assert.equal(snapTyped2.provenance, 'typed', 'typed emissions are never microphone-derived');
  assert.equal(snapTyped2.operationId, null);
  const typedAfterResult = await typedAfter;
  assert.equal(typedAfterResult.submitted, true);
  const snapFinal = await h.invoke('desktop:voice-recognition-snapshot');
  assert.equal(snapFinal.provenance, 'typed', 'the mic completion never overwrites typed recovery');
});

test('P0-1: shutdown invalidates the microphone collector and late completions', async () => {
  const h = harness();
  await grant(h);
  const deferred = h.deferNext('voice.conversation.result');
  const adoption = h.desktop.conversationOps.adoptForRecognition('shutdown-op', {
    text: 'shutdown transcript',
  });
  await tick();
  h.desktop.shutdown();
  deferred.resolve(completedRecord('shutdown-op'));
  await adoption;
  await tick();
  assert.deepEqual(recognitionBroadcasts(h, 'shutdown-op').filter((b) => b.state !== 'generating'), []);
  const snap = await h.invoke('desktop:voice-recognition-snapshot');
  assert.equal(snap.view, null);
});

test('P0-1: disablement invalidates the microphone collector and late completions', async () => {
  const h = harness();
  await grant(h);
  const deferred = h.deferNext('voice.conversation.result');
  const adoption = h.desktop.conversationOps.adoptForRecognition('disable-op', {
    text: 'disable transcript',
  });
  await tick();
  await h.invoke('desktop:voice-mic-disable');
  deferred.resolve(completedRecord('disable-op'));
  await adoption;
  await tick();
  assert.deepEqual(recognitionBroadcasts(h, 'disable-op').filter((b) => b.state !== 'generating'), []);
  const snap = await h.invoke('desktop:voice-recognition-snapshot');
  assert.equal(snap.view, null);
});

test('P1: delayed snapshot responses are revalidated before consumer adoption', async () => {
  const presentation = await import('../src/ambient-presentation');
  const accept = (presentation as Record<string, unknown>).acceptRecoveredSnapshotResponse as
    | ((delayed: unknown, fresh: unknown) => unknown)
    | undefined;
  assert.ok(
    typeof accept === 'function',
    'the dashboard/Summon consumer revalidation contract must exist',
  );
  const delayed = {
    status: 'ready',
    view: { state: 'completed', operationId: 'old-op', text: null, response: 'old answer' },
    operationId: 'old-op',
    provenance: 'voice-microphone',
    privacyGeneration: 1,
  };
  const freshInvalidated = {
    status: 'ready',
    view: null,
    operationId: null,
    provenance: 'voice-microphone',
    privacyGeneration: 3,
  };
  assert.equal(
    accept!(delayed, freshInvalidated),
    null,
    'a delayed response is never adopted after invalidation',
  );
  // P5-N24: the enforced recovery contract - a delayed response is never
  // adopted across OPERATIONS or GENERATIONS (it is stale by definition);
  // adoption follows the FRESH view only when the fresh retrieval
  // revalidates the SAME operation and privacy generation.
  const freshOtherOperation = {
    status: 'ready',
    view: { state: 'completed', operationId: 'new-op', text: null, response: 'new answer' },
    operationId: 'new-op',
    provenance: 'voice-microphone',
    privacyGeneration: 3,
  };
  assert.equal(accept!(delayed, freshOtherOperation), null, 'a cross-operation response is never adopted');
  const freshSameOperation = {
    status: 'ready',
    view: { state: 'completed', operationId: 'old-op', text: null, response: 'revalidated answer' },
    operationId: 'old-op',
    provenance: 'voice-microphone',
    privacyGeneration: 1,
  };
  const adopted = accept!(delayed, freshSameOperation) as { response?: string } | null;
  assert.equal(adopted?.response, 'revalidated answer', 'adoption follows the REVALIDATED response');
});

test('P1: real PTT callback drives admission and authenticated release with operation binding', async () => {
  const h = harness();
  await grant(h);
  const configured = await h.invoke('desktop:voice-ptt-configure', 'CommandOrControl+Shift+Space');
  assert.equal(configured.configured, true);
  assert.ok(h.shortcut, 'the ACTUAL registered PTT callback is captured');

  // Trigger 1 = press (Electron reports triggers, not key releases).
  h.shortcut!();
  await tick();
  const pressNotes = h.broadcasts.filter((b) => b.kind === 'voice-ptt' && b.state === 'recording');
  assert.equal(pressNotes.length, 1, 'capture admitted note');
  const intervalId = pressNotes[0].intervalId;
  assert.equal(typeof intervalId, 'number');
  assert.equal(pressNotes[0].operationId, null, 'no operation bound before release');

  // Trigger 2 = release: the authenticated release response binds the
  // interval to its ACTUAL recognition operation.
  h.shortcut!();
  await tick();
  const releaseNote = h.broadcasts.find(
    (b) => b.kind === 'voice-ptt' && b.operationId === 'recog-op-1',
  );
  assert.ok(releaseNote, 'the released note carries the recognition operation binding');
  assert.equal(releaseNote!.intervalId, intervalId, 'interval-to-operation binding is exact');
  const adopted = recognitionBroadcasts(h, 'recog-op-1');
  assert.ok(adopted.length > 0, 'the recognition view is adopted under the bound operation');
});

test('P1: dashboard and Summon shared consumer rejects foreign and unbound terminal events', async () => {
  const presentation = await import('../src/ambient-presentation');
  const settle = presentation.captureLineAfterTerminalRecognition as (
    line: string,
    view: Record<string, unknown>,
    tracked: string | null,
  ) => string;
  const line = 'capture released (interval 7) - processing';
  const foreignTerminal = {
    kind: 'voice-recognition',
    operationId: 'foreign-op',
    state: 'completed',
    terminal: true,
    text: null,
    response: 'foreign answer',
    speech: null,
    speechFailure: null,
    speechDetail: null,
    settlement: null,
    ackText: null,
    failure: null,
  };
  // A foreign terminal event never settles a line bound to another operation.
  assert.equal(settle(line, foreignTerminal, 'own-op'), line);
  // An UNBOUND line (a newer capture whose operation is not yet bound) is
  // never settled by ANY foreign terminal event.
  assert.equal(settle(line, foreignTerminal, null), line);
  // The line's OWN terminal settles it exactly.
  assert.equal(
    settle(line, { ...foreignTerminal, operationId: 'own-op' }, 'own-op'),
    'capture released (interval 7) - settled',
  );
});
