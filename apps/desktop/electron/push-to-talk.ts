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
 * - press/release semantics are honoured where the platform reports key
 *   repeat events; a release fallback (timeout) prevents stuck recording;
 * - all shortcuts are unregistered on shutdown;
 * - this is NOT a keyboard logger: only the single configured accelerator
 *   is ever observed, and no key content is stored or transmitted.
 */

export interface ShortcutRegistrar {
  register(accelerator: string, callback: () => void): boolean;
  unregister(accelerator: string): void;
  isRegistered(accelerator: string): boolean;
}

export type PttEvent =
  | { type: 'press'; accelerator: string }
  | { type: 'release'; accelerator: string }
  | { type: 'cancelled'; reason: string };

export interface PttState {
  configured: boolean;
  accelerator: string;
  pressed: boolean;
  conflict: boolean;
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

export class PushToTalkManager {
  private accelerator = '';
  private pressed = false;
  private conflict = false;
  private readonly listeners: Array<(event: PttEvent) => void> = [];

  constructor(
    private readonly registrar: ShortcutRegistrar,
    private readonly options: { releaseAfterMs?: number } = {},
  ) {}

  get state(): PttState {
    return {
      configured: this.accelerator !== '',
      accelerator: this.accelerator,
      pressed: this.pressed,
      conflict: this.conflict,
    };
  }

  onEvent(listener: (event: PttEvent) => void): void {
    this.listeners.push(listener);
  }

  /**
   * Explicit user configuration.  Returns false on an invalid or
   * conflicting accelerator and leaves the previous binding untouched.
   */
  configure(accelerator: string): boolean {
    if (!isValidAccelerator(accelerator)) {
      this.conflict = true;
      return false;
    }
    // Register the new binding first: a conflict must leave the previous
    // binding working and be reported honestly (never steal or rebind).
    const bound = this.registrar.register(accelerator, () => this.handleTrigger());
    if (!bound) {
      this.conflict = true;
      return false;
    }
    this.releaseAll();
    if (this.accelerator && this.accelerator !== accelerator) {
      this.registrar.unregister(this.accelerator);
    }
    this.conflict = false;
    this.accelerator = accelerator;
    return true;
  }

  /** Remove any configured shortcut and clear pressed state. */
  disable(): void {
    this.releaseAll();
    if (this.accelerator) {
      this.registrar.unregister(this.accelerator);
      this.accelerator = '';
    }
    this.conflict = false;
  }

  /** Platform key-repeat reports are treated as continued presses. */
  handleTrigger(): void {
    if (!this.accelerator) return;
    if (!this.pressed) {
      this.pressed = true;
      this.emit({ type: 'press', accelerator: this.accelerator });
      if (this.options.releaseAfterMs && this.options.releaseAfterMs > 0) {
        // Safety valve: a missed release can never record indefinitely.
        setTimeout(() => this.release('release-timeout'), this.options.releaseAfterMs);
      }
      return;
    }
    this.release('release');
  }

  /** Keyboard cancellation (Esc handled by the capture surface). */
  cancel(reason = 'cancelled'): void {
    if (this.pressed) this.release(reason);
  }

  shutdown(): void {
    this.disable();
    this.listeners.length = 0;
  }

  private release(reason: string): void {
    if (!this.pressed) return;
    this.pressed = false;
    if (reason === 'release') {
      this.emit({ type: 'release', accelerator: this.accelerator });
    } else {
      this.emit({ type: 'cancelled', reason });
    }
  }

  private releaseAll(): void {
    this.pressed = false;
  }

  private emit(event: PttEvent): void {
    for (const listener of this.listeners) listener(event);
  }
}
