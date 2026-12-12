/**
 * Phase 5 Part B — desktop IPC integration correction: role-specific
 * sender validation for the shared voice/ambient surface.
 *
 * - The ambient surface is admitted ONLY on the ambient window's exact
 *   identity (its WebContents, main frame, and the ambient file URL it
 *   actually loads) and only for the ambient allowlist — never approval,
 *   grant, provisioning or execution authority channels.
 * - The dashboard is admitted ONLY on the dashboard's exact identity
 *   (index.html), with the channel's focus class: read-only state queries
 *   on identity alone, effectful/privileged channels focus-bound.
 * - Wrong URL, wrong sender, wrong frame, unauthorized channels, unknown
 *   channels and cross-role senders all fail closed with a refusal naming
 *   the role that was violated.
 */
import assert from 'node:assert/strict';
import test from 'node:test';
import { pathToFileURL } from 'node:url';

import { ambientMayUse } from '../electron/ambient-window';
import { verifyRoleSpecificSender, type RoleSenderPolicy } from '../electron/security';

const AMBIENT_FILE = '/app/dist/ambient.html';
const DASHBOARD_FILE = '/app/dist/index.html';
const AMBIENT_URL = pathToFileURL(AMBIENT_FILE).href;
const DASHBOARD_URL = pathToFileURL(DASHBOARD_FILE).href;

interface WindowLike {
  window: never;
  webContents: never;
  mainFrame: never;
}

function makeWindow(url: string, { focused = false, destroyed = false } = {}): WindowLike {
  const mainFrame = { url };
  const webContents = { mainFrame, isDestroyed: () => destroyed };
  const window = {
    isDestroyed: () => destroyed,
    isFocused: () => focused,
    webContents,
  };
  return { window: window as never, webContents: webContents as never, mainFrame: mainFrame as never };
}

function policy(ambient: WindowLike, dashboard: WindowLike): RoleSenderPolicy {
  return {
    ambientWindow: ambient.window,
    dashboardWindow: dashboard.window,
    ambientFile: AMBIENT_FILE,
    dashboardFile: DASHBOARD_FILE,
    ambientMayUse,
  };
}

test('real ambient surface routes its own channels on its exact identity, unfocused', () => {
  const ambient = makeWindow(AMBIENT_URL, { focused: false });
  const dashboard = makeWindow(DASHBOARD_URL, { focused: true });
  const p = policy(ambient, dashboard);
  // Read-only ambient query (previously refused: validated against index.html).
  assert.equal(
    verifyRoleSpecificSender(p, ambient.webContents, ambient.mainFrame, 'desktop:voice-state'),
    'ambient',
  );
  // Ambient command channel.
  assert.equal(
    verifyRoleSpecificSender(p, ambient.webContents, ambient.mainFrame, 'desktop:voice-summon-submit'),
    'ambient',
  );
});

test('real dashboard routes shared channels per its own identity and focus class', () => {
  const ambient = makeWindow(AMBIENT_URL);
  const unfocused = makeWindow(DASHBOARD_URL, { focused: false });
  const focused = makeWindow(DASHBOARD_URL, { focused: true });
  // Read-only state query: identity alone (startup while hidden).
  assert.equal(
    verifyRoleSpecificSender(policy(ambient, unfocused), unfocused.webContents, unfocused.mainFrame, 'desktop:voice-state'),
    'dashboard',
  );
  // Effectful command: focus-bound.
  assert.equal(
    verifyRoleSpecificSender(policy(ambient, focused), focused.webContents, focused.mainFrame, 'desktop:voice-summon-submit'),
    'dashboard',
  );
});

test('ambient surface cannot reach unauthorized, privileged or unknown channels', () => {
  const ambient = makeWindow(AMBIENT_URL);
  const dashboard = makeWindow(DASHBOARD_URL);
  const p = policy(ambient, dashboard);
  for (const channel of [
    'desktop:workflow-select-project', // privileged dashboard command
    'desktop:vscode-context-authorize', // authorizing
    'desktop:not-a-channel', // unknown: deny-by-default allowlist
  ]) {
    assert.throws(
      () => verifyRoleSpecificSender(p, ambient.webContents, ambient.mainFrame, channel),
      /Untrusted ambient IPC sender/,
      `ambient must be refused ${channel}`,
    );
  }
});

test('wrong URL refuses each role with a role-naming failure', () => {
  const ambient = makeWindow(AMBIENT_URL);
  const dashboard = makeWindow(DASHBOARD_URL);
  // Ambient WebContents presenting the dashboard URL (or any wrong URL).
  const ambientWrongUrlFrame = { url: DASHBOARD_URL } as never;
  assert.throws(
    () => verifyRoleSpecificSender(policy(ambient, dashboard), ambient.webContents, ambientWrongUrlFrame, 'desktop:voice-state'),
    /Untrusted ambient IPC sender/,
  );
  // Dashboard WebContents presenting the ambient URL.
  const dashboardWithAmbientUrl = makeWindow(AMBIENT_URL);
  assert.throws(
    () => verifyRoleSpecificSender(policy(ambient, dashboard), dashboardWithAmbientUrl.webContents, dashboardWithAmbientUrl.mainFrame, 'desktop:voice-summon-submit'),
    /Untrusted desktop IPC sender/,
  );
  // Dashboard with a foreign URL.
  const dashboardWrongUrl = makeWindow('https://example.invalid/');
  assert.throws(
    () => verifyRoleSpecificSender(policy(ambient, dashboard), dashboardWrongUrl.webContents, dashboardWrongUrl.mainFrame, 'desktop:voice-state'),
    /Untrusted desktop IPC sender/,
  );
});

test('wrong sender (foreign WebContents) is refused in both roles', () => {
  const ambient = makeWindow(AMBIENT_URL);
  const dashboard = makeWindow(DASHBOARD_URL);
  const p = policy(ambient, dashboard);
  const impostorWithAmbientUrl = makeWindow(AMBIENT_URL);
  const impostorWithDashboardUrl = makeWindow(DASHBOARD_URL);
  assert.throws(
    () => verifyRoleSpecificSender(p, impostorWithAmbientUrl.webContents, impostorWithAmbientUrl.mainFrame, 'desktop:voice-state'),
    /Untrusted desktop IPC sender/,
  );
  assert.throws(
    () => verifyRoleSpecificSender(p, impostorWithDashboardUrl.webContents, impostorWithDashboardUrl.mainFrame, 'desktop:voice-summon-submit'),
    /Untrusted desktop IPC sender/,
  );
});

test('wrong frame (subframe) is refused in both roles', () => {
  const ambient = makeWindow(AMBIENT_URL);
  const dashboard = makeWindow(DASHBOARD_URL);
  const p = policy(ambient, dashboard);
  const ambientSubframe = { url: AMBIENT_URL } as never; // not sender.mainFrame
  assert.throws(
    () => verifyRoleSpecificSender(p, ambient.webContents, ambientSubframe, 'desktop:voice-state'),
    /Untrusted ambient IPC sender/,
  );
  const dashboardSubframe = { url: DASHBOARD_URL } as never;
  assert.throws(
    () => verifyRoleSpecificSender(p, dashboard.webContents, dashboardSubframe, 'desktop:voice-summon-submit'),
    /Untrusted desktop IPC sender/,
  );
  // Missing frame likewise fails closed.
  assert.throws(
    () => verifyRoleSpecificSender(p, ambient.webContents, undefined, 'desktop:voice-state'),
    /Untrusted ambient IPC sender/,
  );
});

test('destroyed windows and senders are refused', () => {
  const ambient = makeWindow(AMBIENT_URL);
  const dashboard = makeWindow(DASHBOARD_URL);
  const p = policy(ambient, dashboard);
  const destroyedAmbient = makeWindow(AMBIENT_URL, { destroyed: true });
  assert.throws(
    () => verifyRoleSpecificSender(p, destroyedAmbient.webContents, destroyedAmbient.mainFrame, 'desktop:voice-state'),
    /Untrusted desktop IPC sender/,
  );
  const destroyedDashboard = makeWindow(DASHBOARD_URL, { destroyed: true });
  assert.throws(
    () => verifyRoleSpecificSender(p, destroyedDashboard.webContents, destroyedDashboard.mainFrame, 'desktop:voice-state'),
    /Untrusted desktop IPC sender/,
  );
});

test('focus restriction on effectful dashboard channels is preserved', () => {
  const ambient = makeWindow(AMBIENT_URL);
  const unfocused = makeWindow(DASHBOARD_URL, { focused: false });
  const p = policy(ambient, unfocused);
  for (const channel of ['desktop:voice-summon-submit', 'desktop:voice-cancel', 'desktop:voice-summon-show']) {
    assert.throws(
      () => verifyRoleSpecificSender(p, unfocused.webContents, unfocused.mainFrame, channel),
      /Untrusted desktop IPC sender/,
      `unfocused dashboard must be refused ${channel}`,
    );
  }
});
