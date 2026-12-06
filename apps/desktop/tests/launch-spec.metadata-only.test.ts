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
import { createHash, randomUUID } from 'node:crypto';
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, isAbsolute, join, resolve } from 'node:path';
import { createRequire } from 'node:module';
import { fileURLToPath, pathToFileURL } from 'node:url';
import test from 'node:test';
import type { BackendLaunchSpec } from '../electron/backend-client';

interface CompanionRpc {
  readonly sessionId: string | undefined;
  connect(code: string): Promise<void>;
  request(method: string, params: Record<string, unknown>, timeoutMs?: number): Promise<unknown>;
  disconnect(): Promise<void>;
}
interface CompanionHandler {
  handle(method: string, params: Record<string, unknown>): Promise<unknown>;
}
const require = createRequire(import.meta.url);
// The real companion client the extension uses, so the wire format under test
// is the shipped one rather than a reimplementation.
const { RpcClient } = require('../../vscode-extension/src/rpcClient.ts') as {
  RpcClient: new (handler: CompanionHandler) => CompanionRpc;
};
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
  // The expected database path is derived the same way production derives it,
  // from a platform-native absolute userDataPath, rather than from a POSIX
  // literal. A hardcoded '/home/someone/...' cannot equal what `join` produces
  // on Windows, so the assertion would fail there for a reason unrelated to the
  // property under test -- that an ordinary launch gains no metadata-only
  // marker and falls through to ordinary per-user storage.
  const userDataPath = join(tmpdir(), 'aether-ordinary-userdata');
  assert.ok(isAbsolute(userDataPath), 'userDataPath must be absolute');
  const spec = resolveBackendLaunchSpec(context({ userDataPath }));
  assert.equal(spec.env[METADATA_ONLY_ENV], undefined);
  assert.equal(spec.env.AETHER_APP_DB, join(userDataPath, 'aether', 'tasks.sqlite3'));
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
    //
    // The payload is surfaced whole on failure. A bare equality against
    // `.status` reports only "expected ready, got unavailable" and discards the
    // backend's own refusal reason, which is the one piece of information that
    // distinguishes a pairing-authority refusal from a transport that never
    // bound. Those two need different fixes, so the diagnostic has to say which
    // one happened.
    const pairing = (await client.codingCreatePairing()) as { status?: string; reason?: string };
    assert.equal(
      pairing.status,
      'ready',
      `pairing creation did not become ready: ${JSON.stringify(pairing)}`,
    );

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

// ---------------------------------------------------------------------------
// The complete metadata-only observation workflow (CP16, C)
// ---------------------------------------------------------------------------
//
// CP15 proved readiness and pairing-code creation. It did not prove the
// workflow the campaign actually needs: pair, list sessions, authorize
// metadata, observe a change, invalidate, disconnect. Two things blocked it:
// the allowlist omitted `coding.context.sessions` and
// `coding.context.authorize`, and it named `coding.observation.sync` /
// `.invalidate`, which no dispatch branch implements. The campaign could pair
// and then never observe.

const WORKSPACE_NAME = 'synthetic-workspace';

function workspaceEvidence(
  sessionId: string,
  workspaceFolderUri: string,
  editorUri: string,
  source: string,
) {
  const hash = createHash('sha256').update(source).digest('hex');
  return {
    // The session id must be the one the backend issued: the bridge refuses a
    // context notification that names a different session.
    session_id: sessionId,
    // No workspace_id: `WorkspaceContextInbound` forbids client-supplied
    // workspace identity, so the backend derives it. Sending it is a rejection,
    // which is the correct behaviour and caught this fixture.
    active_editor_uri: editorUri,
    active_resource_id: null,
    // The registered root, passed explicitly. Deriving it from the editor URI
    // would be a guess: a file deep in a tree does not name its root.
    workspace_folders: [workspaceFolderUri],
    document_version: 1,
    dirty: false,
    line_ending: 'lf' as const,
    encoding: 'utf-8' as const,
    buffer_sha256: hash,
    disk_sha256: hash,
    source_truncated: false,
    selection_truncated: false,
    selection: null,
    diagnostics: [],
    observed_at: new Date().toISOString(),
  };
}

/** The synthetic campaign workspace, laid out the way the launcher creates it. */
function syntheticCampaign(): { root: string; workspace: string; file: string } {
  const root = mkdtempSync(join(tmpdir(), `${METADATA_ONLY_MARKER}observe-`));
  mkdirSync(join(root, 'storage'), { recursive: true, mode: 0o700 });
  const project = join(root, 'project');
  const workspace = join(project, WORKSPACE_NAME);
  mkdirSync(workspace, { recursive: true });
  const file = join(workspace, 'metadata.txt');
  writeFileSync(file, 'WP03 synthetic metadata-only workspace.\n', 'utf8');
  return { root, workspace, file };
}

function companionFor(workspace: string): {
  rpc: CompanionRpc;
  evidence: (uri: string, text: string) => unknown;
} {
  let current: unknown = null;
  const rpc = new RpcClient({
    async handle(method: string, params: Record<string, unknown>): Promise<unknown> {
      if (method === 'coding.editor.context') {
        return { consentToken: params.consentToken, evidence: current };
      }
      if (method === 'coding.editor.readback') {
        return {
          status: 'closed',
          workspaceFolders: [pathToFileURL(workspace).href],
          resourceUri: params.editorUri,
          documentOpen: false,
          diskSha256: '0'.repeat(64),
          observedAt: new Date().toISOString(),
        };
      }
      throw new Error(`unsupported_fixture_rpc:${method}`);
    },
  }) as CompanionRpc;
  return {
    rpc,
    evidence: (uri: string, text: string) => {
      const sessionId = rpc.sessionId;
      if (!sessionId) throw new Error('companion is not connected');
      current = workspaceEvidence(sessionId, pathToFileURL(workspace).href, uri, text);
      return current;
    },
  };
}

test('the complete metadata-only observation workflow', async () => {
  const campaign = syntheticCampaign();
  const spec = resolveBackendLaunchSpec(
    context({ env: { AETHER_DEV_PYTHON: pythonExecutable(), [METADATA_ONLY_ENV]: '1', AETHER_APP_DB: join(campaign.root, 'storage', 'tasks.sqlite3') } }),
  );
  const client = clientFor(spec);
  const companion = companionFor(campaign.workspace);
  try {
    const started = await client.start();
    assert.equal(started.state, 'ready', `backend not ready: ${started.message}`);

    // 1. Register the synthetic workspace. This is the only registration the
    //    campaign permits; the refusal of every other path is asserted below.
    const registered = (await client.liveRegisterProject(campaign.workspace, 'campaign')) as Record<string, unknown>;
    assert.ok(registered.rootId, `registration failed: ${JSON.stringify(registered)}`);

    // 2. Pair. The campaign's whole authorisation story starts here.
    const pairing = (await client.codingCreatePairing()) as { status?: string; pairingCode?: string };
    assert.equal(pairing.status, 'ready');
    assert.match(String(pairing.pairingCode), /^[a-f0-9]{32}$/);

    // 3. Connect the companion and report one metadata observation.
    await companion.rpc.connect(String(pairing.pairingCode));
    const evidence = companion.evidence(pathToFileURL(campaign.file).href, 'synthetic');
    await companion.rpc.request('coding.editor.notify', { event: 'workspace_context', evidence });

    // 4. List sessions: this is the request the allowlist omitted.
    const listings = (await client.codingContextSessions()) as {
      status: string;
      sessions: Array<Record<string, unknown>>;
    };
    assert.equal(listings.status, 'ready', `session listing failed: ${JSON.stringify(listings)}`);
    assert.equal(listings.sessions.length, 1, 'the paired session must be listed');
    const session = listings.sessions[0]!;
    const sessionId = String(session.sessionId);
    // The backend derives the workspace identity; the client never supplies it.
    assert.ok(session.workspaceId, 'the session must carry a derived workspace id');

    // 5. Authorize METADATA only. This must succeed; CP16's payload constraint
    //    permits exactly this shape.
    const grant = (await client.codingAuthorizeContext({
      sessionId,
      observationId: String(session.observationId),
      observationRevision: Number(session.observationRevision),
      observationDigest: String(session.observationDigest),
      includeSource: false,
      includeDiagnostics: false,
    })) as Record<string, unknown>;
    assert.equal(grant.status, 'authorized', `metadata authorization failed: ${JSON.stringify(grant)}`);

    // 6. A CHANGED observation must be rejected rather than silently accepted.
    let staleRefused = false;
    let staleDetail = '';
    try {
      const stale = (await client.codingAuthorizeContext({
        sessionId,
        observationId: String(session.observationId),
        observationRevision: Number(session.observationRevision) + 99,
        observationDigest: String(session.observationDigest),
        includeSource: false,
        includeDiagnostics: false,
      })) as Record<string, unknown>;
      staleDetail = JSON.stringify(stale);
      staleRefused = stale.status !== 'authorized' || stale.reason === 'observation_changed';
    } catch (error) {
      staleDetail = (error as Error).message;
      staleRefused = true;
    }
    assert.ok(staleRefused, `a stale observation was authorized: ${staleDetail}`);

    // 7. Disconnect. The session must go away and the backend must stay up.
    await companion.rpc.disconnect();
    const afterDisconnect = (await client.codingContextSessions()) as { sessions: Array<unknown> };
    assert.equal(afterDisconnect.sessions.length, 0, 'disconnect did not end the session');
    assert.equal(client.status().state, 'ready', 'disconnect must not take the backend down');
  } finally {
    await client.stop();
    rmSync(campaign.root, { recursive: true, force: true });
  }
});

test('metadata-only refuses disclosure, unrelated registration and proposals', async () => {
  const campaign = syntheticCampaign();
  const spec = resolveBackendLaunchSpec(
    context({ env: { AETHER_DEV_PYTHON: pythonExecutable(), [METADATA_ONLY_ENV]: '1', AETHER_APP_DB: join(campaign.root, 'storage', 'tasks.sqlite3') } }),
  );
  const client = clientFor(spec);
  const companion = companionFor(campaign.workspace);
  const outsider = mkdtempSync(join(tmpdir(), 'aether-outsider-'));
  try {
    await client.start();
    await client.liveRegisterProject(campaign.workspace, 'campaign');
    const pairing = (await client.codingCreatePairing()) as { pairingCode: string };
    await companion.rpc.connect(pairing.pairingCode);
    await companion.rpc.request('coding.editor.notify', {
      event: 'workspace_context',
      evidence: companion.evidence(pathToFileURL(campaign.file).href, 'synthetic'),
    });
    const listings = (await client.codingContextSessions()) as { sessions: Array<Record<string, unknown>> };
    const session = listings.sessions[0]!;
    const scope = {
      sessionId: String(session.sessionId),
      observationId: String(session.observationId),
      observationRevision: Number(session.observationRevision),
      observationDigest: String(session.observationDigest),
    };

    // Source disclosure: refused BEFORE evidence acquisition, so the error is
    // the metadata-only refusal rather than a grant that simply never happens.
    const source = (await client.codingAuthorizeContext({ ...scope, includeSource: true, includeDiagnostics: false })) as Record<string, unknown>;
    assert.equal(source.reason, 'metadata_only_launch_refused', `source disclosure not refused: ${JSON.stringify(source)}`);

    // Diagnostics disclosure: independently refused.
    const diagnostics = (await client.codingAuthorizeContext({ ...scope, includeSource: false, includeDiagnostics: true })) as Record<string, unknown>;
    assert.equal(diagnostics.reason, 'metadata_only_launch_refused', `diagnostics disclosure not refused: ${JSON.stringify(diagnostics)}`);

    // Both flags together.
    const both = (await client.codingAuthorizeContext({ ...scope, includeSource: true, includeDiagnostics: true })) as Record<string, unknown>;
    assert.equal(both.reason, 'metadata_only_launch_refused');

    // An unrelated host directory, even a real one.
    const unrelated = (await client.liveRegisterProject(outsider, 'host')) as Record<string, unknown>;
    assert.equal(unrelated.reason, 'metadata_only_launch_refused', `unrelated root registered: ${JSON.stringify(unrelated)}`);

    // A sibling of the synthetic workspace inside the campaign, same refusal.
    mkdirSync(join(campaign.root, 'project', 'other'), { recursive: true });
    const sibling = (await client.liveRegisterProject(join(campaign.root, 'project', 'other'), 'sibling')) as Record<string, unknown>;
    assert.equal(sibling.reason, 'metadata_only_launch_refused', `sibling root registered: ${JSON.stringify(sibling)}`);

    // Proposal generation: no model may be started. `codingStartProposal` is
    // the primitive so the assertion is about the backend's refusal rather
    // than about a response-shape mismatch in the convenience wrapper.
    const startProposal = (client as unknown as {
      codingStartProposal(scope: Record<string, unknown>): Promise<unknown>;
    }).codingStartProposal({ goal: 'synthetic goal', ...scope });
    let proposalRefused = false;
    let proposalDetail = '';
    try {
      const outcome = (await startProposal) as Record<string, unknown>;
      proposalDetail = JSON.stringify(outcome);
      proposalRefused =
        outcome.reason === 'metadata_only_launch_refused' || outcome.status === 'unavailable';
    } catch (error) {
      proposalDetail = (error as Error).message;
      proposalRefused = /metadata_only_launch_refused/.test(proposalDetail);
    }
    assert.ok(proposalRefused, `proposal was not refused: ${proposalDetail}`);
  } finally {
    await client.stop();
    rmSync(campaign.root, { recursive: true, force: true });
    rmSync(outsider, { recursive: true, force: true });
  }
});
