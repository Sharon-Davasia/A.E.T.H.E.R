export type WorkspaceContextWire = {
  session_id: string;
  user_invoked: true;
  source_consent: boolean;
  include_diagnostics: boolean;
  workspace_folders: string[];
  active_editor_uri: string;
  document_version: number;
  dirty: boolean;
  line_ending: 'lf' | 'crlf';
  encoding: 'utf-8' | 'utf-8-bom';
  buffer_sha256: string;
  disk_sha256: string;
  source_truncated: boolean;
  selection_truncated: boolean;
  selection: { start_line: number; start_character: number; end_line: number; end_character: number; selected_text_sha256: string } | null;
  diagnostics: Array<{ severity: 'error' | 'warning' | 'information' | 'hint'; message: string; source: string; line: number; code?: string }>;
  observed_at: string;
  source_text?: string;
  selected_text?: string;
};

const required = [
  'session_id', 'user_invoked', 'source_consent', 'include_diagnostics', 'workspace_folders', 'active_editor_uri',
  'document_version', 'dirty', 'line_ending', 'encoding', 'buffer_sha256', 'disk_sha256',
  'source_truncated', 'selection_truncated', 'selection', 'diagnostics', 'observed_at',
] as const;
const optional = ['source_text', 'selected_text'] as const;

/** Construct the exact extension-to-backend schema. workspace_id is deliberately absent. */
export function makeWorkspaceContextWire(
  observation: Omit<WorkspaceContextWire, 'session_id' | 'user_invoked' | 'source_consent' | 'include_diagnostics'>,
  sessionId: string,
  sourceConsent: boolean,
  includeDiagnostics: boolean,
): WorkspaceContextWire {
  const wire = { ...observation, session_id: sessionId, user_invoked: true as const, source_consent: sourceConsent, include_diagnostics: includeDiagnostics };
  const record = wire as unknown as Record<string, unknown>;
  const keys = Object.keys(record).sort();
  const allowed = [...required, ...optional].sort();
  if (keys.some((key) => !allowed.includes(key as typeof allowed[number])) ||
      required.some((key) => !Object.hasOwn(record, key)) ||
      Object.hasOwn(record, 'workspace_id') ||
      !/^[0-9a-f]{32}$/.test(sessionId) ||
      (sourceConsent && typeof record.source_text !== 'string') ||
      (!sourceConsent && (Object.hasOwn(record, 'source_text') || Object.hasOwn(record, 'selected_text'))) ||
      (!includeDiagnostics && wire.diagnostics.length > 0)) {
    throw new TypeError('workspace_context_schema_invalid');
  }
  return wire;
}
