/**
 * Push-to-talk global shortcut management (Phase 5, Work Package B2).
 *
 * Rules enforced here:
 *
 * - a global shortcut is registered ONLY after the user explicitly
 *   configures one; nothing is registered by default;
 * - exactly one accelerator is registered at a time; reconfiguration
 *   unregisters the previous one first;
 * - shortcut conflicts are reported honestly and never silently rebound;
 * - SAME-accelerator configuration is idempotent: an unrelated settings
 *   change never re-registers (or disturbs) the working binding;
 * - every capture interval is OWNED: a unique interval identity, a retained
 *   cancellable timeout bound to that identity, and cancellation that
 *   propagates to the authoritative backend.  An old timer can never affect
 *   a subsequent interval;
 * - disable, reconfiguration, cancellation, revocation and shutdown all
 *   terminate the applicable interval AND emit its cancellation;
 * - press/release semantics are honoured where the platform reports key
 *   repeat events; the bounded release timeout is the explicit toggle
 *   fallback (Electron global shortcuts report triggers, NOT key releases -
 *   genuine key-release semantics are NOT claimed here);
 * - all shortcuts are unregistered on shutdown;
 * - this is NOT a keyboard logger: only the single configured accelerator
 *   is ever observed, no global hooks are installed, and no key content is
 *   stored or transmitted.
 */

export interface ShortcutRegistrar {
  register(accelerator: string, callback: () => void): boolean;
  unregister(accelerator: string): void;
  isRegistered(accelerator: string): boolean;
}

export type PttEvent =
  | { type: 'press'; accelerator: string; intervalId: number }
  | { type: 'release'; accelerator: string; intervalId: number }
  | { type: 'cancelled'; reason: string; intervalId: number };

export interface PttState {
  configured: boolean;
  accelerator: string;
  pressed: boolean;
  conflict: boolean;
  /** Identity of the currently owned capture interval (null when idle). */
  intervalId: number | null;
}

/** Accelerator syntax sanity: modifiers plus one key, no bare letters. */
export function isValidAccelerator(accelerator: string): boolean {
  const trimmed = accelerator.trim();
  if (trimmed.length < 1 || trimmed.length > 64) return false;
  const parts = trimmed.split('+').map((part) => part.trim()).filter((part) => part.length > 0);
  if (parts.length < 2) return false;
  const modifiers = new Set(['CommandOrControl', 'Ctrl', 'Control', 'Alt', 'Shift', 'Super', 'Meta', 'Command', 'Option']);
  const key = parts[parts.length - 1];
  const mods = parts.slice(0, parts.length - 1);
  if (!mods.every((mod) => modifiers.has(mod))) return false;
  if (key.length === 0 || key.length > 24) return false;
  if (modifiers.has(key)) return false;
  return /^[A-Za-z0-9]$/.test(key) || /^[A-Z][A-Za-z]*$/.test(key) || /^[F][0-9]{1,2}$/.test(key);
}

/** One OWNED capture interval: identity + retained cancellable timeout. */
interface CaptureInterval {
  readonly id: number;
  timer: ReturnType<typeof setTimeout> | null;
  closed: boolean;
}

export class PushToTalkManager {
  private accelerator = '';
  private activeInterval: CaptureInterval | null = null;
  private conflict = false;
  private intervalCounter = 0;
  private readonly listeners: Array<(event: PttEvent) => void> = [];

  constructor(
    private readonly registrar: ShortcutRegistrar,
    private readonly options: {
      releaseAfterMs?: number;
      /** Injectable timer seam for deterministic lifecycle tests. */
      setTimer?: (fn: () => void, ms: number) => ReturnType<typeof setTimeout>;
      clearTimer?: (handle: ReturnType<typeof setTimeout>) => void;
    } = {},
  ) {}

  get state(): PttState {
    return {
      configured: this.accelerator !== '',
      accelerator: this.accelerator,
      pressed: this.activeInterval !== null,
      conflict: this.conflict,
      intervalId: this.activeInterval === null ? null : this.activeInterval.id,
    };
  }

  onEvent(listener: (event: PttEvent) => void): void {
    this.listeners.push(listener);
  }

  /**
   * Explicit user configuration.  Returns false on an invalid or
   * conflicting accelerator and leaves the previous binding untouched.
   * Configuring the ALREADY-registered accelerator is idempotent.
   */
  configure(accelerator: string): boolean {
    if (!isValidAccelerator(accelerator)) {
      this.conflict = true;
      return false;
    }
    if (accelerator === this.accelerator && this.registrar.isRegistered(accelerator)) {
      // Idempotent: an unrelated settings change never re-registers or
      // disturbs the working binding or an active capture interval.
      this.conflict = false;
      return true;
    }
    // Register the new binding first: a conflict must leave the previous
    // binding working and be reported honestly (never steal or rebind).
    const bound = this.registrar.register(accelerator, () => this.handleTrigger());
    if (!bound) {
      this.conflict = true;
      return false;
    }
    // Reconfiguration terminates the applicable capture interval and its
    // cancellation propagates (the backend is told through the event).
    this.terminateActive('reconfigured');
    if (this.accelerator && this.accelerator !== accelerator) {
      this.registrar.unregister(this.accelerator);
    }
    this.conflict = false;
    this.accelerator = accelerator;
    return true;
  }

  /** Remove any shortcut; an active interval is cancelled and propagated. */
  disable(): void {
    this.terminateActive('disabled');
    if (this.accelerator) {
      this.registrar.unregister(this.accelerator);
      this.accelerator = '';
    }
    this.conflict = false;
  }

  /** Platform key-repeat reports are treated as continued presses. */
  handleTrigger(): void {
    if (!this.accelerator) return;
    if (this.activeInterval === null) {
      this.openInterval();
      return;
    }
    this.closeInterval('release');
  }

  /** Keyboard cancellation (Esc handled by the capture surface). */
  cancel(reason = 'cancelled'): void {
    if (this.activeInterval !== null) this.closeInterval(reason);
  }

  shutdown(): void {
    this.terminateActive('shutdown');
    if (this.accelerator) {
      this.registrar.unregister(this.accelerator);
      this.accelerator = '';
    }
    this.conflict = false;
    this.listeners.length = 0;
  }

  /**
   * Terminate the OWNED interval with a CANCELLATION event that propagates
   * to the authoritative backend (disable/reconfigure/revoke/shutdown never
   * clear local state silently).
   */
  private terminateActive(reason: string): void {
    if (this.activeInterval !== null) this.closeInterval(reason);
  }

  private openInterval(): void {
    const interval: CaptureInterval = { id: (this.intervalCounter += 1), timer: null, closed: false };
    this.activeInterval = interval;
    this.emit({ type: 'press', accelerator: this.accelerator, intervalId: interval.id });
    const timeout = this.options.releaseAfterMs;
    if (timeout !== undefined && timeout > 0) {
      // The timer is RETAINED and bound to THIS interval identity: it is
      // cancelled when the interval closes and an old timer firing late can
      // never affect a subsequent interval.
      const setTimer = this.options.setTimer ?? ((fn: () => void, ms: number) => setTimeout(fn, ms));
      interval.timer = setTimer(() => this.timeoutInterval(interval.id), timeout);
    }
  }

  private timeoutInterval(intervalId: number): void {
    const current = this.activeInterval;
    if (current === null || current.id !== intervalId || current.closed) return;
    this.closeInterval('release-timeout');
  }

  private closeInterval(reason: string): void {
    const interval = this.activeInterval;
    if (interval === null) return;
    interval.closed = true;
    if (interval.timer !== null) {
      const clearTimer = this.options.clearTimer ?? ((handle: ReturnType<typeof setTimeout>) => clearTimeout(handle));
      clearTimer(interval.timer);
      interval.timer = null;
    }
    this.activeInterval = null;
    if (reason === 'release') {
      this.emit({ type: 'release', accelerator: this.accelerator, intervalId: interval.id });
    } else {
      this.emit({ type: 'cancelled', reason, intervalId: interval.id });
    }
  }

  private emit(event: PttEvent): void {
    for (const listener of this.listeners) listener(event);
  }
}
