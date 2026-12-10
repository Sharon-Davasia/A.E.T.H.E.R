/**
 * Ambient renderer presentation seam (P5-N04).
 *
 * Pure presentation logic used by the ambient renderer (ambient.ts) and
 * covered by regression tests: conversation progress payloads are CONSUMED
 * (not merely used to trigger a refresh), a successful text response stays
 * visible when speech fails, speech failure information is the bounded
 * vocabulary only, and the Stop display reflects the AUTHORITATIVE
 * cancellation settlement - never an immediate unverified 'cancelled'.
 */

import { speechProgressLine } from '../shared/voice';

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null;
}

export interface ConversationPresentation {
  text: string;
  operationId: string | null;
  terminal: boolean;
}

/**
 * Consume one broadcast voice-event payload.  Returns the presentation for
 * conversation progress events; null for anything else (provider events,
 * summon submissions) which keep the existing refresh-only behaviour.
 */
export function describeVoiceEvent(payload: unknown): ConversationPresentation | null {
  if (!isRecord(payload) || payload.kind !== 'voice-recognition') return null;
  const state = typeof payload.state === 'string' ? payload.state : null;
  const operationId = typeof payload.operationId === 'string' ? payload.operationId : null;
  const response = typeof payload.response === 'string' ? payload.response : null;
  const failure = typeof payload.failure === 'string' ? payload.failure : null;
  const speech = {
    stage: typeof payload.speech === 'string' ? payload.speech : null,
    failure: typeof payload.speechFailure === 'string' ? payload.speechFailure : null,
    detail: typeof payload.speechDetail === 'string' ? payload.speechDetail : null,
  };
  switch (state) {
    case 'loading':
      return { text: 'loading…', operationId, terminal: false };
    case 'generating':
      return { text: 'generating…', operationId, terminal: false };
    case 'completed': {
      // The text response stays visible; the speech line reports the honest
      // operation-bound speech state (a drained receipt never claims
      // audibility; a failed speech never retracts the answer).
      const speechLine = speechProgressLine(speech);
      const base = response !== null && response.length > 0 ? response : '(no answer)';
      return {
        text: speechLine === null ? base : `${base}\n${speechLine}`,
        operationId,
        terminal: speech.stage !== 'scheduled' && speech.stage !== 'synthesizing' && speech.stage !== 'playing',
      };
    }
    case 'cancelled':
      return { text: 'cancelled', operationId, terminal: true };
    case 'failed':
      return {
        text: `request failed${failure ? ` (${failure})` : ''}`,
        operationId,
        terminal: true,
      };
    default:
      return null;
  }
}

/**
 * The Stop display reflects the AUTHORITATIVE settlement only (P5-N04).
 * `settlement` is the bounded result returned by the desktop voice-cancel
 * boundary: a settled view, 'not_observed' (bound expired) or 'not_pending'
 * (nothing was in flight).
 */
export function describeCancellation(result: unknown): string {
  if (!isRecord(result)) return 'cancellation requested (settlement not observed)';
  const settlement = result.settlement;
  if (settlement === 'not_pending') return 'no request in flight';
  if (settlement === 'not_observed') return 'cancellation requested (settlement not observed)';
  if (isRecord(settlement) && typeof settlement.state === 'string') {
    switch (settlement.state) {
      case 'cancelled':
        return 'cancelled';
      case 'completed':
        return 'stopped (the response had already completed)';
      case 'failed': {
        const failure = typeof settlement.failure === 'string' ? settlement.failure : null;
        return `stopped (${failure ?? 'operation settled as failed'})`;
      }
      default:
        return `cancellation settled (${settlement.state})`;
    }
  }
  return 'cancellation requested (settlement not observed)';
}
