/**
 * Typed/summon submission over the REAL authenticated request path (WP2).
 *
 * Typed input enters the SAME validated intent boundary as voice
 * transcripts - one request over the trusted channel to the backend voice
 * service (``voice.request.submit``); there is no auxiliary unauthenticated
 * server.  Genuine conversational answers arrive asynchronously from the
 * shared supervised model runtime and are collected by polling the bounded
 * operation registry; without a model the deterministic response is
 * returned as-is.  Extracted as a pure seam so tests can verify the typed
 * request actually reaches the authenticated backend request path.
 */

export type SummonSubmitOutcome =
  | { submitted: true; text: string; response: unknown }
  | { submitted: false; reply: { status: 'unavailable'; reason: 'empty_request' } };

export async function performSummonSubmit(
  backendRequest: (kind: string, payload: Record<string, unknown>) => Promise<unknown>,
  raw: unknown,
  trackConversationOperation: (operationId: string | null) => void,
): Promise<SummonSubmitOutcome> {
  const text = typeof raw === 'string' ? raw.slice(0, 2000) : '';
  if (!text.trim()) {
    return { submitted: false, reply: { status: 'unavailable', reason: 'empty_request' } };
  }
  // The real authenticated request path (WP2): typed/summon input enters
  // the SAME validated intent boundary as voice transcripts, routed by the
  // backend service.  The result is authoritative and is also surfaced to
  // the ambient UI.
  const response = await backendRequest('voice.request.submit', {
    text,
    source: 'summon',
  });
  // Genuine conversational answers arrive asynchronously from the shared
  // supervised model runtime (Phase 5 blocker 5).  Poll the bounded
  // operation registry; the displayed and spoken response is the same
  // canonical personalised string produced by the backend presentation
  // layer.  Without a model the deterministic response is returned as-is.
  let finalResponse: unknown = response;
  const pending = response as { responsePending?: boolean; operationId?: string } | null;
  if (pending && pending.responsePending === true && typeof pending.operationId === 'string') {
    const operationId = pending.operationId;
    trackConversationOperation(operationId);
    for (let attempt = 0; attempt < 40; attempt += 1) {
      await new Promise((resolve) => setTimeout(resolve, 250));
      let polled: { state?: string; response?: string } | null;
      try {
        polled = (await backendRequest('voice.conversation.result', {
          operationId,
        })) as { state?: string; response?: string } | null;
      } catch {
        break;
      }
      if (
        polled
        && (polled.state === 'completed' || polled.state === 'unavailable' || polled.state === 'cancelled')
      ) {
        finalResponse = {
          ...(response as Record<string, unknown>),
          state: polled.state,
          response: polled.response,
          responsePending: false,
        };
        trackConversationOperation(null);
        break;
      }
    }
  }
  return { submitted: true, text, response: finalResponse };
}
