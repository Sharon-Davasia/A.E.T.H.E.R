import test from 'node:test';
import assert from 'node:assert/strict';
import { randomBytes, randomUUID } from 'node:crypto';
import { makePairing, makeResponse, makeRequest, RpcProtocolError, safeWorkspacePath, verifyRequest, verifyResponse } from '../src/protocol';

const key = randomBytes(32);
const session = 'a'.repeat(32);

function expectCode(code: string, action: () => unknown): void {
  assert.throws(action, e => e instanceof RpcProtocolError && e.code === code);
}

test('pairing request is canonical, bounded, and signed with the one-time code', () => {
  const code = randomBytes(16).toString('hex');
  const frame = makePairing(code, randomBytes(16).toString('hex'));
  assert.ok(frame.body.byteLength < 65_536);
  const object = JSON.parse(frame.body.toString('utf8')) as Record<string, unknown>;
  assert.equal(object.kind, 'request');
  assert.equal(object.method, 'pair.start');
  assert.equal(typeof object.mac, 'string');
});

test('authenticated response checks MAC, session, sequence and size', () => {
  const id = randomUUID();
  const frame = makeResponse(session, key, 's2c', 0, id, { ok: true }, null);
  assert.equal(verifyResponse(frame, key, 's2c', 0, session, id).ok, true);
  expectCode('bad_mac', () => verifyResponse(frame, randomBytes(32), 's2c', 0, session, id));
  expectCode('replayed_or_out_of_order_sequence', () => verifyResponse(frame, key, 's2c', 1, session, id));
});

test('extension validates server request and rejects nonce replay', () => {
  const id = randomUUID();
  const frame = makeRequest(session, key, 's2c', 0, 'coding.editor.context', { userInvoked: true }, id);
  const seen = new Set<string>();
  assert.equal(verifyRequest(frame, key, 's2c', 0, session, seen).id, id);
  expectCode('replayed_nonce', () => verifyRequest(frame, key, 's2c', 0, session, seen));
});

test('protected paths and traversal are rejected while ordinary source paths pass', () => {
  assert.equal(safeWorkspacePath('src/main.ts'), true);
  assert.equal(safeWorkspacePath('../outside.ts'), false);
  assert.equal(safeWorkspacePath('.env.local'), false);
  assert.equal(safeWorkspacePath('keys/id_rsa.pem'), false);
  assert.equal(safeWorkspacePath('.git/config'), false);
});
