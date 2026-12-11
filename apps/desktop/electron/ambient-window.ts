/**
 * Ambient HUD window lifecycle (Phase 5, Work Package F).
 *
 * ADR-010 four-state interaction lifecycle:
 *
 * - Ghost: tray presence only; no window, no overlay, no automatic capture.
 * - Summon: transient compact command panel; no focus stealing.
 * - Task Pulse: compact progress indicator; auto-hide after completion.
 * - Dashboard: the existing trusted main window (managed elsewhere).
 *
 * The ambient window is informational: it holds NO approval authority and
 * its preload exposes only read-only state and benign summon commands.
 * An intentional interaction switches to a trusted focusable surface
 * (the dashboard or the dedicated approval window); destructive approvals
 * are never placed behind an ambient click-through HUD.
 */

export type AmbientRole = 'summon' | 'task-pulse';

export interface AmbientWindowOptions {
  show: boolean;
  frame: boolean;
  skipTaskbar: boolean;
  alwaysOnTop: boolean;
  focusable: boolean;
  webPreferences: {
    preload: 'ambient';
    sandbox: true;
    contextIsolation: true;
    nodeIntegration: false;
    webSecurity: true;
  };
}

/**
 * Deterministic window configuration per role.  `focusable: false` keeps
 * Summon from stealing focus during work; interactive summon fields raise
 * focus through an explicit user gesture (handled by the shell).
 */
export function ambientWindowOptions(role: AmbientRole): AmbientWindowOptions {
  return {
    show: false,
    frame: false,
    skipTaskbar: true,
    alwaysOnTop: false, // no permanent always-on-top during productive work
    focusable: role === 'summon',
    webPreferences: {
      preload: 'ambient',
      sandbox: true,
      contextIsolation: true,
      nodeIntegration: false,
      webSecurity: true,
    },
  };
}

export interface AmbientShell {
  show(): void;
  /**
   * P5-N01: reliably PRESENT the panel on explicit user interaction -
   * visible, raised above other application windows and focused.  The raise
   * is TRANSIENT: never permanent always-on-top, never unsolicited focus
   * stealing (presentation is only ever called from an explicit summon).
   */
  present(): void;
  hide(): void;
  destroy(): void;
  setIgnoreMouseEvents(ignore: boolean): void;
  isDestroyed(): boolean;
}

export type AmbientState = 'ghost' | 'summon' | 'task-pulse' | 'hidden';

/**
 * Owns the single ambient window.  Only one ambient surface exists at a
 * time; roles switch in place.  Everything degrades to Ghost on shutdown.
 */
export class AmbientWindowManager {
  private state: AmbientState = 'ghost';
  private window: AmbientShell | null = null;
  private autoHideTimer: ReturnType<typeof setTimeout> | null = null;

  constructor(
    private readonly createShell: (options: AmbientWindowOptions) => AmbientShell,
    private readonly now: () => number = () => Date.now(),
  ) {}

  get current(): AmbientState {
    return this.state;
  }

  get hasWindow(): boolean {
    return this.window !== null && !this.window.isDestroyed();
  }

  summon(): void {
    this.clearAutoHide();
    this.ensureWindow('summon');
    this.state = 'summon';
    // Explicit interaction (P5-N01): the panel becomes interactable and is
    // reliably presented ABOVE the dashboard - ordering matters.
    this.window?.setIgnoreMouseEvents(false);
    this.window?.present();
  }

  /** Task Pulse: informational regions stay click-through. */
  taskPulse(autoHideAfterMs: number | null = null): void {
    this.clearAutoHide();
    this.ensureWindow('task-pulse');
    this.state = 'task-pulse';
    this.window?.setIgnoreMouseEvents(true);
    this.window?.show();
    if (autoHideAfterMs !== null && autoHideAfterMs >= 0) {
      this.autoHideTimer = setTimeout(() => this.hide(), autoHideAfterMs);
    }
  }

  /** Hide the dashboard/ambient window is NOT exit; Ghost stays in tray. */
  hide(): void {
    this.clearAutoHide();
    this.window?.hide();
    this.state = 'hidden';
  }

  /** Ghost: no visible surface at all. */
  ghost(): void {
    this.clearAutoHide();
    if (this.window && !this.window.isDestroyed()) {
      this.window.destroy();
    }
    this.window = null;
    this.state = 'ghost';
  }

  shutdown(): void {
    this.ghost();
    this.state = 'ghost';
  }

  private ensureWindow(role: AmbientRole): void {
    if (this.window && !this.window.isDestroyed()) return;
    this.window = this.createShell(ambientWindowOptions(role));
  }

  private clearAutoHide(): void {
    if (this.autoHideTimer !== null) {
      clearTimeout(this.autoHideTimer);
      this.autoHideTimer = null;
    }
    void this.now;
  }
}

/**
 * Which IPC channels an ambient surface may use.  Everything not listed is
 * refused by the main-side dispatcher (fail closed).  Ambient windows can
 * never reach approval, grant or execution channels.
 */
const AMBIENT_READONLY_CHANNELS: ReadonlySet<string> = new Set([
  'desktop:voice-state',
  'desktop:voice-health',
  'desktop:voice-task-pulse',
  'desktop:voice-notification-state',
  // P5-N21 (P1): bounded recovery of the current authorized operation view
  // when Summon is explicitly opened (read-only).
  'desktop:voice-recognition-snapshot',
]);

const AMBIENT_COMMAND_CHANNELS: ReadonlySet<string> = new Set([
  'desktop:voice-summon-submit',
  'desktop:voice-cancel',
  'desktop:voice-summon-hide',
]);

export function ambientMayUse(channel: string): boolean {
  return AMBIENT_READONLY_CHANNELS.has(channel) || AMBIENT_COMMAND_CHANNELS.has(channel);
}

export function ambientIsReadOnly(channel: string): boolean {
  return AMBIENT_READONLY_CHANNELS.has(channel);
}
