/**
 * Post-update native regression (Phase 5 Part B controlled backend package
 * update): ONE focused operation through the PRODUCTION authenticated client
 * (`BackendClient`) and the PRODUCTION launch resolver
 * (`resolveBackendLaunchSpec`), against the real `aether.channel.service`:
 *
 *   authenticate -> ping -> voice.config.get -> voice.task.pulse -> ping
 *   again on the ORIGINAL session -> normal shutdown.
 *
 * Fresh isolated diagnostic database (AETHER_FIXTURE_DB under the OS temp
 * directory), microphone disabled, wake word disabled, and no model
 * inference (config/pulse/ping are non-inferential).  Mic and wake stay
 * disabled: no microphone device is ever opened.
 *
 * Owner runs this after `ApprovePackageUpdate`, with AETHER_DEV_PYTHON set
 * to the provisioned runtime interpreter, e.g.:
 *   $env:AETHER_DEV_PYTHON = 'D:\AETHER-Phase5-Runtimes\py312\Scripts\python.exe'
 *   npx tsx --test --test-concurrency=1 tests/package-update-regression.test.ts
 *
 * Skips explicitly when no Python interpreter with the backend installed is
 * available.  Privacy: this test never prints the bootstrap, keys, a MAC or
 * a raw frame body.
 */
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import test from 'node:test';

import { BackendClient } from '../electron/backend-client';
import { resolveBackendLaunchSpec } from '../electron/launch-spec';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const BACKEND_ROOT = resolve(ROOT, '..', '..', 'backend');
const SKIP_REASON = 'no Python interpreter with aether installed importable (set AETHER_DEV_PYTHON to the provisioned runtime interpreter)';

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
      return { executable, version };
    } catch {
      // Try the next candidate.
    }
  }
  return undefined;
}

const probed = probePython();

test(
  'post-update native regression: one authenticated session survives the Summon refresh sequence and shuts down normally',
  { skip: probed ? false : SKIP_REASON, timeout: 120_000 },
  async () => {
    assert.ok(probed);
    const root = mkdtempSync(join(tmpdir(), 'aether-package-update-regression-'));
    const database = join(root, 'storage', 'tasks.sqlite3');
    mkdirSync(dirname(database), { recursive: true });
    const spec = resolveBackendLaunchSpec({
      packaged: false,
      resourcesPath: join(root, 'unused-resources'),
      appRoot: ROOT,
      userDataPath: join(root, 'userdata'),
      platform: process.platform,
      env: {
        AETHER_DEV_PYTHON: probed.executable,
        // Fresh isolated diagnostic database; mic and wake disabled; no
        // model inference is requested by this sequence.
        AETHER_FIXTURE_DB: database,
        AETHER_VOICE_MIC: 'disabled',
        AETHER_VOICE_WAKE: 'disabled',
      },
    });
    spec.expectedPythonVersion = probed.version;
    const client = new BackendClient({ launchSpec: () => spec });
    try {
      // 1. Authenticate (the real MAGIC/key/challenge bootstrap).
      const started = await client.start();
      assert.equal(started.state, 'ready', started.message);
      const session = client.sessionMarker();

      // 2. Ping.
      const pong = await client.ping();
      assert.match(pong, /Authenticated control ping completed/);

      // 3. voice.config.get with default settings (the corrected response
      //    boundary emits the whole-number follow-up duration as a JSON
      //    integer; a Python float 6.0 would kill the session here).
      const config = await client.voiceRequest('voice.config.get', {}) as {
        status?: string;
        config?: { followUpWindowSeconds?: number };
      };
      assert.equal(config.status, 'ready');
      assert.equal(config.config?.followUpWindowSeconds, 6);

      // 4. Task Pulse.
      const pulse = await client.voiceRequest('voice.task.pulse', {}) as { status?: string };
      assert.equal(pulse.status, 'ready');

      // 5. Ping again on the ORIGINAL authenticated session.
      assert.equal(client.sessionMarker(), session);
      const finalPong = await client.ping();
      assert.match(finalPong, /Authenticated control ping completed/);
      assert.equal(client.sessionMarker(), session);
    } finally {
      // 6. Normal shutdown through the owned child-process lifecycle.
      await client.stop();
      rmSync(root, { recursive: true, force: true });
    }
  },
);
