/**
 * Production push-to-talk event -> backend recording lifecycle wiring
 * (WP4; P5-N15 corrections, P5-N16 lifecycle closure).  ONE implementation
 * shared by the Electron main process and the cross-language integration
 * harness - the harness exercises THIS production wiring against the real
 * authenticated channel, never a substitute.
 *
 * P5-N16: interval handling is EXACT phase/ownership validation, not a
 * numeric highest-seen comparison.  A terminal interval (released,
 * cancelled, revoked, disabled, shut down or superseded) can NEVER return
 * to recording; a legitimate completed-release (recognition-operation
 * adoption) is processed even when a newer interval exists.  Cancellation
 * is presented as COMPLETED only on authoritative
 * CANCELLATION_ACKNOWLEDGED settlement.
 */

import type { PushToTalkManager } from './push-to-talk';
import type { ConversationOperationOwner } from './conversation-operation';

export interface PttCaptureProvider {
  beginCaptureActivity(intervalId?: number): unknown;
  endCaptureActivity(intervalId?: number): unknown;
  /**
   * P5-N16 (P0-1): capture admission may be transmitted only when local
   * microphone enablement and valid consent are present and no privacy
   * release/shutdown is pending.  Providers that do not expose the gate
   * (minimal test doubles) keep the pre-gate behaviour.
   */
  readonly captureAdmissionAllowed?: boolean;
  /**
   * P5-N17: the privacy authority generation.  Microphone-derived release
   * processing binds to the generation in force when the release began;
   * any revoke/disable/shutdown that intervenes invalidates the adoption
   * authority - even when no shortcut interval remains pressed.
   */
  readonly authorityGeneration?: number;
}

/** Exact per-interval lifecycle phase (P5-N16, P0-2). */
type IntervalPhase = 'open' | 'released' | 'closed';

export function ptWireBackend(
  ptt: PushToTalkManager,
  backendRequest: (kind: string, payload: Record<string, unknown>) => Promise<unknown>,
  conversationOps: ConversationOperationOwner,
  broadcast: (payload: unknown) => void,
  provider?: PttCaptureProvider,
): void {
  const phases = new Map<number, IntervalPhase>();
  /** Intervals whose press was actually transmitted (admission requested). */
  const transmitted = new Set<number>();
  /** Cancellation requests awaiting their authoritative settlement. */
  const pendingCancels = new Set<number>();
  let highestSeen = 0;

  const isRecord = (value: unknown): value is Record<string, unknown> =>
    typeof value === 'object' && value !== null;
  const phase = (intervalId: number): IntervalPhase => phases.get(intervalId) ?? 'closed';
  const echoMatches = (response: unknown, intervalId: number): boolean =>
    isRecord(response) && response.intervalId === intervalId;

  /**
   * Presentation-note suppression only: a newer interval's presentation is
   * never overwritten by an older interval's note (mirrors the stale rule
   * of describePttEvent).  PROCESSING side effects are governed by the
   * interval phase, not by this note suppression.
   */
  const noteStale = (intervalId: number): boolean => highestSeen > intervalId;
  // P5-N22 (P1): each capture interval is bound to its ACTUAL recognition
  // operation ID through the authenticated release response.  Presentation
  // notes carry the binding so consumers can distinguish an unrelated
  // conversation or a PREVIOUS recognition's terminal event from this
  // capture's own recognition.
  const boundOperations = new Map<number, string>();
  const note = (state: string, intervalId: number, reason?: string, operationId?: string): void => {
    if (noteStale(intervalId)) return;
    broadcast({
      kind: 'voice-ptt',
      state,
      intervalId,
      reason: reason ?? null,
      operationId: operationId ?? boundOperations.get(intervalId) ?? null,
    });
  };

  ptt.onEvent((event) => {
    const intervalId = event.intervalId;
    if (intervalId > highestSeen) highestSeen = intervalId;

    if (event.type === 'press') {
      // Defensive: a press supersedes any OPEN interval (two captures can
      // never be open at once).  A RELEASING interval keeps its phase: its
      // completed-release settlement (recognition-operation adoption) is
      // still in flight and must never be suppressed (P5-N16, P0-2).
      for (const [id, ph] of phases) {
        if (id !== intervalId && ph === 'open') phases.set(id, 'closed');
      }
      // P5-N16 (P0-1): a capture admission request is NEVER transmitted
      // without local microphone enablement and valid consent, or while a
      // privacy release/shutdown is pending.  The backend remains the final
      // capture authority; this gate only refuses to even ask.
      if (provider?.captureAdmissionAllowed === false) {
        phases.set(intervalId, 'closed');
        note('refused', intervalId, 'microphone capture authority is not granted');
        return;
      }
      phases.set(intervalId, 'open');
      transmitted.add(intervalId);
      void (async () => {
        try {
          const response = await backendRequest('voice.ptt.press', { intervalId });
          // P5-N16 (P0-2): exact phase validation - a delayed admission
          // response for an interval that has ALREADY CLOSED (release,
          // cancellation, revocation, disable, shutdown or replacement) can
          // never return it to recording, with or without a replacement.
          if (phase(intervalId) !== 'open') return;
          if (
            isRecord(response) &&
            response.status === 'ready' &&
            echoMatches(response, intervalId)
          ) {
            // VERIFIED backend capture admission: only NOW is recording
            // shown - consent alone never reaches this point.
            provider?.beginCaptureActivity(intervalId);
            note('recording', intervalId, 'capture admitted');
            return;
          }
          phases.set(intervalId, 'closed');
          provider?.endCaptureActivity(intervalId);
          note('refused', intervalId, 'capture admission refused');
          ptt.cancel('capture-admission-refused');
        } catch {
          if (phase(intervalId) !== 'open') return;
          phases.set(intervalId, 'closed');
          provider?.endCaptureActivity(intervalId);
          note('unverified', intervalId, 'capture admission unavailable');
          ptt.cancel('capture-admission-unavailable');
        }
      })();
      return;
    }

    if (event.type === 'release') {
      // P5-N17: bind this release's processing to the privacy authority
      // generation in force right now.
      const authorityGen = provider?.authorityGeneration ?? 0;
      const authorityIntact = (): boolean =>
        (provider?.authorityGeneration ?? 0) === authorityGen;
      if (phase(intervalId) === 'open') phases.set(intervalId, 'released');
      // A release whose press was never transmitted (admission gate) or
      // whose interval already closed sends nothing and processes nothing.
      if (!transmitted.has(intervalId) || phase(intervalId) === 'closed') {
        phases.set(intervalId, 'closed');
        return;
      }
      // Recognized text, assistant response and speech state are delivered
      // through the OWNED bounded conversation-operation lifecycle (P5-B04).
      void (async () => {
        try {
          const response = await backendRequest('voice.ptt.release', { intervalId });
          // P5-N16 (P0-2): only the interval's OWN intentional release
          // processes its settlement.  A cancelled or superseded interval's
          // response never adopts recognition work; an intentional release
          // is processed (adoption, ownership end) even when a NEWER
          // interval exists - legitimate completed-release processing is
          // never suppressed.
          if (phase(intervalId) !== 'released') return;
          // P5-N17: a privacy invalidation (revoke, disable, shutdown) that
          // intervened since this release began voids its microphone-derived
          // processing: no note and NO stale recognition adoption.
          if (!authorityIntact()) return;
          provider?.endCaptureActivity(intervalId);
          if (
            !isRecord(response) ||
            !echoMatches(response, intervalId) ||
            response.status === 'refused'
          ) {
            note(
              'refused',
              intervalId,
              isRecord(response) && response.reason === 'stale_interval'
                ? 'stale capture interval release'
                : 'release refused by the backend',
            );
            return;
          }
          const operationId = response.operationId;
          if (typeof operationId === 'string' && operationId.length > 0) {
            // P5-N22 (P1): bind interval -> recognition operation BEFORE any
            // further note for this interval is published.
            boundOperations.set(intervalId, operationId);
          }
          note('released', intervalId);
          if (typeof operationId !== 'string' || operationId.length === 0) return;
          await conversationOps.adoptForRecognition(operationId, {
            text: typeof response.text === 'string' ? response.text : null,
            speech: typeof response.speech === 'string' ? response.speech : null,
          });
        } catch {
          // Unverified settlement is shown honestly - never a silent
          // swallow and never a false 'cancelled'.
          if (phase(intervalId) !== 'released') return;
          if (!authorityIntact()) return;
          provider?.endCaptureActivity(intervalId);
          note('unverified', intervalId, 'release settlement could not be confirmed');
        }
      })();
      return;
    }

    // Cancellation (Stop, disable, reconfigure, revocation, shutdown,
    // release timeout): propagated to the authoritative backend for every
    // interval whose press was actually transmitted.
    phases.set(intervalId, 'closed');
    if (!transmitted.has(intervalId)) return;
    pendingCancels.add(intervalId);
    void backendRequest('voice.ptt.cancel', { intervalId }).then(
      (response) => {
        if (!pendingCancels.has(intervalId)) return;
        pendingCancels.delete(intervalId);
        provider?.endCaptureActivity(intervalId);
        const typed = response;
        if (
          isRecord(typed) &&
          typed.status === 'ready' &&
          echoMatches(typed, intervalId) &&
          typed.stale !== true
        ) {
          // P5-N16 (P0-3): authoritative acknowledged settlement is
          // REQUIRED before cancellation is presented as COMPLETED.
          // Requested, unavailable, malformed, unverified and
          // still-settling outcomes stay distinguishable.
          const cancellation = isRecord(typed.cancellation) ? typed.cancellation : null;
          const outcome =
            cancellation !== null && typeof cancellation.outcome === 'string'
              ? cancellation.outcome
              : null;
          if (outcome === 'CANCELLATION_ACKNOWLEDGED') {
            note('cancelled', intervalId, event.reason);
            return;
          }
          if (outcome === 'CANCELLATION_REQUESTED') {
            note(
              'cancelling',
              intervalId,
              event.reason ?? 'cancellation requested; capture still settling',
            );
            return;
          }
          note(
            'unverified',
            intervalId,
            outcome !== null
              ? `cancellation outcome ${outcome} is not a verified settlement`
              : 'cancellation outcome missing or malformed',
          );
          return;
        }
        if (isRecord(typed) && typed.stale === true) {
          // Stale cancellation: the newer capture is untouched; say so.
          note('refused', intervalId, 'stale interval cancellation ignored');
          return;
        }
        note('unverified', intervalId, 'cancellation could not be confirmed');
      },
      () => {
        if (!pendingCancels.has(intervalId)) return;
        pendingCancels.delete(intervalId);
        provider?.endCaptureActivity(intervalId);
        note('unverified', intervalId, 'cancellation could not be confirmed');
      },
    );
  });
}
