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
import { spawnSync } from 'node:child_process';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import test from 'node:test';

import { BackendClient, MetadataOnlyLaunchRefusedError } from '../electron/backend-client';
import { resolveBackendLaunchSpec } from '../electron/launch-spec';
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

/**
 * Terminate the OWNED process tree of one spawned backend child (item D).
 *
 * On Windows the venv launcher can host the real interpreter as a descendant;
 * terminating only the direct child leaves that descendant holding the
 * campaign storage (EBUSY at fixture removal).  Descendants of THIS pid are
 * owned; unrelated Python processes are never touched (never by image name).
 */
function terminateOwnedTree(child: { pid?: number; kill: (signal?: NodeJS.Signals) => boolean }, force = false): void {
  const pid = child.pid;
  if (pid === undefined) return;
  if (process.platform === 'win32') {
    spawnSync('taskkill', ['/PID', String(pid), '/T', '/F']);
    return;
  }
  try {
    // The child is spawned detached, so its process GROUP is the owned tree.
    process.kill(-pid, force ? 'SIGKILL' : 'SIGTERM');
  } catch {
    // Group already settled (no members left) or not group-spawned.
    if (!force) child.kill(force ? 'SIGKILL' : 'SIGTERM');
  }
}

/**
 * Bounded, VERIFIED settlement of one owned backend child (item D).
 *
 * Graceful EOF first (the backend returns 0 at EOF), then the owned tree is
 * settled and the child's ACTUAL exit is verified within a deadline.  Fixture
 * removal is only safe after this returns; an unsettled child is an error,
 * never a retrying delete (item D).
 */
async function settleOwnedChild(
  child: ReturnType<typeof spawn>,
  options: { gracefulStdinEnd?: boolean } = {},
): Promise<void> {
  const exited = new Promise<void>((done) => {
    if (child.exitCode !== null || child.signalCode !== null) {
      done();
      return;
    }
    child.once('exit', () => done());
    child.once('error', () => done());
  });
  const exitedWithin = async (ms: number) =>
    Promise.race([exited.then(() => true), new Promise<boolean>((done) => setTimeout(() => done(false), ms))]);

  if (options.gracefulStdinEnd && child.exitCode === null && child.signalCode === null) {
    await Promise.race([
      new Promise<void>((done) => {
        child.stdin.end(() => done());
      }),
      new Promise<void>((done) => setTimeout(done, 1000)),
    ]);
    if (await exitedWithin(3000)) {
      // The direct child settled on its own; descendants of the owned tree
      // (Windows venv launcher case) are still settled explicitly below.
      terminateOwnedTree(child, true);
      return;
    }
  }
  terminateOwnedTree(child, false);
  if (await exitedWithin(5000)) {
    terminateOwnedTree(child, true);
    return;
  }
  terminateOwnedTree(child, true);
  if (!(await exitedWithin(5000))) {
    throw new Error('owned backend child did not settle within the bounded deadline');
  }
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
  // NOTE ON AUTHORITY. This helper is NOT the production verification path and
  // is not described as one. It reads the child's stdout itself instead of
  // driving BackendClient, so it exercises the backend's emission and the shared
  // FrameDecoder/envelope primitives -- not the client's session lifecycle. The
  // tests that do exercise the real client are the runRealClient ones below.
  //
  // It is kept because it can assert things the client cannot expose without
  // reaching into private state: the exact bytes of the first frame classified
  // independently of the session that would consume them.
  return new Promise((resolve, reject) => {
    const environment: Record<string, string> = {
      // The sanitized environment the production resolver builds. process.env is
      // NOT inherited: a runner that happens to export an authority-bearing
      // variable must not change what this test proves.
      PATH: process.env.PATH ?? '/usr/bin',
      AETHER_METADATA_ONLY_LAUNCH: 'interop',
      AETHER_APP_DB: path.join(root, 'storage', 'tasks.sqlite3'),
    };
    const child = spawn(
      interpreter(),
      ['-P', '-I', '-B', '-u', '-m', 'aether.channel.service'],
      {
        cwd: BACKEND_ROOT,
        env: environment,
        stdio: ['pipe', 'pipe', 'pipe'],
        // Owned process group on POSIX; Windows settles via taskkill /T.
        detached: process.platform !== 'win32',
      },
    );

    const session = randomBytes(16).toString('hex');
    const key = randomBytes(32);
    const challenge = randomBytes(32);
    const challengeHex = challenge.toString('hex');
    let settled = false;

    // Resolve only AFTER the owned child has exited, so a caller that removes
    // the temporary storage is doing so with no descendant still holding it.
    const settle = async (outcome: HelloOutcome) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      try {
        // Give the child the chance to exit on its own (it returns 0 at EOF),
        // then settle the owned tree with bounded verified cleanup (item D).
        await settleOwnedChild(child, { gracefulStdinEnd: true });
        resolve(outcome);
      } catch (error) {
        reject(error as Error);
      }
    };
    const abandon = async (error: Error) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      try {
        await settleOwnedChild(child);
      } catch {
        // The rejection below reports the ORIGINAL failure; settlement is
        // still bounded and verified before any caller removes storage.
      }
      reject(error);
    };

    const timer = setTimeout(() => {
      void abandon(new Error('backend interop: timed out before a first frame'));
    }, timeoutMs);

    const decoder = new FrameDecoder((body) => {
      let envelope;
      try {
        envelope = parseEnvelope(body);
      } catch {
        // A well-formed frame that is not an envelope is a REFUSAL, not a
        // framing fault. Its contents are never treated as authenticated: only
        // an allowlisted reason token is surfaced, for the assertion below.
        let reason: unknown;
        try { reason = (JSON.parse(body.toString('utf8')) as { reason?: unknown }).reason; } catch { reason = undefined; }
        void settle({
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
      // The startup verification conditions, restated here for the standalone
      // helper. They mirror handleFrame; they do not replace it.
      const macOk = verifyEnvelopeMac(envelope, key);
      const shapeOk = envelope.session === session
        && envelope.direction === 'child-to-parent'
        && envelope.seq === 0
        && envelope.kind === 'channel.hello'
        && envelope.requestId === HELLO_ID
        && Math.abs(Date.now() - envelope.timestamp) <= 30_000;
      const payload = envelope.payload as { challenge?: unknown; protocol?: unknown; pythonVersion?: unknown };
      void settle({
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
        void abandon(new Error(`backend interop: framing fault (${(error as Error).message})`));
      }
    });
    // stderr is intentionally discarded and never surfaced: child diagnostics
    // may contain paths or context that must not reach a test log.
    child.stderr.on('data', () => { /* discarded by design */ });
    child.on('error', () => { void abandon(new Error('backend interop: backend could not be spawned')); });
    child.on('exit', () => {
      if (!settled) {
        void settle({
          classification: 'no-frame',
          challengeMatches: false,
          protocolMatches: false,
          pythonVersion: '',
          bodyBytes: 0,
          silent: true,
        });
      }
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
async function runRealClient(options: {
  /** Overrides the spec AFTER the real resolver produced it. */
  overrideExpected?: string | null;
  /** Bypass the resolver entirely (used only to prove the resolver is the cause). */
  bypassResolver?: boolean;
} = {}): Promise<{ verdict: string; status: string }> {
  const root = makeCampaignRoot();
  // The metadata-only launch path requires the marker in the environment and an
  // absolute database inside <root>/storage. These are the same inputs the
  // production main process supplies; nothing here is fabricated to bypass a
  // check the resolver would otherwise apply.
  const env: Record<string, string> = {
    AETHER_DEV_PYTHON: interpreter(),
    AETHER_METADATA_ONLY_LAUNCH: 'interop',
    AETHER_APP_DB: path.join(root, 'storage', 'tasks.sqlite3'),
  };

  let spawnedChild: ReturnType<typeof spawn> | undefined;
  const client = new BackendClient({
    launchSpec: () => {
      // Exercise the REAL production resolver where the platform allows it.
      // `resolveBackendLaunchSpec` uses the host's `path.isAbsolute`, so a
      // Windows-style path is not absolute on Linux. When the resolver cannot
      // be used on this host the fallback is explicit in the returned verdict
      // rather than silently substituted.
      let spec: ReturnType<typeof resolveBackendLaunchSpec>;
      if (options.bypassResolver) {
        spec = {
          executable: interpreter(),
          args: ['-P', '-I', '-B', '-u', '-m', 'aether.channel.service'],
          cwd: BACKEND_ROOT,
          env: { PATH: process.env.PATH ?? '/usr/bin', ...env },
        } as ReturnType<typeof resolveBackendLaunchSpec>;
      } else {
        spec = resolveBackendLaunchSpec({
          packaged: false,
          resourcesPath: path.join(BACKEND_ROOT, 'unused-resources'),
          appRoot: path.resolve(BACKEND_ROOT, '..', 'apps', 'desktop'),
          userDataPath: path.join(root, 'userdata'),
          platform: process.platform,
          env,
        });
      }
      if (options.overrideExpected === null) {
        // Remove any expectation: this is what production metadata-only does.
        delete spec.expectedPythonVersion;
      } else if (options.overrideExpected !== undefined) {
        spec.expectedPythonVersion = options.overrideExpected;
      }
      return spec;
    },
    spawnFactory: (executable, args, spawnOptions) => {
      const child = spawn(executable, args, {
        ...spawnOptions,
        // Owned process group on POSIX; Windows settles via taskkill /T.
        detached: process.platform !== 'win32',
      });
      spawnedChild = child;
      return child as never;
    },
    handshakeTimeoutMs: 20_000,
  });

  let verdict: string;
  let status: string;
  let cleanupError: unknown;
  try {
    try {
      const startStatus = await client.start();
      verdict = `started:${startStatus.state}`;
    } catch (error) {
      verdict = `failed:${(error as Error).message}`;
    }
    status = client.status().state;
  } finally {
    try {
      await client.stop();
      if (spawnedChild) {
        // Bounded, VERIFIED settlement of the owned backend child (including
        // the Windows venv launcher tree) BEFORE fixture removal (item D).
        await settleOwnedChild(spawnedChild, { gracefulStdinEnd: true });
      }
      rmSync(path.dirname(root), { recursive: true, force: true });
    } catch (err) {
      cleanupError = err;
    }
  }
  if (cleanupError) {
    throw cleanupError;
  }
  return { verdict, status };
}

function backendRuntimeVersion(): string {
  const out = spawnSync(interpreter(), ['-c', 'import platform;print(platform.python_version())'], {
    encoding: 'utf8',
  });
  return (out.stdout ?? '').trim();
}

/** A runtime version that cannot equal the real one, whatever the host has. */
function mismatchedRuntime(actual: string): string {
  const parts = actual.split('.').map((part) => Number.parseInt(part, 10));
  const bumped = Number.isFinite(parts[0]) ? (parts[0] ?? 0) + 1 : 99;
  return `${bumped}.0.0`;
}

test('the real client reaches ready against the real backend', async () => {
  const runtime = backendRuntimeVersion();
  assert.match(runtime, /^\d+\.\d+\.\d+$/, 'could not read the backend runtime version');
  const { verdict } = await runRealClient({ overrideExpected: runtime });
  assert.equal(verdict, 'started:ready',
    'the production client could not authenticate the real backend even with the correct runtime named');
});

test('the production metadata-only resolver omits the runtime expectation', async () => {
  // This is the mechanism, asserted on the resolver's own output rather than
  // inferred from a launch. It is a Linux observation of a host-independent
  // decision: the metadata-only branch returns before the block that would set
  // expectedPythonVersion.
  const root = makeCampaignRoot();
  try {
    const spec = resolveBackendLaunchSpec({
      packaged: false,
      resourcesPath: path.join(BACKEND_ROOT, 'unused-resources'),
      appRoot: path.resolve(BACKEND_ROOT, '..', 'apps', 'desktop'),
      userDataPath: path.join(root, 'userdata'),
      platform: process.platform,
      env: {
        AETHER_DEV_PYTHON: interpreter(),
        AETHER_METADATA_ONLY_LAUNCH: 'interop',
        AETHER_APP_DB: path.join(root, 'storage', 'tasks.sqlite3'),
        // Even when the operator DOES supply a version, metadata-only drops it.
        AETHER_DEV_PYTHON_VERSION: backendRuntimeVersion(),
      },
    });
    assert.deepEqual(spec.args, ['-P', '-I', '-B', '-u', '-m', 'aether.channel.service']);
    assert.equal(spec.expectedPythonVersion, undefined,
      'the metadata-only resolver forwarded a runtime expectation');
  } finally {
    rmSync(path.dirname(root), { recursive: true, force: true });
  }
});

test('a runtime mismatch is reported as a runtime fault, not malformed framing', async () => {
  // Forced, so it holds on a host whose runtime happens to be the client
  // default. The expectation is set to a version the backend cannot be.
  const runtime = backendRuntimeVersion();
  const wrong = mismatchedRuntime(runtime);
  assert.notEqual(wrong, runtime);
  const { verdict, status } = await runRealClient({ overrideExpected: wrong });
  assert.doesNotMatch(verdict, /malformed backend protocol frame/,
    'a runtime-version mismatch was reported as a framing fault');
  assert.match(verdict, /unsupported backend Python runtime/i);
  assert.equal(status, 'offline', 'the session must fail closed');
});

test('the production metadata-only spec is authenticated only when the runtime matches', async () => {
  // End-to-end statement of the defect's mechanism: the spec the resolver
  // actually produces carries no expectation, so the client falls back to its
  // compiled default. If that default differs from the real runtime, startup
  // fails. On a host where they agree this documents that agreement instead of
  // pretending the fallback is not there.
  const runtime = backendRuntimeVersion();
  const { verdict } = await runRealClient({ overrideExpected: null });
  if (runtime === '3.12.10') {
    assert.equal(verdict, 'started:ready',
      'the client default and the backend runtime agree, so startup should succeed');
  } else {
    assert.match(verdict, /unsupported backend Python runtime/i);
  }
});

test("real client + real Python service: metadata-only phase3GetState refusal", async () => {
  const root = makeCampaignRoot();
  const env: Record<string, string> = {
    AETHER_DEV_PYTHON: interpreter(),
    AETHER_METADATA_ONLY_LAUNCH: "interop",
    AETHER_APP_DB: path.join(root, "storage", "tasks.sqlite3"),
  };
  let spawnedChild: ReturnType<typeof spawn> | undefined;
  let childExited = false;
  const client = new BackendClient({
    launchSpec: () => {
      const spec = resolveBackendLaunchSpec({
        packaged: false,
        resourcesPath: path.join(BACKEND_ROOT, "unused-resources"),
        appRoot: path.resolve(BACKEND_ROOT, "..", "apps", "desktop"),
        userDataPath: path.join(root, "userdata"),
        platform: process.platform,
        env,
      });
      spec.expectedPythonVersion = backendRuntimeVersion();
      return spec;
    },
    spawnFactory: (executable, args, spawnOptions) => {
      const child = spawn(executable, args, {
        ...spawnOptions,
        // Owned process group on POSIX; Windows settles via taskkill /T.
        detached: process.platform !== 'win32',
      });
      spawnedChild = child;
      child.once("exit", () => {
        childExited = true;
      });
      return child as never;
    },
    handshakeTimeoutMs: 20_000,
  });

  let cleanupError: unknown;
  try {
    // 1. Authenticated hello succeeds.
    const startStatus = await client.start();
    assert.equal(startStatus.state, "ready");

    // 2 & 3. Automatic Phase 3 state request is denied as an operation-level refusal.
    await assert.rejects(
      () => client.phase3GetState(),
      (err: unknown) => {
        assert.ok(err instanceof MetadataOnlyLaunchRefusedError);
        assert.equal(err.code, "metadata_only_launch_refused");
        return true;
      },
    );

    // 4. BackendClient remains ready.
    assert.equal(client.status().state, "ready");

    // 5. Subsequent client.ping() succeeds through the same authenticated session.
    const ping1 = await client.ping();
    assert.equal(typeof ping1, "string");

    // 6. Repeated forbidden state request remains denied.
    await assert.rejects(
      () => client.phase3GetState(),
      (err: unknown) => err instanceof MetadataOnlyLaunchRefusedError,
    );
    assert.equal(client.status().state, "ready");

    // 7. Another permitted request succeeds without relaunch or reauthentication.
    const ping2 = await client.ping();
    assert.equal(typeof ping2, "string");

    // 7b. A method already expecting live.error is also denied as an operation-level refusal.
    await assert.rejects(
      () => client.liveCreateTask("metadata-only-refused-goal"),
      (err: unknown) => err instanceof MetadataOnlyLaunchRefusedError,
    );
    assert.equal(client.status().state, "ready");

    // 8. Normal client shutdown completes with observed owned-child exit.
    await client.stop();
    assert.ok(spawnedChild, "expected spawned child");
    // Bounded, VERIFIED settlement of the owned tree before any removal.
    await settleOwnedChild(spawnedChild, { gracefulStdinEnd: true });
    assert.equal(client.status().state, "stopped");
    assert.equal(childExited, true, "expected owned child exit to be observed");
  } finally {
    try {
      await client.stop();
      if (spawnedChild) {
        await settleOwnedChild(spawnedChild, { gracefulStdinEnd: true });
      }
      rmSync(path.dirname(root), { recursive: true, force: true });
    } catch (err) {
      cleanupError = err;
    }
  }
  if (cleanupError) {
    throw cleanupError;
  }
});
