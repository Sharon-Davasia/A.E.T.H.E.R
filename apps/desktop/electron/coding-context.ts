/** Narrow, trusted-main validation for the coding companion observations. */
export interface CodingContextSession {
  sessionId: string;
  workspaceId: string;
  roots: Array<{ alias: string; path: string }>;
  activeEditorUri: string;
  resourceId: string;
  documentVersion: number;
  bufferSha256: string;
  diskSha256: string;
  observationId: string;
  observationRevision: number;
  observationDigest: string;
  expiresAt?: string;
}

export function isCodingObservationId(value: unknown): value is string {
  return typeof value === 'string' && /^[a-f0-9]{32}$/.test(value);
}

export function isCodingContextSession(value: unknown): value is CodingContextSession {
  if (!value || typeof value !== 'object') return false;
  const candidate = value as Record<string, unknown>;
  return typeof candidate.sessionId === 'string' && /^[a-f0-9]{32}$/.test(candidate.sessionId) &&
    typeof candidate.workspaceId === 'string' && candidate.workspaceId.startsWith('workspace:') &&
    Array.isArray(candidate.roots) && candidate.roots.length > 0 && candidate.roots.length <= 16 &&
    candidate.roots.every((root) => !!root && typeof root === 'object' &&
      typeof (root as Record<string, unknown>).alias === 'string' &&
      typeof (root as Record<string, unknown>).path === 'string') &&
    typeof candidate.activeEditorUri === 'string' && typeof candidate.resourceId === 'string' &&
    Number.isSafeInteger(candidate.documentVersion) &&
    typeof candidate.bufferSha256 === 'string' && /^[a-f0-9]{64}$/.test(candidate.bufferSha256) &&
    typeof candidate.diskSha256 === 'string' && /^[a-f0-9]{64}$/.test(candidate.diskSha256) &&
    isCodingObservationId(candidate.observationId) &&
    Number.isSafeInteger(candidate.observationRevision) &&
    typeof candidate.observationDigest === 'string' && /^[a-f0-9]{64}$/.test(candidate.observationDigest) &&
    (candidate.expiresAt === undefined || typeof candidate.expiresAt === 'string');
}
