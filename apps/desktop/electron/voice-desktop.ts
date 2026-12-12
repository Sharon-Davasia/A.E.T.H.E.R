/**
 * Main-process voice/ambient wiring (Phase 5, Work Package F).
 *
 * Registers the Phase 5 IPC surface with validated senders, the scoped
 * media-permission policy (deny-by-default preserved), the push-to-talk
 * manager and the ambient window manager.  Phase 5 capabilities are
 * refused in Native-04 metadata-only mode.
 */

import { ipcMain, type IpcMainInvokeEvent } from 'electron';
import {
  AmbientWindowManager,
  ambientMayUse,
  type AmbientShell,
  type AmbientWindowOptions,
} from './ambient-window';
import { MediaPermissionPolicy, VoiceProvider, type VoiceProviderEvent } from './voice-provider';
import { PushToTalkManager, type ShortcutRegistrar } from './push-to-talk';
import {
  parseRuntimeHealthResponse,
  parseVoiceSettings,
  voiceAllowedInMetadataOnly,
  type MicStateView,
  type VoiceSettings,
} from '../shared/voice';
import { performVoiceStop } from './voice-stop';
import { ptWireBackend } from './ptt-wiring';
import { createSettingsTransaction } from './settings-transaction';
import { ConversationOperationOwner } from './conversation-operation';
import { performSummonSubmit, shouldBroadcastSummon, summonReply } from './voice-summon';
import { NotificationPolicyView, type FocusObservationView, type NotificationRequestView } from '../shared/notification-policy';

export interface VoiceDesktopDeps {
  /** Validates the IPC sender for a channel; throws when untrusted. */
  validateInvoke: (event: IpcMainInvokeEvent, channel: string) => void;
  /** Metadata-only launch mode (Native-04). */
  metadataOnly: boolean;
  /**
   * P5-N20: production main always supplies an explicit selector or null.
   * Null refuses physical capture. Omission preserves existing injected
   * test callers; it is never selected by the production main process.
   */
  pttOnlyDeviceSelector?: string | null;
  /** Broadcast a voice event to the ambient surface. */
  broadcast: (payload: unknown) => void;
  /**
   * The REAL authenticated request path: one signed request over the trusted
   * channel to the backend voice service.  Typed/summon input, microphone
   * consent, health and task state all travel through this boundary — there
   * is no auxiliary unauthenticated server (WP1).
   */
  backendRequest: (kind: string, payload: Record<string, unknown>) => Promise<unknown>;
  registrar: ShortcutRegistrar;
  createAmbientShell: (options: AmbientWindowOptions) => AmbientShell;
  now?: () => number;
  /**
   * P5-N16 (P0-4): narrow Electron IPC registration seam.  Production
   * passes nothing (ipcMain.handle).  Tests inject a recorder here and
   * invoke the ACTUAL production handler closures - the same closures
   * Electron invokes - with no security bypass.
   */
  ipcHandle?: (channel: string, handler: (event: IpcMainInvokeEvent, ...args: never[]) => unknown) => void;
}

export interface VoiceDesktop {
  provider: VoiceProvider;
  /** P5-N22 (P0-3): owned conversation lifecycle (IPC-closure test seam). */
  conversationOps: ConversationOperationOwner;
  mediaPolicy: MediaPermissionPolicy;
  ptt: PushToTalkManager;
  ambient: AmbientWindowManager;
  notifications: NotificationPolicyView;
  shutdown(): void;
}

/**
 * Wire push-to-talk events to the backend recording lifecycle (WP4).
 * A missed release is bounded by PushToTalkManager itself and surfaces as a
 * cancellation — the backend never records indefinitely.
 */
export { ptWireBackend };

export function createVoiceDesktop(deps: VoiceDesktopDeps): VoiceDesktop {
  const handle: NonNullable<VoiceDesktopDeps['ipcHandle']> =
    deps.ipcHandle ?? ((channel, handler) => void ipcMain.handle(channel, handler as never));
  const mediaPolicy = new MediaPermissionPolicy();
  const provider = new VoiceProvider(mediaPolicy);
  // P5-N22 (P0-3): microphone-derived snapshot authority - true only while
  // a CURRENT consent grant is in force.  Revoke, disable and shutdown
  // clear it synchronously with the privacy invalidation.
  let microphoneDerivedAuthority = false;
  // P5-N14 (WP6): bounded capture duration.  Electron global shortcuts
  // report triggers, not key releases - this manager does NOT claim genuine
  // key-release semantics (no native evidence); the timeout is a safety
  // valve so a missed release or forgotten toggle never records forever.
  const ptt = new PushToTalkManager(deps.registrar, { releaseAfterMs: 30_000 });
  // P5-B04: ONE owned bounded conversation-operation lifecycle serves the
  // typed/summon route and the push-to-talk route.  State views
  // (loading/generating/completed/failed/cancelled) are broadcast so the
  // presentation layer can render honest progress without ever seeing raw
  // protocol JSON.
  const conversationOps = new ConversationOperationOwner({
    backendRequest: deps.backendRequest,
    onState: (view, emission) => {
      deps.broadcast({
        kind: 'voice-recognition',
        operationId: view.operationId,
        state: view.state,
        text: view.text,
        response: view.response,
        speech: view.speech,
        speechFailure: view.speechFailure ?? null,
        speechDetail: view.speechDetail ?? null,
        ackText: view.ackText ?? null,
        failure: view.failure,
        // P5-N25 (P0/P1): authoritative presentation identity - provenance,
        // admission privacy generation and admission sequence.
        provenance: emission.provenance,
        privacyGeneration: emission.privacyGeneration,
        admission: emission.admission,
        admissionSequence: emission.admissionSequence,
      });
    },
  });
  // Push-to-talk drives the ACTUAL recording lifecycle in the backend voice
  // service (native capture): press starts capture, release closes and
  // transcribes the segment, cancellation discards it (WP4).
  ptWireBackend(ptt, deps.backendRequest, conversationOps, deps.broadcast, provider);
  const notifications = new NotificationPolicyView();
  const ambient = new AmbientWindowManager(deps.createAmbientShell, deps.now);

  provider.onEvent((event: VoiceProviderEvent) => deps.broadcast({ kind: 'voice', event }));

  const guard = (event: IpcMainInvokeEvent, channel: string): void => {
    if (deps.metadataOnly && !voiceAllowedInMetadataOnly(channel)) {
      throw new Error('metadata_only_launch_refused');
    }
    if (!ambientMayUse(channel) && !channel.startsWith('desktop:voice-')) {
      throw new Error('unknown_voice_channel');
    }
    deps.validateInvoke(event, channel);
  };

  handle('desktop:voice-state', (event) => {
    guard(event, 'desktop:voice-state');
    return { settings: provider.currentSettings, mic: provider.micState };
  });

  handle('desktop:voice-health', async (event) => {
    guard(event, 'desktop:voice-health');
    // Real component health from the composed backend voice service, under
    // ONE validated contract (P5-N02): the IPC boundary validates the wire
    // shape and returns the validated union - or an honest bounded refusal.
    // An unreachable backend is 'unavailable' (retryable), never silent.
    let raw: unknown;
    try {
      raw = await deps.backendRequest('voice.health', {});
    } catch {
      return { ok: false, reason: 'unavailable' } as const;
    }
    return parseRuntimeHealthResponse(raw);
  });

  // P5-N15 (P0-4): direct consent, revoke, PTT configuration and shutdown
  // can never race incompatible settings transactions - ONE serial queue.
  let opChain: Promise<unknown> = Promise.resolve();
  const runExclusive = <T>(run: () => Promise<T>): Promise<T> => {
    const next = opChain.then(run, run);
    opChain = next.then(
      () => undefined,
      () => undefined,
    );
    return next;
  };
  // Consent-authorization race guard (P5-N15 P0-3, P5-N16 P0-1): a privacy
  // release increments the epoch SYNCHRONOUSLY at the user's validated
  // request - before any queued reconciliation - so an authorization whose
  // backend round-trip raced a disable/revocation/settings change/shutdown
  // can never re-establish capture authority.
  let privacyEpoch = 0;

  const settingsTransaction = createSettingsTransaction({
    backendRequest: deps.backendRequest,
    provider,
    ptt,
  });
  handle('desktop:voice-settings', async (event, raw: unknown) => {
    guard(event, 'desktop:voice-settings');
    // P5-N16 (P0-1): side-effect-free validation decides FIRST whether the
    // user's change disables microphone capture.  A validated
    // privacy-releasing change invalidates capture authority
    // SYNCHRONOUSLY - before the serialized transaction, never postponed
    // behind a pending authorization.  An invalid payload is refused by the
    // transaction itself (fail-closed, nothing applied).
    let disablesCapture = false;
    let rejectedAutomaticListening = false;
    try {
      const candidate = parseVoiceSettings({
        ...provider.currentSettings,
        ...(typeof raw === 'object' && raw !== null && !Array.isArray(raw)
          ? (raw as Record<string, unknown>)
          : {}),
      });
      // P5-N20: controlled PTT must never activate automatic listening.
      if (
        deps.pttOnlyDeviceSelector !== undefined &&
        (candidate.wakeWordEnabled || candidate.followUpEnabled)
      ) {
        if (
          provider.currentSettings.microphoneEnabled &&
          !candidate.microphoneEnabled
        ) {
          // Refuse automatic listening, but preserve explicit privacy release.
          raw = { microphoneEnabled: false };
          rejectedAutomaticListening = true;
        } else {
          return {
            accepted: false,
            settings: provider.currentSettings,
            ptt: ptt.state,
            reason: 'wake and follow-up are disabled for controlled PTT',
          };
        }
      }
      // P5-N17: only an actual privacy-RELEASING TRANSITION marks a pending
      // privacy operation; unrelated output-only updates never do.
      disablesCapture =
        provider.currentSettings.microphoneEnabled && !candidate.microphoneEnabled;
    } catch {
      disablesCapture = false;
    }
    let privacyToken: number | undefined;
    if (disablesCapture) {
      privacyToken = invalidatePrivacyAuthority('microphone disabled by settings', () =>
        provider.disableMicrophone('microphone disabled by settings'),
      ).token;
    }
    // P5-N14 correction 2: ONE serialized, fail-closed authoritative
    // settings transaction (validate -> privacy release -> backend apply
    // with evidence -> field-by-field readback -> local state + actual
    // shortcut registration).  Success and rollback are never claimed
    // without evidence; concurrent changes serialize.
    return runExclusive(async () => {
      const result = await settingsTransaction.apply(raw, privacyToken);
      if (!rejectedAutomaticListening) return result;
      return {
        ...result,
        accepted: false,
        reason: result.accepted
          ? 'automatic listening refused; microphone disabled'
          : `automatic listening refused; ${result.reason ?? 'microphone disable not verified'}`,
      };
    });
  });

  /**
   * P5-N15 (P0-3), P5-N16 (P0-1): ONE fail-closed privacy lifecycle shared
   * by every microphone-disable and consent-revocation entry point.  The
   * local invalidation is SYNCHRONOUS at the user's validated request -
   * epoch, local capture admission authority, the live capture interval and
   * the admission gate - and is NEVER postponed behind a pending
   * authorization or any other queued operation.  Only the backend
   * reconciliation is serialized (where necessary), and it can never
   * restore what the synchronous step removed.
   */
  const invalidatePrivacyAuthority = (
    reason: string,
    local: () => MicStateView,
  ): { state: MicStateView; token: number } => {
    privacyEpoch += 1;
    // P5-N22 (P0-3): microphone-derived snapshot recovery is invalidated
    // IMMEDIATELY and synchronously - before any queued backend work.  A
    // late recognition event can never restore it and a later
    // reauthorization can never recover this authority generation's result.
    microphoneDerivedAuthority = false;
    conversationOps.markPrivacyInvalidated();
    // P5-N24 (P1): the invalidation is broadcast to every live surface so
    // an in-flight snapshot recovery can never adopt a response that raced
    // this privacy change (the live channel owns the surface from here).
    deps.broadcast({
      kind: 'voice-privacy',
      event: 'invalidated',
      reason,
      privacyGeneration: conversationOps.privacyGeneration,
    });
    // P5-N17: the pending privacy operation is OWNED by a settlement token.
    const token = provider.markPrivacyPending();
    ptt.cancel(reason);
    provider.endCaptureActivity();
    return { state: local(), token };
  };

  /**
   * Authoritative backend reconciliation of a validated privacy release.
   * Verified device closure requires EXPLICIT ``settled: true`` evidence -
   * a missing settlement field is never success - and communication errors
   * are surfaced, never suppressed.
   */
  const reconcilePrivacyBackend = async (
    localState: MicStateView,
    privacyToken: number,
  ): Promise<Record<string, unknown>> => {
    try {
      const remote = (await deps.backendRequest('voice.mic.revoke', {})) as
        | { status?: string; reason?: string; settled?: boolean }
        | undefined;
      const verified = remote?.status === 'ready' && remote.settled === true;
      // P5-N17: only a VERIFIED reconciliation settles its own pending
      // privacy operation; an older token settles nothing, and an unverified
      // release is never silently settled.
      if (verified) provider.settlePrivacyPending(privacyToken);
      return {
        ...localState,
        verified,
        backend: verified
          ? remote
          : {
              status: remote?.status === 'ready' ? 'settling' : 'unverified',
              reason:
                remote?.reason ??
                (remote?.status === 'ready'
                  ? 'capture device settlement not yet confirmed'
                  : 'backend revocation could not be confirmed'),
            },
      };
    } catch (err) {
      // Unverified: the pending privacy operation stays pending (P5-N17).
      return {
        ...localState,
        verified: false,
        backend: {
          status: 'unverified',
          reason: err instanceof Error ? err.message : 'backend unavailable',
        },
      };
    }
  };

  handle('desktop:voice-mic-enable', async (event) => {
    guard(event, 'desktop:voice-mic-enable');
    // P5-N17 (Correction 3): nothing re-establishes capture authority
    // after shutdown.
    if (provider.shutdownPending) {
      return { ...provider.micState, backend: { status: 'refused', reason: 'shutdown' } };
    }
    // P5-N17 (Correction 1): fresh explicit authorization can restore
    // legitimate capture authority ONLY when the applicable privacy
    // prerequisites are settled - an unverified release is never silently
    // bypassed by a subsequent enable.
    if (provider.privacyPending) {
      return {
        ...provider.micState,
        backend: { status: 'refused', reason: 'privacy_release_pending' },
      };
    }
    // P5-N16 (P0-1): the authority epoch is captured at the USER'S REQUEST,
    // before any queueing.  A privacy invalidation at ANY later point -
    // including while this authorization awaits its backend response -
    // invalidates the grant.
    const epochAtRequest = privacyEpoch;
    return runExclusive(async () => {
      // P5-N14 correction 2: backend capture authorization is NOT requested
      // when the local microphone-enable prerequisite is absent; explicit
      // consent alone never opens the capture device.
      if (!provider.currentSettings.microphoneEnabled) {
        return {
          ...provider.noteDeviceUnavailable(
            'microphone setting is disabled; enable it before consent',
          ),
          backend: { status: 'refused', reason: 'microphone_setting_disabled' },
        };
      }
      const epoch = epochAtRequest;

      // P5-N20: no implicit default-device fallback in production.
      const authorizationPayload: Record<string, unknown> = {};

      if (deps.pttOnlyDeviceSelector !== undefined) {
        const selector = deps.pttOnlyDeviceSelector?.trim() ?? '';

        const refuse = (reason: string) => ({
          ...provider.micState,
          backend: { status: 'refused', reason },
        });

        if (
          selector.length === 0 ||
          selector.length > 128 ||
          !selector.includes(',')
        ) {
          return refuse('explicit_microphone_device_required');
        }

        if (
          epoch !== privacyEpoch ||
          provider.shutdownPending ||
          provider.privacyPending
        ) {
          return refuse('privacy_authority_changed');
        }

        if (
          provider.currentSettings.wakeWordEnabled ||
          provider.currentSettings.followUpEnabled ||
          !provider.currentSettings.pushToTalkEnabled ||
          !ptt.state.configured ||
          ptt.state.pressed
        ) {
          return refuse('controlled_ptt_prerequisites_unmet');
        }

        try {
          const config = await deps.backendRequest(
            'voice.config.get', {}
          ) as {
            status?: string;
            config?: { followUpEnabled?: unknown };
          } | null;

          if (
            config?.status !== 'ready' ||
            config.config?.followUpEnabled !== false
          ) {
            return refuse('follow_up_disablement_unverified');
          }

          const health = parseRuntimeHealthResponse(
            await deps.backendRequest('voice.health', {})
          );

          if (!health.ok) {
            return refuse('voice_runtime_health_unverified');
          }

          const wake = health.components.filter(
            entry => entry.component.startsWith('wake_word.')
          );

          if (
            wake.length !== 1 ||
            wake[0].component !== 'wake_word.disabled' ||
            wake[0].state !== 'UNAVAILABLE'
          ) {
            return refuse('wake_word_disablement_unverified');
          }

          if (!health.components.some(
            entry =>
              entry.component === 'microphone.sounddevice' &&
              entry.state === 'AVAILABLE'
          )) {
            return refuse('physical_microphone_runtime_unavailable');
          }
        } catch {
          return refuse('privacy_preflight_unavailable');
        }

        // A revocation or shutdown may have occurred during readback.
        if (
          epoch !== privacyEpoch ||
          provider.shutdownPending ||
          provider.privacyPending ||
          !provider.currentSettings.microphoneEnabled ||
          !provider.currentSettings.pushToTalkEnabled ||
          provider.currentSettings.wakeWordEnabled ||
          provider.currentSettings.followUpEnabled ||
          !ptt.state.configured ||
          ptt.state.pressed
        ) {
          return refuse('privacy_authority_changed');
        }

        authorizationPayload.deviceId = selector;
      }

      provider.requestConsent();
      // Capture authority lives in the backend voice session: the local view
      // mirrors the authoritative result and never invents success.
      let remote: { status?: string; reason?: string } | undefined;
      try {
        remote = (await deps.backendRequest('voice.mic.authorize', authorizationPayload)) as
          | { status?: string; reason?: string }
          | undefined;
      } catch (err) {
        const failure = provider.noteDeviceUnavailable(
          err instanceof Error ? err.message : 'microphone authorization unavailable',
        );
        return { ...failure, backend: { status: 'unavailable' } };
      }
      if (epoch !== privacyEpoch) {
        // A disable/revocation/settings change/shutdown raced this
        // authorization: capture authority must NOT be re-established.
        await deps.backendRequest('voice.mic.revoke', {}).catch(() => undefined);
        return {
          ...provider.revokeConsent('consent authorization superseded by a privacy release'),
          backend: { status: 'refused', reason: 'privacy_release_during_authorization' },
        };
      }
      if (remote && remote.status === 'ready') {
        // Granted-but-IDLE: recording starts only on verified capture
        // admission (voice-ptt wiring), never at consent.
        // P5-N22 (P0-3): a FRESH consent grant opens a new privacy
        // authority generation - previous generations' microphone results
        // stay unrecoverable.
        conversationOps.markPrivacyReauthorized();
        microphoneDerivedAuthority = true;
        // P5-N26: an explicitly SUCCESSFUL fresh authority generation
        // supersedes the prior microphone-derived presentation - every
        // live surface reconciles immediately.  (A refused or unavailable
        // authorization never manufactures success or a settlement.)
        deps.broadcast({
          kind: 'voice-privacy',
          event: 'reauthorized',
          reason: 'fresh explicit authorization',
          privacyGeneration: conversationOps.privacyGeneration,
        });
        return { ...provider.grantConsent(), backend: remote };
      }
      const failure = provider.noteDeviceUnavailable(
        String(remote?.reason ?? 'microphone authorization unavailable'),
      );
      return { ...failure, backend: remote ?? { status: 'unavailable' } };
    });
  });

  handle('desktop:voice-mic-disable', async (event) => {
    guard(event, 'desktop:voice-mic-disable');
    // P5-N16 (P0-1): the disable invalidates capture authority
    // SYNCHRONOUSLY; only the backend reconciliation is serialized.
    const { state: localState, token } = invalidatePrivacyAuthority('microphone disabled', () =>
      provider.disableMicrophone('microphone disabled'),
    );
    return runExclusive(() => reconcilePrivacyBackend(localState, token));
  });

  handle('desktop:voice-mic-revoke', async (event) => {
    guard(event, 'desktop:voice-mic-revoke');
    // P5-N16 (P0-1): the user's validated revocation invalidates capture
    // authority SYNCHRONOUSLY - epoch, local consent, the live capture
    // interval and the admission gate - BEFORE any queued backend work.  A
    // pending authorization can never restore consent afterwards.
    const { state: localState, token } = invalidatePrivacyAuthority('consent revoked', () =>
      provider.revokeConsent('user revoked microphone consent'),
    );
    // Revocation reaches the active capture adapter in the backend session:
    // stream stopped, pending buffers discarded, playback stopped.
    return runExclusive(() => reconcilePrivacyBackend(localState, token));
  });

  handle('desktop:voice-ptt-configure', (event, raw: unknown) => {
    guard(event, 'desktop:voice-ptt-configure');
    // P5-N17 (Correction 3): no shortcut is ever re-registered after
    // shutdown.
    if (provider.shutdownPending) {
      return { ...ptt.state, configured: false };
    }
    // Serialized with settings/consent (P5-N15 P0-4): PTT configuration can
    // never race an incompatible settings transaction.
    return runExclusive(async () => {
      // P5-N18 (Correction B): the entry check above can be stale by the
      // time this queued job executes (e.g. shutdown began behind a deferred
      // settings transaction already inside the queue). The shutdown
      // admission boundary is revalidated at the point of execution: no
      // shortcut is ever registered after shutdown begins.
      if (provider.shutdownPending) {
        return { ...ptt.state, configured: false };
      }
      const accelerator = typeof raw === 'string' ? raw : '';
      const ok = ptt.configure(accelerator);
      return { ...ptt.state, configured: ok };
    });
  });

  handle('desktop:voice-recognition-snapshot', (event) => {
    guard(event, 'desktop:voice-recognition-snapshot');
    // P5-N21 (P1): bounded recovery of the CURRENT authorized operation
    // view (one entry, bounded strings) for a Summon surface opened after
    // the result was broadcast.  A shutdown-invalidated world never
    // replays results.
    // P5-N22 (P0-3): the snapshot carries its OPERATION PROVENANCE and
    // PRIVACY-GENERATION binding.  A microphone-derived view is rejected
    // when the microphone authority that admitted it is gone (revoke,
    // disable, shutdown) or superseded (reauthorization is a NEW
    // generation).  Late events can never restore an invalidated snapshot;
    // ordinary typed interaction is never affected.
    const snapshot = conversationOps.snapshotWithAuthority();
    const base = {
      status: 'ready',
      operationId: snapshot.operationId,
      provenance: snapshot.microphoneDerived ? 'voice-microphone' : 'typed',
      privacyGeneration: snapshot.privacyGeneration,
      // P5-N26: the revalidated snapshot carries the same authoritative
      // presentation identity as live broadcasts (admission ordering
      // included).
      admissionSequence: snapshot.admissionSequence,
    };
    if (provider.shutdownPending) {
      return { ...base, view: null };
    }
    if (snapshot.view === null) {
      return { ...base, view: null };
    }
    if (snapshot.microphoneDerived) {
      if (!microphoneDerivedAuthority) {
        return { ...base, view: null };
      }
      if (snapshot.privacyGeneration !== conversationOps.privacyGeneration) {
        return { ...base, view: null };
      }
    }
    return { ...base, view: snapshot.view };
  });

  handle('desktop:voice-ptt-disable', (event) => {
    guard(event, 'desktop:voice-ptt-disable');
    return runExclusive(async () => {
      ptt.disable();
      return ptt.state;
    });
  });

  handle('desktop:voice-notification', async (event, raw: unknown) => {
    guard(event, 'desktop:voice-notification');
    // WP8: the AUTHENTICATIVE presentation decision lives in the backend
    // notification policy (bound to trusted task events and user settings).
    // Renderer focus observations are never authoritative; the local view is
    // only an explicitly-marked fallback when the backend is unreachable.
    const request = parseNotificationRequest(raw);
    const remote = (await deps
      .backendRequest('voice.notify', {
        level: request.level,
        title: request.title,
        body: request.body,
        dedupeKey: request.dedupeKey,
      })
      .catch(() => undefined)) as { presentation?: string; reason?: string } | undefined;
    if (remote && typeof remote.presentation === 'string') {
      return {
        presentation: remote.presentation,
        reason: remote.reason ?? 'decided by authoritative backend policy',
        source: 'backend',
      };
    }
    return { ...handleNotification(notifications, raw), source: 'local-fallback' };
  });

  handle('desktop:voice-notification-state', async (event) => {
    guard(event, 'desktop:voice-notification-state');
    const remote = (await deps.backendRequest('voice.config.get', {}).catch(() => undefined)) as
      | { config?: { doNotDisturb?: boolean; quietMode?: boolean } }
      | undefined;
    if (remote?.config) {
      return {
        dnd: remote.config.doNotDisturb === true,
        quiet: remote.config.quietMode === true,
        queued: notifications.queuedCount,
        source: 'backend',
      };
    }
    return {
      dnd: notifications.dndEnabled,
      quiet: notifications.quietEnabled,
      queued: notifications.queuedCount,
      source: 'local-fallback',
    };
  });

  handle('desktop:voice-task-pulse', async (event) => {
    guard(event, 'desktop:voice-task-pulse');
    // Bound to authoritative backend task events — never a placeholder timer
    // or invented completion (WP7).
    return deps.backendRequest('voice.task.pulse', {});
  });

  handle('desktop:voice-summon-show', (event) => {
    guard(event, 'desktop:voice-summon-show');
    ambient.summon();
    return { mode: ambient.current };
  });

  handle('desktop:voice-summon-hide', (event) => {
    guard(event, 'desktop:voice-summon-hide');
    ambient.hide();
    return { mode: ambient.current };
  });

  handle('desktop:voice-summon-submit', async (event, raw: unknown) => {
    guard(event, 'desktop:voice-summon-submit');
    const outcome = await performSummonSubmit(conversationOps, raw);
    // P0-3: the presentation seam publishes only OWNED outcomes - a
    // superseded collector's return value is never broadcast or returned.
    if (shouldBroadcastSummon(outcome) && outcome.submitted) {
      deps.broadcast({ kind: 'summon-submit', text: outcome.text, view: outcome.view });
    }
    return summonReply(outcome);
  });

  handle('desktop:voice-cancel', async (event) => {
    guard(event, 'desktop:voice-cancel');
    // Explicit backend cancellation (item 5): active speech AND listening
    // are cancelled even when push-to-talk is not currently pressed, and
    // the EXACT in-flight conversation operation is cancelled (P5-B04:
    // Stop = exact-op cancellation; a completion racing the cancellation is
    // rejected and the cancelled state stands).  Task-cancellation
    // authority stays separate.
    // P5-N04: the Stop presentation must reflect the AUTHORITATIVE
    // cancellation settlement - never an immediate unverified 'cancelled'.
    const wasActive = conversationOps.isBusy();
    const pendingConversationOperationId = conversationOps.beginCancellation();
    const outcome = await performVoiceStop(deps.backendRequest, {
      localPttCancel: () => ptt.cancel('ipc-cancel'),
      pendingConversationOperationId,
    });
    const settled = wasActive ? await conversationOps.awaitSettlement(5_000) : undefined;
    return {
      ...outcome,
      settlement:
        settled === undefined
          ? 'not_pending'
          : settled === null
            ? 'not_observed'
            : {
                state: settled.state,
                failure: settled.failure ?? null,
                // Exact-operation binding (P5-N04): the settlement is bound
                // to the settled operation so the presentation layer can
                // never apply it to a different conversation.
                operationId: settled.operationId ?? null,
              },
    };
  });

  handle('desktop:voice-ambient-options', (event) => {
    guard(event, 'desktop:voice-ambient-options');
    return { mode: ambient.current, hasWindow: ambient.hasWindow };
  });

  return {
    provider,
    mediaPolicy,
    ptt,
    ambient,
    notifications,
    // P5-N22 (P0-3): the owned conversation-operation lifecycle is exposed
    // for the IPC-closure regression harness exactly like ``provider``.
    conversationOps,
    shutdown(): void {
      // P5-N16 (P0-1): shutdown applies the SAME authority protocol -
      // synchronous invalidation first, so no pending authorization or
      // settings operation can ever re-establish capture authority.
      invalidatePrivacyAuthority('shutdown', () => {
        provider.markShutdownPending();
        return provider.disableMicrophone('shutdown');
      });
      ptt.shutdown();
      ambient.shutdown();
      provider.shutdown();
    },
  };
}

function parseNotificationRequest(raw: unknown): NotificationRequestView {
  if (typeof raw !== 'object' || raw === null) throw new Error('notification must be an object');
  const record = raw as Record<string, unknown>;
  return {
    level: (record.level as NotificationRequestView['level']) ?? 'NORMAL',
    title: typeof record.title === 'string' ? record.title.slice(0, 200) : '',
    body: typeof record.body === 'string' ? record.body.slice(0, 1000) : '',
    dedupeKey: typeof record.dedupeKey === 'string' ? record.dedupeKey.slice(0, 128) : '',
    createdAt: typeof record.createdAt === 'number' ? record.createdAt : Date.now(),
    expiresAt: typeof record.expiresAt === 'number' ? record.expiresAt : Date.now() + 600_000,
  };
}

function handleNotification(
  policy: NotificationPolicyView,
  raw: unknown,
): Record<string, unknown> {
  const request = parseNotificationRequest(raw);
  const focus =
    (typeof raw === 'object' && raw !== null
      ? ((raw as Record<string, unknown>).focus as FocusObservationView | undefined)
      : undefined) ?? null;
  return { ...policy.decide(request, focus) };
}

export type { MicStateView, VoiceSettings };
export { voiceAllowedInMetadataOnly };
