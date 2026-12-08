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
import { voiceAllowedInMetadataOnly, type MicStateView, type VoiceSettings } from '../shared/voice';
import { performVoiceStop } from './voice-stop';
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
  broadcast: (payload: unknown) => void,
): void {
  const safe = (kind: string): void => {
    void backendRequest(kind, {}).catch(() => undefined);
  };
  ptt.onEvent((event) => {
    if (event.type === 'press') safe('voice.ptt.press');
    else if (event.type === 'release') {
      // Recognized text, assistant response and speech state are delivered
      // through the authenticated bounded operation results (item 4).
      void (async () => {
        try {
          const response = (await backendRequest('voice.ptt.release', {})) as
            | { operationId?: string }
            | undefined;
          const operationId = response?.operationId;
          if (typeof operationId !== 'string' || operationId.length === 0) return;
          for (let attempt = 0; attempt < 40; attempt += 1) {
            await new Promise((resolve) => setTimeout(resolve, 250));
            let polled: {
              state?: string;
              text?: string | null;
              response?: string | null;
              speech?: string | null;
            } | null;
            try {
              polled = (await backendRequest('voice.conversation.result', {
                operationId,
              })) as typeof polled;
            } catch {
              break;
            }
            if (polled && typeof polled.state === 'string' && polled.state !== 'pending') {
              broadcast({
                kind: 'voice-recognition',
                operationId,
                state: polled.state,
                text: polled.text ?? null,
                response: polled.response ?? null,
                speech: polled.speech ?? null,
              });
              break;
            }
          }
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
  const ptt = new PushToTalkManager(deps.registrar);
  // Push-to-talk drives the ACTUAL recording lifecycle in the backend voice
  // service (native capture): press starts capture, release closes and
  // transcribes the segment, cancellation discards it (WP4).
  ptWireBackend(ptt, deps.backendRequest, deps.broadcast);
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
    // Real component health from the composed backend voice service.
    return deps.backendRequest('voice.health', {});
  });

  ipcMain.handle('desktop:voice-settings', (event, raw: unknown) => {
    guard(event, 'desktop:voice-settings');
    return provider.applySettings(raw);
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

  let pendingConversationOperationId: string | null = null;

  ipcMain.handle('desktop:voice-summon-submit', async (event, raw: unknown) => {
    guard(event, 'desktop:voice-summon-submit');
    const text = typeof raw === 'string' ? raw.slice(0, 2000) : '';
    if (!text.trim()) return { status: 'unavailable', reason: 'empty_request' };
    // The real authenticated request path (WP2): typed/summon input enters
    // the SAME validated intent boundary as voice transcripts, routed by the
    // backend service.  The result is authoritative and is also surfaced to
    // the ambient UI.
    const response = await deps.backendRequest('voice.request.submit', {
      text,
      source: 'summon',
    });
    // Genuine conversational answers arrive asynchronously from the shared
    // supervised model runtime (Phase 5 blocker 5).  Poll the bounded
    // operation registry; the displayed and spoken response is the same
    // canonical personalised string produced by the backend presentation
    // layer.  Without a model the deterministic response is returned as-is.
    let finalResponse: unknown = response;
    const pending = response as { responsePending?: boolean; operationId?: string } | null;
    if (pending && pending.responsePending === true && typeof pending.operationId === 'string') {
      const operationId = pending.operationId;
      pendingConversationOperationId = operationId;
      for (let attempt = 0; attempt < 40; attempt += 1) {
        await new Promise((resolve) => setTimeout(resolve, 250));
        let polled: { state?: string; response?: string } | null;
        try {
          polled = (await deps.backendRequest('voice.conversation.result', {
            operationId,
          })) as { state?: string; response?: string } | null;
        } catch {
          break;
        }
        if (
          polled &&
          (polled.state === 'completed' || polled.state === 'unavailable' || polled.state === 'cancelled')
        ) {
          finalResponse = {
            ...(response as Record<string, unknown>),
            state: polled.state,
            response: polled.response,
            responsePending: false,
          };
          pendingConversationOperationId = null;
          break;
        }
      }
    }
    deps.broadcast({ kind: 'summon-submit', text, response: finalResponse });
    return finalResponse;
  });

  ipcMain.handle('desktop:voice-cancel', async (event) => {
    guard(event, 'desktop:voice-cancel');
    // Explicit backend cancellation (item 5): active speech AND listening
    // are cancelled even when push-to-talk is not currently pressed, and
    // the exact in-flight conversation operation is cancelled where
    // applicable.  Task-cancellation authority stays separate.
    return performVoiceStop(deps.backendRequest, {
      localPttCancel: () => ptt.cancel('ipc-cancel'),
      pendingConversationOperationId,
    });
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
