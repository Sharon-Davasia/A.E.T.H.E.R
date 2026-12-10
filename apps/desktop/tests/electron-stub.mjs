/**
 * Minimal Electron runtime stub for Node-side tests (P5-N16, P0-4).
 *
 * The production modules import `ipcMain` from 'electron'; tests register
 * the REAL `createVoiceDesktop` handlers through the injectable
 * `ipcHandle` seam instead.  This stub only satisfies the module import -
 * it provides no capabilities and bypasses no security check.
 */
export const ipcMain = {
  handle() {
    throw new Error('ipcMain.handle must never run in Node tests: inject deps.ipcHandle');
  },
  removeHandler() {},
  on() {},
  removeListener() {},
};
export default { ipcMain };
