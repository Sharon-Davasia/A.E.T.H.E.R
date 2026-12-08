/**
 * Typed/summon submission must reach the REAL authenticated backend
 * request path (WP2): one request over the trusted channel
 * (voice.request.submit, routed to the backend voice service) — never an
 * auxiliary unauthenticated server, never a side channel.  The seam is the
 * same pure function the desktop:voice-summon-submit handler runs.
 */
import assert from 'node:assert/strict';
import test from 'node:test';

import { performSummonSubmit } from '../electron/voice-summon';

interface Call {
  kind: string;
  payload: Record<string, unknown>;
}

function recorder(
  results: Record<string, unknown> = {},
  failing: Set<string> = new Set(),
): {
  calls: Call[];
  backendRequest: (kind: string, payload: Record<string, unknown>) => Promise<unknown>;
} {
  const calls: Call[] = [];
  const backendRequest = async (kind: string, payload: Record<string, unknown>): Promise<unknown> => {
    calls.push({ kind, payload });
    if (failing.has(kind)) throw new Error('backend unavailable');
    return results[kind] ?? { status: 'ready', response: 'Sir, acknowledged.' };
  };
  return { calls, backendRequest };
}

test('typed text reaches the authenticated voice.request.submit path with source summon', async () => {
  const { calls, backendRequest } = recorder();
  const tracked: Array<string | null> = [];
  const outcome = await performSummonSubmit(backendRequest, 'Status report, Sir.', (id) => tracked.push(id));
  assert.equal(calls.length, 1);
  assert.equal(calls[0].kind, 'voice.request.submit');
  assert.deepEqual(calls[0].payload, { text: 'Status report, Sir.', source: 'summon' });
  assert.equal(outcome.submitted, true);
  if (outcome.submitted) {
    assert.equal(outcome.text, 'Status report, Sir.');
    assert.deepEqual(outcome.response, { status: 'ready', response: 'Sir, acknowledged.' });
  }
  assert.deepEqual(tracked, []);
});

test('typed text is bounded at 2000 characters before it enters the request', async () => {
  const { calls, backendRequest } = recorder();
  const long = 'x'.repeat(2100);
  const outcome = await performSummonSubmit(backendRequest, long, () => undefined);
  assert.equal(calls[0].payload.text, 'x'.repeat(2000));
  assert.equal((calls[0].payload.text as string).length, 2000);
  assert.equal(outcome.submitted, true);
});

test('empty or non-string input never reaches the backend', async () => {
  for (const raw of ['', '   \t ', 42, null, undefined, { text: 'injected' }]) {
    const { calls, backendRequest } = recorder();
    const outcome = await performSummonSubmit(backendRequest, raw, () => undefined);
    assert.equal(calls.length, 0, `no request for ${JSON.stringify(raw)}`);
    assert.deepEqual(outcome, {
      submitted: false,
      reply: { status: 'unavailable', reason: 'empty_request' },
    });
  }
});

test('a pending model response is completed via the same authenticated path', async () => {
  const { calls, backendRequest } = recorder({
    'voice.request.submit': {
      status: 'ready',
      responsePending: true,
      operationId: 'op-7',
    },
    'voice.conversation.result': { state: 'completed', response: 'Sir, the answer is 42.' },
  });
  const tracked: Array<string | null> = [];
  const outcome = await performSummonSubmit(backendRequest, 'The answer?', (id) => tracked.push(id));
  assert.equal(calls[0].kind, 'voice.request.submit');
  assert.equal(calls[1].kind, 'voice.conversation.result');
  assert.deepEqual(calls[1].payload, { operationId: 'op-7' });
  assert.equal(outcome.submitted, true);
  if (outcome.submitted) {
    const response = outcome.response as { responsePending: boolean; state: string; response: string };
    assert.equal(response.responsePending, false);
    assert.equal(response.state, 'completed');
    assert.equal(response.response, 'Sir, the answer is 42.');
  }
  assert.deepEqual(tracked, ['op-7', null]);
});

test('polling failure leaves the deterministic response authoritative and unmodified', async () => {
  const { calls, backendRequest } = recorder(
    { 'voice.request.submit': { status: 'ready', responsePending: true, operationId: 'op-9' } },
    new Set(['voice.conversation.result']),
  );
  const outcome = await performSummonSubmit(backendRequest, 'Anything new?', () => undefined);
  assert.equal(calls.length, 2, 'submit plus one poll attempt');
  assert.equal(outcome.submitted, true);
  if (outcome.submitted) {
    assert.deepEqual(outcome.response, { status: 'ready', responsePending: true, operationId: 'op-9' });
  }
});
