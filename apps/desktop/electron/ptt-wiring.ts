/**
 * Production push-to-talk event -> backend recording lifecycle wiring
 * (WP4; P5-N15 corrections).  ONE implementation shared by the Electron
 * main process and the cross-language integration harness - the harness
 * exercises THIS production wiring against the real authenticated channel,
 * never a substitute.
 */

import type { PushToTalkManager } from './push-to-talk';
import type { ConversationOperationOwner } from './conversation-operation';

export function ptWireBackend(
  ptt: PushToTalkManager,
  backendRequest: (kind: string, payload: Record<string, unknown>) => Promise<unknown>,
  conversationOps: ConversationOperationOwner,
  broadcast: (payload: unknown) => void,
  provider?: {
    beginCaptureActivity(): unknown;
    endCaptureActivity(): unknown;
  },
): void {
  // P5-N15 (P0-2/3): exact interval ownership on the presentation side.
  // A stale admission/release/cancel response must never update a NEWER
  // interval's presentation nor cancel it, and every response echo is
  // validated before any success is reported.
  let highestSeen = 0;
  ptt.onEvent((event) => {
    const intervalId = event.intervalId;
    if (intervalId > highestSeen) highestSeen = intervalId;
    const stale = (): boolean => highestSeen > intervalId;
    const echoMatches = (response: unknown): boolean => {
      const echo = (response as { intervalId?: unknown } | undefined)?.intervalId;
      return echo === intervalId;
    };
    const note = (state: string, reason?: string): void => {
      if (stale()) return;
      broadcast({ kind: 'voice-ptt', state, intervalId, reason: reason ?? null });
    };
    if (event.type === 'press') {
      void (async () => {
        try {
          const response = (await backendRequest('voice.ptt.press', { intervalId })) as
            | { status?: string; intervalId?: unknown }
            | undefined;
          // A stale admission must not present recording state for a newer
          // interval and must not cancel it.
          if (stale()) return;
          if (response && response.status === 'ready' && echoMatches(response)) {
            // VERIFIED backend capture admission: only NOW is recording
            // shown - consent alone never reaches this point.
            provider?.beginCaptureActivity();
            note('recording', 'capture admitted');
            return;
          }
          provider?.endCaptureActivity();
          note('refused', 'capture admission refused');
          ptt.cancel('capture-admission-refused');
        } catch {
          if (stale()) return;
          provider?.endCaptureActivity();
          note('unverified', 'capture admission unavailable');
          ptt.cancel('capture-admission-unavailable');
        }
      })();
      return;
    }
    if (event.type === 'release') {
      // Recognized text, assistant response and speech state are delivered
      // through the OWNED bounded conversation-operation lifecycle (P5-B04).
      void (async () => {
        try {
          const response = (await backendRequest('voice.ptt.release', { intervalId })) as
            | {
                status?: string;
                reason?: string;
                intervalId?: unknown;
                operationId?: string | null;
                text?: string | null;
                speech?: string | null;
              }
            | undefined;
          if (stale()) return;
          provider?.endCaptureActivity();
          if (
            !response ||
            !echoMatches(response) ||
            response.status === 'refused'
          ) {
            note(
              'refused',
              response?.reason === 'stale_interval'
                ? 'stale capture interval release'
                : 'release refused by the backend',
            );
            return;
          }
          note('released');
          const operationId = response.operationId;
          if (typeof operationId !== 'string' || operationId.length === 0) return;
          await conversationOps.adoptForRecognition(operationId, {
            text: response.text ?? null,
            speech: response.speech ?? null,
          });
        } catch {
          // Unverified settlement is shown honestly - never a silent
          // swallow and never a false 'cancelled'.
          if (stale()) return;
          provider?.endCaptureActivity();
          note('unverified', 'release settlement could not be confirmed');
        }
      })();
      return;
    }
    // Cancellation (Stop, disable, reconfigure, revocation, shutdown,
    // release timeout): always propagated to the authoritative backend.
    void backendRequest('voice.ptt.cancel', { intervalId }).then(
      (response) => {
        if (stale()) return;
        provider?.endCaptureActivity();
        const typed = response as { status?: string; intervalId?: unknown; stale?: boolean };
        if (typed && typed.status === 'ready' && echoMatches(typed) && typed.stale !== true) {
          note('cancelled', event.reason);
          return;
        }
        if (typed && typed.stale === true) {
          // Stale cancellation: the newer capture is untouched; say so.
          note('refused', 'stale interval cancellation ignored');
          return;
        }
        note('unverified', 'cancellation could not be confirmed');
      },
      () => {
        if (stale()) return;
        provider?.endCaptureActivity();
        note('unverified', 'cancellation could not be confirmed');
      },
    );
  });
}
