/**
 * Correction assignment item 5 — actual desktop Stop behavior.
 *
 * Stop must cancel active speech and listening in the backend through
 * explicit requests, cancel the exact in-flight conversation operation
 * where applicable, work even when push-to-talk is not pressed, preserve
 * the separate task-cancellation authority, and return the backend's
 * accurate requested/acknowledged cancellation states unchanged.
 */
import assert from 'node:assert/strict';
import test from 'node:test';

import { performVoiceStop } from '../electron/voice-stop';

interface Call {
  kind: string;
  payload: Record<string, unknown>;
}

function recorder(results: Record<string, unknown> = {}): {
  calls: Call[];
  backendRequest: (kind: string, payload: Record<string, unknown>) => Promise<unknown>;
} {
  const calls: Call[] = [];
  const backendRequest = async (kind: string, payload: Record<string, unknown>): Promise<unknown> => {
    calls.push({ kind, payload });
    return results[kind] ?? { status: 'ready', outcome: 'CANCELLATION_ACKNOWLEDGED' };
  };
  return { calls, backendRequest };
}

test('Stop cancels speech and listening even when PTT is not pressed', async () => {
  const { calls, backendRequest } = recorder();
  let localCancelled = false;
  const outcome = await performVoiceStop(backendRequest, {
    localPttCancel: () => {
      localCancelled = true;
    },
    pendingConversationOperationId: null,
  });
  const kinds = calls.map((call) => call.kind);
  assert.deepEqual(kinds, ['voice.speech.cancel', 'voice.ptt.cancel']);
  assert.equal(localCancelled, true, 'local PTT shortcut state is reset');
  assert.equal(outcome.status, 'cancellation_requested');
});

test('Stop cancels the exact in-flight conversation operation when one is pending', async () => {
  const { calls, backendRequest } = recorder({
    'voice.conversation.cancel': {
      status: 'ready',
      cancellation: { outcome: 'CANCELLATION_REQUESTED', scope: 'conversation' },
    },
  });
  const outcome = await performVoiceStop(backendRequest, {
    localPttCancel: () => undefined,
    pendingConversationOperationId: 'op-123',
  });
  const conversationCall = calls.find((call) => call.kind === 'voice.conversation.cancel');
  assert.ok(conversationCall);
  assert.deepEqual(conversationCall.payload, { operationId: 'op-123' });
  assert.equal(
    (outcome.conversation as { cancellation?: { outcome?: string } }).cancellation?.outcome,
    'CANCELLATION_REQUESTED',
  );
});

test('Stop does not send a conversation cancel without a pending operation', async () => {
  const { calls, backendRequest } = recorder();
  const outcome = await performVoiceStop(backendRequest, {
    localPttCancel: () => undefined,
    pendingConversationOperationId: null,
  });
  assert.equal(calls.some((call) => call.kind === 'voice.conversation.cancel'), false);
  assert.equal((outcome.conversation as { status?: string }).status, 'not_pending');
});

test('Stop never touches task-cancellation authority', async () => {
  const { calls, backendRequest } = recorder();
  await performVoiceStop(backendRequest, {
    localPttCancel: () => undefined,
    pendingConversationOperationId: 'op-9',
  });
  assert.equal(
    calls.some((call) => call.kind.startsWith('voice.task.')),
    false,
    'task cancellation remains a separate authority',
  );
});

test('Stop reports the backend cancellation states unchanged', async () => {
  const { backendRequest } = recorder({
    'voice.speech.cancel': {
      status: 'ready',
      cancellation: { outcome: 'CANCELLATION_ACKNOWLEDGED', scope: 'SPEECH' },
    },
    'voice.ptt.cancel': {
      status: 'ready',
      cancellation: { outcome: 'CANCELLATION_REQUESTED', scope: 'LISTENING' },
    },
  });
  const outcome = await performVoiceStop(backendRequest, {
    localPttCancel: () => undefined,
    pendingConversationOperationId: null,
  });
  assert.equal(
    (outcome.speech as { cancellation?: { outcome?: string } }).cancellation?.outcome,
    'CANCELLATION_ACKNOWLEDGED',
  );
  assert.equal(
    (outcome.listening as { cancellation?: { outcome?: string } }).cancellation?.outcome,
    'CANCELLATION_REQUESTED',
  );
});

test('a failing backend request is reported as unverified, never as success', async () => {
  const backendRequest = async (): Promise<unknown> => {
    throw new Error('channel down');
  };
  const outcome = await performVoiceStop(backendRequest, {
    localPttCancel: () => undefined,
    pendingConversationOperationId: 'op-1',
  });
  assert.equal((outcome.speech as { outcome?: string }).outcome, 'UNVERIFIED_OUTCOME');
  assert.equal((outcome.listening as { outcome?: string }).outcome, 'UNVERIFIED_OUTCOME');
});
