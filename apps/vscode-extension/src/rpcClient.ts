import WebSocket from 'ws';
import { randomBytes } from 'node:crypto';
import { makePairing, makeRequest, makeResponse, RpcEnvelope, RpcProtocolError, verifyPairing, verifyRequest, verifyResponse } from './protocol';

const HOST = '127.0.0.1';
const PORT = 47652;
const URL = `ws://${HOST}:${PORT}/aether-coding`;
const SERVER_METHODS = new Set(['coding.editor.context', 'coding.editor.preview', 'coding.editor.open', 'coding.editor.readback', 'coding.editor.apply', 'coding.test.run']);

export interface ExtensionRpcHandler {
  handle(method: string, params: Record<string, unknown>): Promise<unknown>;
}

export class RpcClient {
  private socket?: WebSocket;
  private session?: { id: string; key: Buffer; expiresAt: string };
  private instanceId = randomBytes(16).toString('hex');
  private c2sSeq = 0;
  private s2cSeq = 1;
  private readonly seenNonces = new Set<string>();
  private readonly nonceOrder: string[] = [];
  private sessionExpiryTimer?: NodeJS.Timeout;
  private readonly pending = new Map<string, { resolve: (v: unknown) => void; reject: (e: Error) => void; timer: NodeJS.Timeout }>();
  private connectPromise?: Promise<void>;

  constructor(
    private readonly handler: ExtensionRpcHandler,
    private readonly onInvalidated: () => void = () => undefined,
  ) {}

  get connected(): boolean { return this.socket?.readyState === WebSocket.OPEN && this.session !== undefined; }
  get sessionId(): string | undefined { return this.session?.id; }

  async connect(code: string): Promise<void> {
    if (this.connected) throw new Error('Already connected to AETHER.');
    const socket = new WebSocket(URL, { handshakeTimeout: 5_000, perMessageDeflate: false, maxPayload: 64 * 1024 });
    this.socket = socket;
    try {
      await new Promise<void>((resolve, reject) => {
      const timer = setTimeout(() => { socket.terminate(); reject(new Error('Connection timed out.')); }, 7_000);
      socket.once('open', () => { clearTimeout(timer); resolve(); });
      socket.once('error', e => { clearTimeout(timer); reject(new Error(`AETHER is unavailable on its private loopback endpoint: ${e.message}`)); });
      });
      const pairing = makePairing(code, this.instanceId);
      const pairingReply = new Promise<Buffer>((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error('Pairing timed out.')), 7_000);
      const onMessage = (data: WebSocket.RawData): void => {
        clearTimeout(timer); socket.off('message', onMessage);
        resolve(Buffer.isBuffer(data) ? data : Buffer.from(data as ArrayBuffer));
      };
      socket.on('message', onMessage);
        socket.send(pairing.body, e => { if (e) { clearTimeout(timer); reject(e); } });
      });
      const session = verifyPairing(await pairingReply, code, pairing.id);
      const expiresAt = Date.parse(session.expiresAt);
      if (!Number.isFinite(expiresAt) || expiresAt <= Date.now() || expiresAt - Date.now() > 8 * 60 * 60 * 1000 + 30_000) {
        throw new Error('The backend supplied an invalid session expiry.');
      }
      this.session = { id: session.sessionId, key: session.sessionKey, expiresAt: session.expiresAt };
      this.c2sSeq = 0;
      this.s2cSeq = 1;
      this.sessionExpiryTimer = setTimeout(() => {
        this.invalidate('The AETHER session expired; pair again.');
        socket.close(1000, 'session expired');
        if (this.socket === socket) this.socket = undefined;
      }, expiresAt - Date.now());
      this.sessionExpiryTimer.unref();
      socket.on('message', data => { void this.receive(Buffer.isBuffer(data) ? data : Buffer.from(data as ArrayBuffer)); });
      socket.once('close', () => this.invalidate('The AETHER connection closed; pair again.'));
      socket.once('error', () => this.invalidate('The AETHER connection failed; pair again.'));
    } catch (error) {
      this.invalidate('Pairing failed; pair again.');
      socket.close();
      if (this.socket === socket) this.socket = undefined;
      throw error;
    }
  }

  async disconnect(): Promise<void> {
    const socket = this.socket;
    this.invalidate('Disconnected by the user.');
    this.socket = undefined;
    if (socket && socket.readyState < WebSocket.CLOSING) {
      await new Promise<void>(resolve => {
        const timer = setTimeout(() => { socket.terminate(); resolve(); }, 1_000);
        socket.once('close', () => { clearTimeout(timer); resolve(); });
        socket.close(1000, 'user disconnected');
      });
    }
  }

  request(method: string, params: Record<string, unknown>, timeoutMs = 20_000): Promise<unknown> {
    if (!this.session || !this.connected) return Promise.reject(new Error('Not connected.'));
    if (this.pending.size >= 32) return Promise.reject(new Error('Too many outstanding AETHER requests.'));
    const id = crypto.randomUUID();
    const key = this.session.key;
    const session = this.session.id;
    const body = makeRequest(session, key, 'c2s', this.c2sSeq++, method, toJsonRecord(params), id);
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => { this.pending.delete(id); reject(new Error('AETHER request timed out.')); }, timeoutMs);
      this.pending.set(id, { resolve, reject, timer });
      this.socket!.send(body, error => {
        if (error) { clearTimeout(timer); this.pending.delete(id); reject(error); }
      });
    });
  }

  private async receive(raw: Buffer): Promise<void> {
    const session = this.session;
    if (!session) return;
    try {
      const parsed = JSON.parse(raw.toString('utf8')) as Record<string, unknown>;
      if (parsed.kind === 'response') {
        const response = verifyResponse(raw, session.key, 's2c', this.s2cSeq++, session.id);
        const item = this.pending.get(response.id);
        if (item) {
          clearTimeout(item.timer); this.pending.delete(response.id);
          if (response.ok) item.resolve(response.result);
          else item.reject(new Error(response.error?.message ?? response.error?.code ?? 'RPC failed'));
        }
        return;
      }
      const request = verifyRequest(raw, session.key, 's2c', this.s2cSeq++, session.id, this.seenNonces);
      this.nonceOrder.push(request.nonce);
      if (this.nonceOrder.length > 256) this.seenNonces.delete(this.nonceOrder.shift()!);
      let result: unknown = null;
      let error: { code: string; message: string } | null = null;
      try {
        if (!SERVER_METHODS.has(request.method)) throw new RpcProtocolError('unknown_method');
        result = await this.handler.handle(request.method, request.params);
      } catch (e) {
        const code = e instanceof RpcProtocolError ? e.code : 'request_refused';
        error = { code, message: e instanceof Error ? e.message.slice(0, 256) : 'Request refused.' };
      }
      if (this.session !== session || !this.connected) return;
      this.socket?.send(makeResponse(session.id, session.key, 'c2s', this.c2sSeq++, request.id, toJson(result), error));
    } catch {
      this.invalidate('The AETHER protocol became invalid; pair again.');
      this.socket?.close(1008, 'invalid authenticated protocol frame');
    }
  }

  private invalidate(message: string): void {
    const hadSession = this.session !== undefined;
    if (this.sessionExpiryTimer) clearTimeout(this.sessionExpiryTimer);
    this.sessionExpiryTimer = undefined;
    this.session?.key.fill(0);
    this.session = undefined;
    this.c2sSeq = 0; this.s2cSeq = 1; this.seenNonces.clear(); this.nonceOrder.length = 0;
    for (const pending of this.pending.values()) { clearTimeout(pending.timer); pending.reject(new Error(message)); }
    this.pending.clear();
    if (hadSession) this.onInvalidated();
  }
}

function toJson(value: unknown): import('./protocol').Json | null {
  if (value === null || typeof value === 'string' || typeof value === 'boolean' || typeof value === 'number') return value;
  if (Array.isArray(value)) return value.map(toJson) as import('./protocol').Json[];
  if (typeof value === 'object') {
    const out: Record<string, import('./protocol').Json> = {};
    for (const [key, item] of Object.entries(value)) out[key] = toJson(item) ?? null;
    return out;
  }
  return null;
}
function toJsonRecord(value: Record<string, unknown>): Record<string, import('./protocol').Json> {
  return toJson(value) as Record<string, import('./protocol').Json>;
}
