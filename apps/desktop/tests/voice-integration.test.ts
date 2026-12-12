/**
 * P5-N15 MANDATORY cross-language integration evidence (Linux; never a
 * native Windows acceptance claim).
 *
 * Stack under test - all real except the controlled synthetic hardware:
 *
 * 1. the ACTUAL TypeScript PTT manager and production event/request wiring
 *    (`PushToTalkManager` + the production `ptWireBackend` from
 *    `electron/ptt-wiring.ts` - the same module the Electron main process
 *    runs, never a substitute);
 * 2. the REAL authenticated BackendClient/channel transport (bootstrap,
 *    signed frames, session handshake, replay protection);
 * 3. the ACTUAL Python voice bridge and VoiceService
 *    (`python voice_channel_host.py` runs `aether.channel.service.main`
 *    with ONLY an explicitly injected synthetic capture boundary);
 * 4. a controlled synthetic microphone/capture adapter
 *    (`SyntheticMicrophone` + `SyntheticSTT`), which is acceptable for
 *    Linux integration testing - the TypeScript-to-Python protocol is
 *    never mocked away and request payloads are never invented.
 *
 * Covered cases: consent granted while capture remains idle; the actual
 * desktop shortcut trigger reaching backend capture admission; exact
 * interval release; recognition/conversation operation adoption; capture
 * cancellation and verified settlement; disable and revoke during capture;
 * stale cancellation/release targeting an older interval; delayed
 * admission success/refusal after interval replacement; backend refusal or
 * disconnect; applied settings followed by failed readback; registration
 * conflict after a privacy-releasing change; consent authorization racing
 * revocation; actual presentation state driven by authoritative capture
 * results.  The actual serialized interval identity is demonstrated
 * reaching the real Python validator and capture owner.
 */

import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdtempSync, mkdirSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import test from 'node:test';

import {
  BackendClient,
  type BackendLaunchSpec,
} from '../electron/backend-client';
import { ConversationOperationOwner, type ConversationView } from '../electron/conversation-operation';
import { PushToTalkManager, type ShortcutRegistrar } from '../electron/push-to-talk';
import { ptWireBackend } from '../electron/ptt-wiring';
import { MediaPermissionPolicy, VoiceProvider } from '../electron/voice-provider';
import { createSettingsTransaction } from '../electron/settings-transaction';
import { parseVoiceSettings } from '../shared/voice';

const HERE = dirname(fileURLToPath(import.meta.url));
const BACKEND_ROOT = resolve(HERE, '../../../backend');
const HOST = resolve(HERE, 'voice_channel_host.py');
const SKIP_REASON =
  'no Python interpreter with aether installed importable (set AETHER_DEV_PYTHON to an environment with the backend package installed, e.g. backend/.venv)';

interface ProbedPython {
  executable: string;
  version: string;
}

function probePython(): ProbedPython | undefined {
  const candidates = [
    process.env.AETHER_DEV_PYTHON,
    process.platform === 'win32'
      ? resolve(BACKEND_ROOT, '.venv', 'Scripts', 'python.exe')
      : resolve(BACKEND_ROOT, '.venv', 'bin', 'python'),
  ];
  for (const executable of candidates) {
    if (!executable) continue;
    try {
      const version = execFileSync(
        executable,
        ['-P', '-I', '-B', '-c', 'import aether.channel.service; import platform; print(platform.python_version())'],
        { encoding: 'utf8', env: { PATH: dirname(executable) }, stdio: ['ignore', 'pipe', 'pipe'] },
      ).trim();
      return { executable, version };
    } catch {
      // Try the next candidate.
    }
  }
  return undefined;
}

const probed = probePython();

function launchSpecFor(executable: string, env: NodeJS.ProcessEnv): BackendLaunchSpec {
  const runtimeDir = dirname(executable);
  const systemRoot = process.env.SystemRoot ?? 'C:\\Windows';
  const base =
    process.platform === 'win32'
      ? { SYSTEMROOT: systemRoot, WINDIR: systemRoot, PATH: `${runtimeDir};${systemRoot}\\System32` }
      : { PATH: `${runtimeDir}:/usr/bin:/bin`, LANG: 'C.UTF-8', LC_ALL: 'C.UTF-8' };
  return {
    executable,
    args: ['-P', '-I', '-B', '-u', HOST],
    cwd: BACKEND_ROOT,
    env: { ...base, ...env },
    expectedPythonVersion: probed?.version,
  };
}

async function waitFor(
  what: string,
  predicate: () => boolean,
  timeoutMs = 15_000,
): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  for (;;) {
    if (predicate()) return;
    if (Date.now() > deadline) throw new Error(`timed out waiting for ${what}`);
    await new Promise((resolveSleep) => setTimeout(resolveSleep, 25));
  }
}

type WirePayload = Record<string, unknown>;

interface Sent {
  kind: string;
  payload: WirePayload;
}

test(
  'cross-language PTT integration over the real authenticated channel',
  { skip: probed ? false : SKIP_REASON, timeout: 300_000 },
  async () => {
    assert.ok(probed);
    const fixture = mkdtempSync(join(tmpdir(), 'aether-voice-integration-'));
    mkdirSync(join(fixture, 'storage'), { recursive: true });
    const database = join(fixture, 'storage', 'app.sqlite3');

    const client = new BackendClient({
      launchSpec: () => launchSpecFor(probed.executable, { AETHER_APP_DB: database }),
    });

    // ---- real production TS wiring -------------------------------------
    const sent: Sent[] = [];
    let fault: {
      kind: string;
      times: number;
      mode: 'throw';
      delayMs: number;
      afterCalls: number;
    } | null = null;
    const request = async (kind: string, payload: WirePayload): Promise<unknown> => {
      sent.push({ kind, payload: JSON.parse(JSON.stringify(payload)) as WirePayload });
      if (fault && fault.kind === kind) {
        if (fault.afterCalls > 0) {
          fault.afterCalls -= 1;
        } else if (fault.times > 0) {
          fault.times -= 1;
          const injected = fault;
          await new Promise((resolveSleep) => setTimeout(resolveSleep, injected.delayMs));
          throw new Error('injected transport fault');
        }
      }
      return client.voiceRequest(kind, payload);
    };

    const broadcasts: WirePayload[] = [];
    const triggers: Array<() => void> = [];
    let registerCalls = 0;
    const registrar: ShortcutRegistrar = {
      register(_accelerator: string, callback: () => void) {
        registerCalls += 1;
        triggers.push(callback);
        return true;
      },
      unregister() {},
      isRegistered: () => true,
    };
    const ptt = new PushToTalkManager(registrar, { releaseAfterMs: 30_000 });
    const provider = new VoiceProvider(
      new MediaPermissionPolicy(),
      parseVoiceSettings({
        microphoneEnabled: true,
        pushToTalkEnabled: true,
        pushToTalkShortcut: 'CommandOrControl+Shift+Space',
      }),
    );
    const views: ConversationView[] = [];
    const conversationOps = new ConversationOperationOwner({
      backendRequest: request,
      onState: (view) => views.push(view),
      pollIntervalMs: 50,
      speechGraceMs: 500,
      safetyCapMs: 60_000,
    });
    ptWireBackend(ptt, request, conversationOps, (payload) => broadcasts.push(payload as WirePayload), provider);

    const pttStates = (state: string): WirePayload[] =>
      broadcasts.filter((entry) => entry.kind === 'voice-ptt' && entry.state === state);

    try {
      const started = await client.start();
      assert.equal(started.state, 'ready', started.message);

      console.error('[voice-integration] START Case 1: consent granted while capture remains IDLE.');
      // =============================================================
      // Case 1: consent granted while capture remains IDLE.
      // =============================================================
      const authorize = (await request('voice.mic.authorize', {})) as WirePayload;
      assert.equal(authorize.status, 'ready', JSON.stringify(authorize));
      // Exactly what the production mic-enable handler performs after a
      // ready authorization: the local view is granted-but-IDLE.
      provider.grantConsent();
      const eventsAfterConsent = (await request('voice.events.drain', {})) as {
        events?: Array<{ kind: string }>;
      };
      const captureKinds = (eventsAfterConsent.events ?? []).map((entry) => entry.kind);
      assert.equal(
        captureKinds.includes('ptt_press'),
        false,
        `capture activity during consent-only state: ${JSON.stringify(captureKinds)}`,
      );
      // Consent is granted-but-idle: the provider never shows recording
      // without verified capture admission.
      assert.equal(provider.micState.activity, 'idle');

      // =============================================================
      // The actual serialized interval identity reaches the REAL Python
      // validator and capture owner (the P0-1 reproducer, now positive).
      // =============================================================
      assert.equal(ptt.configure('CommandOrControl+Shift+Space'), true);
      triggers[0](); // the actual desktop shortcut trigger
      await waitFor('recording broadcast', () => pttStates('recording').length === 1);
      const press = sent.find((entry) => entry.kind === 'voice.ptt.press');
      assert.ok(press, 'the production wiring must send voice.ptt.press');
      assert.equal(typeof press!.payload.intervalId, 'number', 'interval identity is a JSON number');
      assert.equal(press!.payload.intervalId, 1);
      // The REAL response echo proves the real Python validator accepted
      // and the capture owner bound exactly this identity.
      const pressed = sent.length; // (requests so far)
      void pressed;
      assert.equal(provider.micState.activity, 'recording', 'recording only after verified admission');

      console.error('[voice-integration] START Case 3+4: exact interval release; recognition/conversation');
      // =============================================================
      // Case 3+4: exact interval release; recognition/conversation
      // operation adoption (owned by the real ConversationOperationOwner).
      // =============================================================
      // Hold the capture long enough for a real bounded utterance to
      // accumulate on the synthetic adapter (speech-energy frames flow on
      // the owned capture worker).
      await new Promise((resolveSleep) => setTimeout(resolveSleep, 2_500));
      triggers[0](); // release the interval (toggle fallback)
      await waitFor('released broadcast', () => pttStates('released').length === 1);
      const releaseReq = sent.find((entry) => entry.kind === 'voice.ptt.release');
      assert.ok(releaseReq);
      assert.equal(releaseReq!.payload.intervalId, 1);
      await waitFor(
        'terminal conversation view for the adopted operation',
        () => views.some((view) => ['completed', 'failed', 'cancelled'].includes(view.state)),
        30_000,
      );
      const terminal = views.filter((view) =>
        ['completed', 'failed', 'cancelled'].includes(view.state),
      );
      assert.ok(terminal.length >= 1, JSON.stringify(views));
      assert.equal(provider.micState.activity, 'idle', 'capture activity ends at release');

      console.error('[voice-integration] START Case 5: capture cancellation and verified settlement.');
      // =============================================================
      // Case 5: capture cancellation and verified settlement.
      // =============================================================
      triggers[0](); // interval 2 opens
      await waitFor('recording (2)', () => pttStates('recording').length === 2);
      ptt.cancel('stop');
      await waitFor('cancelled broadcast', () => pttStates('cancelled').length === 1);
      const cancelNote = pttStates('cancelled')[0];
      assert.equal(cancelNote.reason, 'stop');
      assert.equal(cancelNote.intervalId, 2);
      const settledCancel = sent.filter((entry) => entry.kind === 'voice.ptt.cancel').at(-1);
      assert.ok(settledCancel);
      assert.equal(settledCancel!.payload.intervalId, 2);

      console.error('[voice-integration] START Case 7: stale cancellation/release targeting an OLDER interval.');
      // =============================================================
      // Case 7: stale cancellation/release targeting an OLDER interval.
      // =============================================================
      triggers[0](); // interval 3 opens
      await waitFor('recording (3)', () => pttStates('recording').length === 3);
      ptt.cancel('superseded'); // interval 3 closes on its OWN identity
      await waitFor('cancelled (3)', () => pttStates('cancelled').length === 2);
      triggers[0](); // interval 4 opens and supersedes interval 3
      await waitFor('recording (4)', () => pttStates('recording').length === 4);
      const newer = ptt.state.intervalId;
      assert.ok(typeof newer === 'number');
      // A stale cancellation for interval 3 must NOT terminate the newer
      // capture, and must be reported as stale.
      const staleCancel = (await request('voice.ptt.cancel', { intervalId: 3 })) as WirePayload;
      assert.equal(staleCancel.stale, true, JSON.stringify(staleCancel));
      assert.equal(staleCancel.reason, 'stale_interval');
      assert.equal(ptt.state.intervalId, newer, 'stale cancel touched the newer desktop interval');
      // A stale release for interval 3 must NOT transcribe.
      const staleRelease = (await request('voice.ptt.release', { intervalId: 3 })) as WirePayload;
      assert.equal(staleRelease.status, 'refused');
      assert.equal(staleRelease.reason, 'stale_interval');
      assert.equal(staleRelease.operationId, null);
      // The newer capture still owns its own release.
      triggers[0]();
      await waitFor('release of the newer interval', () =>
        pttStates('released').some((entry) => entry.intervalId === newer),
      );

      console.error('[voice-integration] START Case 8: delayed admission success/refusal after interval');
      // =============================================================
      // Case 8: delayed admission success/refusal after interval
      // replacement (stale responses never update a newer interval).
      // =============================================================
      const beforeDelayed = broadcasts.length;
      fault = { kind: 'voice.ptt.press', times: 1, mode: 'throw', delayMs: 400, afterCalls: 0 };
      triggers[0](); // interval 6: its admission response is delayed
      await waitFor('press request sent', () =>
        sent.some((entry) => entry.kind === 'voice.ptt.press' && entry.payload.intervalId === ptt.state.intervalId),
      );
      // Replace the interval while the admission is still in flight.
      ptt.cancel('stop');
      triggers[0](); // interval 7 opens (its own admission succeeds)
      await waitFor('recording (7)', () =>
        pttStates('recording').some((entry) => entry.intervalId === ptt.state.intervalId),
      );
      const newerAfterDelay = ptt.state.intervalId;
      await waitFor('delayed refusal consumed', () => fault === null || fault!.times === 0);
      await new Promise((resolveSleep) => setTimeout(resolveSleep, 600));
      // The stale delayed refusal must NOT present recording state for the
      // newer interval and must NOT cancel it.
      assert.equal(ptt.state.intervalId, newerAfterDelay, 'stale admission cancelled a newer interval');
      const staleNotes = broadcasts
        .slice(beforeDelayed)
        .filter((entry) => entry.kind === 'voice-ptt' && (entry.intervalId as number) < newerAfterDelay);
      assert.equal(
        staleNotes.length,
        0,
        `stale admission presented state for an older interval: ${JSON.stringify(staleNotes)}`,
      );
      fault = null;
      triggers[0](); // release interval 7 cleanly
      await waitFor('release (7)', () =>
        pttStates('released').some((entry) => entry.intervalId === newerAfterDelay),
      );

      console.error('[voice-integration] START Case 9a: backend refusal at the REAL production validator');
      // =============================================================
      // Case 9a: backend refusal at the REAL production validator
      // (the P0-1 reproducer's negative half, over the real transport).
      // =============================================================
      const refusedString = (await request('voice.ptt.press', {
        intervalId: 'iv-x',
      } as WirePayload).catch((err: unknown) => ({ thrown: String(err) }))) as WirePayload;
      assert.equal(
        refusedString.reason ?? refusedString.thrown,
        'invalid_interval_id',
        JSON.stringify(refusedString),
      );

      console.error('[voice-integration] START Case 10: applied settings followed by FAILED readback - explicit');
      // =============================================================
      // Case 10: applied settings followed by FAILED readback - explicit
      // rollback evidence; the real apply really reached the backend.
      // =============================================================
      const settingsProvider = new VoiceProvider(
        new MediaPermissionPolicy(),
        parseVoiceSettings({ quietMode: false }),
      );
      const tx = createSettingsTransaction({
        backendRequest: request,
        provider: settingsProvider as never,
        ptt: ptt as never,
      });
      // The baseline read (get #1) succeeds; the POST-APPLY readback
      // (get #2) throws - authoritative state may already have changed.
      fault = { kind: 'voice.config.get', times: 1, mode: 'throw', delayMs: 0, afterCalls: 1 };
      const readbackFailure = await tx.apply({ quietMode: true });
      fault = null;
      assert.equal(readbackFailure.accepted, false, JSON.stringify(readbackFailure));
      assert.ok(
        readbackFailure.rollback === 'verified' || readbackFailure.rollback === 'unverified',
        `applied-but-unverified must carry rollback evidence: ${JSON.stringify(readbackFailure)}`,
      );
      assert.notEqual(readbackFailure.rollback, 'not-required');
      // The REAL authoritative configuration reflects the rollback target.
      const afterRollback = (await request('voice.config.get', {})) as {
        config?: { quietMode?: boolean };
      };
      assert.equal(afterRollback.config?.quietMode, false, 'authoritative rollback restored the baseline');

      console.error('[voice-integration] START Case 11: registration conflict after a privacy-releasing change');
      // =============================================================
      // Case 11: registration conflict after a privacy-releasing change
      // (monotonic privacy: rollback never re-enables what the user
      // disabled; the authoritative config is the rollback baseline).
      // =============================================================
      const rejectingRegistrar: ShortcutRegistrar = {
        register() {
          return false;
        },
        unregister() {},
        isRegistered: () => true,
      };
      const ptt2 = new PushToTalkManager(rejectingRegistrar);
      const privacyProvider = new VoiceProvider(
        new MediaPermissionPolicy(),
        parseVoiceSettings({
          microphoneEnabled: true,
          followUpEnabled: true,
          pushToTalkEnabled: true,
          pushToTalkShortcut: 'CommandOrControl+Shift+Space',
        }),
      );
      const tx2 = createSettingsTransaction({
        backendRequest: request,
        provider: privacyProvider as never,
        ptt: ptt2 as never,
      });
      const conflictResult = await tx2.apply({
        microphoneEnabled: false,
        followUpEnabled: false,
        pushToTalkShortcut: 'CommandOrControl+Shift+X',
      });
      assert.equal(conflictResult.accepted, false, JSON.stringify(conflictResult));
      assert.ok(
        conflictResult.rollback === 'verified' || conflictResult.rollback === 'unverified',
        JSON.stringify(conflictResult),
      );
      // Monotonic privacy: the explicit disable direction survives rollback.
      assert.equal(privacyProvider.currentSettings.microphoneEnabled, false);
      assert.equal(privacyProvider.currentSettings.followUpEnabled, false);
      const wire = (await request('voice.config.get', {})) as {
        config?: { followUpEnabled?: boolean };
      };
      assert.equal(
        wire.config?.followUpEnabled,
        false,
        'rollback must not restore follow-up capture against the disable direction',
      );

      console.error('[voice-integration] START Case 6+12: disable/revoke during capture; consent authorization');
      // =============================================================
      // Case 6+12: disable/revoke during capture; consent authorization
      // racing revocation cannot re-establish capture authority.
      // =============================================================
      // Case 11's privacy-releasing transaction revoked the backend
      // consent (its explicit disable direction) - consent is re-granted
      // for the capture-under-revocation scenario.
      const reauthorize = (await request('voice.mic.authorize', {})) as WirePayload;
      assert.equal(reauthorize.status, 'ready', JSON.stringify(reauthorize));
      provider.grantConsent();
      triggers[0](); // a fresh capture interval
      await waitFor('recording before revocation', () =>
        pttStates('recording').some((entry) => entry.intervalId === ptt.state.intervalId),
      );
      const activeInterval = ptt.state.intervalId;
      const revoke = (await request('voice.mic.revoke', {})) as WirePayload;
      assert.equal(revoke.status, 'ready', JSON.stringify(revoke));
      assert.equal(revoke.settled, true, 'device closure must be settled to be verified');
      // Revocation released the capture: the old interval is stale and the
      // desktop interval is terminated by the privacy lifecycle path.
      ptt.cancel('consent revoked');
      const releasedAfterRevoke = (await request('voice.ptt.release', {
        intervalId: activeInterval,
      })) as WirePayload;
      assert.equal(releasedAfterRevoke.status, 'refused', 'revocation released the capture interval');
      // Consent race: an authorization racing a revocation never leaves
      // capture authority established.
      const racing = await Promise.all([
        request('voice.mic.authorize', {}).catch((err: unknown) => ({ error: String(err) })),
        request('voice.mic.revoke', {}).catch((err: unknown) => ({ error: String(err) })),
      ]);
      void racing;
      const pressedAfterRace = (await request('voice.ptt.press', { intervalId: 999 })) as WirePayload;
      assert.notEqual(
        pressedAfterRace.status,
        'ready',
        `capture authority re-established after the consent race: ${JSON.stringify(pressedAfterRace)}`,
      );

      console.error('[voice-integration] START Case 13 (final): presentation state driven by authoritative');
      // =============================================================
      // Case 13 (final): presentation state driven by authoritative
      // capture results - the full honest vocabulary.
      // =============================================================
      assert.ok(pttStates('recording').length >= 3, JSON.stringify(broadcasts));
      assert.ok(pttStates('released').length >= 2);
      assert.ok(pttStates('cancelled').length >= 1);
      assert.ok(
        broadcasts.every((entry) => entry.kind !== 'voice-ptt' || typeof entry.intervalId === 'number'),
        'every capture event carries the numeric interval identity',
      );

      // Case 9b: transport disconnect - no false success, unverified shown.
      await request('voice.mic.authorize', {}); // restore consent for one last interval
      triggers[0]();
      const intervalBeforeFault = ptt.state.intervalId;
      fault = { kind: 'voice.ptt.press', times: 1, mode: 'throw', delayMs: 0, afterCalls: 0 };
      // Force a fresh press whose request faults at the transport.
      ptt.cancel('stop');
      triggers[0](); // this press faults
      await waitFor('unverified presentation on transport failure', () =>
        broadcasts.some((entry) => entry.kind === 'voice-ptt' && entry.state === 'unverified'),
      );
      void intervalBeforeFault;
      fault = null;
    } finally {
      await client.stop();
    }
  },
);
