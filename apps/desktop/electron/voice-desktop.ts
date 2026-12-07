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
import { NotificationPolicyView, type FocusObservationView, type NotificationRequestView } from '../shared/notification-policy';

export interface VoiceDesktopDeps {
  /** Validates the IPC sender for a channel; throws when untrusted. */
  validateInvoke: (event: IpcMainInvokeEvent, channel: string) => void;
  /** Metadata-only launch mode (Native-04). */
  metadataOnly: boolean;
  /** Broadcast a voice event to the ambient surface. */
  broadcast: (payload: unknown) => void;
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

export function createVoiceDesktop(deps: VoiceDesktopDeps): VoiceDesktop {
  const mediaPolicy = new MediaPermissionPolicy();
  const provider = new VoiceProvider(mediaPolicy);
  const ptt = new PushToTalkManager(deps.registrar);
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

  ipcMain.handle('desktop:voice-health', (event) => {
    guard(event, 'desktop:voice-health');
    return { status: 'reported_by_backend_bridge', components: [] };
  });

  ipcMain.handle('desktop:voice-settings', (event, raw: unknown) => {
    guard(event, 'desktop:voice-settings');
    return provider.applySettings(raw);
  });

  ipcMain.handle('desktop:voice-mic-enable', (event) => {
    guard(event, 'desktop:voice-mic-enable');
    provider.requestConsent();
    return provider.grantConsent();
  });

  ipcMain.handle('desktop:voice-mic-disable', (event) => {
    guard(event, 'desktop:voice-mic-disable');
    return provider.disableMicrophone();
  });

  ipcMain.handle('desktop:voice-mic-revoke', (event) => {
    guard(event, 'desktop:voice-mic-revoke');
    return provider.revokeConsent();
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

  ipcMain.handle('desktop:voice-notification', (event, raw: unknown) => {
    guard(event, 'desktop:voice-notification');
    return handleNotification(notifications, raw);
  });

  ipcMain.handle('desktop:voice-notification-state', (event) => {
    guard(event, 'desktop:voice-notification-state');
    return { dnd: notifications.dndEnabled, quiet: notifications.quietEnabled, queued: notifications.queuedCount };
  });

  ipcMain.handle('desktop:voice-task-pulse', (event) => {
    guard(event, 'desktop:voice-task-pulse');
    return { task: null, note: 'task pulse is fed by verified backend events only' };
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

  ipcMain.handle('desktop:voice-summon-submit', (event, raw: unknown) => {
    guard(event, 'desktop:voice-summon-submit');
    const text = typeof raw === 'string' ? raw.slice(0, 2000) : '';
    if (!text.trim()) return { status: 'unavailable', reason: 'empty_request' };
    // Typed input enters the same validated intent boundary as voice (the
    // backend service owns routing).  This surface only forwards text.
    deps.broadcast({ kind: 'summon-submit', text });
    return { status: 'forwarded' };
  });

  ipcMain.handle('desktop:voice-cancel', (event) => {
    guard(event, 'desktop:voice-cancel');
    ptt.cancel('ipc-cancel');
    return { status: 'cancellation_requested' };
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

function handleNotification(
  policy: NotificationPolicyView,
  raw: unknown,
): unknown {
  if (typeof raw !== 'object' || raw === null) throw new Error('notification must be an object');
  const record = raw as Record<string, unknown>;
  const request: NotificationRequestView = {
    level: (record.level as NotificationRequestView['level']) ?? 'NORMAL',
    title: typeof record.title === 'string' ? record.title.slice(0, 200) : '',
    body: typeof record.body === 'string' ? record.body.slice(0, 1000) : '',
    dedupeKey: typeof record.dedupeKey === 'string' ? record.dedupeKey.slice(0, 128) : '',
    createdAt: typeof record.createdAt === 'number' ? record.createdAt : Date.now(),
    expiresAt: typeof record.expiresAt === 'number' ? record.expiresAt : Date.now() + 600_000,
  };
  const focus = (record.focus as FocusObservationView | undefined) ?? null;
  return policy.decide(request, focus);
}

export type { MicStateView, VoiceSettings };
export { voiceAllowedInMetadataOnly };
