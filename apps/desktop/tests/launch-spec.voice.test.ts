/**
 * Voice runtime provisioning through the real launch resolver (Phase 5,
 * blocker 2).  The typed allowlist forwards exactly the approved voice
 * configuration — never arbitrary environment — and restricted launches
 * (metadata-only, controlled, acceptance-fixture) carry none of it.
 *
 * The resolver validates and canonicalizes paths with NATIVE `node:path`
 * normalization.  Synthetic absolute paths are therefore constructed for the
 * running platform (POSIX `/opt/...` or Windows `D:\...`), and every expected
 * value is derived independently through the explicit `win32`/`posix` path
 * API — never through the resolver under test.  On Windows hosts these are
 * the explicit Windows-compatible coverage.
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { posix, win32 } from 'node:path';

import {
  resolveBackendLaunchSpec,
  VOICE_ENGINE_SELECTIONS,
  VOICE_ASSET_PREFIXES,
} from '../electron/launch-spec';


const WINDOWS = process.platform === 'win32';
const pathApi = WINDOWS ? win32 : posix;
const NATIVE_PLATFORM = WINDOWS ? 'win32' : 'linux';

// Native-canonical synthetic absolute inputs: `resolve()` is idempotent on
// them, so canonical expected values equal the independently joined forms.
const RUNTIME_ROOT = WINDOWS ? 'D:\\aether-runtimes' : '/opt/aether-runtimes';
const KOKORO_MODEL = pathApi.join(RUNTIME_ROOT, 'kokoro', 'model.onnx');
const KOKORO_MANIFEST = pathApi.join(RUNTIME_ROOT, 'kokoro', 'manifest.json');
const APP_ROOT = WINDOWS ? 'D:\\app\\apps\\desktop' : pathApi.join('/app', 'apps', 'desktop');
const RESOURCES = WINDOWS ? 'D:\\resources' : '/resources';
const USER_DATA = WINDOWS ? 'D:\\user' : '/user';
const METADATA_DB = WINDOWS
  ? 'D:\\data\\AETHER-Phase2-MetadataOnly-x\\storage\\app.sqlite3'
  : '/data/AETHER-Phase2-MetadataOnly-x/storage/app.sqlite3';
const FIXTURE_DB = WINDOWS
  ? 'D:\\data\\AETHER-Phase2-Fixture-x\\storage\\app.sqlite3'
  : '/data/AETHER-Phase2-Fixture-x/storage/app.sqlite3';
const DEV_PYTHON = WINDOWS ? 'D:\\usr\\bin\\python3.exe' : '/usr/bin/python3';
const AUTH_GRANT = WINDOWS ? 'D:\\auth\\grant.json' : '/auth/grant.json';

const ENV_BASE = {
  SystemRoot: 'C:\\Windows',
  AETHER_DEV_PYTHON: DEV_PYTHON,
} as Record<string, string | undefined>;

function ordinary(extra: Record<string, string | undefined>) {
  return resolveBackendLaunchSpec({
    packaged: false,
    platform: NATIVE_PLATFORM,
    appRoot: APP_ROOT,
    resourcesPath: RESOURCES,
    userDataPath: USER_DATA,
    env: { ...ENV_BASE, ...extra },
  });
}

test('approved voice configuration reaches an ordinary backend launch', () => {
  const spec = ordinary({
    AETHER_VOICE_RUNTIME_ROOT: RUNTIME_ROOT,
    AETHER_VOICE_WAKE: 'openwakeword',
    AETHER_VOICE_VAD: 'silero',
    AETHER_VOICE_TTS: 'kokoro',
    AETHER_VOICE_KOKORO_MODEL_PATH: KOKORO_MODEL,
    AETHER_VOICE_KOKORO_MODEL_MANIFEST: KOKORO_MANIFEST,
    AETHER_VOICE_KOKORO_MODEL_MANIFEST_SHA256: 'A'.repeat(64),
  });
  // Exact voice environment allowlist, runtime root and individual asset
  // paths: canonical values equal the independently derived forms.
  assert.equal(spec.env.AETHER_VOICE_RUNTIME_ROOT, RUNTIME_ROOT);
  assert.equal(spec.env.AETHER_VOICE_WAKE, 'openwakeword');
  assert.equal(spec.env.AETHER_VOICE_VAD, 'silero');
  assert.equal(spec.env.AETHER_VOICE_KOKORO_MODEL_PATH, KOKORO_MODEL);
  // Manifest byte pins are normalized to lowercase hex exactly.
  assert.equal(spec.env.AETHER_VOICE_KOKORO_MODEL_MANIFEST_SHA256, 'a'.repeat(64));
});

test('every individual model/runtime/voice path and manifest reaches the launch', () => {
  const pins: Record<string, string | undefined> = {};
  const paths: Record<string, string | undefined> = {};
  for (const prefix of VOICE_ASSET_PREFIXES) {
    paths[`${prefix}_PATH`] = pathApi.join(RUNTIME_ROOT, prefix.toLowerCase(), 'asset.bin');
    paths[`${prefix}_MANIFEST`] = pathApi.join(RUNTIME_ROOT, prefix.toLowerCase(), 'manifest.json');
    pins[`${prefix}_MANIFEST_SHA256`] = String(Number(prefix.length)).padStart(64, '0');
  }
  const spec = ordinary({ AETHER_VOICE_RUNTIME_ROOT: RUNTIME_ROOT, ...paths, ...pins });
  for (const prefix of VOICE_ASSET_PREFIXES) {
    assert.equal(spec.env[`${prefix}_PATH`], paths[`${prefix}_PATH`]);
    assert.equal(spec.env[`${prefix}_MANIFEST`], paths[`${prefix}_MANIFEST`]);
    assert.equal(spec.env[`${prefix}_MANIFEST_SHA256`], pins[`${prefix}_MANIFEST_SHA256`]);
  }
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
  assert.throws(
    () => ordinary({ AETHER_VOICE_PIPER_VOICE_MANIFEST_SHA256: 'A'.repeat(63) }),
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
    platform: NATIVE_PLATFORM,
    appRoot: APP_ROOT,
    resourcesPath: RESOURCES,
    userDataPath: USER_DATA,
    env: {
      ...ENV_BASE,
      AETHER_METADATA_ONLY_LAUNCH: '1',
      AETHER_APP_DB: METADATA_DB,
      AETHER_VOICE_TTS: 'kokoro',
    },
  });
  assert.equal(spec.env.AETHER_VOICE_TTS, undefined);
  assert.equal(spec.env.AETHER_VOICE_RUNTIME_ROOT, undefined);
});

test('acceptance-fixture launches carry no voice configuration', () => {
  const spec = resolveBackendLaunchSpec({
    packaged: false,
    platform: NATIVE_PLATFORM,
    appRoot: APP_ROOT,
    resourcesPath: RESOURCES,
    userDataPath: USER_DATA,
    env: {
      ...ENV_BASE,
      AETHER_ACCEPTANCE_MODE: 'fixture',
      AETHER_FIXTURE_DB: FIXTURE_DB,
      AETHER_VOICE_TTS: 'kokoro',
    },
  });
  assert.equal(spec.env.AETHER_VOICE_TTS, undefined);
});

test('controlled entry carries no voice configuration', () => {
  const spec = resolveBackendLaunchSpec({
    packaged: false,
    platform: NATIVE_PLATFORM,
    appRoot: APP_ROOT,
    resourcesPath: RESOURCES,
    userDataPath: USER_DATA,
    env: {
      ...ENV_BASE,
      AETHER_PHASE3_AUTHORIZATION: AUTH_GRANT,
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

test('production path validation is not weakened: non-absolute roots still refuse', () => {
  // Windows-style drive-relative and UNC roots must refuse on the running
  // platform's absolute rules; the production validator is unchanged.
  assert.throws(
    () => ordinary({ AETHER_VOICE_RUNTIME_ROOT: WINDOWS ? 'C:relative\\root' : 'opt/aether' }),
    /Invalid voice runtime root/,
  );
});

test('model runtime numerics reach an ordinary launch and are canonicalized', () => {
  const spec = ordinary({
    AETHER_GPU_LAYERS: '32',
    AETHER_CONTEXT_TOKENS: '4096',
    AETHER_MAX_OUTPUT_TOKENS: '0256',
    AETHER_VOICE_STT_TMPDIR: pathApi.join(RUNTIME_ROOT, 'stt-temp'),
  });
  assert.equal(spec.env.AETHER_GPU_LAYERS, '32');
  assert.equal(spec.env.AETHER_CONTEXT_TOKENS, '4096');
  assert.equal(spec.env.AETHER_MAX_OUTPUT_TOKENS, '256');
  assert.equal(spec.env.AETHER_VOICE_STT_TMPDIR, pathApi.join(RUNTIME_ROOT, 'stt-temp'));
});

test('out-of-range, malformed or relative model settings refuse the launch', () => {
  assert.throws(() => ordinary({ AETHER_GPU_LAYERS: '257' }), /Invalid model numeric setting/);
  assert.throws(() => ordinary({ AETHER_CONTEXT_TOKENS: '511' }), /Invalid model numeric setting/);
  assert.throws(() => ordinary({ AETHER_MAX_OUTPUT_TOKENS: '0' }), /Invalid model numeric setting/);
  assert.throws(() => ordinary({ AETHER_GPU_LAYERS: '-1' }), /Invalid model numeric setting/);
  assert.throws(() => ordinary({ AETHER_GPU_LAYERS: 'all' }), /Invalid model numeric setting/);
  assert.throws(
    () => ordinary({ AETHER_VOICE_STT_TMPDIR: 'relative/stt-temp' }),
    /Invalid voice STT temporary directory/,
  );
});

test('restricted launches carry no model numerics or STT temporary directory', () => {
  const restricted = {
    AETHER_GPU_LAYERS: '32',
    AETHER_CONTEXT_TOKENS: '4096',
    AETHER_MAX_OUTPUT_TOKENS: '256',
    AETHER_VOICE_STT_TMPDIR: pathApi.join(RUNTIME_ROOT, 'stt-temp'),
    AETHER_VOICE_TTS: 'kokoro',
  } as Record<string, string | undefined>;
  const metadataOnly = resolveBackendLaunchSpec({
    packaged: false,
    platform: NATIVE_PLATFORM,
    appRoot: APP_ROOT,
    resourcesPath: RESOURCES,
    userDataPath: USER_DATA,
    env: { ...ENV_BASE, AETHER_METADATA_ONLY_LAUNCH: '1', AETHER_APP_DB: METADATA_DB, ...restricted },
  });
  for (const name of Object.keys(restricted)) {
    assert.equal(metadataOnly.env[name], undefined);
  }
  const fixture = resolveBackendLaunchSpec({
    packaged: false,
    platform: NATIVE_PLATFORM,
    appRoot: APP_ROOT,
    resourcesPath: RESOURCES,
    userDataPath: USER_DATA,
    env: { ...ENV_BASE, AETHER_ACCEPTANCE_MODE: 'fixture', AETHER_FIXTURE_DB: FIXTURE_DB, ...restricted },
  });
  for (const name of Object.keys(restricted)) {
    assert.equal(fixture.env[name], undefined);
  }
  const controlled = resolveBackendLaunchSpec({
    packaged: false,
    platform: NATIVE_PLATFORM,
    appRoot: APP_ROOT,
    resourcesPath: RESOURCES,
    userDataPath: USER_DATA,
    env: { ...ENV_BASE, AETHER_PHASE3_AUTHORIZATION: AUTH_GRANT, ...restricted },
  });
  for (const name of Object.keys(restricted)) {
    assert.equal(controlled.env[name], undefined);
  }
});
