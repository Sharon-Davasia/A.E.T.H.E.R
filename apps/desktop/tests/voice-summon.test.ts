/**
 * Typed/summon submission must reach the REAL authenticated backend
 * request path (WP2): one request over the trusted channel
 * (voice.request.submit, routed to the backend voice service) — never an
 * auxiliary unauthenticated server, never a side channel.  The seam is the
 * same pure function the desktop:voice-summon-submit handler runs, now on
 * the owned bounded conversation-operation lifecycle (P5-B04).
 */
import assert from 'node:assert/strict';
import test from 'node:test';

import { ConversationOperationOwner, type ConversationView } from '../electron/conversation-operation';
import {
  performSummonSubmit,
  shouldBroadcastSummon,
  summonReply,
} from '../electron/voice-summon';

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
  owner: ConversationOperationOwner;
  views: ConversationView[];
} {
  const calls: Call[] = [];
  const backendRequest = async (kind: string, payload: Record<string, unknown>): Promise<unknown> => {
    calls.push({ kind, payload });
    if (failing.has(kind)) throw new Error('backend unavailable');
    return results[kind] ?? { status: 'ready', response: 'Sir, acknowledged.' };
  };
  const views: ConversationView[] = [];
  const owner = new ConversationOperationOwner({
    backendRequest,
    onState: (view) => views.push(view),
    pollIntervalMs: 1,
    safetyCapMs: 2_000,
    sleep: async () => undefined,
  });
  return { calls, backendRequest, owner, views };
}

test('typed text reaches the authenticated voice.request.submit path with source summon', async () => {
  const { calls, owner, views } = recorder();
  const outcome = await performSummonSubmit(owner, 'Status report, Sir.');
  assert.equal(calls.length, 1);
  assert.equal(calls[0].kind, 'voice.request.submit');
  assert.deepEqual(calls[0].payload, { text: 'Status report, Sir.', source: 'summon' });
  assert.equal(outcome.submitted, true);
  if (outcome.submitted) {
    assert.equal(outcome.text, 'Status report, Sir.');
    assert.equal(outcome.view.state, 'completed');
    assert.equal(outcome.view.response, 'Sir, acknowledged.');
  }
  assert.deepEqual(views.map((v) => v.state), ['loading', 'completed']);
});

test('typed text is bounded at 2000 characters before it enters the request', async () => {
  const { calls, owner } = recorder();
  const long = 'x'.repeat(2100);
  const outcome = await performSummonSubmit(owner, long);
  assert.equal(calls[0].payload.text, 'x'.repeat(2000));
  assert.equal((calls[0].payload.text as string).length, 2000);
  assert.equal(outcome.submitted, true);
});

test('empty or non-string input never reaches the backend', async () => {
  for (const raw of ['', '   \t ', 42, null, undefined, { text: 'injected' }]) {
    const { calls, owner } = recorder();
    const outcome = await performSummonSubmit(owner, raw);
    assert.equal(calls.length, 0, `no request for ${JSON.stringify(raw)}`);
    assert.deepEqual(outcome, {
      submitted: false,
      reply: { status: 'unavailable', reason: 'empty_request' },
    });
  }
});

test('a pending model response is owned to completion via the same authenticated path', async () => {
  const { calls, owner } = recorder({
    'voice.request.submit': {
      status: 'ready',
      responsePending: true,
      operationId: 'op-7',
    },
    'voice.conversation.result': { state: 'completed', response: 'Sir, the answer is 42.' },
  });
  const outcome = await performSummonSubmit(owner, 'The answer?');
  assert.equal(calls[0].kind, 'voice.request.submit');
  assert.equal(calls[1].kind, 'voice.conversation.result');
  assert.deepEqual(calls[1].payload, { operationId: 'op-7' });
  assert.equal(outcome.submitted, true);
  if (outcome.submitted) {
    assert.equal(outcome.view.state, 'completed');
    assert.equal(outcome.view.operationId, 'op-7');
    assert.equal(outcome.view.response, 'Sir, the answer is 42.');
  }
});

test('a transport failure during polling is retried - the result is never silently abandoned', async () => {
  let polls = 0;
  const calls: Call[] = [];
  const backendRequest = async (kind: string, payload: Record<string, unknown>): Promise<unknown> => {
    calls.push({ kind, payload });
    if (kind === 'voice.request.submit') {
      return { status: 'ready', responsePending: true, operationId: 'op-9' };
    }
    polls += 1;
    if (polls < 3) throw new Error('transient');
    return { state: 'completed', response: 'Answer after recovery.' };
  };
  const views: ConversationView[] = [];
  const owner = new ConversationOperationOwner({
    backendRequest,
    onState: (view) => views.push(view),
    pollIntervalMs: 1,
    safetyCapMs: 2_000,
    sleep: async () => undefined,
  });
  const outcome = await performSummonSubmit(owner, 'Anything new?');
  assert.equal(outcome.submitted, true);
  if (outcome.submitted) {
    assert.equal(outcome.view.state, 'completed');
    assert.equal(outcome.view.response, 'Answer after recovery.');
  }
  assert.ok(polls >= 3, 'polling continued past the transport failures');
});

test('P1-1 end-to-end: the approved failure-code vocabulary propagates through the summon seam', async () => {
  const { owner } = recorder({
    'voice.request.submit': { status: 'ready', responsePending: true, operationId: 'op-e2e' },
    'voice.conversation.result': {
      state: 'unavailable',
      failureCode: 'runtime_version_mismatch',
    },
  });
  const outcome = await performSummonSubmit(owner, 'Hello Aether. Introduce yourself to me in two short sentences.');
  assert.equal(outcome.submitted, true);
  if (outcome.submitted) {
    assert.equal(outcome.view.state, 'failed');
    assert.equal(outcome.view.failure, 'runtime_version_mismatch');
    assert.equal(outcome.view.response, null);
    assert.equal(outcome.superseded, false);
    // Presentation carries the canonical fields only - never raw protocol JSON.
    assert.ok(!('responsePending' in (outcome.view as Record<string, unknown>)));
  }
});

test('P0-3 presentation seam: superseded outcomes are never published; owned outcomes are', () => {
  const owned = {
    submitted: true as const,
    text: 'hi',
    view: {
      state: 'completed' as const,
      operationId: 'op-1',
      text: 'hi',
      response: 'answer',
      speech: null,
      failure: null,
    },
    superseded: false,
  };
  assert.equal(shouldBroadcastSummon(owned), true);
  assert.deepEqual(summonReply(owned), owned.view);
  const superseded = { ...owned, superseded: true };
  assert.equal(shouldBroadcastSummon(superseded), false, 'a superseded return value is never broadcast');
  assert.deepEqual(summonReply(superseded), { status: 'unavailable', reason: 'superseded' });
  const refused = {
    submitted: false as const,
    reply: { status: 'unavailable' as const, reason: 'duplicate_submission' },
  };
  assert.equal(shouldBroadcastSummon(refused), false);
  assert.deepEqual(summonReply(refused), refused.reply);
});
