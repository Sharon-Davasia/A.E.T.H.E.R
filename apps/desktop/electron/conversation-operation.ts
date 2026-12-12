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
 *    (the safety deadline first cancels the exact admitted operation and
 *    only releases ownership once its settlement is accounted for);
 *  - Stop cancels the EXACT in-flight operation - including a Stop that
 *    races the submission acknowledgement (the cancellation is preserved
 *    across the acknowledgement and the operation is cancelled through the
 *    authenticated backend as soon as its identity is known) - and a
 *    completion that races a cancellation is REJECTED (the cancelled state
 *    stands);
 *  - a second submission while an operation is in flight is refused
 *    (duplicate-submission prevention);
 *  - ownership is revalidated after EVERY asynchronous boundary: a
 *    superseded collector can never emit a stale view (``finish()`` gates
 *    on exact ownership) and its return value is explicitly flagged so the
 *    surrounding IPC handler never publishes it;
 *  - presentation is the canonical answer string - the raw protocol
 *    envelope never leaves this seam.  Failure presentation carries ONLY
 *    the approved bounded failure-code vocabulary (or a code-shaped
 *    internal reason) - arbitrary untrusted failure strings are rejected.
 *
 * Pure module (no Electron dependency) so the lifecycle is testable.
 */

import {
  isPendingSpeechStage,
  parseSpeechProgressView,
  unobservedSpeechView,
  VOICE_FAILURE_CODES,
  type SpeechProgressView,
} from '../shared/voice';

export type ConversationState = 'loading' | 'generating' | 'completed' | 'failed' | 'cancelled';

/** The approved bounded runtime failure-code vocabulary (B05, mirrored
 *  from backend/aether/model_gateway/base.py RUNTIME_FAILURE_CODES). */
export const RUNTIME_FAILURE_CODES: ReadonlySet<string> = new Set([
  'runtime_integrity_failed',
  'runtime_version_mismatch',
  'runtime_port_conflict',
  'runtime_containment_failed',
  'runtime_startup_timeout',
  'runtime_premature_exit',
  'runtime_inference_timeout',
  'runtime_malformed_response',
  'runtime_unavailable',
]);

const CODE_SHAPED = /^[a-z][a-z0-9_]{0,63}$/;

/** Failure strings for presentation: approved vocabulary (model-runtime
 *  AND voice codes), code-shaped internal reasons, or the fallback - never
 *  arbitrary untrusted text.  P5-N21 (P0-3): voice failures keep their
 *  actionable distinctions (device unavailable/lost, no utterance, malformed
 *  audio, recognition timeout/unavailable, cancellation, internal failure)
 *  instead of collapsing to the fallback. */
function boundedFailure(value: unknown, fallback: string): string {
  if (
    typeof value === 'string' &&
    (RUNTIME_FAILURE_CODES.has(value) ||
      VOICE_FAILURE_CODES.has(value) ||
      (CODE_SHAPED.test(value) && value.length <= 64))
  ) {
    return value;
  }
  return fallback;
}

function codeShapedOr(value: unknown, fallback: string): string {
  if (typeof value === 'string' && CODE_SHAPED.test(value) && value.length <= 64) {
    return value;
  }
  return fallback;
}

export interface ConversationView {
  state: ConversationState;
  operationId: string | null;
  /** User text (typed or recognized) that started the operation. */
  text: string | null;
  /** Canonical answer string - presentation never sees protocol JSON. */
  response: string | null;
  /** Speech stage state (for the recognition path). */
  speech: string | null;
  /** P5-N04: bounded sanitized speech failure label (vocabulary only). */
  speechFailure?: string | null;
  /** P5-N04: bounded sanitized speech detail (<=64 chars, ours only). */
  speechDetail?: string | null;
  /** WP4 (P5-N10): bounded visual acknowledgment text for the pending
   *  operation (<=200 chars, ours only) - shown immediately while the
   *  answer generates; bound to the exact operation. */
  ackText?: string | null;
  /** Bounded sanitized failure reason (approved vocabulary/code only). */
  failure: string | null;
}

/** Internal submit body before the wrapper attaches the identity meta. */
type ConversationSubmitBody =
  | {
      submitted: true;
      text: string;
      view: ConversationView;
      superseded: boolean;
      /** P5-N27: THIS submission's immutable local admission sequence,
       *  carried through its own outcome and every async boundary. */
      admissionSequence: number;
    }
  | { submitted: false; reply: { status: 'unavailable'; reason: string } };

export type ConversationSubmitOutcome =
  | {
      submitted: true;
      text: string;
      view: ConversationView;
      /** True when this collector was superseded: its view is an internal
       *  marker and MUST NOT be published by the surrounding IPC handler. */
      superseded: boolean;
      /** P5-N26: the SAME authoritative presentation identity every live
       *  emission carries - the submission IPC response never omits it. */
      meta: ConversationEmissionMeta;
    }
  | { submitted: false; reply: { status: 'unavailable'; reason: string } };

/**
 * P5-N25 (P0/P1): authoritative presentation identity carried by every
 * state emission: the operation's provenance, its admission privacy
 * generation (microphone-derived only) and - for the ADMISSION emission of
 * a newly owned operation - a monotonic admission sequence.  Presentation
 * binds to these, never to a bare operation id.
 */
export interface ConversationEmissionMeta {
  provenance: 'typed' | 'voice-microphone';
  privacyGeneration: number | null;
  admission: boolean;
  admissionSequence: number | null;
}

export interface ConversationOperationOptions {
  backendRequest: (kind: string, payload: Record<string, unknown>) => Promise<unknown>;
  onState: (view: ConversationView, meta: ConversationEmissionMeta) => void;
  /** Poll cadence per attempt. Default 250 ms. */
  pollIntervalMs?: number;
  /** P5-N04: bounded observation window for the speech outcome after the
   *  TEXT result completed (text completion is independent of speech). */
  speechGraceMs?: number;
  /** Safety deadline per operation. Default 300 s (exceeds the
   *  supervisor's 90 s startup allowance plus real generation).  At the
   *  deadline the exact operation is cancelled first; ownership is
   *  released only once the cancellation is accounted for. */
  safetyCapMs?: number;
  sleep?: (ms: number) => Promise<void>;
  now?: () => number;
}

const DEFAULT_POLL_MS = 250;
const DEFAULT_CAP_MS = 300_000;
const DEFAULT_SPEECH_GRACE_MS = 60_000;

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
  /** P5-N24 (P0): the immutable admission authority of THIS operation. */
  authority: OperationAuthority;
}

/**
 * P5-N22 (P0-3): provenance + privacy-generation authority for the
 * recoverable recognition snapshot.  Microphone-derived results are bound
 * to the privacy authority generation that admitted them and are dropped
 * at invalidation (revoke, disable, shutdown); typed interaction is never
 * affected.
 */
export interface ConversationSnapshotAuthority {
  view: ConversationView | null;
  operationId: string | null;
  privacyGeneration: number;
  microphoneDerived: boolean;
  /** P5-N26: admission ordering metadata of the stored operation. */
  admissionSequence: number | null;
}

/**
 * P5-N23 (P0-1): immutable per-operation microphone authority binding,
 * created at admission BEFORE any asynchronous boundary and threaded
 * explicitly through every emission of that operation.  A microphone-
 * derived operation admitted while the privacy authority is dead binds
 * ``admittedGeneration = -1`` and can NEVER become recoverable.
 */
export interface OperationAuthority {
  readonly operationId: string | null;
  readonly microphoneDerived: boolean;
  readonly admittedGeneration: number;
}

export class ConversationOperationOwner {
  private active: ActiveOperation | null = null;
  private generationCounter = 0;
  private readonly pollIntervalMs: number;
  private readonly safetyCapMs: number;
  private readonly speechGraceMs: number;
  private lastTerminal: ConversationView | null = null;
  private lastView: ConversationView | null = null;
  private lastEmissionSequence: number | null = null;
  // P5-N22 (P0-3) + P5-N23 (P0-1): privacy authority generation,
  // microphone authority liveness, and the PER-OPERATION authority of the
  // recoverable snapshot (never a collector-wide flag).
  private privacyAuthorityGeneration = 0;
  private microphoneAuthorityLive = true;
  private lastViewAuthority: OperationAuthority = {
    operationId: null,
    microphoneDerived: false,
    admittedGeneration: 0,
  };
  // P5-N24 (P0): settlement bookkeeping - which generation settled last and
  // which generation was released WITHOUT settlement (privacy invalidation).
  private lastTerminalGeneration: number | null = null;
  private abandonedGeneration: number | null = null;

  /** Current privacy authority generation (bumped at every invalidation). */
  get privacyGeneration(): number {
    return this.privacyAuthorityGeneration;
  }

  /**
   * Invalidate microphone-derived snapshot recovery (revoke, disable,
   * shutdown): the generation advances and any microphone-derived view is
   * dropped immediately.  A late event can never restore it, and a later
   * reauthorization can never recover a previous generation's result.
   */
  markPrivacyInvalidated(): void {
    this.privacyAuthorityGeneration += 1;
    // P5-N23 (P0-1): microphone authority dies at invalidation - every
    // in-flight microphone-derived collector becomes invalid at its NEXT
    // boundary (see isAuthorityValid/collectLoop) and its views are
    // dropped by emit(); recoverable microphone views are cleared NOW.
    this.microphoneAuthorityLive = false;
    if (this.lastViewAuthority.microphoneDerived) {
      this.lastView = null;
      this.lastViewAuthority = {
        operationId: null,
        microphoneDerived: false,
        admittedGeneration: this.privacyAuthorityGeneration,
      };
    }
    // P5-N24 (P0): reconcile and release the EXACT invalidated operation
    // ownership SYNCHRONOUSLY - no abandoned active-operation slot, typed
    // interaction recovers immediately.  No settlement is manufactured.
    this.releaseInvalidatedSlot();
  }

  /**
   * Fresh reauthorization opens a NEW authority generation; results from
   * earlier generations stay unrecoverable.
   */
  markPrivacyReauthorized(): void {
    this.privacyAuthorityGeneration += 1;
    this.microphoneAuthorityLive = true;
    // P5-N24 (P0): a NEW authority generation also invalidates any
    // microphone operation admitted under an earlier generation - its
    // ownership is reconciled and released here, never abandoned.
    this.releaseInvalidatedSlot();
  }

  /**
   * Snapshot with provenance + privacy-generation binding (P0-3).  The
   * plain ``snapshot()`` view accessor is unchanged for ordinary callers.
   */
  snapshotWithAuthority(): ConversationSnapshotAuthority {
    // P5-N23 (P0-1): the reported generation is the one under which the
    // STORED operation was admitted - never the current counter.
    return {
      view: this.lastView,
      operationId: this.lastViewAuthority.operationId,
      privacyGeneration:
        this.lastView !== null
          ? this.lastViewAuthority.admittedGeneration
          : this.privacyAuthorityGeneration,
      microphoneDerived: this.lastView !== null && this.lastViewAuthority.microphoneDerived,
      admissionSequence: this.lastEmissionSequence,
    };
  }

  /**
   * P5-N24 (P0): release an invalidated microphone operation's ownership.
   *
   * Only the EXACT affected slot is released: with ``exactGeneration`` the
   * slot is released only while it still belongs to that collector (a newer
   * operation's ownership is never overwritten); typed operations are never
   * microphone-invalidated and keep their ownership.  The released
   * operation is recorded as abandoned-without-settlement so cancellation
   * accounting stays honest - NO terminal view, broadcast or cancellation
   * acknowledgement is ever manufactured for it.
   */
  private releaseInvalidatedSlot(exactGeneration: number | null = null): void {
    const active = this.active;
    if (active === null) return;
    if (exactGeneration !== null && active.generation !== exactGeneration) return;
    if (!active.authority.microphoneDerived) return;
    this.abandonedGeneration = active.generation;
    this.active = null;
  }

  /** P5-N23 (P0-1): immutable admission-time authority for one operation. */
  private admitAuthority(
    operationId: string | null,
    microphoneDerived: boolean,
  ): OperationAuthority {
    return {
      operationId,
      microphoneDerived,
      admittedGeneration: microphoneDerived
        ? this.microphoneAuthorityLive
          ? this.privacyAuthorityGeneration
          : -1
        : this.privacyAuthorityGeneration,
    };
  }

  /** P5-N23 (P0-1): per-operation validity across every async boundary. */
  private isAuthorityValid(authority: OperationAuthority | null | undefined): boolean {
    if (authority === null || authority === undefined) return false;
    if (!authority.microphoneDerived) return true;
    return (
      authority.admittedGeneration >= 0 &&
      this.microphoneAuthorityLive &&
      authority.admittedGeneration === this.privacyAuthorityGeneration
    );
  }
  private settlementWaiters: Array<(view: ConversationView | null) => void> = [];
  private readonly sleep: (ms: number) => Promise<void>;
  private readonly now: () => number;

  constructor(private readonly options: ConversationOperationOptions) {
    this.pollIntervalMs = options.pollIntervalMs ?? DEFAULT_POLL_MS;
    this.safetyCapMs = options.safetyCapMs ?? DEFAULT_CAP_MS;
    this.speechGraceMs = options.speechGraceMs ?? DEFAULT_SPEECH_GRACE_MS;
    this.sleep = options.sleep ?? ((ms) => new Promise((resolve) => setTimeout(resolve, ms)));
    this.now = options.now ?? (() => Date.now());
  }

  current(): ActiveOperation | null {
    return this.active;
  }

  /**
   * P5-N21 (P1): the current authorized operation view (bounded strings,
   * one entry) for recovery when a Summon surface opens after a result was
   * broadcast.  Null when no operation has been observed.
   */
  snapshot(): ConversationView | null {
    return this.lastView;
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
    // P5-N26: the submission IPC response carries the SAME authoritative
    // presentation identity as every live emission - a secondary response
    // never omits the metadata the surfaces bind to.
    const outcome = await this.runSubmit(raw);
    if (outcome.submitted) {
      return {
        ...outcome,
        meta: {
          provenance: 'typed',
          privacyGeneration: null,
          admission: false,
          // P5-N27: the identity comes from THIS submission's immutable
          // outcome - never a shared mutable field a newer submission
          // overwrote while this one's response was in flight.
          admissionSequence: outcome.admissionSequence,
        },
      };
    }
    return outcome;
  }

  private async runSubmit(raw: unknown): Promise<ConversationSubmitBody> {
    const text = typeof raw === 'string' ? raw.slice(0, 2000) : '';
    if (!text.trim()) {
      return { submitted: false, reply: { status: 'unavailable', reason: 'empty_request' } };
    }
    if (this.active !== null) {
      return { submitted: false, reply: { status: 'unavailable', reason: 'duplicate_submission' } };
    }
    const generation = (this.generationCounter += 1);
    // P5-N23 (P0-1): immutable authority bound to THIS typed operation at
    // admission, before any await.  Typed operations are never microphone-
    // derived and stay functional across microphone invalidation.
    const authority = this.admitAuthority(null, false);
    this.active = { operationId: null, generation, cancelling: false, authority };
    this.emit(
      { state: 'loading', operationId: null, text, response: null, speech: null, failure: null },
      authority,
      generation,
      true,
    );

    let envelope: Record<string, unknown> | null;
    try {
      envelope = (await this.options.backendRequest('voice.request.submit', {
        text,
        source: 'summon',
      })) as Record<string, unknown> | null;
    } catch {
      const view: ConversationView = {
        state: 'failed', operationId: null, text, response: null, speech: null,
        failure: 'submit_failed',
      };
      if (!this.finish(generation, view, authority)) {
        return { submitted: true, admissionSequence: generation, text, view: this.supersededView(null, text, null), superseded: true };
      }
      return { submitted: true, admissionSequence: generation, text, view, superseded: false };
    }

    // Revalidate exact ownership after the asynchronous boundary (P0-3):
    // a superseded submit must never continue processing its acknowledgement.
    if (this.active === null || this.active.generation !== generation) {
      return { submitted: true, admissionSequence: generation, text, view: this.supersededView(null, text, null), superseded: true };
    }
    // Cancellation is preserved across the acknowledgement (P0-2): a Stop
    // requested while the submission acknowledgement was in flight keeps
    // its force once the exact operation identity becomes available.
    const cancelling = this.active.cancelling;

    const rawAck = (envelope as { ack?: unknown } | null)?.ack;
    const ackText =
      typeof rawAck === 'string' && rawAck.length > 0 ? rawAck.slice(0, 200) : null;
    const pending = envelope as { responsePending?: boolean; operationId?: string } | null;
    const operationId =
      pending && pending.responsePending === true && typeof pending.operationId === 'string'
        ? pending.operationId
        : null;

    if (operationId === null) {
      if (cancelling) {
        // Stop already requested: the late deterministic answer is not presented.
        const view: ConversationView = {
          state: 'cancelled', operationId: null, text, response: null, speech: null, failure: null,
        };
        this.finish(generation, view, authority);
        return { submitted: true, admissionSequence: generation, text, view, superseded: false };
      }
      // Deterministic response: its canonical text is the answer; a
      // text-free error envelope is a terminal failure with a bounded
      // failure code only.
      const canonical = canonicalText(envelope);
      const status = typeof envelope?.status === 'string' ? envelope.status : 'ready';
      if (canonical !== null) {
        const view: ConversationView = {
          state: 'completed', operationId: null, text, response: canonical, speech: null, failure: null,
        };
        this.finish(generation, view, authority);
        return { submitted: true, admissionSequence: generation, text, view, superseded: false };
      }
      const failure = boundedFailure(
        envelope?.failureCode,
        codeShapedOr(
          envelope?.reason,
          status === 'unavailable' || status === 'error' ? status : 'empty_response',
        ),
      );
      const view: ConversationView = {
        state: 'failed', operationId: null, text, response: null, speech: null, failure,
      };
      this.finish(generation, view, authority);
      return { submitted: true, admissionSequence: generation, text, view, superseded: false };
    }

    this.active = { operationId, generation, cancelling, authority };
    if (cancelling) {
      // P0-2: once the exact operation identity is available, cancel THAT
      // operation through the authenticated backend.  Its late result must
      // never be presented - collect() rejects it via the cancellation.
      try {
        await this.options.backendRequest('voice.conversation.cancel', { operationId });
      } catch {
        /* the rejection below still prevents any late presentation */
      }
      if (this.active === null || this.active.generation !== generation) {
        return { submitted: true, admissionSequence: generation, text, view: this.supersededView(operationId, text, null), superseded: true };
      }
    } else {
      this.emit(
        {
          state: 'generating', operationId, text, response: null, speech: null,
          failure: null, ackText,
        },
        authority,
        generation,
      );
    }
    const view = await this.collect(operationId, generation, text, null, authority);
    return { submitted: true, admissionSequence: generation, text, view, superseded: view.failure === 'superseded' };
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
    // P5-N23 (P0-1): immutable microphone authority bound to THIS
    // operation at admission, before ANY async boundary - including the
    // initial generating emission below.
    const authority = this.admitAuthority(operationId, true);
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
    if (this.active !== null && this.active !== previous) {
      // Another submit/adoption took ownership across the cancel boundary:
      // this adoption is superseded and must not present anything.
      return this.supersededView(operationId, meta.text ?? null, meta.speech ?? null);
    }
    this.active = { operationId, generation, cancelling: false, authority };
    this.emit(
      {
        state: 'generating', operationId, text: meta.text ?? null,
        response: null, speech: meta.speech ?? null, failure: null,
      },
      authority,
      generation,
      true,
    );
    return this.collect(operationId, generation, meta.text ?? null, meta.speech ?? null, authority);
  }

  /**
   * Stop: arm the EXACT in-flight operation for cancellation and return its
   * identity so the caller can issue the exact-op backend cancellation.
   * A completion that races this cancellation is rejected - the cancelled
   * state stands.  Before the submission acknowledgement arrives the
   * operation identity is not yet known (null): the cancellation request is
   * preserved across the acknowledgement and the operation is cancelled
   * through the authenticated backend once its identity becomes available.
   */
  beginCancellation(): string | null {
    if (this.active === null) return null;
    this.active.cancelling = true;
    return this.active.operationId;
  }

  private supersededView(
    operationId: string | null,
    text: string | null,
    speech: string | null,
  ): ConversationView {
    return {
      state: 'failed', operationId, text, response: null, speech, failure: 'superseded',
    };
  }

  private owned(generation: number): boolean {
    return this.active !== null && this.active.generation === generation;
  }

  /**
   * Release ownership and emit the terminal view ONLY for the exact
   * operation this collector owns (P0-3): a superseded collector's stale
   * terminal view is never emitted.  Returns whether ownership was held.
   */
  private finish(generation: number, view: ConversationView, authority: OperationAuthority): boolean {
    if (!this.owned(generation)) {
      return false;
    }
    this.active = null;
    this.lastTerminal = view;
    this.lastTerminalGeneration = generation;
    const waiters = this.settlementWaiters;
    this.settlementWaiters = [];
    this.emit(view, authority, generation);
    for (const waiter of waiters) waiter(view);
    return true;
  }

  /**
   * P5-N04: await the authoritative cancellation/terminal settlement of the
   * operation owned at call time (bounded).  Returns the terminal view, the
   * last settled view when the operation already settled, or null when the
   * bound expires without a settlement - never a fabricated 'cancelled'.
   */
  async awaitSettlement(boundMs: number): Promise<ConversationView | null> {
    if (this.active === null) {
      // P5-N24 (P0): the most recent outcome is an abandoned (invalidated,
      // never settled) operation - honestly report NO settlement instead of
      // another operation's terminal view.
      if (
        this.abandonedGeneration !== null &&
        this.lastTerminalGeneration !== null &&
        this.abandonedGeneration > this.lastTerminalGeneration
      ) {
        return null;
      }
      return this.lastTerminal;
    }
    return new Promise((resolve) => {
      const timer = setTimeout(() => {
        this.settlementWaiters = this.settlementWaiters.filter((w) => w !== waiter);
        resolve(null);
      }, boundMs);
      const waiter = (view: ConversationView | null): void => {
        clearTimeout(timer);
        resolve(view);
      };
      this.settlementWaiters.push(waiter);
    });
  }

  private emit(
    view: ConversationView,
    authority: OperationAuthority,
    sequence: number | null = null,
    admission = false,
  ): void {
    // P5-N23 (P0-1): a microphone-derived view whose admission authority
    // is no longer valid is DROPPED entirely - no broadcast, no snapshot
    // record.  Typed views always pass.
    if (!this.isAuthorityValid(authority)) return;
    this.lastView = view;
    this.lastViewAuthority = { ...authority, operationId: view.operationId };
    // P5-N25 (P0/P1): the emission carries the authoritative presentation
    // identity - provenance, admission privacy generation and its monotonic
    // admission ordering sequence.  P5-N26: EVERY emission of an operation
    // carries that operation's sequence (not only its admission), so stale
    // asynchronous responses and superseded content are rejectable by
    // ordering, not merely by operation id.
    if (sequence !== null) this.lastEmissionSequence = sequence;
    const meta: ConversationEmissionMeta = {
      provenance: authority.microphoneDerived ? 'voice-microphone' : 'typed',
      privacyGeneration: authority.microphoneDerived ? authority.admittedGeneration : null,
      admission: admission && sequence !== null,
      admissionSequence: sequence,
    };
    try {
      this.options.onState(view, meta);
    } catch {
      /* presentation must never break ownership */
    }
  }

  /**
   * Owned collection loop: polls until the registry reaches a terminal
   * state, or the safety deadline is reached.  At the deadline the exact
   * operation is cancelled first and ownership is released only once that
   * cancellation is accounted for; if the cancellation cannot be verified
   * ownership is RETAINED (and the cancel retried) until the operation
   * settles - the bounded backend registry provides the settlement.
   * Transport hiccups retry; nothing is abandoned silently.
   */
  private completedView(
    operationId: string,
    text: string | null,
    response: string,
    speechView: SpeechProgressView | null,
    speechDetailOverride: string | null,
  ): ConversationView {
    return {
      state: 'completed',
      operationId,
      text,
      response,
      speech: speechView?.stage ?? null,
      speechFailure: speechView?.failure ?? null,
      speechDetail: speechDetailOverride ?? speechView?.detail ?? null,
      failure: null,
    };
  }

  private async collect(
    operationId: string,
    generation: number,
    text: string | null,
    speech: string | null,
    authority: OperationAuthority,
  ): Promise<ConversationView> {
    // P5-N23 (P0-1): the immutable admission authority travels with the
    // collector; there is no collector-wide mutable provenance flag.
    const view = await this.collectLoop(operationId, generation, text, speech, authority);
    if (!this.isAuthorityValid(authority)) {
      // P5-N24 (P0): an invalidated collector NEVER resolves with a
      // presentable result (no resurrection) and releases its exact
      // ownership if the slot is still its own.
      this.releaseInvalidatedSlot(generation);
      return this.supersededView(operationId, text, speech);
    }
    return view;
  }

  private async collectLoop(
    operationId: string,
    generation: number,
    text: string | null,
    speech: string | null,
    authority: OperationAuthority,
  ): Promise<ConversationView> {
    const started = this.now();
    let deadline = false;
    // P5-N04: the TEXT result is collected to completion exactly as before
    // (P0-3 deadline semantics preserved); once the text completed, its
    // answer STAYS visible while the operation-bound speech outcome is
    // observed within a bounded grace - text completion is independent of
    // speech completion and speech failure never retracts the answer.
    let completedResponse: string | null = null;
    let speechView: SpeechProgressView | null = null;
    let speechWaitStarted: number | null = null;
    // P5-N04 (focused review): CHANGED intermediate speech states are
    // emitted while the completed canonical text stays visible.  begin()/
    // submit() emit with a null speech view, so the emitted key starts
    // 'none' and every actual speech-view change produces one emission.
    const speechKey = (view: SpeechProgressView | null): string =>
      view === null ? 'none' : `${view.stage}|${view.outcome}|${view.failure ?? ''}|${view.detail ?? ''}`;
    let emittedSpeechKey = 'none';
    for (;;) {
      if (!this.isAuthorityValid(authority)) {
        // P5-N24 (P0): the microphone admission authority died across an
        // async boundary (revoke/disable/shutdown/regrant): reconcile and
        // release THIS collector's exact ownership before returning - a
        // newer operation's slot is never overwritten - and never present
        // or emit another view.
        this.releaseInvalidatedSlot(generation);
        return this.supersededView(operationId, text, speech);
      }
      if (!this.owned(generation)) {
        // Superseded across an async boundary: a stale result is never
        // presented and a stale view is never emitted.
        return this.supersededView(operationId, text, speech);
      }
      if (completedResponse !== null) {
        if (speechWaitStarted !== null && this.now() - speechWaitStarted >= this.speechGraceMs) {
          // Honest boundary: the speech outcome was NOT OBSERVED in time.
          // The completed text remains presented; the speech outcome is
          // rendered as the local terminal 'unobserved' - never a stale
          // pending stage and never an invented outcome.
          const view = this.completedView(
            operationId,
            text,
            completedResponse,
            unobservedSpeechView(),
            null,
          );
          this.finish(generation, view, authority);
          return view;
        }
      } else if (deadline) {
        // Safety deadline already reached: ownership stays with this
        // collector until the admitted operation is cancelled or its
        // settlement is honestly accounted for.
        let accounted = false;
        try {
          await this.options.backendRequest('voice.conversation.cancel', { operationId });
          accounted = true;
        } catch {
          accounted = false;
        }
        if (!this.owned(generation)) {
          return this.supersededView(operationId, text, speech);
        }
        if (accounted) {
          const view: ConversationView = {
            state: 'failed', operationId, text, response: null, speech, failure: 'operation_timeout',
          };
          this.finish(generation, view, authority);
          return view;
        }
        // Cancellation could not be verified: retain ownership and let the
        // bounded registry settle the operation (terminal or unavailable).
      } else if (this.now() - started >= this.safetyCapMs) {
        deadline = true;
        continue;
      }
      await this.sleep(this.pollIntervalMs);
      if (!this.owned(generation)) {
        return this.supersededView(operationId, text, speech);
      }
      let polled: { state?: string; response?: string | null; speech?: string | null } | null = null;
      try {
        polled = (await this.options.backendRequest('voice.conversation.result', {
          operationId,
        })) as typeof polled;
      } catch {
        continue; // transport hiccup: keep owning the result
      }
      // Revalidate exact ownership after the asynchronous boundary (P0-3):
      // a held conversation.result response released after this collector
      // was superseded must never become an emitted completion.
      if (!this.owned(generation)) {
        return this.supersededView(operationId, text, speech);
      }
      const polledRecord: Record<string, unknown> = polled ?? {};
      const state = typeof polledRecord.state === 'string' ? polledRecord.state : 'unavailable';
      // P5-N04: the operation-bound speech view is parsed under the closed
      // vocabulary; an unknown shape keeps the last known view (never a
      // fabricated speech state).
      const parsedSpeech = parseSpeechProgressView(polledRecord.speech);
      if (parsedSpeech !== null) speechView = parsedSpeech;
      const speechChanged = speechKey(speechView) !== emittedSpeechKey;
      if (state === 'pending' || state === 'loading' || state === 'generating') {
        if (speechChanged && speechView !== null) {
          // Intermediate speech progress before text completion is EMITTED
          // (never swallowed): the honest in-flight view carries the
          // operation-bound speech stage.
          this.emit(
            {
              state: 'generating',
              operationId,
              text,
              response: null,
              speech: speechView.stage,
              speechFailure: speechView.failure,
              speechDetail: speechView.detail,
              failure: null,
            },
            authority,
            generation,
          );
          emittedSpeechKey = speechKey(speechView);
        }
        continue;
      }
      const cancellingNow = this.active !== null && this.active.cancelling;
      if (state === 'completed') {
        const canonical: string = canonicalText(polledRecord) ?? completedResponse ?? '';
        if (cancellingNow && completedResponse === null) {
          // P0-2 preserved exactly: a TEXT completion racing Stop is
          // REJECTED - the cancelled state stands.
          const view: ConversationView = {
            state: 'cancelled', operationId, text, response: null, speech, failure: null,
          };
          this.finish(generation, view, authority);
          return view;
        }
        if (isPendingSpeechStage(speechView?.stage ?? null)) {
          // P5-N04: text completion is INDEPENDENT from speech completion.
          // The answer is presented immediately and stays visible while the
          // speech outcome settles (bounded grace) - a later speech failure
          // never retracts the text.
          if (completedResponse === null) {
            completedResponse = canonical;
            speechWaitStarted = this.now();
            if (cancellingNow) {
              // Stop accepted before the text completed: the speech was
              // cancelled - reported honestly, the text stays visible.
              speechView = {
                stage: 'discarded', outcome: 'cancelled', failure: null,
                detail: 'cancelled by stop',
              };
              const view = this.completedView(operationId, text, canonical, speechView, null);
              this.finish(generation, view, authority);
              return view;
            }
            this.emit(this.completedView(operationId, text, canonical, speechView, null), authority, generation);
            emittedSpeechKey = speechKey(speechView);
          } else if (speechChanged) {
            // P5-N04 (focused review): every CHANGED intermediate speech
            // state (synthesizing -> playing -> ...) is emitted while the
            // completed canonical text stays visible.
            this.emit(
              this.completedView(operationId, text, completedResponse, speechView, null),
              authority,
              generation,
            );
            emittedSpeechKey = speechKey(speechView);
          }
          continue;
        }
        const view = this.completedView(operationId, text, canonical, speechView, null);
        this.finish(generation, view, authority);
        return view;
      }
      if (cancellingNow) {
        // Cancellation race: any other terminal that arrives after Stop is
        // REJECTED - the cancelled state stands (P0-2 preserved).
        const view: ConversationView = {
          state: 'cancelled', operationId, text, response: null, speech, failure: null,
        };
        this.finish(generation, view, authority);
        return view;
      }
      if (state === 'cancelled') {
        const view: ConversationView = {
          state: 'cancelled', operationId, text, response: null, speech, failure: null,
        };
        this.finish(generation, view, authority);
        return view;
      }
      // Terminal failure: preserve the approved bounded failure-code
      // vocabulary (P1-1) and reject arbitrary untrusted failure strings.
      const view: ConversationView = {
        state: 'failed', operationId, text, response: null, speech,
        failure: boundedFailure(
          polledRecord.failureCode,
          state === 'failed' ? 'operation_failed' : 'operation_unavailable',
        ),
      };
      this.finish(generation, view, authority);
      return view;
    }
  }
}
