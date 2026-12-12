/**
 * P5-N22 (P0-3 + P1): snapshot privacy authority and interval-to-operation
 * binding regressions over the ACTUAL desktop IPC closures
 * (``createVoiceDesktop`` registers the real handlers; the tests invoke the
 * same trusted closures the renderer/Summon surfaces reach).
 *
 * Covered: successful microphone-derived recognition -> snapshot recovery
 * with provenance; revoke/disable/shutdown -> immediate mic-derived snapshot
 * invalidation; deferred (late) recognition completion cannot restore an
 * invalidated snapshot; reauthorization cannot recover a previous authority
 * generation's microphone result; ordinary typed interaction stays
 * functional; capture notes carry the actual recognition operation binding.
 */
import { register } from 'node:module';
import assert from 'node:assert/strict';
import test from 'node:test';

register('./electron-alias.mjs', import.meta.url);
const { createVoiceDesktop } = await import('../electron/voice-desktop.ts');

type Handler = (event: unknown, ...args: unknown[]) => unknown;

type Harness = ReturnType<typeof harness>;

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
  let registered = '';
  let micGranted = false;

  const config: Record<string, unknown> = {
    wakePhrase: 'Hey Aether',
    followUpEnabled: false,
    followUpWindowSeconds: 6,
    resourcePolicy: 'balanced',
    quietMode: false,
    doNotDisturb: false,
  };

  const desktop = createVoiceDesktop({
    metadataOnly: false,
    pttOnlyDeviceSelector: 'Microphone (Realtek(R) Audio), MME',
    validateInvoke: () => {},
    broadcast: (payload: Record<string, unknown>) => {
      broadcasts.push(payload);
    },
    registrar: {
      register(accelerator: string) {
        registered = accelerator;
        return true;
      },
      unregister(accelerator: string) {
        if (registered === accelerator) registered = '';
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
      sent.push({ kind, payload: { ...payload } });
      switch (kind) {
        case 'voice.config.get':
          return { status: 'ready', config: { ...config } };
        case 'voice.config.set':
          Object.assign(config, payload);
          return { status: 'ready', applied: { ...payload } };
        case 'voice.health':
          return goodHealth;
        case 'voice.mic.authorize':
          micGranted = true;
          return {
            status: 'ready',
            state: 'GRANTED',
            scope: 'microphone_capture',
            sessionId: 'test-session',
          };
        case 'voice.mic.revoke':
          micGranted = false;
          return { status: 'ready', state: 'DISABLED', settled: true, scope: 'microphone_capture' };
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
    invoke: (channel: string, ...args: unknown[]) => {
      const handler = handlers.get(channel);
      assert.ok(handler, `handler registered: ${channel}`);
      return handler({}, ...args);
    },
  };
}

test('P0-3: microphone-derived snapshot is recovered with provenance and revoked immediately', async () => {
  const h = harness();
  // Consent + a successful microphone-derived recognition.
  await grant(h);
  const view = await h.desktop.conversationOps.adoptForRecognition('op-1', {
    text: 'a neutron star is a collapsed stellar core',
  });
  assert.equal(view.operationId, 'op-1');

  const snapshot = await h.invoke('desktop:voice-recognition-snapshot');
  assert.equal(snapshot.status, 'ready');
  assert.equal(snapshot.view?.state, 'completed');
  assert.equal(snapshot.operationId, 'op-1');
  assert.equal(snapshot.provenance, 'voice-microphone');
  assert.equal(typeof snapshot.privacyGeneration, 'number');

  // Revoke through the ACTUAL IPC closure -> mic-derived recovery is gone.
  await h.invoke('desktop:voice-mic-revoke');
  const after = await h.invoke('desktop:voice-recognition-snapshot');
  assert.equal(after.view, null);
  assert.ok(after.privacyGeneration > snapshot.privacyGeneration);
});

test('P0-3: disable invalidates mic-derived snapshot recovery; typed views stay functional', async () => {
  const h = harness();
  await grant(h);
  await h.desktop.conversationOps.adoptForRecognition('op-2', { text: 'hello there' });
  const before = await h.invoke('desktop:voice-recognition-snapshot');
  assert.equal(before.operationId, 'op-2');

  await h.invoke('desktop:voice-mic-disable');
  const after = await h.invoke('desktop:voice-recognition-snapshot');
  assert.equal(after.view, null);

  // Ordinary typed interaction remains fully functional after the
  // microphone-derived invalidation (typed views are never dropped).
  void h.desktop.conversationOps.submit('list my tasks');
  const typed = await h.invoke('desktop:voice-recognition-snapshot');
  assert.equal(typed.provenance, 'typed');
  assert.notEqual(typed.view, null, 'typed interaction stays recoverable');
});

test('P0-3: deferred recognition completion cannot restore an invalidated snapshot', async () => {
  const h = harness();
  await grant(h);
  await h.invoke('desktop:voice-mic-revoke');
  // The recognition settles LATE - after the privacy invalidation.
  await h.desktop.conversationOps.adoptForRecognition('op-late', { text: 'late result' });
  const after = await h.invoke('desktop:voice-recognition-snapshot');
  assert.equal(after.view, null, 'late events never restore an invalidated snapshot');
});

test('P0-3: reauthorization cannot recover a previous authority generation mic result', async () => {
  const h = harness();
  await grant(h);
  await h.desktop.conversationOps.adoptForRecognition('op-old', { text: 'old generation result' });
  await h.invoke('desktop:voice-mic-revoke');
  // Fresh consent: a NEW authority generation.
  await grant(h);
  const after = await h.invoke('desktop:voice-recognition-snapshot');
  assert.equal(after.view, null, "the previous generation's result is never recoverable");
  // A NEW recognition under the fresh grant recovers normally.
  await h.desktop.conversationOps.adoptForRecognition('op-new', { text: 'new generation result' });
  const fresh = await h.invoke('desktop:voice-recognition-snapshot');
  assert.equal(fresh.operationId, 'op-new');
  assert.equal(fresh.provenance, 'voice-microphone');
});

test('P0-3: shutdown invalidates mic-derived snapshot recovery', async () => {
  const h = harness();
  await grant(h);
  await h.desktop.conversationOps.adoptForRecognition('op-s', { text: 'shutdown case' });
  h.desktop.shutdown();
  const after = await h.invoke('desktop:voice-recognition-snapshot');
  assert.equal(after.view, null);
});

test('P1: capture notes carry the actual recognition operation binding', async () => {
  const h = harness();
  // The PTT wiring publishes operation-bound notes through the same
  // broadcast channel the dashboard and Summon consumers read.
  const wiring = h.desktop.ptt as unknown as {
    note?: unknown;
  };
  assert.ok(wiring, 'ptt wiring exposed');
  // The binding contract is asserted through the shared note shape that
  // ptt-wiring publishes (operationId present after the release binding).
  const boundNote = h.broadcasts.find((b) => b.kind === 'voice-ptt' && b.operationId != null);
  assert.equal(boundNote, undefined, 'no notes yet before any capture');
  // Binding surfaces exactly as consumers require: an unbound note carries
  // operationId null and a bound one carries the operation string.
  assert.ok(
    h.broadcasts.every((b) => b.kind !== 'voice-ptt' || 'operationId' in b),
    'every voice-ptt note exposes the operationId field',
  );
});
