import { createHash } from 'node:crypto';
import { readFile, realpath } from 'node:fs/promises';
import path from 'node:path';
import * as vscode from 'vscode';
import { safeWorkspacePath } from './protocol';

const MAX_SOURCE_BYTES = 48 * 1024;
const MAX_SELECTION_BYTES = 8 * 1024;
const MAX_DIAGNOSTICS = 64;

export async function collectContext(includeSource: boolean): Promise<Record<string, unknown>> {
  if (!vscode.workspace.isTrusted) throw new Error('Workspace Trust is required before AETHER can inspect project context.');
  const folders = vscode.workspace.workspaceFolders ?? [];
  if (folders.length === 0 || folders.length > 16) throw new Error('No supported workspace folder is open, or the multi-root count exceeds 16.');
  for (const folder of folders) {
    if (folder.uri.scheme !== 'file' || !folder.uri.fsPath) throw new Error('Remote or virtual workspaces are not supported.');
  }

  const editor = vscode.window.activeTextEditor;
  if (!editor) return {
    workspace_folders: folders.map(f => f.uri.toString()), active_editor_uri: null,
    observed_at: new Date().toISOString(), unavailable_reason: 'no_active_editor',
  };
  const doc = editor.document;
  if (doc.isClosed || doc.uri.scheme !== 'file' || doc.isUntitled) throw new Error('Untitled, virtual, remote, or closed documents cannot be inspected.');
  const root = vscode.workspace.getWorkspaceFolder(doc.uri);
  if (!root || !folders.some(f => f.uri.toString() === root.uri.toString())) throw new Error('The active editor is outside every open workspace root.');
  const relative = vscode.workspace.asRelativePath(doc.uri, false);
  if (!safeWorkspacePath(relative)) throw new Error('Protected or secret-bearing paths cannot be inspected.');
  // Resolve links/junctions before reading any content; only the canonical
  // editor file below its canonical owning root is eligible for collection.
  let canonicalFile: string;
  let canonicalRoot: string;
  try {
    [canonicalFile, canonicalRoot] = await Promise.all([realpath(doc.uri.fsPath), realpath(root.uri.fsPath)]);
  } catch { throw new Error('The active editor path cannot be resolved safely.'); }
  const fromRoot = path.relative(canonicalRoot, canonicalFile);
  if (!fromRoot || fromRoot === '..' || fromRoot.startsWith(`..${path.sep}`) || path.isAbsolute(fromRoot)) {
    throw new Error('The active editor resolves outside its workspace root.');
  }

  const content = doc.getText();
  const buffer = Buffer.from(content, 'utf8');
  const bufferHash = sha256(buffer);
  let diskHash: string | null = null;
  try {
    const disk = await readFile(canonicalFile);
    diskHash = sha256(disk);
  } catch { /* unsaved/new document: disk evidence remains unavailable */ }
  const source = includeSource ? bounded(content, MAX_SOURCE_BYTES) : undefined;
  const selectionText = includeSource && !editor.selection.isEmpty
    ? bounded(doc.getText(editor.selection), MAX_SELECTION_BYTES) : undefined;
  const diagnostics = vscode.languages.getDiagnostics(doc.uri).slice(0, MAX_DIAGNOSTICS).map(d => ({
    severity: severity(d.severity),
    message: d.message.slice(0, 2_000),
    source: (d.source ?? '').slice(0, 64),
    line: d.range.start.line,
    code: typeof d.code === 'string' || typeof d.code === 'number' ? String(d.code).slice(0, 64) : undefined,
  }));
  const encoding = supportedEncoding(String((doc as vscode.TextDocument & { encoding?: string }).encoding ?? 'utf8'));
  return {
    workspace_folders: folders.map(f => f.uri.toString()),
    active_editor_uri: doc.uri.toString(),
    document_version: doc.version,
    dirty: doc.isDirty,
    line_ending: doc.eol === vscode.EndOfLine.CRLF ? 'crlf' : 'lf',
    encoding,
    buffer_sha256: bufferHash,
    disk_sha256: diskHash,
    source_text: source?.text,
    source_truncated: source?.truncated ?? false,
    selected_text: selectionText?.text,
    selection_truncated: selectionText?.truncated ?? false,
    selection: editor.selection.isEmpty ? null : {
      startLine: editor.selection.start.line,
      startCharacter: editor.selection.start.character,
      endLine: editor.selection.end.line,
      endCharacter: editor.selection.end.character,
      selected_text_sha256: sha256(Buffer.from(doc.getText(editor.selection), 'utf8')),
    },
    diagnostics,
    observed_at: new Date().toISOString(),
  };
}

function supportedEncoding(value: string): string {
  const normalized = value.toLowerCase().replaceAll('-', '').replaceAll('_', '');
  if (normalized === 'utf8') return 'utf-8';
  // VS Code exposes document encoding as extension-contributed state in some
  // versions. Unknown encodings are explicitly reported unsupported.
  if (normalized === 'utf8bom') return 'utf-8-bom';
  throw new Error(`Document encoding ${value.slice(0, 24)} is not supported for AETHER evidence.`);
}
function sha256(bytes: Buffer): string { return createHash('sha256').update(bytes).digest('hex'); }
function bounded(text: string, maxBytes: number): { text: string; truncated: boolean } {
  const bytes = Buffer.from(text, 'utf8');
  if (bytes.byteLength <= maxBytes) return { text, truncated: false };
  const marker = '\n[ AETHER CONTEXT TRUNCATED ]\n';
  const prefix = bytes.subarray(0, maxBytes - Buffer.byteLength(marker)).toString('utf8');
  return { text: `${prefix}${marker}`, truncated: true };
}
function severity(value: vscode.DiagnosticSeverity): 'error' | 'warning' | 'information' | 'hint' {
  switch (value) {
    case vscode.DiagnosticSeverity.Error: return 'error';
    case vscode.DiagnosticSeverity.Warning: return 'warning';
    case vscode.DiagnosticSeverity.Information: return 'information';
    default: return 'hint';
  }
}
