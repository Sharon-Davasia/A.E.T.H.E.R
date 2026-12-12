/**
 * P5-N26: presentation authority propagation.
 *
 * One consistent authoritative presentation identity (operation identity,
 * provenance, admission privacy generation, admission ordering) across live
 * conversation broadcasts, typed submission IPC responses, revalidated
 * recognition snapshots, privacy invalidation and successful authority
 * replacement - over the ACTUAL Summon form and consumer.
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
  text: `${operationId} transcript`,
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

  // Production delivery ordering: conversation broadcasts sent while a
  // submission is in flight reach the surface BEFORE the submission IPC
  // response is applied by the form.  The window registers its delivery
  // seam here so the actual form observes that ordering.
  let deliverPending: (() => void) | null = null;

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
            operationId: `spoken-${String(payload.intervalId)}`,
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
    setDeliverHook(fn: (() => void) | null) {
      deliverPending = fn;
    },
    runDeliverHook() {
      deliverPending?.();
    },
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

class FakeElement {
  tagName: string;
  children: FakeElement[] = [];
  className = '';
  textContent = '';
  value = '';
  dataset: Record<string, string> = {};
  listeners: Record<string, Array<(event: unknown) => void>> = {};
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
  addEventListener(type: string, fn: (event: unknown) => void): void {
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

function findTag(root: FakeElement, tagName: string): FakeElement | null {
  const queue: FakeElement[] = [root];
  while (queue.length > 0) {
    const el = queue.shift()!;
    if (el.tagName === tagName) return el;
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
  submitForm: (text: string) => void;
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
    submitSummon: async (text: string) => {
      const value = await h.invoke('desktop:voice-summon-submit', text);
      h.runDeliverHook();
      return value;
    },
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
  await import(`../src/ambient.ts?p5n26-case=${caseCounter}`);
  const deliverNewLiveEvents = (): void => {
    while (deliveryCursor < h.broadcasts.length) {
      liveListener?.(h.broadcasts[deliveryCursor]);
      deliveryCursor += 1;
    }
  };
  h.setDeliverHook(deliverNewLiveEvents);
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
  const submitForm = (text: string): void => {
    // The ACTUAL Summon form: set the real input and fire the real submit
    // listener registered by src/ambient.ts.
    const form = findIn(root, 'ambient-summon');
    assert.ok(form, 'summon form present');
    const input = findTag(form, 'input');
    assert.ok(input, 'summon input present');
    input.value = text;
    for (const fn of form.listeners.submit ?? []) fn({ preventDefault: () => {} });
  };
  const settle = async (): Promise<void> => {
    const started = Date.now();
    while (Date.now() - started < 500) {
      deliverNewLiveEvents();
      await new Promise((resolve) => setTimeout(resolve, 40));
    }
  };
  return { root, deliverNewLiveEvents, waitForPaint, replyText, settlementText, submitForm, settle };
}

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

// ---------------------------------------------------------------------------
// The three independent review reproducers.
// ---------------------------------------------------------------------------

test('R1: a recovered typed answer keeps its provenance across revocation', async () => {
  const h = desktopHarness();
  await grant(h);
  // Complete a full TYPED conversation BEFORE any Summon window exists.
  await h.invoke('desktop:voice-summon-submit', 'typed question');
  const w = await openSummonWindow(h);
  // Recovery through the actual snapshot IPC presents the typed answer.
  assert.equal(await w.waitForPaint('answer for typed-op'), true, 'typed answer recovered');
  // Revoke microphone consent: the recovered TYPED answer must survive.
  await h.invoke('desktop:voice-mic-revoke');
  w.deliverNewLiveEvents();
  await w.settle();
  assert.equal(
    w.replyText().includes('answer for typed-op'),
    true,
    'recovered typed answer survives revocation',
  );
});

test('R2: a typed form response arriving after its live broadcasts retains provenance', async () => {
  const h = desktopHarness();
  await grant(h);
  const w = await openSummonWindow(h);
  // The ACTUAL Summon form submission with the submission IPC response
  // DELAYED until after its live conversation broadcasts were delivered.
  const submitDefer = h.deferNext('voice.request.submit');
  const resultDefer = h.deferNext('voice.conversation.result', 'typed-op');
  w.submitForm('typed question');
  await tick();
  submitDefer.resolve({ status: 'ready', responsePending: true, operationId: 'typed-op' });
  // The live conversation broadcasts reach the surface BEFORE the
  // submission IPC response is applied (production delivery ordering).
  resultDefer.resolve(completedRecord('typed-op', 'answer for typed-op'));
  assert.equal(await w.waitForPaint('answer for typed-op'), true, 'live broadcast paints');
  await w.settle();
  assert.equal(w.replyText().includes('answer for typed-op'), true);
  // Revoke: the typed answer must NOT be erased by the late form response.
  await h.invoke('desktop:voice-mic-revoke');
  w.deliverNewLiveEvents();
  await w.settle();
  assert.equal(
    w.replyText().includes('answer for typed-op'),
    true,
    'typed answer retains its provenance across revocation',
  );
});

test('R3: fresh successful authorization invalidates prior microphone presentation', async () => {
  const h = desktopHarness();
  await grant(h);
  const w = await openSummonWindow(h);
  await spokenAnswer(h, w, 'spoken-1', 'the superseded microphone answer');
  assert.equal(await w.waitForPaint('the superseded microphone answer'), true, 'mic answer visible');
  // Fresh EXPLICIT authorization through the real handler with successful
  // backend settlement: the authority generation advances.
  const enabled = await h.invoke('desktop:voice-mic-enable');
  assert.equal(enabled.state, 'GRANTED');
  w.deliverNewLiveEvents();
  await w.settle();
  assert.equal(
    w.replyText().includes('the superseded microphone answer'),
    false,
    'prior microphone presentation is invalidated by the fresh authority',
  );
});

// ---------------------------------------------------------------------------
// Mandatory coverage.
// ---------------------------------------------------------------------------

test('a delayed typed response cannot overwrite a newer admitted operation', async () => {
  const h = desktopHarness();
  await grant(h);
  const w = await openSummonWindow(h);
  // A typed submission whose DETERMINISTIC response is delayed.
  const submitDefer = h.deferNext('voice.request.submit');
  w.submitForm('typed question');
  await tick();
  // A spoken operation admits and completes while the typed response is
  // still in flight.
  await spokenAnswer(h, w, 'spoken-1', 'answer for spoken-1');
  assert.equal(await w.waitForPaint('answer for spoken-1'), true);
  // The DELAYED typed response resolves now (its late broadcast and the
  // form's response application both arrive after the newer operation):
  // neither may overwrite the current answer.
  submitDefer.resolve({ status: 'ready', response: 'the delayed typed answer' });
  await w.settle();
  assert.equal(
    w.replyText().includes('the delayed typed answer'),
    false,
    'delayed typed response never overwrites a newer admitted operation',
  );
  assert.equal(w.replyText(), 'answer for spoken-1');
});

test('recovered microphone content clears on revoke and old events never restore it', async () => {
  const h = desktopHarness();
  await grant(h);
  // Complete a MICROPHONE conversation before any window exists.
  const deferred = h.deferNext('voice.conversation.result', 'spoken-1');
  const adoption = h.desktop.conversationOps.adoptForRecognition('spoken-1', {
    text: 'spoken question 1',
  });
  await tick();
  deferred.resolve(completedRecord('spoken-1', 'the recovered microphone answer'));
  await adoption;
  const w = await openSummonWindow(h);
  assert.equal(
    await w.waitForPaint('the recovered microphone answer'),
    true,
    'microphone answer recovered',
  );
  await h.invoke('desktop:voice-mic-revoke');
  w.deliverNewLiveEvents();
  await w.settle();
  assert.equal(w.replyText().includes('the recovered microphone answer'), false, 'cleared on revoke');
  // An old microphone event can never restore it.
  (h.broadcasts as Array<Record<string, unknown>>).push({
    kind: 'voice-recognition',
    operationId: 'spoken-1',
    state: 'completed',
    text: 'spoken question 1',
    response: 'the recovered microphone answer',
    speech: null,
    speechFailure: null,
    speechDetail: null,
    ackText: null,
    failure: null,
    provenance: 'voice-microphone',
    privacyGeneration: 1,
    admission: false,
    admissionSequence: 1,
  });
  w.deliverNewLiveEvents();
  await w.settle();
  assert.equal(w.replyText().includes('the recovered microphone answer'), false, 'never restored');
});

test('fresh refused authorization never manufactures success or clears content', async () => {
  const h = desktopHarness();
  await grant(h);
  const w = await openSummonWindow(h);
  await spokenAnswer(h, w, 'spoken-1', 'the still-current microphone answer');
  assert.equal(await w.waitForPaint('the still-current microphone answer'), true);
  // A REFUSED fresh authorization (backend settlement not successful) must
  // not claim success and must not present a manufactured settlement.
  const freshAuth = h.deferNext('voice.mic.authorize');
  const enable = h.invoke('desktop:voice-mic-enable');
  await tick();
  freshAuth.resolve({ status: 'unavailable', reason: 'device unavailable' });
  const result = await enable;
  assert.notEqual(result.state, 'GRANTED', 'refused authorization never claims success');
  w.deliverNewLiveEvents();
  await w.settle();
  assert.equal(
    w.replyText().includes('the still-current microphone answer'),
    true,
    'a refused authorization leaves the current presentation intact',
  );
});
