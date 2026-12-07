import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { pathToFileURL } from 'node:url';
import type { BackendExitObservation, ObservedBackendSession } from '../electron/backend-client';
import type { CodingContextSession } from '../electron/coding-context';
import { metadataAcknowledgement, metadataRegistration, Native04Campaign, observeBackendShutdown } from '../electron/native04';

function digest(bytes: string | Buffer) {
  return createHash('sha256').update(bytes).digest('hex');
}

function observed(overrides: Partial<ObservedBackendSession> = {}): ObservedBackendSession {
  return {
    backendPid: 5, backendRuntimePid: 6, backendInstance: '954c925a-c4e1-4ad7-861d-0f3ad3dedf49',
    isReady: () => true, acknowledgeShutdown: async () => true,
    termination: () => ({ method: 'unknown_termination', exitObserved: false, exitCode: null, signal: null, at: null }),
    ...overrides,
  };
}

function workspaceFixture(root: string, hasExternalAddress = () => false) {
  const workspace = join(root, 'project', 'synthetic-workspace');
  const evidence = join(root, 'evidence');
  mkdirSync(workspace, { recursive: true });
  mkdirSync(evidence);
  const editor = join(workspace, 'metadata.txt');
  const notes = join(workspace, 'notes.md');
  writeFileSync(editor, 'metadata fixture');
  writeFileSync(notes, 'notes fixture');
  const editorSha = digest(readFileSync(editor));
  const contract = JSON.stringify({
    schema: 'wp03-launch-contract/1', metadataOnly: true, workspace,
    fixtureDb: join(root, 'storage', 'tasks.sqlite3'), workspaceHashes: { [editor]: editorSha, [notes]: digest(readFileSync(notes)) },
  });
  writeFileSync(join(evidence, 'launch-contract.json'), contract);
  const campaign = new Native04Campaign(root, digest(contract), hasExternalAddress);
  return { campaign, evidence, workspace, editor, editorSha };
}

test('pairing requires current GUI and install receipts, authorization, workspace and backend instance', (t) => {
  const root = mkdtempSync(join(tmpdir(), 'AETHER-Phase2-MetadataOnly-unit-'));
  if (process.env.AETHER_TEST_RETAIN_ROOTS !== '1') t.after(() => rmSync(root, { recursive: true, force: true }));
  let online = false;
  const { campaign, evidence, workspace, editor } = workspaceFixture(root, () => online);
  const backend = observed();
  const now = Date.now();
  const at = new Date(now).toISOString();
  const put = (name: string, value: object) => {
    const json = JSON.stringify(value);
    writeFileSync(join(evidence, `${name}.json`), json);
    return digest(json);
  };
  const processSha256 = put('vscode-gui-process', { processId: process.pid });
  const installReceiptSha256 = put('vscode-install', { status: 'installed' });
  const props = { ...campaign.sessionBinding(backend), workspace, processId: process.pid, at };
  const environmentSha256 = 'c'.repeat(64);
  const desktop = { schema: 'wp03-desktop-verified/2', launchContractSha256: campaign.launchContractSha256, environmentSha256 };
  const desktopVerificationSha256 = put('desktop-verified', desktop);
  const binding = { desktopVerificationSha256, environmentSha256 };
  const guiReceiptSha256 = put('vscode-gui', { schema: 'wp03-vscode-gui/1', status: 'ready', ...props, processSha256, installReceiptSha256, binding });
  assert.equal(campaign.pairingGate(backend, now), undefined);
  const authorizationSha256 = put('vscode-pairing-authorized', { schema: 'wp03-vscode-pairing-authorized/1', ...props, ...binding, guiReceiptSha256 });
  assert.deepEqual(campaign.pairingGate(backend, now), { guiReceiptSha256, authorizationSha256, expiresAtMs: now + 600_000 });
  assert.equal(campaign.pairingGate(backend, now + 600_000), undefined);
  assert.equal(campaign.pairingGate(observed({ backendRuntimePid: 9 }), now), undefined);
  assert.equal(campaign.pairingGate(observed({ isReady: () => false }), now), undefined);
  online = true;
  assert.equal(campaign.pairingGate(backend, now), undefined);
  online = false;
  put('desktop-verified', { ...desktop, environmentSha256: 'd'.repeat(64) });
  assert.equal(campaign.pairingGate(backend, now), undefined);
  put('desktop-verified', desktop);
  writeFileSync(editor, 'changed fixture');
  assert.equal(campaign.pairingGate(backend, now), undefined);
  writeFileSync(editor, 'metadata fixture');
  put('vscode-install', { status: 'changed' });
  assert.equal(campaign.pairingGate(backend, now), undefined);
  put('vscode-install', { status: 'installed' });
  put('native04-stop-attempt', {});
  assert.equal(campaign.pairingGate(backend, now), undefined);
});

test('metadata evidence binds exact editor, expiry and the authenticated non-disclosing acknowledgement', (t) => {
  const root = mkdtempSync(join(tmpdir(), 'AETHER-Phase2-MetadataOnly-unit-'));
  if (process.env.AETHER_TEST_RETAIN_ROOTS !== '1') t.after(() => rmSync(root, { recursive: true, force: true }));
  const { campaign, evidence, workspace, editor, editorSha } = workspaceFixture(root);
  const expiresAt = new Date(Date.now() + 60_000).toISOString();
  const target: CodingContextSession = {
    sessionId: 'a'.repeat(32), workspaceId: 'workspace', activeEditorUri: pathToFileURL(editor).href,
    resourceId: 'file:fixture', roots: [{ alias: 'synthetic-workspace', path: workspace }], documentVersion: 1,
    bufferSha256: editorSha, diskSha256: editorSha, observationId: 'b'.repeat(32), observationRevision: 2,
    observationDigest: 'c'.repeat(64), expiresAt,
  };
  assert.ok(campaign.matchesObservation(target));
  assert.equal(campaign.matchesObservation({ ...target, bufferSha256: 'd'.repeat(64) }), false);
  assert.equal(campaign.matchesObservation({ ...target, activeEditorUri: pathToFileURL(join(root, 'metadata.txt')).href }), false);
  assert.equal(campaign.matchesObservation(target, Date.parse(expiresAt)), false);
  const ack = {
    status: 'authorized', includeSource: false, includeDiagnostics: false, observationId: 'd'.repeat(32), observationRevision: 3,
    observationDigest: 'e'.repeat(64), clientPort: 50001, documentVersion: 1, expiresAt, activeEditorUri: target.activeEditorUri, diskSha256: editorSha,
  };
  const parsed = metadataAcknowledgement(ack, target);
  assert.ok(parsed);
  for (const update of [{ sourceText: 'synthetic leak' }, { includeSource: true }, { includeDiagnostics: true },
    { clientPort: 0 }, { documentVersion: 2 }, { observationId: target.observationId }, { expiresAt: new Date(0).toISOString() }]) {
    assert.equal(metadataAcknowledgement({ ...ack, ...update }, target), undefined);
  }
  campaign.writeEvidence('metadata-ack', parsed);
  assert.throws(() => campaign.writeEvidence('metadata-ack', {}), { code: 'EEXIST' });
  assert.deepEqual(JSON.parse(readFileSync(join(evidence, 'metadata-ack.json'), 'utf8')), parsed);
});

test('registration is observation-only with fresh storage', () => {
  const rootId = 'fbb9b10d-6fa3-47ba-b1d3-12aafc129720';
  const deferredRecovery = { status: 'observation_only', rootId, fresh: true, reconciliation: 'not_attempted_metadata_only', results: [] };
  const row = { alias: 'synthetic-workspace', rootId, deferredRecovery };
  assert.deepEqual(metadataRegistration(row), { alias: 'synthetic-workspace', rootId });
  assert.equal(metadataRegistration({ ...row, deferredRecovery: { ...deferredRecovery, fresh: false } }), undefined);
  assert.equal(metadataRegistration({ ...row, deferredRecovery: { ...deferredRecovery, results: ['reconciliation'] } }), undefined);
  assert.equal(metadataRegistration({ ...row, alias: 'another-workspace' }), undefined);
});

test('shutdown distinguishes authenticated exit, unexpected exit, fallback, absence and deadline', async () => {
  const pending = observed().termination();
  const exited: BackendExitObservation = { method: 'normal_exit', exitObserved: true, exitCode: 0, signal: null, at: new Date().toISOString() };
  for (const row of [
    { ready: true, ack: true, after: exited, method: 'normal_exit' },
    { ready: true, ack: true, after: { ...exited, exitCode: 7 }, method: 'unknown_termination' },
    { ready: true, ack: false, after: exited, method: 'unknown_termination' },
    { ready: true, ack: false, after: { ...exited, method: 'internal_fallback_kill' as const }, method: 'internal_fallback_kill' },
    { ready: false, ack: false, after: { ...exited, method: 'internal_fallback_kill' as const }, method: 'internal_fallback_kill' },
    { ready: false, ack: false, after: exited, method: 'already_absent' },
  ]) {
    let queried = false;
    const backend = observed({ isReady: () => row.ready, acknowledgeShutdown: async () => row.ack,
      termination: () => { const value = queried || !row.ready ? row.after : pending; queried = true; return value; } });
    const result = await observeBackendShutdown(backend, async () => {}, 250);
    assert.equal(result.method, row.method);
    assert.equal(result.shutdownAcknowledged, row.ack);
    assert.ok(result.stopCompleted);
  }
  const timedOut = await observeBackendShutdown(observed(), () => new Promise(() => {}), 20);
  assert.equal(timedOut.method, 'unknown_termination');
  assert.equal(timedOut.stopCompleted, false);
});
