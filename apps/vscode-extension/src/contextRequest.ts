export interface ServerContextRequest {
  consentToken: string;
  observationId: string;
  observationRevision: number;
  observationDigest: string;
  includeSource: boolean;
  includeDiagnostics: boolean;
  expiresAt?: number;
  expectedEditor?: {
    uri: string;
    version: number;
    bufferSha256: string;
    diskSha256: string;
    selectionSha256: string | null;
  };
}

const SHA256 = /^[a-f0-9]{64}$/;

/** Validate the narrowly scoped backend-originated editor collection request. */
export function parseServerContextRequest(value: unknown): ServerContextRequest {
  if (!value || typeof value !== 'object' || Array.isArray(value)) {
    throw new Error('trusted_context_request_invalid');
  }
  const params = value as Record<string, unknown>;
  const sensitive = params.includeSource === true || params.includeDiagnostics === true;
  if (Object.keys(params).length !== (sensitive ? 8 : 6) ||
      typeof params.consentToken !== 'string' || !/^[a-f0-9]{32}$/.test(params.consentToken) ||
      typeof params.observationId !== 'string' || !/^[a-f0-9]{32}$/.test(params.observationId) ||
      !Number.isSafeInteger(params.observationRevision) || (params.observationRevision as number) < 1 ||
      typeof params.observationDigest !== 'string' || !SHA256.test(params.observationDigest) ||
      typeof params.includeSource !== 'boolean' || typeof params.includeDiagnostics !== 'boolean') {
    throw new Error('trusted_context_request_invalid');
  }
  const editor = params.expectedEditor as Record<string, unknown> | null | undefined;
  const expiresAt = typeof params.expiresAt === 'string' ? Date.parse(params.expiresAt) : NaN;
  if (sensitive && (
    !Number.isFinite(expiresAt) || expiresAt <= Date.now() ||
    !editor || typeof editor !== 'object' || Object.keys(editor).length !== 5 ||
    typeof editor.uri !== 'string' || !editor.uri.startsWith('file:') || editor.uri.length > 1_000 ||
    typeof editor.version !== 'number' || !Number.isSafeInteger(editor.version) || editor.version < 0 ||
    typeof editor.bufferSha256 !== 'string' || !SHA256.test(editor.bufferSha256) ||
    typeof editor.diskSha256 !== 'string' || !SHA256.test(editor.diskSha256) ||
    (editor.selectionSha256 !== null && (typeof editor.selectionSha256 !== 'string' || !SHA256.test(editor.selectionSha256)))
  )) throw new Error('trusted_context_request_invalid');
  return {
    consentToken: params.consentToken as string,
    observationId: params.observationId as string,
    observationRevision: params.observationRevision as number,
    observationDigest: params.observationDigest as string,
    includeSource: params.includeSource as boolean,
    includeDiagnostics: params.includeDiagnostics as boolean,
    ...(sensitive ? { expectedEditor: editor as ServerContextRequest['expectedEditor'], expiresAt } : {}),
  };
}

export function matchesExpectedEditor(
  expected: NonNullable<ServerContextRequest['expectedEditor']>,
  observed: {
    active_editor_uri: string;
    document_version: number;
    buffer_sha256: string;
    disk_sha256: string;
    selection: { selected_text_sha256: string } | null;
  },
): boolean {
  return expected.uri === observed.active_editor_uri && expected.version === observed.document_version &&
    expected.bufferSha256 === observed.buffer_sha256 && expected.diskSha256 === observed.disk_sha256 &&
    expected.selectionSha256 === (observed.selection?.selected_text_sha256 ?? null);
}
