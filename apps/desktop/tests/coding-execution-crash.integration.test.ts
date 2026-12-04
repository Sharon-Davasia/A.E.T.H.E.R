/**
 * Fixture-only real-child crash/restart evidence at executor mutation boundaries.
 * Proposal/model and editor responses are synthetic; the production executor,
 * grant ledger, consumption projection, journal, snapshot vault, receipts and
 * startup reconciliation are exercised without fabricating database state.
 */
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { execFileSync } from 'node:child_process';
import { createRequire } from 'node:module';
import { existsSync, mkdtempSync, mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import test from 'node:test';
import { BackendClient, type BackendLaunchSpec } from '../electron/backend-client';
import { LiveWorkflow } from '../electron/workflow';
import { createLiveApprovalProvider } from '../electron/live-approval-provider';
import { parsePlannedPreview } from '../shared/live';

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
const PYTHON = process.env.AETHER_DEV_PYTHON
  ?? resolve(BACKEND_ROOT, process.platform === 'win32' ? '.venv/Scripts/python.exe' : '.venv/bin/python');
const ORIGINAL = 'def answer():\n    return 41\n';
const SECONDARY_ORIGINAL = 'from answer import answer\n\ndef test_answer():\n    assert answer() == 41\n';
const POST = 'def answer():\n    return 42\n';
const SECONDARY_POST = 'from answer import answer\n\ndef test_answer():\n    assert answer() == 42\n';
const GOAL = 'Update answer.py and its dependent test to expect 42.';

function pythonVersion(): string | undefined {
  try {
    return execFileSync(PYTHON, ['-P', '-I', '-B', '-c', 'import platform; import aether.channel.service; print(platform.python_version())'], {
      cwd: BACKEND_ROOT,
      encoding: 'utf8',
      stdio: ['ignore', 'pipe', 'pipe'],
      env: { PATH: `${dirname(PYTHON)}:/usr/bin:/bin` },
    }).trim();
  } catch {
    return undefined;
  }
}
const VERSION = pythonVersion();
const SKIP_REASON = VERSION
  ? ''
  : 'no AETHER-importable development interpreter; configure AETHER_DEV_PYTHON for supplemental tests';

function launchSpec(env: NodeJS.ProcessEnv): BackendLaunchSpec {
  const runtimeDir = dirname(PYTHON);
  const windowsRoot = process.env.SystemRoot ?? 'C:\\Windows';
  const base = process.platform === 'win32'
    ? { SYSTEMROOT: windowsRoot, WINDIR: windowsRoot, PATH: `${runtimeDir};${windowsRoot}\\System32` }
    : { PATH: `${runtimeDir}:/usr/bin:/bin`, LANG: 'C.UTF-8', LC_ALL: 'C.UTF-8' };
  return {
    executable: PYTHON,
    expectedPythonVersion: VERSION!,
    args: ['-P', '-I', '-B', '-u', '-m', 'aether.channel.service'],
    cwd: BACKEND_ROOT,
    env: { ...base, ...env },
  };
}

function hash(value: string): string {
  return createHash('sha256').update(value, 'utf8').digest('hex');
}

function snapshot(python: string, database: string, taskId: string): Record<string, unknown> {
  const script = [
    'import json, sqlite3, sys',
    'db, receipts_db, journal_db, consumption_db, task = sys.argv[1:]',
    'main = sqlite3.connect(db)',
    'receipt = sqlite3.connect(receipts_db)',
    'journal = sqlite3.connect(journal_db)',
    'consumption = sqlite3.connect(consumption_db)',
    'task_row = main.execute("SELECT state, plan_revision, plan_hash FROM tasks WHERE id = ?", (task,)).fetchone()',
    'steps = main.execute("SELECT id, args_json, resources_json, effect_json FROM task_steps WHERE task_id = ?", (task,)).fetchall()',
    'spent = main.execute("SELECT COUNT(*) FROM exact_approval_grant_consumptions WHERE task_id = ?", (task,)).fetchone()[0]',
    'grant_states = main.execute("SELECT s.revoked_at, s.uses_remaining FROM exact_approval_grant_state s JOIN exact_approval_grants g USING (approval_id) WHERE g.task_id = ?", (task,)).fetchall()',
    'receipts = receipt.execute("SELECT resource_id, status, step_id, approval_id, pre_sha256, post_sha256, snapshot_id, detail_json FROM action_receipts WHERE task_id = ? ORDER BY created_at, rowid", (task,)).fetchall()',
    'open_intents = journal.execute("SELECT * FROM mutation_intents WHERE task_id = ? AND state IN (\'INTENT_RECORDED\', \'REPLACED_UNVERIFIED\')", (task,)).fetchall()',
    'authoritative = main.execute("SELECT * FROM exact_approval_grant_consumptions WHERE task_id = ?", (task,)).fetchall()',
    'pending = consumption.execute("SELECT COUNT(*) FROM capability_grant_consumptions WHERE task_id = ? AND state = \'PENDING\'", (task,)).fetchone()[0]',
    'print(json.dumps({"state": task_row[0] if task_row else None, "plan_revision": task_row[1] if task_row else None, "plan_hash": task_row[2] if task_row else None, "steps": steps, "spent": spent, "grant_states": grant_states, "receipts": receipts, "open_intents": open_intents, "authoritative": authoritative, "pending": pending}))',
  ].join('; ');
  return JSON.parse(execFileSync(python, ['-I', '-B', '-c', script,
    database,
    database.replace(/tasks\.sqlite3$/, 'tasks.sqlite3.receipts.sqlite3'),
    database.replace(/tasks\.sqlite3$/, 'tasks.sqlite3.journal.sqlite3'),
    database.replace(/tasks\.sqlite3$/, 'tasks.sqlite3.consumption.sqlite3'),
    taskId,
  ], { encoding: 'utf8' }).trim()) as Record<string, unknown>;
}

async function waitForExit(client: BackendClient, timeoutMs = 10_000): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  while (client.status().state === 'ready' && Date.now() < deadline) {
    await new Promise((resolveDelay) => setTimeout(resolveDelay, 20));
  }
  assert.notEqual(client.status().state, 'ready', 'fixture marker terminated the actual backend child');
}

async function runCrashCase(phase: 'consumed' | 'replaced' | 'verified', targetName: 'answer.py' | 'test_answer.py') {
  const fixture = mkdtempSync(join(tmpdir(), 'AETHER-Phase2-Fixture-executor-restart-'));
  const project = join(fixture, 'project');
  const storage = join(fixture, 'storage');
  mkdirSync(project);
  const fileA = join(project, 'answer.py');
  const fileB = join(project, 'test_answer.py');
  const repoNote = join(project, 'context.md');
  writeFileSync(fileA, ORIGINAL, 'utf8');
  writeFileSync(fileB, SECONDARY_ORIGINAL, 'utf8');
  writeFileSync(repoNote, 'baseline note\n', 'utf8');
  execFileSync('git', ['init', '--quiet'], { cwd: project, stdio: 'ignore' });
  execFileSync('git', ['config', 'user.email', 'fixture@example.invalid'], { cwd: project });
  execFileSync('git', ['config', 'user.name', 'AETHER Fixture'], { cwd: project });
  execFileSync('git', ['add', 'answer.py', 'test_answer.py', 'context.md'], { cwd: project });
  execFileSync('git', ['commit', '--quiet', '-m', 'fixture baseline'], { cwd: project });
  writeFileSync(repoNote, 'approved local context evidence\n', 'utf8');
  const db = join(storage, 'tasks.sqlite3');
  const crashMarker = join(fixture, 'executor-crash.json');
  const startGate = join(fixture, 'hold-before-model-start');
  const delayNext = join(fixture, 'delay-next-model');
  const modelStarted = join(fixture, 'delayed-model-started');
  const modelCancelled = join(fixture, 'delayed-model-cancelled');
  const publishGate = join(fixture, 'hold-before-publication');
  const crashAfterPersist = join(fixture, 'crash-after-persist');
  const client = new BackendClient({ launchSpec: () => launchSpec({
    AETHER_ACCEPTANCE_MODE: 'fixture',
    AETHER_FIXTURE_DEBUG_CHILD: '1',
    AETHER_FIXTURE_DB: db,
    AETHER_CODING_ACCEPTANCE_MODEL: 'delayed-answer-fixture-v1',
    AETHER_CODING_FIXTURE_START_GATE: startGate,
    AETHER_CODING_FIXTURE_DELAY_NEXT: delayNext,
    AETHER_CODING_FIXTURE_MODEL_STARTED: modelStarted,
    AETHER_CODING_FIXTURE_MODEL_CANCELLED: modelCancelled,
    AETHER_CODING_FIXTURE_PUBLISH_GATE: publishGate,
    AETHER_CODING_FIXTURE_CRASH_AFTER_PERSIST: crashAfterPersist,
    AETHER_CODING_FIXTURE_EXECUTOR_CRASH: crashMarker,
  }) });
  let sessionId = '';
  let documentVersion = 1;
  let fileOpen = true;
  let source = ORIGINAL;
  const editorUri = pathToFileURL(fileA).href;
  const secondaryUri = pathToFileURL(fileB).href;
  const workspaceUri = pathToFileURL(`${project}/`).href;
  const editorEvidence = (withSource: boolean) => ({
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
        if (!sessionId || params.includeSource !== true || params.includeDiagnostics !== false) {
          throw new Error('fixture_context_scope_mismatch');
        }
        return { consentToken: params.consentToken, evidence: editorEvidence(true) };
      }
      if (method === 'coding.editor.readback') {
        if (params.editorUri === editorUri) {
          if (fileOpen || params.documentVersion !== documentVersion) throw new Error('fixture_editor_not_closed');
        } else if (params.editorUri !== secondaryUri) {
          throw new Error('fixture_editor_binding_changed');
        }
        const selected = params.editorUri === editorUri ? fileA : fileB;
        return {
          status: 'closed',
          workspaceFolders: [workspaceUri],
          resourceUri: params.editorUri,
          documentOpen: false,
          diskSha256: createHash('sha256').update(readFileSync(selected)).digest('hex'),
          observedAt: new Date().toISOString(),
        };
      }
      throw new Error(`unsupported_fixture_rpc:${method}`);
    },
  });
  try {
    assert.equal((await client.start()).state, 'ready');
    const pairing = await client.codingCreatePairing() as Record<string, unknown>;
    assert.equal(pairing.status, 'ready', JSON.stringify(pairing));
    await companion.connect(String(pairing.pairingCode));
    sessionId = companion.sessionId ?? '';
    assert.match(sessionId, /^[a-f0-9]{32}$/);
    const workflow = new LiveWorkflow(client);
    await workflow.registerProject(project, 'crash-fixture');
    await companion.request('coding.editor.notify', { event: 'workspace_context', evidence: editorEvidence(false) });
    const initialRows = await client.codingContextSessions() as { sessions: Array<Record<string, unknown>> };
    const initial = initialRows.sessions.find((row) => row.sessionId === sessionId);
    assert.ok(initial);
    const consent = await client.codingAuthorizeContext({
      sessionId,
      observationId: String(initial.observationId),
      observationRevision: Number(initial.observationRevision),
      observationDigest: String(initial.observationDigest),
      includeSource: true,
      includeDiagnostics: false,
    }) as Record<string, unknown>;
    assert.equal(consent.status, 'authorized');
    const contextRows = await client.codingContextSessions() as { sessions: Array<Record<string, unknown>> };
    const context = contextRows.sessions.find((row) => row.sessionId === sessionId);
    assert.ok(context);
    const projectState = workflow.state().project;
    assert.ok(projectState);
    const inspection = await client.codingInspectRepository(sessionId, projectState.rootId) as Record<string, unknown>;
    assert.equal(inspection.status, 'ready', JSON.stringify(inspection));
    const repoConsent = await client.codingAuthorizeRepository(sessionId, String(inspection.inspectionRef)) as Record<string, unknown>;
    assert.equal(repoConsent.status, 'authorized');
    const secondary = await client.liveResolveResource(projectState.rootId, 'test_answer.py') as Record<string, unknown>;
    const sourceConsent = await client.codingAuthorizeSources(sessionId, [String(secondary.resourceId)]) as Record<string, unknown>;
    assert.equal(sourceConsent.status, 'authorized');
    const sourceEntry = (sourceConsent.sources as Array<Record<string, unknown>>)[0]!;
    const proposed = await client.codingPropose({
      goal: GOAL,
      sessionId,
      observationId: String(context.observationId),
      observationRevision: Number(context.observationRevision),
      observationDigest: String(context.observationDigest),
      sourceRefs: [String(sourceEntry.resourceRef)],
      repositoryRefs: [String(repoConsent.repositoryRef)],
    }) as Record<string, unknown>;
    assert.equal(proposed.status, 'ready', JSON.stringify(proposed));
    const taskId = String(proposed.taskId);
    const preview = parsePlannedPreview(await client.liveGetPlannedPreview(taskId));
    assert.equal(preview.status, 'ready');
    if (preview.status !== 'ready') throw new Error(preview.reason);
    assert.equal(preview.value.steps.length, 2);
    assert.deepEqual(preview.value.resources.map((row) => row.displayName).sort(), ['answer.py', 'test_answer.py']);
    const answerResource = await client.liveResolveResource(projectState.rootId, 'answer.py') as Record<string, unknown>;
    const stepA = preview.value.steps.find((step) => step.resourceIds.includes(String(answerResource.resourceId)));
    const stepB = preview.value.steps.find((step) => step.resourceIds.includes(String(secondary.resourceId)));
    assert.ok(stepA && stepB);
    const targetStep = targetName === 'answer.py' ? stepA : stepB;
    const resourceId = targetName === 'answer.py'
      ? String(answerResource.resourceId)
      : String(secondary.resourceId);
    workflow.adoptCodingFixturePlan(taskId, preview.value, true);
    fileOpen = false;
    const provider = createLiveApprovalProvider({
      backend: client,
      resolveApprovalContext: () => ({
        taskId,
        preview: preview.value,
        sessionMarker: client.sessionMarker(),
        backendAlive: () => client.status().state === 'ready',
      }),
      confirm: async (summary) => {
        assert.equal(summary.affectedPaths.length, 1);
        assert.ok([fileA, fileB].includes(summary.affectedPaths[0]!));
        return { affirmed: true, displayedCompletely: true, reviewAcknowledged: true };
      },
    });
    writeFileSync(crashMarker, JSON.stringify({ phase, resourceId }), 'utf8');
    let interrupted: unknown;
    try {
      interrupted = await provider.approveAndExecute();
    } catch (error) {
      interrupted = error;
    }
    await waitForExit(client);
    assert.equal(existsSync(crashMarker), false, 'the phase marker was consumed at the real executor checkpoint');
    const beforeRecovery = {
      fileA: readFileSync(fileA, 'utf8'),
      fileB: readFileSync(fileB, 'utf8'),
    };
    const restarted = await client.start();
    assert.equal(restarted.state, 'ready', restarted.message);
    await new Promise((resolveDelay) => setTimeout(resolveDelay, 150));
    const recovered = snapshot(PYTHON, db, taskId);
    assert.equal(readFileSync(fileA, 'utf8'), beforeRecovery.fileA, 'startup did not replay File A');
    assert.equal(readFileSync(fileB, 'utf8'), beforeRecovery.fileB, 'startup did not replay File B');
    assert.equal(recovered.spent, targetStep === stepB ? 2 : 1);
    assert.ok(Array.isArray(recovered.grant_states));
    assert.ok((recovered.grant_states as Array<[string | null, number]>).every(([revoked, remaining]) => remaining === 0 || revoked !== null), 'all unused authority was revoked after restart');
    const receipts = recovered.receipts as Array<[string, string]>;
    const expectedVerified = phase === 'verified' ? 1 : 0;
    assert.equal(receipts.filter(([, status]) => status === 'SUCCEEDED').length,
      (targetStep === stepB ? 1 : 0) + expectedVerified);
    if (phase === 'consumed') {
      assert.equal(recovered.pending, 1);
      assert.equal((recovered.open_intents as unknown[]).length, targetStep === stepB ? 0 : 0);
      assert.equal(recovered.state, 'PAUSED');
    } else if (phase === 'replaced') {
      assert.equal(recovered.pending, 1);
      assert.equal((recovered.open_intents as unknown[]).length, 1);
      assert.equal(recovered.state, 'PAUSED');
    } else if (targetStep === stepB) {
      assert.equal(recovered.pending, 0);
      assert.equal((recovered.open_intents as unknown[]).length, 0);
      assert.equal(recovered.state, 'COMPLETED');
    } else {
      assert.equal(recovered.pending, 0);
      assert.equal((recovered.open_intents as unknown[]).length, 0);
      assert.equal(recovered.state, 'PARTIALLY_COMPLETED');
    }
    await client.ping();
    assert.equal(readFileSync(fileA, 'utf8'), beforeRecovery.fileA);
    assert.equal(readFileSync(fileB, 'utf8'), beforeRecovery.fileB);
    assert.ok(interrupted !== undefined);
  } finally {
    await companion.disconnect().catch(() => undefined);
    await client.stop();
    rmSync(fixture, { recursive: true, force: true });
  }
}

test('actual fixture backend-child death and restart at File A and File B mutation boundaries', {
  skip: VERSION ? false : SKIP_REASON,
  timeout: 240_000,
}, async () => {
  for (const [phase, target] of [
    ['consumed', 'answer.py'],
    ['replaced', 'answer.py'],
    ['verified', 'answer.py'],
    ['consumed', 'test_answer.py'],
    ['replaced', 'test_answer.py'],
    ['verified', 'test_answer.py'],
  ] as const) {
    await runCrashCase(phase, target);
  }
});
