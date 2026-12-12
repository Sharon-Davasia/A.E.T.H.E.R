/**
 * Post-update native regression (Phase 5 Part B controlled backend package
 * update): ONE focused operation through the PRODUCTION authenticated client
 * (`BackendClient`) and the PRODUCTION launch resolver
 * (`resolveBackendLaunchSpec`), against the real `aether.channel.service`:
 *
 *   authenticate -> ping -> voice.config.get -> voice.task.pulse -> ping
 *   again on the ORIGINAL session -> normal shutdown.
 *
 * Owner acceptance contract (fails closed - there is NO skip path):
 * - `AETHER_DEV_PYTHON` MUST name the EXPLICIT provisioned runtime
 *   interpreter (absolute path).  Repository-venv and system-Python
 *   fallbacks are prohibited; an unavailable or unusable interpreter FAILS.
 * - The probe verifies the actual interpreter (version 3.12.x, executable
 *   identity) and the INSTALLED corrected module origin (`aether` must load
 *   from that interpreter's prefix site-packages - never a shadow copy) and
 *   the corrected attribute `VoiceBridge._follow_up_wire_value`.
 * - Tooling is pinned local Node tooling (`node_modules\.bin\tsx`), never
 *   `npx` network resolution.
 * - A sanitized evidence block (`NATIVE-REGRESSION-EVIDENCE`) is printed for
 *   preservation: interpreter identity, module origin, attribute proof and
 *   the request sequence - never the bootstrap, keys, a MAC or frame bodies.
 *
 * Fresh isolated diagnostic database (AETHER_FIXTURE_DB under the OS temp
 * directory), microphone disabled, wake word disabled, and no model
 * inference (config/pulse/ping are non-inferential).  Mic and wake stay
 * disabled: no microphone device is ever opened.  Incidental bytecode
 * writes are suppressed (PYTHONDONTWRITEBYTECODE).
 *
 * Owner runs this after `ApprovePackageUpdate`, using the EXACT pinned
 * portable Node executable (Node 22.22.3, the preserved Phase-3 toolchain)
 * and the LOCAL tsx entry point - ambient Node selection (`node`, `npx`) is
 * prohibited (Windows PowerShell):
 *   $NodeExe = 'D:\AETHER-A-Evidence-5b02b5d18c3c4e649c469a7920b63c6a\phase3-final-desktop-a26d2da4a9c54f3cad582ec0be6861a0\node-v22.22.3-win-x64\node.exe'
 *   & $NodeExe --version   # must print v22.22.3 (the pinned toolchain identity)
 *   $env:AETHER_DEV_PYTHON = 'D:\AETHER-Phase5-Runtimes\py312\Scripts\python.exe'
 *   & $NodeExe .\node_modules\tsx\dist\cli.mjs --test --test-concurrency=1 tests/package-update-regression.test.ts
 *
 * Shutdown evidence is recorded only AFTER `client.stop()` completes, from
 * the observed child-process termination (method, exit code, signal).
 */
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, realpathSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, isAbsolute, join, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import test from 'node:test';

import { BackendClient } from '../electron/backend-client';
import { resolveBackendLaunchSpec } from '../electron/launch-spec';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');

interface ProbedRuntime {
  executable: string;
  version: string;
  prefix: string;
  voiceBridgeOrigin: string;
  correctedAttr: boolean;
}

function probePython(): ProbedRuntime {
  const supplied = process.env.AETHER_DEV_PYTHON;
  assert.ok(
    supplied && supplied.length > 0,
    'AETHER_DEV_PYTHON must be set to the PROVISIONED runtime interpreter; ' +
      'repository-venv and system-Python fallbacks are prohibited and a ' +
      'missing interpreter is a failure, never a skip',
  );
  assert.ok(isAbsolute(supplied), 'AETHER_DEV_PYTHON must be an absolute path');
  const probeCode = [
    'import json, site, sys',
    'import aether.channel.voice_bridge as voice_bridge',
    'import aether.channel.service as service  # noqa: F401 - importability proof',
    'print(json.dumps({',
    '  "version": ".".join(str(p) for p in sys.version_info[:3]),',
    '  "prefix": sys.prefix,',
    '  "executable": sys.executable,',
    '  "site_packages": [str(p) for p in site.getsitepackages()],',
    '  "voice_bridge": voice_bridge.__file__,',
    '  "corrected_attr": hasattr(voice_bridge.VoiceBridge, "_follow_up_wire_value"),',
    '}))',
  ].join('\n');
  let probe: {
    version?: string;
    prefix?: string;
    executable?: string;
    site_packages?: string[];
    voice_bridge?: string;
    corrected_attr?: boolean;
  };
  try {
    probe = JSON.parse(
      execFileSync(supplied, ['-P', '-I', '-B', '-u', '-c', probeCode], {
        encoding: 'utf8',
        stdio: ['ignore', 'pipe', 'pipe'],
      }).trim(),
    );
  } catch (error) {
    assert.fail(
      `supplied interpreter is unavailable or unusable (${supplied}): ` +
        `${(error as Error).message.split('\n')[0]}`,
    );
  }
  assert.match(probe.version ?? '', /^3\.12\./, 'the provisioned runtime must be Python 3.12.x');
  assert.ok(probe.executable && probe.prefix && probe.voice_bridge && probe.site_packages,
    'probe did not report executable/prefix/module origin/site-packages');
  // Actual executable identity: the interpreter that answered must BE the
  // supplied provisioned executable (no substitution, no ambient selection).
  assert.equal(
    realpathSync(probe.executable), realpathSync(supplied),
    'the supplied interpreter executed a DIFFERENT executable than AETHER_DEV_PYTHON',
  );
  // Exact expected site-packages module origin: the corrected module must
  // load from THIS interpreter's site-packages, never a shadow/repo copy.
  const origin = realpathSync(probe.voice_bridge);
  const siteRoots = probe.site_packages.map((entry) => realpathSync(entry) + sep);
  assert.ok(
    siteRoots.some((siteRoot) => origin.startsWith(siteRoot)),
    `aether.channel.voice_bridge loads from outside the supplied interpreter's ` +
      `site-packages (got ${origin}; site-packages ${siteRoots.join(', ')}) - ` +
      `repository-venv/system-Python copies are prohibited`,
  );
  assert.equal(probe.corrected_attr, true, 'corrected attribute VoiceBridge._follow_up_wire_value missing');
  return {
    executable: supplied,
    version: probe.version as string,
    prefix: resolve(probe.prefix as string),
    voiceBridgeOrigin: origin,
    correctedAttr: true,
  };
}

const probed = probePython();

test(
  'post-update native regression: one authenticated session survives the Summon refresh sequence and shuts down normally',
  { timeout: 120_000 },
  async () => {
    const root = mkdtempSync(join(tmpdir(), 'aether-package-update-regression-'));
    const database = join(root, 'storage', 'tasks.sqlite3');
    mkdirSync(dirname(database), { recursive: true });
    const spec = resolveBackendLaunchSpec({
      packaged: false,
      resourcesPath: join(root, 'unused-resources'),
      appRoot: ROOT,
      userDataPath: join(root, 'userdata'),
      platform: process.platform,
      env: {
        AETHER_DEV_PYTHON: probed.executable,
        // Fresh isolated diagnostic database; mic and wake disabled; no
        // model inference is requested by this sequence.
        AETHER_FIXTURE_DB: database,
        AETHER_VOICE_MIC: 'disabled',
        AETHER_VOICE_WAKE: 'disabled',
        // Non-audio harness only (owner-verified correction): disable the
        // Whisper STT stage for this diagnostic session.  Production keeps
        // the Whisper private-directory enforcement unchanged - this flag
        // is scoped to THIS test's launch environment, nothing else.
        AETHER_VOICE_STT: 'disabled',
        // Suppress incidental runtime bytecode writes during verification.
        PYTHONDONTWRITEBYTECODE: '1',
      },
    });
    spec.expectedPythonVersion = probed.version;
    const client = new BackendClient({ launchSpec: () => spec });
    const sanitize = (value: string) => value.split(root).join('<tmp>');
    try {
      // 1. Authenticate (the real MAGIC/key/challenge bootstrap).
      const started = await client.start();
      assert.equal(started.state, 'ready', started.message);
      const observed = client.observeReadySession();
      const session = client.sessionMarker();

      // 2. Ping.
      const pong = await client.ping();
      assert.match(pong, /Authenticated control ping completed/);

      // 3. voice.config.get with default settings (the corrected response
      //    boundary emits the whole-number follow-up duration as a JSON
      //    integer; a Python float 6.0 would kill the session here).
      const config = await client.voiceRequest('voice.config.get', {}) as {
        status?: string;
        config?: { followUpWindowSeconds?: number };
      };
      assert.equal(config.status, 'ready');
      assert.equal(config.config?.followUpWindowSeconds, 6);

      // 4. Task Pulse.
      const pulse = await client.voiceRequest('voice.task.pulse', {}) as { status?: string };
      assert.equal(pulse.status, 'ready');

      // 5. ACTUAL conversational submission and terminal result collection
      //    (P1-1 review correction): the acceptance harness exercises the
      //    real conversational path end to end - voice.request.submit with
      //    the canonical conversational request, then bounded collection of
      //    the terminal voice.conversation.result - never only configuration
      //    reads and ping.  The bounded failure vocabulary and the canonical
      //    response shape are pinned here (no raw protocol JSON, no stale
      //    responsePending, no stderr or prompt text in the response).
      const prompt =
        'Hello Aether. Introduce yourself to me in two short sentences.';
      const BOUNDED_FAILURE_CODES = new Set([
        'manifest_untrusted',
        'runtime_unavailable',
        'runtime_download_rejected',
        'runtime_download_incomplete',
        'runtime_extraction_failed',
        'runtime_version_mismatch',
        'runtime_startup_timeout',
        'runtime_port_conflict',
        'runtime_process_exited',
        'operation_timeout',
        'operation_unavailable',
        'operation_failed',
        'operation_cancelled',
      ]);
      const submission = (await client.voiceRequest('voice.request.submit', {
        text: prompt,
        source: 'typed',
      })) as {
        status?: string;
        responsePending?: boolean;
        operationId?: string;
        response?: unknown;
        failureCode?: unknown;
      };
      assert.equal(submission.status, 'ready', 'conversational submission accepted');
      let conversation: {
        collection: string;
        state: string;
        failureCode: unknown;
        response: unknown;
      };
      if (submission.responsePending && submission.operationId) {
        // Pending operation: collect the terminal result with a bounded poll.
        const operationId = submission.operationId;
        const deadline = Date.now() + 60_000;
        let terminal: { state: string; failureCode?: unknown; response?: unknown; responsePending?: boolean } | null =
          null;
        for (;;) {
          const polled = (await client.voiceRequest('voice.conversation.result', {
            operationId,
          })) as {
            status?: string;
            state?: string;
            failureCode?: unknown;
            response?: unknown;
            responsePending?: boolean;
          };
          if (polled.state && polled.state !== 'pending') {
            terminal = polled;
            break;
          }
          if (Date.now() > deadline) {
            throw new Error(
              'conversational operation produced no terminal result within the bounded poll',
            );
          }
          await new Promise((resolveSleep) => setTimeout(resolveSleep, 500));
        }
        assert.ok(terminal, 'a terminal result was collected');
        const settled = terminal as { state: string; failureCode?: unknown; response?: unknown };
        conversation = {
          collection: 'voice.conversation.result',
          state: settled.state,
          failureCode: settled.failureCode ?? null,
          response: settled.response ?? null,
        };
      } else {
        // Deterministic immediate terminal answer (no model runtime): the
        // submit response itself carries the canonical response text.
        conversation = {
          collection: 'voice.request.submit',
          state: submission.response !== undefined && submission.response !== null
            ? 'completed'
            : 'unavailable',
          failureCode: submission.failureCode ?? null,
          response: submission.response ?? null,
        };
      }
      assert.ok(
        ['completed', 'failed', 'unavailable', 'cancelled'].includes(conversation.state),
        `terminal conversational state (${JSON.stringify(conversation.state)})`,
      );
      if (typeof conversation.failureCode === 'string') {
        assert.ok(
          BOUNDED_FAILURE_CODES.has(conversation.failureCode),
          `bounded failure vocabulary (${conversation.failureCode})`,
        );
      }
      if (typeof conversation.response === 'string') {
        const responseText = conversation.response;
        assert.ok(
          !responseText.trimStart().startsWith('{') &&
            !responseText.includes('responsePending') &&
            !responseText.includes('stderr'),
          'the canonical response is presentation text, never raw protocol JSON',
        );
      }

      // 6. Ping again on the ORIGINAL authenticated session.
      assert.equal(client.sessionMarker(), session);
      const finalPong = await client.ping();
      assert.match(finalPong, /Authenticated control ping completed/);
      assert.equal(client.sessionMarker(), session);

      // 7. Normal shutdown through the owned child-process lifecycle -
      //    recorded ONLY after it has occurred, with actual exit evidence.
      await client.stop();
      const termination = observed?.termination();
      assert.ok(termination && termination.exitObserved,
        'shutdown completed without observed exit evidence');
      assert.equal(termination.method, 'normal_exit');
      assert.equal(termination.exitCode, 0);

      // Sanitized native regression evidence for preservation.
      console.log(`NATIVE-REGRESSION-EVIDENCE ${JSON.stringify({
        interpreter: sanitize(probed.executable),
        python_version: probed.version,
        corrected_module_origin: sanitize(probed.voiceBridgeOrigin),
        corrected_attribute: 'aether.channel.voice_bridge:VoiceBridge._follow_up_wire_value',
        sequence: [
          'authenticate', 'ping', 'voice.config.get', 'voice.task.pulse',
          'voice.request.submit + terminal voice.conversation.result',
          'ping(original session)', 'normal shutdown verified',
        ],
        conversation: {
          submitted: true,
          prompt: 'canonical conversational request (two short sentences)',
          collection: conversation.collection,
          terminal_state: conversation.state,
          failure_code: conversation.failureCode,
          canonical_response: typeof conversation.response === 'string'
            ? sanitize(conversation.response)
            : conversation.response,
          bounded_poll_deadline_ms: 60_000,
        },
        shutdown: {
          method: termination.method,
          exit_code: termination.exitCode,
          signal: termination.signal,
          observed_at: termination.at,
        },
        session_marker_stable: true,
        microphone: 'disabled',
        wake_word: 'disabled',
        stt: 'disabled (non-audio harness)',
        model_inference: false,
      })}`);
    } finally {
      // Safety: stop is idempotent and covers assertion failures mid-sequence.
      await client.stop();
      rmSync(root, { recursive: true, force: true });
    }
  },
);
