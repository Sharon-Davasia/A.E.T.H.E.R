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
import {
  acceptRecoveredSnapshotResponse,
  captureLineAfterTerminalRecognition,
  describeCancellation,
  describePttEvent,
  describeVoiceEvent,
  isStalePresentation,
} from './ambient-presentation';

interface AmbientApi {
  getVoiceState: () => Promise<unknown>;
  getRecognitionSnapshot: () => Promise<unknown>;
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

// P5-N04 (focused review): the canonical response is NEVER erased by a
// cancellation.  Conversation content lives in the reply; cancellation and
// speech settlement live on their own line.  The state survives render()
// rebuilds (theme / reduced-motion toggles).
let replyText = '';
let settlementText = '';
let replyHasAnswer = false;
let currentOperationId: string | null = null;
let currentPttInterval = 0;
let currentPttLine = '';
// P5-N22 (P1): the capture line's ACTUAL recognition operation binding
// (from the authenticated release response notes).  A terminal event never
// settles the line while unbound or under a different operation.
let currentLineOperationId: string | null = null;
// P5-N25 (P0): presentation invalidation floor - microphone-derived
// presentation admitted under an invalidated privacy generation can never
// paint, and already-rendered microphone content is cleared on revocation.
let micPrivacyFloor = 0;
// P5-N25 (P1): authoritative admission sequence - presentation ownership
// transfers ONLY for a valid newly admitted operation (strictly newer
// admission), never for every different operation id.
let currentAdmissionSequence = 0;
// P5-N25 (P0): provenance of the currently displayed reply - invalidation
// clears exactly the microphone-derived content; typed content survives.
let currentReplyProvenance: 'typed' | 'voice-microphone' | null = null;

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
  reply.textContent = replyText;
  panel.appendChild(reply);

  const settlement = document.createElement('div');
  settlement.className = 'ambient-settlement';
  settlement.setAttribute('aria-live', 'polite');
  settlement.textContent = settlementText;
  panel.appendChild(settlement);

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

  const paintReply = (text: string, hasAnswer: boolean): void => {
    replyText = text;
    replyHasAnswer = hasAnswer;
    reply.textContent = replyText;
  };
  const paintSettlement = (text: string): void => {
    settlementText = text;
    settlement.textContent = settlementText;
  };
  // P5-N25 (P0): revoking or disabling the microphone authority invalidates
  // ALREADY-RENDERED microphone-derived presentation - the cached response,
  // answer, settlement and capture-line state are cleared, so no render()
  // rebuild, theme change or delayed event can resurrect them.
  const clearInvalidatedPresentation = (): void => {
    currentOperationId = null;
    currentLineOperationId = null;
    currentPttLine = '';
    // Only the MICROPHONE-derived content is invalidated; typed responses
    // and typed interaction remain functional across mic invalidation.
    if (currentReplyProvenance !== 'typed') {
      currentReplyProvenance = null;
      paintReply('', false);
    }
    paintSettlement('');
  };
  const applyPresentation = (
    presentation: {
      text: string | null; settlement: string | null; hasAnswer: boolean;
      operationId: string | null; terminal: boolean; admission?: boolean;
      provenance?: 'typed' | 'voice-microphone' | null;
      privacyGeneration?: number | null;
      admissionSequence?: number | null;
    },
  ): void => {
    // P5-N25 (P0): a microphone-derived presentation admitted under an
    // invalidated privacy generation can never paint - delayed live events,
    // async responses or snapshot retrievals must never restore it.
    if (
      presentation.provenance === 'voice-microphone' &&
      typeof presentation.privacyGeneration === 'number' &&
      presentation.privacyGeneration < micPrivacyFloor
    ) {
      return;
    }
    // P5-N12: admission of a NEW operation clears stale settlement state;
    // stale updates from older operations are rejected and never paint.
    // P5-N25 (P1): the admission must be AUTHORITATIVE - ownership
    // transfers only for a valid NEWLY admitted operation (strictly newer
    // admission sequence); a delayed admission from an older operation
    // never takes ownership and never overwrites the current answer.
    if (presentation.admission === true) {
      if (typeof presentation.admissionSequence === 'number') {
        if (presentation.admissionSequence <= currentAdmissionSequence) return;
        currentAdmissionSequence = presentation.admissionSequence;
      }
      currentOperationId = null;
      paintSettlement('');
    } else {
      // P5-N26: a non-admission response whose operation was admitted
      // BEFORE the currently owned one is a stale asynchronous response or
      // superseded content (typed responses included): it never paints.
      if (
        typeof presentation.admissionSequence === 'number' &&
        presentation.admissionSequence < currentAdmissionSequence
      ) {
        return;
      }
      if (isStalePresentation(presentation, currentOperationId)) {
        return;
      }
    }
    // P5-N26: the surface tracks the admission ordering of the content it
    // displays (recovered operations included).
    if (
      typeof presentation.admissionSequence === 'number' &&
      presentation.admissionSequence > currentAdmissionSequence
    ) {
      currentAdmissionSequence = presentation.admissionSequence;
    }
    if (presentation.operationId !== null) currentOperationId = presentation.operationId;
    if (presentation.text !== null) {
      paintReply(presentation.text, presentation.hasAnswer);
      // P5-N26: known authoritative provenance is never erased or
      // overwritten merely because a secondary response omits metadata.
      currentReplyProvenance = presentation.provenance ?? currentReplyProvenance;
    } else if (presentation.terminal && !replyHasAnswer) {
      // Nothing to preserve: stale progress text is cleared honestly.
      paintReply('(no answer)', false);
    }
    if (presentation.terminal) {
      // P5-N21 (P1): a terminal recognition outcome for the current
      // operation ends the capture line's processing claim.  P5-N23 (P1):
      // the shared consumer helper owns the binding rule - an unbound line
      // is never settled by any terminal event.
      currentPttLine = captureLineAfterTerminalRecognition(
        currentPttLine,
        presentation,
        currentLineOperationId,
      );
      if (presentation.settlement === null && currentPttLine !== '') {
        paintSettlement(currentPttLine);
      }
    }
    if (presentation.settlement !== null) paintSettlement(presentation.settlement);
  };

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
    // P5-N12: a new request admits a new operation - stale settlement
    // state ("stopped (the response had already completed)") never carries
    // over to the next request.
    currentOperationId = null;
    paintSettlement('');
    paintReply('…', false);
    void (async () => {
      try {
        const response = await api.submitSummon(value);
        const presentation = describeVoiceEvent({
          ...(typeof response === 'object' && response !== null ? response : {}),
          kind: 'voice-recognition',
        });
        if (presentation !== null) {
          applyPresentation(presentation);
        } else {
          // P5-N26: a non-presentable response (refusal, superseded marker,
          // raw text) still carries its admission ordering: a stale
          // asynchronous response never overwrites content owned by a newer
          // admitted operation.
          const responseSequence = (response as { admissionSequence?: unknown } | null)
            ?.admissionSequence;
          const stale =
            typeof responseSequence === 'number' && responseSequence < currentAdmissionSequence;
          if (!stale) {
            paintReply(typeof response === 'string' && response.length > 0 ? response : text(response), typeof response === 'string' && response.length > 0);
          }
        }
        input.value = '';
        await refresh();
      } catch {
        paintReply('request failed', false);
      }
    })();
  });
  cancel.addEventListener('click', () => {
    // P5-N04: 'cancelled' is displayed only after the AUTHORITATIVE
    // cancellation settlement - never before it, never unverified.  The
    // canonical response stays visible: cancellation and speech settlement
    // are displayed SEPARATELY, bound to the exact operation in flight at
    // this moment - never inferred merely from this local request.
    const boundOperation = currentOperationId;
    paintSettlement('cancelling…');
    void (async () => {
      try {
        const result = await api?.cancelVoice();
        if (currentOperationId !== boundOperation) return;
        paintSettlement(describeCancellation(result, boundOperation));
      } catch {
        if (currentOperationId !== boundOperation) return;
        paintSettlement('cancellation requested (settlement not observed)');
      }
    })();
  });

  if (api) {
    // P5-N24 (P1): every live event owns this surface from its arrival -
    // the recovery below adopts its snapshot only when the live channel was
    // silent for the whole recovery (two retrievals alone are NOT sufficient).
    let liveEventEpoch = 0;
    api.onVoiceEvent((payload) => {
      liveEventEpoch += 1;
      // P5-N25 (P0): microphone authority invalidation - already-rendered
      // microphone-derived content is CLEARED immediately and never
      // restored by delayed events or retrievals.
      const privacyPayload = payload as {
        kind?: unknown; event?: unknown; privacyGeneration?: unknown;
      } | null;
      if (privacyPayload !== null && privacyPayload.kind === 'voice-privacy') {
        const generation =
          typeof privacyPayload.privacyGeneration === 'number'
            ? privacyPayload.privacyGeneration
            : null;
        if (generation !== null && generation > micPrivacyFloor) {
          micPrivacyFloor = generation;
        }
        if (privacyPayload.event === 'invalidated' || privacyPayload.event === 'reauthorized') {
          // P5-N26: an explicitly successful fresh authority generation
          // supersedes the prior MICROPHONE-derived presentation exactly as
          // an invalidation does - typed content is preserved.
          clearInvalidatedPresentation();
        }
        void refresh();
        return;
      }
      // P5-N04: conversation progress payloads are CONSUMED - the reply
      // area presents the operation-bound generation/synthesis/playback/
      // completion/failure states as they settle, while cancellation and
      // speech settlement render SEPARATELY (a completed answer is never
      // erased).
      const presentation = describeVoiceEvent(payload);
      if (presentation !== null) {
        applyPresentation(presentation);
      }
      // P5-N15 (P0-3): capture-interval presentation (admission, recording,
      // release, cancellation, refusal, unverified settlement) - stale
      // events for older intervals never update this surface.
      const pttPresentation = describePttEvent(payload, currentPttInterval);
      if (pttPresentation !== null) {
        currentPttInterval = pttPresentation.intervalId;
        currentPttLine = pttPresentation.line;
        // P5-N22 (P1): bind (or re-bind) the line's recognition operation
        // from the authenticated lifecycle notes; a new capture starts
        // unbound and is settled only by its own recognition.
        const bound = (payload as { operationId?: unknown } | null)?.operationId;
        currentLineOperationId = typeof bound === 'string' && bound.length > 0 ? bound : null;
        paintSettlement(currentPttLine);
      }
      void refresh();
    });
    // P5-N21 (P1): bounded recovery of the CURRENT authorized operation
    // view when Summon is explicitly opened (the surface loads exactly
    // then).  A result broadcast before the window existed is recovered
    // through the trusted IPC boundary; stale or privacy-invalidated
    // results are never replayed (operation binding rejects them).
    void (async () => {
      try {
        const recoveryEpoch = liveEventEpoch;
        const snapshot = await api.getRecognitionSnapshot();
        // P5-N23 (P1): revalidate the DELAYED snapshot against a FRESH
        // retrieval before presenting it to the recovered surface; stale or
        // privacy-invalidated results are rejected by the shared helper.
        let fresh: unknown = null;
        try {
          fresh = await api.getRecognitionSnapshot();
        } catch {
          fresh = null;
        }
        // P5-N24 (P1): any live event - a newer presentation or a privacy
        // invalidation - delivered while the recovery was in flight owns
        // this surface; the delayed snapshot is dropped entirely.
        if (liveEventEpoch !== recoveryEpoch) return;
        const view = acceptRecoveredSnapshotResponse(snapshot, fresh);
        if (view !== null) {
          const presentation = describeVoiceEvent({
            ...view,
            kind: 'voice-recognition',
          });
          if (presentation !== null) applyPresentation(presentation);
        }
      } catch {
        // bounded recovery is best-effort; live events stay authoritative
      }
    })();
  }
  void refresh();
}

render();
