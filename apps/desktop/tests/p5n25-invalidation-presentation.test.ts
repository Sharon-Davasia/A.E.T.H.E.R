/**
 * P5-N25 (P0): already-rendered microphone content must not survive
 * consent revocation.
 *
 * The ACTUAL Summon consumer (src/ambient.ts) over the real desktop IPC
 * closures: live conversation presentation is bound to authoritative
 * operation identity, provenance and admission privacy generation;
 * revoking/disabling the microphone authority invalidates ALREADY-RENDERED
 * microphone-derived content (cached state included - not merely DOM text),
 * and delayed live events, async responses, cancellation settlements or
 * snapshot retrievals can never restore it.  Typed responses survive.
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

const completedRecord = (operationId: string, response: string) => ({
  status: 'ready',
  state: 'completed',
  operationId,
  text: operationId,
  response,
  route: null,
  speech: null,
  responsePending: false,
});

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
        case 'voice.ptt.press':
          return { status: 'ready', state: 'TRANSCRIBING', intervalId: payload.intervalId };
        case 'voice.ptt.release':
          return {
            status: 'ready',
            processing: true,
            intervalId: payload.intervalId,
            operationId: `recog-${String(payload.intervalId)}`,
            text: `spoken question ${String(payload.intervalId)}`,
            speech: null,
          };
        case 'voice.ptt.cancel':
        case 'voice.conversation.cancel':
          return { status: 'ready' };
        case 'voice.conversation.resume':
          return { status: 'ready', session_id: 'test-session' };
        case 'voice.request.submit':
          return { status: 'ready', responsePending: true, operationId: 'typed-op' };
        case 'voice.conversation.status':
        case 'voice.conversation.result':
          return completedRecord(
            String(payload.operationId ?? ''),
            `answer for ${String(payload.operationId ?? '')}`,
          );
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
type Defer = ReturnType<DesktopHarness['deferNext']>;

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

class FakeElement {
  tagName: string;
  children: FakeElement[] = [];
  className = '';
  textContent = '';
  value = '';
  dataset: Record<string, string> = {};
  listeners: Record<string, Array<() => void>> = {};
  classList = { toggle: () => {}, add: () => {}, remove: () => {} };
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

function findIn(root: FakeElement, className: string): FakeElement | null {
  const queue: FakeElement[] = [root];
  while (queue.length > 0) {
    const el = queue.shift()!;
    if (el.className === className) return el;
    queue.push(...el.children);
  }
  return null;
}

let caseCounter = 0;

async function openSummonWindow(h: DesktopHarness): Promise<{
  root: FakeElement;
  deliverNewLiveEvents: () => void;
  waitForPaint: (needle: string) => Promise<boolean>;
  replyText: () => string;
  settlementText: () => string;
  click: (className: string) => void;
  settle: () => Promise<void>;
}> {
  const root = new FakeElement('root');
  let liveListener: ((payload: unknown) => void) | null = null;
  const api = {
    getVoiceState: async () => ({ mic: { state: 'GRANTED' }, settings: {} }),
    getRecognitionSnapshot: async (): Promise<unknown> =>
      h.invoke('desktop:voice-recognition-snapshot'),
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
  let deliveryCursor = h.broadcasts.length;
  await import(`../src/ambient.ts?p5n25-case=${caseCounter}`);
  const deliverNewLiveEvents = (): void => {
    while (deliveryCursor < h.broadcasts.length) {
      liveListener?.(h.broadcasts[deliveryCursor]);
      deliveryCursor += 1;
    }
  };
  const replyText = (): string => findIn(root, 'ambient-reply')?.textContent ?? '<missing>';
  const settlementText = (): string => findIn(root, 'ambient-settlement')?.textContent ?? '<missing>';
  const waitForPaint = async (needle: string): Promise<boolean> => {
    const started = Date.now();
    while (Date.now() - started < 2_000) {
      deliverNewLiveEvents();
      if (replyText().includes(needle)) return true;
      await tick();
    }
    return false;
  };
  const click = (className: string): void => {
    for (const fn of (findIn(root, className)?.listeners.click ?? [])) fn();
  };
  const settle = async (): Promise<void> => {
    // Deliver late broadcasts while waiting (the owner's poll cadence is
    // longer than a tick) - both for positive settlement and for proving
    // that nothing repaints.
    const started = Date.now();
    while (Date.now() - started < 500) {
      deliverNewLiveEvents();
      await new Promise((resolve) => setTimeout(resolve, 40));
    }
  };
  return { root, deliverNewLiveEvents, waitForPaint, replyText, settlementText, click, settle };
}

/** Complete a spoken recognition (its broadcast happens while the window is open). */
async function spokenAnswer(
  h: DesktopHarness,
  window: Awaited<ReturnType<typeof openSummonWindow>>,
  operationId: string,
  response: string,
): Promise<void> {
  const deferred = h.deferNext('voice.conversation.result', operationId);
  const adoption = h.desktop.conversationOps.adoptForRecognition(operationId, {
    text: `${operationId} transcript`,
  });
  await tick();
  window.deliverNewLiveEvents();
  deferred.resolve(completedRecord(operationId, response));
  await adoption;
  window.deliverNewLiveEvents();
}

test('P0: a completed microphone answer is cleared when consent is revoked', async () => {
  const h = desktopHarness();
  await grant(h);
  const w = await openSummonWindow(h);
  await spokenAnswer(h, w, 'mic-1', 'the spoken answer');
  assert.equal(await w.waitForPaint('the spoken answer'), true, 'spoken answer visible');

  await h.invoke('desktop:voice-mic-revoke');
  w.deliverNewLiveEvents();
  await w.settle();
  assert.equal(w.replyText().includes('the spoken answer'), false, 'revocation clears the mic answer');
  assert.equal(w.replyText(), '', 'the cached reply state is cleared, not merely the DOM text');
  // The CACHED state is cleared too: a theme change (full render() rebuild)
  // must not resurrect the invalidated content.
  w.click('ambient-theme-toggle');
  await w.settle();
  assert.equal(w.replyText().includes('the spoken answer'), false, 'theme rebuild never resurrects');
});

test('P0: disabling the microphone clears the visible microphone answer', async () => {
  const h = desktopHarness();
  await grant(h);
  const w = await openSummonWindow(h);
  await spokenAnswer(h, w, 'mic-2', 'the disabled-case answer');
  assert.equal(await w.waitForPaint('the disabled-case answer'), true);
  await h.invoke('desktop:voice-mic-disable');
  w.deliverNewLiveEvents();
  await w.settle();
  assert.equal(w.replyText().includes('the disabled-case answer'), false);
  assert.equal(w.replyText(), '');
});

test('P0: revocation during generation and speech settlement clears and never restores', async () => {
  const h = desktopHarness();
  await grant(h);
  const w = await openSummonWindow(h);

  // Speech settling: the text completed while its speech outcome is pending.
  const settling = h.deferNext('voice.conversation.result', 'mic-3');
  const adoption = h.desktop.conversationOps.adoptForRecognition('mic-3', { text: 'q3' });
  await tick();
  w.deliverNewLiveEvents();
  settling.resolve({
    status: 'ready',
    state: 'completed',
    operationId: 'mic-3',
    text: 'q3',
    response: 'the settling answer',
    route: null,
    speech: { stage: 'synthesizing', outcome: 'pending', failure: null, detail: null },
    responsePending: false,
  });
  assert.equal(await w.waitForPaint('the settling answer'), true, 'answer shown while speech settles');

  // Revoke DURING the speech settlement.
  await h.invoke('desktop:voice-mic-revoke');
  w.deliverNewLiveEvents();
  await w.settle();
  assert.equal(w.replyText().includes('the settling answer'), false, 'cleared at revocation');
  await adoption;

  // A DELAYED live event from the invalidated generation must not restore it.
  w.deliverNewLiveEvents();
  await w.settle();
  assert.equal(w.replyText().includes('the settling answer'), false, 'delayed events never restore');
  assert.equal(w.replyText(), '');
});

test('P0: a delayed old microphone result after revoke and regrant never paints', async () => {
  const h = desktopHarness();
  await grant(h);
  const w = await openSummonWindow(h);
  await spokenAnswer(h, w, 'mic-old', 'the old generation answer');
  assert.equal(await w.waitForPaint('the old generation answer'), true);

  await h.invoke('desktop:voice-mic-revoke');
  w.deliverNewLiveEvents();
  await grant(h);
  w.deliverNewLiveEvents();
  await w.settle();
  assert.equal(w.replyText().includes('the old generation answer'), false);

  // A live event DELAYED across the invalidation (old generation) is dropped.
  const delayedOldEvent = {
    kind: 'voice-recognition',
    operationId: 'mic-old',
    state: 'completed',
    text: 'mic-old transcript',
    response: 'the old generation answer',
    speech: null,
    speechFailure: null,
    speechDetail: null,
    ackText: null,
    failure: null,
    provenance: 'voice-microphone',
    privacyGeneration: 1,
    admission: false,
  };
  (h.broadcasts as Array<Record<string, unknown>>).push(delayedOldEvent);
  w.deliverNewLiveEvents();
  await w.settle();
  assert.equal(w.replyText().includes('the old generation answer'), false, 'old-generation live events never paint');
});

test('P0: typed answers survive microphone invalidation and typed interaction stays functional', async () => {
  const h = desktopHarness();
  await grant(h);
  const w = await openSummonWindow(h);
  await spokenAnswer(h, w, 'mic-5', 'the spoken part');
  assert.equal(await w.waitForPaint('the spoken part'), true);

  // A typed answer replaces the spoken one (typed interaction is live).
  await h.invoke('desktop:voice-summon-submit', 'list my tasks');
  await tick();
  w.deliverNewLiveEvents();
  assert.equal(await w.waitForPaint('answer for typed-op'), true, 'typed answer displayed');

  await h.invoke('desktop:voice-mic-revoke');
  w.deliverNewLiveEvents();
  await w.settle();
  // The TYPED answer survives; typed interaction remains functional.
  assert.equal(w.replyText().includes('answer for typed-op'), true, 'typed content is never cleared');
  await h.invoke('desktop:voice-summon-submit', 'another task');
  await tick();
  w.deliverNewLiveEvents();
  await w.settle();
  assert.equal(w.replyText().includes('answer for typed-op'), true);
});

test('P0: hide/reopen never resurrects invalidated content', async () => {
  const h = desktopHarness();
  await grant(h);
  const w = await openSummonWindow(h);
  await spokenAnswer(h, w, 'mic-6', 'the hidden answer');
  assert.equal(await w.waitForPaint('the hidden answer'), true);
  await h.invoke('desktop:voice-mic-revoke');
  w.deliverNewLiveEvents();
  await w.settle();
  assert.equal(w.replyText().includes('the hidden answer'), false);

  // Reopen: a fresh surface recovers ONLY through the revalidated snapshot
  // (which is invalidated) - the content must not return.
  const w2 = await openSummonWindow(h);
  await w2.settle();
  assert.equal(w2.replyText().includes('the hidden answer'), false, 'reopened surface stays clear');
});
