/**
 * Actual desktop Stop orchestration (correction assignment, item 5).
 *
 * Pure module (no Electron dependency) so the desktop request boundary is
 * testable in isolation.  Stop cancels ACTIVE SPEECH and LISTENING in the
 * backend through explicit authenticated requests, and cancels the exact
 * in-flight conversation operation where applicable — independent of
 * whether push-to-talk is currently pressed.  Task-cancellation authority
 * is preserved separately: Stop never sends a task cancellation.  Each
 * backend ack carries the accurate requested/acknowledged cancellation
 * state and is returned unchanged.
 */

export interface VoiceStopOutcome {
  status: string;
  speech?: unknown;
  listening?: unknown;
  conversation?: unknown;
}

export async function performVoiceStop(
  backendRequest: (kind: string, payload: Record<string, unknown>) => Promise<unknown>,
  options: {
    localPttCancel: () => void;
    pendingConversationOperationId?: string | null;
  },
): Promise<VoiceStopOutcome> {
  // Local shortcut state only (never a substitute for backend cancellation).
  options.localPttCancel();
  const safe = async (kind: string, payload: Record<string, unknown>): Promise<unknown> => {
    try {
      return await backendRequest(kind, payload);
    } catch {
      return { status: 'unavailable', outcome: 'UNVERIFIED_OUTCOME' };
    }
  };
  const speech = await safe('voice.speech.cancel', {});
  const listening = await safe('voice.ptt.cancel', {});
  const operationId = options.pendingConversationOperationId;
  let conversation: unknown = { status: 'not_pending' };
  if (typeof operationId === 'string' && operationId.length > 0) {
    conversation = await safe('voice.conversation.cancel', { operationId });
  }
  return { status: 'cancellation_requested', speech, listening, conversation };
}
