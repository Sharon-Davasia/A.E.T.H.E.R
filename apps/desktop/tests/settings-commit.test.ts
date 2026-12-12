/**
 * P5-B09 - the trusted voice-settings surface commits through its own
 * focused identity.  Regression pins:
 *
 *  1. focus-safe commit timing (the owner's untrusted-sender failure class:
 *     a blur caused by window focus loss must never fire the privileged
 *     write; the deferred edit must land on refocus or Enter - no silent
 *     abandonment);
 *  2. the security class stays untouched: `desktop:voice-settings` is NOT
 *     ambient-whitelisted, NOT reclassified read-only, and remains
 *     focus-bound.  A future weakening of any of these breaks this test.
 */
import assert from 'node:assert/strict';
import test from 'node:test';

import { ambientMayUse } from '../electron/ambient-window';
import { requiresFocusedSender } from '../electron/security';
import { FocusSafeSettingsCommit, type SettingsPatch } from '../src/settingsCommit';

test('blur with document focus commits the pending edit exactly once', () => {
  const sent: SettingsPatch[] = [];
  const commit = new FocusSafeSettingsCommit((patch) => sent.push(patch));
  commit.edit({ wakePhrase: 'hello aether' });
  assert.equal(commit.hasPending(), true);
  commit.fieldBlur(true);
  assert.deepEqual(sent, [{ wakePhrase: 'hello aether' }]);
  assert.equal(commit.hasPending(), false);
  // A later empty blur must not send anything.
  commit.fieldBlur(true);
  assert.equal(sent.length, 1);
});

test('blur caused by window focus loss never fires the privileged write (the observed failure class)', () => {
  const sent: SettingsPatch[] = [];
  const commit = new FocusSafeSettingsCommit((patch) => sent.push(patch));
  commit.edit({ wakePhrase: 'typed then alt-tabbed' });
  commit.fieldBlur(false);
  assert.deepEqual(sent, [], 'unfocused blur must not reach desktop:voice-settings');
  assert.equal(commit.hasPending(), true, 'the edit must stay pending, not be dropped');
});

test('the deferred edit lands when the window regains focus - no silent abandonment', () => {
  const sent: SettingsPatch[] = [];
  const commit = new FocusSafeSettingsCommit((patch) => sent.push(patch));
  commit.edit({ pushToTalkShortcut: 'Ctrl+Shift+Space' });
  commit.fieldBlur(false);
  assert.equal(sent.length, 0);
  commit.windowFocus();
  assert.deepEqual(sent, [{ pushToTalkShortcut: 'Ctrl+Shift+Space' }]);
});

test('Enter is an explicit focused commit', () => {
  const sent: SettingsPatch[] = [];
  const commit = new FocusSafeSettingsCommit((patch) => sent.push(patch));
  commit.edit({ followUpWindowSeconds: 9 });
  commit.enter();
  assert.deepEqual(sent, [{ followUpWindowSeconds: 9 }]);
});

test('several pending edits coalesce into one patch; flush never sends empty patches', () => {
  const sent: SettingsPatch[] = [];
  const commit = new FocusSafeSettingsCommit((patch) => sent.push(patch));
  commit.edit({ wakePhrase: 'a' });
  commit.edit({ wakePhrase: 'ab', followUpWindowSeconds: 6 });
  commit.enter();
  assert.deepEqual(sent, [{ wakePhrase: 'ab', followUpWindowSeconds: 6 }]);
  commit.windowFocus();
  commit.flush();
  assert.equal(sent.length, 1, 'no empty second patch');
});

test('security class untouched: voice-settings is not ambient, not read-only, still focus-bound', () => {
  assert.equal(
    ambientMayUse('desktop:voice-settings'),
    false,
    'desktop:voice-settings must NOT be ambient-whitelisted (B09 constraint)',
  );
  assert.equal(
    requiresFocusedSender('desktop:voice-settings'),
    true,
    'desktop:voice-settings must remain focus-bound privileged (not reclassified read-only)',
  );
});
