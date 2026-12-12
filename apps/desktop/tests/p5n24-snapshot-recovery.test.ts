/**
 * P5-N24 (P1): snapshot consumer authority.
 *
 * The recovery contract: a delayed recovered snapshot is adopted ONLY when
 * a FRESH retrieval revalidates the SAME operation and privacy authority
 * generation - and only while no live event (presentation or privacy
 * invalidation) arrived during the recovery.  Two consecutive retrievals
 * alone are NOT sufficient: the actual Summon consumer is exercised end to
 * end (the real ambient module over the real IPC handlers), including
 * invalidation while the second retrieval is in flight.
 */
import { register } from 'node:module';
import assert from 'node:assert/strict';
import test from 'node:test';

register('./electron-alias.mjs', import.meta.url);
const { createVoiceDesktop } = await import('../electron/voice-desktop.ts');
const presentation = await import('../src/ambient-presentation');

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

// ---------------------------------------------------------------------------
// Actual desktop layer (real IPC closures) with deferred transport.
// ---------------------------------------------------------------------------
function desktopHarness() {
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
    registrar: { register: () => true, unregister: () => {}, isRegistered: () => false },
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
        case 'voice.conversation.result':
          return completedRecord(String(payload.operationId ?? ''));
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

type DesktopHarness = ReturnType<typeof desktopHarness>;

const tick = async (): Promise<void> => {
  await new Promise((resolve) => setTimeout(resolve, 0));
  await new Promise((resolve) => setImmediate(resolve));
};

async function grant(h: DesktopHarness): Promise<void> {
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

/** Complete a recognition BEFORE the Summon window exists (its broadcast is lost). */
async function completeBeforeWindow(h: DesktopHarness, operationId: string): Promise<void> {
  const deferred = h.deferNext('voice.conversation.result', operationId);
  const adoption = h.desktop.conversationOps.adoptForRecognition(operationId, {
    text: `${operationId} transcript`,
  });
  await tick();
  deferred.resolve(completedRecord(operationId));
  await adoption;
}

// ---------------------------------------------------------------------------
// The ACTUAL Summon consumer (src/ambient.ts) over a minimal DOM, bridged to
// the real IPC closures above.
// ---------------------------------------------------------------------------
class FakeElement {
  tagName: string;
  children: FakeElement[] = [];
  className = '';
  textContent = '';
  value = '';
  dataset: Record<string, string> = {};
  listeners: Record<string, Array<() => void>> = {};
  classList = {
    toggle: () => {},
    add: () => {},
    remove: () => {},
  };
  constructor(tag: string) {
    this.tagName = tag;
  }
  appendChild(child: FakeElement): FakeElement {
    this.children.push(child);
    return child;
  }
  append(...nodes: FakeElement[]): void {
    this.children.push(...nodes);
  }
  addEventListener(type: string, fn: () => void): void {
    (this.listeners[type] ??= []).push(fn);
  }
  remove(): void {}
  setAttribute(): void {}
  getAttribute(): string | null {
    return null;
  }
  focus(): void {}
  insertBefore(node: FakeElement): FakeElement {
    this.children.push(node);
    return node;
  }
}

function findReply(root: FakeElement): FakeElement | null {
  const queue: FakeElement[] = [root];
  while (queue.length > 0) {
    const el = queue.shift()!;
    if (el.className === 'ambient-reply') return el;
    queue.push(...el.children);
  }
  return null;
}

let caseCounter = 0;

async function openSummonWindow(
  h: DesktopHarness,
  options: {
    /** Hook for the snapshot transport: called per retrieval, in order. */
    onSnapshotCall?: (index: number) => Promise<unknown> | unknown;
  } = {},
): Promise<{
    root: FakeElement;
    deliverNewLiveEvents: () => void;
    waitForPaint: (needle: string) => Promise<boolean>;
    settle: () => Promise<void>;
  }> {
  const root = new FakeElement('root');
  let liveListener: ((payload: unknown) => void) | null = null;
  let snapshotCall = 0;
  const api = {
    getVoiceState: async () => ({ mic: { state: 'GRANTED' }, settings: {} }),
    getRecognitionSnapshot: async (): Promise<unknown> => {
      snapshotCall += 1;
      if (options.onSnapshotCall !== undefined) {
        const hooked = options.onSnapshotCall(snapshotCall);
        if (hooked !== undefined) return hooked;
      }
      return h.invoke('desktop:voice-recognition-snapshot');
    },
    getVoiceHealth: async () => ({}),
    getTaskPulse: async () => ({ task: null }),
    getNotificationState: async () => ({ dnd: false, quiet: false }),
    submitSummon: (text: string) => h.invoke('desktop:voice-summon-submit', text),
    cancelVoice: async () => ({}),
    hideSummon: async () => ({}),
    onVoiceEvent: (listener: (payload: unknown) => void) => {
      liveListener = listener;
      return () => {
        liveListener = null;
      };
    },
  };
  (globalThis as Record<string, unknown>).document = {
    getElementById: () => root,
    createElement: (tag: string) => new FakeElement(tag),
    documentElement: new FakeElement('html'),
  };
  (globalThis as Record<string, unknown>).localStorage = {
    getItem: () => null,
    setItem: () => {},
  };
  (globalThis as Record<string, unknown>).window = {
    aetherAmbient: api,
    matchMedia: () => ({ matches: false }),
    closed: false,
    addEventListener: () => {},
    removeEventListener: () => {},
    close: () => {},
  };
  caseCounter += 1;
  // Broadcasts BEFORE the window opened were never delivered to it (the
  // surface did not exist) - only events from window-open onward flow.
  let deliveryCursor = h.broadcasts.length;
  await import(`../src/ambient.ts?recovery-case=${caseCounter}`);
  const deliverNewLiveEvents = (): void => {
    while (deliveryCursor < h.broadcasts.length) {
      liveListener?.(h.broadcasts[deliveryCursor]);
      deliveryCursor += 1;
    }
  };
  const waitForPaint = async (needle: string): Promise<boolean> => {
    const started = Date.now();
    while (Date.now() - started < 2_000) {
      const reply = findReply(root);
      if (reply !== null && reply.textContent.includes(needle)) return true;
      await tick();
    }
    return false;
  };
  const settle = async (): Promise<void> => {
    await new Promise((resolve) => setTimeout(resolve, 120));
  };
  return { root, deliverNewLiveEvents, waitForPaint, settle };
}

// ---------------------------------------------------------------------------
// Helper contract (supplementary - the consumer cases below are authoritative).
// ---------------------------------------------------------------------------
const envelope = (
  operationId: string | null,
  privacyGeneration: number | null,
  response: string,
): Record<string, unknown> => ({
  status: 'ready',
  view: { state: 'completed', operationId, text: null, response, speech: null },
  operationId,
  provenance: 'voice-microphone',
  privacyGeneration,
});

test('P1 helper: adoption only on SAME operation AND privacy generation - the FRESH view wins', () => {
  const accept = presentation.acceptRecoveredSnapshotResponse;
  // Match: the fresh (revalidated) view is adopted.
  const adopted = accept(envelope('op-1', 3, 'delayed answer'), envelope('op-1', 3, 'fresh answer'));
  assert.equal((adopted as { response?: string } | null)?.response, 'fresh answer');
  // A delayed response is NEVER adopted across operations or generations.
  assert.equal(accept(envelope('op-1', 3, 'x'), envelope('op-2', 3, 'y')), null);
  assert.equal(accept(envelope('op-1', 3, 'x'), envelope('op-1', 4, 'y')), null);
  // Missing generation evidence fails closed.
  assert.equal(accept(envelope('op-1', 3, 'x'), envelope('op-1', null, 'y')), null);
  assert.equal(accept(envelope('op-1', null, 'x'), envelope('op-1', 3, 'y')), null);
});

// ---------------------------------------------------------------------------
// Actual Summon consumer cases.
// ---------------------------------------------------------------------------
test('P1 consumer: a valid recovery adopts the revalidated view', async () => {
  const h = desktopHarness();
  await grant(h);
  await completeBeforeWindow(h, 'rec-op-1');
  const { waitForPaint } = await openSummonWindow(h);
  assert.equal(await waitForPaint('answer for rec-op-1'), true, 'the recovery presents the result');
});

test('P1 consumer: a delayed response is never adopted across operations', async () => {
  const h = desktopHarness();
  await grant(h);
  await completeBeforeWindow(h, 'rec-op-old');
  // The first retrieval's response is DELAYED and disagrees with the fresh
  // one (a different operation is recoverable now): nothing is adopted.
  let firstResponse: unknown = null;
  const { root, settle } = await openSummonWindow(h, {
    onSnapshotCall: async (index) => {
      const response = await h.invoke('desktop:voice-recognition-snapshot');
      if (index === 1) {
        firstResponse = response;
        return response;
      }
      // Second retrieval observes a DIFFERENT operation (superseded recovery).
      return {
        status: 'ready',
        view: { state: 'completed', operationId: 'rec-op-new', text: null, response: 'new answer', speech: null },
        operationId: 'rec-op-new',
        provenance: 'voice-microphone',
        privacyGeneration: 3,
      };
    },
  });
  await settle();
  const reply = findReply(root);
  assert.ok(firstResponse !== null);
  assert.ok(reply !== null);
  assert.equal(reply!.textContent.includes('answer'), false, `delayed response never adopted: ${reply!.textContent}`);
});

test('P1 consumer: an intervening live event aborts the recovery', async () => {
  const h = desktopHarness();
  await grant(h);
  await completeBeforeWindow(h, 'rec-op-live');
  let releaseSecond: (() => void) | null = null;
  const secondGate = new Promise<void>((resolve) => {
    releaseSecond = resolve;
  });
  let firstResponse: unknown = null;
  const { root, deliverNewLiveEvents, waitForPaint } = await openSummonWindow(h, {
    onSnapshotCall: async (index) => {
      const response = await h.invoke('desktop:voice-recognition-snapshot');
      if (index === 1) {
        firstResponse = response;
        return response;
      }
      await secondGate;
      return response;
    },
  });
  await tick();
  // A LIVE presentation event arrives while the second retrieval is in
  // flight (a real typed completion broadcast through the desktop layer).
  const typed = h.invoke('desktop:voice-summon-submit', 'list my tasks');
  const started = Date.now();
  while (
    !h.broadcasts.some(
      (b) => b.kind === 'voice-recognition' && b.state === 'completed' && b.response === 'answer for typed-op',
    ) &&
    Date.now() - started < 5_000
  ) {
    await tick();
  }
  deliverNewLiveEvents();
  releaseSecond?.();
  const reply = await typed;
  assert.ok(reply !== null);
  // The live result is presented; the stale recovery is never adopted.
  assert.equal(await waitForPaint('answer for typed-op'), true, 'the LIVE event owns the surface');
  const el = findReply(root);
  assert.equal(el!.textContent.includes('answer for rec-op-live'), false, 'recovery aborted by the live event');
  assert.ok(firstResponse !== null);
});

test('P1 consumer: invalidation while the second retrieval is in flight never adopts', async () => {
  const h = desktopHarness();
  await grant(h);
  await completeBeforeWindow(h, 'rec-op-2');
  let releaseSecond: (() => void) | null = null;
  const secondGate = new Promise<void>((resolve) => {
    releaseSecond = resolve;
  });
  let staleResponse: unknown = null;
  const { root, deliverNewLiveEvents, settle } = await openSummonWindow(h, {
    onSnapshotCall: async (index) => {
      const response = await h.invoke('desktop:voice-recognition-snapshot');
      if (index === 1) {
        staleResponse = response;
        return response;
      }
      // The second retrieval's response was COMPUTED before the revocation
      // and is still in transit when it resolves (the exact race).
      await secondGate;
      return staleResponse;
    },
  });
  await tick();
  // PRIVACY INVALIDATION through the actual IPC handler while the second
  // retrieval is in flight; its live invalidation signal reaches the
  // consumer through the real broadcast channel.
  await h.invoke('desktop:voice-mic-revoke');
  deliverNewLiveEvents();
  releaseSecond?.();
  await settle();
  const reply = findReply(root);
  assert.ok(reply !== null);
  assert.equal(
    reply!.textContent.includes('answer for rec-op-2'),
    false,
    `invalidation during recovery must never present: ${reply!.textContent}`,
  );
});
