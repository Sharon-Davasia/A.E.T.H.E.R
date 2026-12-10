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
  voiceAllowedInMetadataOnly,
  type MicStateView,
  type VoiceSettings,
} from '../shared/voice';
import { performVoiceStop } from './voice-stop';
import { ConversationOperationOwner } from './conversation-operation';
import { performSummonSubmit, shouldBroadcastSummon, summonReply } from './voice-summon';
import { NotificationPolicyView, type FocusObservationView, type NotificationRequestView } from '../shared/notification-policy';

export interface VoiceDesktopDeps {
  /** Validates the IPC sender for a channel; throws when untrusted. */
  validateInvoke: (event: IpcMainInvokeEvent, channel: string) => void;
  /** Metadata-only launch mode (Native-04). */
  metadataOnly: boolean;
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
}

export interface VoiceDesktop {
  provider: VoiceProvider;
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
function ptWireBackend(
  ptt: PushToTalkManager,
  backendRequest: (kind: string, payload: Record<string, unknown>) => Promise<unknown>,
  conversationOps: ConversationOperationOwner,
): void {
  const safe = (kind: string): void => {
    void backendRequest(kind, {}).catch(() => undefined);
  };
  ptt.onEvent((event) => {
    if (event.type === 'press') safe('voice.ptt.press');
    else if (event.type === 'release') {
      // Recognized text, assistant response and speech state are delivered
      // through the OWNED bounded conversation-operation lifecycle (P5-B04):
      // the released operation is adopted with exact identity, its result is
      // collected to a terminal state, and a superseded collector can never
      // present a stale completion.  No duplicate poll loop.
      void (async () => {
        try {
          const response = (await backendRequest('voice.ptt.release', {})) as
            | { operationId?: string; text?: string | null; speech?: string | null }
            | undefined;
          const operationId = response?.operationId;
          if (typeof operationId !== 'string' || operationId.length === 0) return;
          await conversationOps.adoptForRecognition(operationId, {
            text: response?.text ?? null,
            speech: response?.speech ?? null,
          });
        } catch {
          /* bounded: the PTT path never throws into the shortcut manager */
        }
      })();
    } else safe('voice.ptt.cancel');
  });
}

export function createVoiceDesktop(deps: VoiceDesktopDeps): VoiceDesktop {
  const mediaPolicy = new MediaPermissionPolicy();
  const provider = new VoiceProvider(mediaPolicy);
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
    onState: (view) => {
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
      });
    },
  });
  // Push-to-talk drives the ACTUAL recording lifecycle in the backend voice
  // service (native capture): press starts capture, release closes and
  // transcribes the segment, cancellation discards it (WP4).
  ptWireBackend(ptt, deps.backendRequest, conversationOps);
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

  ipcMain.handle('desktop:voice-state', (event) => {
    guard(event, 'desktop:voice-state');
    return { settings: provider.currentSettings, mic: provider.micState };
  });

  ipcMain.handle('desktop:voice-health', async (event) => {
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

  ipcMain.handle('desktop:voice-settings', async (event, raw: unknown) => {
    guard(event, 'desktop:voice-settings');
    // P5-N14 (WP6): the dashboard settings flow performs the ACTUAL
    // integrations - push-to-talk registration (with honest conflict
    // reporting) and the authoritative backend voice.config.set with a
    // readback.  Successful settings are displayed only when the runtime
    // accepted them; a refusal reverts the local view.
    const before = provider.currentSettings;
    let local;
    try {
      local = provider.applySettings(raw);
    } catch (err) {
      return {
        accepted: false,
        settings: before,
        ptt: ptt.state,
        reason: err instanceof Error ? err.message : 'invalid settings',
      };
    }
    // Actual shortcut registration: configure when explicitly enabled with
    // an accelerator, unregister otherwise.  A conflict is reported and the
    // previous binding is left untouched (never silently rebound).
    let pttState = ptt.state;
    if (local.pushToTalkEnabled && local.pushToTalkShortcut.trim() !== '') {
      const ok = ptt.configure(local.pushToTalkShortcut);
      pttState = ptt.state;
      if (!ok) {
        provider.applySettings(before);
        return {
          accepted: false,
          settings: provider.currentSettings,
          ptt: pttState,
          reason: 'push-to-talk accelerator could not be registered (invalid or conflicting)',
        };
      }
    } else if (before.pushToTalkShortcut !== '' || ptt.state.configured) {
      ptt.disable();
      pttState = ptt.state;
    }
    // Authoritative backend configuration + readback.
    try {
      const applied = (await deps.backendRequest('voice.config.set', {
        wakePhrase: local.wakePhrase,
        followUpWindowSeconds: local.followUpWindowSeconds,
        followUpEnabled: local.followUpEnabled,
        resourcePolicy: local.resourcePolicy,
        quietMode: local.quietMode,
        doNotDisturb: local.dndEnabled,
      })) as { status?: string; applied?: Record<string, unknown> } | undefined;
      if (!applied || applied.status !== 'ready') {
        throw new Error('backend refused the settings change');
      }
      const readback = (await deps.backendRequest('voice.config.get', {})) as
        | { status?: string; config?: Record<string, unknown> }
        | undefined;
      if (!readback || readback.status !== 'ready') {
        throw new Error('backend configuration readback unavailable');
      }
      return { accepted: true, settings: local, ptt: pttState, config: readback.config ?? null };
    } catch (err) {
      // The runtime did not accept the change: revert the local view so a
      // successful-looking state is never displayed.
      provider.applySettings(before);
      return {
        accepted: false,
        settings: provider.currentSettings,
        ptt: pttState,
        reason: err instanceof Error ? err.message : 'settings were not accepted by the runtime',
      };
    }
  });

  ipcMain.handle('desktop:voice-mic-enable', async (event) => {
    guard(event, 'desktop:voice-mic-enable');
    provider.requestConsent();
    // Capture authority lives in the backend voice session: the local view
    // mirrors the authoritative result and never invents success.
    const remote = (await deps.backendRequest('voice.mic.authorize', {})) as
      | { status?: string; reason?: string }
      | undefined;
    if (remote && remote.status === 'ready') {
      return { ...provider.grantConsent(), backend: remote };
    }
    const failure = provider.noteDeviceUnavailable(
      String(remote?.reason ?? 'microphone authorization unavailable'),
    );
    return { ...failure, backend: remote ?? { status: 'unavailable' } };
  });

  ipcMain.handle('desktop:voice-mic-disable', async (event) => {
    guard(event, 'desktop:voice-mic-disable');
    const remote = await deps.backendRequest('voice.mic.revoke', {}).catch(() => undefined);
    return { ...provider.disableMicrophone(), backend: remote };
  });

  ipcMain.handle('desktop:voice-mic-revoke', async (event) => {
    guard(event, 'desktop:voice-mic-revoke');
    // Revocation reaches the active capture adapter in the backend session:
    // stream stopped, pending buffers discarded, playback stopped.
    const remote = await deps.backendRequest('voice.mic.revoke', {}).catch(() => undefined);
    return { ...provider.revokeConsent(), backend: remote };
  });

  ipcMain.handle('desktop:voice-ptt-configure', (event, raw: unknown) => {
    guard(event, 'desktop:voice-ptt-configure');
    const accelerator = typeof raw === 'string' ? raw : '';
    const ok = ptt.configure(accelerator);
    return { ...ptt.state, configured: ok };
  });

  ipcMain.handle('desktop:voice-ptt-disable', (event) => {
    guard(event, 'desktop:voice-ptt-disable');
    ptt.disable();
    return ptt.state;
  });

  ipcMain.handle('desktop:voice-notification', async (event, raw: unknown) => {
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

  ipcMain.handle('desktop:voice-notification-state', async (event) => {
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

  ipcMain.handle('desktop:voice-task-pulse', async (event) => {
    guard(event, 'desktop:voice-task-pulse');
    // Bound to authoritative backend task events — never a placeholder timer
    // or invented completion (WP7).
    return deps.backendRequest('voice.task.pulse', {});
  });

  ipcMain.handle('desktop:voice-summon-show', (event) => {
    guard(event, 'desktop:voice-summon-show');
    ambient.summon();
    return { mode: ambient.current };
  });

  ipcMain.handle('desktop:voice-summon-hide', (event) => {
    guard(event, 'desktop:voice-summon-hide');
    ambient.hide();
    return { mode: ambient.current };
  });

  ipcMain.handle('desktop:voice-summon-submit', async (event, raw: unknown) => {
    guard(event, 'desktop:voice-summon-submit');
    const outcome = await performSummonSubmit(conversationOps, raw);
    // P0-3: the presentation seam publishes only OWNED outcomes - a
    // superseded collector's return value is never broadcast or returned.
    if (shouldBroadcastSummon(outcome) && outcome.submitted) {
      deps.broadcast({ kind: 'summon-submit', text: outcome.text, view: outcome.view });
    }
    return summonReply(outcome);
  });

  ipcMain.handle('desktop:voice-cancel', async (event) => {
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

  ipcMain.handle('desktop:voice-ambient-options', (event) => {
    guard(event, 'desktop:voice-ambient-options');
    return { mode: ambient.current, hasWindow: ambient.hasWindow };
  });

  return {
    provider,
    mediaPolicy,
    ptt,
    ambient,
    notifications,
    shutdown(): void {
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
