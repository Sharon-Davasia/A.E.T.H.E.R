/**
 * P5-N27: immutable typed submission sequence.
 *
 * Each typed submission carries its OWN immutable local admission sequence
 * through its own outcome and every asynchronous boundary - a superseded
 * marker from an older submission can never inherit a newer submission's
 * ordering metadata and overwrite the newer answer.  Driven through the
 * ACTUAL Summon form and consumer over the real desktop IPC closures.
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
  await import(`../src/ambient.ts?p5n27-case=${caseCounter}`);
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
// The exact three-operation interleaving (independent review reproducer).
// ---------------------------------------------------------------------------

test('a late superseded marker never overwrites a newer typed answer', async () => {
  const h = desktopHarness();
  await grant(h);
  const w = await openSummonWindow(h);

  // 1. Typed request A through the actual Summon form.
  const submitA = h.deferNext('voice.request.submit');
  w.submitForm('question A');
  await tick();

  // 2. A's voice.request.submit backend response stays deferred.

  // 3. A microphone recognition operation admits and completes - it
  //    supersedes A.
  await spokenAnswer(h, w, 'spoken-1', 'the microphone answer');
  assert.equal(await w.waitForPaint('the microphone answer'), true, 'mic answer displayed');

  // 4. Typed request B through the actual form.
  w.submitForm('question B');

  // 5. B completes and its answer is displayed.
  assert.equal(await w.waitForPaint('answer for typed-op'), true, 'B answer displayed');

  // 6. A's deferred backend response resolves LATE: A's superseded marker
  //    must carry A's OWN admission sequence and must never overwrite B.
  submitA.resolve({ status: 'ready', responsePending: true, operationId: 'typed-A' });
  await w.settle();
  assert.equal(
    w.replyText(),
    'answer for typed-op',
    "A's superseded marker never overwrites B's displayed answer",
  );
});

test('a superseded response never overwrites a newer admitted answer through the fallback path', async () => {
  const h = desktopHarness();
  await grant(h);
  const w = await openSummonWindow(h);

  // Typed request A held at the backend.
  const submitA = h.deferNext('voice.request.submit');
  w.submitForm('question A');
  await tick();

  // A newer microphone operation admits and completes.
  await spokenAnswer(h, w, 'spoken-1', 'the newer microphone answer');
  assert.equal(await w.waitForPaint('the newer microphone answer'), true);

  // A's late superseded marker reaches the form's SECONDARY fallback path
  // (a non-presentable response): it must not paint over the newer answer.
  submitA.resolve({ status: 'ready', responsePending: true, operationId: 'typed-A' });
  await w.settle();
  assert.equal(w.replyText(), 'the newer microphone answer', 'fallback never paints stale markers');
  assert.equal(w.replyText().includes('unavailable'), false);
});

test('a superseded outcome carries its own admission sequence, never a newer one', async () => {
  const h = desktopHarness();
  await grant(h);

  // Typed request A held at the backend (its outcome still pending).
  const submitA = h.deferNext('voice.request.submit');
  const pendingA = h.invoke('desktop:voice-summon-submit', 'question A') as Promise<{
    admissionSequence?: unknown;
    reason?: unknown;
    state?: unknown;
  }>;
  await tick();

  // A microphone recognition operation supersedes A and completes.
  const micResult = h.deferNext('voice.conversation.result', 'spoken-1');
  const adoption = h.desktop.conversationOps.adoptForRecognition('spoken-1', {
    text: 'spoken question 1',
  });
  await tick();
  micResult.resolve(completedRecord('spoken-1', 'the microphone answer'));
  await adoption;

  // Typed request B admits and completes while A is still pending.
  const responseB = (await h.invoke('desktop:voice-summon-submit', 'question B')) as {
    admissionSequence?: unknown;
    state?: unknown;
  };
  assert.equal(responseB.state, 'completed');
  const sequenceB = responseB.admissionSequence;
  assert.equal(typeof sequenceB, 'number');

  // A's deferred response resolves LATE: A's superseded outcome must carry
  // A's OWN admission sequence - strictly older than B's - never the shared
  // field a newer submission overwrote.
  submitA.resolve({ status: 'ready', responsePending: true, operationId: 'typed-A' });
  const responseA = await pendingA;
  assert.equal(responseA.reason, 'superseded', 'A settles as superseded');
  assert.equal(typeof responseA.admissionSequence, 'number', 'A carries its identity');
  assert.ok(
    (responseA.admissionSequence as number) < (sequenceB as number),
    "A's sequence is its own - never aliased to B's admission",
  );
});
