/**
 * Phase 5 voice contract parsing (Work Package A2, desktop side).
 */
import assert from 'node:assert/strict';
import test from 'node:test';

import {
  defaultVoiceSettings,
  isSpeechAuthorization,
  parseMicStateView,
  parseTaskPulseView,
  parseVoiceSettings,
} from '../shared/voice';

test('microphone capture is disabled by default', () => {
  const settings = defaultVoiceSettings();
  assert.equal(settings.microphoneEnabled, false);
  assert.equal(settings.wakePhrase, 'Hey Aether');
  assert.equal(settings.followUpWindowSeconds, 6);
});

test('settings parser refuses unknown keys and bad bounds', () => {
  assert.throws(() => parseVoiceSettings({ evil: true }), /unknown voice settings key/);
  assert.throws(() => parseVoiceSettings({ wakePhrase: 'x' }), /wakePhrase/);
  assert.throws(
    () => parseVoiceSettings({ followUpWindowSeconds: 120 }),
    /followUpWindowSeconds/,
  );
  assert.throws(
    () => parseVoiceSettings({ pushToTalkEnabled: true, pushToTalkShortcut: '' }),
    /explicitly configured shortcut/,
  );
  assert.throws(() => parseVoiceSettings({ resourcePolicy: 'TURBO' }), /resourcePolicy/);
  assert.throws(() => parseVoiceSettings('nope'), /must be an object/);
});

test('settings parser accepts a bounded valid update', () => {
  const settings = parseVoiceSettings({
    microphoneEnabled: true,
    wakePhrase: 'Hey Aether',
    followUpWindowSeconds: 6,
    resourcePolicy: 'QUIET',
    pushToTalkEnabled: true,
    pushToTalkShortcut: 'Ctrl+Shift+Space',
  });
  assert.equal(settings.microphoneEnabled, true);
  assert.equal(settings.resourcePolicy, 'QUIET');
});

test('mic state always carries the microphone_capture scope', () => {
  const view = parseMicStateView({ state: 'GRANTED', scope: 'microphone_capture', activity: 'recording' });
  assert.equal(view.scope, 'microphone_capture');
  assert.throws(
    () => parseMicStateView({ state: 'GRANTED', scope: 'full_control', activity: 'recording' }),
    /microphone_capture/,
  );
  assert.throws(
    () => parseMicStateView({ state: 'SUPERUSER', scope: 'microphone_capture', activity: 'idle' }),
    /invalid mic state/,
  );
});

test('task pulse view is bounded and flags stale events', () => {
  const view = parseTaskPulseView({
    taskId: '3f2b0e2a-5f8f-4a01-9c3b-2c7c4a1b9d00',
    goal: 'rename files',
    state: 'EXECUTING',
    completedSteps: 2,
    remainingSteps: 3,
    stale: true,
    failure: 'reconnect for authoritative state',
  });
  assert.equal(view.stale, true);
  assert.equal(view.completedSteps, 2);
  assert.throws(
    () => parseTaskPulseView({ taskId: 'x', goal: '', state: '', completedSteps: -1, remainingSteps: 0, stale: true }),
    /invalid task id|invalid goal|invalid step counts/,
  );
});

test('spoken confirmations are never authorization', () => {
  assert.equal(isSpeechAuthorization('yes'), false);
  assert.equal(isSpeechAuthorization('approve'), false);
  assert.equal(isSpeechAuthorization('delete everything'), false);
});
