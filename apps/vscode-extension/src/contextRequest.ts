export interface ServerContextRequest {
  consentToken: string;
  observationId: string;
  observationRevision: number;
  observationDigest: string;
  includeSource: boolean;
  includeDiagnostics: boolean;
}

/** Validate the narrowly scoped backend-originated editor collection request. */
export function parseServerContextRequest(value: unknown): ServerContextRequest {
  if (!value || typeof value !== 'object' || Array.isArray(value)) {
    throw new Error('trusted_context_request_invalid');
  }
  const params = value as Record<string, unknown>;
  if (Object.keys(params).length !== 6 ||
      typeof params.consentToken !== 'string' || !/^[a-f0-9]{32}$/.test(params.consentToken) ||
      typeof params.observationId !== 'string' || !/^[a-f0-9]{32}$/.test(params.observationId) ||
      !Number.isSafeInteger(params.observationRevision) || (params.observationRevision as number) < 1 ||
      typeof params.observationDigest !== 'string' || !/^[a-f0-9]{64}$/.test(params.observationDigest) ||
      typeof params.includeSource !== 'boolean' || typeof params.includeDiagnostics !== 'boolean') {
    throw new Error('trusted_context_request_invalid');
  }
  return {
    consentToken: params.consentToken as string,
    observationId: params.observationId as string,
    observationRevision: params.observationRevision as number,
    observationDigest: params.observationDigest as string,
    includeSource: params.includeSource as boolean,
    includeDiagnostics: params.includeDiagnostics as boolean,
  };
}
