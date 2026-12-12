/**
 * Ambient HUD preload (Phase 5, Work Package F5).
 *
 * Deliberately minimal: read-only voice/task state plus benign summon
 * commands.  This surface holds NO approval authority — significant
 * changes always require the dedicated trusted approval window.
 */

import { contextBridge, ipcRenderer } from 'electron';

const ambientApi = Object.freeze({
  getVoiceState: (): Promise<unknown> => ipcRenderer.invoke('desktop:voice-state'),
  getVoiceHealth: (): Promise<unknown> => ipcRenderer.invoke('desktop:voice-health'),
  getTaskPulse: (): Promise<unknown> => ipcRenderer.invoke('desktop:voice-task-pulse'),
  getNotificationState: (): Promise<unknown> => ipcRenderer.invoke('desktop:voice-notification-state'),
  getRecognitionSnapshot: (): Promise<unknown> =>
    ipcRenderer.invoke('desktop:voice-recognition-snapshot'),
  submitSummon: (text: string): Promise<unknown> => ipcRenderer.invoke('desktop:voice-summon-submit', text),
  cancelVoice: (): Promise<unknown> => ipcRenderer.invoke('desktop:voice-cancel'),
  hideSummon: (): Promise<unknown> => ipcRenderer.invoke('desktop:voice-summon-hide'),
  onVoiceEvent: (listener: (payload: unknown) => void): (() => void) => {
    const channel = 'desktop:voice-events';
    const wrapped = (_event: Electron.IpcRendererEvent, payload: unknown): void => listener(payload);
    ipcRenderer.on(channel, wrapped);
    return () => ipcRenderer.removeListener(channel, wrapped);
  },
});

contextBridge.exposeInMainWorld('aetherAmbient', ambientApi);
