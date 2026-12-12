/**
 * Dashboard voice settings and runtime health (Phase 5, Work Package F4).
 *
 * Adds Phase 5 controls to the existing dashboard without replacing any
 * functioning interface: microphone consent (off by default), wake phrase,
 * push-to-talk shortcut configuration, follow-up window, notification
 * preferences (DND/quiet), resource policy and truthful runtime health.
 */
import React from 'react';

import { FocusSafeSettingsCommit } from './settingsCommit';
import type {
  MicStateView,
  ResourcePolicy,
  VoiceRuntimeHealthView,
  VoiceSettings,
} from '../shared/voice';
import { defaultVoiceSettings, healthRowPresentation } from '../shared/voice';

export type VoiceHealthStatus = 'loading' | 'ready' | 'unavailable' | 'malformed';

interface VoiceSettingsSurfaceProps {
  settings: VoiceSettings | null;
  mic: MicStateView | null;
  health: VoiceRuntimeHealthView[];
  healthStatus: VoiceHealthStatus;
  onRefreshHealth: () => void;
  busy: boolean;
  onApply: (update: Partial<VoiceSettings>) => void;
  // P5-N14 (WP6): an unaccepted settings change is never displayed as
  // successful - the bounded reason is shown instead.
  applyError?: string | null;
  onEnableMicrophone: () => void;
  onDisableMicrophone: () => void;
  onRevokeConsent: () => void;
}

export function VoiceSettingsSurface(props: VoiceSettingsSurfaceProps): React.JSX.Element {
  const settings = props.settings ?? defaultVoiceSettings();
  const applyError = props.applyError ?? null;
  const [shortcut, setShortcut] = React.useState(settings.pushToTalkShortcut);
  const [wakePhrase, setWakePhrase] = React.useState(settings.wakePhrase);
  const [followUp, setFollowUp] = React.useState(String(settings.followUpWindowSeconds));
  // P5-B09: settings writes stay focus-bound privileged calls on THIS
  // trusted surface; the commit is timed to moments the document is
  // focused (Enter, in-window blur, window refocus).  A blur caused by the
  // window losing focus defers the edit instead of firing a write that is
  // correctly refused as an untrusted sender.
  const commitRef = React.useRef<FocusSafeSettingsCommit | null>(null);
  if (commitRef.current === null) {
    commitRef.current = new FocusSafeSettingsCommit((patch) => {
      props.onApply(patch as Partial<VoiceSettings>);
    });
  }
  const commit = commitRef.current;
  React.useEffect(() => {
    const onWindowFocus = (): void => {
      commitRef.current?.windowFocus();
    };
    window.addEventListener('focus', onWindowFocus);
    return () => {
      window.removeEventListener('focus', onWindowFocus);
    };
  }, []);

  return (
    <section className="status" aria-label="Voice and ambient settings">
      <div className="label">PHASE 5 · VOICE &amp; AMBIENT</div>

      <div className="mic-block">
        <div className="mic-state" aria-live="polite">
          Microphone: {props.mic?.state ?? 'DISABLED'}
          {props.mic?.reason ? ` (${props.mic.reason})` : ''}
        </div>
        <div className="row">
          <button
            type="button"
            className="ping-button primary"
            disabled={props.busy || !settings.microphoneEnabled}
            onClick={props.onEnableMicrophone}
          >
            Enable microphone (explicit opt-in)
          </button>
          <button type="button" className="ping-button" disabled={props.busy} onClick={props.onDisableMicrophone}>
            Disable microphone
          </button>
          <button type="button" className="ping-button danger" disabled={props.busy} onClick={props.onRevokeConsent}>
            Revoke consent now
          </button>
        </div>
        <label className="checkbox-row">
          <input
            type="checkbox"
            checked={settings.microphoneEnabled}
            onChange={(event) => props.onApply({ microphoneEnabled: event.target.checked })}
          />
          Allow microphone capture at all (off by default)
        </label>
      </div>

      {applyError !== null ? (
        <p className="settings-apply-error" role="alert">
          settings not applied: {applyError.slice(0, 200)}
        </p>
      ) : null}

      <div className="settings-grid">
        <label>
          Wake phrase (never authenticates)
          <input
            type="text"
            value={wakePhrase}
            maxLength={64}
            onChange={(event) => {
              setWakePhrase(event.target.value);
              commit.edit({ wakePhrase: event.target.value });
            }}
            onKeyDown={(event) => {
              if (event.key === 'Enter') commit.enter();
            }}
            onBlur={() => {
              commit.edit({ wakePhrase });
              commit.fieldBlur(document.hasFocus());
            }}
          />
        </label>
        <label className="checkbox-row">
          <input
            type="checkbox"
            checked={settings.wakeWordEnabled}
            onChange={(event) => props.onApply({ wakeWordEnabled: event.target.checked })}
          />
          Wake-word detection (falls back to push-to-talk when unavailable)
        </label>
        <label>
          Push-to-talk shortcut (registered only when configured)
          <input
            type="text"
            value={shortcut}
            maxLength={64}
            placeholder="e.g. Ctrl+Shift+Space"
            onChange={(event) => {
              setShortcut(event.target.value);
              commit.edit({ pushToTalkShortcut: event.target.value });
            }}
            onKeyDown={(event) => {
              if (event.key === 'Enter') commit.enter();
            }}
            onBlur={() => {
              commit.edit({ pushToTalkShortcut: shortcut });
              commit.fieldBlur(document.hasFocus());
            }}
          />
        </label>
        <label className="checkbox-row">
          <input
            type="checkbox"
            checked={settings.pushToTalkEnabled}
            onChange={(event) => props.onApply({ pushToTalkEnabled: event.target.checked })}
          />
          Enable push-to-talk
        </label>
        <label className="checkbox-row">
          <input
            type="checkbox"
            checked={settings.followUpEnabled}
            onChange={(event) => props.onApply({ followUpEnabled: event.target.checked })}
          />
          Follow-up listening window
        </label>
        <label>
          Follow-up window (seconds, default 6)
          <input
            type="number"
            min={0.5}
            max={60}
            step={0.5}
            value={followUp}
            onChange={(event) => setFollowUp(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Enter') {
                const parsed = Number(followUp);
                if (Number.isFinite(parsed)) commit.edit({ followUpWindowSeconds: parsed });
                commit.enter();
              }
            }}
            onBlur={() => {
              const parsed = Number(followUp);
              if (Number.isFinite(parsed)) commit.edit({ followUpWindowSeconds: parsed });
              commit.fieldBlur(document.hasFocus());
            }}
          />
        </label>
        <label className="checkbox-row">
          <input
            type="checkbox"
            checked={settings.dndEnabled}
            onChange={(event) => props.onApply({ dndEnabled: event.target.checked })}
          />
          Do Not Disturb
        </label>
        <label className="checkbox-row">
          <input
            type="checkbox"
            checked={settings.quietMode}
            onChange={(event) => props.onApply({ quietMode: event.target.checked })}
          />
          Quiet mode (no speech output)
        </label>
        <label>
          Resource policy
          <select
            value={settings.resourcePolicy}
            onChange={(event) => props.onApply({ resourcePolicy: event.target.value as ResourcePolicy })}
          >
            <option value="QUIET">Quiet</option>
            <option value="BALANCED">Balanced</option>
            <option value="PERFORMANCE">Performance</option>
          </select>
        </label>
      </div>

      <div className="runtime-health-block">
        <div className="label">VOICE RUNTIME HEALTH</div>
        <ul aria-live="polite">
          {props.healthStatus === 'loading' ? (
            <li>Checking runtime health…</li>
          ) : null}
          {props.healthStatus === 'unavailable' ? (
            <li className="health-fail">
              Runtime health unavailable (backend not reachable){' '}
              <button type="button" onClick={props.onRefreshHealth}>
                Retry
              </button>
            </li>
          ) : null}
          {props.healthStatus === 'malformed' ? (
            <li className="health-fail">
              Runtime health response refused (malformed){' '}
              <button type="button" onClick={props.onRefreshHealth}>
                Retry
              </button>
            </li>
          ) : null}
          {props.healthStatus === 'ready' && props.health.length === 0 ? (
            <li>No runtime components reported.</li>
          ) : null}
          {props.healthStatus === 'ready'
            ? props.health.map((entry) => {
                const row = healthRowPresentation(entry, props.mic);
                return (
                  <li key={entry.component}>
                    <span className={`health-${row.tone}`}>{row.headline}</span> {row.label}
                    {row.note ? ` — ${row.note}` : ''}
                  </li>
                );
              })
            : null}
        </ul>
        <p className="ambient-note">
          Availability reports dependency and asset verification only — synthesis and playback
          outcomes are reported with each response, never inferred from assets. Unavailable runtimes
          are reported honestly; nothing is downloaded automatically and typed interaction keeps
          working without speech.
        </p>
      </div>
    </section>
  );
}
