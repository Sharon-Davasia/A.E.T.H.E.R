/**
 * Owned bounded asynchronous conversation-operation lifecycle (P5-B04).
 *
 * The previous desktop behavior polled the backend operation registry in a
 * fixed 40 x 250 ms window and returned the raw pending ack when the model
 * answer did not fit - a silent abandonment that produced the
 * `{"responsePending": true}` artifact the owner observed (the supervisor
 * legitimately allows 90 s of model startup before generation even starts).
 * A second copy of the same loop lived in the push-to-talk release path.
 *
 * This module OWNS result collection instead of abandoning it:
 *
 *  - explicit states: loading -> generating -> completed | failed | cancelled;
 *  - the EXACT operation identity is carried by every view;
 *  - the canonical answer string is collected however long generation takes
 *    (bounded by a safety cap that ends in `failed`, never in silence);
 *  - Stop cancels the EXACT in-flight operation and a completion that races
 *    the cancellation is REJECTED (the cancelled state stands);
 *  - a second submission while an operation is in flight is refused
 *    (duplicate-submission prevention);
 *  - a superseded collector can never present a stale completion;
 *  - presentation is the canonical answer string - the raw protocol
 *    envelope never leaves this seam.
 *
 * Pure module (no Electron dependency) so the lifecycle is testable.
 */

export type ConversationState = 'loading' | 'generating' | 'completed' | 'failed' | 'cancelled';

export interface ConversationView {
  state: ConversationState;
  operationId: string | null;
  /** User text (typed or recognized) that started the operation. */
  text: string | null;
  /** Canonical answer string - presentation never sees protocol JSON. */
  response: string | null;
  /** Speech stage state (for the recognition path). */
  speech: string | null;
  /** Bounded sanitized failure reason (never raw stderr/bootstrap output). */
  failure: string | null;
}

export type ConversationSubmitOutcome =
  | { submitted: true; text: string; view: ConversationView }
  | { submitted: false; reply: { status: 'unavailable'; reason: string } };

export interface ConversationOperationOptions {
  backendRequest: (kind: string, payload: Record<string, unknown>) => Promise<unknown>;
  onState: (view: ConversationView) => void;
  /** Poll cadence per attempt. Default 250 ms. */
  pollIntervalMs?: number;
  /** Absolute safety bound per operation. Default 300 s (exceeds the
   *  supervisor's 90 s startup allowance plus real generation). */
  safetyCapMs?: number;
  sleep?: (ms: number) => Promise<void>;
  now?: () => number;
}

const DEFAULT_POLL_MS = 250;
const DEFAULT_CAP_MS = 300_000;

function canonicalText(envelope: Record<string, unknown> | null | undefined): string | null {
  if (!envelope || typeof envelope !== 'object') return null;
  for (const key of ['response', 'prompt', 'text']) {
    const value = (envelope as Record<string, unknown>)[key];
    if (typeof value === 'string' && value.length > 0) return value;
  }
  return null;
}

interface ActiveOperation {
  operationId: string | null;
  generation: number;
  cancelling: boolean;
}

export class ConversationOperationOwner {
  private active: ActiveOperation | null = null;
  private generationCounter = 0;
  private readonly pollIntervalMs: number;
  private readonly safetyCapMs: number;
  private readonly sleep: (ms: number) => Promise<void>;
  private readonly now: () => number;

  constructor(private readonly options: ConversationOperationOptions) {
    this.pollIntervalMs = options.pollIntervalMs ?? DEFAULT_POLL_MS;
    this.safetyCapMs = options.safetyCapMs ?? DEFAULT_CAP_MS;
    this.sleep = options.sleep ?? ((ms) => new Promise((resolve) => setTimeout(resolve, ms)));
    this.now = options.now ?? (() => Date.now());
  }

  current(): ActiveOperation | null {
    return this.active;
  }

  /** Duplicate-submission prevention: exactly one owned operation at a time. */
  isBusy(): boolean {
    return this.active !== null;
  }

  /**
   * Submit typed/summon text on the authenticated request path and OWN the
   * result until a terminal state.  The promise resolves at that terminal
   * state - completion, failure or cancellation - never at a silent ack.
   */
  async submit(raw: unknown): Promise<ConversationSubmitOutcome> {
    const text = typeof raw === 'string' ? raw.slice(0, 2000) : '';
    if (!text.trim()) {
      return { submitted: false, reply: { status: 'unavailable', reason: 'empty_request' } };
    }
    if (this.active !== null) {
      return { submitted: false, reply: { status: 'unavailable', reason: 'duplicate_submission' } };
    }
    const generation = (this.generationCounter += 1);
    this.active = { operationId: null, generation, cancelling: false };
    this.emit({ state: 'loading', operationId: null, text, response: null, speech: null, failure: null });

    let envelope: Record<string, unknown> | null;
    try {
      envelope = (await this.options.backendRequest('voice.request.submit', {
        text,
        source: 'summon',
      })) as Record<string, unknown> | null;
    } catch {
      this.finish(generation, {
        state: 'failed', operationId: null, text, response: null, speech: null,
        failure: 'submit_failed',
      });
      return {
        submitted: true,
        text,
        view: this.lastView({ state: 'failed', operationId: null, text, response: null, speech: null, failure: 'submit_failed' }),
      };
    }

    const pending = envelope as { responsePending?: boolean; operationId?: string } | null;
    const operationId =
      pending && pending.responsePending === true && typeof pending.operationId === 'string'
        ? pending.operationId
        : null;

    if (operationId === null) {
      // Deterministic response: its canonical text is the answer; a
      // text-free error envelope is a terminal failure.
      const canonical = canonicalText(envelope);
      const status = typeof envelope?.status === 'string' ? envelope.status : 'ready';
      if (canonical !== null) {
        const view: ConversationView = {
          state: 'completed', operationId: null, text, response: canonical, speech: null, failure: null,
        };
        this.finish(generation, view);
        return { submitted: true, text, view };
      }
      const failure = status === 'unavailable' || status === 'error'
        ? (typeof envelope?.reason === 'string' ? (envelope.reason as string).slice(0, 256) : status)
        : 'empty_response';
      const view: ConversationView = {
        state: 'failed', operationId: null, text, response: null, speech: null, failure,
      };
      this.finish(generation, view);
      return { submitted: true, text, view };
    }

    this.active = { operationId, generation, cancelling: false };
    this.emit({
      state: 'generating', operationId, text, response: null, speech: null, failure: null,
    });
    const view = await this.collect(operationId, generation, text, null);
    return { submitted: true, text, view };
  }

  /**
   * Adopt an operation started elsewhere (push-to-talk release).  A
   * previously owned operation is superseded BY EXPLICIT CANCELLATION of
   * the exact old operation - never by silently dropping its collector.
   */
  async adoptForRecognition(
    operationId: string,
    meta: { text?: string | null; speech?: string | null } = {},
  ): Promise<ConversationView> {
    const previous = this.active;
    const generation = (this.generationCounter += 1);
    if (previous !== null && previous.operationId !== null) {
      previous.generation = -previous.generation; // stale: its results are rejected
      try {
        await this.options.backendRequest('voice.conversation.cancel', {
          operationId: previous.operationId,
        });
      } catch {
        /* the exact-op cancellation is best-effort; ownership still moves on */
      }
    }
    this.active = { operationId, generation, cancelling: false };
    this.emit({
      state: 'generating', operationId, text: meta.text ?? null,
      response: null, speech: meta.speech ?? null, failure: null,
    });
    return this.collect(operationId, generation, meta.text ?? null, meta.speech ?? null);
  }

  /**
   * Stop: arm the EXACT in-flight operation for cancellation and return its
   * identity so the caller can issue the exact-op backend cancellation.
   * A completion that races this cancellation is rejected - the cancelled
   * state stands.
   */
  beginCancellation(): string | null {
    if (this.active === null) return null;
    this.active.cancelling = true;
    return this.active.operationId;
  }

  private lastView(view: ConversationView): ConversationView {
    return view;
  }

  private finish(generation: number, view: ConversationView): void {
    if (this.active !== null && this.active.generation === generation) {
      this.active = null;
    }
    this.emit(view);
  }

  private emit(view: ConversationView): void {
    try {
      this.options.onState(view);
    } catch {
      /* presentation must never break ownership */
    }
  }

  /**
   * Owned collection loop: polls until the registry reaches a terminal
   * state, the safety cap ends the operation as `failed`, or this collector
   * is superseded.  Transport hiccups retry; nothing is abandoned silently.
   */
  private async collect(
    operationId: string,
    generation: number,
    text: string | null,
    speech: string | null,
  ): Promise<ConversationView> {
    const started = this.now();
    for (;;) {
      if (this.active === null || this.active.generation !== generation) {
        // Superseded: a stale completion is never presented.
        return {
          state: 'failed', operationId, text, response: null, speech,
          failure: 'superseded',
        };
      }
      if (this.now() - started >= this.safetyCapMs) {
        const view: ConversationView = {
          state: 'failed', operationId, text, response: null, speech, failure: 'operation_timeout',
        };
        this.finish(generation, view);
        return view;
      }
      await this.sleep(this.pollIntervalMs);
      if (this.active === null || this.active.generation !== generation) {
        return {
          state: 'failed', operationId, text, response: null, speech, failure: 'superseded',
        };
      }
      let polled: { state?: string; response?: string | null; speech?: string | null } | null = null;
      try {
        polled = (await this.options.backendRequest('voice.conversation.result', {
          operationId,
        })) as typeof polled;
      } catch {
        continue; // transport hiccup: keep owning the result
      }
      const polledRecord: Record<string, unknown> = polled ?? {};
      const state = typeof polledRecord.state === 'string' ? polledRecord.state : 'unavailable';
      const polledSpeech = typeof polledRecord.speech === 'string' ? polledRecord.speech : null;
      if (state === 'pending' || state === 'loading' || state === 'generating') {
        continue;
      }
      if (this.active !== null && this.active.cancelling) {
        // Cancellation race: a completion (or any other terminal) that
        // arrives after Stop is REJECTED - the cancelled state stands.
        const view: ConversationView = {
          state: 'cancelled', operationId, text, response: null, speech, failure: null,
        };
        this.finish(generation, view);
        return view;
      }
      if (state === 'completed') {
        const view: ConversationView = {
          state: 'completed', operationId, text,
          response: canonicalText(polledRecord) ?? '',
          speech: polledSpeech ?? speech,
          failure: null,
        };
        this.finish(generation, view);
        return view;
      }
      if (state === 'cancelled') {
        const view: ConversationView = {
          state: 'cancelled', operationId, text, response: null, speech, failure: null,
        };
        this.finish(generation, view);
        return view;
      }
      const view: ConversationView = {
        state: 'failed', operationId, text, response: null, speech,
        failure: state === 'failed' ? 'operation_failed' : 'operation_unavailable',
      };
      this.finish(generation, view);
      return view;
    }
  }
}
