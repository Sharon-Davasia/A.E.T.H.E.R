/**
 * Application-boundary coding execution acceptance in the dedicated fixture
 * composition. The authenticated VS Code RPC implementation is real, while
 * the editor API response and fixed proposal gateway are synthetic fixtures.
 * This does NOT establish local model or native Windows evidence.
 */
import assert from 'node:assert/strict';
import { provisionGitRuntime } from './support/git-runtime-provisioner';
import { createHash } from 'node:crypto';
import { execFileSync } from 'node:child_process';
import { createRequire } from 'node:module';
import { chmodSync, existsSync, mkdtempSync, mkdirSync, readFileSync, renameSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import test from 'node:test';
import { BackendClient, type BackendLaunchSpec } from '../electron/backend-client';
import { LiveWorkflow } from '../electron/workflow';
import { createLiveApprovalProvider } from '../electron/live-approval-provider';
import { parseEditReceipt, parseGestureChallenge, parsePlannedPreview } from '../shared/live';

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
const SKIP_REASON = 'no AETHER-importable development interpreter; configure AETHER_DEV_PYTHON for supplemental tests';
const REQUIRED_PYTHON_VERSION = '3.12.10';
const ORIGINAL = 'def answer():\n    return 41\n';
const POST = 'def answer():\n    return 42\n';
const SECONDARY_ORIGINAL = 'from answer import answer\n\ndef test_answer():\n    assert answer() == 41\n';
const SECONDARY_POST = 'from answer import answer\n\ndef test_answer():\n    assert answer() == 42\n';
const GOAL = 'Change the fixture answer from 41 to 42.';
const MULTI_GOAL = 'Update answer.py and its dependent test to expect 42.';

function probePython(requiredVersion?: string): { executable: string; version: string } | undefined {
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
      if (requiredVersion && version !== requiredVersion) continue;
      return { executable, version };
    } catch { /* Try the next trusted interpreter. */ }
  }
  return undefined;
}
const PYTHON = probePython();
const PINNED_PYTHON = probePython(REQUIRED_PYTHON_VERSION);
const PINNED_SKIP_REASON = PINNED_PYTHON
  ? ''
  : PYTHON
    ? `required CPython ${REQUIRED_PYTHON_VERSION} unavailable; supplemental interpreter ${PYTHON.executable} is ${PYTHON.version}`
    : `required CPython ${REQUIRED_PYTHON_VERSION} unavailable; no AETHER-importable interpreter found`;

test(`required pinned CPython ${REQUIRED_PYTHON_VERSION} acceptance prerequisite`, {
  skip: PINNED_PYTHON ? false : PINNED_SKIP_REASON,
}, () => {
  assert.ok(PINNED_PYTHON);
  assert.equal(PINNED_PYTHON.version, REQUIRED_PYTHON_VERSION);
});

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

async function waitForFile(path: string, timeoutMs = 8_000): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  while (!existsSync(path) && Date.now() < deadline) {
    await new Promise((resolveDelay) => setTimeout(resolveDelay, 10));
  }
  assert.ok(existsSync(path), `timed out waiting for marker ${path}`);
}

test('supplemental development-interpreter coding flow: authenticated proposal, approval, receipts and Undo', {
  skip: PYTHON ? false : SKIP_REASON,
  timeout: 180_000,
}, async () => {
  assert.ok(PYTHON);
  const fixture = mkdtempSync(join(tmpdir(), 'AETHER-Phase2-Fixture-coding-execution-'));
  const project = join(fixture, 'project');
  const storage = join(fixture, 'storage');
  mkdirSync(project);
  const file = join(project, 'answer.py');
  const secondaryFile = join(project, 'test_answer.py');
  writeFileSync(file, ORIGINAL, 'utf8');
  writeFileSync(secondaryFile, SECONDARY_ORIGINAL, 'utf8');
  const repositoryNote = join(project, 'context.md');
  writeFileSync(repositoryNote, 'baseline note\n', 'utf8');
  execFileSync('git', ['init', '--quiet'], { cwd: project, stdio: 'ignore' });
  execFileSync('git', ['config', 'user.email', 'fixture@example.invalid'], { cwd: project });
  execFileSync('git', ['config', 'user.name', 'AETHER Fixture'], { cwd: project });
  const externalHelper = join(fixture, 'git-diff-helper.sh');
  const helperMarker = join(fixture, 'external-helper-ran');
  writeFileSync(externalHelper, `#!/bin/sh\nprintf invoked > '${helperMarker}'\n`, 'utf8');
  chmodSync(externalHelper, 0o700);
  execFileSync('git', ['add', 'answer.py', 'test_answer.py', 'context.md'], { cwd: project });
  execFileSync('git', ['commit', '--quiet', '-m', 'fixture baseline'], { cwd: project });
  writeFileSync(repositoryNote, 'approved local context evidence\n', 'utf8');
  // Test-scoped approved Git runtime (item B): synthetic inventory + manifest
  // + byte pin OUTSIDE the repository, passed ONLY through this fixture's
  // launch env.  Production pins and production provisioning are untouched.
  const gitRuntime = provisionGitRuntime({
    provisionRoot: join(fixture, 'git-runtime-provision'),
    repositoryRoot: project,
  });
  const database = join(storage, 'tasks.sqlite3');
  const startGate = join(fixture, 'hold-before-model-start');
  const delayNext = join(fixture, 'delay-next-model');
  const modelStarted = join(fixture, 'delayed-model-started');
  const modelCancelled = join(fixture, 'delayed-model-cancelled');
  const publishGate = join(fixture, 'hold-before-publication');
  const crashAfterPersist = join(fixture, 'crash-after-persist');
  const client = new BackendClient({ launchSpec: () => launchSpec(PYTHON, {
    AETHER_ACCEPTANCE_MODE: 'fixture',
    AETHER_FIXTURE_DB: database,
    AETHER_CODING_ACCEPTANCE_MODEL: 'delayed-answer-fixture-v1',
    AETHER_CODING_FIXTURE_START_GATE: startGate,
    AETHER_CODING_FIXTURE_DELAY_NEXT: delayNext,
    AETHER_CODING_FIXTURE_MODEL_STARTED: modelStarted,
    AETHER_CODING_FIXTURE_MODEL_CANCELLED: modelCancelled,
    AETHER_CODING_FIXTURE_PUBLISH_GATE: publishGate,
    AETHER_CODING_FIXTURE_CRASH_AFTER_PERSIST: crashAfterPersist,
    ...gitRuntime.env,
  }) });

  let sessionId = '';
  let documentVersion = 1;
  let fileOpen = true;
  let source = ORIGINAL;
  let repositoryRef: string;
  const editorUri = pathToFileURL(file).href;
  const secondaryEditorUri = pathToFileURL(secondaryFile).href;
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
        if (params.editorUri === editorUri) {
          if (fileOpen || params.documentVersion !== documentVersion) {
            throw new Error('Close the approved fixture file before execution.');
          }
        } else if (params.editorUri === secondaryEditorUri) {
          // Additional sources were independently selected from the registered
          // project; they have no live-buffer version contract to compare.
        } else {
          throw new Error('fixture_editor_binding_changed');
        }
        const selectedPath = params.editorUri === editorUri ? file : secondaryFile;
        const actual = createHash('sha256').update(readFileSync(selectedPath)).digest('hex');
        return {
          status: 'closed',
          workspaceFolders: [workspaceUri],
          resourceUri: params.editorUri,
          documentOpen: false,
          diskSha256: actual,
          observedAt: new Date().toISOString(),
        };
      }
      throw new Error(`unsupported_fixture_rpc:${method}`);
    },
  });

  const approvalContext = (workflow: LiveWorkflow, tamperPreview = false) => {
    const taskId = workflow.plannedTaskId();
    const plannedPreview = workflow.plannedPreview();
    if (!taskId || !plannedPreview || workflow.isProposalOnly()) return null;
    return {
      taskId,
      preview: tamperPreview ? { ...plannedPreview, previewDigest: '0'.repeat(64) } : plannedPreview,
      sessionMarker: client.sessionMarker(),
      backendAlive: () => client.status().state === 'ready',
    };
  };
  const approve = (workflow: LiveWorkflow, affirmed: boolean, tamperPreview = false) => createLiveApprovalProvider({
    backend: client,
    resolveApprovalContext: () => approvalContext(workflow, tamperPreview),
    confirm: async (summary) => {
      assert.equal(summary.affectedPaths.length, 1);
      assert.match(summary.affectedPaths[0]!, /answer\.py$/);
      assert.match(summary.renderedPreview, /return 42/);
      return { affirmed, displayedCompletely: true, reviewAcknowledged: true };
    },
  });
  const approveAnyResource = (workflow: LiveWorkflow) => createLiveApprovalProvider({
    backend: client,
    resolveApprovalContext: () => approvalContext(workflow),
    confirm: async (summary) => {
      assert.equal(summary.affectedPaths.length, 1);
      assert.ok(summary.renderedPreview.length > 0);
      return { affirmed: true, displayedCompletely: true, reviewAcknowledged: true };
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
    const registeredProjectState = workflow.state().project;
    assert.ok(registeredProjectState);
    const outsideInspection = await client.codingInspectRepository(
      sessionId,
      '00000000-0000-4000-8000-000000000001',
    ) as Record<string, unknown>;
    assert.equal(outsideInspection.status, 'unavailable');
    const gitMetadata = join(project, '.git');
    const savedGitMetadata = join(project, '.git-saved-for-unsupported-test');
    renameSync(gitMetadata, savedGitMetadata);
    writeFileSync(gitMetadata, 'gitdir: /outside/untrusted\n', 'utf8');
    try {
      const unsupportedInspection = await client.codingInspectRepository(
        sessionId,
        registeredProjectState.rootId,
      ) as Record<string, unknown>;
      assert.equal(unsupportedInspection.status, 'unavailable');
      assert.equal(unsupportedInspection.reason, 'repository_layout_unsupported');
    } finally {
      rmSync(gitMetadata, { force: true });
      renameSync(savedGitMetadata, gitMetadata);
    }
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

    // Exercise additional-source authorization and a true authenticated
    // dependency-ordered two-resource proposal through Electron -> channel ->
    // VS Code companion -> backend. The explicit test consent below represents
    // the trusted main-process source-consent decision; source refs are issued
    // only after that affirmative response and are one-use.
    const projectState = workflow.state().project;
    assert.ok(projectState);
    await companion.request('coding.editor.notify', {
      event: 'workspace_context', evidence: evidence(false),
    });
    const refreshRows = await client.codingContextSessions() as { sessions: Array<Record<string, unknown>> };
    const refreshObservation = refreshRows.sessions[0]!;
    const refreshGrant = await client.codingAuthorizeContext({
      sessionId,
      observationId: String(refreshObservation.observationId),
      observationRevision: Number(refreshObservation.observationRevision),
      observationDigest: String(refreshObservation.observationDigest),
      includeSource: true,
      includeDiagnostics: false,
    }) as Record<string, unknown>;
    assert.equal(refreshGrant.status, 'authorized');
    const multiContextRows = await client.codingContextSessions() as { sessions: Array<Record<string, unknown>> };
    const multiContext = multiContextRows.sessions[0]!;
    const inspectionRaw = await client.codingInspectRepository(sessionId, projectState.rootId) as Record<string, unknown>;
    assert.equal(inspectionRaw.status, 'ready', JSON.stringify(inspectionRaw));
    const inspectionRef = String(inspectionRaw.inspectionRef);
    const repositoryEvidence = JSON.parse(String(inspectionRaw.reviewText)) as Record<string, unknown>;
    assert.equal(repositoryEvidence.root_id, projectState.rootId);
    assert.match(String(repositoryEvidence.executable_sha256), /^[a-f0-9]{64}$/);
    assert.match(String(repositoryEvidence.status_text), /context\.md/);
    assert.match(String(repositoryEvidence.diff_text), /approved local context evidence/);
    execFileSync('git', ['config', 'diff.external', externalHelper], { cwd: project });
    const poisonedInspection = await client.codingInspectRepository(
      sessionId,
      projectState.rootId,
    ) as Record<string, unknown>;
    assert.equal(poisonedInspection.status, 'unavailable');
    assert.equal(poisonedInspection.reason, 'repository_configuration_unsupported');
    assert.equal(existsSync(helperMarker), false, 'repository-controlled external diff helper is never run');
    execFileSync('git', ['config', '--unset', 'diff.external'], { cwd: project });
    const inclusion = await client.codingAuthorizeRepository(sessionId, inspectionRef, String(inspectionRaw.reviewSha256)) as Record<string, unknown>;
    assert.equal(inclusion.status, 'authorized');
    repositoryRef = String(inclusion.repositoryRef);
    assert.match(repositoryRef, /^[a-f0-9]{32}$/);
    const resolvedSecondary = await client.liveResolveResource(projectState.rootId, 'test_answer.py') as Record<string, unknown>;
    assert.match(String(resolvedSecondary.resourceId), /^file:/);
    const sourceConsent = await client.codingAuthorizeSources({
      sessionId,
      observationId: String(multiContext.observationId),
      observationRevision: Number(multiContext.observationRevision),
      observationDigest: String(multiContext.observationDigest),
      resourceIds: [String(resolvedSecondary.resourceId)],
    }) as Record<string, unknown>;
    assert.equal(sourceConsent.status, 'authorized', JSON.stringify(sourceConsent));
    assert.ok(Array.isArray(sourceConsent.sources));
    const authorizedSource = (sourceConsent.sources as Array<Record<string, unknown>>)[0]!;
    assert.equal(authorizedSource.resourceId, resolvedSecondary.resourceId);
    assert.match(String(authorizedSource.resourceRef), /^[a-f0-9]{32}$/);
    const multiProposal = await client.codingPropose({
      goal: MULTI_GOAL,
      sessionId,
      observationId: String(multiContext.observationId),
      observationRevision: Number(multiContext.observationRevision),
      observationDigest: String(multiContext.observationDigest),
      sourceRefs: [String(authorizedSource.resourceRef)],
      repositoryRefs: [repositoryRef],
    }) as Record<string, unknown>;
    assert.equal(multiProposal.status, 'ready', JSON.stringify(multiProposal));
    const multiTask = String(multiProposal.taskId);
    const multiPreview = parsePlannedPreview(await client.liveGetPlannedPreview(multiTask));
    assert.equal(multiPreview.status, 'ready');
    if (multiPreview.status !== 'ready') throw new Error(multiPreview.reason);
    assert.equal(multiPreview.value.resources.length, 2);
    assert.deepEqual(
      multiPreview.value.resources.map((item) => item.displayName).sort(),
      ['answer.py', 'test_answer.py'],
    );
    assert.equal(multiPreview.value.steps.length, 2);
    assert.deepEqual(multiPreview.value.steps[0]!.dependencies, []);
    assert.deepEqual(multiPreview.value.steps[1]!.dependencies, [multiPreview.value.steps[0]!.stepId]);
    workflow.adoptCodingFixturePlan(multiTask, multiPreview.value, true);
    let tamperedMultiConfirmationShown = false;
    const tamperedMultiProvider = createLiveApprovalProvider({
      backend: client,
      resolveApprovalContext: () => ({
        taskId: multiTask,
        preview: { ...multiPreview.value, previewDigest: '0'.repeat(64) },
        sessionMarker: client.sessionMarker(),
        backendAlive: () => client.status().state === 'ready',
      }),
      confirm: async () => {
        tamperedMultiConfirmationShown = true;
        return { affirmed: true, displayedCompletely: true, reviewAcknowledged: true };
      },
    });
    const tamperedMulti = await tamperedMultiProvider.approveAndExecute();
    assert.equal(tamperedMulti.status, 'unavailable');
    assert.equal(tamperedMulti.gestureSigned, false);
    assert.equal(tamperedMultiConfirmationShown, false);
    const dependentStep = multiPreview.value.steps.find((step) => step.dependencies.length > 0);
    assert.ok(dependentStep);
    const prematureExecution = await client.liveExecuteEdit(multiTask, dependentStep.stepId) as Record<string, unknown>;
    assert.equal(prematureExecution.reason, 'coding_dependency_not_satisfied');
    assert.equal(readFileSync(file, 'utf8'), ORIGINAL);
    assert.equal(readFileSync(secondaryFile, 'utf8'), SECONDARY_ORIGINAL);
    const prerequisiteStep = multiPreview.value.steps.find((step) => step.dependencies.length === 0);
    assert.ok(prerequisiteStep);
    const challenge = parseGestureChallenge(await client.liveBeginGesture(multiTask, prerequisiteStep.stepId));
    assert.equal(challenge.status, 'ready');
    if (challenge.status !== 'ready') throw new Error(challenge.reason);
    const badScopeBinding = { ...challenge.binding, scopeDigest: '0'.repeat(64) };
    const badScopeSigned = client.signGesture(challenge.nonce, badScopeBinding, 'APPROVE');
    const badScopeResult = await client.liveSubmitGesture({
      nonce: badScopeSigned.nonce,
      binding: badScopeBinding,
      assertedAt: badScopeSigned.asserted_at,
      userIntent: badScopeSigned.user_intent,
      signature: badScopeSigned.signature,
    }) as Record<string, unknown>;
    assert.equal(badScopeResult.reason, 'gesture_binding_mismatch');
    const identityChallenge = parseGestureChallenge(await client.liveBeginGesture(multiTask, prerequisiteStep.stepId));
    assert.equal(identityChallenge.status, 'ready');
    if (identityChallenge.status !== 'ready') throw new Error(identityChallenge.reason);
    const badIdentityBinding = { ...identityChallenge.binding, stepId: dependentStep.stepId };
    const badIdentitySigned = client.signGesture(identityChallenge.nonce, badIdentityBinding, 'APPROVE');
    const badIdentityResult = await client.liveSubmitGesture({
      nonce: badIdentitySigned.nonce,
      binding: badIdentityBinding,
      assertedAt: badIdentitySigned.asserted_at,
      userIntent: badIdentitySigned.user_intent,
      signature: badIdentitySigned.signature,
    }) as Record<string, unknown>;
    assert.equal(badIdentityResult.reason, 'gesture_binding_mismatch');
    assert.equal(readFileSync(file, 'utf8'), ORIGINAL);
    assert.equal(readFileSync(secondaryFile, 'utf8'), SECONDARY_ORIGINAL);

    const reviewedPaths: string[] = [];
    const multiProvider = createLiveApprovalProvider({
      backend: client,
      resolveApprovalContext: () => {
        const taskId = workflow.plannedTaskId();
        const plannedPreview = workflow.plannedPreview();
        if (!taskId || !plannedPreview || workflow.isProposalOnly()) return null;
        return {
          taskId,
          preview: plannedPreview,
          sessionMarker: client.sessionMarker(),
          backendAlive: () => client.status().state === 'ready',
        };
      },
      confirm: async (summary) => {
        assert.equal(summary.affectedPaths.length, 1);
        const affectedPath = summary.affectedPaths[0]!;
        assert.ok(affectedPath === file || affectedPath === secondaryFile, affectedPath);
        reviewedPaths.push(affectedPath);
        assert.ok(summary.renderedPreview.length > 0);
        return { affirmed: true, displayedCompletely: true, reviewAcknowledged: true };
      },
    });
    fileOpen = false;
    const multiAccepted = await multiProvider.approveAndExecute();
    assert.equal(multiAccepted.status, 'executed', JSON.stringify(multiAccepted));
    if (multiAccepted.status !== 'executed') throw new Error('two-file fixture did not execute');
    assert.equal(multiAccepted.outcome, 'SUCCEEDED');
    assert.deepEqual(reviewedPaths, [file, secondaryFile]);
    assert.equal(readFileSync(file, 'utf8'), POST);
    assert.equal(readFileSync(secondaryFile, 'utf8'), SECONDARY_POST);
    assert.equal(multiAccepted.receipts?.length, 2);
    const multiReceipts = multiAccepted.receipts ?? [];
    assert.deepEqual(multiReceipts.map((item) => item.resourceId), [
      String((await client.liveResolveResource(projectState.rootId, 'answer.py') as Record<string, unknown>).resourceId),
      String(resolvedSecondary.resourceId),
    ]);
    for (const item of multiReceipts) {
      assert.equal(item.status, 'SUCCEEDED');
      const durable = parseEditReceipt(await client.liveGetReceipt(item.receiptId));
      assert.equal(durable.status, 'ready');
      if (durable.status !== 'ready') throw new Error('per-file receipt unavailable');
      assert.equal(durable.receipt.status, 'SUCCEEDED');
      assert.equal(durable.receipt.verified, true);
    }
    const multiReplay = await multiProvider.approveAndExecute();
    assert.notEqual(multiReplay.status, 'executed');
    assert.equal(readFileSync(file, 'utf8'), POST);
    assert.equal(readFileSync(secondaryFile, 'utf8'), SECONDARY_POST);

    // Each per-file Undo is prepared and approved as a separate one-resource
    // plan; no multi-file rollback or atomicity is implied.
    for (const receipt of multiReceipts) {
      const undoPrepared = await workflow.prepareUndo(receipt.receiptId);
      assert.equal(undoPrepared.status, 'ready', JSON.stringify(undoPrepared));
      const perFileUndo = await approveAnyResource(workflow).approveAndExecute();
      assert.equal(perFileUndo.status, 'executed', JSON.stringify(perFileUndo));
    }
    assert.equal(readFileSync(file, 'utf8'), ORIGINAL);
    assert.equal(readFileSync(secondaryFile, 'utf8'), SECONDARY_ORIGINAL);

    // Run a second authenticated multi-file proposal that becomes stale on File B
    // only after File A has a durable success receipt.
    documentVersion += 1;
    await companion.request('coding.editor.notify', { event: 'workspace_context', evidence: evidence(false) });
    const staleRows = await client.codingContextSessions() as { sessions: Array<Record<string, unknown>> };
    const staleContext = staleRows.sessions[0]!;
    const staleGrant = await client.codingAuthorizeContext({
      sessionId,
      observationId: String(staleContext.observationId),
      observationRevision: Number(staleContext.observationRevision),
      observationDigest: String(staleContext.observationDigest),
      includeSource: true,
      includeDiagnostics: false,
    }) as Record<string, unknown>;
    assert.equal(staleGrant.status, 'authorized');
    const staleCurrentRows = await client.codingContextSessions() as { sessions: Array<Record<string, unknown>> };
    const staleCurrent = staleCurrentRows.sessions[0]!;
    const staleRepositoryInspection = await client.codingInspectRepository(sessionId, projectState.rootId) as Record<string, unknown>;
    assert.equal(staleRepositoryInspection.status, 'ready');
    const staleRepoInclusion = await client.codingAuthorizeRepository(
      sessionId,
      String(staleRepositoryInspection.inspectionRef),
      String(staleRepositoryInspection.reviewSha256),
    ) as Record<string, unknown>;
    assert.equal(staleRepoInclusion.status, 'authorized');
    const staleResolvedSecondary = await client.liveResolveResource(
      projectState.rootId,
      'test_answer.py',
    ) as Record<string, unknown>;
    const staleSecondaryConsent = await client.codingAuthorizeSources({
      sessionId,
      observationId: String(staleCurrent.observationId),
      observationRevision: Number(staleCurrent.observationRevision),
      observationDigest: String(staleCurrent.observationDigest),
      resourceIds: [String(staleResolvedSecondary.resourceId)],
    }) as Record<string, unknown>;
    assert.equal(staleSecondaryConsent.status, 'authorized', JSON.stringify(staleSecondaryConsent));
    const staleSourceRef = String((staleSecondaryConsent.sources as Array<Record<string, unknown>>)[0]!.resourceRef);
    const staleProposal = await client.codingPropose({
      goal: MULTI_GOAL,
      sessionId,
      observationId: String(staleCurrent.observationId),
      observationRevision: Number(staleCurrent.observationRevision),
      observationDigest: String(staleCurrent.observationDigest),
      sourceRefs: [staleSourceRef],
      repositoryRefs: [String(staleRepoInclusion.repositoryRef)],
    }) as Record<string, unknown>;
    assert.equal(staleProposal.status, 'ready', JSON.stringify(staleProposal));
    const staleTask = String(staleProposal.taskId);
    const stalePreview = parsePlannedPreview(await client.liveGetPlannedPreview(staleTask));
    assert.equal(stalePreview.status, 'ready');
    if (stalePreview.status !== 'ready') throw new Error(stalePreview.reason);
    workflow.adoptCodingFixturePlan(staleTask, stalePreview.value, true);
    const originalCancel = client.liveCancelApprovals.bind(client);
    client.liveCancelApprovals = async () => { throw new Error('simulated desktop disconnect'); };
    let staleMutated = false;
    const stalePartialProvider = createLiveApprovalProvider({
      backend: client,
      resolveApprovalContext: () => ({
        taskId: staleTask,
        preview: stalePreview.value,
        sessionMarker: client.sessionMarker(),
        backendAlive: () => client.status().state === 'ready',
      }),
      confirm: async (summary) => {
        assert.equal(summary.affectedPaths.length, 1);
        if (summary.affectedPaths[0] === secondaryFile && !staleMutated) {
          writeFileSync(secondaryFile, 'from answer import answer\n\ndef test_answer():\n    assert answer() == 43\n', 'utf8');
          staleMutated = true;
        }
        return { affirmed: true, displayedCompletely: true, reviewAcknowledged: true };
      },
    });
    const stalePartial = await stalePartialProvider.approveAndExecute();
    client.liveCancelApprovals = originalCancel;
    assert.equal(stalePartial.status, 'executed', JSON.stringify(stalePartial));
    if (stalePartial.status !== 'executed') throw new Error('partial result missing');
    assert.equal(stalePartial.outcome, 'PARTIALLY_COMPLETED');
    assert.equal(stalePartial.receipts?.length, 1);
    assert.equal(readFileSync(file, 'utf8'), POST);
    assert.equal(readFileSync(secondaryFile, 'utf8'), 'from answer import answer\n\ndef test_answer():\n    assert answer() == 43\n');
    const settledPreview = await client.liveGetPlannedPreview(staleTask) as Record<string, unknown>;
    assert.equal(settledPreview.executionState, 'PARTIALLY_COMPLETED');
    const consumedGrantStates = execFileSync(PYTHON!.executable, ['-c', [
      'import json, sqlite3, sys',
      'db, task = sys.argv[1:]',
      'con = sqlite3.connect(db)',
      'rows = con.execute("SELECT s.revoked_at FROM exact_approval_grant_consumptions c JOIN exact_approval_grant_state s USING (approval_id) WHERE c.task_id = ?", (task,)).fetchall()',
      'print(json.dumps(rows))',
    ].join('; '), database, staleTask], { encoding: 'utf8' }).trim();
    assert.ok(JSON.parse(consumedGrantStates).length >= 1);
    assert.ok(JSON.parse(consumedGrantStates).every((row: [string | null]) => row[0] === null), 'consumed grant remains spent, not revoked as unused');
    const partialReplay = await stalePartialProvider.approveAndExecute();
    assert.notEqual(partialReplay.status, 'executed');
    assert.equal(readFileSync(file, 'utf8'), POST);
    const staleReceipt = stalePartial.receipts![0]!;
    assert.equal(staleReceipt.resourceId, String((await client.liveResolveResource(projectState.rootId, 'answer.py') as Record<string, unknown>).resourceId));
    writeFileSync(file, 'def answer():\n    return 99\n', 'utf8');
    const conflictUndo = await workflow.prepareUndo(staleReceipt.receiptId);
    assert.equal(conflictUndo.status, 'unavailable');
    writeFileSync(file, POST, 'utf8');
    const singleUndo = await workflow.prepareUndo(staleReceipt.receiptId);
    assert.equal(singleUndo.status, 'ready', JSON.stringify(singleUndo));
    const undoPartialFile = await approveAnyResource(workflow).approveAndExecute();
    assert.equal(undoPartialFile.status, 'executed', JSON.stringify(undoPartialFile));
    assert.equal(readFileSync(file, 'utf8'), ORIGINAL);

    const refreshAuthorizedContext = async (): Promise<Record<string, unknown>> => {
      documentVersion += 1;
      await companion.request('coding.editor.notify', {
        event: 'workspace_context', evidence: evidence(false),
      });
      const contextRows = await client.codingContextSessions() as { sessions: Array<Record<string, unknown>> };
      const context = contextRows.sessions.find((item) => item.sessionId === sessionId);
      assert.ok(context);
      const consent = await client.codingAuthorizeContext({
        sessionId,
        observationId: String(context.observationId),
        observationRevision: Number(context.observationRevision),
        observationDigest: String(context.observationDigest),
        includeSource: true,
        includeDiagnostics: false,
      }) as Record<string, unknown>;
      assert.equal(consent.status, 'authorized', JSON.stringify(consent));
      const authorizedRows = await client.codingContextSessions() as { sessions: Array<Record<string, unknown>> };
      const authorizedContext = authorizedRows.sessions.find((item) => item.sessionId === sessionId);
      assert.ok(authorizedContext);
      return authorizedContext;
    };
    const startProposal = async (context: Record<string, unknown>) => client.codingStartProposal({
      goal: GOAL,
      sessionId,
      observationId: String(context.observationId),
      observationRevision: Number(context.observationRevision),
      observationDigest: String(context.observationDigest),
    }) as Promise<Record<string, unknown>>;
    const taskCount = (): number => Number(execFileSync(PYTHON!.executable, ['-c', [
      'import sqlite3, sys',
      'con = sqlite3.connect(sys.argv[1])',
      'print(con.execute("SELECT COUNT(*) FROM tasks").fetchone()[0])',
    ].join('; '), database], { encoding: 'utf8' }).trim());

    // Cancellation before the operation coroutine starts: the pipe remains
    // responsive and its one-use source evidence is discarded.
    writeFileSync(startGate, 'hold', 'utf8');
    const preStartContext = await refreshAuthorizedContext();
    const preStartOperation = await startProposal(preStartContext);
    assert.equal(preStartOperation.status, 'accepted', JSON.stringify(preStartOperation));
    const preStartId = String(preStartOperation.operationId);
    const preStartCancel = await client.codingCancelProposalOperation(sessionId, preStartId) as Record<string, unknown>;
    assert.equal(preStartCancel.status, 'cancelled', JSON.stringify(preStartCancel));
    assert.equal(existsSync(modelStarted), false);
    rmSync(startGate, { force: true });
    const preStartStatus = await client.codingProposalOperationStatus(sessionId, preStartId) as Record<string, unknown>;
    assert.equal(preStartStatus.status, 'cancelled');
    await client.ping();

    // Cancellation during real await-based synthetic inference. The model
    // writes its own started/cancelled markers; no Electron promise is merely
    // abandoned and no proposal task/plan can be replayed.
    const inferenceContext = await refreshAuthorizedContext();
    const tasksBeforeInference = taskCount();
    writeFileSync(delayNext, 'delay', 'utf8');
    const inferenceOperation = await startProposal(inferenceContext);
    assert.equal(inferenceOperation.status, 'accepted', JSON.stringify(inferenceOperation));
    const inferenceId = String(inferenceOperation.operationId);
    const inferenceDeadline = Date.now() + 8_000;
    let inferenceStatus = await client.codingProposalOperationStatus(sessionId, inferenceId) as Record<string, unknown>;
    while (!existsSync(modelStarted) && Date.now() < inferenceDeadline) {
      if (['failed', 'cancelled', 'cancellation_unconfirmed'].includes(String(inferenceStatus.status))) {
        throw new Error(`proposal settled before synthetic inference marker: ${JSON.stringify(inferenceStatus)}`);
      }
      await new Promise((resolveDelay) => setTimeout(resolveDelay, 20));
      inferenceStatus = await client.codingProposalOperationStatus(sessionId, inferenceId) as Record<string, unknown>;
    }
    assert.ok(existsSync(modelStarted), `delayed gateway start missing: ${JSON.stringify(inferenceStatus)}`);
    assert.equal(inferenceStatus.status, 'running');
    assert.equal(inferenceStatus.modelStarted, true);
    const inferenceCancel = await client.codingCancelProposalOperation(sessionId, inferenceId) as Record<string, unknown>;
    assert.equal(inferenceCancel.status, 'cancelled', JSON.stringify(inferenceCancel));
    assert.equal(inferenceCancel.gatewayCancellationConfirmed, true);
    await waitForFile(modelCancelled);
    const inferenceResult = await client.codingProposalOperationResult(sessionId, inferenceId) as Record<string, unknown>;
    assert.equal(inferenceResult.status, 'cancelled');
    assert.equal(inferenceStatus.taskId, null);
    assert.equal(taskCount(), tasksBeforeInference);
    await client.ping();

    // Inject cancellation after plan persistence but before operation result
    // publication. The durable task must be terminal/non-authorizable and its
    // process-local proposal bytes are removed by the backend.
    const publicationContext = await refreshAuthorizedContext();
    writeFileSync(publishGate, 'hold', 'utf8');
    const publicationOperation = await startProposal(publicationContext);
    assert.equal(publicationOperation.status, 'accepted', JSON.stringify(publicationOperation));
    const publicationId = String(publicationOperation.operationId);
    let publicationStatus: Record<string, unknown> = {};
    const publicationDeadline = Date.now() + 10_000;
    while (Date.now() < publicationDeadline) {
      publicationStatus = await client.codingProposalOperationStatus(sessionId, publicationId) as Record<string, unknown>;
      if (publicationStatus.status === 'persisted') break;
      await new Promise((resolveDelay) => setTimeout(resolveDelay, 20));
    }
    assert.equal(publicationStatus.status, 'persisted', JSON.stringify(publicationStatus));
    const cancelledTaskId = String(publicationStatus.taskId);
    const publicationCancel = await client.codingCancelProposalOperation(sessionId, publicationId) as Record<string, unknown>;
    assert.equal(publicationCancel.status, 'cancelled', JSON.stringify(publicationCancel));
    assert.equal(publicationCancel.gatewayCancellationConfirmed, null);
    rmSync(publishGate, { force: true });
    const cancelledPreview = await client.liveGetPlannedPreview(cancelledTaskId) as Record<string, unknown>;
    assert.equal(cancelledPreview.executionState, 'CANCELLED');
    const persistedOperationEvents = JSON.parse(execFileSync(PYTHON!.executable, ['-c', [
      'import json, sqlite3, sys',
      'con = sqlite3.connect(sys.argv[1])',
      'rows = con.execute("SELECT event_type, data_json FROM task_events WHERE task_id = ? ORDER BY seq", (sys.argv[2],)).fetchall()',
      'print(json.dumps(rows))',
    ].join('; '), database, cancelledTaskId], { encoding: 'utf8' }).trim()) as Array<[string, string]>;
    const persistedEvent = persistedOperationEvents.find(([kind]) => kind === 'CODING_PROPOSAL_OPERATION_PERSISTED');
    const cancelledEvent = persistedOperationEvents.find(([kind]) => kind === 'CODING_PROPOSAL_CANCELLED');
    assert.ok(persistedEvent);
    assert.ok(cancelledEvent);
    assert.equal(JSON.parse(persistedEvent[1]).operation_id, publicationId);
    assert.equal(JSON.parse(cancelledEvent[1]).operation_id, publicationId);
    assert.equal(typeof JSON.parse(persistedEvent[1]).plan_hash, 'string');
    const cancelledReplay = await client.codingProposalOperationResult(sessionId, publicationId) as Record<string, unknown>;
    assert.equal(cancelledReplay.status, 'cancelled');

    // A later independently consented request succeeds. Cancellation after
    // completion is too late and cannot rewrite or suppress that result.
    const freshProposalContext = await refreshAuthorizedContext();
    const successfulOperation = await startProposal(freshProposalContext);
    assert.equal(successfulOperation.status, 'accepted', JSON.stringify(successfulOperation));
    const successfulId = String(successfulOperation.operationId);
    let successfulStatus: Record<string, unknown> = {};
    const successDeadline = Date.now() + 10_000;
    while (Date.now() < successDeadline) {
      successfulStatus = await client.codingProposalOperationStatus(sessionId, successfulId) as Record<string, unknown>;
      if (successfulStatus.status === 'completed') break;
      if (['failed', 'cancelled', 'cancellation_unconfirmed'].includes(String(successfulStatus.status))) break;
      await new Promise((resolveDelay) => setTimeout(resolveDelay, 20));
    }
    assert.equal(successfulStatus.status, 'completed', JSON.stringify(successfulStatus));
    const successfulResult = await client.codingProposalOperationResult(sessionId, successfulId) as Record<string, unknown>;
    assert.equal(successfulResult.status, 'ready', JSON.stringify(successfulResult));
    assert.equal(successfulResult.taskId, successfulStatus.taskId,
      'the completed operation delivers its own proposal bytes exactly once');

    // A late cancel must still be possible, because the *persisted proposal*
    // must never remain approvable after the client withdraws it. What a late
    // cancel must not do is rewrite the bytes already delivered: the result
    // above was taken first and must stay exactly as observed.
    const lateCancel = await client.codingCancelProposalOperation(sessionId, successfulId) as Record<string, unknown>;
    assert.equal(lateCancel.status, 'cancelled_after_delivery', JSON.stringify(lateCancel));
    assert.equal(lateCancel.proposalInvalidated, true);
    const afterLateCancel = await client.codingProposalOperationResult(sessionId, successfulId) as Record<string, unknown>;
    assert.equal(afterLateCancel.status, 'delivered', JSON.stringify(afterLateCancel));
    assert.equal(afterLateCancel.reason, 'proposal_result_already_delivered',
      'bytes already delivered are never handed out a second time');

    // Kill the real backend child immediately after its proposal plan and
    // operation identity have committed, before publication/receipt delivery.
    // Startup must pause the plan and never resume it automatically.
    const tasksBeforeCrash = taskCount();
    const crashContext = await refreshAuthorizedContext();
    writeFileSync(publishGate, 'hold', 'utf8');
    const crashOperation = await startProposal(crashContext);
    assert.equal(crashOperation.status, 'accepted', JSON.stringify(crashOperation));
    const crashOperationId = String(crashOperation.operationId);
    let crashStatus: Record<string, unknown> = {};
    const persistenceDeadline = Date.now() + 10_000;
    while (Date.now() < persistenceDeadline) {
      crashStatus = await client.codingProposalOperationStatus(sessionId, crashOperationId) as Record<string, unknown>;
      if (crashStatus.status === 'persisted') break;
      await new Promise((resolveDelay) => setTimeout(resolveDelay, 20));
    }
    assert.equal(crashStatus.status, 'persisted', JSON.stringify(crashStatus));
    writeFileSync(crashAfterPersist, 'crash', 'utf8');
    rmSync(publishGate, { force: true });
    const exitDeadline = Date.now() + 10_000;
    while (client.status().state === 'ready' && Date.now() < exitDeadline) {
      await new Promise((resolveDelay) => setTimeout(resolveDelay, 25));
    }
    assert.notEqual(client.status().state, 'ready', 'fault injection terminated the backend child');
    assert.equal(existsSync(crashAfterPersist), false);
    assert.equal(taskCount(), tasksBeforeCrash + 1);
    const restarted = await client.start();
    assert.equal(restarted.state, 'ready', restarted.message);
    const recoveredTaskRows = JSON.parse(execFileSync(PYTHON!.executable, ['-c', [
      'import json, sqlite3, sys',
      'con = sqlite3.connect(sys.argv[1])',
      'row = con.execute("SELECT id, state FROM tasks ORDER BY created_at DESC LIMIT 1").fetchone()',
      'events = con.execute("SELECT event_type, data_json FROM task_events WHERE task_id = ? ORDER BY seq", (row[0],)).fetchall()',
      'print(json.dumps({"task": row, "events": events}))',
    ].join('; '), database], { encoding: 'utf8' }).trim()) as {
      task: [string, string]; events: Array<[string, string]>;
    };
    assert.equal(recoveredTaskRows.task[1], 'PAUSED');
    const crashEvent = recoveredTaskRows.events.find(([kind]) => kind === 'CODING_PROPOSAL_OPERATION_PERSISTED');
    assert.ok(crashEvent);
    assert.equal(JSON.parse(crashEvent[1]).operation_id, crashOperationId);
    assert.ok(recoveredTaskRows.events.some(([kind]) => kind === 'RESTART_RECOVERY_PAUSED'));
    const noGrant = execFileSync(PYTHON!.executable, ['-c', [
      'import sqlite3, sys',
      'con = sqlite3.connect(sys.argv[1])',
      'print(con.execute("SELECT COUNT(*) FROM exact_approval_grants WHERE task_id = ?", (sys.argv[2],)).fetchone()[0])',
    ].join('; '), database, recoveredTaskRows.task[0]], { encoding: 'utf8' }).trim();
    assert.equal(noGrant, '0');
    assert.equal(readFileSync(file, 'utf8'), ORIGINAL, 'restart did not replay or mutate the fixture');
  } finally {
    await companion.disconnect().catch(() => undefined);
    await client.stop();
    rmSync(fixture, { recursive: true, force: true });
  }
});
