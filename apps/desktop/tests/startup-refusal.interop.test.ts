/**
 * Cross-language startup regression: the REAL Python backend child, spoken to by
 * the REAL TypeScript client verification path.
 *
 * Why this file exists
 * --------------------
 * The owner's native campaign reported "malformed backend protocol frame" for a
 * startup that, in a standalone harness, produced a correctly authenticated
 * hello. Those two facts are not in conflict, and neither of them locates the
 * fault: the standalone harness reads stdout itself, while Electron reads it
 * through `BackendClient`. This test closes that gap by spawning the actual
 * `aether.channel.service` module and driving it through the actual client.
 *
 * Nothing here is mocked on either side:
 *   - the backend is `python -P -I -B -u -m aether.channel.service`, the same
 *     argument vector `resolveBackendLaunchSpec` builds;
 *   - the bootstrap is the real MAGIC | session | key | challenge | gesture key
 *     layout, written to the child's stdin exactly as `BackendClient` writes it;
 *   - the verification is `FrameDecoder` -> `parseEnvelope` -> `verifyEnvelopeMac`
 *     -> challenge/protocol/pythonVersion checks, the client's own code path.
 *
 * The only thing that is synthetic is the storage: a disposable campaign root
 * under the OS temp directory, named so it satisfies the metadata-only contract,
 * with credentials generated per run. No owner path, no real database, and no
 * production protocol implementation is replaced by a duplicate verifier.
 *
 * Privacy: this test never prints the bootstrap, the keys, the challenge, a MAC,
 * a raw frame body, or backend stderr. Failures report a classification token
 * and a byte count.
 */

import assert from 'node:assert/strict';
import { spawn, spawnSync } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { chmodSync, mkdtempSync, mkdirSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import test from 'node:test';

import { BackendClient } from '../electron/backend-client';
import {
  FrameDecoder, parseEnvelope, PROTOCOL_VERSION, verifyEnvelopeMac,
} from '../shared/channel';

const MAGIC = Buffer.from([0x41, 0x45, 0x54, 0x48, 0x52, 0x31, 0x00, 0x01]);
const HELLO_ID = '00000000-0000-4000-8000-000000000000';
const METADATA_ONLY_MARKER = 'AETHER-Phase2-MetadataOnly-';

/** Repository-relative backend root, resolved from this test file's location. */
const BACKEND_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..', '..', 'backend');

/**
 * The interpreter that carries the backend package.
 *
 * Production passes an absolute interpreter path (packaged: resources/backend/
 * python; development: AETHER_DEV_PYTHON). The launch also runs `-P -I`, so the
 * interpreter cannot rely on the working directory for imports -- whatever
 * binary is chosen has to already resolve `aether`. The repository's backend
 * virtualenv does that through its editable-install path hook, which makes it
 * the closest available stand-in for the shipped runtime.
 */
function interpreter(): string {
  const configured = process.env.AETHER_DEV_PYTHON;
  if (configured && path.isAbsolute(configured)) return configured;
  return path.join(BACKEND_ROOT, '.venv', 'bin', 'python');
}

interface HelloOutcome {
  /** Classification token. Never a raw message, never protocol bytes. */
  classification: string;
  /** Whether the payload echoed this session's challenge. */
  challengeMatches: boolean;
  /** Whether the payload named the expected protocol version. */
  protocolMatches: boolean;
  /** The declared runtime, compared by the caller -- not asserted here. */
  pythonVersion: string;
  /** Size of the frame body, for reporting without disclosing it. */
  bodyBytes: number;
  /** The reason token, when the backend refused before hello. */
  refusalReason?: string;
  /** True when the child exited having written nothing at all. */
  silent: boolean;
}

/**
 * A disposable campaign root that satisfies the metadata-only layout contract:
 * the directory carries the marker, and the database lives in `<root>/storage`.
 * Getting this wrong is not cosmetic -- the backend refuses the launch, which is
 * how the first version of this test failed.
 */
function makeCampaignRoot(): string {
  const base = mkdtempSync(path.join(tmpdir(), 'aether-startup-interop-'));
  const root = path.join(base, `${METADATA_ONLY_MARKER}interop-${randomBytes(4).toString('hex')}`);
  const storage = path.join(root, 'storage');
  mkdirSync(storage, { recursive: true });
  // The application store refuses a database directory that is not owner-only.
  // mkdtemp already gives the parent 0700; make the campaign tree say the same
  // thing rather than inheriting whatever umask the runner happens to carry.
  chmodSync(base, 0o700);
  chmodSync(root, 0o700);
  chmodSync(storage, 0o700);
  return root;
}

/**
 * Spawn the real backend and classify its first frame the way the client does.
 *
 * `useStorage` selects which backend gate the run exercises:
 *   - true  -> a campaign root that is empty, so startup proceeds;
 *   - false -> a root that already contains a file, so the freshness gate
 *              refuses before hello. This is the refusal the native run hit.
 */
function observeBackend(root: string, timeoutMs = 20_000): Promise<HelloOutcome> {
  return new Promise((resolve, reject) => {
    const child = spawn(
      interpreter(),
      ['-P', '-I', '-B', '-u', '-m', 'aether.channel.service'],
      {
        cwd: BACKEND_ROOT,
        env: {
          ...process.env,
          // The sanitized environment the production resolver builds: no
          // authority-bearing variables, just the marker and an absolute DB.
          AETHER_METADATA_ONLY_LAUNCH: 'interop',
          AETHER_APP_DB: path.join(root, 'storage', 'tasks.sqlite3'),
        },
        stdio: ['pipe', 'pipe', 'pipe'],
      },
    );

    const session = randomBytes(16).toString('hex');
    const key = randomBytes(32);
    const challenge = randomBytes(32);
    const challengeHex = challenge.toString('hex');
    let settled = false;

    const settle = (outcome: HelloOutcome) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      child.kill();
      resolve(outcome);
    };
    const fail = (error: Error) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      child.kill();
      reject(error);
    };

    const timer = setTimeout(
      () => fail(new Error('backend interop: timed out before a first frame')),
      timeoutMs,
    );

    const decoder = new FrameDecoder((body) => {
      // This is the client's decode path, not a bespoke parser.
      let envelope;
      try {
        envelope = parseEnvelope(body);
      } catch {
        // A well-formed frame that is not an envelope is a REFUSAL, not a
        // framing fault. Say that, and name the allowlisted reason token only
        // if it matches the shape the backend actually emits.
        let reason: unknown;
        try { reason = (JSON.parse(body.toString('utf8')) as { reason?: unknown }).reason; } catch { reason = undefined; }
        settle({
          classification: 'pre-hello-refusal',
          challengeMatches: false,
          protocolMatches: false,
          pythonVersion: '',
          bodyBytes: body.length,
          refusalReason: typeof reason === 'string' && /^[a-z][a-z0-9_.-]{0,63}$/.test(reason) ? reason : undefined,
          silent: false,
        });
        return;
      }
      // From here this is the client's own startup verification, in order.
      const macOk = verifyEnvelopeMac(envelope, key);
      const shapeOk = envelope.session === session
        && envelope.direction === 'child-to-parent'
        && envelope.seq === 0
        && envelope.kind === 'channel.hello'
        && envelope.requestId === HELLO_ID
        && Math.abs(Date.now() - envelope.timestamp) <= 30_000;
      const payload = envelope.payload as { challenge?: unknown; protocol?: unknown; pythonVersion?: unknown };
      settle({
        classification: macOk && shapeOk ? 'authenticated-hello' : 'hello-rejected',
        challengeMatches: payload?.challenge === challengeHex,
        protocolMatches: payload?.protocol === PROTOCOL_VERSION,
        pythonVersion: typeof payload?.pythonVersion === 'string' ? payload.pythonVersion : '',
        bodyBytes: body.length,
        silent: false,
      });
    });

    child.stdout.on('data', (chunk: Buffer) => {
      try { decoder.push(Buffer.from(chunk)); } catch (error) {
        fail(new Error(`backend interop: framing fault (${(error as Error).message})`));
      }
    });
    // stderr is intentionally discarded and never surfaced: child diagnostics
    // may contain paths or context that must not reach a test log.
    child.stderr.on('data', () => { /* discarded by design */ });
    child.on('error', () => fail(new Error('backend interop: backend could not be spawned')));
    child.on('exit', () => {
      if (!settled) settle({
        classification: 'no-frame',
        challengeMatches: false,
        protocolMatches: false,
        pythonVersion: '',
        bodyBytes: 0,
        silent: true,
      });
    });

    const bootstrap = Buffer.concat([
      MAGIC, Buffer.from(session, 'hex'), key, challenge, randomBytes(32),
    ]);
    child.stdin.write(bootstrap, () => bootstrap.fill(0));
  });
}

test('the real backend authenticates through the client verification path', async () => {
  const root = makeCampaignRoot();
  try {
    const outcome = await observeBackend(root);
    assert.equal(outcome.classification, 'authenticated-hello',
      `first frame was classified ${outcome.classification} (${outcome.bodyBytes} bytes)`);
    assert.equal(outcome.challengeMatches, true, 'the hello did not echo this session challenge');
    assert.equal(outcome.protocolMatches, true, 'the hello did not name the expected protocol');
    assert.match(outcome.pythonVersion, /^\d+\.\d+\.\d+$/, 'the hello did not carry a runtime version');
  } finally {
    rmSync(path.dirname(root), { recursive: true, force: true });
  }
});

test('a backend refusal arrives as a well-formed frame, not a framing fault', async () => {
  // A campaign root that already holds a file: the freshness gate refuses
  // before hello. Reaching this branch at all proves the refusal frame parses
  // as JSON with a length header -- i.e. the framing is sound and the fault the
  // native client reported was a MISCLASSIFICATION, not corruption.
  const root = makeCampaignRoot();
  try {
    const { writeFileSync } = await import('node:fs');
    writeFileSync(path.join(root, 'storage', 'prior-artifact.sqlite3'), 'prior');
    const outcome = await observeBackend(root);
    assert.notEqual(outcome.classification, 'no-frame',
      'the backend refused without emitting a frame at all');
    assert.equal(outcome.classification, 'pre-hello-refusal',
      `expected a pre-hello refusal, got ${outcome.classification}`);
    assert.equal(outcome.refusalReason, 'campaign_storage_already_used');
    // The frame satisfied the 2..64KiB framing bounds, so an implementation
    // that reported it as malformed framing was describing the wrong fault.
    assert.ok(outcome.bodyBytes >= 2 && outcome.bodyBytes <= 64 * 1024);
  } finally {
    rmSync(path.dirname(root), { recursive: true, force: true });
  }
});

/**
 * Drive the REAL BackendClient against the REAL backend.
 *
 * This is the pairing that matters and that neither existing suite covers: the
 * lifecycle unit tests use a FakeChild, and the standalone campaign harness
 * reads stdout itself. Only here does the production client's own decoder,
 * envelope parser, MAC check, challenge check and runtime check run against a
 * process that emits real bytes.
 */
async function runRealClient(expected?: string): Promise<{ verdict: string; status: string }> {
  const root = makeCampaignRoot();
  const client = new BackendClient({
    launchSpec: () => ({
      executable: interpreter(),
      args: ['-P', '-I', '-B', '-u', '-m', 'aether.channel.service'],
      cwd: BACKEND_ROOT,
      env: {
        PATH: process.env.PATH ?? '/usr/bin',
        AETHER_METADATA_ONLY_LAUNCH: 'interop',
        AETHER_APP_DB: path.join(root, 'storage', 'tasks.sqlite3'),
      },
      ...(expected ? { expectedPythonVersion: expected } : {}),
    }),
    spawnFactory: (executable, args, options) => spawn(executable, args, options) as never,
    handshakeTimeoutMs: 20_000,
    ...(expected ? { expectedPythonVersion: expected } : {}),
  });
  let verdict: string;
  try {
    const status = await client.start();
    verdict = `started:${status.state}`;
  } catch (error) {
    verdict = `failed:${(error as Error).message}`;
  }
  const status = client.status().state;
  await client.stop().catch(() => undefined);
  rmSync(path.dirname(root), { recursive: true, force: true });
  return { verdict, status };
}

function backendRuntimeVersion(): string {
  const out = spawnSync(interpreter(), ['-c', 'import platform;print(platform.python_version())'], {
    encoding: 'utf8',
  });
  return (out.stdout ?? '').trim();
}

test('the real client reaches ready against the real backend', async () => {
  const runtime = backendRuntimeVersion();
  assert.match(runtime, /^\d+\.\d+\.\d+$/, 'could not read the backend runtime version');
  const { verdict } = await runRealClient(runtime);
  assert.equal(verdict, 'started:ready',
    'the production client could not authenticate the real backend even with the correct runtime named');
});

test('a runtime mismatch is not a framing fault', { todo: 'production fix not authorized; see the note below' }, async () => {
  // DEMONSTRATED DEFECT, pinned rather than hidden.
  //
  // `resolveBackendLaunchSpec` deliberately does not forward
  // `expectedPythonVersion` for a metadata-only launch (launch-spec.ts, the
  // comment above the metadata-only early return). The client then falls back
  // to its hardcoded default of '3.12.10' and compares that constant against
  // the runtime's own `platform.python_version()`. When the two disagree the
  // hello is rejected -- correctly, since the runtime check failed -- but the
  // rejection is thrown from inside the callback that `FrameDecoder.push()`
  // calls, and `bindChildEvents` wraps push and callback in ONE catch. The
  // mismatch is therefore reported as "malformed backend protocol frame".
  //
  // Measured here, not inferred: with a runtime other than 3.12.10 the real
  // client fails against the real backend with exactly that message, and the
  // same client succeeds against the same backend when the correct version is
  // named. The message is what the owner's native campaign reported.
  const runtime = backendRuntimeVersion();
  const { verdict } = await runRealClient(undefined);
  if (runtime === '3.12.10') return; // the default is correct for this runtime
  assert.doesNotMatch(verdict, /malformed backend protocol frame/,
    'a runtime-version mismatch was reported as a framing fault');
  assert.match(verdict, /unsupported backend Python runtime|runtime/);
});
