/**
 * Ambient surface renderer (Phase 5, Work Package WP7).
 *
 * A DEDICATED entry: this window runs under the restricted ambient preload
 * and never loads the dashboard application.  It renders exactly two roles —
 * Summon and Task Pulse — from read-only state plus benign summon commands.
 * It holds NO approval authority and exposes no approval affordance.
 *
 * Theme selection and reduced-motion controls are real, local and explicit.
 */

import './ambient.css';
import { describeCancellation, describeVoiceEvent } from './ambient-presentation';

interface AmbientApi {
  getVoiceState: () => Promise<unknown>;
  getVoiceHealth: () => Promise<unknown>;
  getTaskPulse: () => Promise<unknown>;
  getNotificationState: () => Promise<unknown>;
  submitSummon: (text: string) => Promise<unknown>;
  cancelVoice: () => Promise<unknown>;
  hideSummon: () => Promise<unknown>;
  onVoiceEvent: (listener: (payload: unknown) => void) => () => void;
}

declare global {
  interface Window {
    aetherAmbient?: AmbientApi;
  }
}

const root = document.getElementById('root');
const api = window.aetherAmbient;

type Theme = 'light' | 'dark';

function applyTheme(theme: Theme): void {
  document.documentElement.dataset.theme = theme;
  localStorage.setItem('aether-ambient-theme', theme);
}

function applyReducedMotion(reduced: boolean): void {
  document.documentElement.classList.toggle('reduced-motion', reduced);
  localStorage.setItem('aether-ambient-reduced-motion', reduced ? '1' : '0');
}

function readSettings(): { theme: Theme; reduced: boolean } {
  const stored = localStorage.getItem('aether-ambient-theme');
  const theme: Theme = stored === 'dark' ? 'dark' : 'light';
  const prefersReduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const storedReduced = localStorage.getItem('aether-ambient-reduced-motion');
  const reduced = storedReduced === null ? prefersReduced : storedReduced === '1';
  return { theme, reduced };
}

function text(value: unknown): string {
  if (typeof value === 'string') return value;
  if (value === null || value === undefined) return '';
  // P5-B04: presentation shows the canonical answer and honest lifecycle
  // states - never raw protocol JSON (the previous fallback serialized the
  // wire envelope verbatim, including `responsePending` acks).
  const view = value as {
    state?: string;
    response?: string | null;
    failure?: string | null;
  };
  if (typeof view?.state === 'string') {
    switch (view.state) {
      case 'completed':
        return typeof view.response === 'string' && view.response.length > 0
          ? view.response
          : '(no answer)';
      case 'loading':
        return 'loading…';
      case 'generating':
        return 'generating…';
      case 'cancelled':
        return 'cancelled';
      case 'failed':
        return `request failed${view.failure ? ` (${view.failure})` : ''}`;
      default:
        return String(view.state);
    }
  }
  if (typeof view?.response === 'string') return view.response;
  return 'unavailable';
}

function render(): void {
  if (!root) return;
  const settings = readSettings();
  root.innerHTML = '';

  const panel = document.createElement('section');
  panel.className = 'ambient-panel';
  panel.setAttribute('aria-label', 'AETHER ambient');

  const status = document.createElement('div');
  status.className = 'ambient-status';
  status.setAttribute('aria-live', 'polite');
  status.textContent = 'voice status: loading…';
  panel.appendChild(status);

  const pulse = document.createElement('div');
  pulse.className = 'ambient-pulse';
  pulse.setAttribute('aria-live', 'polite');
  pulse.textContent = 'task pulse: loading…';
  panel.appendChild(pulse);

  const form = document.createElement('form');
  form.className = 'ambient-summon';
  const input = document.createElement('input');
  input.type = 'text';
  input.maxLength = 2000;
  input.placeholder = 'Summon: type a request…';
  input.setAttribute('aria-label', 'Summon request');
  const submit = document.createElement('button');
  submit.type = 'submit';
  submit.textContent = 'Send';
  const cancel = document.createElement('button');
  cancel.type = 'button';
  cancel.textContent = 'Stop';
  form.append(input, submit, cancel);
  panel.appendChild(form);

  const reply = document.createElement('div');
  reply.className = 'ambient-reply';
  reply.setAttribute('aria-live', 'polite');
  panel.appendChild(reply);

  const controls = document.createElement('div');
  controls.className = 'ambient-controls';
  const themeButton = document.createElement('button');
  themeButton.type = 'button';
  themeButton.textContent = `theme: ${settings.theme}`;
  themeButton.addEventListener('click', () => {
    applyTheme(settings.theme === 'light' ? 'dark' : 'light');
    render();
  });
  const motionButton = document.createElement('button');
  motionButton.type = 'button';
  motionButton.textContent = `reduced motion: ${settings.reduced ? 'on' : 'off'}`;
  motionButton.addEventListener('click', () => {
    applyReducedMotion(!settings.reduced);
    render();
  });
  const hideButton = document.createElement('button');
  hideButton.type = 'button';
  hideButton.textContent = 'Hide';
  hideButton.addEventListener('click', () => {
    void api?.hideSummon();
  });
  controls.append(themeButton, motionButton, hideButton);
  panel.appendChild(controls);

  root.appendChild(panel);

  applyTheme(settings.theme);
  applyReducedMotion(settings.reduced);

  const refresh = async (): Promise<void> => {
    if (!api) {
      status.textContent = 'voice status: unavailable (restricted surface)';
      pulse.textContent = 'task pulse: unavailable';
      return;
    }
    try {
      const state = (await api.getVoiceState()) as {
        mic?: { state?: string };
        settings?: { doNotDisturb?: boolean };
      };
      const notifications = (await api.getNotificationState()) as {
        dnd?: boolean;
        quiet?: boolean;
      };
      status.textContent =
        `voice: ${state.mic?.state ?? 'UNKNOWN'}` +
        (notifications.dnd ? ' · dnd' : '') +
        (notifications.quiet ? ' · quiet' : '');
    } catch {
      status.textContent = 'voice status: unavailable';
    }
    try {
      const pulseState = (await api.getTaskPulse()) as {
        task?: { goal?: string; state?: string; verified?: boolean } | null;
        note?: string;
      };
      const task = pulseState.task ?? null;
      // Verified events only — never invented completion percentages.
      pulse.textContent = task
        ? `task: ${task.goal ?? 'unnamed'} — ${task.state ?? 'UNKNOWN'}${
            task.verified ? ' (verified)' : ''
          }`
        : `task pulse: idle${pulseState.note ? ` (${pulseState.note})` : ''}`;
    } catch {
      pulse.textContent = 'task pulse: unavailable';
    }
  };

  form.addEventListener('submit', (event) => {
    event.preventDefault();
    const value = input.value.trim();
    if (!value || !api) return;
    reply.textContent = '…';
    void (async () => {
      try {
        const response = await api.submitSummon(value);
        reply.textContent = text(response);
        input.value = '';
        await refresh();
      } catch {
        reply.textContent = 'request failed';
      }
    })();
  });
  cancel.addEventListener('click', () => {
    // P5-N04: 'cancelled' is displayed only after the AUTHORITATIVE
    // cancellation settlement - never before it, never unverified.
    reply.textContent = 'cancelling…';
    void (async () => {
      try {
        const result = await api?.cancelVoice();
        reply.textContent = describeCancellation(result);
      } catch {
        reply.textContent = 'cancellation requested (settlement not observed)';
      }
    })();
  });

  if (api) {
    api.onVoiceEvent((payload) => {
      // P5-N04: conversation progress payloads are CONSUMED - the reply
      // area presents the operation-bound generation/synthesis/playback/
      // completion/failure/cancellation states as they settle.
      const presentation = describeVoiceEvent(payload);
      if (presentation !== null) {
        reply.textContent = presentation.text;
      }
      void refresh();
    });
  }
  void refresh();
}

render();
