import * as vscode from 'vscode';
import { randomBytes } from 'node:crypto';
import { RpcClient } from './rpcClient';
import { collectContext, readClosedResourceReadback } from './context';
import { makeWorkspaceContextWire } from './evidenceContract';
import { matchesExpectedEditor, parseServerContextRequest } from './contextRequest';
import { MAX_FRAME } from './protocol';

let client: RpcClient;
let status: vscode.StatusBarItem;
let output: vscode.OutputChannel;
const reviewContent = new Map<string, string>();
let reviewSequence = 0;
let metadataRefreshTimer: NodeJS.Timeout | undefined;
let metadataEpoch = 0;

class ReviewContentProvider implements vscode.TextDocumentContentProvider {
  provideTextDocumentContent(uri: vscode.Uri): string {
    const content = reviewContent.get(uri.toString());
    if (content === undefined) throw new Error('This AETHER review preview has expired.');
    return content;
  }
}

function clearReviewContent(): void { reviewContent.clear(); }

export function activate(context: vscode.ExtensionContext): void {
  client = new RpcClient({
    async handle(method, params) {
      if (method === 'coding.editor.context') {
        let request;
        try { request = parseServerContextRequest(params); }
        catch { throw new Error('Server context collection requires a scoped trusted-consent capability.'); }
        const sessionId = client.sessionId;
        const epoch = metadataEpoch;
        const editor = vscode.window.activeTextEditor;
        if (request.expectedEditor && (editor?.document.uri.toString() !== request.expectedEditor.uri ||
            editor.document.version !== request.expectedEditor.version)) throw new Error('The scoped editor is no longer active.');
        const collected = await collectContext(request.includeSource, request.includeDiagnostics);
        if (collected.status !== 'ready') return collected;
        if (!sessionId || sessionId !== client.sessionId || epoch !== metadataEpoch ||
            (request.expiresAt !== undefined && request.expiresAt <= Date.now()) ||
            (request.expectedEditor && !matchesExpectedEditor(request.expectedEditor, collected.evidence))) {
          throw new Error('The editor observation changed before context submission.');
        }
        const response = {
          consentToken: request.consentToken,
          evidence: makeWorkspaceContextWire(collected.evidence, sessionId, request.includeSource, request.includeDiagnostics),
        };
        if (Buffer.byteLength(JSON.stringify(response), 'utf8') > MAX_FRAME - 1024) {
          throw new Error('The requested context exceeds the companion disclosure budget.');
        }
        return response;
      }
      if (method === 'coding.editor.readback') {
        const expected = params as Record<string, unknown>;
        if (Object.keys(expected).length !== 6 ||
            typeof expected.editorUri !== 'string' || typeof expected.resourceId !== 'string' ||
            typeof expected.workspaceId !== 'string' ||
            (expected.documentVersion !== null && !Number.isSafeInteger(expected.documentVersion)) ||
            typeof expected.bufferSha256 !== 'string' || !/^[a-f0-9]{64}$/.test(expected.bufferSha256) ||
            typeof expected.diskSha256 !== 'string' || !/^[a-f0-9]{64}$/.test(expected.diskSha256)) {
          throw new Error('The editor readback request is malformed.');
        }
        const readback = await readClosedResourceReadback(expected.editorUri);
        if (readback.diskSha256 !== expected.diskSha256 || readback.diskSha256 !== expected.bufferSha256) {
          throw new Error('The approved disk or clean-buffer hash changed; prepare a fresh proposal.');
        }
        return { status: 'closed', ...readback };
      }
      if (method === 'coding.editor.preview') {
        const before = params.before;
        const after = params.after;
        const title = params.title;
        if (typeof before !== 'string' || typeof after !== 'string' || typeof title !== 'string' ||
            before.length > 48_000 || after.length > 48_000 || title.length > 120) throw new Error('The native diff request is malformed or too large.');
        const id = `${Date.now().toString(36)}-${randomBytes(8).toString('hex')}-${++reviewSequence}`;
        const left = vscode.Uri.parse(`aether-review:/before/${id}`);
        const right = vscode.Uri.parse(`aether-review:/after/${id}`);
        reviewContent.set(left.toString(), before);
        reviewContent.set(right.toString(), after);
        while (reviewContent.size > 16) reviewContent.delete(reviewContent.keys().next().value as string);
        await vscode.commands.executeCommand('vscode.diff', left, right, `AETHER review — ${title.slice(0, 120)}`, { preview: true });
        return { shown: true, applied: false, readOnly: true };
      }
      if (method === 'coding.editor.apply') throw new Error('Approved editor mutation is unavailable: Phase 4 effectful capabilities are default-off pending native race acceptance.');
      if (method === 'coding.test.run') throw new Error('Project test execution is unavailable: strong isolation is not implemented.');
      if (method === 'coding.editor.open') throw new Error('This editor operation is not enabled in this extension build.');
      throw new Error('Unknown AETHER RPC method.');
    },
  }, () => {
    clearReviewContent();
    if (status) { status.text = '$(plug) AETHER disconnected'; status.command = 'aether.connect'; }
    if (output) output.appendLine('AETHER session invalidated; evidence and preview cache cleared.');
  });
  output = vscode.window.createOutputChannel('AETHER Private Companion');
  context.subscriptions.push(vscode.workspace.registerTextDocumentContentProvider('aether-review', new ReviewContentProvider()));
  status = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 20);
  status.command = 'aether.connect';
  status.text = '$(plug) AETHER disconnected';
  status.tooltip = 'Pair with the local AETHER desktop process';
  status.show();

  context.subscriptions.push(
    output, status,
    vscode.commands.registerCommand('aether.connect', connect),
    vscode.commands.registerCommand('aether.disconnect', disconnect),
    vscode.commands.registerCommand('aether.inspectContext', inspectContext),
    vscode.workspace.onDidChangeWorkspaceFolders(() => { void disconnect(); }),
    vscode.window.onDidChangeActiveTextEditor(() => scheduleMetadataInvalidation(false)),
    vscode.window.onDidChangeTextEditorSelection(() => scheduleMetadataInvalidation(true)),
    vscode.workspace.onDidChangeTextDocument((event) => {
      if (event.contentChanges.length && vscode.workspace.getWorkspaceFolder(event.document.uri)) {
        scheduleMetadataInvalidation(true);
      }
    }),
    vscode.workspace.onDidSaveTextDocument((document) => {
      if (vscode.workspace.getWorkspaceFolder(document.uri)) scheduleMetadataInvalidation(true);
    }),
    vscode.workspace.onDidCloseTextDocument(() => scheduleMetadataInvalidation(false)),
    vscode.languages.onDidChangeDiagnostics((event) => {
      const active = vscode.window.activeTextEditor?.document.uri.toString();
      if (active && event.uris.some(uri => uri.toString() === active)) scheduleMetadataInvalidation(true);
    }),
  );
}

async function connect(): Promise<void> {
  if (client.connected) { void vscode.window.showInformationMessage('AETHER is already connected.'); return; }
  if (!vscode.workspace.isTrusted) { void vscode.window.showErrorMessage('AETHER requires a trusted VS Code workspace.'); return; }
  const code = await vscode.window.showInputBox({
    title: 'Pair this VS Code window with AETHER',
    prompt: 'Enter the short-lived pairing code displayed by the trusted AETHER desktop. This code is never saved.',
    password: true, ignoreFocusOut: true, validateInput: v => /^[a-f0-9]{32}$/.test(v) ? null : 'Enter the 32-character code shown in AETHER.',
  });
  if (!code) return;
  const confirm = await vscode.window.showWarningMessage(
    'Pair this extension instance with the local AETHER process? Pairing authorizes evidence exchange only; it does not approve edits or test execution.',
    { modal: true }, 'Pair',
  );
  if (confirm !== 'Pair') return;
  try {
    await client.connect(code);
    status.text = '$(plug) AETHER connected';
    status.command = 'aether.inspectContext';
    output.appendLine('Connected to the fixed loopback AETHER endpoint. Session credentials remain in memory.');
    void publishMetadataObservation();
    void vscode.window.showInformationMessage('AETHER extension paired. Evidence and mutation remain separately gated.');
  } catch (e) {
    await client.disconnect();
    status.text = '$(plug) AETHER disconnected';
    void vscode.window.showErrorMessage(e instanceof Error ? e.message : 'AETHER pairing failed.');
  }
}

async function disconnect(): Promise<void> {
  if (client) await client.disconnect();
  clearReviewContent();
  if (status) {
    status.text = '$(plug) AETHER disconnected';
    status.command = 'aether.connect';
  }
  if (output) output.appendLine('Disconnected; the session credential was cleared from memory.');
}

function scheduleMetadataInvalidation(invalidateNow: boolean): void {
  metadataEpoch += 1;
  if (metadataRefreshTimer) clearTimeout(metadataRefreshTimer);
  if (invalidateNow && client.connected) {
    void client.request('coding.editor.unavailable', { status: 'unavailable', reason: 'observation_changed' }, 5_000)
      .catch(() => { void disconnect(); });
  }
  metadataRefreshTimer = setTimeout(() => {
    metadataRefreshTimer = undefined;
    void publishMetadataObservation();
  }, 250);
  metadataRefreshTimer.unref?.();
}

async function publishMetadataObservation(): Promise<boolean> {
  const sessionId = client?.sessionId;
  if (!sessionId) return false;
  const epoch = ++metadataEpoch;
  try {
    const collected = await collectContext(false, false);
    if (sessionId !== client.sessionId || epoch !== metadataEpoch) return false;
    if (collected.status === 'unavailable') {
      await client.request('coding.editor.unavailable', collected, 5_000);
      return false;
    }
    const evidence = makeWorkspaceContextWire(collected.evidence, sessionId, false, false);
    // This notification contains editor/workspace metadata and hashes only.
    // It is an invalidation signal, never an implicit source collection.
    await client.request('coding.editor.notify', { event: 'workspace_context', evidence }, 5_000);
    return true;
  } catch {
    // A failed metadata refresh must not retain old authority indefinitely.
    if (sessionId === client.sessionId && epoch === metadataEpoch) {
      try {
        await client.request('coding.editor.unavailable', {
          status: 'unavailable', reason: 'unsupported_document',
        }, 5_000);
      } catch { /* disconnect cleanup evicts server-side context */ }
    }
    return false;
  }
}

async function inspectContext(): Promise<void> {
  if (!client.connected) { void vscode.window.showWarningMessage('Connect the AETHER companion first.'); return; }
  if (!vscode.workspace.isTrusted) { void vscode.window.showErrorMessage('The current workspace is not trusted.'); return; }
  const choice = await vscode.window.showQuickPick([
    { label: 'Refresh editor metadata', description: 'No source text or diagnostics' },
    { label: 'Revoke coding context', description: 'Discard consent and invalidate pending proposals' },
  ], { title: 'AETHER workspace context' });
  if (!choice) return;
  try {
    if (choice.label === 'Revoke coding context') {
      metadataEpoch += 1;
      if (metadataRefreshTimer) clearTimeout(metadataRefreshTimer);
      metadataRefreshTimer = undefined;
      clearReviewContent();
      await client.request('coding.editor.unavailable', { status: 'unavailable', reason: 'consent_revoked' }, 5_000);
      void vscode.window.showInformationMessage('AETHER coding context revoked. Refresh metadata before granting new consent.');
      return;
    }
    if (await publishMetadataObservation()) {
      void vscode.window.showInformationMessage('Editor metadata refreshed. In AETHER, choose whether to authorize source text or diagnostics.');
    } else {
      void vscode.window.showInformationMessage('No current editor metadata was sent to AETHER.');
    }
  } catch (e) {
    void vscode.window.showErrorMessage(e instanceof Error ? e.message : 'Context inspection failed.');
  }
}

export function deactivate(): void { clearReviewContent(); void client?.disconnect(); }
