import { createHash } from 'node:crypto';
import { open, realpath, stat } from 'node:fs/promises';
import path from 'node:path';
import * as vscode from 'vscode';
import { safeWorkspacePath } from './protocol';
import type { WorkspaceContextWire } from './evidenceContract';

const MAX_SOURCE_BYTES = 48 * 1024;
const MAX_SELECTION_BYTES = 8 * 1024;
const MAX_DIAGNOSTICS = 32;
const MAX_DIAGNOSTIC_BYTES = 8 * 1024;
const MAX_DISK_BYTES = 4 * 1024 * 1024;

type Severity = 'error' | 'warning' | 'information' | 'hint';
export type ContextEvidenceObservation = Omit<WorkspaceContextWire, 'session_id' | 'user_invoked' | 'source_consent' | 'include_diagnostics'>;
export type ContextUnavailable = { status: 'unavailable'; reason: 'no_active_editor' | 'unsupported_document' | 'unsafe_path' | 'observation_changed' };
export type ContextCollection = { status: 'ready'; evidence: ContextEvidenceObservation } | ContextUnavailable;
export type ClosedResourceReadback = {
  workspaceFolders: string[];
  resourceUri: string;
  documentOpen: false;
  diskSha256: string;
  observedAt: string;
};

export async function readClosedResourceReadback(resourceUri: string): Promise<ClosedResourceReadback> {
  if (!vscode.workspace.isTrusted || resourceUri.length > 1_000) throw new Error('Workspace Trust or resource identity is unavailable.');
  const folders = [...(vscode.workspace.workspaceFolders ?? [])];
  if (folders.length === 0 || folders.length > 16) throw new Error('No supported workspace folder is open.');
  const folderUris = folders.map(folder => folder.uri.toString());
  const target = vscode.Uri.parse(resourceUri);
  if (target.scheme !== 'file' || !target.fsPath) throw new Error('The approved resource is not a local file.');
  if (vscode.workspace.textDocuments.some(document => document.uri.toString() === target.toString())) {
    throw new Error('Close the approved document before fixture execution; open buffers cannot be atomically compared with disk.');
  }
  const root = vscode.workspace.getWorkspaceFolder(target);
  if (!root || !folders.some(folder => folder.uri.toString() === root.uri.toString())) throw new Error('The approved resource left its workspace.');
  const relative = vscode.workspace.asRelativePath(target, false).replaceAll('\\', '/');
  if (!safeWorkspacePath(relative)) throw new Error('The approved resource path is unsafe.');
  const [filePath, rootPath] = await Promise.all([realpath(target.fsPath), realpath(root.uri.fsPath)]);
  const fromRoot = path.relative(rootPath, filePath);
  if (!fromRoot || fromRoot === '..' || fromRoot.startsWith(`..${path.sep}`) || path.isAbsolute(fromRoot) ||
      !safeWorkspacePath(fromRoot.replaceAll('\\', '/'))) throw new Error('The approved resource escaped its workspace.');
  const disk = await readBoundedDisk(filePath);
  const digest = sha256(disk.bytes);
  const [finalFilePath, finalRootPath, finalStat] = await Promise.all([
    realpath(target.fsPath), realpath(root.uri.fsPath), stat(filePath),
  ]);
  if (finalFilePath !== filePath || finalRootPath !== rootPath ||
      !sameStat(disk.identity, identity(finalStat)) ||
      (vscode.workspace.workspaceFolders ?? []).map(folder => folder.uri.toString()).join('\n') !== folderUris.join('\n') ||
      vscode.workspace.textDocuments.some(document => document.uri.toString() === target.toString())) {
    throw new Error('The resource or workspace changed during closed-document verification.');
  }
  return { workspaceFolders: folderUris, resourceUri: target.toString(), documentOpen: false, diskSha256: digest, observedAt: new Date().toISOString() };
}

export async function collectContext(includeSource: boolean, includeDiagnostics = false): Promise<ContextCollection> {
  if (!vscode.workspace.isTrusted) throw new Error('Workspace Trust is required before AETHER can inspect project context.');
  const folders = [...(vscode.workspace.workspaceFolders ?? [])];
  if (folders.length === 0 || folders.length > 16) throw new Error('No supported workspace folder is open, or the multi-root count exceeds 16.');
  const folderUris = folders.map(f => f.uri.toString());
  for (const folder of folders) {
    if (folder.uri.scheme !== 'file' || !folder.uri.fsPath) throw new Error('Remote or virtual workspaces are not supported.');
  }

  const editor = vscode.window.activeTextEditor;
  if (!editor) return { status: 'unavailable', reason: 'no_active_editor' };
  const doc = editor.document;
  if (doc.isClosed || doc.uri.scheme !== 'file' || doc.isUntitled) return { status: 'unavailable', reason: 'unsupported_document' };
  const root = vscode.workspace.getWorkspaceFolder(doc.uri);
  if (!root || !folders.some(f => f.uri.toString() === root.uri.toString())) return { status: 'unavailable', reason: 'unsafe_path' };
  const lexicalRelative = vscode.workspace.asRelativePath(doc.uri, false).replaceAll('\\', '/');
  if (!safeWorkspacePath(lexicalRelative)) return { status: 'unavailable', reason: 'unsafe_path' };

  const snapshot = {
    uri: doc.uri.toString(), version: doc.version, dirty: doc.isDirty,
    eol: doc.eol, selection: copySelection(editor.selection), text: doc.getText(),
  };
  const [filePath, rootPath] = await Promise.all([realpath(doc.uri.fsPath), realpath(root.uri.fsPath)]).catch(() => { throw new Error('The active editor path cannot be resolved safely.'); });
  const fromRoot = path.relative(rootPath, filePath);
  if (!fromRoot || fromRoot === '..' || fromRoot.startsWith(`..${path.sep}`) || path.isAbsolute(fromRoot) || !safeWorkspacePath(fromRoot.replaceAll('\\', '/'))) {
    return { status: 'unavailable', reason: 'unsafe_path' };
  }

  const disk = await readBoundedDisk(filePath);
  const encoding = detectEncoding(disk.bytes);
  const decoded = decodeDisk(disk.bytes, encoding);
  if (decoded.includes('\0')) return { status: 'unavailable', reason: 'unsupported_document' };
  const bufferHash = sha256(Buffer.from(snapshot.text, 'utf8'));
  const normalizedDisk = decoded.replaceAll('\r\n', '\n').replaceAll('\r', '\n');
  const normalizedBuffer = snapshot.text.replaceAll('\r\n', '\n').replaceAll('\r', '\n');
  if (!snapshot.dirty && normalizedDisk !== normalizedBuffer) throw new Error('The editor and disk observations disagree; retry after the file is stable.');

  const source = includeSource ? bounded(snapshot.text, MAX_SOURCE_BYTES) : undefined;
  const selectedRaw = editor.selection.isEmpty ? undefined : doc.getText(editor.selection);
  const selectionText = includeSource && selectedRaw !== undefined ? bounded(selectedRaw, MAX_SELECTION_BYTES) : undefined;
  const candidates = includeDiagnostics ? vscode.languages.getDiagnostics(doc.uri).slice(0, MAX_DIAGNOSTICS).map(d => ({
    severity: severity(d.severity), message: d.message.slice(0, 2_000), source: (d.source ?? '').slice(0, 64),
    line: d.range.start.line, code: typeof d.code === 'string' || typeof d.code === 'number' ? String(d.code).slice(0, 64) : undefined,
  })) : [];
  const diagnostics: WorkspaceContextWire['diagnostics'] = [];
  let diagnosticBytes = 2; // Array brackets.
  for (const entry of candidates) {
    diagnosticBytes += Buffer.byteLength(JSON.stringify({ ...entry, code: entry.code ?? null }), 'utf8') + 1;
    if (diagnosticBytes > MAX_DIAGNOSTIC_BYTES) break;
    diagnostics.push(entry);
  }

  // Revalidate all state after asynchronous path resolution and bounded disk
  // reading. A changed editor, selection, root set, or disk identity invalidates
  // this observation rather than mixing data from two moments.
  if (vscode.window.activeTextEditor !== editor || doc.isClosed || doc.uri.toString() !== snapshot.uri ||
      doc.version !== snapshot.version || doc.isDirty !== snapshot.dirty || doc.getText() !== snapshot.text ||
      !sameSelection(editor.selection, snapshot.selection) ||
      (vscode.workspace.workspaceFolders ?? []).map(f => f.uri.toString()).join('\n') !== folderUris.join('\n')) {
    throw new Error('The editor or workspace changed during inspection; no evidence was sent.');
  }
  const secondDisk = await readBoundedDisk(filePath);
  const [finalFilePath, finalRootPath, pathStat] = await Promise.all([realpath(doc.uri.fsPath), realpath(root.uri.fsPath), stat(filePath)]);
  if (finalFilePath !== filePath || finalRootPath !== rootPath || !sameStat(disk.identity, secondDisk.identity) ||
      !sameStat(secondDisk.identity, identity(pathStat)) || !secondDisk.bytes.equals(disk.bytes)) {
    throw new Error('The disk file or canonical path changed during inspection; no evidence was sent.');
  }
  if (vscode.window.activeTextEditor !== editor || doc.isClosed || doc.version !== snapshot.version ||
      doc.isDirty !== snapshot.dirty || doc.getText() !== snapshot.text || !sameSelection(editor.selection, snapshot.selection) ||
      (vscode.workspace.workspaceFolders ?? []).map(f => f.uri.toString()).join('\n') !== folderUris.join('\n')) {
    throw new Error('The editor or workspace changed during disk verification; no evidence was sent.');
  }

  return { status: 'ready', evidence: {
    workspace_folders: folderUris,
    active_editor_uri: doc.uri.toString(),
    document_version: snapshot.version,
    dirty: snapshot.dirty,
    line_ending: snapshot.eol === vscode.EndOfLine.CRLF ? 'crlf' : 'lf',
    encoding,
    buffer_sha256: bufferHash,
    disk_sha256: sha256(disk.bytes),
    ...(source ? { source_text: source.text } : {}),
    source_truncated: source?.truncated ?? false,
    ...(selectionText ? { selected_text: selectionText.text } : {}),
    selection_truncated: selectionText?.truncated ?? false,
    selection: selectedRaw === undefined ? null : {
      start_line: snapshot.selection.startLine,
      start_character: snapshot.selection.startCharacter,
      end_line: snapshot.selection.endLine,
      end_character: snapshot.selection.endCharacter,
      selected_text_sha256: sha256(Buffer.from(selectedRaw, 'utf8')),
    },
    diagnostics,
    observed_at: new Date().toISOString(),
  } };
}

async function readBoundedDisk(filePath: string): Promise<{ bytes: Buffer; identity: { dev: number; ino: number; size: number; mtimeMs: number } }> {
  const handle = await open(filePath, 'r');
  try {
    const before = await handle.stat();
    if (!before.isFile() || before.size > MAX_DISK_BYTES) throw new Error('The file is too large for bounded context inspection.');
    const data = Buffer.alloc(before.size);
    let offset = 0;
    while (offset < data.length) {
      const { bytesRead } = await handle.read(data, offset, Math.min(64 * 1024, data.length - offset), offset);
      if (bytesRead <= 0) throw new Error('The disk file changed during bounded reading.');
      offset += bytesRead;
    }
    const after = await handle.stat();
    if (!sameStat(identity(before), identity(after))) throw new Error('The disk file changed during bounded reading.');
    return { bytes: data, identity: identity(after) };
  } finally { await handle.close(); }
}
function identity(s: { dev: number | bigint; ino: number | bigint; size: number; mtimeMs: number }) {
  return { dev: Number(s.dev), ino: Number(s.ino), size: s.size, mtimeMs: s.mtimeMs };
}
function sameStat(a: ReturnType<typeof identity>, b: ReturnType<typeof identity>): boolean {
  return a.dev === b.dev && a.ino === b.ino && a.size === b.size && a.mtimeMs === b.mtimeMs;
}
function detectEncoding(bytes: Buffer): 'utf-8' | 'utf-8-bom' {
  if (bytes.subarray(0, 3).equals(Buffer.from([0xef, 0xbb, 0xbf]))) {
    decodeDisk(bytes, 'utf-8-bom');
    return 'utf-8-bom';
  }
  try { new TextDecoder('utf-8', { fatal: true }).decode(bytes); return 'utf-8'; }
  catch { throw new Error('The file encoding is not reliably supported; no source was disclosed.'); }
}
function decodeDisk(bytes: Buffer, encoding: 'utf-8' | 'utf-8-bom'): string {
  const content = encoding === 'utf-8-bom' ? bytes.subarray(3) : bytes;
  try { return new TextDecoder('utf-8', { fatal: true }).decode(content); }
  catch { throw new Error('The file encoding is not reliably supported; no source was disclosed.'); }
}
function copySelection(s: vscode.Selection) { return { startLine: s.start.line, startCharacter: s.start.character, endLine: s.end.line, endCharacter: s.end.character }; }
function sameSelection(s: vscode.Selection, other: ReturnType<typeof copySelection>): boolean { return s.start.line === other.startLine && s.start.character === other.startCharacter && s.end.line === other.endLine && s.end.character === other.endCharacter; }
function sha256(bytes: Buffer): string { return createHash('sha256').update(bytes).digest('hex'); }
function bounded(text: string, maxBytes: number): { text: string; truncated: boolean } {
  const bytes = Buffer.from(text, 'utf8');
  if (bytes.byteLength <= maxBytes) return { text, truncated: false };
  const marker = '\n[ AETHER CONTEXT TRUNCATED ]\n';
  let prefix = bytes.subarray(0, maxBytes - Buffer.byteLength(marker)).toString('utf8');
  while (Buffer.byteLength(prefix) > maxBytes - Buffer.byteLength(marker)) prefix = prefix.slice(0, -1);
  return { text: `${prefix}${marker}`, truncated: true };
}
function severity(value: vscode.DiagnosticSeverity): Severity {
  switch (value) { case vscode.DiagnosticSeverity.Error: return 'error'; case vscode.DiagnosticSeverity.Warning: return 'warning'; case vscode.DiagnosticSeverity.Information: return 'information'; default: return 'hint'; }
}
