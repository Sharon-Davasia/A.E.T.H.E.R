import assert from 'node:assert/strict';
import test from 'node:test';
import { clearIfMatching, schedulePairingClipboardClear, type ClipboardTextPort } from '../electron/pairing-clipboard';

class FakeClipboard implements ClipboardTextPort {
  value = '';
  clears = 0;
  readText(): string { return this.value; }
  clear(): void { this.value = ''; this.clears += 1; }
}

test('pairing expiry clears only its own unchanged clipboard value', async () => {
  const clipboard = new FakeClipboard();
  clipboard.value = 'a'.repeat(32);
  const timer = schedulePairingClipboardClear(clipboard, clipboard.value, Date.now() + 15);
  assert.ok(timer);
  await new Promise(resolve => setTimeout(resolve, 35));
  assert.equal(clipboard.value, '');
  assert.equal(clipboard.clears, 1);
});

test('pairing expiry preserves newer unrelated clipboard contents', async () => {
  const clipboard = new FakeClipboard();
  const code = 'b'.repeat(32);
  clipboard.value = code;
  const timer = schedulePairingClipboardClear(clipboard, code, Date.now() + 15);
  assert.ok(timer);
  clipboard.value = 'user copied something else';
  await new Promise(resolve => setTimeout(resolve, 35));
  assert.equal(clipboard.value, 'user copied something else');
  assert.equal(clipboard.clears, 0);
});

test('cancellation safely awaits clipboard implementations and never clears unrelated contents', async () => {
  const clipboard = new FakeClipboard();
  clipboard.value = 'c'.repeat(32);
  assert.equal(await clearIfMatching(clipboard, clipboard.value), true);
  assert.equal(clipboard.clears, 1);
  clipboard.value = 'unrelated';
  assert.equal(await clearIfMatching(clipboard, 'd'.repeat(32)), false);
  assert.equal(clipboard.value, 'unrelated');
});
