import React from 'react';
import { createRoot } from 'react-dom/client';
import './style.css';
import { ApprovalReviewSurface } from './ApprovalReviewSurface';
import { VoiceSettingsSurface } from './VoiceSettingsSurface';
import type { MicStateView, VoiceApplyResult, VoiceRuntimeHealthView, VoiceSettings } from '../shared/voice';
import {
  captureLineAfterTerminalRecognition,
  describePttEvent,
  describeVoiceEvent,
} from './ambient-presentation';
import { isRuntimeHealthResponse } from '../shared/voice';
import type { VoiceHealthStatus } from './VoiceSettingsSurface';
import { LiveWorkflowSurface, stepMessage, type WorkflowView } from './LiveWorkflowSurface';
import { Phase3Surface } from './Phase3Surface';
import type { Phase3AppSearch, Phase3Lifecycle, Phase3Outcome, Phase3Prepared, Phase3ProjectContext, Phase3ProjectContextArm, Phase3ProjectContextView, Phase3ProjectRegistration, Phase3Snapshot, Phase3State, Phase3Window } from '../shared/phase3';
import { ProjectContextAttemptGuard, evaluateLifecycleReading, lifecycleInvalidatesContext, projectContextView, visibleProjectContext } from '../shared/phase3';
import { describeLiveApprovalOutcome } from '../shared/live';
import type {
  LiveApprovalState,
  LiveReceiptState,
  PerFileExecutionReceipt,
  OpenOutcome,
  RegisteredProject,
  SearchOutcome,
  WorkflowStep,
} from '../shared/live';
import type { ExactPreview } from '../shared/review';
import {
  parseReviewAcknowledgement,
  parseReviewPreviewState,
  reviewRequestFor,
  type ReviewAcknowledgement,
  type ReviewOutcome,
  type ReviewPreviewState,
} from '../shared/review';

declare global {
  interface Window {
    aetherDesktop: {
      getBackendStatus: () => Promise<{ state: string; message: string; metadataOnly?: boolean }>;
      demoPing: () => Promise<string>;
      pairVSCodeExtension: () => Promise<{ status: 'ready' | 'cancelled' | 'unavailable'; reason?: string; expiresSeconds?: number }>;
      cancelVSCodePairing: () => Promise<{ status: 'cancelled' | 'unavailable' }>;
      authorizeVSCodeContext: () => Promise<{ status: 'authorized' | 'cancelled' | 'unavailable'; reason?: string; metadataOnly?: boolean }>;
      proposeCodingGoal: (goal: string) => Promise<{ status: 'ready'; taskId: string; explanation: string; modelId: string } | { status: 'cancelled' | 'unavailable'; reason?: string }>;
      cancelCodingProposal: () => Promise<{ status: 'cancellation_requested' | 'no_active_proposal' }>;
      getApprovalReview: () => Promise<ReviewPreviewState>;
      recordReviewOutcome: (request: ReturnType<typeof reviewRequestFor>) => Promise<ReviewAcknowledgement>;
      approveLiveAction: () => Promise<LiveApprovalState>;
      selectProject: () => Promise<{ status: 'ready'; project: RegisteredProject } | { status: 'unavailable'; reason: string }>;
      openProjectFile: (relativePath: string) => Promise<WorkflowStep<{ resourceId: string }>>;
      prepareEdit: (find: string, replace: string) => Promise<WorkflowStep<ExactPreview>>;
      prepareUndo: (receiptId: string) => Promise<WorkflowStep<ExactPreview>>;
      getEditReceipt: (receiptId: string) => Promise<LiveReceiptState>;
      searchProject: (query: string) => Promise<WorkflowStep<SearchOutcome>>;
      openProjectFolder: () => Promise<WorkflowStep<OpenOutcome>>;
      phase3GetState: () => Promise<Phase3State>;
      phase3GetLifecycle: () => Promise<Phase3Lifecycle>;
      phase3SetPrivacy: (privacy: { optedIn: boolean; mode: string; paused: boolean }) => Promise<Phase3State>;
      phase3SearchApps: (query: string) => Promise<unknown>;
      phase3ArmProjectContext: () => Promise<Phase3ProjectContextArm>;
      phase3CheckProjectContext: () => Promise<Phase3ProjectContext>;
      phase3CancelProjectContext: () => Promise<{ status: 'ready'; cancelled: boolean }>;
      phase3InspectWindow: (windowId: string) => Promise<Phase3Snapshot>;
      phase3ApproveInteraction: (request: string | { taskId: string; preview?: Phase3Prepared }) => Promise<Phase3Outcome>;
      phase3GetTask: (taskId: string) => Promise<{ status: string; taskState?: string; attempts?: unknown[] }>;
      phase3PauseTask: (taskId: string) => Promise<Phase3Outcome>;
      phase3ListWindows: () => Promise<Phase3Window[]>;
      phase3PrepareLaunch: (appId: string) => Promise<Phase3Prepared>;
      phase3PrepareActivation: (windowId: string) => Promise<Phase3Prepared>;
      phase3PrepareFixture: (windowId: string) => Promise<Phase3Prepared>;
      phase3ApproveOperation: (request: { taskId: string; effect: string; preview?: Phase3Prepared }) => Promise<Phase3Outcome>;
      phase3GetReceipt: (taskId: string) => Promise<unknown>;
      phase3CancelTask: (taskId: string) => Promise<Phase3Outcome>;
      phase3ResumeTask: (taskId: string) => Promise<Phase3Outcome>;
      phase3RegisterProject: () => Promise<Phase3ProjectRegistration>;
      voiceGetState: () => Promise<{ settings: VoiceSettings; mic: MicStateView }>;
      voiceGetHealth: () => Promise<unknown>;
      voiceApplySettings: (update: Partial<VoiceSettings>) => Promise<VoiceApplyResult>;
      voiceEnableMicrophone: () => Promise<MicStateView>;
      voiceDisableMicrophone: () => Promise<MicStateView>;
      voiceRevokeConsent: () => Promise<MicStateView>;
      voiceConfigurePushToTalk: (accelerator: string) => Promise<{ configured: boolean }>;
      voiceDisablePushToTalk: () => Promise<unknown>;
      voiceNotify: (request: Record<string, unknown>) => Promise<unknown>;
      voiceGetNotificationState: () => Promise<{ dnd: boolean; quiet: boolean; queued: number }>;
      voiceGetTaskPulse: () => Promise<unknown>;
      voiceSummonShow: () => Promise<unknown>;
      voiceSummonHide: () => Promise<unknown>;
      voiceSummonSubmit: (text: string) => Promise<unknown>;
      voiceCancel: () => Promise<unknown>;
      voiceAmbientOptions: () => Promise<unknown>;
      voiceOnEvent: (listener: (payload: unknown) => void) => () => void;
      getWorkflowState: () => Promise<{
        project: RegisteredProject | null;
        file: { resourceId: string } | null;
        contents: { text: string } | null;
        preview: ExactPreview | null;
        proposalOnly: boolean;
      }>;
    };
  }
}

function App(): React.JSX.Element {
  const [status, setStatus] = React.useState('Checking local backend…');
  const [metadataOnly, setMetadataOnly] = React.useState(false);
  const [syntheticRegistered, setSyntheticRegistered] = React.useState(false);
  const [result, setResult] = React.useState('');
  const [busy, setBusy] = React.useState(false);
  const [reviewState, setReviewState] = React.useState<ReviewPreviewState>({ status: 'loading' });
  const [reviewBusy, setReviewBusy] = React.useState(false);
  const [reviewAcknowledgement, setReviewAcknowledgement] = React.useState<ReviewAcknowledgement>();
  const [reviewError, setReviewError] = React.useState<string>();
  const [liveBusy, setLiveBusy] = React.useState(false);
  const [codingProposalBusy, setCodingProposalBusy] = React.useState(false);
  const [liveResult, setLiveResult] = React.useState<string>();
  const [codingPairingStatus, setCodingPairingStatus] = React.useState<string>();
  const [workflow, setWorkflow] = React.useState<WorkflowView>({
    projectAlias: null, fileName: null, fileText: null, preview: null, proposalOnly: false, message: null,
    searchMatches: null, openMessage: null,
  });
  const [receipt, setReceipt] = React.useState<LiveReceiptState | null>(null);
  const [codingReceipts, setCodingReceipts] = React.useState<PerFileExecutionReceipt[]>([]);
  const [phase3State, setPhase3State] = React.useState<Phase3State | null>(null);
  const [phase3Snapshot, setPhase3Snapshot] = React.useState<Phase3Snapshot | null>(null);
  const [phase3Outcome, setPhase3Outcome] = React.useState<Phase3Outcome | null>(null);
  const [phase3Busy, setPhase3Busy] = React.useState(false);
  const [phase3Search, setPhase3Search] = React.useState<Phase3AppSearch | null>(null);
  const [phase3SearchSerial, setPhase3SearchSerial] = React.useState(0);
  const [phase3ProjectContext, setPhase3ProjectContext] = React.useState<Phase3ProjectContextView | null>(null);
  const [phase3ContextArmed, setPhase3ContextArmed] = React.useState(false);
  const [phase3ContextInFlight, setPhase3ContextInFlight] = React.useState(false);
  const [voiceSettings, setVoiceSettings] = React.useState<VoiceSettings | null>(null);
  const [voiceMic, setVoiceMic] = React.useState<MicStateView | null>(null);
  // P5-N15 (P0-3): the ACTUAL dashboard consumes capture-interval events -
  // honest admission/recording/release/cancellation/refusal/unverified
  // settlement, with stale events never updating a newer interval.
  const [voiceCaptureLine, setVoiceCaptureLine] = React.useState<string>('');
  const voicePttTracked = React.useRef(0);
  // P5-N21 (P1): terminal recognition for the current operation transitions
  // the capture line out of "processing" (operation bound).
  const voiceRecognitionTracked = React.useRef<string | null>(null);
  const [voiceHealth, setVoiceHealth] = React.useState<VoiceRuntimeHealthView[]>([]);
  const [voiceHealthStatus, setVoiceHealthStatus] = React.useState<VoiceHealthStatus>('loading');
  const [voiceBusy, setVoiceBusy] = React.useState(false);
  // P5-N14 (WP6): an unaccepted settings change is never displayed as
  // successful - the bounded reason is surfaced instead.
  const [voiceApplyError, setVoiceApplyError] = React.useState<string | null>(null);
  const healthRetryTimer = React.useRef<ReturnType<typeof setTimeout> | null>(null);

  // P5-N02: runtime health is a REFRESHABLE validated retrieval with a
  // bounded retry (backend readiness), an honest unavailable state and an
  // honest malformed-response state - failures are never swallowed.
  const loadVoiceHealth = React.useCallback((attempt: number) => {
    void (async () => {
      try {
        const raw = (await window.aetherDesktop.voiceGetHealth()) as unknown;
        const parsed = isRuntimeHealthResponse(raw)
          ? raw
          : ({ ok: false, reason: 'malformed_health_response' } as const);
        if (!parsed.ok) {
          setVoiceHealth([]);
          setVoiceHealthStatus(parsed.reason === 'unavailable' ? 'unavailable' : 'malformed');
          if (attempt < 3) {
            healthRetryTimer.current = setTimeout(() => loadVoiceHealth(attempt + 1), 1000 * 2 ** attempt);
          }
          return;
        }
        setVoiceHealth(parsed.components);
        setVoiceHealthStatus('ready');
      } catch {
        setVoiceHealth([]);
        setVoiceHealthStatus('unavailable');
        if (attempt < 3) {
          healthRetryTimer.current = setTimeout(() => loadVoiceHealth(attempt + 1), 1000 * 2 ** attempt);
        }
      }
    })();
  }, []);

  const refreshVoiceHealth = React.useCallback(() => {
    if (healthRetryTimer.current !== null) clearTimeout(healthRetryTimer.current);
    setVoiceHealthStatus('loading');
    loadVoiceHealth(0);
  }, [loadVoiceHealth]);

  React.useEffect(() => {
    let active = true;
    void (async () => {
      try {
        const state = (await window.aetherDesktop.voiceGetState()) as {
          settings: VoiceSettings;
          mic: MicStateView;
        };
        if (!active) return;
        setVoiceSettings(state.settings);
        setVoiceMic(state.mic);
      } catch {
        // Voice state unavailable (e.g. metadata-only launch); typed UI stands.
      }
    })();
    loadVoiceHealth(0);
    return () => {
      active = false;
      if (healthRetryTimer.current !== null) clearTimeout(healthRetryTimer.current);
    };
  }, [loadVoiceHealth]);

  async function voiceApply(update: Partial<VoiceSettings>): Promise<void> {
    setVoiceBusy(true);
    try {
      const result = await window.aetherDesktop.voiceApplySettings(update);
      // P5-N14 (WP6): success is displayed ONLY when the runtime accepted
      // the change - a refusal reverts the view and surfaces the reason.
      setVoiceSettings(result.settings);
      setVoiceApplyError(result.accepted ? null : (result.reason ?? 'settings were not accepted'));
      const state = await window.aetherDesktop.voiceGetState() as { settings: VoiceSettings; mic: MicStateView };
      setVoiceMic(state.mic);
    } catch {
      // Settings refused or unavailable; typed interface remains usable.
      setVoiceApplyError('settings were not accepted (runtime unavailable)');
    } finally {
      setVoiceBusy(false);
    }
  }
  React.useEffect(() => {
    return window.aetherDesktop.voiceOnEvent((payload) => {
      const record = payload as { kind?: string; event?: { type?: string; state?: MicStateView } } | null;
      if (record && record.kind === 'voice' && record.event?.type === 'mic-state' && record.event.state) {
        // Presentation state driven by the AUTHORITATIVE provider result.
        setVoiceMic(record.event.state);
        return;
      }
      // P5-N25 (P0): microphone authority invalidation clears the cached
      // microphone-derived renderer state (not merely the visible text) -
      // no render() rebuild or delayed event can resurrect it.
      const privacyRecord = payload as { kind?: string; event?: unknown } | null;
      if (privacyRecord && privacyRecord.kind === 'voice-privacy' && privacyRecord.event === 'invalidated') {
        voiceRecognitionTracked.current = null;
        setVoiceCaptureLine('');
        return;
      }
      const ptt = describePttEvent(payload, voicePttTracked.current);
      if (ptt !== null) {
        voicePttTracked.current = ptt.intervalId;
        // P5-N22 (P1): bind the capture line to its ACTUAL recognition
        // operation (authenticated release-response binding).  A new
        // capture starts unbound until its own release binds one.
        const bound = (payload as { operationId?: unknown } | null)?.operationId;
        voiceRecognitionTracked.current =
          typeof bound === 'string' && bound.length > 0 ? bound : null;
        setVoiceCaptureLine(ptt.line);
        return;
      }
      const recognition = describeVoiceEvent(payload);
      if (recognition !== null && recognition.terminal) {
        const tracked = voiceRecognitionTracked.current;
        // P5-N23 (P1): the shared consumer helper owns the binding rule -
        // an unbound line is never settled by any terminal event.
        setVoiceCaptureLine((line) =>
          line.length > 0 ? captureLineAfterTerminalRecognition(line, recognition, tracked) : line,
        );
      }
    });
  }, []);
  async function voiceMicAction(action: 'enable' | 'disable' | 'revoke'): Promise<void> {
    setVoiceBusy(true);
    try {
      const mic = action === 'enable'
        ? await window.aetherDesktop.voiceEnableMicrophone()
        : action === 'disable'
          ? await window.aetherDesktop.voiceDisableMicrophone()
          : await window.aetherDesktop.voiceRevokeConsent();
      setVoiceMic(mic);
    } catch {
      setVoiceMic((current) => current ?? null);
    } finally {
      setVoiceBusy(false);
    }
  }
  const phase3ContextViewRef = React.useRef<Phase3ProjectContextView | null>(null);
  // Privacy generation the pending arm/completion attempt is bound
  // to (captured when the attempt begins), and the monitor binding.
  const phase3AttemptGenerationRef = React.useRef<number | null>(null);
  const phase3ContextBindingRef = React.useRef<{ generation: number | null; active: boolean }>({
    generation: null, active: false,
  });
  const [phase3ContextNow, setPhase3ContextNow] = React.useState(() => Date.now());
  const [phase3ContextGuard] = React.useState(() => new ProjectContextAttemptGuard());
  const [phase3Windows, setPhase3Windows] = React.useState<Phase3Window[]>([]);
  const [phase3Prepared, setPhase3Prepared] = React.useState<Phase3Prepared | null>(null);
  const [phase3Receipt, setPhase3Receipt] = React.useState<unknown>(null);

  // C3: project-context evidence is invalidated as one unit. Bumping
  // the epoch makes any in-flight check/arm response stale, so a late
  // response can never restore context after invalidation.
  const invalidateProjectContext = React.useCallback((): void => {
    phase3ContextGuard.invalidate();
    phase3AttemptGenerationRef.current = null;
    setPhase3ProjectContext(null);
    setPhase3ContextArmed(false);
  }, [phase3ContextGuard]);

  const refreshPhase3 = React.useCallback(async (): Promise<void> => {
    try {
      const next = await window.aetherDesktop.phase3GetState();
      setPhase3State(next);
      // Returned authoritative lifecycle truth (AS2): an unavailable
      // state, revocation or campaign expiry invalidates retained
      // context and every in-flight response - the renderer never
      // keeps trusting its previous lifecycle snapshot.
      if (lifecycleInvalidatesContext(next, Date.now())) invalidateProjectContext();
    } catch {
      // Backend disconnect invalidates retained evidence AND any
      // in-flight check response (epoch bump), not just storage.
      invalidateProjectContext();
      setPhase3State({ status: 'unavailable', reason: 'backend_unavailable', nativeAvailable: false, executionAvailable: false, expiresAtMs: null, disabledReason: 'backend_unavailable', privacy: { optedIn: false, mode: 'off', paused: false, generation: 0 }, projects: [], windows: [], capabilities: {}, activityMonitoring: { status: 'unknown', profile: 'unknown', monitoringInstalled: 'unknown', cleanupStatus: 'unknown', generation: 0 } });
    }
  }, [invalidateProjectContext]);

  React.useEffect(() => {
    let active = true;
    void window.aetherDesktop.phase3GetState()
      .then((next) => { if (active) setPhase3State(next); })
      .catch(() => {
        if (active) {
          setPhase3State({
            status: 'unavailable', reason: 'backend_unavailable', nativeAvailable: false,
            executionAvailable: false, expiresAtMs: null,
            disabledReason: 'backend_unavailable', privacy: { optedIn: false, mode: 'off', paused: false, generation: 0 },
            projects: [], windows: [], capabilities: {}, activityMonitoring: { status: 'unknown', profile: 'unknown', monitoringInstalled: 'unknown', cleanupStatus: 'unknown', generation: 0 },
          });
        }
      });
    return () => { active = false; };
  }, []);

  async function phase3Privacy(privacy: { optedIn: boolean; mode: string; paused: boolean }): Promise<void> {
    // Any privacy change invalidates retained Explorer evidence and
    // any in-flight context check (C3).
    invalidateProjectContext();
    setPhase3Busy(true);
    try { setPhase3State(await window.aetherDesktop.phase3SetPrivacy(privacy)); }
    finally { setPhase3Busy(false); }
  }

  async function phase3Inspect(windowId: string): Promise<void> {
    setPhase3Busy(true);
    try { setPhase3Snapshot(await window.aetherDesktop.phase3InspectWindow(windowId)); }
    finally { setPhase3Busy(false); }
  }

  React.useEffect(() => {
    phase3ContextViewRef.current = phase3ProjectContext;
  }, [phase3ProjectContext]);

  // Authoritative lifecycle monitoring (C3/AS2): while context is
  // retained OR a handoff is armed OR an arm/completion attempt is
  // in flight, a timer advances local time AND re-reads the trusted
  // backend lifecycle via the LIGHTWEIGHT read (never the full
  // state: no project detection, no Explorer, no UIA, no filesystem
  // inspection). Revocation, expiry, privacy-generation change,
  // unavailable state or disconnect invalidates retained context
  // and voids pending responses. A reading superseded in flight by
  // a newer attempt/invalidation is never applied afterwards.
  const monitorPhase3Lifecycle = React.useCallback(async (): Promise<void> => {
    const epochAtStart = phase3ContextGuard.snapshot();
    // A rejected request means backend disconnect: lifecycle = null.
    const lifecycle: Phase3Lifecycle | null = await window.aetherDesktop
      .phase3GetLifecycle()
      .catch(() => null);
    if (phase3ContextGuard.snapshot() !== epochAtStart) return; // superseded
    if (evaluateLifecycleReading(
      lifecycle,
      phase3ContextBindingRef.current,
      Date.now(),
    ) === 'invalidate') {
      invalidateProjectContext();
    }
  }, [phase3ContextGuard, invalidateProjectContext]);

  const phase3ContextActive = phase3ProjectContext !== null || phase3ContextArmed || phase3ContextInFlight;
  React.useEffect(() => {
    phase3ContextBindingRef.current = {
      generation: phase3ProjectContext?.generation ?? phase3AttemptGenerationRef.current,
      active: phase3ContextActive,
    };
  }, [phase3ProjectContext, phase3ContextActive]);
  React.useEffect(() => {
    if (!phase3ContextActive) return;
    const timer = setInterval(() => {
      setPhase3ContextNow(Date.now());
      void monitorPhase3Lifecycle();
    }, 5_000);
    return () => clearInterval(timer);
  }, [phase3ContextActive, monitorPhase3Lifecycle]);

  // C2 desktop flow: (1) trusted main establishes the one-shot arm;
  // (2) the owner foregrounds the Explorer window; (3) completion
  // rests only on the backend's fresh captured evidence. Every step
  // is epoch-guarded: invalidation during flight drops late replies.
  async function phase3ArmProjectContext(): Promise<void> {
    const attempt = phase3ContextGuard.begin();
    // Bind this attempt to the authoritative privacy generation it
    // starts under; the monitor invalidates it on any change.
    phase3AttemptGenerationRef.current = phase3State?.privacy.generation ?? null;
    setPhase3ProjectContext(null);
    setPhase3ContextInFlight(true);
    setPhase3Busy(true);
    try {
      const result = await window.aetherDesktop.phase3ArmProjectContext();
      if (!phase3ContextGuard.isCurrent(attempt)) return;
      setPhase3ContextArmed(result.status === 'armed');
    } catch {
      if (phase3ContextGuard.isCurrent(attempt)) setPhase3ContextArmed(false);
    } finally { setPhase3ContextInFlight(false); setPhase3Busy(false); }
  }

  async function phase3CheckProjectContext(): Promise<void> {
    const attempt = phase3ContextGuard.begin();
    phase3AttemptGenerationRef.current = phase3State?.privacy.generation ?? null;
    setPhase3ContextInFlight(true);
    setPhase3Busy(true);
    try {
      const result = await window.aetherDesktop.phase3CheckProjectContext();
      if (!phase3ContextGuard.isCurrent(attempt)) return; // invalidated in flight
      // Unavailable/failed checks clear retained context (C3); a
      // ready result is bound to its capture instant + generation.
      setPhase3ProjectContext(projectContextView(result));
      setPhase3ContextArmed(false);
    } catch {
      if (phase3ContextGuard.isCurrent(attempt)) {
        setPhase3ProjectContext(null);
        setPhase3ContextArmed(false);
      }
    } finally { setPhase3ContextInFlight(false); setPhase3Busy(false); }
  }

  async function phase3CancelProjectContext(): Promise<void> {
    invalidateProjectContext();
    try { await window.aetherDesktop.phase3CancelProjectContext(); } catch { /* already dropped locally */ }
  }

  async function phase3Run<T>(fn: () => Promise<T>, apply: (value: T) => void): Promise<void> {
    setPhase3Busy(true);
    try { apply(await fn()); } finally { setPhase3Busy(false); }
  }

  const phase3TaskId = (): string | null => phase3Prepared?.taskId ?? null;


  React.useEffect(() => {
    let active = true;
    const refresh = (): void => {
      void window.aetherDesktop.getBackendStatus()
        .then((value) => {
          if (!active) return;
          setStatus(`${value.state}: ${value.message}`);
          setMetadataOnly(value.metadataOnly === true);
          if (value.state !== 'ready') setSyntheticRegistered(false);
        })
        .catch(() => { if (active) setStatus('offline: trusted desktop bridge unavailable'); });
    };
    refresh();
    void window.aetherDesktop.getApprovalReview()
      .then((value) => { if (active) setReviewState(parseReviewPreviewState(value)); })
      .catch(() => {
        if (active) setReviewState({ status: 'unavailable', message: 'Trusted exact-preview review is unavailable. No action can be recorded.' });
      });
    const timer = window.setInterval(refresh, 1000);
    return () => { active = false; window.clearInterval(timer); };
  }, []);

  // Bounded startup recovery (N1): if the initial Phase 3/review
  // loads raced startup (hidden window, frame not yet settled),
  // recover through the read-only state queries once the backend
  // reports ready - a bounded number of attempts, never an
  // unbounded retry loop; privileged flows are unaffected.
  const phase3StartupAttempts = React.useRef(0);
  React.useEffect(() => {
    if (metadataOnly || !status.startsWith('ready')) return;
    const phase3Pending = phase3State === null || phase3State.status !== 'ready';
    const reviewPending = reviewState.status === 'unavailable'
      && reviewState.message.startsWith('Trusted exact-preview review is unavailable');
    if (!phase3Pending && !reviewPending) return;
    if (phase3StartupAttempts.current >= 5) return;
    phase3StartupAttempts.current += 1;
    // Deferred: recovery runs as a fresh task, not a synchronous
    // state update inside this effect.
    const timer = window.setTimeout(() => {
      if (phase3Pending) void refreshPhase3();
      if (reviewPending) {
        void window.aetherDesktop.getApprovalReview()
          .then((value) => setReviewState(parseReviewPreviewState(value)))
          .catch(() => undefined);
      }
    }, 0);
    return () => window.clearTimeout(timer);
  }, [status, phase3State, reviewState, refreshPhase3, metadataOnly]);

  async function ping(): Promise<void> {
    setBusy(true);
    setResult('');
    try { setResult(await window.aetherDesktop.demoPing()); }
    catch { setResult('The local backend is unavailable. No action was performed.'); }
    finally { setBusy(false); }
  }

  async function pairVSCode(): Promise<void> {
    setLiveBusy(true);
    setCodingPairingStatus(undefined);
    try {
      const result = await window.aetherDesktop.pairVSCodeExtension();
      setCodingPairingStatus(result.status === 'ready'
        ? 'A short-lived evidence-only pairing code was copied from a trusted native dialog. The extension is not yet connected.'
        : result.status === 'cancelled'
          ? 'VS Code pairing cancelled.'
          : `VS Code pairing unavailable (${result.reason ?? 'unknown'}).`);
    } catch {
      setCodingPairingStatus('VS Code pairing failed. No extension session was authorized.');
    } finally { setLiveBusy(false); }
  }

  async function authorizeVSCodeContext(): Promise<void> {
    setLiveBusy(true);
    setCodingPairingStatus(undefined);
    try {
      const result = await window.aetherDesktop.authorizeVSCodeContext();
      setCodingPairingStatus(result.status === 'authorized'
        ? result.metadataOnly ? 'Authenticated VS Code metadata acknowledged. No source text or diagnostics were collected.'
          : 'A trusted one-use context authorization was issued for the selected companion session.'
        : result.status === 'cancelled' ? 'Context authorization cancelled.' : `Context authorization unavailable (${result.reason ?? 'unknown'}).`);
    } catch {
      setCodingPairingStatus('Context authorization failed. Source and diagnostics were not authorized.');
    } finally { setLiveBusy(false); }
  }

  async function registerSyntheticWorkspace(): Promise<void> {
    setLiveBusy(true);
    try {
      const registration = await window.aetherDesktop.selectProject();
      setSyntheticRegistered(registration.status === 'ready');
      setCodingPairingStatus(registration.status === 'ready'
        ? 'Synthetic workspace registered. Pair the isolated companion with a fresh code.'
        : `Metadata workspace registration unavailable (${registration.reason}).`);
    } catch { setCodingPairingStatus('Synthetic workspace registration failed.'); }
    finally { setLiveBusy(false); }
  }

  async function cancelPairing(): Promise<void> {
    setLiveBusy(true);
    try {
      const cancellation = await window.aetherDesktop.cancelVSCodePairing();
      setCodingPairingStatus(cancellation.status === 'cancelled' ? 'Unused pairing code cancelled.' : 'No pending cancellation could be confirmed.');
    } catch { setCodingPairingStatus('Cancellation could not be confirmed.'); }
    finally { setLiveBusy(false); }
  }

  async function recordOutcome(outcome: ReviewOutcome, fullDiffAcknowledged: boolean): Promise<void> {
    if (reviewState.status !== 'ready') return;
    setReviewBusy(true);
    setReviewError(undefined);
    try {
      const acknowledgement = parseReviewAcknowledgement(await window.aetherDesktop.recordReviewOutcome(
        reviewRequestFor(reviewState.preview, outcome, fullDiffAcknowledged),
      ));
      setReviewAcknowledgement(acknowledgement);
    } catch {
      setReviewError('The review outcome could not be recorded. No grant was issued and no action was performed.');
    } finally {
      setReviewBusy(false);
    }
  }

  async function approveLive(): Promise<void> {
    setLiveBusy(true);
    setLiveResult(undefined);
    try {
      const outcome = await window.aetherDesktop.approveLiveAction();
      // Truthful per-stage reporting: the provider states exactly what
      // was signed, submitted, authorized and executed — never a
      // blanket "nothing was signed" when a gesture was in fact signed
      // and submitted (e.g. refused at production issuance).
      setLiveResult(describeLiveApprovalOutcome(outcome));
      setCodingReceipts(outcome.status === 'declined' ? [] : outcome.receipts ?? []);
    } catch {
      setLiveResult('Live approval outcome unknown: the attempt was interrupted before a result was reported. Do not assume nothing was signed — check the task and receipt state before retrying.');
    } finally {
      setLiveBusy(false);
    }
  }

  async function refreshWorkflow(message?: string): Promise<void> {
    try {
      const state = await window.aetherDesktop.getWorkflowState();
      setWorkflow((current) => ({
        ...current,
        projectAlias: state.project?.alias ?? null,
        fileName: state.file?.resourceId ?? null,
        fileText: state.contents?.text ?? null,
        preview: state.preview,
        proposalOnly: state.proposalOnly,
        message: message ?? null,
      }));
    } catch {
      setWorkflow((current) => ({ ...current, message: 'Workflow state unavailable.' }));
    }
  }

  async function selectProject(): Promise<void> {
    setLiveBusy(true);
    try {
      const picked = await window.aetherDesktop.selectProject();
      await refreshWorkflow(picked.status === 'ready'
        ? `Project registered: ${picked.project.alias}`
        : `Project registration unavailable (${picked.reason}).`);
    } finally { setLiveBusy(false); }
  }

  async function openFile(relativePath: string): Promise<void> {
    setLiveBusy(true);
    try {
      const opened = await window.aetherDesktop.openProjectFile(relativePath);
      await refreshWorkflow(stepMessage(opened, 'File opened.'));
    } finally { setLiveBusy(false); }
  }

  async function proposeCodingGoal(goal: string): Promise<void> {
    setLiveBusy(true);
    setCodingProposalBusy(true);
    try {
      const proposal = await window.aetherDesktop.proposeCodingGoal(goal);
      if (proposal.status === 'ready') {
        await refreshWorkflow(`Local proposal from ${proposal.modelId}: ${proposal.explanation}`);
      } else {
        setWorkflow((current) => ({ ...current, message: proposal.status === 'cancelled'
          ? 'Coding proposal cancelled.' : `Coding proposal unavailable (${proposal.reason ?? 'unknown'}).` }));
      }
    } finally {
      setLiveBusy(false);
      setCodingProposalBusy(false);
    }
  }

  async function cancelCodingProposal(): Promise<void> {
    const result = await window.aetherDesktop.cancelCodingProposal();
    setWorkflow((current) => ({
      ...current,
      message: result.status === 'cancellation_requested'
        ? 'Cancellation requested; waiting for backend/model settlement.'
        : 'No active coding proposal operation.',
    }));
  }

  async function prepareEdit(find: string, replace: string): Promise<void> {
    setLiveBusy(true);
    try {
      const planned = await window.aetherDesktop.prepareEdit(find, replace);
      await refreshWorkflow(stepMessage(planned, 'Exact preview ready for native approval.'));
    } finally { setLiveBusy(false); }
  }

  async function prepareUndo(receiptId: string): Promise<void> {
    setLiveBusy(true);
    try {
      const planned = await window.aetherDesktop.prepareUndo(receiptId);
      await refreshWorkflow(stepMessage(planned, 'Undo preview ready for native approval.'));
    } finally { setLiveBusy(false); }
  }

  async function searchProject(query: string): Promise<void> {
    setLiveBusy(true);
    try {
      const found = await window.aetherDesktop.searchProject(query);
      setWorkflow((current) => ({
        ...current,
        searchMatches: found.status === 'ready' ? found.value.matches : null,
        message: stepMessage(found, 'Search complete.'),
      }));
    } finally { setLiveBusy(false); }
  }

  async function openFolder(): Promise<void> {
    setLiveBusy(true);
    try {
      const opened = await window.aetherDesktop.openProjectFolder();
      setWorkflow((current) => ({
        ...current,
        openMessage: opened.status === 'ready'
          ? `Open requested for ${opened.value.displayName} (${opened.value.verification}).`
          : `Open unavailable (${opened.reason}).`,
      }));
    } finally { setLiveBusy(false); }
  }

  async function showReceipt(receiptId: string): Promise<void> {
    setReceipt({ status: 'loading' });
    try { setReceipt(await window.aetherDesktop.getEditReceipt(receiptId)); }
    catch { setReceipt({ status: 'unavailable', message: 'receipt_unavailable' }); }
  }

  if (metadataOnly) {
    const ready = status.startsWith('ready');
    return <main className="shell min-h-screen">
      <div className="eyebrow">AETHER OS · NATIVE-04</div>
      <h1>Metadata-only VS Code campaign</h1>
      <p className="lede">Only the campaign's synthetic workspace can be registered. Source text, diagnostics, Git, edits, models and project execution are disabled.</p>
      <p className="status" aria-live="polite">{status}</p>
      <button type="button" className="ping-button" onClick={() => void registerSyntheticWorkspace()} disabled={liveBusy || !ready || syntheticRegistered}>
        Register synthetic workspace…
      </button>
      <button type="button" className="ping-button" onClick={() => void pairVSCode()} disabled={liveBusy || !ready || !syntheticRegistered}>
        Create one-time VS Code pairing code…
      </button>
      <button type="button" className="ping-button" onClick={() => void cancelPairing()} disabled={liveBusy || !syntheticRegistered}>
        Cancel unused pairing code
      </button>
      <button type="button" className="ping-button" onClick={() => void authorizeVSCodeContext()} disabled={liveBusy || !ready || !syntheticRegistered}>
        Acknowledge authenticated metadata…
      </button>
      {codingPairingStatus && <p className="result" role="status">{codingPairingStatus}</p>}
    </main>;
  }

  return <main className="shell min-h-screen">
    <div className="eyebrow">AETHER OS · DESKTOP FOUNDATION</div>
    <h1>Local control channel</h1>
    <p className="lede">Stage 1 demonstrates an isolated desktop shell and an authenticated synthetic backend message.</p>
    <section className="status" aria-live="polite">
      <span className={`dot ${status.startsWith('ready') ? 'online' : ''}`} aria-hidden="true" />
      <div><div className="label">BACKEND STATUS</div><div>{status}</div></div>
    </section>
    <button type="button" className="ping-button" onClick={() => void ping()} disabled={busy || !status.startsWith('ready')}>
      {busy ? 'Sending…' : 'Send synthetic ping'}
    </button>
    {result && <p className="result" role="status">{result}</p>}
    <ApprovalReviewSurface
      state={reviewState}
      pending={reviewBusy}
      acknowledgement={reviewAcknowledgement}
      error={reviewError}
      onOutcome={(outcome, acknowledged) => { void recordOutcome(outcome, acknowledged); }}
    />
    <button type="button" className="ping-button" onClick={() => void approveLive()} disabled={liveBusy || !status.startsWith('ready')}>
      {liveBusy ? 'Awaiting trusted approval…' : 'Approve & execute exact action…'}
    </button>
    {liveResult && <p className="result" role="status">{liveResult}</p>}
    <button type="button" className="ping-button" onClick={() => void pairVSCode()} disabled={liveBusy || !status.startsWith('ready')}>
      Pair private VS Code companion…
    </button>
    <button type="button" className="ping-button" onClick={() => void authorizeVSCodeContext()} disabled={liveBusy || !status.startsWith('ready')}>
      Authorize next VS Code context inspection…
    </button>
    {codingPairingStatus && <p className="result" role="status">{codingPairingStatus}</p>}
    <LiveWorkflowSurface
      view={workflow}
      busy={liveBusy}
      proposalBusy={codingProposalBusy}
      onCancelCodingProposal={() => void cancelCodingProposal()}
      receipt={receipt}
      codingReceipts={codingReceipts}
      onSelectProject={() => void selectProject()}
      onOpenFile={(path) => void openFile(path)}
      onSearch={(query) => void searchProject(query)}
      onOpenFolder={() => void openFolder()}
      onProposeCodingGoal={(goal) => void proposeCodingGoal(goal)}
      onPrepareEdit={(find, replace) => void prepareEdit(find, replace)}
      onApprove={() => void approveLive()}
      onShowReceipt={(id) => void showReceipt(id)}
      onPrepareUndo={(id) => void prepareUndo(id)}
    />
    <Phase3Surface
      state={phase3State}
      search={phase3Search}
      searchSerial={phase3SearchSerial}
      projectContext={visibleProjectContext(phase3ProjectContext, phase3State, phase3ContextNow)}
      projectContextArmed={phase3ContextArmed}
      windows={phase3Windows}
      snapshot={phase3Snapshot}
      prepared={phase3Prepared}
      outcome={phase3Outcome}
      receipt={phase3Receipt}
      busy={phase3Busy}
      onRefresh={() => {
        void refreshPhase3();
        void phase3Run(() => window.aetherDesktop.phase3ListWindows(), setPhase3Windows);
      }}
      onPrivacy={(privacy) => void phase3Privacy(privacy)}
      onSearchApps={(query) => void phase3Run(
        () => window.aetherDesktop.phase3SearchApps(query) as Promise<Phase3AppSearch>,
        (search) => { setPhase3Search(search); setPhase3SearchSerial((n) => n + 1); },
      )}
      onArmProjectContext={() => void phase3ArmProjectContext()}
      onCheckProjectContext={() => void phase3CheckProjectContext()}
      onCancelProjectContext={() => void phase3CancelProjectContext()}
      onRegisterProject={() => {
        void (async () => {
          await window.aetherDesktop.phase3RegisterProject();
          await refreshPhase3();
        })();
      }}
      onPrepareLaunch={(appId) => void phase3Run(
        () => window.aetherDesktop.phase3PrepareLaunch(appId), setPhase3Prepared,
      )}
      onApproveOperation={(effect) => {
        const taskId = phase3TaskId();
        if (taskId) {
          void phase3Run(
            () => window.aetherDesktop.phase3ApproveOperation({ taskId, effect, preview: phase3Prepared ?? undefined }),
            setPhase3Outcome,
          );
        }
      }}
      onInspect={(windowId) => void phase3Inspect(windowId)}
      onPrepareActivation={(windowId) => void phase3Run(
        () => window.aetherDesktop.phase3PrepareActivation(windowId), setPhase3Prepared,
      )}
      onPrepareFixture={(windowId) => void phase3Run(
        () => window.aetherDesktop.phase3PrepareFixture(windowId), setPhase3Prepared,
      )}
      onApproveFixture={() => {
        const taskId = phase3TaskId();
        if (taskId) {
          void phase3Run(
            () => window.aetherDesktop.phase3ApproveInteraction({ taskId, preview: phase3Prepared ?? undefined }),
            setPhase3Outcome,
          );
        }
      }}
      onPauseTask={() => {
        const taskId = phase3TaskId();
        if (taskId) void phase3Run(() => window.aetherDesktop.phase3PauseTask(taskId), setPhase3Outcome);
      }}
      onCancelTask={() => {
        const taskId = phase3TaskId();
        if (taskId) void phase3Run(() => window.aetherDesktop.phase3CancelTask(taskId), setPhase3Outcome);
      }}
      onResumeTask={() => {
        const taskId = phase3TaskId();
        if (taskId) void phase3Run(() => window.aetherDesktop.phase3ResumeTask(taskId), setPhase3Outcome);
      }}
      onShowReceipt={() => {
        const taskId = phase3TaskId();
        if (taskId) void phase3Run(() => window.aetherDesktop.phase3GetReceipt(taskId), setPhase3Receipt);
      }}
    />
    <VoiceSettingsSurface
      key={voiceSettings ? 'voice-settings-loaded' : 'voice-settings-loading'}
      settings={voiceSettings}
      mic={voiceMic}
      health={voiceHealth}
      healthStatus={voiceHealthStatus}
      onRefreshHealth={refreshVoiceHealth}
      busy={voiceBusy}
      onApply={(update) => void voiceApply(update)}
      applyError={voiceApplyError}
      onEnableMicrophone={() => void voiceMicAction('enable')}
      onDisableMicrophone={() => void voiceMicAction('disable')}
      onRevokeConsent={() => void voiceMicAction('revoke')}
    />
    {voiceCaptureLine ? <p className="notice">{voiceCaptureLine}</p> : null}
    <p className="notice">Review outcomes above are non-authorizing audit evidence. A live action additionally requires the trusted approval window (complete exact preview with explicit review acknowledgement) and production grant issuance. Issuance is enabled only for the controlled acceptance fixture — validated fixture storage and its designated project directory. In ordinary application launches, issuance and execution remain disabled: an approved gesture is refused and nothing executes.</p>
  </main>;
}

createRoot(document.getElementById('root')!).render(<React.StrictMode><App /></React.StrictMode>);
