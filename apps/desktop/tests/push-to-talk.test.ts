/**
 * Phase 5 push-to-talk shortcut management (Work Package B2).
 */
import assert from 'node:assert/strict';
import test from 'node:test';

import { PushToTalkManager, isValidAccelerator, type PttEvent, type ShortcutRegistrar } from '../electron/push-to-talk';

class FakeRegistrar implements ShortcutRegistrar {
  registered = new Map<string, () => void>();
  conflicts = new Set<string>();

  register(accelerator: string, callback: () => void): boolean {
    if (this.conflicts.has(accelerator)) return false;
    this.registered.set(accelerator, callback);
    return true;
  }

  unregister(accelerator: string): void {
    this.registered.delete(accelerator);
  }

  isRegistered(accelerator: string): boolean {
    return this.registered.has(accelerator);
  }
}

test('no global shortcut is registered until explicitly configured', () => {
  const registrar = new FakeRegistrar();
  const manager = new PushToTalkManager(registrar);
  assert.equal(manager.state.configured, false);
  assert.equal(registrar.registered.size, 0);
});

test('accelerator validation rejects bare keys and junk', () => {
  assert.equal(isValidAccelerator('Ctrl+Shift+Space'), true);
  assert.equal(isValidAccelerator('CommandOrControl+Alt+P'), true);
  assert.equal(isValidAccelerator('F9'), false); // no modifier -> ambiguous
  assert.equal(isValidAccelerator('Ctrl+'), false);
  assert.equal(isValidAccelerator('Ctrl+Shift+'), false);
  assert.equal(isValidAccelerator('Space'), false);
});

test('conflicts are reported honestly and keep the previous binding', () => {
  const registrar = new FakeRegistrar();
  const manager = new PushToTalkManager(registrar);
  assert.equal(manager.configure('Ctrl+Shift+Space'), true);
  registrar.conflicts.add('Ctrl+Alt+P');
  assert.equal(manager.configure('Ctrl+Alt+P'), false);
  assert.equal(manager.state.conflict, true);
  assert.equal(manager.state.accelerator, 'Ctrl+Shift+Space');
});

test('reconfiguration unregisters the previous shortcut', () => {
  const registrar = new FakeRegistrar();
  const manager = new PushToTalkManager(registrar);
  manager.configure('Ctrl+Shift+Space');
  manager.configure('Ctrl+Alt+P');
  assert.equal(registrar.registered.has('Ctrl+Shift+Space'), false);
  assert.equal(registrar.registered.has('Ctrl+Alt+P'), true);
});

test('press/release semantics and keyboard cancellation', () => {
  const registrar = new FakeRegistrar();
  const manager = new PushToTalkManager(registrar);
  const events: PttEvent[] = [];
  manager.onEvent((event) => events.push(event));
  manager.configure('Ctrl+Shift+Space');
  registrar.registered.get('Ctrl+Shift+Space')!();
  registrar.registered.get('Ctrl+Shift+Space')!(); // key repeat == release
  assert.deepEqual(
    events.map((event) => event.type),
    ['press', 'release'],
  );
  registrar.registered.get('Ctrl+Shift+Space')!();
  manager.cancel('escape');
  assert.equal(events[events.length - 1]!.type, 'cancelled');
  assert.equal(manager.state.pressed, false);
});

test('disable and shutdown clean up registered shortcuts', () => {
  const registrar = new FakeRegistrar();
  const manager = new PushToTalkManager(registrar);
  manager.configure('Ctrl+Shift+Space');
  manager.shutdown();
  assert.equal(registrar.registered.size, 0);
  assert.equal(manager.state.configured, false);
});
