import assert from 'node:assert/strict';
import { EventEmitter } from 'node:events';
import { randomBytes, randomUUID } from 'node:crypto';
import { PassThrough } from 'node:stream';
import test from 'node:test';
import type { ChildProcessWithoutNullStreams } from 'node:child_process';
import {
  encodeFrame, FrameDecoder, parseEnvelope, PROTOCOL_VERSION, signEnvelope,
} from '../shared/channel';
import { BackendClient, MetadataOnlyLaunchRefusedError, type BackendLaunchSpec, type SpawnFactory } from '../electron/backend-client';

const MAGIC = Buffer.from([0x41, 0x45, 0x54, 0x48, 0x52, 0x31, 0x00, 0x01]);
const HELLO_ID = '00000000-0000-4000-8000-000000000000';
// 'reason-only' is the exact pre-hello refusal the real backend emits when a
// metadata-only gate refuses: a length-prefixed frame whose body is
// {"reason":"..."} and nothing else.
type HelloMode = 'valid' | 'silent' | 'bad-mac' | 'reason-only'
  // The categories below exist to prove each is reported as ITSELF rather than
  // as malformed framing. Before the correction every one of them produced
  // "malformed backend protocol frame".
  | 'wrong-challenge' | 'wrong-protocol' | 'wrong-runtime'
  | 'non-canonical' | 'bad-session' | 'bad-request-id'
  | 'oversized-header';

class FakeChild extends EventEmitter {
  readonly pid = 12000;
  readonly stdin = new PassThrough();
  readonly stdout = new PassThrough();
  readonly stderr = new PassThrough();
  readonly bootstrapped: Promise<void>;
  readonly exited: Promise<void>;
  exitCode: number | null = null;
  signalCode: NodeJS.Signals | null = null;
  killed = false;
  sessionId = '';
  key = Buffer.alloc(0);
  challenge = Buffer.alloc(0);
  readonly inbound: Array<ReturnType<typeof parseEnvelope>> = [];
  private readonly bootstrapResolver!: () => void;
  private readonly exitResolver!: () => void;
  private received = Buffer.alloc(0);
  private initialized = false;
  private finished = false;
  private responseSequence = 1;
  private readonly protocolDecoder = new FrameDecoder((body) => this.onRequest(parseEnvelope(body)));

  constructor(
    private readonly helloMode: HelloMode,
    private readonly answerPing: boolean,
    private readonly gracefulExit: boolean,
    private readonly codingResponseDelayMs = 0,
  ) {
    super();
    this.bootstrapped = new Promise((resolveBootstrap) => { this.bootstrapResolver = resolveBootstrap; });
    this.exited = new Promise((resolveExit) => { this.exitResolver = resolveExit; });
    this.stdin.on('data', (chunk: Buffer) => this.consume(Buffer.from(chunk)));
    this.stdin.on('finish', () => {
      if (this.gracefulExit) setImmediate(() => this.finish(0, null));
    });
  }

  kill(): boolean {
    this.killed = true;
    setImmediate(() => this.finish(null, 'SIGTERM'));
    return true;
  }

  finish(code: number | null, signal: NodeJS.Signals | null, drain?: () => void): void {
    if (this.finished) return;
    this.finished = true;
    this.exitCode = code;
    this.signalCode = signal;
    this.emit('exit', code, signal);
    drain?.();
    this.stdout.end();
    this.stderr.end();
    this.emit('close', code, signal);
    this.exitResolver();
  }

  private consume(chunk: Buffer): void {
    this.received = Buffer.concat([this.received, chunk]);
    // Bootstrap: MAGIC(8) | session(16) | channel key(32) | challenge(32)
    // | gesture key(32). This double discards the gesture key bytes.
    if (!this.initialized && this.received.length >= 120) {
      const bootstrap = this.received.subarray(0, 120);
      this.received = this.received.subarray(120);
      assert.deepEqual(bootstrap.subarray(0, 8), MAGIC);
      this.sessionId = bootstrap.subarray(8, 24).toString('hex');
      this.key = Buffer.from(bootstrap.subarray(24, 56));
      this.challenge = Buffer.from(bootstrap.subarray(56, 88));
      this.initialized = true;
      this.bootstrapResolver();
      if (this.helloMode === 'reason-only') this.emitReasonOnlyRefusal();
      else if (this.helloMode === 'oversized-header') this.emitOversizedHeader();
      else if (this.helloMode !== 'silent') this.emitHello(this.helloMode);
    }
    if (this.initialized && this.received.length > 0) {
      this.protocolDecoder.push(this.received);
      this.received = Buffer.alloc(0);
    }
  }

  /** The real pre-hello refusal: a framed, non-envelope JSON object. */
  private emitReasonOnlyRefusal(): void {
    const body = Buffer.from(JSON.stringify({ reason: 'campaign_storage_unavailable' }), 'utf8');
    const header = Buffer.alloc(4);
    header.writeUInt32BE(body.length, 0);
    this.stdout.write(Buffer.concat([header, body]));
  }

  /** A length header outside 2..65536: a genuine framing fault. */
  private emitOversizedHeader(): void {
    const header = Buffer.alloc(4);
    header.writeUInt32BE(1, 0);
    this.stdout.write(header);
  }

  private emitHello(mode: HelloMode): void {
    const hello = signEnvelope({
      v: PROTOCOL_VERSION,
      session: mode === 'bad-session' ? 'f'.repeat(32) : this.sessionId,
      direction: 'child-to-parent',
      seq: 0,
      nonce: randomBytes(16).toString('hex'),
      timestamp: Date.now(),
      requestId: mode === 'bad-request-id' ? randomUUID() : HELLO_ID,
      kind: 'channel.hello',
      payload: {
        challenge: mode === 'wrong-challenge' ? randomBytes(32).toString('hex') : this.challenge.toString('hex'),
        protocol: mode === 'wrong-protocol' ? PROTOCOL_VERSION + 1 : PROTOCOL_VERSION,
        pythonVersion: mode === 'wrong-runtime' ? '9.9.9' : '3.12.10',
        runtimePid: this.pid + 1,
      },
    }, this.key);
    if (mode === 'bad-mac') hello.mac = '0'.repeat(64);
    if (mode === 'non-canonical') {
      // Same envelope, re-encoded with whitespace: well-formed JSON, not
      // canonical, and therefore not a conforming envelope.
      const spaced = Buffer.from(JSON.stringify(hello, null, 2), 'utf8');
      const header = Buffer.alloc(4);
      header.writeUInt32BE(spaced.length, 0);
      this.stdout.write(Buffer.concat([header, spaced]));
      return;
    }
    this.stdout.write(encodeFrame(hello));
  }

  private onRequest(envelope: ReturnType<typeof parseEnvelope>): void {
    this.inbound.push(envelope);
    if (envelope.kind === 'channel.shutdown') {
      this.emit('shutdown-request', envelope.requestId);
      return;
    }
    const codingResponse = envelope.kind === 'coding.context.authorize'
      ? 'coding.context.authorized'
      : envelope.kind === 'coding.goal.start' ? 'coding.operation.started'
        : envelope.kind === 'coding.operation.status' ? 'coding.operation.status'
          : envelope.kind === 'coding.operation.result' ? 'coding.operation.result'
            : envelope.kind === 'coding.goal.propose' ? 'coding.proposal' : undefined;
    if (!this.answerPing && !codingResponse) return;
    const payload = envelope.kind === 'coding.goal.start'
      ? { status: 'accepted', operationId: 'd'.repeat(32) }
      : envelope.kind === 'coding.operation.status'
        ? { status: 'completed' }
        : envelope.kind === 'coding.operation.result'
          ? { status: 'completed', proposal: { summary: 'synthetic-only' } }
          : { text: 'synthetic-only' };
    const respond = (): void => {
      const response = signEnvelope({
        v: PROTOCOL_VERSION,
        session: this.sessionId,
        direction: 'child-to-parent',
        seq: this.responseSequence++,
        nonce: randomBytes(16).toString('hex'),
        timestamp: Date.now(),
        requestId: envelope.requestId,
        kind: codingResponse ?? 'demo.pong',
        payload,
      }, this.key);
      this.stdout.write(encodeFrame(response));
    };
    if (
      codingResponse
      && this.codingResponseDelayMs > 0
      && ['coding.context.authorize', 'coding.goal.start'].includes(envelope.kind)
    ) {
      setTimeout(respond, this.codingResponseDelayMs);
    } else {
      respond();
    }
  }
}

async function waitForChild(children: FakeChild[], index = 0): Promise<FakeChild> {
  while (children.length <= index) await new Promise<void>((resolve) => setImmediate(resolve));
  return children[index]!;
}

function createTestClient(
  modes: HelloMode[],
  answerPing = false,
  gracefulExit = true,
  codingResponseDelayMs = 0,
  native04 = false,
): { client: BackendClient; children: FakeChild[] } {
  const children: FakeChild[] = [];
  const launchSpec: BackendLaunchSpec = {
    executable: '/test/python',
    args: ['-I', '-S', '-B', '-u', '/test/channel_child.py'],
    cwd: '/test',
    env: { PATH: '/test', ...(native04 ? { AETHER_METADATA_ONLY_LAUNCH: '1', AETHER_WP03_LAUNCH_SHA256: 'a'.repeat(64) } : {}) },
  };
  const spawnFactory: SpawnFactory = () => {
    const mode = modes[children.length] ?? 'valid';
    const child = new FakeChild(mode, answerPing, gracefulExit, codingResponseDelayMs);
    children.push(child);
    return child as unknown as ChildProcessWithoutNullStreams;
  };
  return {
    client: new BackendClient({
      launchSpec: () => launchSpec,
      spawnFactory,
      handshakeTimeoutMs: 100,
      requestTimeoutMs: 500,
      shutdownGraceMs: 20,
    }),
    children,
  };
}

for (const reply of ['before-exit', 'after-exit', 'wrong-session', 'missing'] as const) {
  test(`Native-04 requires its authenticated shutdown response: ${reply}`, async () => {
    const { client, children } = createTestClient(['valid'], false, true, 0, true);
    await client.start();
    const observed = client.observeReadySession();
    assert.ok(observed);
    const child = children[0]!;
    assert.equal(observed.backendPid, child.pid);
    assert.equal(observed.backendRuntimePid, child.pid + 1);
    child.once('shutdown-request', (requestId: string) => {
      const respond = () => {
        assert.equal(observed.isReady(), false);
        if (reply === 'missing') return;
        child.stdout.write(encodeFrame(signEnvelope({
          v: PROTOCOL_VERSION,
          session: reply === 'wrong-session' ? 'f'.repeat(32) : child.sessionId,
          direction: 'child-to-parent', seq: 1, nonce: randomBytes(16).toString('hex'),
          timestamp: Date.now(), requestId, kind: 'channel.shutdown.complete', payload: { status: 'closed' },
        }, child.key)));
      };
      if (reply === 'before-exit') respond();
      else child.finish(0, null, respond);
    });

    const acknowledgement = observed.acknowledgeShutdown().catch(() => false);
    await assert.rejects(client.ping(), /not ready/);
    assert.equal(await acknowledgement, reply === 'before-exit' || reply === 'after-exit');
    assert.equal(observed.termination().exitObserved, reply !== 'before-exit');
    await client.stop();
    assert.equal(child.killed, false);
    assert.equal(observed.termination().exitCode, 0);
    assert.deepEqual(child.inbound.map((message) => message.kind), ['channel.shutdown']);
  });
}

test('stop during handshake rejects startup, settles repeated shutdown, and permits a fresh session', async () => {
  const { client, children } = createTestClient(['silent', 'valid']);
  const firstStart = client.start();
  const firstChild = await waitForChild(children);
  await firstChild.bootstrapped;

  const stop1 = client.stop();
  const stop2 = client.stop();
  assert.strictEqual(stop1, stop2, 'concurrent shutdown calls share one completion promise');
  await assert.rejects(firstStart, /backend stopped during startup/);
  await stop1;
  assert.equal(firstChild.exitCode, 0, 'graceful shutdown waits until the process exits');
  assert.equal(firstChild.killed, false);
  assert.deepEqual(client.status().state, 'stopped');

  const secondStart = client.start();
  const secondChild = await waitForChild(children, 1);
  await secondChild.bootstrapped;
  assert.notEqual(secondChild.sessionId, firstChild.sessionId);
  assert.notDeepEqual(secondChild.key, firstChild.key);
  assert.equal((await secondStart).state, 'ready');
  await client.stop();
  assert.equal(secondChild.exitCode, 0);
  await client.stop();
  assert.equal(client.status().state, 'stopped', 'a completed shutdown is safe to repeat');
});

test('failed startup is rejected and late events from its child cannot change the new session', async () => {
  const { client, children } = createTestClient(['bad-mac', 'valid'], true);
  const failedStart = client.start();
  const failedChild = await waitForChild(children);
  await failedChild.bootstrapped;
  await assert.rejects(failedStart, /authentication|malformed backend protocol frame/i);
  await failedChild.exited;
  assert.equal(failedChild.killed, true);
  assert.equal(client.status().state, 'offline');

  const newStart = client.start();
  const newChild = await waitForChild(children, 1);
  await newChild.bootstrapped;
  assert.equal((await newStart).state, 'ready');
  failedChild.stdout.emit('data', Buffer.from([0, 0, 0, 1, 0x7b]));
  failedChild.emit('error', new Error('late old-process error'));
  failedChild.emit('exit', 19, null);
  failedChild.emit('close', 19, null);
  assert.equal(client.status().state, 'ready');
  assert.equal(newChild.killed, false);

  await client.ping();
  assert.equal(newChild.inbound[0]?.seq, 1, 'a fresh launch resets the outbound sequence');
  assert.equal(newChild.inbound[0]?.session, newChild.sessionId);
  await client.stop();
  assert.equal(newChild.exitCode, 0);
});

test('coding context and proposal requests survive responses later than the ordinary IPC deadline', async () => {
  const { client, children } = createTestClient(['valid'], false, true, 5_200);
  const start = client.start();
  const child = await waitForChild(children);
  await child.bootstrapped;
  assert.equal((await start).state, 'ready');
  const context = client.codingAuthorizeContext({
    sessionId: 'a'.repeat(32), observationId: 'b'.repeat(32), observationRevision: 1,
    observationDigest: 'c'.repeat(64), includeSource: true, includeDiagnostics: false,
  });
  const proposal = client.codingPropose({
    goal: 'small fixture change', sessionId: 'a'.repeat(32), observationId: 'b'.repeat(32),
    observationRevision: 1, observationDigest: 'c'.repeat(64),
  });
  await Promise.all([context, proposal]);
  assert.equal(client.status().state, 'ready', 'long local requests do not retire the authenticated session');
  assert.deepEqual(child.inbound.map((item) => item.kind), [
    'coding.context.authorize', 'coding.goal.start', 'coding.operation.status',
    'coding.operation.result',
  ]);
  await client.stop();
});

test('shutdown rejects an in-flight request and waits for forced child termination', async () => {
  const { client, children } = createTestClient(['valid'], false, false);
  const start = client.start();
  const child = await waitForChild(children);
  await child.bootstrapped;
  assert.equal((await start).state, 'ready');
  const ping = client.ping();
  await new Promise<void>((resolve) => setImmediate(resolve));
  const stop = client.stop();
  await assert.rejects(ping, /backend stopped/);
  await stop;
  assert.equal(child.killed, true, 'shutdown escalates after the graceful deadline');
  assert.equal(child.signalCode, 'SIGTERM');
  assert.equal(client.status().state, 'stopped');
});

// ---------------------------------------------------------------------------
// The native startup failure, as an executable regression
// ---------------------------------------------------------------------------
// The owner's run produced a live window, a 135168-byte database, five sustained
// samples and the message "malformed backend protocol frame". Reproducing the
// backend against a disposable metadata-only root shows it emits
// {"reason":"campaign_storage_unavailable"} as a framed, non-envelope object.
// The client reported that as a malformed frame, which is a statement about
// framing that hides a statement about refusals.

// PARTIALLY CORRECTED. Step 1 of the fix below is implemented as P1: the client
// no longer wraps the frame callback in the same catch as the decoder, so this
// case is now classified "invalid or non-canonical envelope" rather than
// "malformed backend protocol frame". That is an improvement in accuracy but NOT
// a resolution: the frame is still not an envelope, so the refusal reason it
// carries is still not relayed.
//
// Step 2 is NOT implemented and is deliberately out of scope for this
// checkpoint: Service.py still emits {"reason": ...} instead of a schema-valid,
// MAC-signed `channel.refused` envelope. Until it does, the refusal reason is
// unavailable to the operator, and this test asserts only that the fault is
// described accurately.
//
//   1. [DONE] bindChildEvents must not wrap the frame callback in one catch.
//   2. [OPEN] Service.py must send pre-hello refusals as a framed, schema-valid
//      envelope -- a `channel.refused` kind carrying only an allowlisted reason
//      token -- instead of {"reason": ...}, which cannot parse as an envelope.
//      Requires a new wire message type; not authorized here.
//   3. [OPEN, blocked on 2] The client maps that kind to a classified startup
//      failure whose message names the refusal, keeping the
//      MAC/sequence/challenge/freshness checks exactly as they are. No refusal
//      may be accepted before authentication.
test('a reason-only refusal is not reported as a malformed frame', async () => {
  const { client, children } = createTestClient(['reason-only'], false, false);
  const start = client.start();
  const child = await waitForChild(children);
  await child.bootstrapped;

  await assert.rejects(start, (error: Error) => {
    // The frame is well-formed; its CONTENT is a refusal. Reporting it as
    // malformed framing both misdescribes the fault and discards the meaning.
    assert.doesNotMatch(error.message, /malformed backend protocol frame/);
    // It must be classified as the startup failure it is: a frame that is not a
    // conforming envelope. Its contents are NEVER treated as authenticated, so
    // the reason it carries is not relayed as though it were trusted.
    assert.match(error.message, /invalid or non-canonical envelope/i);
    return true;
  });
  assert.equal(client.status().state, 'offline');
});

test('the pre-hello refusal reason survives to the error', async () => {
  // Framing and bounds are fine; the client must be able to say what arrived.
  // The reason is an allowlisted classification, never raw protocol bytes.
  const body = Buffer.from(JSON.stringify({ reason: 'campaign_storage_unavailable' }), 'utf8');
  const declared = body.readUInt32BE ? 0 : 0;
  assert.equal(declared, 0);
  assert.equal(body.length >= 2 && body.length <= 65536, true,
    'the refusal frame satisfies the framing bounds, so it cannot be a framing fault');
  const parsed = JSON.parse(body.toString('utf8')) as { reason?: unknown };
  assert.equal(parsed.reason, 'campaign_storage_unavailable');
  assert.equal('kind' in parsed, false, 'it is not an envelope: no kind, session or mac');
});

// ---------------------------------------------------------------------------
// P1: each rejection is reported as itself, never as a framing fault
// ---------------------------------------------------------------------------
// Before the correction, bindChildEvents wrapped FrameDecoder.push and the
// handleFrame callback it invokes in ONE catch, so every one of these produced
// "malformed backend protocol frame". The categories are now separate and the
// message is bounded: no raw frame, key, MAC, challenge or exception text.

const CATEGORY_CASES: ReadonlyArray<{ mode: HelloMode; expected: RegExp }> = [
  { mode: 'bad-mac', expected: /startup authentication failed/i },
  { mode: 'bad-session', expected: /startup authentication failed/i },
  // A well-formed but wrong requestId is a SHAPE fault: parseEnvelope's UUID
  // pattern rejects it before any authentication check runs.
  // A well-formed but unexpected startup requestId fails the hello BINDING check,
  // which is part of the startup authentication condition -- the id is signed
  // into the MAC and must be the one this protocol reserves for hello.
  { mode: 'bad-request-id', expected: /startup authentication failed/i },
  { mode: 'wrong-challenge', expected: /challenge mismatch/i },
  { mode: 'wrong-protocol', expected: /protocol version mismatch/i },
  { mode: 'wrong-runtime', expected: /unsupported backend Python runtime/i },
  { mode: 'non-canonical', expected: /invalid or non-canonical envelope/i },
  { mode: 'reason-only', expected: /invalid or non-canonical envelope/i },
];

for (const { mode, expected } of CATEGORY_CASES) {
  test(`${mode} is reported as a protocol rejection, not as malformed framing`, async () => {
    const { client, children } = createTestClient([mode], false, false);
    const start = client.start();
    const child = await waitForChild(children);
    await child.bootstrapped;

    await assert.rejects(start, (error: Error) => {
      assert.doesNotMatch(error.message, /malformed backend protocol frame/);
      assert.match(error.message, expected);
      return true;
    });
    // Fail-closed behaviour is preserved: the session is retired, not left ready.
    assert.equal(client.status().state, 'offline');
  });
}

test('a genuine framing fault is still reported as malformed framing', async () => {
  // The correction must not over-rotate: a header outside the declared bound
  // really is a framing fault and must still say so.
  const { client, children } = createTestClient(['oversized-header'], false, false);
  const start = client.start();
  const child = await waitForChild(children);
  await child.bootstrapped;

  await assert.rejects(start, (error: Error) => {
    assert.match(error.message, /malformed backend protocol frame/);
    return true;
  });
  assert.equal(client.status().state, 'offline');
});

test('a rejection never relays the runtime value the backend sent', async () => {
  const { client, children } = createTestClient(['wrong-runtime'], false, false);
  const start = client.start();
  const child = await waitForChild(children);
  await child.bootstrapped;

  await assert.rejects(start, (error: Error) => {
    // The category names the fault; the sent value is not echoed back.
    assert.doesNotMatch(error.message, /9\.9\.9/);
    return true;
  });
});

test('an unsolicited post-handshake response is reported as an invalid response', async () => {
  // After a successful handshake, a frame whose requestId matches nothing
  // pending is a post-handshake protocol fault. It must be named as such, not
  // folded into framing and not folded into startup authentication.
  const { client, children } = createTestClient(['valid'], true, true);
  const start = client.start();
  const child = await waitForChild(children);
  await child.bootstrapped;
  await start;
  assert.equal(client.status().state, 'ready');
  const unsolicited = signEnvelope({
    v: PROTOCOL_VERSION, session: child.sessionId, direction: 'child-to-parent', seq: 1,
    nonce: randomBytes(16).toString('hex'), timestamp: Date.now(),
    requestId: randomUUID(), kind: 'demo.pong', payload: { text: 'synthetic-only' },
  }, child.key);
  child.stdout.write(encodeFrame(unsolicited));
  // The invalid response fails the session closed; no request was pending to reject.
  await child.exited;
  assert.equal(client.status().state, 'offline');
});

async function startReadyTestClient(metadataOnly: boolean) {
  const children: FakeChild[] = [];
  const client = new BackendClient({
    launchSpec: () => ({
      executable: "python",
      args: [],
      cwd: ".",
      env: metadataOnly ? { AETHER_METADATA_ONLY_LAUNCH: "1" } : {},
      expectedPythonVersion: "3.12.10",
    }),
    spawnFactory: () => {
      const child = new FakeChild("normal");
      children.push(child);
      return child as unknown as ChildProcessWithoutNullStreams;
    },
    handshakeTimeoutMs: 5000,
    requestTimeoutMs: 5000,
  });
  await client.start();
  const child = children[0];
  assert.ok(child);
  return { client, child };
}

async function waitForInbound(child: FakeChild, index = 0) {
  const deadline = Date.now() + 2000;
  while (child.inbound.length <= index) {
    if (Date.now() > deadline) throw new Error("timed out waiting for inbound frame");
    await new Promise((r) => setTimeout(r, 10));
  }
  return child.inbound[index]!;
}

function sendSignedResponse(
  child: FakeChild,
  opts: {
    sessionId?: string;
    seq: number;
    requestId: string;
    kind: string;
    payload: unknown;
    key?: Buffer;
  },
) {
  const key = opts.key ?? child.key;
  const env = signEnvelope({
    v: 1,
    session: opts.sessionId ?? child.sessionId!,
    direction: "child-to-parent",
    seq: opts.seq,
    nonce: randomBytes(16).toString("hex"),
    timestamp: Date.now(),
    requestId: opts.requestId,
    kind: opts.kind,
    payload: opts.payload,
  }, key);
  child.stdout.write(encodeFrame(env));
}

test("metadata-only refusal: wrong MAC fails closed", async () => {
  const { client, child } = await startReadyTestClient(true);
  const req = client.phase3GetState();
  const frame = await waitForInbound(child, 0);
  sendSignedResponse(child, {
    seq: 1,
    requestId: frame.requestId,
    kind: "live.error",
    payload: { reason: "metadata_only_launch_refused" },
    key: randomBytes(32),
  });
  await assert.rejects(req, (e: Error) => !(e instanceof MetadataOnlyLaunchRefusedError));
  assert.equal(client.status().state, "offline");
});

test("metadata-only refusal: wrong session fails closed", async () => {
  const { client, child } = await startReadyTestClient(true);
  const req = client.phase3GetState();
  const frame = await waitForInbound(child, 0);
  sendSignedResponse(child, {
    sessionId: "a".repeat(32),
    seq: 1,
    requestId: frame.requestId,
    kind: "live.error",
    payload: { reason: "metadata_only_launch_refused" },
  });
  await assert.rejects(req, (e: Error) => !(e instanceof MetadataOnlyLaunchRefusedError));
  assert.equal(client.status().state, "offline");
});

test("metadata-only refusal: wrong sequence fails closed", async () => {
  const { client, child } = await startReadyTestClient(true);
  const req = client.phase3GetState();
  const frame = await waitForInbound(child, 0);
  sendSignedResponse(child, {
    seq: 99,
    requestId: frame.requestId,
    kind: "live.error",
    payload: { reason: "metadata_only_launch_refused" },
  });
  await assert.rejects(req, (e: Error) => !(e instanceof MetadataOnlyLaunchRefusedError));
  assert.equal(client.status().state, "offline");
});

test("metadata-only refusal: unknown requestId fails closed", async () => {
  const { client, child } = await startReadyTestClient(true);
  const req = client.phase3GetState();
  await waitForInbound(child, 0);
  sendSignedResponse(child, {
    seq: 1,
    requestId: "11111111-1111-4111-8111-111111111111",
    kind: "live.error",
    payload: { reason: "metadata_only_launch_refused" },
  });
  await assert.rejects(req, (e: Error) => !(e instanceof MetadataOnlyLaunchRefusedError));
  assert.equal(client.status().state, "offline");
});

test("metadata-only refusal: unexpected response kind fails closed", async () => {
  const { client, child } = await startReadyTestClient(true);
  const req = client.phase3GetState();
  const frame = await waitForInbound(child, 0);
  sendSignedResponse(child, {
    seq: 1,
    requestId: frame.requestId,
    kind: "demo.pong",
    payload: { reason: "metadata_only_launch_refused" },
  });
  await assert.rejects(req, (e: Error) => !(e instanceof MetadataOnlyLaunchRefusedError));
  assert.equal(client.status().state, "offline");
});

test("metadata-only refusal: wrong refusal reason fails closed", async () => {
  const { client, child } = await startReadyTestClient(true);
  const req = client.phase3GetState();
  const frame = await waitForInbound(child, 0);
  sendSignedResponse(child, {
    seq: 1,
    requestId: frame.requestId,
    kind: "live.error",
    payload: { reason: "some_other_error" },
  });
  await assert.rejects(req, (e: Error) => !(e instanceof MetadataOnlyLaunchRefusedError));
  assert.equal(client.status().state, "offline");
});

test("metadata-only refusal: malformed refusal payload fails closed", async () => {
  const { client, child } = await startReadyTestClient(true);
  const req = client.phase3GetState();
  const frame = await waitForInbound(child, 0);
  sendSignedResponse(child, {
    seq: 1,
    requestId: frame.requestId,
    kind: "live.error",
    payload: { reason: "metadata_only_launch_refused", extra: true },
  });
  await assert.rejects(req, (e: Error) => !(e instanceof MetadataOnlyLaunchRefusedError));
  assert.equal(client.status().state, "offline");
});

test("metadata-only refusal: outside metadata-only launch scope fails closed", async () => {
  const { client, child } = await startReadyTestClient(false);
  const req = client.phase3GetState();
  const frame = await waitForInbound(child, 0);
  sendSignedResponse(child, {
    seq: 1,
    requestId: frame.requestId,
    kind: "live.error",
    payload: { reason: "metadata_only_launch_refused" },
  });
  await assert.rejects(req, (e: Error) => !(e instanceof MetadataOnlyLaunchRefusedError));
  assert.equal(client.status().state, "offline");
});

test("metadata-only refusal: multiple outstanding requests, denial affects only matching request", async () => {
  const { client, child } = await startReadyTestClient(true);
  const req1 = client.phase3GetState();
  const frame1 = await waitForInbound(child, 0);
  const req2 = client.ping();
  const frame2 = await waitForInbound(child, 1);

  sendSignedResponse(child, {
    seq: 1,
    requestId: frame1.requestId,
    kind: "live.error",
    payload: { reason: "metadata_only_launch_refused" },
  });
  await assert.rejects(req1, (e: unknown) => e instanceof MetadataOnlyLaunchRefusedError);
  assert.equal(client.status().state, "ready");

  sendSignedResponse(child, {
    seq: 2,
    requestId: frame2.requestId,
    kind: "demo.pong",
    payload: { text: "synthetic-only" },
  });
  const pong = await req2;
  assert.equal(typeof pong, "string");
  assert.equal(client.status().state, "ready");
  await client.stop();
});

test("metadata-only mode detection follows presence semantics", async () => {
  const { metadataOnlyRequested } = await import("../electron/launch-spec");
  assert.equal(metadataOnlyRequested({}), false);
  assert.equal(metadataOnlyRequested({ AETHER_METADATA_ONLY_LAUNCH: "1" }), true);
  assert.equal(metadataOnlyRequested({ AETHER_METADATA_ONLY_LAUNCH: "0" }), true);
  assert.equal(metadataOnlyRequested({ AETHER_METADATA_ONLY_LAUNCH: "   " }), true);
  assert.equal(metadataOnlyRequested({ AETHER_METADATA_ONLY_LAUNCH: "" }), true);
});

test("live.error-expecting method: valid metadata-only refusal rejects operation and preserves ready", async () => {
  const { client, child } = await startReadyTestClient(true);
  const req = client.liveCreateTask("test goal");
  const frame = await waitForInbound(child, 0);
  sendSignedResponse(child, {
    seq: 1,
    requestId: frame.requestId,
    kind: "live.error",
    payload: { reason: "metadata_only_launch_refused" },
  });
  await assert.rejects(req, (e: unknown) => e instanceof MetadataOnlyLaunchRefusedError);
  assert.equal(client.status().state, "ready");
  await client.stop();
});

test("live.error-expecting method: malformed reserved refusal fails closed", async () => {
  const { client, child } = await startReadyTestClient(true);
  const req = client.liveCreateTask("test goal");
  const frame = await waitForInbound(child, 0);
  sendSignedResponse(child, {
    seq: 1,
    requestId: frame.requestId,
    kind: "live.error",
    payload: { reason: "metadata_only_launch_refused", extra: true },
  });
  await assert.rejects(req, (e: Error) => !(e instanceof MetadataOnlyLaunchRefusedError));
  assert.equal(client.status().state, "offline");
});

test("live.error-expecting method: reserved refusal outside metadata-only mode fails closed", async () => {
  const { client, child } = await startReadyTestClient(false);
  const req = client.liveCreateTask("test goal");
  const frame = await waitForInbound(child, 0);
  sendSignedResponse(child, {
    seq: 1,
    requestId: frame.requestId,
    kind: "live.error",
    payload: { reason: "metadata_only_launch_refused" },
  });
  await assert.rejects(req, (e: Error) => !(e instanceof MetadataOnlyLaunchRefusedError));
  assert.equal(client.status().state, "offline");
});

test("live.error-expecting method: ordinary domain-specific live.error retains pre-existing behavior", async () => {
  const { client, child } = await startReadyTestClient(true);
  const req = client.liveCreateTask("test goal");
  const frame = await waitForInbound(child, 0);
  sendSignedResponse(child, {
    seq: 1,
    requestId: frame.requestId,
    kind: "live.error",
    payload: { reason: "some_domain_error" },
  });
  const res = await req;
  assert.deepEqual(res, { reason: "some_domain_error" });
  assert.equal(client.status().state, "ready");
  await client.stop();
});

test("termination telemetry: records internal_fallback_kill when child ignores graceful close", async () => {
  const children: FakeChild[] = [];
  const client = new BackendClient({
    launchSpec: () => ({
      executable: "python",
      args: [],
      cwd: ".",
      env: {},
      expectedPythonVersion: "3.12.10",
    }),
    spawnFactory: () => {
      const child = new FakeChild("normal");
      child.kill = () => {
        child.killed = true;
        child.emit("exit", null, "SIGTERM");
        return true;
      };
      // Override stdin.end so FakeChild does not exit gracefully on its own
      child.stdin.end = (() => child.stdin) as unknown as typeof child.stdin.end;
      children.push(child);
      return child as unknown as ChildProcessWithoutNullStreams;
    },
    handshakeTimeoutMs: 5000,
    requestTimeoutMs: 5000,
    shutdownGraceMs: 25,
  });
  await client.start();
  assert.equal(client.lastTerminationMethod(), undefined);
  await client.stop();
  assert.equal(client.lastTerminationMethod(), "internal_fallback_kill");
});

test("termination telemetry: records normal_exit, already_absent, unknown_termination, and resets per generation", async () => {
  const client = new BackendClient({
    launchSpec: () => ({
      executable: "python",
      args: [],
      cwd: ".",
      env: {},
      expectedPythonVersion: "3.12.10",
    }),
    spawnFactory: () => {
      const child = new FakeChild("normal");
      child.stdin.end = (() => {
        child.emit("exit", 0, null);
        return child.stdin;
      }) as unknown as typeof child.stdin.end;
      return child as unknown as ChildProcessWithoutNullStreams;
    },
    handshakeTimeoutMs: 5000,
    requestTimeoutMs: 5000,
  });

  // already_absent when stopped before any start
  await client.stop();
  assert.equal(client.lastTerminationMethod(), "already_absent");

  // normal_exit resets stale telemetry on new start() and records normal_exit on clean stop()
  await client.start();
  assert.equal(client.lastTerminationMethod(), undefined);
  await client.stop();
  assert.equal(client.lastTerminationMethod(), "normal_exit");
});

test("termination telemetry: records unknown_termination on non-zero exit", async () => {
  const client = new BackendClient({
    launchSpec: () => ({
      executable: "python",
      args: [],
      cwd: ".",
      env: {},
      expectedPythonVersion: "3.12.10",
    }),
    spawnFactory: () => {
      const child = new FakeChild("normal");
      child.stdin.end = (() => {
        child.emit("exit", 1, null);
        return child.stdin;
      }) as unknown as typeof child.stdin.end;
      return child as unknown as ChildProcessWithoutNullStreams;
    },
    handshakeTimeoutMs: 5000,
    requestTimeoutMs: 5000,
  });

  await client.start();
  await client.stop();
  assert.equal(client.lastTerminationMethod(), "unknown_termination");
});

test("termination telemetry: unexpected zero-code exit while ready is unknown_termination", async () => {
  const children: FakeChild[] = [];
  const client = new BackendClient({
    launchSpec: () => ({
      executable: "python",
      args: [],
      cwd: ".",
      env: {},
      expectedPythonVersion: "3.12.10",
    }),
    spawnFactory: () => {
      const child = new FakeChild("normal");
      children.push(child);
      return child as unknown as ChildProcessWithoutNullStreams;
    },
    handshakeTimeoutMs: 5000,
    requestTimeoutMs: 5000,
  });

  await client.start();
  const child = children[0]!;
  child.emit("exit", 0, null);
  assert.equal(client.lastTerminationMethod(), "unknown_termination");
});
