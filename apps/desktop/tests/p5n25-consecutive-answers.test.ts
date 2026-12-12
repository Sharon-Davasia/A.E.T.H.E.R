/**
 * P5-N25 (P1, desktop): consecutive spoken answers must replace the
 * displayed one.
 *
 * The ACTUAL Summon consumer (src/ambient.ts) driven through the REAL
 * push-to-talk callback wiring (the desktop registrar seam's shortcut
 * callback -> voice.ptt.press / voice.ptt.release -> operation adoption).
 * A valid newly admitted operation takes ownership of the presentation;
 * genuinely stale events from older or invalidated operations never
 * overwrite the current answer.
 */
import { register } from 'node:module';
import assert from 'node:assert/strict';
import test from 'node:test';

register('./electron-alias.mjs', import.meta.url);
const { createVoiceDesktop } = await import('../electron/voice-desktop.ts');

type Handler = (event: unknown, ...args: unknown[]) => unknown;
type ShortcutCallback = (event: { type: string; ctrlKey?: boolean; shiftKey?: boolean; metaKey?: boolean; altKey?: boolean; key?: string; keyCode?: number; code?: string; preventDefault?: () => void }) => void;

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

const cancelledRecord = (operationId: string) => ({
  status: 'ready',
  state: 'cancelled',
  operationId,
  text: `${operationId} transcript`,
  response: null,
  route: null,
  speech: null,
  responsePending: false,
});

function desktopHarness() {
  const handlers = new Map<string, Handler>();
  const broadcasts: Array<Record<string, unknown>> = [];
  let shortcutCallback: ShortcutCallback | null = null;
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
    registrar: {
      register: (accelerator: string, callback: ShortcutCallback) => {
        void accelerator;
        shortcutCallback = callback;
        return true;
      },
      unregister: () => {},
      isRegistered: () => shortcutCallback !== null,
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
    get shortcut(): ShortcutCallback {
      assert.ok(shortcutCallback, 'shortcut registered');
      return shortcutCallback!;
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

const trigger = (callback: ShortcutCallback, type: string): void => {
  callback({
    type,
    ctrlKey: true,
    shiftKey: true,
    metaKey: false,
    altKey: false,
    key: ' ',
    keyCode: 32,
    code: 'Space',
    preventDefault: () => {},
  });
};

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
  await import(`../src/ambient.ts?p5n25b-case=${caseCounter}`);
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
  return { root, deliverNewLiveEvents, waitForPaint, replyText, settlementText, settle };
}

/**
 * One spoken request over the REAL PTT callback wiring: shortcut keydown,
 * shortcut keyup -> the bridge releases the bounded capture and adopts the
 * recognition operation; the given terminal record settles it.
 */
async function spokenRequest(
  h: DesktopHarness,
  window: Awaited<ReturnType<typeof openSummonWindow>>,
  terminal?: unknown,
): Promise<void> {
  trigger(h.shortcut, 'keydown');
  await tick();
  trigger(h.shortcut, 'keyup');
  await tick();
  window.deliverNewLiveEvents();
  // The released recognition operation settles (unless a custom terminal is
  // supplied for interruption cases).
  if (terminal !== undefined) {
    await tick();
    const opId = String((terminal as { operationId: string }).operationId);
    const deferred = h.deferNext('voice.conversation.result', opId);
    deferred.resolve(terminal);
  }
  await tick();
  window.deliverNewLiveEvents();
}

test('three consecutive spoken requests each replace the displayed answer', async () => {
  const h = desktopHarness();
  await grant(h);
  const w = await openSummonWindow(h);

  // Spoken request 1: press + release over the real shortcut callback.
  trigger(h.shortcut, 'keydown');
  await tick();
  const release1 = h.deferNext('voice.ptt.release');
  trigger(h.shortcut, 'keyup');
  await tick();
  release1.resolve({
    status: 'ready',
    processing: true,
    intervalId: 1,
    operationId: 'spoken-1',
    text: 'spoken question 1',
    speech: null,
  });
  await tick();
  w.deliverNewLiveEvents();
  // The processing state is displayed while the recognition is running.
  assert.equal(w.replyText().includes('generating'), true, 'processing state displayed');
  const result1 = h.deferNext('voice.conversation.result', 'spoken-1');
  result1.resolve(completedRecord('spoken-1', 'answer for spoken-1'));
  await tick();
  w.deliverNewLiveEvents();
  assert.equal(await w.waitForPaint('answer for spoken-1'), true, 'first spoken answer displayed');

  // Spoken request 2.
  trigger(h.shortcut, 'keydown');
  await tick();
  const release2 = h.deferNext('voice.ptt.release');
  trigger(h.shortcut, 'keyup');
  await tick();
  release2.resolve({
    status: 'ready',
    processing: true,
    intervalId: 2,
    operationId: 'spoken-2',
    text: 'spoken question 2',
    speech: null,
  });
  await tick();
  w.deliverNewLiveEvents();
  const result2 = h.deferNext('voice.conversation.result', 'spoken-2');
  result2.resolve(completedRecord('spoken-2', 'answer for spoken-2'));
  await tick();
  w.deliverNewLiveEvents();
  assert.equal(await w.waitForPaint('answer for spoken-2'), true, 'second spoken answer displayed');
  assert.equal(w.replyText().includes('answer for spoken-1'), false, 'first answer replaced');

  // Spoken request 3.
  trigger(h.shortcut, 'keydown');
  await tick();
  const release3 = h.deferNext('voice.ptt.release');
  trigger(h.shortcut, 'keyup');
  await tick();
  release3.resolve({
    status: 'ready',
    processing: true,
    intervalId: 3,
    operationId: 'spoken-3',
    text: 'spoken question 3',
    speech: null,
  });
  await tick();
  w.deliverNewLiveEvents();
  const result3 = h.deferNext('voice.conversation.result', 'spoken-3');
  result3.resolve(completedRecord('spoken-3', 'answer for spoken-3'));
  await tick();
  w.deliverNewLiveEvents();
  assert.equal(await w.waitForPaint('answer for spoken-3'), true, 'third spoken answer displayed');
  assert.equal(w.replyText().includes('answer for spoken-2'), false, 'second answer replaced');
  assert.equal(w.replyText().includes('answer for spoken-1'), false, 'first answer replaced');
  assert.equal(w.replyText(), 'answer for spoken-3');
});

test('an older delayed event cannot overwrite the current answer', async () => {
  const h = desktopHarness();
  await grant(h);
  const w = await openSummonWindow(h);

  // Two spoken requests; only the latest answer is current.
  for (const n of [1, 2]) {
    trigger(h.shortcut, 'keydown');
    await tick();
    const release = h.deferNext('voice.ptt.release');
    trigger(h.shortcut, 'keyup');
    await tick();
    release.resolve({
      status: 'ready',
      processing: true,
      intervalId: n,
      operationId: `spoken-${n}`,
      text: `spoken question ${n}`,
      speech: null,
    });
    await tick();
    w.deliverNewLiveEvents();
    const result = h.deferNext('voice.conversation.result', `spoken-${n}`);
    result.resolve(completedRecord(`spoken-${n}`, `answer for spoken-${n}`));
    await tick();
    w.deliverNewLiveEvents();
    assert.equal(await w.waitForPaint(`answer for spoken-${n}`), true);
  }

  // A DELAYED event from the older operation must not overwrite the answer.
  (h.broadcasts as Array<Record<string, unknown>>).push({
    kind: 'voice-recognition',
    operationId: 'spoken-1',
    state: 'completed',
    text: 'spoken question 1',
    response: 'answer for spoken-1',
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
  assert.equal(w.replyText(), 'answer for spoken-2', 'stale event never overwrites the current answer');
});

test('interruption of a middle operation then the next operation presents', async () => {
  const h = desktopHarness();
  await grant(h);
  const w = await openSummonWindow(h);

  // Spoken request 1 completes.
  trigger(h.shortcut, 'keydown');
  await tick();
  const release1 = h.deferNext('voice.ptt.release');
  trigger(h.shortcut, 'keyup');
  await tick();
  release1.resolve({
    status: 'ready', processing: true, intervalId: 1,
    operationId: 'spoken-1', text: 'spoken question 1', speech: null,
  });
  await tick();
  w.deliverNewLiveEvents();
  const result1 = h.deferNext('voice.conversation.result', 'spoken-1');
  result1.resolve(completedRecord('spoken-1', 'answer for spoken-1'));
  await tick();
  w.deliverNewLiveEvents();
  assert.equal(await w.waitForPaint('answer for spoken-1'), true);

  // Spoken request 2 is INTERRUPTED (Stop) while its result is pending.
  trigger(h.shortcut, 'keydown');
  await tick();
  const release2 = h.deferNext('voice.ptt.release');
  trigger(h.shortcut, 'keyup');
  await tick();
  release2.resolve({
    status: 'ready', processing: true, intervalId: 2,
    operationId: 'spoken-2', text: 'spoken question 2', speech: null,
  });
  await tick();
  w.deliverNewLiveEvents();
  const cancellation = h.desktop.conversationOps.beginCancellation();
  assert.equal(cancellation, 'spoken-2');
  const result2 = h.deferNext('voice.conversation.result', 'spoken-2');
  result2.resolve(cancelledRecord('spoken-2'));
  await tick();
  w.deliverNewLiveEvents();
  await w.settle();
  assert.equal(w.replyText().includes('answer for spoken-1'), false, 'replaced before interruption');
  assert.equal(w.settlementText().includes('cancelled'), true, 'honest cancellation settlement');

  // Spoken request 3 presents normally after the interruption.
  trigger(h.shortcut, 'keydown');
  await tick();
  const release3 = h.deferNext('voice.ptt.release');
  trigger(h.shortcut, 'keyup');
  await tick();
  release3.resolve({
    status: 'ready', processing: true, intervalId: 3,
    operationId: 'spoken-3', text: 'spoken question 3', speech: null,
  });
  await tick();
  w.deliverNewLiveEvents();
  const result3 = h.deferNext('voice.conversation.result', 'spoken-3');
  result3.resolve(completedRecord('spoken-3', 'answer for spoken-3'));
  await tick();
  w.deliverNewLiveEvents();
  assert.equal(await w.waitForPaint('answer for spoken-3'), true, 'post-interruption answer presented');
  assert.equal(w.replyText(), 'answer for spoken-3');
});

test('mixed typed and spoken turns each present their own answer', async () => {
  const h = desktopHarness();
  await grant(h);
  const w = await openSummonWindow(h);

  // Typed turn.
  await h.invoke('desktop:voice-summon-submit', 'list my tasks');
  await tick();
  w.deliverNewLiveEvents();
  assert.equal(await w.waitForPaint('answer for typed-op'), true, 'typed answer displayed');

  // Spoken turn replaces it.
  trigger(h.shortcut, 'keydown');
  await tick();
  const release = h.deferNext('voice.ptt.release');
  trigger(h.shortcut, 'keyup');
  await tick();
  release.resolve({
    status: 'ready', processing: true, intervalId: 1,
    operationId: 'spoken-1', text: 'spoken question 1', speech: null,
  });
  await tick();
  w.deliverNewLiveEvents();
  const result = h.deferNext('voice.conversation.result', 'spoken-1');
  result.resolve(completedRecord('spoken-1', 'answer for spoken-1'));
  await tick();
  w.deliverNewLiveEvents();
  assert.equal(await w.waitForPaint('answer for spoken-1'), true, 'spoken answer replaces typed');
  assert.equal(w.replyText().includes('answer for typed-op'), false);

  // Typed again.
  await h.invoke('desktop:voice-summon-submit', 'another question');
  await tick();
  w.deliverNewLiveEvents();
  assert.equal(await w.waitForPaint('answer for typed-op'), true, 'typed interaction still functional');
  assert.equal(w.replyText().includes('answer for spoken-1'), false);
});

test('revocation after the latest spoken answer clears that answer', async () => {
  const h = desktopHarness();
  await grant(h);
  const w = await openSummonWindow(h);

  for (const n of [1, 2]) {
    trigger(h.shortcut, 'keydown');
    await tick();
    const release = h.deferNext('voice.ptt.release');
    trigger(h.shortcut, 'keyup');
    await tick();
    release.resolve({
      status: 'ready', processing: true, intervalId: n,
      operationId: `spoken-${n}`, text: `spoken question ${n}`, speech: null,
    });
    await tick();
    w.deliverNewLiveEvents();
    const result = h.deferNext('voice.conversation.result', `spoken-${n}`);
    result.resolve(completedRecord(`spoken-${n}`, `answer for spoken-${n}`));
    await tick();
    w.deliverNewLiveEvents();
    assert.equal(await w.waitForPaint(`answer for spoken-${n}`), true);
  }
  assert.equal(w.replyText(), 'answer for spoken-2');

  await h.invoke('desktop:voice-mic-revoke');
  w.deliverNewLiveEvents();
  await w.settle();
  assert.equal(w.replyText().includes('answer for spoken-2'), false, 'latest spoken answer cleared');
  assert.equal(w.replyText(), '', 'cached state cleared');
});
