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
  /** Reply content; ``null`` leaves the canonical reply UNCHANGED (P5-N04:
   *  a cancellation never erases an already completed answer). */
  text: string | null;
  /**
   * Cancellation / speech-settlement line, displayed SEPARATELY from the
   * reply so a completed canonical response always stays visible.
   */
  settlement: string | null;
  /** True when the reply text carries the canonical answer. */
  hasAnswer: boolean;
  operationId: string | null;
  terminal: boolean;
  /** WP4 (P5-N10): bounded visual acknowledgment for a pending operation
   *  (<=200 chars) - never a substantive answer, never a completed claim. */
  ackText?: string | null;
  /** WP2 (P5-N12): true at ADMITSSION of a new operation - stale settlement
   *  state from earlier operations is cleared exactly here. */
  admission?: boolean;
  /** P5-N25 (P0/P1): authoritative presentation identity - the operation's
   *  provenance, its admission privacy generation (microphone-derived only)
   *  and the monotonic sequence of its ADMITSSION emission. */
  provenance?: 'typed' | 'voice-microphone' | null;
  privacyGeneration?: number | null;
  admissionSequence?: number | null;
}

/**
 * WP2 (P5-N12): a presentation for a DIFFERENT operation than the currently
 * displayed one is a stale update from an older operation and must never
 * paint - the next request must never inherit the previous settlement.
 */
export function isStalePresentation(
  presentation: ConversationPresentation,
  currentOperationId: string | null,
): boolean {
  return (
    presentation.operationId !== null &&
    currentOperationId !== null &&
    presentation.operationId !== currentOperationId
  );
}

/**
 * Consume one broadcast voice-event payload.  Returns the presentation for
 * conversation progress events; null for anything else (provider events,
 * summon submissions) which keep the existing refresh-only behaviour.
 */
/**
 * P5-N15 (P0-3): consume one ``voice-ptt`` broadcast through the actual
 * presentation paths (dashboard and ambient).  Honest capture admission,
 * recording, release, cancellation, refusal and unverified settlement are
 * distinct states, and a STALE event (an older interval than the one the
 * surface already tracks) never updates a newer interval's presentation.
 */
export interface PttPresentation {
  line: string;
  intervalId: number;
}

export function describePttEvent(
  payload: unknown,
  trackedIntervalId: number,
): PttPresentation | null {
  if (!isRecord(payload) || payload.kind !== 'voice-ptt') return null;
  const state = typeof payload.state === 'string' ? payload.state : null;
  const intervalId = typeof payload.intervalId === 'number' ? payload.intervalId : null;
  if (state === null || intervalId === null) return null;
  // Stale events must not update a newer interval.
  if (intervalId < trackedIntervalId) return null;
  const reason = typeof payload.reason === 'string' && payload.reason.length > 0 ? payload.reason : null;
  switch (state) {
    case 'recording':
      return {
        line: `recording - capture admitted (interval ${intervalId})`,
        intervalId,
      };
    case 'released':
      return { line: `capture released (interval ${intervalId}) - processing`, intervalId };
    case 'cancelled':
      return {
        line: `capture cancelled (interval ${intervalId}${reason ? `: ${reason}` : ''})`,
        intervalId,
      };
    case 'cancelling':
      // P5-N16 (P0-3): CANCELLATION_REQUESTED is presented as IN FLIGHT,
      // never as completed cancellation.
      return {
        line: `capture cancellation requested (interval ${intervalId}) - settling`,
        intervalId,
      };
    case 'refused':
      return {
        line: `capture refused${reason ? ` (${reason})` : ''} (interval ${intervalId})`,
        intervalId,
      };
    case 'unverified':
      return {
        line: `capture settlement unverified${reason ? ` (${reason})` : ''} (interval ${intervalId})`,
        intervalId,
      };
    default:
      return null;
  }
}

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
  // P5-N25 (P0/P1): authoritative presentation identity carried by the
  // emission - never inferred from a bare operation id.
  const identity: Pick<
    ConversationPresentation,
    'provenance' | 'privacyGeneration' | 'admission' | 'admissionSequence'
  > = {
    provenance:
      payload.provenance === 'voice-microphone' || payload.provenance === 'typed'
        ? payload.provenance
        : null,
    privacyGeneration: typeof payload.privacyGeneration === 'number' ? payload.privacyGeneration : null,
    admission: payload.admission === true || state === 'loading',
    admissionSequence: typeof payload.admissionSequence === 'number' ? payload.admissionSequence : null,
  };
  switch (state) {
    case 'loading':
      return {
        text: 'loading…',
        settlement: null,
        hasAnswer: false,
        operationId,
        terminal: false,
        ...identity,
      };
    case 'generating': {
      // WP4 (P5-N10): the immediate visual acknowledgment replaces the
      // bare "generating..." placeholder while the answer is pending.
      const rawAck = payload.ackText;
      const ack = typeof rawAck === 'string' && rawAck.length > 0 ? rawAck.slice(0, 200) : null;
      return {
        text: ack ?? 'generating…',
        settlement: null,
        hasAnswer: false,
        operationId,
        terminal: false,
        ackText: ack,
        ...identity,
      };
    }
    case 'completed': {
      // The text response stays visible; the speech line reports the honest
      // operation-bound speech state (a drained receipt never claims
      // audibility; a failed speech never retracts the answer).
      const base = response !== null && response.length > 0 ? response : '(no answer)';
      const hasAnswer = response !== null && response.length > 0;
      if (speech.stage === 'discarded') {
        // A cancellation-driven speech settlement is displayed SEPARATELY;
        // the canonical response stays visible (P5-N04 focused review).
        return {
          text: base,
          settlement: speechProgressLine(speech),
          hasAnswer,
          operationId,
          terminal: true,
          ...identity,
        };
      }
      const speechLine = speechProgressLine(speech);
      return {
        text: speechLine === null ? base : `${base}\n${speechLine}`,
        settlement: null,
        hasAnswer,
        operationId,
        ...identity,
        terminal: speech.stage !== 'scheduled' && speech.stage !== 'synthesizing' && speech.stage !== 'playing',
      };
    }
    case 'cancelled':
      // The canonical reply is left UNCHANGED: cancellation is displayed on
      // its own settlement line and never erases a completed answer.
      return { text: null, settlement: 'cancelled', hasAnswer: false, operationId, terminal: true, ...identity };
    case 'failed':
      return {
        text: `request failed${failure ? ` (${failure})` : ''}`,
        settlement: null,
        hasAnswer: false,
        operationId,
        terminal: true,
        ...identity,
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
export function describeCancellation(
  result: unknown,
  expectedOperationId?: string | null,
): string {
  if (!isRecord(result)) return 'cancellation requested (settlement not observed)';
  const settlement = result.settlement;
  if (settlement === 'not_pending') return 'no request in flight';
  if (settlement === 'not_observed') return 'cancellation requested (settlement not observed)';
  if (isRecord(settlement) && typeof settlement.state === 'string') {
    // Bind the settlement to the EXACT operation this display is waiting
    // for: a settlement for a different operation is never applied to the
    // current conversation, and cancellation is never inferred merely from
    // the local Stop request.
    const settledId = typeof settlement.operationId === 'string' ? settlement.operationId : null;
    if (
      settledId !== null &&
      expectedOperationId !== undefined &&
      expectedOperationId !== null &&
      settledId !== expectedOperationId
    ) {
      return 'cancellation settlement is for a different operation (not applied)';
    }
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

/**
 * P5-N21 (P1): the capture line's "processing" claim is bound to the
 * recognition lifecycle.  When recognition for the CURRENT operation
 * reaches a terminal state (completion, failure or cancellation), the line
 * transitions OUT of "processing" to "settled" - operation-bound: a stale
 * presentation for an older operation never transitions a newer interval's
 * line, and a non-terminal presentation never ends the claim.  An UNBOUND
 * line (``trackedOperationId === null``: a newer capture whose operation is
 * not yet bound) is NEVER settled by any terminal event (P5-N23/P1).
 */
export function captureLineAfterTerminalRecognition(
  captureLine: string,
  presentation: ConversationPresentation,
  trackedOperationId: string | null,
): string {
  if (!presentation.terminal) return captureLine;
  // P5-N23 (P1): an UNBOUND line is never settled by ANY terminal event -
  // foreign terminal events always belong to a different operation.
  if (trackedOperationId === null) return captureLine;
  if (presentation.operationId !== null && presentation.operationId !== trackedOperationId) {
    return captureLine;
  }
  return captureLine.includes(' - processing')
    ? `${captureLine.replace(' - processing', '')} - settled`
    : captureLine;
}

/**
 * P5-N23 (P1): revalidate a DELAYED recovered recognition snapshot against
 * a FRESH retrieval before any dashboard/Summon consumer adopts it.  A
 * delayed response is adopted only when the fresh response confirms the
 * SAME operation and privacy authority generation; adoption always follows
 * the FRESH (revalidated) view - never the stale one.
 */
export function acceptRecoveredSnapshotResponse(
  delayed: unknown,
  fresh: unknown,
): Record<string, unknown> | null {
  const read = (
    raw: unknown,
  ): {
    view: Record<string, unknown>;
    operationId: unknown;
    privacyGeneration: unknown;
    provenance: unknown;
    admissionSequence: unknown;
  } | null => {
    if (!raw || typeof raw !== 'object') return null;
    const record = raw as {
      view?: unknown; operationId?: unknown; privacyGeneration?: unknown;
      provenance?: unknown; admissionSequence?: unknown;
    };
    const view = record.view;
    if (view === null || typeof view !== 'object') return null;
    return {
      view: view as Record<string, unknown>,
      operationId: record.operationId,
      privacyGeneration: record.privacyGeneration,
      provenance: record.provenance,
      admissionSequence: record.admissionSequence,
    };
  };
  const delayedRead = read(delayed);
  const freshRead = read(fresh);
  // Nothing was retrieved, or the revalidation found no recoverable view
  // (invalidated / superseded): the delayed response is NEVER adopted.
  if (delayedRead === null || freshRead === null) return null;
  // The actual recovery contract (P5-N24): the FRESH retrieval must
  // revalidate the SAME operation under the SAME privacy authority
  // generation - otherwise the delayed response is stale and fails closed.
  if (delayedRead.operationId !== freshRead.operationId) return null;
  if (
    typeof delayedRead.privacyGeneration !== 'number' ||
    delayedRead.privacyGeneration !== freshRead.privacyGeneration
  ) {
    return null;
  }
  // Adoption follows the REVALIDATED response - never the stale one.
  // P5-N26: the adopted presentation carries the AUTHORITATIVE identity
  // from the revalidated envelope (operation identity, provenance, admission
  // privacy generation, admission ordering) - never the nested view alone.
  return {
    ...freshRead.view,
    provenance: freshRead.provenance,
    privacyGeneration: freshRead.privacyGeneration,
    admissionSequence: freshRead.admissionSequence,
  };
}
