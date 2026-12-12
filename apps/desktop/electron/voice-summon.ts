/**
 * Typed/summon submission over the REAL authenticated request path (WP2).
 *
 * Typed input enters the SAME validated intent boundary as voice
 * transcripts - one request over the trusted channel to the backend voice
 * service (``voice.request.submit``); there is no auxiliary unauthenticated
 * server.  Genuine conversational answers arrive asynchronously from the
 * shared supervised model runtime and are collected by the OWNED bounded
 * conversation-operation lifecycle (P5-B04): loading/generating/completed/
 * failed/cancelled states, exact operation identity, no silent
 * abandonment.  Extracted as a pure seam so tests can verify the typed
 * request actually reaches the authenticated backend request path.
 */

import {
  ConversationOperationOwner,
  type ConversationSubmitOutcome,
  type ConversationView,
} from './conversation-operation';

export type SummonSubmitOutcome = ConversationSubmitOutcome;
export type { ConversationView };

export async function performSummonSubmit(
  owner: ConversationOperationOwner,
  raw: unknown,
): Promise<SummonSubmitOutcome> {
  return owner.submit(raw);
}

/**
 * IPC presentation seam (P0-3): a superseded collector's return value is
 * never published - its reply is a bounded refusal and no broadcast is
 * authorized for it.  Only owned outcomes reach the surface.
 */
export function summonReply(outcome: SummonSubmitOutcome): unknown {
  if (!outcome.submitted) return outcome.reply;
  if (outcome.superseded) return { status: 'unavailable', reason: 'superseded' };
  return outcome.view;
}

export function shouldBroadcastSummon(outcome: SummonSubmitOutcome): boolean {
  return outcome.submitted && !outcome.superseded;
}
