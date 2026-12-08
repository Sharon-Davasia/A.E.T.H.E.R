/**
 * Ordinary-launch isolated Electron profile resolution (Phase 5 Part B
 * provisioning closure).  The first native launch must isolate BOTH the
 * Electron user data and the backend storage from the owner's existing
 * application data: the backend side is covered by the AETHER_FIXTURE_DB ->
 * AETHER_APP_DB launch-spec path, and this module covers the Electron side.
 *
 * Contract: a missing `--user-data-dir` switch keeps the packaged/default
 * behaviour (null); an absolute switch value isolates `userData`/
 * `sessionData`; anything non-absolute is refused fail-closed.  Native-04's
 * separately-bound profile contract does not route through here.
 */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { resolveIsolatedProfile } from '../electron/desktop-profile';

const here = fileURLToPath(new URL('.', import.meta.url));

const absoluteProfile = join('opt', 'aether-dev-profile').startsWith('opt')
  ? '/opt/aether-dev-profile'
  : 'D:\\AETHER-Phase5-Runtimes\\dev-storage\\electron-profile';

test('missing switch requests no isolation (packaged/default behaviour preserved)', () => {
  assert.equal(resolveIsolatedProfile(''), null);
});

test('absolute user-data-dir is accepted as the isolated profile', () => {
  assert.equal(resolveIsolatedProfile(absoluteProfile), absoluteProfile);
});

test('relative profile paths are refused fail-closed', () => {
  assert.throws(
    () => resolveIsolatedProfile('relative-profile-dir'),
    /absolute path/,
  );
});

test('main.ts wires the ordinary-launch isolation before app ready', () => {
  const source = readFileSync(
    join(here, '..', 'electron', 'main.ts'),
    'utf8',
  );
  const wiring = source.indexOf('resolveIsolatedProfile(app.commandLine.getSwitchValue');
  const ready = source.indexOf('app.whenReady()');
  assert.notEqual(wiring, -1, 'main.ts must resolve the isolated profile');
  assert.ok(wiring < ready, 'profile paths must be set before Chromium storage exists');
  assert.ok(
    source.includes("app.setPath('userData', isolatedProfile)"),
    'main.ts must confine userData to the isolated profile',
  );
  assert.ok(
    source.includes("app.setPath('sessionData', isolatedProfile)"),
    'main.ts must confine sessionData to the isolated profile',
  );
});
