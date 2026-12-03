import { createHmac, randomBytes, randomUUID, timingSafeEqual } from 'node:crypto';

export const VERSION = 1;
export const MAX_FRAME = 64 * 1024;
export type Direction = 'c2s' | 's2c';
export type Json = null | boolean | number | string | Json[] | { [key: string]: Json };
export type RpcEnvelope = {
  kind: 'request'; v: 1; direction: Direction; session: string; seq: number;
  nonce: string; ts: number; id: string; method: string; params: Record<string, Json>; mac: string;
};
export type RpcResponse = {
  kind: 'response'; v: 1; direction: Direction; session: string; seq: number;
  nonce: string; ts: number; id: string; ok: boolean; result: Json | null;
  error: { code: string; message: string } | null; mac: string;
};

const uuidPattern = /^[a-f0-9]{8}-[a-f0-9]{4}-[1-8][a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/;
const noncePattern = /^[0-9a-f]{32}$/;
const secretPattern = /(?:^|[._-])(?:env|key|secret|token|credential|password)(?:[._-]|$)/i;
const blockedExt = new Set(['.pem', '.p12', '.pfx', '.key', '.kdbx']);

export class RpcProtocolError extends Error {
  constructor(readonly code: string) { super(code); }
}

export function canonical(value: unknown): Buffer { return Buffer.from(stable(value), 'utf8'); }

function stable(value: unknown): string {
  if (value === null || typeof value !== 'object') return JSON.stringify(value);
  if (Array.isArray(value)) return `[${value.map(stable).join(',')}]`;
  const record = value as Record<string, unknown>;
  return `{${Object.keys(record).sort().map(k => `${JSON.stringify(k)}:${stable(record[k])}`).join(',')}}`;
}

function mac(fields: Record<string, unknown>, key: Buffer): string {
  const unsigned = Object.fromEntries(Object.entries(fields).filter(([k]) => k !== 'mac'));
  return createHmac('sha256', key).update(canonical(unsigned)).digest('hex');
}

export function makeRequest(session: string, key: Buffer, direction: Direction, seq: number,
  method: string, params: Record<string, Json>, id = randomUUID()): Buffer {
  if (!/^[a-z][a-z0-9_.-]{0,63}$/.test(method)) throw new RpcProtocolError('malformed_method');
  const fields: Record<string, unknown> = {
    kind: 'request', v: VERSION, direction, session, seq,
    nonce: randomBytes(16).toString('hex'), ts: Date.now(), id, method, params,
  };
  const body = canonical({ ...fields, mac: mac(fields, key) });
  if (body.byteLength > MAX_FRAME) throw new RpcProtocolError('frame_too_large');
  return body;
}

export function makePairing(code: string, instanceId: string, id = randomUUID()): { body: Buffer; id: string } {
  if (!/^[0-9a-f]{32}$/.test(code) || !/^[0-9a-f]{32}$/.test(instanceId)) {
    throw new RpcProtocolError('pairing_input_invalid');
  }
  const fields: Record<string, unknown> = {
    kind: 'request', v: VERSION, direction: 'c2s', seq: 0,
    nonce: randomBytes(16).toString('hex'), ts: Date.now(), id,
    method: 'pair.start', params: { instanceId },
  };
  const body = canonical({ ...fields, mac: mac(fields, Buffer.from(code, 'utf8')) });
  if (body.byteLength > MAX_FRAME) throw new RpcProtocolError('frame_too_large');
  return { body, id };
}

function parseFrame(raw: Buffer): Record<string, unknown> {
  if (raw.byteLength > MAX_FRAME) throw new RpcProtocolError('frame_too_large');
  let value: unknown;
  try { value = JSON.parse(raw.toString('utf8')) as unknown; }
  catch { throw new RpcProtocolError('invalid_json'); }
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new RpcProtocolError('malformed_envelope');
  const record = value as Record<string, unknown>;
  if (canonical(record).compare(raw) !== 0) throw new RpcProtocolError('non_canonical_json');
  return record;
}

function verifyCommon(r: Record<string, unknown>, key: Buffer, direction: Direction, seq: number,
  session: string | undefined, expectedId?: string): void {
  if (r.kind !== (r.ok === undefined ? 'request' : 'response') || r.v !== VERSION) {
    throw new RpcProtocolError('unsupported_protocol_version');
  }
  if (r.direction !== direction || r.session !== session) throw new RpcProtocolError('wrong_session_or_direction');
  if (!Number.isSafeInteger(r.seq) || r.seq !== seq) throw new RpcProtocolError('replayed_or_out_of_order_sequence');
  if (typeof r.id !== 'string' || !uuidPattern.test(r.id) || (expectedId && r.id !== expectedId)) {
    throw new RpcProtocolError('malformed_request_id');
  }
  if (typeof r.nonce !== 'string' || !noncePattern.test(r.nonce)) throw new RpcProtocolError('malformed_nonce');
  if (typeof r.ts !== 'number' || Math.abs(Date.now() - r.ts) > 30_000) throw new RpcProtocolError('stale_timestamp');
  if (typeof r.mac !== 'string' || !/^[a-f0-9]{64}$/.test(r.mac)) throw new RpcProtocolError('malformed_mac');
  const expected = Buffer.from(mac(r, key), 'hex');
  const actual = Buffer.from(r.mac, 'hex');
  if (actual.length !== expected.length || !timingSafeEqual(actual, expected)) throw new RpcProtocolError('bad_mac');
}

export function verifyPairing(raw: Buffer, code: string, expectedId: string): {
  sessionId: string; sessionKey: Buffer; expiresAt: string;
} {
  const r = parseFrame(raw);
  const fields = ['direction','error','id','kind','mac','nonce','ok','result','seq','ts','v'].sort();
  if (Object.keys(r).sort().join('|') !== fields.join('|')) throw new RpcProtocolError('unexpected_envelope_fields');
  if (r.kind !== 'response' || r.v !== VERSION || r.direction !== 's2c' || r.id !== expectedId || r.seq !== 0) {
    throw new RpcProtocolError('pairing_response_mismatch');
  }
  if (typeof r.ts !== 'number' || Math.abs(Date.now() - r.ts) > 30_000 || typeof r.nonce !== 'string' || !noncePattern.test(r.nonce)) {
    throw new RpcProtocolError('malformed_pairing_response');
  }
  const key = Buffer.from(code, 'utf8');
  const expected = Buffer.from(mac(r, key), 'hex');
  const actual = typeof r.mac === 'string' ? Buffer.from(r.mac, 'hex') : Buffer.alloc(0);
  if (actual.length !== expected.length || !timingSafeEqual(actual, expected)) throw new RpcProtocolError('bad_mac');
  if (r.ok !== true || r.error !== null || !r.result || typeof r.result !== 'object') throw new RpcProtocolError('pairing_rejected');
  const result = r.result as Record<string, unknown>;
  if (Object.keys(result).sort().join('|') !== 'expiresAt|protocol|sessionId|sessionKey' || result.protocol !== VERSION ||
      typeof result.sessionId !== 'string' || !/^[0-9a-f]{32}$/.test(result.sessionId) ||
      typeof result.sessionKey !== 'string' || !/^[0-9a-f]{64}$/.test(result.sessionKey) || typeof result.expiresAt !== 'string') {
    throw new RpcProtocolError('malformed_pairing_result');
  }
  return { sessionId: result.sessionId, sessionKey: Buffer.from(result.sessionKey, 'hex'), expiresAt: result.expiresAt };
}

export function verifyResponse(raw: Buffer, key: Buffer, direction: Direction, expectedSeq: number,
  session: string, expectedId?: string): RpcResponse {
  const r = parseFrame(raw);
  const fields = ['direction','error','id','kind','mac','nonce','ok','result','seq','session','ts','v'].sort();
  if (Object.keys(r).sort().join('|') !== fields.join('|')) throw new RpcProtocolError('unexpected_envelope_fields');
  verifyCommon(r, key, direction, expectedSeq, session, expectedId);
  if (typeof r.ok !== 'boolean' || (r.ok ? r.error !== null : !isError(r.error))) throw new RpcProtocolError('malformed_error');
  return r as unknown as RpcResponse;
}

export function verifyRequest(raw: Buffer, key: Buffer, direction: Direction, expectedSeq: number,
  session: string, seenNonces: Set<string>): RpcEnvelope {
  const r = parseFrame(raw);
  const fields = ['direction','id','kind','mac','method','nonce','params','seq','session','ts','v'].sort();
  if (Object.keys(r).sort().join('|') !== fields.join('|')) throw new RpcProtocolError('unexpected_envelope_fields');
  verifyCommon(r, key, direction, expectedSeq, session);
  if (typeof r.method !== 'string' || !/^[a-z][a-z0-9_.-]{0,63}$/.test(r.method) ||
      !r.params || typeof r.params !== 'object' || Array.isArray(r.params)) throw new RpcProtocolError('malformed_request');
  if (seenNonces.has(r.nonce as string)) throw new RpcProtocolError('replayed_nonce');
  seenNonces.add(r.nonce as string);
  return r as unknown as RpcEnvelope;
}

export function makeResponse(session: string, key: Buffer, direction: Direction, seq: number,
  id: string, result: Json | null, error: { code: string; message: string } | null): Buffer {
  const fields: Record<string, unknown> = {
    kind: 'response', v: VERSION, direction, session, seq, nonce: randomBytes(16).toString('hex'),
    ts: Date.now(), id, ok: error === null, result: error === null ? result : null, error,
  };
  const body = canonical({ ...fields, mac: mac(fields, key) });
  if (body.byteLength > MAX_FRAME) throw new RpcProtocolError('frame_too_large');
  return body;
}

function isError(value: unknown): value is { code: string; message: string } {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return false;
  const v = value as Record<string, unknown>;
  return Object.keys(v).sort().join('|') === 'code|message' && typeof v.code === 'string' &&
    typeof v.message === 'string' && v.code.length <= 256 && v.message.length <= 256;
}

export function safeWorkspacePath(relative: string): boolean {
  if (!relative || relative.length > 512 || relative.includes('\0')) return false;
  const parts = relative.replaceAll('\\', '/').split('/');
  if (parts.some(p => !p || p === '.' || p === '..' || secretPattern.test(p))) return false;
  if (parts.some(p => ['.git','.svn','.hg','node_modules','.venv'].includes(p.toLowerCase()))) return false;
  const leaf = parts.at(-1)!.toLowerCase();
  const ext = leaf.includes('.') ? `.${leaf.split('.').at(-1)}` : '';
  return !blockedExt.has(ext) && !/^\.env(?:\.|$)/i.test(leaf);
}
