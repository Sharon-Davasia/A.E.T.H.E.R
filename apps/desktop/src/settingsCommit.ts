/**
 * Focus-safe commit timing for the trusted voice-settings surface (P5-B09).
 *
 * The settings writes (`desktop:voice-settings`) are effectful and stay in
 * the focus-bound privileged class.  The failure the owner observed was a
 * TIMING defect in the trusted settings surface itself: text edits were
 * committed on input blur, and a blur caused by the WINDOW losing focus
 * fired the privileged write while the dashboard was no longer focused -
 * correctly refused as an untrusted sender.
 *
 * This controller keeps every write on the intended trusted settings
 * surface (the dashboard) and moves the commit to moments when that surface
 * is provably focused: in-window blur, Enter, or the window regaining
 * focus.  It never whitelists a channel, weakens an origin check, or
 * reclassifies the write as read-only - the security class is untouched.
 */

export type SettingsPatch = Record<string, unknown>;
export type SettingsCommit = (patch: SettingsPatch) => void;

export class FocusSafeSettingsCommit {
  private pending: SettingsPatch = {};

  constructor(private readonly commit: SettingsCommit) {}

  /** Record a pending edit (or several) without sending anything. */
  edit(patch: SettingsPatch): void {
    Object.assign(this.pending, patch);
  }

  /** Input blur: commit only when the document still has focus. */
  fieldBlur(documentHasFocus: boolean): void {
    if (documentHasFocus) {
      this.flush();
    }
  }

  /** Explicit in-window keyboard commit (Enter). */
  enter(): void {
    this.flush();
  }

  /** The window regained focus: deliver any deferred edits. */
  windowFocus(): void {
    this.flush();
  }

  hasPending(): boolean {
    return Object.keys(this.pending).length > 0;
  }

  /** Send the accumulated patch exactly once; never sends an empty patch. */
  flush(): void {
    if (Object.keys(this.pending).length === 0) {
      return;
    }
    const patch = this.pending;
    this.pending = {};
    this.commit(patch);
  }
}
