/**
 * P5-N04 - ambient renderer presentation regressions.
 *
 * The actual renderer seam (ambient-presentation.ts, used by ambient.ts)
 * CONSUMES conversation progress payloads: operation-bound states for model
 * generation, synthesis, playback, completion, failure and cancellation are
 * presented truthfully; a successful text response stays visible when speech
 * fails; a drained SOFTWARE receipt never claims physical audibility; and
 * the Stop display reflects the AUTHORITATIVE cancellation settlement -
 * never an immediate unverified 'cancelled'.
 */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

import {
  isStalePresentation, describeCancellation, describeVoiceEvent } from '../src/ambient-presentation';

test('P5-N04 presentation: generation progress payloads are consumed', () => {
  const loading = describeVoiceEvent({
    kind: 'voice-recognition',
    operationId: 'op-1',
    state: 'loading',
    text: 'hi',
    response: null,
    speech: null,
    failure: null,
  });
  assert.deepEqual(loading, {
    text: 'loading…',
    settlement: null,
    hasAnswer: false,
    operationId: 'op-1',
    terminal: false,
    // P5-N12: loading IS the admission point of the operation.
    admission: true,
    // P5-N25 (P0/P1): authoritative presentation identity fields.
    provenance: null,
    privacyGeneration: null,
    admissionSequence: null,
  });
  const generating = describeVoiceEvent({
    kind: 'voice-recognition',
    operationId: 'op-1',
    state: 'generating',
    text: 'hi',
    response: null,
    speech: null,
    failure: null,
  });
  assert.equal(generating?.text, 'generating…');
  assert.equal(generating?.terminal, false);
});

test('P5-N04 presentation: completed text stays visible; speech states are operation-bound', () => {
  // Synthesis in flight: the answer is already visible with the speech line.
  const speaking = describeVoiceEvent({
    kind: 'voice-recognition',
    operationId: 'op-1',
    state: 'completed',
    text: 'hi',
    response: 'Good day, Sir.',
    speech: 'synthesizing',
    speechFailure: null,
    speechDetail: null,
    failure: null,
  });
  assert.ok(speaking?.text.startsWith('Good day, Sir.'));
  assert.ok(speaking.text.includes('speech: synthesizing…'));
  assert.equal(speaking.terminal, false);

  // Drained SOFTWARE receipt: never an audibility claim.
  const drained = describeVoiceEvent({
    kind: 'voice-recognition',
    operationId: 'op-1',
    state: 'completed',
    text: 'hi',
    response: 'Good day, Sir.',
    speech: 'drained',
    speechFailure: null,
    speechDetail: 'device stream drained (software receipt; audibility not verified)',
    failure: null,
  });
  assert.ok(drained?.text.includes('Good day, Sir.'));
  assert.ok(drained.text.includes('software receipt'));
  assert.ok(drained.text.includes('audibility not verified'));
  assert.equal(drained.text.includes('was audible'), false);
  assert.equal(drained.terminal, true);
});

test('P5-N04 presentation: a speech failure NEVER retracts the completed text', () => {
  const failed = describeVoiceEvent({
    kind: 'voice-recognition',
    operationId: 'op-1',
    state: 'completed',
    text: 'hi',
    response: 'Good day, Sir.',
    speech: 'failed',
    speechFailure: 'synthesis_unavailable',
    speechDetail: 'requested voice is not available in the provisioned voice package',
    failure: null,
  });
  assert.ok(failed?.text.startsWith('Good day, Sir.'), 'the answer stays visible');
  assert.ok(failed.text.includes('speech: failed (synthesis_unavailable)'));
  // Bounded vocabulary only - no prompts, credentials or raw diagnostics.
  assert.equal(failed.text.includes('Traceback'), false);
});

test('P5-N04 presentation: cancellation and failure states are honest', () => {
  const cancelled = describeVoiceEvent({
    kind: 'voice-recognition',
    operationId: 'op-1',
    state: 'cancelled',
    text: 'hi',
    response: null,
    speech: null,
    failure: null,
  });
  // P5-N04 focused review: a cancellation NEVER touches the canonical
  // reply - it renders on its own settlement line.
  assert.deepEqual(cancelled, {
    text: null,
    settlement: 'cancelled',
    hasAnswer: false,
    operationId: 'op-1',
    terminal: true,
    // P5-N25 (P0/P1): authoritative presentation identity fields.
    provenance: null,
    privacyGeneration: null,
    admission: false,
    admissionSequence: null,
  });
  const failed = describeVoiceEvent({
    kind: 'voice-recognition',
    operationId: 'op-1',
    state: 'failed',
    text: 'hi',
    response: null,
    speech: null,
    failure: 'runtime_startup_timeout',
  });
  assert.equal(failed?.text, 'request failed (runtime_startup_timeout)');
  // Non-conversation payloads are not conversation presentations.
  assert.equal(describeVoiceEvent({ kind: 'voice', event: {} }), null);
  assert.equal(describeVoiceEvent({ kind: 'summon-submit' }), null);
  assert.equal(describeVoiceEvent(null), null);
});

test('P5-N04 stop: the display reflects the AUTHORITATIVE settlement only', () => {
  // Confirmed cancellation settlement.
  assert.equal(
    describeCancellation({
      status: 'cancellation_requested',
      settlement: { state: 'cancelled', failure: null },
    }),
    'cancelled',
  );
  // A response that completed before the stop took effect: honest, and the
  // 'cancelled' label is NOT used.
  const completed = describeCancellation({
    status: 'cancellation_requested',
    settlement: { state: 'completed', failure: null },
  });
  assert.equal(completed, 'stopped (the response had already completed)');
  assert.equal(completed.includes('cancelled'), false);
  // Bound expired without a settlement: never fabricated as cancelled.
  const unobserved = describeCancellation({ settlement: 'not_observed' });
  assert.equal(unobserved, 'cancellation requested (settlement not observed)');
  assert.equal(unobserved.includes('cancelled'), false);
  // Nothing was in flight.
  assert.equal(describeCancellation({ settlement: 'not_pending' }), 'no request in flight');
  // Malformed results never display a fabricated cancellation either.
  const malformed = describeCancellation({ settlement: 42 });
  assert.equal(malformed, 'cancellation requested (settlement not observed)');
  assert.equal(malformed.includes('cancelled'), false);
  // Settled-failure carries the bounded label only.
  assert.equal(
    describeCancellation({
      settlement: { state: 'failed', failure: 'operation_timeout' },
    }),
    'stopped (operation_timeout)',
  );
});


// ---------------------------------------------------------------------------
// P5-N04 focused-review defects: completed text preserved during Stop;
// cancellation and speech settlement displayed SEPARATELY; settlement bound
// to the exact operation - never inferred from a mere local request.
// ---------------------------------------------------------------------------

test('P5-N04 fix: a completed answer survives cancellation - settlement renders separately', () => {
  const completed = describeVoiceEvent({
    kind: 'voice-recognition',
    operationId: 'op-1',
    state: 'completed',
    text: 'hi',
    response: 'Good day, Sir.',
    speech: 'drained',
    speechFailure: null,
    speechDetail: 'device stream drained (software receipt; audibility not verified)',
    failure: null,
  });
  assert.equal(completed?.hasAnswer, true);
  assert.ok(completed.text.startsWith('Good day, Sir.'));

  // The Stop settlement arriving afterwards never replaces the reply.
  const cancelled = describeVoiceEvent({
    kind: 'voice-recognition',
    operationId: 'op-1',
    state: 'cancelled',
    text: 'hi',
    response: null,
    speech: null,
    failure: null,
  });
  assert.equal(cancelled?.text, null, 'the canonical reply is left unchanged');
  assert.equal(cancelled?.settlement, 'cancelled');
});

test('P5-N04 fix: a cancellation-driven speech settlement renders separately from the answer', () => {
  const settled = describeVoiceEvent({
    kind: 'voice-recognition',
    operationId: 'op-1',
    state: 'completed',
    text: 'hi',
    response: 'Good day, Sir.',
    speech: 'discarded',
    speechFailure: null,
    speechDetail: 'cancelled by stop',
    failure: null,
  });
  assert.equal(settled?.text, 'Good day, Sir.', 'the answer is the reply, verbatim');
  assert.equal(settled?.settlement, 'speech: discarded (cancelled)');
  assert.equal(settled?.hasAnswer, true);
});

test('P5-N04 fix: the Stop settlement is bound to the exact operation', () => {
  // A settlement for the awaited operation is applied.
  assert.equal(
    describeCancellation(
      { settlement: { state: 'cancelled', failure: null, operationId: 'op-1' } },
      'op-1',
    ),
    'cancelled',
  );
  // A settlement for a DIFFERENT operation is never applied to the current
  // conversation - and a local Stop request alone never shows 'cancelled'.
  assert.equal(
    describeCancellation(
      { settlement: { state: 'cancelled', failure: null, operationId: 'op-other' } },
      'op-1',
    ),
    'cancellation settlement is for a different operation (not applied)',
  );
  // Completed settlement on the exact operation stays honest.
  assert.equal(
    describeCancellation(
      { settlement: { state: 'completed', failure: null, operationId: 'op-1' } },
      'op-1',
    ),
    'stopped (the response had already completed)',
  );
  // An unbound call (no expected id) keeps the previous honest mapping.
  assert.equal(describeCancellation({ settlement: 'not_pending' }), 'no request in flight');
});

test('P5-N04 fix: the ambient Stop handler never writes the reply (structural)', () => {
  // The real renderer source: the Stop handler may write ONLY the
  // settlement line; `reply.textContent` assignments live outside it.
  const source = readFileSync(
    resolve(dirname(fileURLToPath(import.meta.url)), '..', 'src', 'ambient.ts'),
    'utf8',
  );
  const handlerStart = source.indexOf("cancel.addEventListener('click'");
  assert.ok(handlerStart >= 0, 'the Stop handler exists');
  const handler = source.slice(handlerStart, source.indexOf('if (api) {', handlerStart));
  assert.ok(handler.includes('paintSettlement'), 'the settlement line carries the Stop display');
  assert.ok(
    !handler.includes('reply.textContent') && !handler.includes('paintReply'),
    'the Stop handler never replaces the canonical reply',
  );
  assert.ok(
    handler.includes('describeCancellation(result, boundOperation)'),
    'the settlement is bound to the exact operation',
  );
});


// ---------------------------------------------------------------------------
// P5-N12: stale settlement state never carries over to the next request;
// stale updates from older operations are rejected.
// ---------------------------------------------------------------------------

test('admission of a new operation clears stale settlement state', () => {
  const admission = describeVoiceEvent({ kind: 'voice-recognition', state: 'loading' });
  assert.ok(admission !== null);
  assert.strictEqual(admission.admission, true);
  assert.strictEqual(admission.terminal, false);
  assert.strictEqual(admission.settlement, null);
});

test('stale updates from older operations are rejected', () => {
  const older = describeVoiceEvent({
    kind: 'voice-recognition',
    state: 'completed',
    operationId: 'op-old',
    response: 'the earlier answer',
    speech: 'discarded',
  });
  assert.ok(older !== null);
  // While the current display belongs to op-new, an update for op-old must
  // never paint (the next request keeps its own settlement state).
  assert.strictEqual(isStalePresentation(older, 'op-new'), true);
  assert.strictEqual(isStalePresentation(older, 'op-old'), false);
  // With no operation displayed yet, a terminal update is not stale.
  assert.strictEqual(isStalePresentation(older, null), false);
});

test('an admission presentation is never treated as stale', () => {
  const admission = describeVoiceEvent({ kind: 'voice-recognition', state: 'loading' });
  assert.ok(admission !== null);
  assert.strictEqual(isStalePresentation(admission, 'op-old'), false);
});
