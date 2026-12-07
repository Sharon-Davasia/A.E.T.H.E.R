import { contextBridge, ipcRenderer } from 'electron';
import type {
  ReviewAcknowledgement,
  ReviewOutcomeRequest,
  ReviewPreviewState,
} from '../shared/review';
import type {
  LiveApprovalState,
  LiveReceiptState,
  OpenOutcome,
  RegisteredProject,
  SearchOutcome,
  WorkflowStep,
} from '../shared/live';
import type { ExactPreview } from '../shared/review';
import type { WorkflowState } from './workflow';
import type { Phase3AppSearch, Phase3Lifecycle, Phase3Outcome, Phase3ProjectContext, Phase3ProjectContextArm, Phase3Prepared, Phase3ProjectRegistration, Phase3Snapshot, Phase3State, Phase3Window } from '../shared/phase3';

const desktopApi = Object.freeze({
  getBackendStatus: (): Promise<{ state: string; message: string; metadataOnly?: boolean }> => ipcRenderer.invoke('desktop:backend-status'),
  demoPing: (): Promise<string> => ipcRenderer.invoke('desktop:demo-ping'),
  pairVSCodeExtension: (): Promise<{ status: 'ready' | 'cancelled' | 'unavailable'; reason?: string; expiresSeconds?: number }> =>
    ipcRenderer.invoke('desktop:vscode-pairing'),
  cancelVSCodePairing: (): Promise<{ status: 'cancelled' }> => ipcRenderer.invoke('desktop:vscode-pairing', 'cancel'),
  authorizeVSCodeContext: (): Promise<{ status: 'authorized' | 'cancelled' | 'unavailable'; reason?: string; metadataOnly?: boolean }> =>
    ipcRenderer.invoke('desktop:vscode-context-authorize'),
  proposeCodingGoal: (goal: string): Promise<{ status: 'ready'; taskId: string; explanation: string; modelId: string } | { status: 'cancelled' | 'unavailable'; reason?: string }> =>
    ipcRenderer.invoke('desktop:coding-propose', goal),
  cancelCodingProposal: (): Promise<{ status: 'cancellation_requested' | 'no_active_proposal' }> =>
    ipcRenderer.invoke('desktop:coding-cancel-proposal'),
  getApprovalReview: (): Promise<ReviewPreviewState> => ipcRenderer.invoke('desktop:review-preview'),
  recordReviewOutcome: (request: ReviewOutcomeRequest): Promise<ReviewAcknowledgement> =>
    ipcRenderer.invoke('desktop:record-review-outcome', request),
  // Starts the trusted live-approval flow in main. The renderer cannot pass
  // a task, a binding, or an outcome: main fetches and verifies the exact
  // preview, and approval happens only in the native confirmation dialog.
  approveLiveAction: (): Promise<LiveApprovalState> => ipcRenderer.invoke('desktop:live-approve'),
  // FI-02 workflow: the renderer requests operations and receives bounded
  // summaries; main owns the directory dialog, identities and bytes.
  selectProject: (): Promise<{ status: 'ready'; project: RegisteredProject } | { status: 'unavailable'; reason: string }> =>
    ipcRenderer.invoke('desktop:workflow-select-project'),
  openProjectFile: (relativePath: string): Promise<WorkflowStep<{ resourceId: string }>> =>
    ipcRenderer.invoke('desktop:workflow-open-file', relativePath),
  prepareEdit: (find: string, replace: string): Promise<WorkflowStep<ExactPreview>> =>
    ipcRenderer.invoke('desktop:workflow-prepare-edit', find, replace),
  prepareUndo: (receiptId: string): Promise<WorkflowStep<ExactPreview>> =>
    ipcRenderer.invoke('desktop:workflow-prepare-undo', receiptId),
  getEditReceipt: (receiptId: string): Promise<LiveReceiptState> =>
    ipcRenderer.invoke('desktop:workflow-receipt', receiptId),
  searchProject: (query: string): Promise<WorkflowStep<SearchOutcome>> =>
    ipcRenderer.invoke('desktop:workflow-search', query),
  openProjectFolder: (): Promise<WorkflowStep<OpenOutcome>> =>
    ipcRenderer.invoke('desktop:workflow-open-folder'),
  getWorkflowState: (): Promise<WorkflowState> => ipcRenderer.invoke('desktop:workflow-state'),
  // CP7 Phase 3 verification surface: bounded summaries only. The
  // approval request carries only a task identity; the trusted flow
  // (preview -> native confirmation -> main-signed gesture) is owned
  // entirely by the main process.
  phase3GetState: (): Promise<Phase3State> => ipcRenderer.invoke('desktop:phase3-state'),
  phase3GetLifecycle: (): Promise<Phase3Lifecycle> => ipcRenderer.invoke('desktop:phase3-lifecycle'),
  phase3SetPrivacy: (privacy: { optedIn: boolean; mode: string; paused: boolean }): Promise<Phase3State> =>
    ipcRenderer.invoke('desktop:phase3-set-privacy', privacy),
  phase3SearchApps: (query: string): Promise<Phase3AppSearch> => ipcRenderer.invoke('desktop:phase3-search-apps', query),
  phase3ArmProjectContext: (): Promise<Phase3ProjectContextArm> => ipcRenderer.invoke('desktop:phase3-arm-project-context'),
  phase3CheckProjectContext: (): Promise<Phase3ProjectContext> => ipcRenderer.invoke('desktop:phase3-check-project-context'),
  phase3CancelProjectContext: (): Promise<{ status: 'ready'; cancelled: boolean }> => ipcRenderer.invoke('desktop:phase3-cancel-project-context'),
  phase3InspectWindow: (windowId: string): Promise<Phase3Snapshot> => ipcRenderer.invoke('desktop:phase3-inspect-window', windowId),
  phase3ApproveInteraction: (request: string | { taskId: string; preview?: Phase3Prepared }): Promise<Phase3Outcome> => ipcRenderer.invoke('desktop:phase3-approve-interaction', request),
  phase3GetTask: (taskId: string): Promise<{ status: string; taskState?: string; attempts?: unknown[] }> =>
    ipcRenderer.invoke('desktop:phase3-task', taskId),
  phase3PauseTask: (taskId: string): Promise<Phase3Outcome> => ipcRenderer.invoke('desktop:phase3-pause-task', taskId),
  phase3ListWindows: (): Promise<Phase3Window[]> => ipcRenderer.invoke('desktop:phase3-list-windows'),
  phase3PrepareLaunch: (appId: string): Promise<Phase3Prepared> => ipcRenderer.invoke('desktop:phase3-prepare-launch', appId),
  phase3PrepareActivation: (windowId: string): Promise<Phase3Prepared> => ipcRenderer.invoke('desktop:phase3-prepare-activation', windowId),
  phase3PrepareFixture: (windowId: string): Promise<Phase3Prepared> => ipcRenderer.invoke('desktop:phase3-prepare-fixture', windowId),
  phase3ApproveOperation: (request: { taskId: string; effect: string; preview?: Phase3Prepared }): Promise<Phase3Outcome> =>
    ipcRenderer.invoke('desktop:phase3-approve-operation', request),
  phase3GetReceipt: (taskId: string): Promise<unknown> => ipcRenderer.invoke('desktop:phase3-receipt', taskId),
  phase3CancelTask: (taskId: string): Promise<Phase3Outcome> => ipcRenderer.invoke('desktop:phase3-cancel-task', taskId),
  phase3ResumeTask: (taskId: string): Promise<Phase3Outcome> => ipcRenderer.invoke('desktop:phase3-resume-task', taskId),
  // Phase 5 voice and ambient surface (Work Package F).  The microphone is
  // off by default; consent is explicit and revocable.  Read-only state
  // queries are safe pre-focus; commands require the focused dashboard.
  voiceGetState: (): Promise<unknown> => ipcRenderer.invoke('desktop:voice-state'),
  voiceGetHealth: (): Promise<unknown> => ipcRenderer.invoke('desktop:voice-health'),
  voiceApplySettings: (update: Record<string, unknown>): Promise<unknown> =>
    ipcRenderer.invoke('desktop:voice-settings', update),
  voiceEnableMicrophone: (): Promise<unknown> => ipcRenderer.invoke('desktop:voice-mic-enable'),
  voiceDisableMicrophone: (): Promise<unknown> => ipcRenderer.invoke('desktop:voice-mic-disable'),
  voiceRevokeConsent: (): Promise<unknown> => ipcRenderer.invoke('desktop:voice-mic-revoke'),
  voiceConfigurePushToTalk: (accelerator: string): Promise<unknown> =>
    ipcRenderer.invoke('desktop:voice-ptt-configure', accelerator),
  voiceDisablePushToTalk: (): Promise<unknown> => ipcRenderer.invoke('desktop:voice-ptt-disable'),
  voiceNotify: (request: Record<string, unknown>): Promise<unknown> =>
    ipcRenderer.invoke('desktop:voice-notification', request),
  voiceGetNotificationState: (): Promise<unknown> => ipcRenderer.invoke('desktop:voice-notification-state'),
  voiceGetTaskPulse: (): Promise<unknown> => ipcRenderer.invoke('desktop:voice-task-pulse'),
  voiceSummonShow: (): Promise<unknown> => ipcRenderer.invoke('desktop:voice-summon-show'),
  voiceSummonHide: (): Promise<unknown> => ipcRenderer.invoke('desktop:voice-summon-hide'),
  voiceSummonSubmit: (text: string): Promise<unknown> => ipcRenderer.invoke('desktop:voice-summon-submit', text),
  voiceCancel: (): Promise<unknown> => ipcRenderer.invoke('desktop:voice-cancel'),
  voiceAmbientOptions: (): Promise<unknown> => ipcRenderer.invoke('desktop:voice-ambient-options'),
  voiceOnEvent: (listener: (payload: unknown) => void): (() => void) => {
    const channel = 'desktop:voice-events';
    const wrapped = (_event: Electron.IpcRendererEvent, payload: unknown): void => listener(payload);
    ipcRenderer.on(channel, wrapped);
    return () => ipcRenderer.removeListener(channel, wrapped);
  },
  // No path argument: the directory is chosen and confirmed in the
  // main process; the renderer can only request the trusted flow.
  phase3RegisterProject: (): Promise<Phase3ProjectRegistration> => ipcRenderer.invoke('desktop:phase3-register-project'),
});

contextBridge.exposeInMainWorld('aetherDesktop', desktopApi);
