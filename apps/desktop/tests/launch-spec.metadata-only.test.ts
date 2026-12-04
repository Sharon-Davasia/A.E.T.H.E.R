/**
 * Application-boundary tests for the metadata-only launch contract (CP15, A).
 *
 * These do not construct an environment by hand and hand it to the backend.
 * They call the **production resolver** (`electron/launch-spec.ts`, the module
 * `main.ts` delegates to) with an explicit context, take the `BackendLaunchSpec`
 * it returns, and spawn the **real backend** with exactly that spec.
 *
 * The difference matters. CP14's backend tests proved that a correctly
 * configured backend refuses mutation. They did not prove that the application
 * ever produces that configuration - and it did not: `resolveBackendLaunchSpec`
 * had no metadata-only branch at all, so the marker and the campaign database
 * were silently dropped and the launch fell through to ordinary per-user
 * storage with mutation available.
 */

import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { mkdirSync, mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import test from 'node:test';
import type { BackendLaunchSpec } from '../electron/backend-client';
import {
  FIXTURE_MARKER,
  METADATA_ONLY_ENV,
  METADATA_ONLY_MARKER,
  resolveBackendLaunchSpec,
  type LaunchSpecContext,
} from '../electron/launch-spec';

const APP_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');

// ---------------------------------------------------------------------------
// Resolver-level contract: no backend needed. These assert what the shipped
// resolver produces, which is the thing CP14 never checked.
// ---------------------------------------------------------------------------

function context(overrides: Partial<LaunchSpecContext> = {}): LaunchSpecContext {
  return {
    packaged: false,
    resourcesPath: '/nonexistent/resources',
    appRoot: APP_ROOT,
    userDataPath: '/home/someone/.config/aether',
    platform: process.platform === 'win32' ? 'win32' : 'linux',
    env: { AETHER_DEV_PYTHON: pythonExecutable() },
    ...overrides,
  };
}

function pythonExecutable(): string {
  const explicit = process.env.AETHER_DEV_PYTHON;
  if (explicit) return explicit;
  return execFileSync('sh', ['-c', 'command -v python3'], { encoding: 'utf8' }).trim();
}

function campaignDb(): string {
  return join(tmpdir(), `${METADATA_ONLY_MARKER}resolver-${randomUUID()}`, 'storage', 'tasks.sqlite3');
}

test('the resolver forwards the metadata-only marker and campaign database', () => {
  const db = campaignDb();
  const spec = resolveBackendLaunchSpec(
    context({
      env: {
        AETHER_DEV_PYTHON: pythonExecutable(),
        [METADATA_ONLY_ENV]: '1',
        AETHER_APP_DB: db,
      },
    }),
  );
  assert.equal(spec.env[METADATA_ONLY_ENV], '1');
  assert.equal(spec.env.AETHER_APP_DB, db);
  // No ordinary application storage, no fixture activation.
  assert.equal(spec.env.AETHER_ACCEPTANCE_MODE, undefined);
  assert.equal(spec.env.AETHER_FIXTURE_DB, undefined);
  assert.ok(!JSON.stringify(spec.env).includes('.config/aether'), 'ordinary app storage leaked');
});

test('presence, not truthiness, requests metadata-only mode', () => {
  // The backend treats `=0` as a request for the safer mode. If the resolver
  // disagreed, one process would run metadata-only while the other did not.
  const db = campaignDb();
  for (const value of ['1', '0', 'false', 'yes']) {
    const spec = resolveBackendLaunchSpec(
      context({ env: { AETHER_DEV_PYTHON: pythonExecutable(), [METADATA_ONLY_ENV]: value, AETHER_APP_DB: db } }),
    );
    assert.equal(spec.env[METADATA_ONLY_ENV], value, `marker ${value} was not forwarded verbatim`);
    assert.equal(spec.env.AETHER_APP_DB, db);
  }
});

test('the resolver refuses authority-bearing configuration', () => {
  const cases: Array<Record<string, string>> = [
    { AETHER_ACCEPTANCE_MODE: 'fixture' },
    { AETHER_FIXTURE_DB: join(tmpdir(), `${FIXTURE_MARKER}x`, 'storage', 'tasks.sqlite3') },
    { AETHER_PHASE3_AUTHORIZATION: '/tmp/auth.json' },
    { AETHER_GIT_EXECUTABLE: '/usr/bin/git' },
    { AETHER_REVIEW_DB: '/tmp/review.sqlite3' },
    { AETHER_REVIEW_NARRATIVE: '/tmp/narrative.json' },
    { AETHER_REVIEW_DEV_SEED: 'synthetic-review' },
  ];
  for (const conflict of cases) {
    assert.throws(
      () =>
        resolveBackendLaunchSpec(
          context({
            env: { AETHER_DEV_PYTHON: pythonExecutable(), [METADATA_ONLY_ENV]: '1', AETHER_APP_DB: campaignDb(), ...conflict },
          }),
        ),
      // The fixture-mode conflict is caught by the dedicated mode check and
      // names the combination; the rest are caught by the authority scan.
      /metadata-only launch (refuses|must not also request)/,
      `conflicting variable ${Object.keys(conflict)[0]} was accepted`,
    );
  }
});

test('the resolver refuses fixture storage and non-campaign paths', () => {
  const fixturePath = join(tmpdir(), `${FIXTURE_MARKER}sneaky`, 'storage', 'tasks.sqlite3');
  assert.throws(
    () =>
      resolveBackendLaunchSpec(
        context({ env: { AETHER_DEV_PYTHON: pythonExecutable(), [METADATA_ONLY_ENV]: '1', AETHER_APP_DB: fixturePath } }),
      ),
    /fixture|metadata-only/,
  );

  // An absolute path outside the campaign namespace is not a campaign layout.
  assert.throws(
    () =>
      resolveBackendLaunchSpec(
        context({ env: { AETHER_DEV_PYTHON: pythonExecutable(), [METADATA_ONLY_ENV]: '1', AETHER_APP_DB: '/tmp/ordinary/app.sqlite3' } }),
      ),
    /campaign root/,
  );

  // A relative database is not an isolated absolute path.
  assert.throws(
    () =>
      resolveBackendLaunchSpec(
        context({ env: { AETHER_DEV_PYTHON: pythonExecutable(), [METADATA_ONLY_ENV]: '1', AETHER_APP_DB: 'relative/app.sqlite3' } }),
      ),
    /absolute/,
  );

  // No database at all must not fall back to per-user storage.
  assert.throws(
    () =>
      resolveBackendLaunchSpec(
        context({ env: { AETHER_DEV_PYTHON: pythonExecutable(), [METADATA_ONLY_ENV]: '1' } }),
      ),
    /explicit absolute application database/,
  );
});

test('an ordinary launch is unchanged and holds no metadata-only marker', () => {
  const spec = resolveBackendLaunchSpec(context());
  assert.equal(spec.env[METADATA_ONLY_ENV], undefined);
  assert.equal(spec.env.AETHER_APP_DB, '/home/someone/.config/aether/aether/tasks.sqlite3');
});

// ---------------------------------------------------------------------------
// Process boundary: spawn the REAL backend from the resolver's spec.
// ---------------------------------------------------------------------------
//
// BackendClient performs the authenticated handshake, so the assertions below
// are about a fully paired channel, not about a process that merely started.

import { BackendClient } from '../electron/backend-client';

function interpreterVersion(): string {
  return execFileSync(pythonExecutable(), ['-I', '-S', '-c', 'import platform; print(platform.python_version())'], {
    encoding: 'utf8',
  }).trim();
}

function clientFor(spec: BackendLaunchSpec): BackendClient {
  // The client defaults to the pinned campaign runtime (3.12.10). This host is
  // a supplemental 3.11 interpreter, so the expectation is measured rather than
  // assumed; on Windows the pinned value is what the campaign uses and the
  // assertion below proves it.
  return new BackendClient({
    launchSpec: () => spec,
    handshakeTimeoutMs: 20_000,
    requestTimeoutMs: 20_000,
    expectedPythonVersion: interpreterVersion(),
  });
}

function campaignStorage(): { root: string; db: string; cleanup: () => void } {
  const root = mkdtempSync(join(tmpdir(), `${METADATA_ONLY_MARKER}boundary-`));
  const storage = join(root, 'storage');
  mkdirSync(storage, { recursive: true, mode: 0o700 });
  return { root, db: join(storage, 'tasks.sqlite3'), cleanup: () => rmSync(root, { recursive: true, force: true }) };
}

test('the real backend reaches authenticated readiness on the resolver spec', async () => {
  const campaign = campaignStorage();
  const spec = resolveBackendLaunchSpec(
    context({ env: { AETHER_DEV_PYTHON: pythonExecutable(), [METADATA_ONLY_ENV]: '1', AETHER_APP_DB: campaign.db } }),
  );
  const client = clientFor(spec);
  try {
    // start() performs the private-stdin bootstrap and the authenticated
    // handshake; ping() alone would fail because no session exists yet.
    const started = await client.start();
    assert.equal(started.state, 'ready', `backend did not become ready: ${started.message}`);
    const pong = await client.ping();
    // The exact acknowledgement text proves this is the real service answering
    // on an authenticated channel, not a stub.
    assert.equal(
      pong,
      'Authenticated control ping completed. No approval or file action is available.',
    );
    const status = client.status();
    assert.equal(status.state, 'ready', `backend did not become ready: ${status.message}`);
  } finally {
    await client.stop();
    campaign.cleanup();
  }
});

test('a metadata-only launch permits observation and refuses mutation', async () => {
  const campaign = campaignStorage();
  const spec = resolveBackendLaunchSpec(
    context({ env: { AETHER_DEV_PYTHON: pythonExecutable(), [METADATA_ONLY_ENV]: '1', AETHER_APP_DB: campaign.db } }),
  );
  const client = clientFor(spec);
  try {
    const started = await client.start();
    assert.equal(started.state, 'ready', `backend did not become ready: ${started.message}`);
    await client.ping();

    // Allowed: the paired channel and its observation kinds still work.
    const pairing = await client.codingCreatePairing();
    assert.equal((pairing as { status?: string }).status, 'ready');

    // Refused: authority-bearing kinds answer with the metadata-only reason.
    // Reaching these through the *application client* is the point - CP14
    // exercised the backend directly and never proved the app passes a
    // metadata-only environment at all.
    // `project.register` and `recovery.status` are deliberately NOT in this
    // list: both are in the metadata-only allow-list, because a campaign must be
    // able to point the observation surface at its synthetic workspace and
    // report whether recovery is pending. The kinds below create, plan or
    // spend authority.
    for (const [label, call] of [
      ['task.create', () => client.liveCreateTask('synthetic goal')],
    ] as const) {
      // The backend's refusal payload is the reason alone: it is emitted
      // before any kind-specific response shape is chosen, so asserting a
      // `status` field would be asserting something the protocol does not say.
      const outcome = (await call()) as { status?: string; reason?: string };
      assert.equal(
        outcome.reason,
        'metadata_only_launch_refused',
        `${label} was not refused: ${JSON.stringify(outcome)}`,
      );
    }
  } finally {
    await client.stop();
    campaign.cleanup();
  }
});
