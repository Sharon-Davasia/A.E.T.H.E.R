/**
 * Cross-language voice-config session regression: the REAL Python channel
 * service (`aether.channel.service`) spoken to by the REAL `BackendClient`.
 *
 * Native evidence this reproduces
 * -------------------------------
 * Electron authenticated and a GUI ping succeeded; opening Summon was
 * followed by "Backend channel failed closed", Task Pulse unavailable, and
 * both observed Python processes disappearing before typed submission.
 * The ambient refresh reads notification state, which calls
 * voice.config.get before voice.task.pulse.  VoiceBridge.config_get returns
 * followUpWindowSeconds from VoiceConfig (Python float 6.0); the production
 * Python canonical serializer emits 6.0 while the production TypeScript
 * parser reserializes the parsed number as 6 and rejects the frame as
 * non-canonical.  The notification handler catches the rejection and the
 * next request finds an offline session (fail closed).
 *
 * Sequence (exactly the native one): authenticate -> ping ->
 * voice.config.get with default settings -> voice.task.pulse -> ping again,
 * ALL on one authenticated session.  Set/readback is exercised for a whole
 * duration and for a fractional duration (0.5).
 *
 * Nothing is mocked on either side; the only synthetic part is the storage:
 * a disposable fixture database under the OS temp directory.  No model
 * weights, no inference, no audio hardware, no owner storage.  Mic and wake
 * are disabled for the launch.
 */
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import test from 'node:test';
import { BackendClient, type BackendLaunchSpec } from '../electron/backend-client';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const BACKEND_ROOT = resolve(ROOT, '..', '..', 'backend');
const SKIP_REASON = 'no Python interpreter with aether installed importable (set AETHER_DEV_PYTHON to an environment with the backend package installed, e.g. backend/.venv)';

function probePython(): { executable: string; version: string } | undefined {
  const repoVenv = process.platform === 'win32'
    ? resolve(BACKEND_ROOT, '.venv', 'Scripts', 'python.exe')
    : resolve(BACKEND_ROOT, '.venv', 'bin', 'python');
  const candidates = [
    process.env.AETHER_DEV_PYTHON,
    repoVenv,
    process.platform === 'win32' ? 'python' : '/usr/bin/python3',
  ].filter((value): value is string => typeof value === 'string' && value.length > 0);
  for (const executable of candidates) {
    try {
      execFileSync(
        executable,
        ['-P', '-I', '-B', '-c', 'import aether.channel.service'],
        { encoding: 'utf8', env: { PATH: dirname(executable) }, stdio: ['ignore', 'pipe', 'pipe'] },
      );
      const version = execFileSync(
        executable,
        ['-B', '-c', 'import platform; print(platform.python_version())'],
        { encoding: 'utf8' },
      ).trim();
      if (process.platform === 'win32') assert.equal(version, '3.12.10');
      return { executable, version };
    } catch {
      // Try the next candidate.
    }
  }
  return undefined;
}

const probed = probePython();

function launchSpecFor(executable: string, env: NodeJS.ProcessEnv): BackendLaunchSpec {
  const runtimeDir = dirname(executable);
  const systemRoot = process.env.SystemRoot ?? 'C:\\Windows';
  const base = process.platform === 'win32'
    ? { SYSTEMROOT: systemRoot, WINDIR: systemRoot, PATH: `${runtimeDir};${systemRoot}\\System32` }
    : { PATH: `${runtimeDir}:/usr/bin:/bin`, LANG: 'C.UTF-8', LC_ALL: 'C.UTF-8' };
  return {
    executable,
    args: ['-P', '-I', '-B', '-u', '-m', 'aether.channel.service'],
    cwd: BACKEND_ROOT,
    env: {
      ...base,
      // Ordinary isolated test launch: mic and wake disabled.
      AETHER_VOICE_MIC: 'disabled',
      AETHER_VOICE_WAKE: 'disabled',
      ...env,
    },
    expectedPythonVersion: probed?.version,
  };
}

/** Run one named operation so a failure names the FIRST failing operation. */
async function op<T>(name: string, run: () => Promise<T>): Promise<T> {
  try {
    return await run();
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    throw new Error(`operation ${name} failed: ${message}`, { cause: error });
  }
}

interface Fixture {
  client: BackendClient;
  database: string;
  root: string;
}

async function withClient(
  run: (fixture: Fixture) => Promise<void>,
): Promise<void> {
  assert.ok(probed);
  const root = mkdtempSync(join(tmpdir(), 'aether-voice-config-'));
  const database = join(root, 'storage', 'tasks.sqlite3');
  const client = new BackendClient({
    launchSpec: () => launchSpecFor(probed.executable, { AETHER_APP_DB: database }),
  });
  try {
    await run({ client, database, root });
  } finally {
    await client.stop();
    rmSync(root, { recursive: true, force: true });
  }
}

test(
  'Summon refresh survives one authenticated session: default config read, task pulse, final ping',
  { skip: probed ? false : SKIP_REASON, timeout: 120_000 },
  async () => {
    await withClient(async ({ client }) => {
      const started = await op('authenticate', () => client.start());
      assert.equal(started.state, 'ready', started.message);
      const session = client.sessionMarker();

      const pong = await op('ping (before)', () => client.ping());
      assert.match(pong, /Authenticated control ping completed/);

      // The operation that failed first in the native run.
      const config = await op('voice.config.get (defaults)', () =>
        client.voiceRequest('voice.config.get', {})) as {
          status?: string;
          config?: { followUpWindowSeconds?: number };
        };
      assert.equal(config.status, 'ready');
      assert.equal(typeof config.config?.followUpWindowSeconds, 'number');
      assert.equal(config.config?.followUpWindowSeconds, 6);

      const pulse = await op('voice.task.pulse', () =>
        client.voiceRequest('voice.task.pulse', {})) as { status?: string };
      assert.equal(pulse.status, 'ready');

      // The session must still be the ORIGINAL authenticated session.
      assert.equal(client.sessionMarker(), session);
      const finalPong = await op('ping (after)', () => client.ping());
      assert.match(finalPong, /Authenticated control ping completed/);
      assert.equal(client.sessionMarker(), session);
    });
  },
);

test(
  'set/readback: whole follow-up duration round-trips on one session',
  { skip: probed ? false : SKIP_REASON, timeout: 120_000 },
  async () => {
    await withClient(async ({ client }) => {
      const started = await op('authenticate', () => client.start());
      assert.equal(started.state, 'ready', started.message);
      const session = client.sessionMarker();

      const applied = await op('voice.config.set (whole 5)', () =>
        client.voiceRequest('voice.config.set', { followUpWindowSeconds: 5 })) as {
          status?: string;
          applied?: { followUpWindowSeconds?: number };
        };
      assert.equal(applied.status, 'ready');
      assert.equal(applied.applied?.followUpWindowSeconds, 5);

      const readback = await op('voice.config.get (whole readback)', () =>
        client.voiceRequest('voice.config.get', {})) as {
          config?: { followUpWindowSeconds?: number };
        };
      assert.equal(readback.config?.followUpWindowSeconds, 5);

      assert.equal(client.sessionMarker(), session);
      await op('ping (after whole round-trip)', () => client.ping());
    });
  },
);

test(
  'set/readback: fractional follow-up duration 0.5 is preserved on one session',
  { skip: probed ? false : SKIP_REASON, timeout: 120_000 },
  async () => {
    await withClient(async ({ client }) => {
      const started = await op('authenticate', () => client.start());
      assert.equal(started.state, 'ready', started.message);
      const session = client.sessionMarker();

      const applied = await op('voice.config.set (fractional 0.5)', () =>
        client.voiceRequest('voice.config.set', { followUpWindowSeconds: 0.5 })) as {
          status?: string;
          applied?: { followUpWindowSeconds?: number };
        };
      assert.equal(applied.status, 'ready');
      assert.equal(applied.applied?.followUpWindowSeconds, 0.5);

      const readback = await op('voice.config.get (fractional readback)', () =>
        client.voiceRequest('voice.config.get', {})) as {
          config?: { followUpWindowSeconds?: number };
        };
      assert.equal(readback.config?.followUpWindowSeconds, 0.5);

      assert.equal(client.sessionMarker(), session);
      await op('ping (after fractional round-trip)', () => client.ping());
    });
  },
);
