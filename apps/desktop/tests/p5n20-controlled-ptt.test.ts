import { register } from 'node:module';
import assert from 'node:assert/strict';
import test from 'node:test';

register('./electron-alias.mjs', import.meta.url);
const { createVoiceDesktop } = await import('../electron/voice-desktop.ts');

const selector = 'Microphone (Realtek(R) Audio), MME';

const goodHealth = {
  microphone: 'DISABLED',
  lifecycle: 'DISABLED',
  components: [
    {
      component: 'wake_word.disabled',
      state: 'UNAVAILABLE',
      kind: 'runtime',
    },
    {
      component: 'microphone.sounddevice',
      state: 'AVAILABLE',
      kind: 'microphone',
    },
  ],
};

type Handler = (event: unknown, ...args: unknown[]) => unknown;

type Result = {
  accepted?: boolean;
  verified?: boolean;
  state?: string;
  backend?: { status?: string; reason?: string };
};

function harness(deviceSelector: string | null = selector) {
  const handlers = new Map<string, Handler>();
  const sent: Array<{
    kind: string;
    payload: Record<string, unknown>;
  }> = [];

  const config: Record<string, unknown> = {
    wakePhrase: 'Hey Aether',
    followUpEnabled: false,
    followUpWindowSeconds: 6,
    resourcePolicy: 'balanced',
    quietMode: false,
    doNotDisturb: false,
  };

  let configOverride: unknown;
  let healthReply: unknown = goodHealth;
  let registered = '';

  const desktop = createVoiceDesktop({
    metadataOnly: false,
    pttOnlyDeviceSelector: deviceSelector,
    validateInvoke: () => {},
    broadcast: () => {},
    registrar: {
      register(accelerator) {
        registered = accelerator;
        return true;
      },
      unregister(accelerator) {
        if (registered === accelerator) registered = '';
      },
      isRegistered(accelerator) {
        return registered === accelerator;
      },
    },
    createAmbientShell: () => {
      throw new Error('No ambient window required');
    },
    ipcHandle: (channel, handler) => {
      handlers.set(channel, handler as Handler);
    },
    backendRequest: async (kind, payload) => {
      sent.push({ kind, payload: { ...payload } });

      switch (kind) {
        case 'voice.config.get':
          return configOverride ?? {
            status: 'ready',
            config: { ...config },
          };

        case 'voice.config.set':
          Object.assign(config, payload);
          return { status: 'ready', applied: { ...payload } };

        case 'voice.health':
          return healthReply;

        case 'voice.mic.authorize':
          return {
            status: 'ready',
            state: 'GRANTED',
            scope: 'microphone_capture',
            sessionId: 'test-session',
          };

        case 'voice.mic.revoke':
          return {
            status: 'ready',
            state: 'DISABLED',
            settled: true,
            scope: 'microphone_capture',
          };

        default:
          throw new Error(`Unexpected backend request: ${kind}`);
      }
    },
  });

  return {
    desktop,
    calls: (kind: string) => sent.filter(e => e.kind === kind),
    setHealth: (value: unknown) => { healthReply = value; },
    setConfig: (value: unknown) => { configOverride = value; },
    async invoke(channel: string, ...args: unknown[]): Promise<Result> {
      const handler = handlers.get(channel);
      assert.ok(handler, channel);
      return await handler({}, ...args) as Result;
    },
  };
}

type Harness = ReturnType<typeof harness>;

async function prepare(h: Harness, ptt = true) {
  const result = await h.invoke('desktop:voice-settings', {
    microphoneEnabled: true,
    pushToTalkEnabled: ptt,
    pushToTalkShortcut: ptt ? 'CommandOrControl+Shift+Space' : '',
    wakeWordEnabled: false,
    followUpEnabled: false,
  });

  assert.equal(result.accepted, true);
}

async function assertRefused(h: Harness, reason: string) {
  const result = await h.invoke('desktop:voice-mic-enable');

  assert.equal(result.backend?.status, 'refused');
  assert.equal(result.backend?.reason, reason);
  assert.equal(h.calls('voice.mic.authorize').length, 0);
  assert.equal(h.calls('voice.ptt.press').length, 0);
  assert.equal(h.desktop.provider.captureAdmissionAllowed, false);
}

test('P5-N20: exact selector reaches authenticated authorization; consent stays idle', async () => {
  const h = harness();

  try {
    await prepare(h);

    const result = await h.invoke('desktop:voice-mic-enable');

    assert.equal(result.state, 'GRANTED');
    assert.equal(h.desktop.provider.micState.activity, 'idle');
    assert.equal(h.desktop.provider.captureAdmissionAllowed, true);

    assert.deepEqual(
      h.calls('voice.mic.authorize').map(e => e.payload),
      [{ deviceId: selector }],
    );

    assert.equal(h.calls('voice.ptt.press').length, 0);
  } finally {
    h.desktop.shutdown();
  }
});

test('P5-N20: missing and numeric-string selectors fail closed', async () => {
  for (const invalid of [null, '', '1']) {
    const h = harness(invalid);

    try {
      await prepare(h);
      await assertRefused(h, 'explicit_microphone_device_required');
    } finally {
      h.desktop.shutdown();
    }
  }
});

test('P5-N20: no registered PTT prerequisite means no consent', async () => {
  const h = harness();

  try {
    await prepare(h, false);
    await assertRefused(h, 'controlled_ptt_prerequisites_unmet');
  } finally {
    h.desktop.shutdown();
  }
});

test('P5-N20: authoritative follow-up enabled is refused', async () => {
  const h = harness();

  try {
    await prepare(h);
    h.setConfig({
      status: 'ready',
      config: { followUpEnabled: true },
    });
    await assertRefused(h, 'follow_up_disablement_unverified');
  } finally {
    h.desktop.shutdown();
  }
});

test('P5-N20: absent follow-up readback is refused', async () => {
  const h = harness();

  try {
    await prepare(h);
    h.setConfig({ status: 'ready', config: {} });
    await assertRefused(h, 'follow_up_disablement_unverified');
  } finally {
    h.desktop.shutdown();
  }
});

test('P5-N20: active wake runtime is refused', async () => {
  const h = harness();

  try {
    await prepare(h);
    h.setHealth({
      ...goodHealth,
      components: [
        ...goodHealth.components,
        {
          component: 'wake_word.openwakeword',
          state: 'AVAILABLE',
          kind: 'runtime',
        },
      ],
    });
    await assertRefused(h, 'wake_word_disablement_unverified');
  } finally {
    h.desktop.shutdown();
  }
});

test('P5-N20: unavailable physical microphone is refused', async () => {
  const h = harness();

  try {
    await prepare(h);
    h.setHealth({
      ...goodHealth,
      components: [goodHealth.components[0]],
    });
    await assertRefused(h, 'physical_microphone_runtime_unavailable');
  } finally {
    h.desktop.shutdown();
  }
});

test('P5-N20: malformed runtime health is refused', async () => {
  const h = harness();

  try {
    await prepare(h);
    h.setHealth({ components: 'invalid' });
    await assertRefused(h, 'voice_runtime_health_unverified');
  } finally {
    h.desktop.shutdown();
  }
});

test('P5-N20: automatic listening cannot be enabled through settings', async () => {
  const h = harness();

  try {
    await prepare(h);

    for (const update of [
      { wakeWordEnabled: true },
      { followUpEnabled: true },
    ]) {
      const result = await h.invoke('desktop:voice-settings', update);
      assert.equal(result.accepted, false);
    }

    assert.equal(h.desktop.provider.currentSettings.wakeWordEnabled, false);
    assert.equal(h.desktop.provider.currentSettings.followUpEnabled, false);
    assert.equal(h.calls('voice.mic.authorize').length, 0);
  } finally {
    h.desktop.shutdown();
  }
});

test('P5-N20: mixed forbidden settings preserve microphone disable', async () => {
  const h = harness();

  try {
    await prepare(h);
    await h.invoke('desktop:voice-mic-enable');
    assert.equal(h.desktop.provider.captureAdmissionAllowed, true);

    const pending = h.invoke('desktop:voice-settings', {
      microphoneEnabled: false,
      followUpEnabled: true,
    });

    assert.equal(h.desktop.provider.captureAdmissionAllowed, false);

    const result = await pending;

    assert.equal(result.accepted, false);
    assert.equal(h.desktop.provider.currentSettings.microphoneEnabled, false);
    assert.equal(h.desktop.provider.currentSettings.followUpEnabled, false);
    assert.equal(h.calls('voice.mic.revoke').length, 1);
  } finally {
    h.desktop.shutdown();
  }
});

for (const action of ['revoke', 'shutdown'] as const) {
  test(`P5-N20: ${action} during health readback prevents authorization`, async () => {
    const h = harness();

    try {
      await prepare(h);

      let finishHealth!: (value: unknown) => void;

      h.setHealth(new Promise(resolve => {
        finishHealth = resolve;
      }));

      const consent = h.invoke('desktop:voice-mic-enable');

      await new Promise(resolve => setImmediate(resolve));

      assert.equal(h.calls('voice.health').length, 1);

      const revoke = action === 'revoke'
        ? h.invoke('desktop:voice-mic-revoke')
        : undefined;

      if (action === 'shutdown') h.desktop.shutdown();

      finishHealth(goodHealth);

      const result = await consent;

      if (revoke) await revoke;

      assert.equal(result.backend?.status, 'refused');
      assert.equal(result.backend?.reason, 'privacy_authority_changed');
      assert.equal(h.calls('voice.mic.authorize').length, 0);
      assert.equal(h.desktop.provider.captureAdmissionAllowed, false);
    } finally {
      h.desktop.shutdown();
    }
  });
}