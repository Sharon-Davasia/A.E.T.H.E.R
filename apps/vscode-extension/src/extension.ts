import * as vscode from 'vscode';
import { randomBytes } from 'node:crypto';
import { RpcClient } from './rpcClient';
import { collectContext } from './context';
import { makeWorkspaceContextWire } from './evidenceContract';

let client: RpcClient;
let status: vscode.StatusBarItem;
let output: vscode.OutputChannel;
const reviewContent = new Map<string, string>();
let reviewSequence = 0;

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
        if (typeof params.consentToken !== 'string' || !/^[A-Za-z0-9_-]{32,128}$/.test(params.consentToken) ||
            typeof params.observationId !== 'string' || !/^[a-f0-9]{32}$/.test(params.observationId) ||
            !Number.isSafeInteger(params.observationRevision) || (params.observationRevision as number) < 1 ||
            typeof params.observationDigest !== 'string' || !/^[a-f0-9]{64}$/.test(params.observationDigest) ||
            typeof params.includeSource !== 'boolean' || typeof params.includeDiagnostics !== 'boolean') {
          throw new Error('Server context collection requires a scoped trusted-consent capability.');
        }
        const collected = await collectContext(params.includeSource, params.includeDiagnostics);
        if (collected.status !== 'ready') return collected;
        const sessionId = client.sessionId;
        if (!sessionId) throw new Error('The companion session expired before context submission.');
        return {
          consentToken: params.consentToken,
          evidence: makeWorkspaceContextWire(collected.evidence, sessionId, params.includeSource, params.includeDiagnostics),
        };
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
      if (method === 'coding.editor.open' || method === 'coding.editor.readback') throw new Error('This editor operation is not enabled in this extension build.');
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

async function inspectContext(): Promise<void> {
  if (!client.connected) { void vscode.window.showWarningMessage('Connect the AETHER companion first.'); return; }
  if (!vscode.workspace.isTrusted) { void vscode.window.showErrorMessage('The current workspace is not trusted.'); return; }
  const choice = await vscode.window.showQuickPick([
    { label: 'Metadata only', description: 'No source text or diagnostics' },
    { label: 'Diagnostics only', description: 'Bounded diagnostics; no source text' },
    { label: 'Source and diagnostics', description: 'Up to 48 KiB source and bounded diagnostics' },
  ], { title: 'Choose what AETHER may inspect', placeHolder: 'Nothing is collected until you choose an option' });
  if (!choice) return;
  const includeDiagnostics = choice.label !== 'Metadata only';
  const includeSource = choice.label === 'Source and diagnostics';
  if (includeSource) {
    const consent = await vscode.window.showWarningMessage(
      'Send bounded active-document text and the current selection to the local AETHER process? Protected paths are refused. Nothing is sent to a cloud service.',
      { modal: true }, 'Send active document',
    );
    if (consent !== 'Send active document') return;
  }
  try {
    const collected = await collectContext(includeSource, includeDiagnostics);
    if (collected.status === 'unavailable') {
      await client.request('coding.editor.unavailable', collected, 5_000);
      void vscode.window.showInformationMessage(`AETHER context unavailable: ${collected.reason.replaceAll('_', ' ')}.`);
      return;
    }
    const sessionId = client.sessionId;
    if (!sessionId) throw new Error('The companion session expired before context submission.');
    const evidence = makeWorkspaceContextWire(collected.evidence, sessionId, includeSource, includeDiagnostics);
    await client.request('coding.editor.notify', { event: 'workspace_context', evidence }, 20_000);
    output.appendLine(`Context observation sent; source=${includeSource ? 'explicitly included' : 'omitted'}.`);
    void vscode.window.showInformationMessage('AETHER received the requested context observation. Source text was not included unless explicitly selected.');
  } catch (e) {
    void vscode.window.showErrorMessage(e instanceof Error ? e.message : 'Context inspection failed.');
  }
}

export function deactivate(): void { clearReviewContent(); void client?.disconnect(); }
