/**
 * Ordinary-launch isolated Electron profile resolution.
 *
 * The first native launch must not touch the owner's existing application
 * data.  When the launcher passes `--user-data-dir <absolute path>`, the
 * ordinary (non Native-04) launch confines `userData`/`sessionData` to that
 * directory before Chromium creates any renderer storage.  A missing switch
 * means "no isolation requested" (the packaged/default behaviour); a
 * non-absolute value is refused fail-closed.  Native-04 keeps its own
 * separately-bound profile contract and never routes through here.
 */
import { isAbsolute } from 'node:path';

export function resolveIsolatedProfile(switchValue: string): string | null {
  if (!switchValue) return null;
  if (!isAbsolute(switchValue)) {
    throw new Error('isolated desktop profile must be an absolute path');
  }
  return switchValue;
}
