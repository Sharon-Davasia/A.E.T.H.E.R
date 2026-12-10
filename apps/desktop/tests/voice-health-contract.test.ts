/**
 * P5-N02 - ONE validated runtime-health contract across backend, IPC and
 * renderer.
 *
 * The backend emitted component `status` while the desktop expected `state`;
 * the renderer performed an initialization-only retrieval with swallowed
 * failures ("No runtime health reported yet.").  These regressions pin the
 * unified contract: strict validation, honest malformed refusal, and the
 * presentation distinctions - microphone intentionally disabled, component
 * availability, active runtime failure, actual audio-output health - with
 * synthesis success never inferred from asset verification.
 */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  healthRowPresentation,
  isRuntimeHealthResponse,
  parseRuntimeHealthResponse,
} from '../shared/voice';

const canonical = {
  status: 'available',
  lifecycle: 'IDLE',
  microphone: 'DISABLED',
  components: [
    {
      component: 'audio_output',
      state: 'AVAILABLE',
      kind: 'audio_output',
      reason: null,
      detail: 'audio output path provisioned (no synthesis or audibility claimed)',
    },
    {
      component: 'tts.kokoro',
      state: 'AVAILABLE',
      kind: 'runtime',
      reason: null,
      detail: 'runtime/model/voice package verified',
    },
    {
      component: 'voice.microphone.disabled',
      state: 'UNAVAILABLE',
      kind: 'microphone',
      reason: 'MICROPHONE_PERMISSION_DENIED',
      detail: 'microphone capture disabled',
    },
    {
      component: 'intent_routing',
      state: 'AVAILABLE',
      kind: 'capability',
      reason: null,
      detail: 'typed and voice share one validated boundary',
    },
  ],
};

test('P5-N02 contract: the canonical backend shape validates and preserves kinds', () => {
  const parsed = parseRuntimeHealthResponse(canonical);
  assert.ok(parsed.ok);
  if (parsed.ok) {
    assert.equal(parsed.components.length, 4);
    assert.equal(parsed.microphone, 'DISABLED');
    assert.equal(parsed.lifecycle, 'IDLE');
    const kinds = parsed.components.map((c) => c.kind).sort();
    assert.deepEqual(kinds, ['audio_output', 'capability', 'microphone', 'runtime']);
    // The wire field is `state`, never `status`.
    for (const c of parsed.components) {
      assert.ok('state' in c);
    }
  }
});

test('P5-N02 contract: the pre-contract `status` shape is refused as malformed', () => {
  const legacy = {
    components: [{ component: 'tts.kokoro', status: 'AVAILABLE', detail: 'x' }],
  };
  const parsed = parseRuntimeHealthResponse(legacy);
  assert.deepEqual(parsed, { ok: false, reason: 'malformed_health_response' });
});

test('P5-N02 contract: unknown states, unknown kinds and unbounded fields are refused', () => {
  for (const mutate of [
    (c: Record<string, unknown>) => {
      c.state = 'BROKEN';
    },
    (c: Record<string, unknown>) => {
      c.kind = 'mystery';
    },
    (c: Record<string, unknown>) => {
      delete c.kind;
    },
    (c: Record<string, unknown>) => {
      c.detail = 'x'.repeat(300);
    },
    (c: Record<string, unknown>) => {
      c.reason = 42;
    },
  ]) {
    const entry = { ...canonical.components[1] } as Record<string, unknown>;
    mutate(entry);
    const parsed = parseRuntimeHealthResponse({ components: [entry] });
    assert.deepEqual(
      parsed,
      { ok: false, reason: 'malformed_health_response' },
      `refused mutation: ${JSON.stringify(entry)}`,
    );
  }
  assert.deepEqual(parseRuntimeHealthResponse(null), {
    ok: false,
    reason: 'malformed_health_response',
  });
  assert.deepEqual(parseRuntimeHealthResponse({ components: 'nope' }), {
    ok: false,
    reason: 'malformed_health_response',
  });
});

test('P5-N02 contract: the IPC union is validated at the presentation boundary', () => {
  assert.ok(isRuntimeHealthResponse({ ok: true, ...canonical }));
  assert.ok(isRuntimeHealthResponse({ ok: false, reason: 'unavailable' }));
  assert.ok(isRuntimeHealthResponse({ ok: false, reason: 'malformed_health_response' }));
  assert.equal(isRuntimeHealthResponse({ ok: false, reason: 'other' }), false);
  assert.equal(isRuntimeHealthResponse({ ok: true, components: [{ state: 'X' }] }), false);
  assert.equal(isRuntimeHealthResponse({ components: [] }), false);
});

test('P5-N02 presentation: the four distinctions are honest and distinct', () => {
  const parsed = parseRuntimeHealthResponse(canonical);
  assert.ok(parsed.ok);
  if (!parsed.ok) return;
  const mic = { state: 'DISABLED', scope: 'microphone_capture', activity: 'idle' } as const;

  // 1. Microphone intentionally disabled is NOT presented as a failure.
  const micRow = healthRowPresentation(parsed.components[2], mic);
  assert.equal(micRow.headline, 'DISABLED');
  assert.equal(micRow.tone, 'muted');
  assert.equal(micRow.note, 'microphone intentionally disabled');

  // 2. Component availability: verified assets report AVAILABLE - and the
  //    note never claims synthesis success from asset verification.
  const ttsRow = healthRowPresentation(parsed.components[1], mic);
  assert.equal(ttsRow.tone, 'ok');
  assert.equal(ttsRow.headline, 'AVAILABLE');

  // 3. Active runtime failure (FAULTED) is a distinct presentation.
  const faulted = healthRowPresentation(
    { component: 'tts.kokoro', state: 'FAULTED', kind: 'runtime', detail: 'device write failed' },
    mic,
  );
  assert.equal(faulted.tone, 'fail');
  assert.equal(faulted.headline, 'FAULTED');
  assert.equal(faulted.note, 'device write failed');

  // 4. Actual audio-output health carries the honest no-synthesis-claim note.
  const audioRow = healthRowPresentation(parsed.components[0], mic);
  assert.equal(audioRow.label, 'audio output');
  assert.equal(audioRow.tone, 'ok');
  assert.ok(
    audioRow.note.includes('no synthesis or audibility claimed'),
    'availability never implies synthesis or audibility',
  );

  // Availability vs active failure stay distinct for UNAVAILABLE too.
  const notProvisioned = healthRowPresentation(
    { component: 'stt', state: 'UNAVAILABLE', kind: 'runtime', detail: 'not provisioned' },
    mic,
  );
  assert.equal(notProvisioned.tone, 'muted');
  assert.equal(notProvisioned.headline, 'UNAVAILABLE');

  // Audio output disabled by configuration is intentional, not a failure.
  const disabledOutput = healthRowPresentation(
    {
      component: 'audio_output',
      state: 'UNAVAILABLE',
      kind: 'audio_output',
      detail: 'speech output disabled by configuration (intentional)',
    },
    mic,
  );
  assert.equal(disabledOutput.tone, 'muted');
  assert.equal(disabledOutput.headline, 'DISABLED');
});
