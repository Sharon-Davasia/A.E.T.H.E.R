/**
 * Phase 5 ambient window lifecycle and channel authority (Work Package F).
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

import {
  AmbientWindowManager,
  ambientIsReadOnly,
  ambientMayUse,
  ambientWindowOptions,
  type AmbientShell,
  type AmbientWindowOptions,
} from '../electron/ambient-window';

class FakeShell implements AmbientShell {
  visible = false;
  destroyed = false;
  ignoringMouse = true;
  /** Ordered presentation calls (P5-N01 window-ordering evidence). */
  calls: string[] = [];
  options: AmbientWindowOptions;

  constructor(options: AmbientWindowOptions) {
    this.options = options;
  }

  show(): void {
    this.calls.push('show');
    this.visible = true;
  }
  present(): void {
    this.calls.push('present');
    this.visible = true;
  }
  hide(): void {
    this.calls.push('hide');
    this.visible = false;
  }
  destroy(): void {
    this.calls.push('destroy');
    this.destroyed = true;
    this.visible = false;
  }
  setIgnoreMouseEvents(ignore: boolean): void {
    this.calls.push(`setIgnoreMouseEvents(${String(ignore)})`);
    this.ignoringMouse = ignore;
  }
  isDestroyed(): boolean {
    return this.destroyed;
  }
}

test('ghost by default: tray only, no window, no automatic capture', () => {
  const shells: FakeShell[] = [];
  const manager = new AmbientWindowManager((options) => {
    const shell = new FakeShell(options);
    shells.push(shell);
    return shell;
  });
  assert.equal(manager.current, 'ghost');
  assert.equal(manager.hasWindow, false);
  assert.equal(shells.length, 0);
});

test('window options forbid permanent always-on-top and keep sandboxing', () => {
  const options = ambientWindowOptions('summon');
  assert.equal(options.alwaysOnTop, false);
  assert.equal(options.webPreferences.sandbox, true);
  assert.equal(options.webPreferences.contextIsolation, true);
  assert.equal(options.webPreferences.nodeIntegration, false);
  assert.equal(options.webPreferences.preload, 'ambient');
});

test('summon shows an interactive panel; task pulse is click-through', () => {
  const shells: FakeShell[] = [];
  const manager = new AmbientWindowManager((options) => {
    const shell = new FakeShell(options);
    shells.push(shell);
    return shell;
  });
  manager.summon();
  assert.equal(manager.current, 'summon');
  assert.equal(shells[0]!.ignoringMouse, false);
  manager.taskPulse();
  assert.equal(manager.current, 'task-pulse');
  assert.equal(shells[0]!.ignoringMouse, true);
  manager.hide();
  assert.equal(shells[0]!.visible, false);
  // Hiding the panel is not exiting: the manager still exists for the tray.
  assert.equal(manager.current, 'hidden');
});

test('task pulse auto-hides after completion when configured', async () => {
  const shells: FakeShell[] = [];
  const manager = new AmbientWindowManager((options) => {
    const shell = new FakeShell(options);
    shells.push(shell);
    return shell;
  });
  manager.taskPulse(5);
  assert.equal(shells[0]!.visible, true);
  await new Promise((resolve) => setTimeout(resolve, 20));
  assert.equal(shells[0]!.visible, false);
});

test('ghost and shutdown destroy the window', () => {
  const shells: FakeShell[] = [];
  const manager = new AmbientWindowManager((options) => {
    const shell = new FakeShell(options);
    shells.push(shell);
    return shell;
  });
  manager.summon();
  manager.ghost();
  assert.equal(shells[0]!.destroyed, true);
  assert.equal(manager.hasWindow, false);
  manager.summon();
  manager.shutdown();
  assert.equal(manager.current, 'ghost');
});

test('ambient surfaces cannot reach approval or execution channels', () => {
  // Read-only state is allowed; benign summon commands are allowed.
  assert.equal(ambientMayUse('desktop:voice-state'), true);
  assert.equal(ambientMayUse('desktop:voice-summon-submit'), true);
  assert.equal(ambientIsReadOnly('desktop:voice-state'), true);
  assert.equal(ambientIsReadOnly('desktop:voice-summon-submit'), false);
  // Everything significant stays out (fail closed).
  for (const channel of [
    'desktop:live-approve',
    'desktop:record-review-outcome',
    'desktop:phase3-approve-operation',
    'desktop:workflow-prepare-edit',
    'desktop:coding-propose',
  ]) {
    assert.equal(ambientMayUse(channel), false, `${channel} must be refused for ambient surfaces`);
  }
});


// ---------------------------------------------------------------------------
// P5-N01: explicit Summon reliably presents the panel - window ordering and
// lifecycle.  No permanent always-on-top, no unsolicited focus stealing.
// ---------------------------------------------------------------------------

test('P5-N01: summon presents the panel interactably in the correct order', () => {
  const shells: FakeShell[] = [];
  const manager = new AmbientWindowManager((options) => {
    const shell = new FakeShell(options);
    shells.push(shell);
    return shell;
  });
  manager.summon();
  const shell = shells[0]!;
  assert.equal(shell.visible, true, 'the Summon panel is visibly presented');
  assert.equal(shell.ignoringMouse, false, 'the panel is usable');
  // Ordering: interactivity is restored BEFORE presentation raises it.
  assert.deepEqual(shell.calls, ['setIgnoreMouseEvents(false)', 'present']);
  // Summon never raises anything else - the dashboard is managed elsewhere
  // and is NEVER shown by the summon path (the observed coverage bug).
  assert.equal(shell.calls.includes('show'), false);
  // The window options still forbid permanent always-on-top.
  assert.equal(shell.options.alwaysOnTop, false);
});

test('P5-N01 lifecycle: re-summon presents in place; hide and ghost stay honest', () => {
  const shells: FakeShell[] = [];
  const manager = new AmbientWindowManager((options) => {
    const shell = new FakeShell(options);
    shells.push(shell);
    return shell;
  });
  manager.summon();
  manager.summon(); // re-present on the SAME window (no duplicate shells)
  assert.equal(shells.length, 1);
  assert.equal(shells[0]!.visible, true);
  assert.equal(shells[0]!.calls.filter((c) => c === 'present').length, 2);
  manager.hide();
  assert.equal(shells[0]!.visible, false, 'hidden, not destroyed');
  assert.equal(manager.current, 'hidden');
  manager.summon(); // summon after hide presents again on the same shell
  assert.equal(shells.length, 1);
  assert.equal(shells[0]!.visible, true);
  manager.ghost();
  assert.equal(shells[0]!.destroyed, true);
  assert.equal(manager.current, 'ghost');
  manager.summon(); // ghost -> summon creates a FRESH shell
  assert.equal(shells.length, 2);
  assert.equal(shells[1]!.visible, true);
});

test('P5-N01: the tray Summon handler never raises the dashboard (structural)', () => {
  const here = dirname(fileURLToPath(import.meta.url));
  const source = readFileSync(join(here, '..', 'electron', 'main.ts'), 'utf8');
  const summonHandler = source.split("label: 'Summon'")[1]?.split("label: 'Open dashboard'")[0] ?? '';
  assert.ok(summonHandler.includes('ambient.summon()'), 'Summon presents the ambient panel');
  assert.ok(
    !summonHandler.includes('mainWindow.show()'),
    'the Summon interaction must never raise the dashboard over the panel',
  );
});
