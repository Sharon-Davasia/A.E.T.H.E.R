/**
 * P5-N24 (P0): invalidated collector ownership settlement.
 *
 * An operation whose microphone admission authority died (revoke, disable,
 * shutdown, regrant) must release its EXACT active-operation ownership -
 * the collector never leaves an abandoned slot (isBusy() stuck true,
 * duplicate_submission forever), never resurrects an invalidated result
 * (even when its deferred transport response arrives later), and never
 * overwrites a newer operation's ownership.  Typed interaction recovers
 * after every microphone privacy change.
 *
 * Every case runs through the ACTUAL desktop IPC closures (the trusted
 * `ipcHandle` seam) with DEFERRED transport responses.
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

function harness() {
  const handlers = new Map<string, Handler>();
  const broadcasts: Array<Record<string, unknown>> = [];
  const config: Record<string, unknown> = {
    wakePhrase: 'Hey Aether',
    followUpEnabled: false,
    followUpWindowSeconds: 6,
    resourcePolicy: 'balanced',
    quietMode: false,
    doNotDisturb: false,
  };
  type Defer = {
    consume: () => Promise<unknown>;
    resolve: (v: unknown) => void;
    reject: (e: unknown) => void;
    operationId?: string;
  };
  const defers = new Map<string, Array<Defer>>();

  // Operation-aware: a pending transport response belongs to ONE operation.
  // A different operation's call on the same channel must fall through to
  // the ordinary stub instead of hijacking (or deadlocking on) the defer.
  const maybeDefer = (kind: string, payload: Record<string, unknown>): Promise<unknown> | null => {
    const queue = defers.get(kind);
    if (queue === undefined) return null;
    const index = queue.findIndex(
      (entry) => entry.operationId === undefined || entry.operationId === payload.operationId,
    );
    if (index === -1) return null;
    return queue.splice(index, 1)[0].consume();
  };

  const desktop = createVoiceDesktop({
    metadataOnly: false,
    pttOnlyDeviceSelector: 'Microphone (Realtek(R) Audio), MME',
    validateInvoke: () => {},
    broadcast: (payload: unknown) => {
      broadcasts.push(payload as Record<string, unknown>);
    },
    registrar: {
      register: () => true,
      unregister: () => {},
      isRegistered: () => false,
    },
    createAmbientShell: () => {
      throw new Error('No ambient window required');
    },
    ipcHandle: (channel: string, handler: Handler) => {
      handlers.set(channel, handler);
    },
    backendRequest: async (kind: string, payload: Record<string, unknown>) => {
      const deferred = maybeDefer(kind, payload);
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
        case 'voice.ptt.cancel':
        case 'voice.conversation.cancel':
          return { status: 'ready' };
        case 'voice.conversation.resume':
          return { status: 'ready', session_id: 'test-session' };
        case 'voice.request.submit':
          return { status: 'ready', responsePending: true, operationId: 'typed-op' };
        case 'voice.conversation.status':
        case 'voice.conversation.result': {
          const operationId = String(payload.operationId ?? '');
          return completedRecord(operationId);
        }
        default:
          throw new Error(`Unexpected backend request: ${kind}`);
      }
    },
  });

  return {
    desktop,
    broadcasts,
    deferNext(kind: string, operationId?: string) {
      let resolveFn: ((v: unknown) => void) | null = null;
      let rejectFn: ((e: unknown) => void) | null = null;
      let settled = false;
      let value: unknown;
      let error: unknown;
      let rejected = false;
      const promise = new Promise<unknown>((resolve, reject) => {
        resolveFn = resolve;
        rejectFn = reject;
      });
      // Pre-attached sink: a retroactive reject before the transport call
      // consumes the entry is a REAL transport rejection for the consumer,
      // but never an unhandled rejection at the harness level.
      promise.catch(() => {});
      const entry: Defer = {
        operationId,
        consume: () => {
          if (settled) return rejected ? Promise.reject(error) : Promise.resolve(value);
          return promise;
        },
        resolve: (v: unknown) => {
          settled = true;
          value = v;
          resolveFn?.(v);
        },
        reject: (e: unknown) => {
          settled = true;
          rejected = true;
          error = e;
          rejectFn?.(e);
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

/** Typed submission through the ACTUAL summon IPC handler. */
async function typedSubmit(h: Harness, text: string): Promise<Record<string, unknown>> {
  return (await h.invoke('desktop:voice-summon-submit', text)) as Record<string, unknown>;
}

function recognitionBroadcasts(h: Harness, operationId: string): Record<string, unknown>[] {
  return h.broadcasts.filter(
    (b) => b.kind === 'voice-recognition' && b.operationId === operationId,
  );
}

async function assertTypedRecovers(h: Harness): Promise<void> {
  const reply = await typedSubmit(h, 'list my tasks');
  assert.notEqual(reply.reason, 'duplicate_submission', `typed submission refused: ${JSON.stringify(reply)}`);
  const view = ((reply.view ?? reply) as Record<string, unknown>);
  assert.equal(view.state, 'completed', JSON.stringify(reply).slice(0, 300));
  assert.equal(view.response, 'answer for typed-op');
}

test('P0 repro: pending reply after revoke and regrant settles ownership (the exact reproducer)', async () => {
  const h = harness();
  await grant(h); // generation 1

  // 2-3. Adopt a microphone recognition; HOLD its actual conversation.result.
  const deferred = h.deferNext('voice.conversation.result', 'mic-op-1')
  const adoption = h.desktop.conversationOps.adoptForRecognition('mic-op-1', {
    text: 'microphone transcript',
  });
  await tick();

  // 4. Revoke microphone authority.  5. Grant fresh authority.
  await h.invoke('desktop:voice-mic-revoke');
  await grant(h);

  // 6. Resolve the ORIGINAL deferred response with a PENDING reply.
  deferred.resolve({
    status: 'ready',
    state: 'pending',
    operationId: 'mic-op-1',
    response: null,
    speech: null,
    responsePending: true,
  });
  const result = await adoption;

  // 7. The invalidated collector returns the internal superseded marker -
  //    never a presentable completion.
  assert.equal(result.failure, 'superseded', JSON.stringify(result).slice(0, 300));
  // 8. NO abandoned active-operation slot.
  assert.equal(h.desktop.conversationOps.isBusy(), false, 'invalidated collector released its ownership');
  // 9. A subsequent typed submission is NOT refused.
  await assertTypedRecovers(h);
});

test('P0: pending reply after revoke settles ownership and typed interaction recovers', async () => {
  const h = harness();
  await grant(h);
  const deferred = h.deferNext('voice.conversation.result', 'mic-op-2')
  const adoption = h.desktop.conversationOps.adoptForRecognition('mic-op-2', {
    text: 'microphone transcript',
  });
  await tick();
  await h.invoke('desktop:voice-mic-revoke');
  deferred.resolve({
    status: 'ready',
    state: 'pending',
    operationId: 'mic-op-2',
    response: null,
    speech: null,
    responsePending: true,
  });
  const result = await adoption;
  assert.equal(result.failure, 'superseded');
  assert.equal(h.desktop.conversationOps.isBusy(), false);
  await assertTypedRecovers(h);
});

test('P0: invalidation during the polling sleep releases ownership immediately', async () => {
  const h = harness();
  await grant(h);
  const deferred = h.deferNext('voice.conversation.result', 'mic-op-3')
  const adoption = h.desktop.conversationOps.adoptForRecognition('mic-op-3', {
    text: 'microphone transcript',
  });
  await tick();
  // The collector is inside its polling sleep; invalidation settles the
  // ownership SYNCHRONOUSLY so typed interaction recovers at once.
  await h.invoke('desktop:voice-mic-revoke');
  assert.equal(h.desktop.conversationOps.isBusy(), false, 'slot released synchronously at invalidation');
  await assertTypedRecovers(h);
  deferred.resolve(completedRecord('mic-op-3'));
  const result = await adoption;
  assert.equal(result.failure, 'superseded');
});

test('P0: disable during the polling sleep releases ownership immediately', async () => {
  const h = harness();
  await grant(h);
  const deferred = h.deferNext('voice.conversation.result', 'mic-op-4')
  const adoption = h.desktop.conversationOps.adoptForRecognition('mic-op-4', {
    text: 'microphone transcript',
  });
  await tick();
  await h.invoke('desktop:voice-mic-disable');
  assert.equal(h.desktop.conversationOps.isBusy(), false);
  await assertTypedRecovers(h);
  deferred.resolve(completedRecord('mic-op-4'));
  const result = await adoption;
  assert.equal(result.failure, 'superseded');
});

test('P0: transport rejection after invalidation never resurrects and frees the slot', async () => {
  const h = harness();
  await grant(h);
  const deferred = h.deferNext('voice.conversation.result', 'mic-op-5')
  const adoption = h.desktop.conversationOps.adoptForRecognition('mic-op-5', {
    text: 'microphone transcript',
  });
  await tick();
  await h.invoke('desktop:voice-mic-revoke');
  deferred.reject(new Error('transport failed'));
  const result = await adoption;
  assert.equal(result.failure, 'superseded');
  assert.equal(h.desktop.conversationOps.isBusy(), false);
  assert.deepEqual(recognitionBroadcasts(h, 'mic-op-5').filter((b) => b.state !== 'generating'), []);
  await assertTypedRecovers(h);
});

test('P0: invalidation while speech is still settling stops presentation and settles ownership', async () => {
  const h = harness();
  await grant(h);
  // The text result completed while its speech outcome is still settling.
  const deferred = h.deferNext('voice.conversation.result', 'mic-op-6')
  const adoption = h.desktop.conversationOps.adoptForRecognition('mic-op-6', {
    text: 'microphone transcript',
  });
  deferred.resolve({
    status: 'ready',
    state: 'completed',
    operationId: 'mic-op-6',
    text: 'microphone transcript',
    response: 'Sir, the answer.',
    route: null,
    speech: { stage: 'synthesizing', outcome: 'pending', failure: null, detail: null },
    responsePending: false,
  });
  // Wait for the (legitimate) in-flight completion presentation.
  const started = Date.now();
  while (recognitionBroadcasts(h, 'mic-op-6').length === 0 && Date.now() - started < 5_000) {
    await tick();
  }
  const beforeInvalidate = recognitionBroadcasts(h, 'mic-op-6').length;
  assert.ok(beforeInvalidate > 0, 'the in-flight presentation happened before invalidation');

  // Invalidated while the speech outcome is still settling: no further
  // presentation, ownership settled, typed recovers.
  await h.invoke('desktop:voice-mic-revoke');
  const result = await adoption;
  assert.equal(result.failure, 'superseded');
  assert.equal(
    recognitionBroadcasts(h, 'mic-op-6').length,
    beforeInvalidate,
    'no presentation after invalidation',
  );
  assert.equal(h.desktop.conversationOps.isBusy(), false);
  await assertTypedRecovers(h);
});

test('P0: completed reply after invalidation is never resurrected', async () => {
  const h = harness();
  await grant(h);
  const deferred = h.deferNext('voice.conversation.result', 'mic-op-7')
  const adoption = h.desktop.conversationOps.adoptForRecognition('mic-op-7', {
    text: 'microphone transcript',
  });
  await tick();
  await h.invoke('desktop:voice-mic-revoke');
  deferred.resolve(completedRecord('mic-op-7'));
  const result = await adoption;
  assert.equal(result.failure, 'superseded', 'the invalidated return value is not a presentable completion');
  assert.equal(result.state, 'failed');
  assert.deepEqual(recognitionBroadcasts(h, 'mic-op-7').filter((b) => b.state !== 'generating'), []);
  const snap = await h.invoke('desktop:voice-recognition-snapshot');
  assert.equal(snap.view, null);
  assert.equal(h.desktop.conversationOps.isBusy(), false);
  await assertTypedRecovers(h);
});

test('P0: a newer operation keeps its ownership when the invalidated collector settles late', async () => {
  const h = harness();
  await grant(h);

  // The invalidated microphone collector parks on its transport ...
  const micResult = h.deferNext('voice.conversation.result', 'mic-op-8')
  const micAdoption = h.desktop.conversationOps.adoptForRecognition('mic-op-8', {
    text: 'microphone transcript',
  });
  await tick();
  await h.invoke('desktop:voice-mic-revoke');

  // ... a NEWER typed operation takes the ownership slot (its ack in flight).
  const typedAck = h.deferNext('voice.request.submit');
  const typedSubmission = h.desktop.conversationOps.submit('list my tasks');
  await tick();
  assert.equal(h.desktop.conversationOps.isBusy(), true, 'the newer typed operation owns the slot');

  // The old collector's transport settles NOW: it must not release or
  // overwrite the newer operation's ownership.
  micResult.resolve(completedRecord('mic-op-8'));
  const micResultView = await micAdoption;
  assert.equal(micResultView.failure, 'superseded');
  assert.equal(h.desktop.conversationOps.isBusy(), true, 'newer ownership preserved');

  // The typed operation completes normally afterwards.
  typedAck.resolve({ status: 'ready', responsePending: true, operationId: 'typed-op' });
  const outcome = await typedSubmission;
  assert.equal(outcome.submitted, true);
  if (outcome.submitted) assert.equal(outcome.view.state, 'completed');

  // Same preservation for a newer MICROPHONE operation under fresh consent.
  await grant(h);
  const micB = h.deferNext('voice.conversation.result', 'mic-op-8b')
  const adoptionB = h.desktop.conversationOps.adoptForRecognition('mic-op-8b', {
    text: 'second microphone transcript',
  });
  await tick();
  assert.equal(h.desktop.conversationOps.isBusy(), true);
  micB.resolve(completedRecord('mic-op-8b'));
  const viewB = await adoptionB;
  assert.equal(viewB.state, 'completed');
  assert.equal(h.desktop.conversationOps.isBusy(), false);
});

test('P0: invalidation never manufactures a cancellation acknowledgement', async () => {
  const h = harness();
  await grant(h);
  const deferred = h.deferNext('voice.conversation.result', 'mic-op-9')
  const adoption = h.desktop.conversationOps.adoptForRecognition('mic-op-9', {
    text: 'microphone transcript',
  });
  await tick();
  // Stop arms the exact operation, then the privacy authority dies while
  // the Stop settlement is being awaited (the production async gap).
  const armed = h.desktop.conversationOps.beginCancellation();
  assert.equal(armed, 'mic-op-9');
  await h.invoke('desktop:voice-mic-revoke');
  const settledPromise = h.desktop.conversationOps.awaitSettlement(120);
  deferred.resolve(completedRecord('mic-op-9'));
  await adoption;
  const settled = await settledPromise;
  assert.equal(
    settled,
    null,
    'an invalidated operation honestly reports NO settlement - never a manufactured acknowledgement',
  );
  assert.equal(h.desktop.conversationOps.isBusy(), false);
  await assertTypedRecovers(h);
});

test('P0: typed operations are unaffected by microphone privacy changes', async () => {
  const h = harness();
  await grant(h);
  // A typed conversation completes normally ...
  await assertTypedRecovers(h);
  // ... and STILL completes normally after revoke + regrant.
  await h.invoke('desktop:voice-mic-revoke');
  await grant(h);
  await assertTypedRecovers(h);
  const snap = await h.invoke('desktop:voice-recognition-snapshot');
  assert.equal(snap.provenance, 'typed');
});
