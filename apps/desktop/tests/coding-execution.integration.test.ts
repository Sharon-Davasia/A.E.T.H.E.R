/**
 * Application-boundary coding execution acceptance in the dedicated fixture
 * composition. The authenticated VS Code RPC implementation is real, while
 * the editor API response and fixed proposal gateway are synthetic fixtures.
 * This does NOT establish local model or native Windows evidence.
 */
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { execFileSync } from 'node:child_process';
import { createRequire } from 'node:module';
import { mkdtempSync, mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import test from 'node:test';
import { BackendClient, type BackendLaunchSpec } from '../electron/backend-client';
import { LiveWorkflow } from '../electron/workflow';
import { createLiveApprovalProvider } from '../electron/live-approval-provider';
import { parseEditReceipt, parsePlannedPreview } from '../shared/live';

interface CompanionRpc {
  readonly sessionId: string | undefined;
  connect(code: string): Promise<void>;
  request(method: string, params: Record<string, unknown>, timeoutMs?: number): Promise<unknown>;
  disconnect(): Promise<void>;
}
type CompanionHandler = { handle(method: string, params: Record<string, unknown>): Promise<unknown> };
const require = createRequire(import.meta.url);
const { RpcClient } = require('../../vscode-extension/src/rpcClient.ts') as {
  RpcClient: new (handler: CompanionHandler) => CompanionRpc;
};

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const BACKEND_ROOT = resolve(ROOT, '..', '..', 'backend');
const SKIP_REASON = 'backend interpreter unavailable; set AETHER_DEV_PYTHON to backend/.venv/bin/python';
const ORIGINAL = 'def answer():\n    return 41\n';
const POST = 'def answer():\n    return 42\n';
const GOAL = 'Change the fixture answer from 41 to 42.';

function probePython(): { executable: string; version: string } | undefined {
  const candidates = [process.env.AETHER_DEV_PYTHON,
    resolve(BACKEND_ROOT, process.platform === 'win32' ? '.venv/Scripts/python.exe' : '.venv/bin/python'),
    process.platform === 'win32' ? 'python' : '/usr/bin/python3']
    .filter((value): value is string => typeof value === 'string' && value.length > 0);
  for (const executable of candidates) {
    try {
      const version = execFileSync(executable, ['-P', '-I', '-B', '-c', 'import platform; import aether.channel.service; print(platform.python_version())'], {
        cwd: BACKEND_ROOT,
        stdio: ['ignore', 'pipe', 'pipe'], env: { PATH: `${dirname(executable)}:/usr/bin:/bin` },
        encoding: 'utf8',
      }).trim();
      return { executable, version };
    } catch { /* Try the next trusted interpreter. */ }
  }
  return undefined;
}
const PYTHON = probePython();

function launchSpec(python: { executable: string; version: string }, env: NodeJS.ProcessEnv): BackendLaunchSpec {
  const runtimeDir = dirname(python.executable);
  const windowsRoot = process.env.SystemRoot ?? 'C:\\Windows';
  const base = process.platform === 'win32'
    ? { SYSTEMROOT: windowsRoot, WINDIR: windowsRoot, PATH: `${runtimeDir};${windowsRoot}\\System32` }
    : { PATH: `${runtimeDir}:/usr/bin:/bin`, LANG: 'C.UTF-8', LC_ALL: 'C.UTF-8' };
  return {
    executable: python.executable,
    expectedPythonVersion: python.version,
    args: ['-P', '-I', '-B', '-u', '-m', 'aether.channel.service'],
    cwd: BACKEND_ROOT,
    env: { ...base, ...env },
  };
}

function hash(text: string): string { return createHash('sha256').update(text, 'utf8').digest('hex'); }

test('coding proposal, trusted Electron approval, closed-file execution, receipt, rejection and separate Undo', {
  skip: PYTHON ? false : SKIP_REASON,
  timeout: 180_000,
}, async () => {
  assert.ok(PYTHON);
  const fixture = mkdtempSync(join(tmpdir(), 'AETHER-Phase2-Fixture-coding-execution-'));
  const project = join(fixture, 'project');
  const storage = join(fixture, 'storage');
  mkdirSync(project);
  const file = join(project, 'answer.py');
  writeFileSync(file, ORIGINAL, 'utf8');
  const database = join(storage, 'tasks.sqlite3');
  const client = new BackendClient({ launchSpec: () => launchSpec(PYTHON, {
    AETHER_ACCEPTANCE_MODE: 'fixture',
    AETHER_FIXTURE_DB: database,
    AETHER_CODING_ACCEPTANCE_MODEL: 'fixed-answer-fixture-v1',
  }) });

  let sessionId = '';
  let documentVersion = 1;
  let fileOpen = true;
  let source = ORIGINAL;
  const editorUri = pathToFileURL(file).href;
  const workspaceUri = pathToFileURL(`${project}/`).href;
  const evidence = (withSource: boolean): Record<string, unknown> => ({
    session_id: sessionId,
    user_invoked: true,
    source_consent: withSource,
    include_diagnostics: false,
    workspace_folders: [workspaceUri],
    active_editor_uri: editorUri,
    document_version: documentVersion,
    dirty: false,
    line_ending: 'lf',
    encoding: 'utf-8',
    buffer_sha256: hash(source),
    disk_sha256: hash(source),
    source_truncated: false,
    selection_truncated: false,
    selection: null,
    diagnostics: [],
    observed_at: new Date().toISOString(),
    ...(withSource ? { source_text: source } : {}),
  });
  const companion = new RpcClient({
    async handle(method, params) {
      if (method === 'coding.editor.context') {
        const requestSession = sessionId;
        if (!requestSession || params.includeSource !== true || params.includeDiagnostics !== false) {
          throw new Error('fixture_context_scope_mismatch');
        }
        sessionId = requestSession;
        return {
          consentToken: params.consentToken,
          evidence: evidence(true),
        };
      }
      if (method === 'coding.editor.readback') {
        if (fileOpen) throw new Error('Close the approved fixture file before execution.');
        if (params.editorUri !== editorUri || params.documentVersion !== documentVersion) {
          throw new Error('fixture_editor_binding_changed');
        }
        const actual = createHash('sha256').update(readFileSync(file)).digest('hex');
        return {
          status: 'closed',
          workspaceFolders: [workspaceUri],
          resourceUri: editorUri,
          documentOpen: false,
          diskSha256: actual,
          observedAt: new Date().toISOString(),
        };
      }
      throw new Error(`unsupported_fixture_rpc:${method}`);
    },
  });

  const approve = (workflow: LiveWorkflow, affirmed: boolean, tamperPreview = false) => createLiveApprovalProvider({
    backend: client,
    resolveApprovalContext: () => {
      const taskId = workflow.plannedTaskId();
      const preview = workflow.plannedPreview();
      if (!taskId || !preview || workflow.isProposalOnly()) return null;
      return {
        taskId,
        preview: tamperPreview ? { ...preview, previewDigest: '0'.repeat(64) } : preview,
        sessionMarker: client.sessionMarker(),
        backendAlive: () => client.status().state === 'ready',
      };
    },
    confirm: async (summary) => {
      assert.equal(summary.affectedPaths.length, 1);
      assert.match(summary.affectedPaths[0]!, /answer\.py$/);
      assert.match(summary.renderedPreview, /return 42/);
      return { affirmed, displayedCompletely: true, reviewAcknowledged: true };
    },
  });

  try {
    const started = await client.start();
    assert.equal(started.state, 'ready', started.message);
    const workflow = new LiveWorkflow(client);
    await workflow.registerProject(project, 'coding-fixture');

    const pairingRaw = await client.codingCreatePairing() as Record<string, unknown>;
    assert.equal(pairingRaw.status, 'ready', JSON.stringify(pairingRaw));
    assert.equal(pairingRaw.port, 47652);
    assert.equal(typeof pairingRaw.pairingCode, 'string');
    await companion.connect(String(pairingRaw.pairingCode));
    sessionId = companion.sessionId ?? '';
    assert.match(sessionId, /^[a-f0-9]{32}$/);

    const metadataAck = await companion.request('coding.editor.notify', {
      event: 'workspace_context', evidence: evidence(false),
    });
    assert.equal((metadataAck as { accepted?: unknown }).accepted, true);
    const rows = await client.codingContextSessions() as { status: string; sessions: Array<Record<string, unknown>> };
    assert.equal(rows.status, 'ready');
    const initial = rows.sessions[0]!;
    const grant = await client.codingAuthorizeContext({
      sessionId,
      observationId: String(initial.observationId),
      observationRevision: Number(initial.observationRevision),
      observationDigest: String(initial.observationDigest),
      includeSource: true,
      includeDiagnostics: false,
    }) as Record<string, unknown>;
    assert.equal(grant.status, 'authorized');

    const authorizedRows = await client.codingContextSessions() as { sessions: Array<Record<string, unknown>> };
    const authorized = authorizedRows.sessions[0]!;
    const proposed = await client.codingPropose({
      goal: GOAL,
      sessionId,
      observationId: String(authorized.observationId),
      observationRevision: Number(authorized.observationRevision),
      observationDigest: String(authorized.observationDigest),
    }) as Record<string, unknown>;
    assert.equal(proposed.status, 'ready', JSON.stringify(proposed));
    assert.equal(proposed.modelId, 'synthetic-fixed-answer-fixture');
    const taskId = String(proposed.taskId);
    const preview = parsePlannedPreview(await client.liveGetPlannedPreview(taskId));
    assert.equal(preview.status, 'ready');
    if (preview.status !== 'ready') throw new Error(preview.reason);
    workflow.adoptCodingFixturePlan(taskId, preview.value, true);
    assert.equal(readFileSync(file, 'utf8'), ORIGINAL, 'proposal does not mutate before a trusted decision');

    // The approval provider refuses a main-owned preview whose identity was
    // altered, before asking for approval or signing a gesture.
    let tamperedConfirmationShown = false;
    const tamperedProvider = createLiveApprovalProvider({
      backend: client,
      resolveApprovalContext: () => ({
        taskId,
        preview: { ...preview.value, previewDigest: '0'.repeat(64) },
        sessionMarker: client.sessionMarker(),
        backendAlive: () => client.status().state === 'ready',
      }),
      confirm: async () => {
        tamperedConfirmationShown = true;
        return { affirmed: true, displayedCompletely: true, reviewAcknowledged: true };
      },
    });
    const tampered = await tamperedProvider.approveAndExecute();
    assert.equal(tampered.status, 'unavailable');
    assert.equal(tampered.gestureSigned, false);
    assert.equal(tamperedConfirmationShown, false);

    // Rejection follows the same Electron provider but signs and submits no grant.
    const rejected = await approve(workflow, false).approveAndExecute();
    assert.notEqual(rejected.status, 'executed');
    assert.equal(readFileSync(file, 'utf8'), ORIGINAL);

    // A post-proposal disk drift is independently caught before the single
    // write owner runs; the proposal is cancelled and not replayed.
    writeFileSync(file, 'def answer():\n    return 40\n', 'utf8');
    fileOpen = false;
    const stale = await approve(workflow, true).approveAndExecute();
    assert.equal(stale.status, 'unavailable');
    assert.equal(readFileSync(file, 'utf8'), 'def answer():\n    return 40\n');

    // Restore only the disposable fixture, publish a fresh metadata observation,
    // re-authorize source separately, and prepare a new exact plan.
    writeFileSync(file, ORIGINAL, 'utf8');
    documentVersion += 1;
    source = ORIGINAL;
    await companion.request('coding.editor.notify', { event: 'workspace_context', evidence: evidence(false) });
    const freshRows = await client.codingContextSessions() as { sessions: Array<Record<string, unknown>> };
    const fresh = freshRows.sessions[0]!;
    const freshGrant = await client.codingAuthorizeContext({
      sessionId,
      observationId: String(fresh.observationId),
      observationRevision: Number(fresh.observationRevision),
      observationDigest: String(fresh.observationDigest),
      includeSource: true,
      includeDiagnostics: false,
    }) as Record<string, unknown>;
    assert.equal(freshGrant.status, 'authorized');
    const freshRows2 = await client.codingContextSessions() as { sessions: Array<Record<string, unknown>> };
    const freshContext = freshRows2.sessions[0]!;
    const nextProposal = await client.codingPropose({
      goal: GOAL, sessionId,
      observationId: String(freshContext.observationId),
      observationRevision: Number(freshContext.observationRevision),
      observationDigest: String(freshContext.observationDigest),
    }) as Record<string, unknown>;
    assert.equal(nextProposal.status, 'ready', JSON.stringify(nextProposal));
    const nextTask = String(nextProposal.taskId);
    const nextPreview = parsePlannedPreview(await client.liveGetPlannedPreview(nextTask));
    assert.equal(nextPreview.status, 'ready');
    if (nextPreview.status !== 'ready') throw new Error(nextPreview.reason);
    workflow.adoptCodingFixturePlan(nextTask, nextPreview.value, true);

    // Explicitly close the document. The extension then proves that no
    // unsaved/open buffer can be overwritten; backend is the sole disk writer.
    fileOpen = false;
    const accepted = await approve(workflow, true).approveAndExecute();
    assert.equal(accepted.status, 'executed', JSON.stringify(accepted));
    if (accepted.status !== 'executed') throw new Error('fixture edit did not execute');
    assert.equal(accepted.outcome, 'SUCCEEDED');
    assert.equal(readFileSync(file, 'utf8'), POST);
    const receipt = parseEditReceipt(await client.liveGetReceipt(accepted.receiptId));
    assert.equal(receipt.status, 'ready');
    if (receipt.status !== 'ready') throw new Error('verified receipt unavailable');
    assert.equal(receipt.receipt.status, 'SUCCEEDED');
    assert.equal(receipt.receipt.verified, true);
    assert.equal(receipt.receipt.postSha256, hash(POST));

    // Replaying the same signed-for task after success is refused by persisted
    // task state and cannot repeat the write.
    const replayedApproval = await approve(workflow, true).approveAndExecute();
    assert.notEqual(replayedApproval.status, 'executed');
    assert.equal(readFileSync(file, 'utf8'), POST);

    const undo = await workflow.prepareUndo(accepted.receiptId);
    assert.equal(undo.status, 'ready', JSON.stringify(undo));
    const undoApproval = await approve(workflow, true).approveAndExecute();
    assert.equal(undoApproval.status, 'executed', JSON.stringify(undoApproval));
    assert.equal(readFileSync(file, 'utf8'), ORIGINAL);
  } finally {
    await companion.disconnect().catch(() => undefined);
    await client.stop();
    rmSync(fixture, { recursive: true, force: true });
  }
});
