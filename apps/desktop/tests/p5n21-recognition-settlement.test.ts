/**
 * P5-N21 (P0-3 + P1): recognition settlement and presentation regressions.
 *
 * Pins the native Windows defect corrections:
 *  - the bounded VOICE failure vocabulary crosses the backend/desktop
 *    boundary with its actionable distinctions intact (device unavailable/
 *    lost, no utterance, malformed audio, recognition timeout/unavailable,
 *    cancellation, internal failure) instead of collapsing to
 *    'operation_unavailable';
 *  - the capture line's "processing" claim ends at an operation-bound
 *    terminal recognition outcome (completion, failure or cancellation) and
 *    a stale presentation never transitions a newer interval's line;
 *  - the current authorized operation view is recoverable in a bounded,
 *    read-only form when Summon opens after a result was broadcast - stale
 *    or privacy-invalidated results are never replayed.
 */
import assert from 'node:assert/strict';
import test from 'node:test';

import {
  ConversationOperationOwner,
  type ConversationView,
} from '../electron/conversation-operation';
import {
  captureLineAfterTerminalRecognition,
  describeVoiceEvent,
} from '../src/ambient-presentation';
import { VOICE_FAILURE_CODES } from '../shared/voice';

function ownerWith(results: unknown[] | ((call: number) => unknown)): {
  owner: ConversationOperationOwner;
  views: ConversationView[];
  calls: string[];
} {
  const calls: string[] = [];
  let pollCount = 0;
  const views: ConversationView[] = [];
  const owner = new ConversationOperationOwner({
    backendRequest: async (kind: string): Promise<unknown> => {
      calls.push(kind);
      if (kind === 'voice.conversation.result') {
        const list = results;
        if (typeof list === 'function') return list(pollCount++);
        const idx = Math.min(pollCount, (list ?? []).length - 1);
        pollCount += 1;
        return (list ?? [{}])[idx];
      }
      return { status: 'ready' };
    },
    onState: (view) => views.push(view),
    pollIntervalMs: 1,
    safetyCapMs: 2_000,
    sleep: () => new Promise((resolve) => setImmediate(resolve)),
  });
  return { owner, views, calls };
}

test('the voice failure vocabulary keeps its actionable distinctions across the boundary', () => {
  for (const code of [
    'DEVICE_UNAVAILABLE',
    'DEVICE_LOST',
    'NO_UTTERANCE',
    'MALFORMED_AUDIO',
    'RECOGNITION_TIMEOUT',
    'RECOGNITION_UNAVAILABLE',
    'CANCELLED',
    'INTERNAL_ERROR',
  ]) {
    assert.equal(VOICE_FAILURE_CODES.has(code), true, code);
  }
  // Raw exception strings and unbounded details never belong to the set.
  assert.equal(VOICE_FAILURE_CODES.has('Traceback (most recent call last)'), false);
  assert.equal(VOICE_FAILURE_CODES.has(''), false);
});

test('a structured voice failure code reaches the conversation view verbatim', async () => {
  const { owner } = ownerWith([
    {
      status: 'unavailable',
      state: 'unavailable',
      text: null,
      response: null,
      speech: null,
      failureCode: 'NO_UTTERANCE',
      detail: 'push-to-talk release captured no utterance',
    },
  ]);
  const outcome = await owner.adoptForRecognition('rec-op-1', { text: null, speech: null });
  assert.equal(outcome.state, 'failed');
  // P0-3: the bounded voice code survives - it is NOT collapsed to the
  // generic fallback (the native operation_unavailable symptom).
  assert.equal(outcome.failure, 'NO_UTTERANCE');
  assert.equal(outcome.operationId, 'rec-op-1');
});

test('a model-runtime failure code and an unknown string stay bounded', async () => {
  const model = ownerWith([
    {
      status: 'unavailable',
      state: 'failed',
      response: null,
      failureCode: 'rate_limited',
      detail: 'retry after 12s',
    },
  ]);
  const modelView = await model.owner.adoptForRecognition('rec-op-2', { text: null, speech: null });
  assert.equal(modelView.failure, 'rate_limited');

  const hostile = ownerWith([
    {
      status: 'unavailable',
      state: 'failed',
      response: null,
      failureCode: 'raw stderr: C:\\secrets\\token=abc',
      detail: 'x',
    },
  ]);
  const hostileView = await hostile.owner.adoptForRecognition('rec-op-3', { text: null, speech: null });
  // Arbitrary strings are replaced by the bounded fallback - raw stderr,
  // secrets and exception text never cross the boundary.
  assert.equal(hostileView.failure, 'operation_failed');
});

test('the capture line leaves processing at an operation-bound terminal recognition', () => {
  const line = 'capture released (interval 1) - processing';
  const completed = {
    kind: 'voice-recognition',
    operationId: 'rec-op-1',
    state: 'completed',
    terminal: true,
    text: null,
    response: 'Sir, done.',
    speech: null,
    speechFailure: null,
    speechDetail: null,
    settlement: null,
    ackText: null,
    failure: null,
  };
  assert.equal(
    captureLineAfterTerminalRecognition(line, completed, 'rec-op-1'),
    'capture released (interval 1) - settled',
  );
  // A stale presentation for an OLDER operation never transitions the
  // newer interval's line.
  assert.equal(
    captureLineAfterTerminalRecognition(line, completed, 'rec-op-2'),
    line,
  );
  // A non-terminal presentation never ends the processing claim.
  assert.equal(
    captureLineAfterTerminalRecognition(line, { ...completed, terminal: false }, 'rec-op-1'),
    line,
  );
  // Failure and cancellation are terminal too.
  for (const state of ['failed', 'cancelled']) {
    assert.equal(
      captureLineAfterTerminalRecognition(line, { ...completed, state }, 'rec-op-1'),
      'capture released (interval 1) - settled',
    );
  }
  // A line without the processing claim is left alone.
  assert.equal(
    captureLineAfterTerminalRecognition('recording - capture admitted (interval 1)', completed, 'rec-op-1'),
    'recording - capture admitted (interval 1)',
  );
});

test('the bounded operation view recovers a result broadcast before Summon opened', async () => {
  const { owner } = ownerWith([
    {
      status: 'ready',
      state: 'completed',
      operationId: 'rec-op-9',
      text: 'question',
      response: 'Sir, answer.',
      speech: { stage: 'drained', outcome: 'completed', failure: null, detail: 'device stream drained (software receipt; audibility not verified)' },
      responsePending: false,
    },
  ]);
  await owner.adoptForRecognition('rec-op-9', { text: 'question', speech: null });
  await owner.collect();
  const snapshot = owner.snapshot();
  assert.equal(snapshot?.operationId, 'rec-op-9');
  // Recovery presents through the shared presenter: the recovered view is
  // operation-bound and terminal.
  const presentation = describeVoiceEvent({ ...(snapshot as object), kind: 'voice-recognition' });
  assert.equal(presentation?.terminal, true);
  assert.equal(presentation?.operationId, 'rec-op-9');
  assert.match(presentation?.text ?? '', /Sir, answer\./);
});
