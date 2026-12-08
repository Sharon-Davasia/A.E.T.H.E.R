/**
 * Ambient surfaces: Summon panel and Task Pulse (Phase 5, Work Package F).
 *
 * Compact, non-focus-stealing views driven by verified backend events.
 * No sensitive source text or credentials are ever rendered here; the full
 * conversation text lives in the dashboard.  This surface holds no
 * approval authority — significant changes route to the trusted approval
 * window through the main process.
 */
import React from 'react';
import type {
  MicStateView,
  SummonViewState,
  TaskPulseView,
  VoiceRuntimeHealthView,
} from '../shared/voice';

interface AmbientSurfaceProps {
  view: SummonViewState | null;
  health: VoiceRuntimeHealthView[];
  busy: boolean;
  onSubmit: (text: string) => void;
  onCancel: () => void;
  onHide: () => void;
  onPauseTask: () => void;
  onStopTask: () => void;
  onViewDetails: () => void;
}

const MIC_LABEL: Record<MicStateView['state'], string> = {
  DISABLED: 'Microphone off (typed input available)',
  REQUESTED: 'Microphone consent requested',
  GRANTED: 'Microphone active',
  DENIED: 'Microphone denied',
  REVOKED: 'Microphone consent revoked',
  DEVICE_UNAVAILABLE: 'No capture device available',
};

function TaskPulse({ task, onPauseTask, onStopTask, onViewDetails }: {
  task: TaskPulseView;
  onPauseTask: () => void;
  onStopTask: () => void;
  onViewDetails: () => void;
}): React.JSX.Element {
  const status = task.stale ? 'STALE EVENT — reconnecting for authoritative state' : task.state;
  return (
    <section className="task-pulse" aria-label="Task progress">
      <div className="label">TASK PULSE</div>
      <div className="task-goal" title={task.goal}>{task.goal.slice(0, 120)}</div>
      <div className="task-state" aria-live="polite">
        {status}
        {task.failure ? ` · ${task.failure}` : ''}
      </div>
      <div className="task-steps">
        {task.completedSteps} completed · {task.remainingSteps} remaining
      </div>
      <div className="row">
        <button type="button" className="ping-button" onClick={onPauseTask}>Pause</button>
        <button type="button" className="ping-button danger" onClick={onStopTask}>Stop</button>
        <button type="button" className="ping-button" onClick={onViewDetails}>View Details</button>
      </div>
    </section>
  );
}

export function AmbientSurface(props: AmbientSurfaceProps): React.JSX.Element {
  const { view, health, busy } = props;
  const [draft, setDraft] = React.useState('');
  const inputRef = React.useRef<HTMLInputElement>(null);

  const submit = (): void => {
    const text = draft.trim();
    if (!text) return;
    props.onSubmit(text);
    setDraft('');
  };

  return (
    <section className="ambient-surface" aria-label="AETHER summon panel">
      <header className="ambient-header">
        <div className="label">AETHER · SUMMON</div>
        <button type="button" className="ping-button" onClick={props.onHide} aria-label="Hide summon panel">
          Hide
        </button>
      </header>

      <div className="ambient-context" aria-live="polite">
        {view?.projectContext ? `Context: ${view.projectContext}` : 'Context: none selected'}
      </div>

      <div className={`mic-indicator mic-${view?.mic.state ?? 'DISABLED'.toLowerCase()}`} aria-live="polite">
        <span aria-hidden="true">●</span> {MIC_LABEL[view?.mic.state ?? 'DISABLED']}
      </div>

      <form
        className="ambient-input-row"
        onSubmit={(event) => {
          event.preventDefault();
          submit();
        }}
      >
        <input
          ref={inputRef}
          className="ambient-input"
          type="text"
          value={draft}
          maxLength={2000}
          placeholder="Type a request (voice is optional)…"
          aria-label="Typed request"
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Escape') {
              setDraft('');
              props.onCancel();
            }
          }}
        />
        <button type="submit" className="ping-button primary" disabled={busy || draft.trim() === ''}>
          Send
        </button>
        <button type="button" className="ping-button danger" onClick={props.onCancel} disabled={busy}>
          Cancel
        </button>
      </form>

      {view?.transcript ? (
        <div className={`transcript ${view.transcript.final ? 'final' : 'interim'}`} aria-live="polite">
          {view.transcript.final ? 'Final transcript: ' : 'Live transcription: '}
          {view.transcript.text}
        </div>
      ) : null}

      {view?.currentRequest ? (
        <div className="current-request">Request: {view.currentRequest}</div>
      ) : null}

      {view?.responseText ? (
        <div className="response-text">{view.responseText}</div>
      ) : null}

      {view?.actionStatus ? (
        <div className="action-status" aria-live="polite">Status: {view.actionStatus}</div>
      ) : null}

      {view?.task ? (
        <TaskPulse
          task={view.task}
          onPauseTask={props.onPauseTask}
          onStopTask={props.onStopTask}
          onViewDetails={props.onViewDetails}
        />
      ) : null}

      {health.length > 0 ? (
        <details className="runtime-health">
          <summary>Voice runtime health</summary>
          <ul>
            {health.map((entry) => (
              <li key={entry.component}>
                <span className={`health-${entry.state.toLowerCase()}`}>{entry.state}</span>{' '}
                {entry.component}
                {entry.detail ? ` — ${entry.detail}` : ''}
              </li>
            ))}
          </ul>
        </details>
      ) : null}

      <p className="ambient-note">
        Hiding this panel keeps AETHER running in the tray. Exit from the tray menu.
      </p>
    </section>
  );
}
