/**
 * Phase 5 media permission policy and voice provider (Work Package B1).
 */
import assert from 'node:assert/strict';
import test from 'node:test';

import { MediaPermissionPolicy, VoiceProvider } from '../electron/voice-provider';
import { voiceAllowedInMetadataOnly } from '../shared/voice';

test('permission policy denies everything by default', () => {
  const policy = new MediaPermissionPolicy();
  assert.equal(policy.decide({ webContentsId: 1, permission: 'media', origin: 'file://' }), 'deny');
  assert.equal(policy.decide({ webContentsId: 1, permission: 'notifications', origin: 'file://' }), 'deny');
  assert.equal(policy.check('media'), 'deny');
});

test('Chromium capture is always denied: capture is native (WP3 architecture)', () => {
  const policy = new MediaPermissionPolicy();
  const request = {
    webContentsId: 7,
    permission: 'media' as const,
    origin: 'file://',
    mediaType: 'audio' as const,
  };
  assert.equal(policy.decide(request), 'deny'); // no consent yet
  policy.setConsentActive(true);
  // Even with live consent, Chromium gets NO capture: recording runs
  // natively in the Python voice service bound to the backend session.
  assert.equal(policy.decide(request), 'deny');
  // Any window, origin, permission or media type stays denied.
  assert.equal(policy.decide({ ...request, webContentsId: 8 }), 'deny');
  assert.equal(policy.decide({ ...request, origin: 'https://evil.example' }), 'deny');
  assert.equal(policy.decide({ ...request, permission: 'geolocation' }), 'deny');
  assert.equal(policy.decide({ ...request, mediaType: 'video' }), 'deny');
  // Unspecified media types NEVER inherit microphone permission.
  assert.equal(policy.decide({ ...request, mediaType: undefined }), 'deny');
  // Consent revocation leaves nothing behind either.
  policy.setConsentActive(false);
  assert.equal(policy.decide(request), 'deny');
});

test('permission checks validate identity and still deny (WP3)', () => {
  const policy = new MediaPermissionPolicy();
  policy.setConsentActive(true);
  assert.equal(policy.check('media', { webContentsId: 7, expectedOrigin: 'file://' }), 'deny');
  assert.equal(policy.check('media'), 'deny');
  assert.equal(policy.check('media', { webContentsId: 99 }), 'deny');
});

test('a microphone grant never grants unrelated permissions', () => {
  const policy = new MediaPermissionPolicy();
  policy.setConsentActive(true);
  for (const permission of ['geolocation', 'notifications', 'clipboard-read', 'fullscreen']) {
    assert.equal(
      policy.decide({ webContentsId: 7, permission, origin: 'file://' }),
      'deny',
      `${permission} must remain denied`,
    );
  }
});

test('provider keeps mic disabled by default and revokes immediately', () => {
  const policy = new MediaPermissionPolicy();
  const provider = new VoiceProvider(policy);
  assert.equal(provider.micState.state, 'DISABLED');
  assert.equal(provider.micState.scope, 'microphone_capture');

  // Grant requires the setting to be explicitly enabled first.
  const denied = provider.grantConsent();
  assert.equal(denied.state, 'DENIED');

  provider.applySettings({ microphoneEnabled: true });
  const granted = provider.grantConsent();
  assert.equal(granted.state, 'GRANTED');
  assert.equal(policy.consent, true);

  provider.revokeConsent();
  assert.equal(provider.micState.state, 'REVOKED');
  assert.equal(policy.consent, false);
});

test('disabling the microphone setting disables capture', () => {
  const policy = new MediaPermissionPolicy();
  const provider = new VoiceProvider(policy);
  provider.applySettings({ microphoneEnabled: true });
  provider.grantConsent();
  provider.applySettings({ microphoneEnabled: false });
  assert.equal(provider.micState.state, 'DISABLED');
  assert.equal(policy.consent, false);
});

test('device loss is reported truthfully', () => {
  const policy = new MediaPermissionPolicy();
  const provider = new VoiceProvider(policy);
  provider.applySettings({ microphoneEnabled: true });
  provider.grantConsent();
  provider.noteDeviceUnavailable('USB microphone unplugged');
  assert.equal(provider.micState.state, 'DEVICE_UNAVAILABLE');
  assert.match(provider.micState.reason ?? '', /unplugged/);
  assert.equal(policy.consent, false);
});

test('shutdown releases capture and trusted context', () => {
  const policy = new MediaPermissionPolicy();
  const provider = new VoiceProvider(policy);
  provider.applySettings({ microphoneEnabled: true });
  provider.grantConsent();
  provider.shutdown();
  assert.equal(policy.consent, false);
  assert.equal(provider.micState.state, 'DISABLED');
});

test('Phase 5 voice capabilities cannot activate in metadata-only mode', () => {
  for (const channel of [
    'desktop:voice-state',
    'desktop:voice-settings',
    'desktop:voice-mic-enable',
    'desktop:voice-summon-submit',
    'desktop:voice-notification',
  ]) {
    assert.equal(voiceAllowedInMetadataOnly(channel), false, `${channel} must stay disabled`);
  }
});
