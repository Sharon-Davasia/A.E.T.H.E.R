/**
 * Phase 5 ambient window lifecycle and channel authority (Work Package F).
 */
import assert from 'node:assert/strict';
import test from 'node:test';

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
  options: AmbientWindowOptions;

  constructor(options: AmbientWindowOptions) {
    this.options = options;
  }

  show(): void {
    this.visible = true;
  }
  hide(): void {
    this.visible = false;
  }
  destroy(): void {
    this.destroyed = true;
    this.visible = false;
  }
  setIgnoreMouseEvents(ignore: boolean): void {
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
