import type { BrowserWindow, WebContents, WebFrameMain } from 'electron';
import { pathToFileURL } from 'node:url';

/**
 * Exact trusted-sender identity: the one main window, its own
 * WebContents, the main frame, and the exact renderer file URL.
 * This is the trust boundary for READ-ONLY state queries and must
 * work during startup, while the window is still hidden/unfocused.
 * It deliberately does NOT require window focus.
 */
export function isTrustedSender(
  window: BrowserWindow | undefined,
  sender: WebContents,
  frame: WebFrameMain | undefined,
  expectedFile: string,
): boolean {
  if (!window || window.isDestroyed() || sender !== window.webContents) return false;
  if (sender.isDestroyed() || !frame || frame !== sender.mainFrame) return false;
  try {
    return frame.url === pathToFileURL(expectedFile).href;
  } catch {
    return false;
  }
}

/**
 * Focus-bound trust for privileged, authorizing and effectful
 * operations: exact trusted identity PLUS the main window being
 * focused, so a background/unfocused renderer can never drive
 * approvals, mutations or launches.
 */
export function isFocusedTrustedSender(
  window: BrowserWindow | undefined,
  sender: WebContents,
  frame: WebFrameMain | undefined,
  expectedFile: string,
): boolean {
  return isTrustedSender(window, sender, frame, expectedFile) && window !== undefined && window.isFocused();
}

/**
 * IPC channels that expose only read-only state queries and are
 * therefore admitted on exact trusted identity alone (including
 * before first focus). EVERY channel not listed here - present or
 * future - defaults to the focus-bound privileged class (fail
 * closed).
 */
const READ_ONLY_IPC_CHANNELS: ReadonlySet<string> = new Set([
  'desktop:backend-status',
  'desktop:review-preview',
  'desktop:phase3-state',
  'desktop:phase3-lifecycle',
  'desktop:phase3-search-apps',
  'desktop:phase3-list-windows',
  'desktop:phase3-task',
  'desktop:phase3-receipt',
  // Phase 5 read-only voice/ambient state queries.  Effectful voice
  // commands (settings writes, consent changes, summon actions) remain in
  // the focus-bound privileged class and fail closed.
  'desktop:voice-state',
  'desktop:voice-health',
  'desktop:voice-task-pulse',
  'desktop:voice-notification-state',
  'desktop:voice-ambient-options',
]);

export function requiresFocusedSender(channel: string): boolean {
  return !READ_ONLY_IPC_CHANNELS.has(channel);
}

/**
 * Role-specific sender policy for surfaces that share IPC channels (the
 * dashboard and the ambient window).  Each role is admitted ONLY on its own
 * exact identity: its window's WebContents, the main frame, and the exact
 * file URL of the document that window actually loads (ambient.html for the
 * ambient surface, index.html for the dashboard).  Cross-role and inexact
 * senders fail closed with the refusal naming the role that was violated.
 */
export interface RoleSenderPolicy {
  ambientWindow: BrowserWindow | undefined;
  dashboardWindow: BrowserWindow | undefined;
  ambientFile: string;
  dashboardFile: string;
  /** Channels the ambient surface may use (never approval authority). */
  ambientMayUse: (channel: string) => boolean;
}

export type VerifiedSenderRole = 'ambient' | 'dashboard';

export function verifyRoleSpecificSender(
  policy: RoleSenderPolicy,
  sender: WebContents,
  frame: WebFrameMain | undefined,
  channel: string,
): VerifiedSenderRole {
  // Ambient surface: its own exact file identity, restricted to the
  // ambient allowlist.  Identity alone (no focus requirement): the ambient
  // overlay is designed to operate unfocused, and it holds no approval,
  // grant or execution authority.
  if (isTrustedSender(policy.ambientWindow, sender, frame, policy.ambientFile)) {
    if (!policy.ambientMayUse(channel)) {
      throw new Error('Untrusted ambient IPC sender');
    }
    return 'ambient';
  }
  if (
    policy.ambientWindow
    && !policy.ambientWindow.isDestroyed()
    && sender === policy.ambientWindow.webContents
  ) {
    // The ambient WebContents with a wrong URL or wrong frame is refused as
    // an ambient violation - it never falls through to the dashboard class.
    throw new Error('Untrusted ambient IPC sender');
  }
  // Dashboard: its own exact file identity plus the channel's focus class
  // (read-only queries on identity alone; effectful/privileged channels
  // focus-bound).  Deny-by-default for everything else.
  if (requiresFocusedSender(channel)) {
    if (!isFocusedTrustedSender(policy.dashboardWindow, sender, frame, policy.dashboardFile)) {
      throw new Error('Untrusted desktop IPC sender');
    }
  } else if (!isTrustedSender(policy.dashboardWindow, sender, frame, policy.dashboardFile)) {
    throw new Error('Untrusted desktop IPC sender');
  }
  return 'dashboard';
}
