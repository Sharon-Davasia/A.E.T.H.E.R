/**
 * Phase 5 notification and focus policy (Work Package G, desktop side).
 */
import assert from 'node:assert/strict';
import test from 'node:test';

import { NotificationPolicyView, type FocusObservationView, type NotificationRequestView } from '../shared/notification-policy';

function request(overrides: Partial<NotificationRequestView> = {}): NotificationRequestView {
  return {
    level: 'NORMAL',
    title: 'title',
    body: 'body',
    dedupeKey: `key-${Math.random().toString(36).slice(2)}`,
    createdAt: 1_000,
    expiresAt: 2_000,
    ...overrides,
  };
}

test('DND queues low priority but critical stays visible', () => {
  const policy = new NotificationPolicyView();
  policy.setDoNotDisturb(true);
  const low = policy.decide(request({ level: 'NORMAL' }), null, 1_500);
  assert.ok(low.presentation === 'QUEUED' || low.presentation === 'SUPPRESSED');
  const critical = policy.decide(request({ level: 'CRITICAL' }), null, 1_500);
  assert.ok(critical.presentation === 'VISUAL' || critical.presentation === 'AUDIO');
});

test('quiet mode withholds speech but keeps important events visible', () => {
  const policy = new NotificationPolicyView();
  policy.setQuietMode(true);
  const important = policy.decide(request({ level: 'IMPORTANT' }), null, 1_500);
  assert.equal(important.presentation, 'VISUAL');
});

test('unknown or unconsented focus context is conservative', () => {
  const policy = new NotificationPolicyView();
  const unknown = policy.decide(request(), null, 1_500);
  assert.notEqual(unknown.presentation, 'AUDIO');
  const unconsented: FocusObservationView = {
    consent: false,
    fullscreen: true,
    meetingLikely: null,
    certainty: 'observed',
  };
  const untrusted = policy.decide(request(), unconsented, 1_500);
  assert.notEqual(untrusted.presentation, 'AUDIO');
});

test('trusted fullscreen observation suppresses audio', () => {
  const policy = new NotificationPolicyView();
  const trusted: FocusObservationView = {
    consent: true,
    fullscreen: true,
    meetingLikely: null,
    certainty: 'observed',
  };
  const decision = policy.decide(request(), trusted, 1_500);
  assert.notEqual(decision.presentation, 'AUDIO');
});

test('dedupe, expiry and bounded queues', () => {
  const policy = new NotificationPolicyView(1);
  policy.setQuietMode(true);
  const first = policy.decide(request({ dedupeKey: 'dup' }), null, 1_500);
  assert.equal(first.presentation, 'QUEUED');
  const duplicate = policy.decide(request({ dedupeKey: 'dup' }), null, 1_500);
  assert.equal(duplicate.presentation, 'SUPPRESSED');
  const overflow = policy.decide(request({ dedupeKey: 'other' }), null, 1_500);
  assert.equal(overflow.presentation, 'SUPPRESSED');
  assert.equal(policy.cancel('dup'), true);
  const expired = policy.decide(request({ createdAt: 100, expiresAt: 200 }), null, 300);
  assert.equal(expired.presentation, 'SUPPRESSED');
});

test('meeting state is never inferred from a microphone flag', () => {
  // The policy API takes an explicit, consented observation record.  There
  // is no microphone-derived input anywhere in the decision function.
  const policy = new NotificationPolicyView();
  const micOnly: FocusObservationView = {
    consent: true,
    fullscreen: null,
    meetingLikely: null,
    certainty: 'observed',
  };
  const decision = policy.decide(request(), micOnly, 1_500);
  assert.equal(decision.presentation, 'AUDIO'); // nothing to suppress on
});
