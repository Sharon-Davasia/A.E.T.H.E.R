/** A2: owner diagnostic summary parsing fails closed to unknown. */
import assert from 'node:assert/strict';
import test from 'node:test';

import { parsePhase3Monitoring, parsePhase3State, UNKNOWN_MONITORING } from '../shared/phase3';

const HOOKS = { mouse: false, keyboard: false, foreground: false, focus: false };

test('valid summary parses profile, installation and cleanup', () => {
  const summary = parsePhase3Monitoring({
    diagnostics_status: 'ok', hooks: HOOKS, thread_alive: false, consumer_alive: false,
    authorization_profile: 'observation_only', monitoring_generation: 2,
    cleanup_unresolved: false, cleanup_status: 'confirmed',
  });
  assert.equal(summary.status, 'ok');
  assert.equal(summary.profile, 'observation_only');
  assert.equal(summary.monitoringInstalled, false);
  assert.equal(summary.cleanupStatus, 'confirmed');
});

test('missing or malformed diagnostics are unknown, never safe', () => {
  assert.deepEqual(parsePhase3Monitoring(null), UNKNOWN_MONITORING);
  assert.deepEqual(parsePhase3Monitoring({}), UNKNOWN_MONITORING);
  assert.deepEqual(parsePhase3Monitoring({ diagnostics_status: 'unknown', hooks: HOOKS }), UNKNOWN_MONITORING);
  assert.equal(parsePhase3Monitoring({ diagnostics_status: 'ok', hooks: HOOKS }).status, 'unknown');
});

test('cleanup is never confirmed while hook or consumer threads live', () => {
  const base = {
    diagnostics_status: 'ok', hooks: HOOKS, authorization_profile: 'controlled',
    monitoring_generation: 1, cleanup_unresolved: false, cleanup_status: 'confirmed',
  };
  assert.equal(
    parsePhase3Monitoring({ ...base, thread_alive: true, consumer_alive: false }).cleanupStatus,
    'unresolved',
  );
  assert.equal(
    parsePhase3Monitoring({ ...base, thread_alive: false, consumer_alive: true }).cleanupStatus,
    'unresolved',
  );
  assert.equal(
    parsePhase3Monitoring({ ...base, thread_alive: false, consumer_alive: false }).cleanupStatus,
    'confirmed',
  );
});

test('state parser attaches the monitoring summary', () => {
  const state = parsePhase3State({
    status: 'ready', nativeAvailable: false, privacy: {}, projects: [], windows: [],
    capabilities: {}, activityMonitoring: {
      diagnostics_status: 'ok', hooks: { ...HOOKS, mouse: true }, thread_alive: true,
      consumer_alive: true, authorization_profile: 'controlled', monitoring_generation: 1,
      cleanup_unresolved: true,
    },
  });
  assert.equal(state.activityMonitoring?.monitoringInstalled, true);
  assert.equal(state.activityMonitoring?.cleanupStatus, 'unresolved');
});
