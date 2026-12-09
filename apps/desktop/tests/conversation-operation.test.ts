/**
 * P5-B04 - owned bounded asynchronous conversation-operation lifecycle.
 *
 * Regression pins the exact failure classes the owner observed on native
 * Windows hardware and the required corrections:
 *  - delayed completion beyond the old 40 x 250 ms window is COLLECTED
 *    (no silent `responsePending: true` abandonment);
 *  - lifecycle states loading -> generating -> completed | failed |
 *    cancelled with the EXACT operation identity in every view;
 *  - Stop = exact-op cancellation, and a completion racing the
 *    cancellation is REJECTED (the cancelled state stands);
 *  - duplicate submissions while an operation is in flight are refused;
 *  - a superseded collector never presents a stale completion;
 *  - terminal failures are surfaced as bounded sanitized reasons;
 *  - the presentation payload is the canonical answer string - never raw
 *    protocol JSON.
 */
import assert from 'node:assert/strict';
import test from 'node:test';

import { ConversationOperationOwner, type ConversationView } from '../electron/conversation-operation';

interface Call {
  kind: string;
  payload: Record<string, unknown>;
}

function backend(
  answers: {
    submit?: unknown;
    results?: unknown[] | ((call: number) => unknown);
    cancel?: unknown;
  } = {},
): {
  calls: Call[];
  backendRequest: (kind: string, payload: Record<string, unknown>) => Promise<unknown>;
} {
  const calls: Call[] = [];
  let pollCount = 0;
  const backendRequest = async (kind: string, payload: Record<string, unknown>): Promise<unknown> => {
    calls.push({ kind, payload });
    if (kind === 'voice.request.submit') {
      return answers.submit ?? { status: 'ready', response: 'deterministic' };
    }
    if (kind === 'voice.conversation.cancel') {
      return answers.cancel ?? { status: 'ready', cancelled: true };
    }
    if (kind === 'voice.conversation.result') {
      const list = answers.results;
      if (typeof list === 'function') return list(pollCount++);
      const idx = Math.min(pollCount, (list ?? []).length - 1);
      pollCount += 1;
      return (list ?? [{ state: 'completed', response: '' }])[idx];
    }
    return { status: 'ready' };
  };
  return { calls, backendRequest };
}

function ownerWith(
  backendRequest: (kind: string, payload: Record<string, unknown>) => Promise<unknown>,
  opts: { pollIntervalMs?: number; safetyCapMs?: number } = {},
): { owner: ConversationOperationOwner; views: ConversationView[] } {
  const views: ConversationView[] = [];
  const owner = new ConversationOperationOwner({
    backendRequest,
    onState: (view) => views.push(view),
    pollIntervalMs: opts.pollIntervalMs ?? 1,
    safetyCapMs: opts.safetyCapMs ?? 2_000,
    // Yield a macrotask per poll so test timers interleave (a zero-cost
    // async sleep would spin microtasks and starve the event loop).
    sleep: () => new Promise((resolve) => setImmediate(resolve)),
  });
  return { owner, views };
}

test('deterministic response completes with its canonical answer - never protocol JSON', async () => {
  const { calls, backendRequest } = backend({
    submit: { status: 'ready', response: 'Sir, acknowledged.' },
  });
  const { owner, views } = ownerWith(backendRequest);
  const outcome = await owner.submit('Status report, Sir.');
  assert.equal(calls[0].kind, 'voice.request.submit');
  assert.deepEqual(calls[0].payload, { text: 'Status report, Sir.', source: 'summon' });
  assert.equal(outcome.submitted, true);
  if (outcome.submitted) {
    assert.equal(outcome.view.state, 'completed');
    assert.equal(outcome.view.response, 'Sir, acknowledged.');
  }
  assert.deepEqual(
    views.map((v) => v.state),
    ['loading', 'completed'],
  );
});

test('async operation collects the canonical answer with exact operation identity', async () => {
  const { calls, backendRequest } = backend({
    submit: { status: 'ready', responsePending: true, operationId: 'op-7' },
    results: [
      { state: 'pending' },
      { state: 'pending' },
      { state: 'completed', response: 'Sir, the answer is 42.' },
    ],
  });
  const { owner, views } = ownerWith(backendRequest);
  const outcome = await owner.submit('The answer?');
  assert.equal(outcome.submitted, true);
  if (outcome.submitted) {
    assert.equal(outcome.view.state, 'completed');
    assert.equal(outcome.view.operationId, 'op-7');
    assert.equal(outcome.view.response, 'Sir, the answer is 42.');
    assert.equal(typeof outcome.view.response, 'string', 'presentation is the canonical string');
  }
  assert.deepEqual(
    views.map((v) => v.state),
    ['loading', 'generating', 'completed'],
    'state transitions are emitted once each (loading -> generating -> terminal)',
  );
  assert.ok(views.every((v) => v.operationId === null || v.operationId === 'op-7'));
  assert.equal(calls[1].kind, 'voice.conversation.result');
  assert.deepEqual(calls[1].payload, { operationId: 'op-7' });
});

test('delayed completion FAR beyond the old 40 x 250 ms window is still collected (no abandonment)', async () => {
  let polls = 0;
  const { backendRequest } = backend({
    submit: { status: 'ready', responsePending: true, operationId: 'op-slow' },
    results: () => {
      polls += 1;
      // Completes on poll 500 - the old fixed 40-poll window had long
      // abandoned this operation with a silent pending ack.
      if (polls >= 500) return { state: 'completed', response: 'Late but owned.' };
      return { state: 'pending' };
    },
  });
  const { owner } = ownerWith(backendRequest);
  const outcome = await owner.submit('A slow question.');
  assert.equal(outcome.submitted, true);
  if (outcome.submitted) {
    assert.equal(outcome.view.state, 'completed');
    assert.equal(outcome.view.response, 'Late but owned.');
  }
  assert.equal(polls, 500);
});

test('duplicate submission while an operation is in flight is refused without a backend call', async () => {
  let release: ((value: unknown) => void) | null = null;
  const calls: Call[] = [];
  const backendRequest = async (kind: string, payload: Record<string, unknown>): Promise<unknown> => {
    calls.push({ kind, payload });
    if (kind === 'voice.request.submit') {
      return { status: 'ready', responsePending: true, operationId: 'op-dup' };
    }
    if (kind === 'voice.conversation.result') {
      return new Promise((resolve) => {
        release = resolve; // hold the first operation open
      });
    }
    return { status: 'ready' };
  };
  const { owner } = ownerWith(backendRequest);
  const first = owner.submit('First');
  await new Promise((resolve) => setTimeout(resolve, 5));
  const second = await owner.submit('Second (duplicate)');
  assert.equal(second.submitted, false);
  assert.deepEqual(second, {
    submitted: false,
    reply: { status: 'unavailable', reason: 'duplicate_submission' },
  });
  assert.equal(calls.filter((c) => c.kind === 'voice.request.submit').length, 1);
  release?.({ state: 'completed', response: 'done' });
  const firstOutcome = await first;
  assert.equal(firstOutcome.submitted, true);
});

test('Stop = exact-op cancellation, and a completion racing the cancellation is REJECTED', async () => {
  let releaseResult: ((value: unknown) => void) | null = null;
  const calls: Call[] = [];
  const backendRequest = async (kind: string, payload: Record<string, unknown>): Promise<unknown> => {
    calls.push({ kind, payload });
    if (kind === 'voice.request.submit') {
      return { status: 'ready', responsePending: true, operationId: 'op-race' };
    }
    if (kind === 'voice.conversation.result') {
      // Hold the poll open; the registry will RACE Stop with a completion.
      return new Promise((resolve) => {
        releaseResult = resolve;
      });
    }
    return { status: 'ready' };
  };
  const { owner, views } = ownerWith(backendRequest);
  const pending = owner.submit('Answer then stop');
  while (releaseResult === null) {
    await new Promise((resolve) => setImmediate(resolve));
  }
  const exact = owner.beginCancellation();
  assert.equal(exact, 'op-race', 'Stop carries the EXACT operation identity');
  releaseResult?.({ state: 'completed', response: 'must never be presented' });
  const outcome = await pending;
  assert.equal(outcome.submitted, true);
  if (outcome.submitted) {
    assert.equal(outcome.view.state, 'cancelled', 'the cancelled state stands');
    assert.equal(outcome.view.response, null, 'the racing completion is never presented');
  }
  assert.ok(views.some((v) => v.state === 'cancelled'));
  assert.ok(!views.some((v) => v.state === 'completed'), 'stale completion rejected');
});

test('terminal registry failure surfaces as a bounded sanitized reason', async () => {
  const { backendRequest } = backend({
    submit: { status: 'ready', responsePending: true, operationId: 'op-fail' },
    results: [{ state: 'failed' }],
  });
  const { owner } = ownerWith(backendRequest);
  const outcome = await owner.submit('Doomed');
  assert.equal(outcome.submitted, true);
  if (outcome.submitted) {
    assert.equal(outcome.view.state, 'failed');
    assert.equal(outcome.view.failure, 'operation_failed');
    assert.equal(outcome.view.response, null);
  }
  const unavailable = backend({
    submit: { status: 'ready', responsePending: true, operationId: 'op-gone' },
    results: [{ state: 'unavailable' }],
  });
  const second = ownerWith(unavailable.backendRequest);
  const outcome2 = await second.owner.submit('Vanished');
  assert.equal(outcome2.submitted, true);
  if (outcome2.submitted) {
    assert.equal(outcome2.view.state, 'failed');
    assert.equal(outcome2.view.failure, 'operation_unavailable');
  }
});

test('the safety cap ends an operation as failed - never as silent abandonment', async () => {
  let clock = 0;
  const views: ConversationView[] = [];
  const owner = new ConversationOperationOwner({
    backendRequest: backend({
      submit: { status: 'ready', responsePending: true, operationId: 'op-stuck' },
      results: [{ state: 'pending' }],
    }).backendRequest,
    onState: (view) => views.push(view),
    pollIntervalMs: 10,
    safetyCapMs: 50,
    now: () => {
      clock += 25; // each loop iteration advances past the cap quickly
      return clock;
    },
    sleep: () => new Promise((resolve) => setImmediate(resolve)),
  });
  const outcome = await owner.submit('Never answers');
  assert.equal(outcome.submitted, true);
  if (outcome.submitted) {
    assert.equal(outcome.view.state, 'failed');
    assert.equal(outcome.view.failure, 'operation_timeout');
  }
  assert.equal(views.at(-1)?.state, 'failed', 'a terminal state always reaches presentation');
});

test('a superseded collector never presents a stale completion', async () => {
  let pollsOld = 0;
  let oldPolling = false;
  const calls: Call[] = [];
  const backendRequest = async (kind: string, payload: Record<string, unknown>): Promise<unknown> => {
    calls.push({ kind, payload });
    if (kind === 'voice.request.submit') {
      return { status: 'ready', responsePending: true, operationId: 'op-old' };
    }
    if (kind === 'voice.conversation.cancel') {
      return { status: 'ready', cancelled: true };
    }
    if (kind === 'voice.conversation.result') {
      const op = payload.operationId;
      if (op === 'op-old') {
        pollsOld += 1;
        oldPolling = true;
        return { state: 'pending' };
      }
      return { state: 'completed', response: 'new answer' };
    }
    return { status: 'ready' };
  };
  const { owner, views } = ownerWith(backendRequest);
  const oldSubmit = owner.submit('Old question');
  while (!oldPolling) {
    await new Promise((resolve) => setImmediate(resolve));
  }
  const adopted = await owner.adoptForRecognition('op-new', { text: 'push to talk' });
  assert.equal(adopted.state, 'completed');
  assert.equal(adopted.response, 'new answer');
  const oldOutcome = await oldSubmit;
  assert.equal(oldOutcome.submitted, true);
  if (oldOutcome.submitted) {
    assert.equal(oldOutcome.view.response, null);
    assert.equal(oldOutcome.view.failure, 'superseded');
  }
  assert.ok(
    !views.some((v) => v.operationId === 'op-old' && (v.state === 'completed' || v.response !== null)),
    'the superseded operation never presents a result (progress views keep its exact identity)',
  );
  assert.ok(
    calls.some((c) => c.kind === 'voice.conversation.cancel' && c.payload.operationId === 'op-old'),
    'supersession cancels the EXACT previous operation at the backend',
  );
  assert.equal(pollsOld >= 1, true);
});

test('transport hiccups never abandon the owned result', async () => {
  let polls = 0;
  const { backendRequest } = backend({
    submit: { status: 'ready', responsePending: true, operationId: 'op-hiccup' },
    results: () => {
      polls += 1;
      if (polls < 3) throw new Error('transient transport failure');
      return { state: 'completed', response: 'recovered' };
    },
  });
  const { owner } = ownerWith(backendRequest);
  const outcome = await owner.submit('Question');
  assert.equal(outcome.submitted, true);
  if (outcome.submitted) {
    assert.equal(outcome.view.state, 'completed');
    assert.equal(outcome.view.response, 'recovered');
  }
});
