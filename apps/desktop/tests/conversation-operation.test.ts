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
  opts: { pollIntervalMs?: number; safetyCapMs?: number; speechGraceMs?: number } = {},
): { owner: ConversationOperationOwner; views: ConversationView[] } {
  const views: ConversationView[] = [];
  const owner = new ConversationOperationOwner({
    backendRequest,
    onState: (view) => views.push(view),
    pollIntervalMs: opts.pollIntervalMs ?? 1,
    safetyCapMs: opts.safetyCapMs ?? 2_000,
    speechGraceMs: opts.speechGraceMs,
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

test('P0-2: Stop before the submission acknowledgement is preserved across the ack', async () => {
  // Exact independent reproduction: hold the backend submission ack, invoke
  // beginCancellation() (identity unknown -> null), release the ack with an
  // operation id, then return a completed model result.  The cancellation
  // must survive the ack: the exact operation is cancelled through the
  // authenticated backend and the late answer is never presented.
  let releaseAck: ((value: unknown) => void) | null = null;
  const calls: Call[] = [];
  const backendRequest = async (kind: string, payload: Record<string, unknown>): Promise<unknown> => {
    calls.push({ kind, payload });
    if (kind === 'voice.request.submit') {
      return new Promise((resolve) => {
        releaseAck = resolve;
      });
    }
    return { state: 'completed', response: 'late answer' };
  };
  const { owner, views } = ownerWith(backendRequest);
  const pending = owner.submit('Question');
  while (releaseAck === null) {
    await new Promise((resolve) => setImmediate(resolve));
  }
  const stopBeforeAck = owner.beginCancellation();
  assert.equal(stopBeforeAck, null, 'STOP_BEFORE_ACK_ID: identity is not yet known');
  releaseAck?.({ status: 'ready', responsePending: true, operationId: 'op-late' });
  const outcome = await pending;
  assert.equal(outcome.submitted, true);
  assert.equal(outcome.superseded, false);
  if (outcome.submitted) {
    assert.equal(outcome.view.state, 'cancelled', 'the cancellation stands across the acknowledgement');
    assert.equal(outcome.view.response, null, 'the late answer is never presented');
    assert.equal(outcome.view.operationId, 'op-late');
  }
  assert.ok(
    calls.some(
      (c) => c.kind === 'voice.conversation.cancel' && c.payload.operationId === 'op-late',
    ),
    'the exact operation is cancelled through the authenticated backend once its identity is known',
  );
  assert.ok(!views.some((v) => v.response === 'late answer'), 'no stale presentation');
});

test('P0-2: Stop before ack also rejects a late deterministic answer', async () => {
  let releaseAck: ((value: unknown) => void) | null = null;
  const backendRequest = async (kind: string, payload: Record<string, unknown>): Promise<unknown> => {
    if (kind === 'voice.request.submit') {
      return new Promise((resolve) => {
        releaseAck = resolve;
      });
    }
    return { status: 'ready' };
  };
  const { owner } = ownerWith(backendRequest);
  const pending = owner.submit('Quick question');
  while (releaseAck === null) {
    await new Promise((resolve) => setImmediate(resolve));
  }
  assert.equal(owner.beginCancellation(), null);
  releaseAck?.({ status: 'ready', response: 'late deterministic answer' });
  const outcome = await pending;
  assert.equal(outcome.submitted, true);
  if (outcome.submitted) {
    assert.equal(outcome.view.state, 'cancelled');
    assert.equal(outcome.view.response, null);
  }
});

test('P0-3: a superseded collector never EMITS its stale completion (deferred-poll regression)', async () => {
  // Exact independent reproduction: hold operation "old" in flight, adopt
  // operation "new", complete "new", then release old's held
  // conversation.result response as completed.  Only "new answer" may ever
  // be emitted; "stale answer" must never surface - not as an emitted view,
  // not as a return value publication.
  let releaseOldPoll: ((value: unknown) => void) | null = null;
  let oldPollHeld = false;
  const backendRequest = async (kind: string, payload: Record<string, unknown>): Promise<unknown> => {
    if (kind === 'voice.request.submit') {
      return { status: 'ready', responsePending: true, operationId: 'op-old' };
    }
    if (kind === 'voice.conversation.cancel') {
      return { status: 'ready', cancelled: true };
    }
    if (kind === 'voice.conversation.result') {
      if (payload.operationId === 'op-old') {
        oldPollHeld = true;
        return new Promise((resolve) => {
          releaseOldPoll = resolve;
        });
      }
      return { state: 'completed', response: 'new answer' };
    }
    return { status: 'ready' };
  };
  const { owner, views } = ownerWith(backendRequest);
  const oldSubmit = owner.submit('Old question');
  while (!oldPollHeld) {
    await new Promise((resolve) => setImmediate(resolve));
  }
  const adopted = await owner.adoptForRecognition('op-new', { text: 'push to talk' });
  assert.equal(adopted.state, 'completed');
  assert.equal(adopted.response, 'new answer');
  releaseOldPoll?.({ state: 'completed', response: 'stale answer' });
  const oldOutcome = await oldSubmit;
  assert.equal(oldOutcome.superseded, true, 'the superseded return value is flagged, never publishable');
  if (oldOutcome.submitted) {
    assert.equal(oldOutcome.view.response, null);
    assert.equal(oldOutcome.view.failure, 'superseded');
  }
  const emitted = views.map((v) => `${v.state}:${v.response ?? ''}`);
  assert.ok(
    emitted.includes('completed:new answer'),
    'the owning operation presents its answer',
  );
  assert.ok(
    !views.some((v) => v.response === 'stale answer'),
    `stale completion must never be emitted (emitted: ${emitted.join(', ')})`,
  );
  assert.ok(
    !views.some((v) => v.operationId === 'op-old' && v.state === 'completed'),
    'the superseded operation never reaches a completed view',
  );
});

test('P0-3: the safety deadline cancels the exact admitted operation before releasing ownership', async () => {
  let polls = 0;
  const calls: Call[] = [];
  const backendRequest = async (kind: string, payload: Record<string, unknown>): Promise<unknown> => {
    calls.push({ kind, payload });
    if (kind === 'voice.request.submit') {
      return { status: 'ready', responsePending: true, operationId: 'op-stuck' };
    }
    if (kind === 'voice.conversation.cancel') {
      return { status: 'ready', cancelled: true };
    }
    polls += 1;
    return { state: 'pending' };
  };
  let clock = 0;
  const views: ConversationView[] = [];
  const owner = new ConversationOperationOwner({
    backendRequest,
    onState: (view) => views.push(view),
    pollIntervalMs: 10,
    safetyCapMs: 30,
    now: () => {
      clock += 15;
      return clock;
    },
    sleep: () => new Promise((resolve) => setImmediate(resolve)),
  });
  const outcome = await owner.submit('Never answers');
  assert.equal(outcome.submitted, true);
  if (outcome.submitted) {
    assert.equal(outcome.view.state, 'failed');
    assert.equal(outcome.view.failure, 'operation_timeout');
    assert.equal(outcome.view.operationId, 'op-stuck');
  }
  const cancelIndex = calls.findIndex(
    (c) => c.kind === 'voice.conversation.cancel' && c.payload.operationId === 'op-stuck',
  );
  assert.ok(cancelIndex >= 0, 'the exact admitted operation is cancelled at the deadline');
  assert.equal(views.at(-1)?.state, 'failed', 'ownership is released only after the settlement');
});

test('P0-3: when the deadline cancellation cannot be verified, ownership is retained until settlement', async () => {
  let polls = 0;
  let cancels = 0;
  const views: ConversationView[] = [];
  const backendRequest = async (kind: string, payload: Record<string, unknown>): Promise<unknown> => {
    if (kind === 'voice.request.submit') {
      return { status: 'ready', responsePending: true, operationId: 'op-unsettled' };
    }
    if (kind === 'voice.conversation.cancel') {
      cancels += 1;
      throw new Error('transport down');
    }
    polls += 1;
    if (polls < 4) return { state: 'pending' };
    return { state: 'unavailable' };
  };
  let clock = 0;
  const owner = new ConversationOperationOwner({
    backendRequest,
    onState: (view) => views.push(view),
    pollIntervalMs: 10,
    safetyCapMs: 30,
    now: () => {
      clock += 15;
      return clock;
    },
    sleep: () => new Promise((resolve) => setImmediate(resolve)),
  });
  const outcome = await owner.submit('Settles late');
  assert.equal(outcome.submitted, true);
  if (outcome.submitted) {
    // Settlement is the registry's honest 'unavailable' - NOT a timeout
    // claim, and ownership was retained while the backend work remained.
    assert.equal(outcome.view.state, 'failed');
    assert.equal(outcome.view.failure, 'operation_unavailable');
  }
  assert.ok(cancels >= 2, 'the exact-op cancellation is retried while ownership is retained');
  assert.ok(polls >= 4, 'polling continued (ownership retained) until the operation settled');
  const terminals = views.filter((v) => v.state === 'failed' || v.state === 'completed' || v.state === 'cancelled');
  assert.equal(terminals.length, 1, 'no terminal view is emitted before the settlement');
  assert.equal(terminals[0].failure, 'operation_unavailable');
});

test('P1-1: the approved bounded failure-code vocabulary reaches the desktop presentation', async () => {
  // End-to-end through the owned collector: the backend terminal result
  // carries the canonical failure code (B05 vocabulary).
  for (const [state, code] of [
    ['unavailable', 'runtime_version_mismatch'],
    ['failed', 'runtime_startup_timeout'],
  ] as const) {
    const { owner } = ownerWith(
      backend({
        submit: { status: 'ready', responsePending: true, operationId: 'op-fail-code' },
        results: [{ state, failureCode: code }],
      }).backendRequest,
    );
    const outcome = await owner.submit('Why did the runtime fail?');
    assert.equal(outcome.submitted, true);
    if (outcome.submitted) {
      assert.equal(outcome.view.state, 'failed');
      assert.equal(outcome.view.failure, code, `failureCode ${code} is preserved`);
    }
  }
});

test('P1-1: arbitrary untrusted failure strings are rejected - never exposed', async () => {
  const { owner } = ownerWith(
    backend({
      submit: { status: 'ready', responsePending: true, operationId: 'op-evil' },
      results: [
        {
          state: 'unavailable',
          failureCode: 'C:\\Users\\owner\\.ssh\\id_rsa raw stderr: token=SECRET',
        },
      ],
    }).backendRequest,
  );
  const outcome = await owner.submit('Question');
  assert.equal(outcome.submitted, true);
  if (outcome.submitted) {
    assert.equal(outcome.view.failure, 'operation_unavailable');
    assert.ok(!JSON.stringify(outcome.view).includes('SECRET'), 'no credential-like text leaks');
    assert.ok(!JSON.stringify(outcome.view).includes('id_rsa'), 'no path-like text leaks');
  }
  // Deterministic envelopes: failureCode wins when canonical; arbitrary
  // free-text reasons are replaced by bounded fallbacks.
  const deterministic = ownerWith(
    backend({ submit: { status: 'unavailable', failureCode: 'runtime_port_conflict' } }).backendRequest,
  );
  const outcome2 = await deterministic.owner.submit('Question');
  assert.equal(outcome2.submitted, true);
  if (outcome2.submitted) {
    assert.equal(outcome2.view.failure, 'runtime_port_conflict');
  }
  const noisy = ownerWith(
    backend({
      submit: { status: 'unavailable', reason: 'raw stderr: something failed at C:\\secret\\path' },
    }).backendRequest,
  );
  const outcome3 = await noisy.owner.submit('Question');
  assert.equal(outcome3.submitted, true);
  if (outcome3.submitted) {
    assert.equal(outcome3.view.failure, 'unavailable');
  }
});


// ---------------------------------------------------------------------------
// P5-N04: truthful speech presentation - text completion is independent from
// speech completion; the operation-bound speech outcome is collected and
// presented; a speech failure never retracts the completed text.
// ---------------------------------------------------------------------------

const SPEECH_RESULT = {
  pendingSynthesis: {
    state: 'completed',
    response: 'Good day, Sir.',
    speech: { stage: 'synthesizing', outcome: 'pending', failure: null, detail: null },
  },
  drained: {
    state: 'completed',
    response: 'Good day, Sir.',
    speech: {
      stage: 'drained',
      outcome: 'completed',
      failure: null,
      detail: 'device stream drained (software receipt; audibility not verified)',
    },
  },
  synthesisFailed: {
    state: 'completed',
    response: 'Good day, Sir.',
    speech: {
      stage: 'failed',
      outcome: 'failed',
      failure: 'synthesis_unavailable',
      detail: 'requested voice is not available in the provisioned voice package',
    },
  },
};

test('P5-N04: the completed text is presented immediately and the speech outcome is collected', async () => {
  const { backendRequest } = backend({
    submit: { status: 'ready', responsePending: true, operationId: 'op-speech' },
    results: [SPEECH_RESULT.pendingSynthesis, SPEECH_RESULT.pendingSynthesis, SPEECH_RESULT.drained],
  });
  const { owner, views } = ownerWith(backendRequest);
  const outcome = await owner.submit('Hello Aether.');
  assert.ok(outcome.submitted);
  if (outcome.submitted) {
    const view = outcome.view;
    assert.equal(view.state, 'completed');
    assert.equal(view.response, 'Good day, Sir.');
    assert.equal(view.speech, 'drained');
    assert.equal(view.speechFailure, null);
  }
  // An intermediate completed view presented the TEXT while speech ran.
  const completedViews = views.filter((v) => v.state === 'completed');
  assert.ok(completedViews.length >= 2, 'progress updates accompany the speech outcome');
  assert.equal(completedViews[0].response, 'Good day, Sir.');
  assert.equal(completedViews[0].speech, 'synthesizing');
  assert.equal(completedViews[0].speechDetail, null);
});

test('P5-N04: a speech failure NEVER retracts the completed text (bounded failure only)', async () => {
  const { backendRequest } = backend({
    submit: { status: 'ready', responsePending: true, operationId: 'op-speech-fail' },
    results: [SPEECH_RESULT.pendingSynthesis, SPEECH_RESULT.synthesisFailed],
  });
  const { owner } = ownerWith(backendRequest);
  const outcome = await owner.submit('Hello Aether.');
  assert.ok(outcome.submitted);
  if (outcome.submitted) {
    const view = outcome.view;
    assert.equal(view.state, 'completed', 'text completion is independent of speech');
    assert.equal(view.response, 'Good day, Sir.', 'the answer stays visible');
    assert.equal(view.speech, 'failed');
    assert.equal(view.speechFailure, 'synthesis_unavailable');
    assert.ok((view.speechDetail ?? '').includes('provisioned voice package'));
  }
});

test('P5-N04: at the speech-collection boundary the text stands with an honest unknown speech outcome', async () => {
  const { backendRequest } = backend({
    submit: { status: 'ready', responsePending: true, operationId: 'op-speech-slow' },
    results: [SPEECH_RESULT.pendingSynthesis],
  });
  const { owner } = ownerWith(backendRequest, { speechGraceMs: 5 });
  const outcome = await owner.submit('Hello Aether.');
  assert.ok(outcome.submitted);
  if (outcome.submitted) {
    const view = outcome.view;
    assert.equal(view.state, 'completed');
    assert.equal(view.response, 'Good day, Sir.');
    assert.equal(
      view.speech,
      'unobserved',
      'the honest terminal outcome is rendered - never a stale pending stage',
    );
    assert.equal(
      view.speechDetail,
      'speech outcome not observed before the collection boundary',
    );
  }
});

test('P5-N04: an unknown speech shape is never fabricated into a speech state', async () => {
  const { backendRequest } = backend({
    submit: { status: 'ready', responsePending: true, operationId: 'op-speech-legacy' },
    results: [
      {
        state: 'completed',
        response: 'Good day, Sir.',
        speech: 'SPEAKING', // pre-contract lifecycle label: refused honestly
      },
    ],
  });
  const { owner } = ownerWith(backendRequest);
  const outcome = await owner.submit('Hello Aether.');
  assert.ok(outcome.submitted);
  if (outcome.submitted) {
    assert.equal(outcome.view.state, 'completed');
    assert.equal(outcome.view.response, 'Good day, Sir.');
    assert.equal(outcome.view.speech, null);
  }
});

test('P5-N04: Stop exposes the AUTHORITATIVE settlement through awaitSettlement', async () => {
  const { backendRequest } = backend({
    submit: { status: 'ready', responsePending: true, operationId: 'op-cancel' },
    results: [{ state: 'pending' }, { state: 'cancelled', response: null, speech: null }],
  });
  const { owner } = ownerWith(backendRequest);
  const submission = owner.submit('Hello Aether.');
  while (owner.current()?.operationId !== 'op-cancel') {
    await new Promise((resolve) => setImmediate(resolve));
  }
  const armed = owner.beginCancellation();
  assert.equal(armed, 'op-cancel');
  const settledPromise = owner.awaitSettlement(2_000);
  const outcome = await submission;
  assert.ok(outcome.submitted);
  if (outcome.submitted) assert.equal(outcome.view.state, 'cancelled');
  const settled = await settledPromise;
  assert.ok(settled, 'the settlement is observed');
  assert.equal(settled?.state, 'cancelled');
  // A later Stop with nothing in flight returns the honest settled view -
  // never a fabricated cancellation.
  const idle = await owner.awaitSettlement(50);
  assert.equal(idle?.state, 'cancelled');
});


// ---------------------------------------------------------------------------
// P5-N04 focused-review defects: intermediate speech progress is EMITTED
// (never swallowed) while the completed canonical text stays visible.
// ---------------------------------------------------------------------------

test('P5-N04 fix: EVERY changed intermediate speech state is emitted with the canonical text retained', async () => {
  // Exact reviewer repro: sequential speech states scheduled -> synthesizing
  // -> playing -> drained must each produce an emitted view.
  const speechView = (stage: string, outcome: string, detail: string | null = null) => ({
    state: 'completed',
    response: 'Good day, Sir.',
    speech: { stage, outcome, failure: null, detail },
  });
  const { backendRequest } = backend({
    submit: { status: 'ready', responsePending: true, operationId: 'op-seq' },
    results: [
      speechView('scheduled', 'pending'),
      speechView('synthesizing', 'pending'),
      speechView('playing', 'pending'),
      speechView('drained', 'completed', 'device stream drained (software receipt; audibility not verified)'),
    ],
  });
  const { owner, views } = ownerWith(backendRequest);
  const outcome = await owner.submit('Hello Aether.');
  assert.ok(outcome.submitted);
  const completedViews = views.filter((v) => v.state === 'completed');
  const stages = completedViews.map((v) => v.speech);
  assert.deepEqual(
    stages,
    ['scheduled', 'synthesizing', 'playing', 'drained'],
    `every changed intermediate speech state is emitted (saw: ${stages.join(' -> ')})`,
  );
  for (const view of completedViews) {
    assert.equal(view.response, 'Good day, Sir.', 'the canonical text stays visible');
    assert.equal(view.operationId, 'op-seq');
  }
  if (outcome.submitted) {
    assert.equal(outcome.view.speech, 'drained');
    assert.equal(outcome.view.response, 'Good day, Sir.');
  }
});

test('P5-N04 fix: intermediate speech progress before text completion is emitted too', async () => {
  const { backendRequest } = backend({
    submit: { status: 'ready', responsePending: true, operationId: 'op-early' },
    results: [
      { state: 'generating', response: null, speech: { stage: 'scheduled', outcome: 'pending', failure: null, detail: null } },
      { state: 'completed', response: 'Good day, Sir.', speech: { stage: 'playing', outcome: 'pending', failure: null, detail: null } },
      {
        state: 'completed',
        response: 'Good day, Sir.',
        speech: {
          stage: 'drained',
          outcome: 'completed',
          failure: null,
          detail: 'device stream drained (software receipt; audibility not verified)',
        },
      },
    ],
  });
  const { owner, views } = ownerWith(backendRequest);
  const outcome = await owner.submit('Hello Aether.');
  assert.ok(outcome.submitted);
  const observed = views.map((v) => `${v.state}/${v.speech ?? 'none'}`);
  assert.ok(
    observed.includes('generating/scheduled'),
    `the pre-completion speech change is emitted (saw: ${observed.join(', ')})`,
  );
  assert.ok(observed.includes('completed/playing'), 'post-completion changes are emitted');
  assert.ok(observed.includes('completed/drained'), 'the terminal speech outcome is emitted');
});
