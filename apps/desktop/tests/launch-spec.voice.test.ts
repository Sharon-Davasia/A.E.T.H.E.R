/**
 * Voice runtime provisioning through the real launch resolver (Phase 5,
 * blocker 2).  The typed allowlist forwards exactly the approved voice
 * configuration — never arbitrary environment — and restricted launches
 * (metadata-only, controlled, acceptance-fixture) carry none of it.
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { join } from 'node:path';

import {
  resolveBackendLaunchSpec,
  VOICE_ENGINE_SELECTIONS,
  VOICE_ASSET_PREFIXES,
} from '../electron/launch-spec';

const ENV_BASE = {
  SystemRoot: 'C:\\Windows',
  AETHER_DEV_PYTHON: '/usr/bin/python3',
} as Record<string, string | undefined>;

function ordinary(extra: Record<string, string | undefined>) {
  return resolveBackendLaunchSpec({
    packaged: false,
    platform: 'linux',
    appRoot: join('/app', 'apps', 'desktop'),
    resourcesPath: '/resources',
    userDataPath: '/user',
    env: { ...ENV_BASE, ...extra },
  });
}

test('approved voice configuration reaches an ordinary backend launch', () => {
  const spec = ordinary({
    AETHER_VOICE_RUNTIME_ROOT: '/opt/aether-runtimes',
    AETHER_VOICE_WAKE: 'openwakeword',
    AETHER_VOICE_VAD: 'silero',
    AETHER_VOICE_TTS: 'kokoro',
    AETHER_VOICE_KOKORO_MODEL_PATH: '/opt/aether-runtimes/kokoro/model.onnx',
    AETHER_VOICE_KOKORO_MODEL_MANIFEST: '/opt/aether-runtimes/kokoro/manifest.json',
    AETHER_VOICE_KOKORO_MODEL_MANIFEST_SHA256: 'A'.repeat(64),
  });
  assert.equal(spec.env.AETHER_VOICE_RUNTIME_ROOT, '/opt/aether-runtimes');
  assert.equal(spec.env.AETHER_VOICE_WAKE, 'openwakeword');
  assert.equal(spec.env.AETHER_VOICE_VAD, 'silero');
  assert.equal(spec.env.AETHER_VOICE_KOKORO_MODEL_PATH, '/opt/aether-runtimes/kokoro/model.onnx');
  assert.equal(spec.env.AETHER_VOICE_KOKORO_MODEL_MANIFEST_SHA256, 'a'.repeat(64));
});

test('unknown engine selections refuse the launch', () => {
  assert.throws(() => ordinary({ AETHER_VOICE_TTS: 'cloud-tts' }), /Invalid voice engine selection/);
});

test('relative asset paths and malformed pins refuse the launch', () => {
  assert.throws(() => ordinary({ AETHER_VOICE_RUNTIME_ROOT: 'relative/root' }), /Invalid voice runtime root/);
  assert.throws(
    () => ordinary({ AETHER_VOICE_PIPER_VOICE_PATH: 'relative/voice.onnx' }),
    /Invalid voice asset path/,
  );
  assert.throws(
    () => ordinary({ AETHER_VOICE_PIPER_VOICE_MANIFEST_SHA256: 'not-a-digest' }),
    /Invalid voice manifest pin/,
  );
});

test('arbitrary environment is never forwarded by prefix', () => {
  const spec = ordinary({
    AETHER_VOICE_EVIL: 'exfiltrate',
    AETHER_VOICE_KOKORO_MODEL_PATH_EXTRA: 'x',
  } as Record<string, string | undefined>);
  assert.equal(spec.env.AETHER_VOICE_EVIL, undefined);
  assert.equal(spec.env.AETHER_VOICE_KOKORO_MODEL_PATH_EXTRA, undefined);
});

test('metadata-only launches carry no voice configuration', () => {
  const spec = resolveBackendLaunchSpec({
    packaged: false,
    platform: 'linux',
    appRoot: join('/app', 'apps', 'desktop'),
    resourcesPath: '/resources',
    userDataPath: '/user',
    env: {
      ...ENV_BASE,
      AETHER_METADATA_ONLY_LAUNCH: '1',
      AETHER_APP_DB: '/data/AETHER-Phase2-MetadataOnly-x/storage/app.sqlite3',
      AETHER_VOICE_TTS: 'kokoro',
    },
  });
  assert.equal(spec.env.AETHER_VOICE_TTS, undefined);
});

test('acceptance-fixture launches carry no voice configuration', () => {
  const spec = resolveBackendLaunchSpec({
    packaged: false,
    platform: 'linux',
    appRoot: join('/app', 'apps', 'desktop'),
    resourcesPath: '/resources',
    userDataPath: '/user',
    env: {
      ...ENV_BASE,
      AETHER_ACCEPTANCE_MODE: 'fixture',
      AETHER_FIXTURE_DB: '/data/AETHER-Phase2-Fixture-x/storage/app.sqlite3',
      AETHER_VOICE_TTS: 'kokoro',
    },
  });
  assert.equal(spec.env.AETHER_VOICE_TTS, undefined);
});

test('controlled entry carries no voice configuration', () => {
  const spec = resolveBackendLaunchSpec({
    packaged: false,
    platform: 'linux',
    appRoot: join('/app', 'apps', 'desktop'),
    resourcesPath: '/resources',
    userDataPath: '/user',
    env: {
      ...ENV_BASE,
      AETHER_PHASE3_AUTHORIZATION: '/auth/grant.json',
      AETHER_VOICE_WAKE: 'openwakeword',
    },
  });
  assert.equal(spec.env.AETHER_VOICE_WAKE, undefined);
});

test('the allowlist covers every approved identity and engine', () => {
  assert.equal(VOICE_ENGINE_SELECTIONS.AETHER_VOICE_TTS.length, 2);
  assert.ok(VOICE_ASSET_PREFIXES.includes('AETHER_VOICE_STT_RUNTIME'));
  assert.ok(VOICE_ASSET_PREFIXES.includes('AETHER_VOICE_KOKORO_VOICE'));
});
