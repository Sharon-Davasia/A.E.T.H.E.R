import {
  app,
  BrowserWindow,
  clipboard,
  dialog,
  ipcMain,
  Menu,
  nativeImage,
  session,
  Tray,
  type IpcMainInvokeEvent,
} from 'electron';
import { isAbsolute, join, relative, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { BackendClient, type BackendLaunchSpec, type ObservedBackendSession } from './backend-client';
import { metadataOnlyRequested, resolveBackendLaunchSpec as resolveLaunchSpec } from './launch-spec';
import { resolveIsolatedProfile } from './desktop-profile';
import { isFocusedTrustedSender, isTrustedSender, requiresFocusedSender, verifyRoleSpecificSender } from './security';
import { createChannelReviewProvider } from './channel-review-provider';
import { createLiveApprovalProvider } from './live-approval-provider';
import { createPhase3Provider, type Phase3InteractionSummary } from './phase3-provider';
import { createApprovalWindowConfirmer } from './approval-window';
import { workflowFailureReason } from './workflow';
import { ProjectContextHandoff, establishProjectContextArm } from './project-context-handoff';
import { LiveWorkflow } from './workflow';
import { parseEditReceipt, parsePlannedPreview } from '../shared/live';
import { parseReviewOutcomeRequest } from '../shared/review';
import { clearIfMatching, schedulePairingClipboardClear } from './pairing-clipboard';
import { isCodingContextSession } from './coding-context';
import { metadataAcknowledgement, metadataRegistration, Native04Campaign, observeBackendShutdown } from './native04';
import { createVoiceDesktop, type VoiceDesktop } from './voice-desktop';
import { ambientMayUse, type AmbientShell } from './ambient-window';
import type { ShortcutRegistrar } from './push-to-talk';
import { globalShortcut } from 'electron';

const APP_ROOT = app.getAppPath();
const RENDERER_FILE = resolve(join(APP_ROOT, 'dist', 'index.html'));
const PRELOAD_FILE = resolve(join(APP_ROOT, 'dist-electron', 'electron', 'preload.js'));
const CSP = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-src 'none'";
const metadataOnly = metadataOnlyRequested(process.env);
const backend = new BackendClient({
  launchSpec: resolveBackendLaunchSpec,
  shutdownGraceMs: process.env.AETHER_WP03_LAUNCH_SHA256 ? 8_000 : undefined,
});
let native04: Native04Campaign | undefined;
let observedBackend: ObservedBackendSession | undefined;
let registeredBackend: { observed: ObservedBackendSession; authorizationSha256: string } | undefined;
let pairingDialogOpen = false;
let pairingCancellation = 0;
let issuedNative04Pairing = false;
const pairingClipboardTimers = new Map<string, NodeJS.Timeout>();
const activeCodingProposals = new Map<number, AbortController>();
let voiceDesktop: VoiceDesktop | undefined;
let ambientBrowserWindow: BrowserWindow | undefined;

const voiceShortcutRegistrar: ShortcutRegistrar = {
  register: (accelerator, callback) => globalShortcut.register(accelerator, callback),
  unregister: (accelerator) => globalShortcut.unregister(accelerator),
  isRegistered: (accelerator) => globalShortcut.isRegistered(accelerator),
};

async function revokePairingCode(code: string): Promise<boolean> {
  const timer = pairingClipboardTimers.get(code);
  if (timer) clearTimeout(timer);
  pairingClipboardTimers.delete(code);
  // Clipboard APIs are synchronous. Never clear a newer, unrelated clipboard
  // value when a code expires or the dialog is cancelled.
  await clearIfMatching(clipboard, code);
  try {
    const result = await backend.codingCancelPairing(code) as { status?: unknown } | null;
    return result?.status === 'cancelled' || result?.status === 'expired';
  } catch { return false; }
}
const reviewProvider = createChannelReviewProvider({ backend, resolveTaskId: configuredReviewTaskId });
// FI-02: the production workflow is main-owned state — project, file,
// task and exact preview are chosen here, never by the renderer.
const workflow = new LiveWorkflow(backend);
let workflowProjectPath: string | null = null;
let navigationEpoch = 0;

const APPROVAL_FILE = resolve(join(APP_ROOT, 'dist', 'approval.html'));
const APPROVAL_PRELOAD_FILE = resolve(join(APP_ROOT, 'dist-electron', 'electron', 'approval-preload.js'));
const AMBIENT_PRELOAD_FILE = resolve(join(APP_ROOT, 'dist-electron', 'electron', 'ambient-preload.js'));
// WP7: the ambient window loads its OWN minimal entry under the restricted
// ambient preload — never the dashboard application.
const AMBIENT_FILE = resolve(join(APP_ROOT, 'dist', 'ambient.html'));

/**
 * Trusted confirmation for one live approval: the dedicated,
 * main-controlled approval modal (isolated window + dedicated
 * preload). The ordinary renderer can only ask main to start the
 * flow; the affirmation itself happens in that window, which holds
 * no signing authority. The former `showMessageBox` presentation was
 * removed: native Windows evidence showed it elides the canonical
 * path, plan hash and diff lines even for a one-line edit, so it
 * could never attest a complete review.
 */
const approvalConfirmer = createApprovalWindowConfirmer({
  getParent: () => mainWindow,
  approvalFile: APPROVAL_FILE,
  preloadFile: APPROVAL_PRELOAD_FILE,
});

const liveApprovalProvider = createLiveApprovalProvider({
  backend,
  resolveApprovalContext: () => {
    // Coding proposals are review-only until the native acceptance and
    // mutation gates are approved. Never let adoption into this workflow
    // turn a proposal preview into an executable live task.
    if (workflow.isProposalOnly()) return null;
    const taskId = workflow.plannedTaskId();
    const preview = workflow.plannedPreview();
    if (!taskId || !preview) return null;
    return {
      taskId,
      preview,
      sessionMarker: backend.sessionMarker(),
      backendAlive: () => backend.status().state === 'ready',
    };
  },
  confirm: (summary) => approvalConfirmer.confirmApproval(summary),
  approvalGeneration: () => navigationEpoch,
});
const phase3Provider = createPhase3Provider({
  backend,
  confirm: async (summary: Phase3InteractionSummary) => {
    if (!mainWindow || mainWindow.isDestroyed()) return false;
    const detail = [
      `Application: ${summary.appDisplayName}`,
      `Operation: ${summary.capabilityId}`,
      `Target window: ${summary.windowId}`,
      summary.elementRef ? `Fixture control: ${summary.elementRef}` : '',
      `Verified precondition: ${summary.verifiedPrecondition}`,
      `Intended effect: ${summary.intendedEffect}`,
      `Expected postcondition: ${summary.expectedPostcondition}`,
      `Task (diagnostic): ${summary.taskId}`,
    ].filter(Boolean).join('\n');
    const result = await dialog.showMessageBox(mainWindow, {
      type: 'warning',
      buttons: ['Cancel', 'Approve exact action'],
      defaultId: 0,
      cancelId: 0,
      title: 'AETHER — confirm exact operation',
      message: `Approve this exact operation for ${summary.appDisplayName}?`,
      detail,
    });
    return result.response === 1;
  },
});

let mainWindow: BrowserWindow | undefined;
let shuttingDown = false;
let tray: Tray | null = null;

/**
 * WP7 Ghost mode: a real Electron tray is the persistent presence.  Hiding
 * windows is NOT exit; the explicit Quit item releases the tray, registered
 * shortcuts, ambient windows and the backend process through `shutdown()`.
 */
function createTray(): void {
  if (tray) return;
  // Deterministic 1x1 icon (no runtime asset provisioning needed); the tray
  // entry itself is the functional requirement.
  const icon = nativeImage.createFromDataURL(
    'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==',
  );
  const instance = new Tray(icon);
  instance.setToolTip('AETHER');
  const rebuild = (): void => {
    const micState = voiceDesktop?.provider.micState.state ?? 'DISABLED';
    const micOn = micState === 'GRANTED';
    instance.setContextMenu(
      Menu.buildFromTemplate([
        {
          label: 'Summon',
          click: () => {
            // P5-N01: Summon presents the Summon panel ONLY.  Raising the
            // dashboard here covered the panel (the observed bug: "Minimizing
            // the dashboard exposed the Summon window").
            voiceDesktop?.ambient.summon();
          },
        },
        {
          label: 'Open dashboard',
          click: () => {
            if (mainWindow && !mainWindow.isDestroyed()) mainWindow.show();
            else createWindow();
          },
        },
        {
          label: `Microphone: ${micOn ? 'on (click to disable)' : 'off (click to enable)'}`,
          click: () => {
            void (async () => {
              if (!voiceDesktop) return;
              if (micOn) {
                await backend.voiceRequest('voice.mic.revoke', {}).catch(() => undefined);
                voiceDesktop.provider.revokeConsent('microphone disabled from tray');
              } else {
                voiceDesktop.provider.requestConsent();
                const remote = (await backend.voiceRequest('voice.mic.authorize', {}).catch(
                  () => undefined,
                )) as { status?: string } | undefined;
                if (remote && remote.status === 'ready') voiceDesktop.provider.grantConsent();
                else voiceDesktop.provider.noteDeviceUnavailable('microphone unavailable');
              }
              rebuild();
            })();
          },
        },
        { label: `Voice status: ${micState}`, enabled: false },
        { type: 'separator' },
        {
          label: 'Quit AETHER',
          click: () => {
            app.quit();
          },
        },
      ]),
    );
  };
  rebuild();
  instance.on('double-click', () => {
    if (mainWindow && !mainWindow.isDestroyed()) mainWindow.show();
    else createWindow();
  });
  tray = instance;
}

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
// Fixed synthetic task id used only by the development seed scenario
// (`aether.channel.dev_seed`). Never set in packaged builds.
const DEV_SEED_TASK_ID = '123e4567-e89b-42d3-a456-4266141740a1';

/**
 * Development-only trusted review task selection. Packaged builds never read
 * it: without an explicit, validated main-process configuration the review
 * surface fails closed. The renderer never chooses the task.
 */
function configuredReviewTaskId(): string | undefined {
  if (app.isPackaged) return undefined;
  const value = process.env.AETHER_REVIEW_TASK_ID;
  if (typeof value === 'string' && UUID.test(value)) return value;
  if (process.env.AETHER_REVIEW_DEV_SEED === 'synthetic-review') return DEV_SEED_TASK_ID;
  return undefined;
}

function resolveBackendLaunchSpec(): BackendLaunchSpec {
  // The contract lives in ./launch-spec so it can be exercised by tests
  // without launching the application. This wrapper supplies the ambient
  // context and nothing else - it must not make decisions of its own, or the
  // tested resolver and the shipped one would be different resolvers.
  return resolveLaunchSpec({
    packaged: app.isPackaged,
    resourcesPath: process.resourcesPath,
    appRoot: APP_ROOT,
    userDataPath: app.getPath('userData'),
    platform: process.platform,
    env: process.env,
  });
}

// Two sender classes, both requiring exact WebContents/frame/URL
// identity (see security.ts): read-only state queries are admitted
// on identity alone so legitimate startup works while the window
// is hidden/unfocused; privileged, authorizing and effectful
// operations additionally require the main window to be focused.
function validateReadOnlyInvoke(event: IpcMainInvokeEvent): void {
  if (!isTrustedSender(mainWindow, event.sender, event.senderFrame ?? undefined, RENDERER_FILE)) {
    throw new Error('Untrusted desktop IPC sender');
  }
}

function validateInvoke(event: IpcMainInvokeEvent): void {
  if (!isFocusedTrustedSender(mainWindow, event.sender, event.senderFrame ?? undefined, RENDERER_FILE)) {
    throw new Error('Untrusted desktop IPC sender');
  }
}

// Every IPC handler routes through here, so the tested channel
// classification in security.ts is the runtime authority.
function validateMetadataGates(channel: string): void {
  if (metadataOnly && shuttingDown) throw new Error('metadata_only_launch_refused');
  if (metadataOnly && !['desktop:backend-status', 'desktop:demo-ping', 'desktop:workflow-select-project',
    'desktop:vscode-pairing', 'desktop:vscode-context-authorize'].includes(channel)) {
    throw new Error('metadata_only_launch_refused');
  }
}

function validateInvokeFor(event: IpcMainInvokeEvent, channel: string): void {
  if (requiresFocusedSender(channel)) validateInvoke(event);
  else validateReadOnlyInvoke(event);
  validateMetadataGates(channel);
}

async function registerSyntheticWorkspace() {
  const campaign = native04;
  const observed = observedBackend;
  const parent = mainWindow;
  const gate = observed && campaign?.pairingGate(observed);
  if (!campaign || !observed || !parent || !gate || shuttingDown) {
    return { status: 'unavailable', reason: 'verified_isolated_gui_required' };
  }
  const consent = await dialog.showMessageBox(parent, {
    type: 'question', title: 'Register synthetic workspace', message: 'Allow metadata observation of this campaign workspace?',
    detail: `${campaign.workspace}\n\nMatch the reviewed pairing authorization SHA-256 before registering:\n${gate.authorizationSha256}\n\nSource text, diagnostics, Git, edits, models and project execution are disabled.`,
    buttons: ['Cancel', 'Register metadata-only workspace'], defaultId: 0, cancelId: 0, noLink: true,
  });
  if (consent.response !== 1 || shuttingDown || parent.isDestroyed() ||
      campaign.pairingGate(observed)?.authorizationSha256 !== gate.authorizationSha256) {
    return { status: 'unavailable', reason: 'registration_declined_or_stale' };
  }
  try {
    const project = metadataRegistration(await backend.liveRegisterProject(campaign.workspace, 'synthetic-workspace'));
    if (!project || shuttingDown || campaign.pairingGate(observed)?.authorizationSha256 !== gate.authorizationSha256) {
      return { status: 'unavailable', reason: 'metadata_registration_unverified' };
    }
    registeredBackend = { observed, authorizationSha256: gate.authorizationSha256 };
    return { status: 'ready', project };
  } catch {
    return { status: 'unavailable', reason: 'metadata_registration_failed' };
  }
}

async function authorizeMetadataObservation() {
  const campaign = native04;
  const registration = registeredBackend;
  const parent = mainWindow;
  const gate = registration && campaign?.pairingGate(registration.observed);
  if (!campaign || !registration || !parent || !gate || !issuedNative04Pairing ||
      gate.authorizationSha256 !== registration.authorizationSha256 || shuttingDown) {
    return { status: 'unavailable', reason: 'registered_isolated_workspace_required' };
  }
  const { observed } = registration;
  const raw = await backend.codingContextSessions() as { status?: unknown; sessions?: unknown } | null;
  if (raw?.status !== 'ready' || !Array.isArray(raw.sessions) || raw.sessions.length !== 1) {
    return { status: 'unavailable', reason: 'one_authenticated_metadata_session_required' };
  }
  const [target] = raw.sessions;
  if (!isCodingContextSession(target) || !campaign.matchesObservation(target) || !observed.isReady() || parent.isDestroyed()) {
    return { status: 'unavailable', reason: 'exact_synthetic_editor_required' };
  }
  const consent = await dialog.showMessageBox(parent, {
    type: 'question', title: 'Acknowledge authenticated VS Code metadata', message: 'Confirm this exact synthetic editor observation?',
    detail: `${target.activeEditorUri}\nDocument version: ${target.documentVersion}\nSHA-256: ${target.diskSha256}\n\nMetadata only. No source text or diagnostics are requested.`,
    buttons: ['Cancel', 'Acknowledge metadata only'], defaultId: 0, cancelId: 0, noLink: true,
  });
  if (consent.response !== 1) return { status: 'cancelled' };
  if (shuttingDown || parent.isDestroyed() || campaign.pairingGate(observed)?.authorizationSha256 !== gate.authorizationSha256 ||
      !campaign.matchesObservation(target)) {
    return { status: 'unavailable', reason: 'metadata_observation_stale' };
  }
  const scope = {
    sessionId: target.sessionId,
    observationId: target.observationId,
    observationRevision: target.observationRevision,
    observationDigest: target.observationDigest,
    includeSource: false,
    includeDiagnostics: false,
  };
  const ack = metadataAcknowledgement(await backend.codingAuthorizeContext(scope), target);
  if (!ack || campaign.pairingGate(observed)?.authorizationSha256 !== gate.authorizationSha256 ||
      !campaign.matchesObservation(target) || shuttingDown) {
    return { status: 'unavailable', reason: 'authenticated_metadata_acknowledgement_missing' };
  }
  campaign.writeEvidence('metadata-ack', {
    schema: 'wp03-metadata-ack/1', ...campaign.sessionBinding(observed), workspace: campaign.workspace,
    guiReceiptSha256: gate.guiReceiptSha256, authorizationSha256: gate.authorizationSha256,
    activeEditorUri: target.activeEditorUri, diskSha256: target.diskSha256, ...ack,
    includeSource: false, includeDiagnostics: false, at: new Date().toISOString(),
  });
  for (const code of pairingClipboardTimers.keys()) await revokePairingCode(code);
  return { status: 'authorized', metadataOnly: true };
}

function registerIpc(): void {
  if (!metadataOnly) approvalConfirmer.registerIpc();
  ipcMain.handle('desktop:backend-status', (event) => {
    validateInvokeFor(event, 'desktop:backend-status');
    return { ...backend.status(), metadataOnly };
  });
  ipcMain.handle('desktop:demo-ping', async (event) => {
    validateInvokeFor(event, 'desktop:demo-ping');
    return backend.ping();
  });
  ipcMain.handle('desktop:vscode-pairing', async (event, action?: unknown) => {
    validateInvokeFor(event, 'desktop:vscode-pairing');
    if (action === 'cancel' && metadataOnly) {
      pairingCancellation += 1;
      const outstanding = [...pairingClipboardTimers.keys()];
      const confirmed = await Promise.all(outstanding.map(revokePairingCode));
      return { status: outstanding.length > 0 && confirmed.every(Boolean) ? 'cancelled' : 'unavailable' };
    }
    const registration = registeredBackend;
    if (action !== undefined || shuttingDown || pairingDialogOpen || (metadataOnly &&
        (!registration || native04?.pairingGate(registration.observed)?.authorizationSha256 !== registration.authorizationSha256 ||
          issuedNative04Pairing))) {
      return { status: 'unavailable', reason: 'pairing_not_available' };
    }
    pairingDialogOpen = true;
    try { return await createPairing(registration, pairingCancellation); }
    finally { pairingDialogOpen = false; }
  });

  async function createPairing(registration: typeof registeredBackend, cancellation: number) {
    const isCurrent = (expiry: number) => {
      if (!metadataOnly) return true;
      if (!registration || cancellation !== pairingCancellation) return false;
      const gate = native04?.pairingGate(registration.observed);
      return gate?.authorizationSha256 === registration.authorizationSha256 && expiry <= gate.expiresAtMs;
    };
    const raw = await backend.codingCreatePairing();
    if (!raw || typeof raw !== 'object') return { status: 'unavailable', reason: 'invalid_backend_response' };
    const result = raw as { status?: unknown; reason?: unknown; pairingCode?: unknown; expiresAt?: unknown };
    if (result.status !== 'ready' || typeof result.pairingCode !== 'string' || !/^[a-f0-9]{32}$/.test(result.pairingCode) || typeof result.expiresAt !== 'string') {
      return { status: 'unavailable', reason: typeof result.reason === 'string' ? result.reason : 'coding_companion_unavailable' };
    }
    const code = result.pairingCode;
    if (metadataOnly) issuedNative04Pairing = true;
    const expiry = Date.parse(result.expiresAt);
    if (!Number.isFinite(expiry) || expiry <= Date.now() || !mainWindow || mainWindow.isDestroyed() || shuttingDown || !isCurrent(expiry)) {
      await revokePairingCode(code);
      return { status: 'unavailable', reason: 'pairing_expired_before_display' };
    }
    const confirmation = await dialog.showMessageBox(mainWindow, {
      type: 'info',
      title: 'Pair VS Code with AETHER',
      message: 'One-time VS Code companion pairing code',
      detail: `This code expires at ${new Date(expiry).toLocaleTimeString()}. ${metadataOnly
        ? 'Use it only in the isolated VS Code window. This campaign exchanges metadata only; source and diagnostics are disabled.'
        : 'It authorizes evidence exchange only. It does not approve edits or test execution.'}\n\n${code}\n\nCopy it, then enter it in the VS Code extension's AETHER: Connect Companion command.`,
      buttons: ['Copy pairing code', 'Cancel'],
      defaultId: 1,
      cancelId: 1,
      noLink: true,
    }).catch(() => ({ response: 1 }));
    if (confirmation.response !== 0 || !mainWindow || mainWindow.isDestroyed() || shuttingDown || !isCurrent(expiry)) {
      await revokePairingCode(code);
      return { status: 'cancelled' };
    }
    const remainingMs = expiry - Date.now();
    if (remainingMs <= 0) {
      await revokePairingCode(code);
      return { status: 'unavailable', reason: 'pairing_expired_before_copy' };
    }
    try { clipboard.writeText(code); }
    catch { await revokePairingCode(code); return { status: 'unavailable', reason: 'pairing_clipboard_unavailable' }; }
    const clearTimer = schedulePairingClipboardClear(clipboard, code, expiry, Date.now(), () => { pairingClipboardTimers.delete(code); });
    if (!clearTimer) {
      await revokePairingCode(code);
      return { status: 'unavailable', reason: 'pairing_expired_before_copy' };
    }
    pairingClipboardTimers.set(code, clearTimer);
    return { status: 'ready', expiresSeconds: Math.ceil(remainingMs / 1000), clipboardClearedAfterExpiry: true };
  }
  ipcMain.handle('desktop:vscode-context-authorize', async (event) => {
    validateInvokeFor(event, 'desktop:vscode-context-authorize');
    if (metadataOnly) return authorizeMetadataObservation();
    if (!mainWindow || mainWindow.isDestroyed()) return { status: 'unavailable', reason: 'trusted_window_unavailable' };
    const raw = await backend.codingContextSessions();
    if (!raw || typeof raw !== 'object') return { status: 'unavailable', reason: 'session_list_invalid' };
    const value = raw as { status?: unknown; sessions?: unknown };
    if (value.status !== 'ready' || !Array.isArray(value.sessions) || value.sessions.length === 0 || value.sessions.length > 8) {
      return { status: 'unavailable', reason: 'no_scoped_companion_session' };
    }
    const sessions = value.sessions.filter(isCodingContextSession);
    if (sessions.length === 0) return { status: 'unavailable', reason: 'no_scoped_companion_session' };
    let selected = 0;
    if (sessions.length > 1) {
      const choices = sessions.map((candidate) => `${candidate.roots.map((root) => `${root.alias}: ${root.path}`).join(', ')} [${candidate.sessionId.slice(0, 8)}]`);
      choices.push('Cancel');
      const chosen = await dialog.showMessageBox(mainWindow, {
        type: 'question', title: 'Choose VS Code workspace scope', message: 'Select the paired companion workspace for this one-use context authorization.',
        detail: choices.slice(0, -1).join('\n'), buttons: choices, cancelId: choices.length - 1, defaultId: choices.length - 1, noLink: true,
      });
      if (chosen.response === choices.length - 1) return { status: 'cancelled' };
      selected = chosen.response;
    }
    const target = sessions[selected];
    if (!target) return { status: 'unavailable', reason: 'session_selection_invalid' };
    const scopeDetail = [
      `Workspace: ${target.roots.map((root) => `${root.alias}: ${root.path}`).join(', ')}`,
      `Resource: ${target.resourceId}`,
      `Active editor: ${target.activeEditorUri}`,
      `Document version: ${target.documentVersion}`,
      `Buffer SHA-256: ${target.bufferSha256}`,
      `Disk SHA-256: ${target.diskSha256}`,
      `Observation ${target.observationRevision}: ${target.observationId}`,
      `Observation digest: ${target.observationDigest}`,
      'This one-use grant expires in two minutes and cannot approve an edit or run a test.',
    ].join('\n');
    const consent = await dialog.showMessageBox(mainWindow, {
      type: 'warning', title: 'Authorize one VS Code inspection', message: 'Choose the exact evidence scope for this paired workspace.', detail: scopeDetail,
      buttons: [
        'Metadata only',
        'Diagnostics only (no source text)',
        'Source text only (no diagnostics)',
        'Source text and diagnostics',
        'Cancel',
      ], defaultId: 4, cancelId: 4, noLink: true,
    });
    if (consent.response === 4) return { status: 'cancelled' };
    const scope = {
      sessionId: target.sessionId,
      observationId: target.observationId,
      observationRevision: target.observationRevision,
      observationDigest: target.observationDigest,
      includeSource: consent.response === 2 || consent.response === 3,
      includeDiagnostics: consent.response === 1 || consent.response === 3,
    };
    if ((scope.includeSource || scope.includeDiagnostics) && !await approvalConfirmer.confirmCodingDisclosure({
      purpose: 'editor',
      paths: [target.activeEditorUri],
      reviewText: [
        scopeDetail,
        `Active source and selection: ${scope.includeSource ? 'include' : 'exclude'}`,
        `Active-file diagnostics: ${scope.includeDiagnostics ? 'include' : 'exclude'}`,
      ].join('\n'),
    })) return { status: 'cancelled' };
    const authorized = await backend.codingAuthorizeContext(scope);
    if (!authorized || typeof authorized !== 'object' || (authorized as { status?: unknown }).status !== 'authorized') {
      return { status: 'unavailable', reason: 'trusted_context_grant_failed' };
    }
    return { status: 'authorized' };
  });
  ipcMain.handle('desktop:coding-propose', async (event, rawGoal: unknown) => {
    validateInvokeFor(event, 'desktop:coding-propose');
    if (typeof rawGoal !== 'string' || !rawGoal.trim() || rawGoal.length > 2_000) {
      return { status: 'unavailable', reason: 'goal_invalid' };
    }
    if (!mainWindow || mainWindow.isDestroyed()) return { status: 'unavailable', reason: 'trusted_window_unavailable' };
    const proposalController = new AbortController();
    const senderId = event.sender.id;
    activeCodingProposals.get(senderId)?.abort();
    activeCodingProposals.set(senderId, proposalController);
    const epoch = navigationEpoch;
    const project = workflow.state().project;
    const signal = proposalController.signal;
    const current = (): boolean => !signal.aborted && epoch === navigationEpoch && !shuttingDown
      && workflow.state().project === project;
    try {
    const listed = await backend.codingContextSessions();
    if (!current()) return { status: 'cancelled' };
    if (!listed || typeof listed !== 'object' || (listed as { status?: unknown }).status !== 'ready' ||
        !Array.isArray((listed as { sessions?: unknown }).sessions)) {
      return { status: 'unavailable', reason: 'no_authorized_workspace_context' };
    }
    const rawSessions = (listed as { sessions: unknown[] }).sessions;
    const sessions = rawSessions.filter(isCodingContextSession);
    if (!sessions.length || sessions.length > 8) return { status: 'unavailable', reason: 'no_authorized_workspace_context' };
    let selected = 0;
    if (sessions.length > 1) {
      const labels = sessions.map((x) => `${x.roots.map((r) => `${r.alias}: ${r.path}`).join(', ')} · ${x.activeEditorUri}`);
      labels.push('Cancel');
      const choice = await dialog.showMessageBox(mainWindow, {
        type: 'question', title: 'Select coding workspace', message: 'Choose the exact paired editor observation for this local coding request.',
        detail: labels.slice(0, -1).join('\n'), buttons: labels, defaultId: labels.length - 1, cancelId: labels.length - 1, noLink: true,
      });
      if (choice.response === labels.length - 1) return { status: 'cancelled' };
      selected = choice.response;
    }
    const target = sessions[selected];
    if (!target) return { status: 'unavailable', reason: 'workspace_selection_invalid' };
    const confirmed = await dialog.showMessageBox(mainWindow, {
      type: 'warning', title: 'Prepare local coding proposal', message: 'Use this already-consented editor evidence for a local model proposal?',
      detail: [`Goal: ${rawGoal.trim()}`, `Workspace: ${target.roots.map((r) => `${r.alias}: ${r.path}`).join(', ')}`,
        `Resource: ${target.resourceId}`, `Editor: ${target.activeEditorUri}`, `Version: ${target.documentVersion}`,
        `Buffer SHA-256: ${target.bufferSha256}`, `Disk SHA-256: ${target.diskSha256}`,
        `Observation ${target.observationRevision}: ${target.observationId}`, `Digest: ${target.observationDigest}`,
        'Source stays local. No cloud/RSI fallback. This confirms proposal generation only, not the edit.'].join('\n'),
      buttons: ['Cancel', 'Prepare proposal'], defaultId: 0, cancelId: 0, noLink: true,
    });
    if (confirmed.response !== 1 || !current()) return { status: 'cancelled' };
    const sourceRefs: string[] = [];
    const repositoryRefs: string[] = [];
    const registeredProject = project;
    if (registeredProject && workflowProjectPath) {
      const repositoryPath = workflowProjectPath;
      const choice = await dialog.showMessageBox(mainWindow, {
        type: 'question', title: 'Optional Git context',
        message: 'Inspect Git status and tracked-file differences in this registered project?',
        detail: `${repositoryPath}\n\nRepository evidence is sent to the local model only after a separate complete review.`,
        buttons: ['Continue without Git', 'Inspect Git', 'Cancel'], defaultId: 0, cancelId: 2, noLink: true,
      });
      if (choice.response === 2 || !current()) return { status: 'cancelled' };
      if (choice.response === 1) {
        const inspection = await backend.codingInspectRepository(target.sessionId, registeredProject.rootId) as {
          status?: unknown; reason?: unknown; inspectionRef?: unknown; reviewText?: unknown; reviewSha256?: unknown;
        } | null;
        if (!current()) return { status: 'cancelled' };
        if (inspection?.status !== 'ready' || typeof inspection.inspectionRef !== 'string'
            || !/^[a-f0-9]{32}$/.test(inspection.inspectionRef) || typeof inspection.reviewText !== 'string'
            || typeof inspection.reviewSha256 !== 'string' || !/^[a-f0-9]{64}$/.test(inspection.reviewSha256)) {
          return { status: 'unavailable', reason: typeof inspection?.reason === 'string'
            ? inspection.reason : 'repository_inspection_refused' };
        }
        if (!await approvalConfirmer.confirmCodingDisclosure({
          purpose: 'git', paths: [repositoryPath], reviewText: inspection.reviewText, reviewSha256: inspection.reviewSha256,
        }, signal)
            || !current()) return { status: 'cancelled' };
        const inclusion = await backend.codingAuthorizeRepository(target.sessionId, inspection.inspectionRef, inspection.reviewSha256) as {
          status?: unknown; reason?: unknown; repositoryRef?: unknown;
        } | null;
        if (inclusion?.status !== 'authorized' || typeof inclusion.repositoryRef !== 'string'
            || !/^[a-f0-9]{32}$/.test(inclusion.repositoryRef)) {
          return { status: 'unavailable', reason: typeof inclusion?.reason === 'string'
            ? inclusion.reason : 'repository_consent_refused' };
        }
        repositoryRefs.push(inclusion.repositoryRef);
      }
      if (!current()) return { status: 'cancelled' };
      const sourceChoice = await dialog.showMessageBox(mainWindow, {
        type: 'question',
        title: 'Additional local source files',
        message: 'Should this proposal include additional files from the registered project?',
        detail: 'Only files you select will be read. A separate confirmation will list each selected path before their contents are added to the local-only proposal context.',
        buttons: ['Active editor only', 'Select additional files', 'Cancel'],
        defaultId: 0,
        cancelId: 2,
        noLink: true,
      });
      if (sourceChoice.response === 2 || !current()) return { status: 'cancelled' };
      if (sourceChoice.response === 1) {
        const selectedFiles = await dialog.showOpenDialog(mainWindow, {
          title: 'Select additional source files',
          defaultPath: repositoryPath,
          properties: ['openFile', 'multiSelections'],
        });
        if (selectedFiles.canceled || !current()) return { status: 'cancelled' };
        if (selectedFiles.filePaths.length < 1 || selectedFiles.filePaths.length > 15) {
          return { status: 'unavailable', reason: 'source_selection_limit' };
        }
        const resolvedSources: { path: string; resourceId: string }[] = [];
        const seenResourceIds = new Set<string>([target.resourceId]);
        for (const selectedPath of selectedFiles.filePaths) {
          const absolute = resolve(selectedPath);
          const relativePath = relative(resolve(repositoryPath), absolute);
          if (!relativePath || isAbsolute(relativePath) || relativePath === '..'
            || relativePath.startsWith(`..${process.platform === 'win32' ? '\\' : '/'}`)) {
            return { status: 'unavailable', reason: 'source_outside_registered_project' };
          }
          const resolvedRaw = await backend.liveResolveResource(registeredProject.rootId, relativePath);
          if (!current()) return { status: 'cancelled' };
          if (!resolvedRaw || typeof resolvedRaw !== 'object') {
            return { status: 'unavailable', reason: 'source_resolution_failed' };
          }
          const resolvedSource = resolvedRaw as { resourceId?: unknown; kind?: unknown };
          if (typeof resolvedSource.resourceId !== 'string' || resolvedSource.kind !== 'file'
            || !/^file:[0-9a-f-]{36}$/.test(resolvedSource.resourceId)
            || seenResourceIds.has(resolvedSource.resourceId)) {
            return { status: 'unavailable', reason: 'source_resolution_invalid' };
          }
          seenResourceIds.add(resolvedSource.resourceId);
          resolvedSources.push({ path: absolute, resourceId: resolvedSource.resourceId });
        }
        const sourceConsent = await approvalConfirmer.confirmCodingDisclosure({
          purpose: 'sources',
          paths: resolvedSources.map((source) => `${source.path} · ${source.resourceId}`),
          reviewText: 'Include these registered file contents in this local proposal. This disclosure grants no file changes.',
        }, signal);
        if (!sourceConsent || !current()) return { status: 'cancelled' };
        const authorizedRaw = await backend.codingAuthorizeSources({
          sessionId: target.sessionId,
          observationId: target.observationId,
          observationRevision: target.observationRevision,
          observationDigest: target.observationDigest,
          resourceIds: resolvedSources.map((source) => source.resourceId),
        });
        if (!authorizedRaw || typeof authorizedRaw !== 'object'
          || (authorizedRaw as { status?: unknown }).status !== 'authorized'
          || !Array.isArray((authorizedRaw as { sources?: unknown }).sources)) {
          return { status: 'unavailable', reason: 'source_consent_refused' };
        }
        const authorizedSources = (authorizedRaw as { sources: unknown[] }).sources;
        if (authorizedSources.length !== resolvedSources.length) {
          return { status: 'unavailable', reason: 'source_consent_scope_mismatch' };
        }
        for (let index = 0; index < authorizedSources.length; index += 1) {
          const item = authorizedSources[index];
          if (!item || typeof item !== 'object') return { status: 'unavailable', reason: 'source_consent_scope_mismatch' };
          const authorizedSource = item as { resourceRef?: unknown; resourceId?: unknown };
          if (authorizedSource.resourceId !== resolvedSources[index]?.resourceId
            || typeof authorizedSource.resourceRef !== 'string'
            || !/^[a-f0-9]{32}$/.test(authorizedSource.resourceRef)) {
            return { status: 'unavailable', reason: 'source_consent_scope_mismatch' };
          }
          sourceRefs.push(authorizedSource.resourceRef);
        }
      }
    }
    if (!current()) return { status: 'cancelled' };
      const rawProposal = await backend.codingPropose({
        goal: rawGoal.trim(), sessionId: target.sessionId, observationId: target.observationId,
        observationRevision: target.observationRevision, observationDigest: target.observationDigest,
        ...(sourceRefs.length ? { sourceRefs } : {}),
        ...(repositoryRefs.length ? { repositoryRefs } : {}),
      }, { signal: proposalController.signal });
      if (!rawProposal || typeof rawProposal !== 'object') return { status: 'unavailable', reason: 'coding_proposal_invalid' };
      const proposal = rawProposal as { status?: unknown; reason?: unknown; operationId?: unknown; taskId?: unknown; explanation?: unknown; modelId?: unknown };
      if (proposal.status === 'cancelled') return { status: 'cancelled', reason: 'proposal_cancelled' };
      if (proposal.status !== 'ready' || typeof proposal.taskId !== 'string' || !UUID.test(proposal.taskId)) {
        return { status: 'unavailable', reason: typeof proposal.reason === 'string' ? proposal.reason : 'coding_proposal_failed' };
      }
      const planned = parsePlannedPreview(await backend.liveGetPlannedPreview(proposal.taskId));
      if (!current()) {
        if (typeof proposal.operationId === 'string') {
          await backend.codingCancelProposalOperation(target.sessionId, proposal.operationId);
        }
        return { status: 'cancelled' };
      }
      if (planned.status !== 'ready') return { status: 'unavailable', reason: planned.reason };
      if (process.env.AETHER_ACCEPTANCE_MODE === 'fixture') {
        workflow.adoptCodingFixturePlan(proposal.taskId, planned.value, true);
      } else {
        workflow.adoptPlan(proposal.taskId, planned.value);
      }
      return { status: 'ready', taskId: proposal.taskId,
        explanation: typeof proposal.explanation === 'string' ? proposal.explanation : 'Local proposal prepared.',
        modelId: typeof proposal.modelId === 'string' ? proposal.modelId : 'unidentified-local-model' };
    } catch {
      if (!current()) return { status: 'cancelled' };
      workflow.clearPlan();
      return { status: 'unavailable', reason: 'coding_proposal_failed' };
    } finally {
      if (activeCodingProposals.get(senderId) === proposalController) {
        activeCodingProposals.delete(senderId);
      }
    }
  });
  ipcMain.handle('desktop:coding-cancel-proposal', (event) => {
    validateInvokeFor(event, 'desktop:coding-cancel-proposal');
    const controller = activeCodingProposals.get(event.sender.id);
    if (!controller) return { status: 'no_active_proposal' };
    controller.abort();
    return { status: 'cancellation_requested' };
  });
  ipcMain.handle('desktop:review-preview', async (event) => {
    validateInvokeFor(event, 'desktop:review-preview');
    return reviewProvider.getReview();
  });
  ipcMain.handle('desktop:record-review-outcome', async (event, rawRequest: unknown) => {
    validateInvokeFor(event, 'desktop:record-review-outcome');
    const request = parseReviewOutcomeRequest(rawRequest);
    return reviewProvider.recordOutcome(request);
  });
  // The renderer supplies no arguments and chooses nothing: the task comes
  // from trusted main-process configuration, and the approval itself is the
  // native dialog above. The result is a bounded summary (no nonce, no
  // signature, no binding crosses this boundary).
  ipcMain.handle('desktop:live-approve', async (event) => {
    validateInvokeFor(event, 'desktop:live-approve');
    return liveApprovalProvider.approveAndExecute();
  });
  // CP7 Phase 3 verification surface. The renderer receives bounded
  // summaries and may only *request* the trusted approval flow with a
  // task identity; bindings, nonces and signatures never cross IPC.
  const phase3TaskId = (raw: unknown): string => {
    if (typeof raw !== 'string' || !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(raw)) {
      throw new Error('malformed phase3 task identity');
    }
    return raw;
  };
  ipcMain.handle('desktop:phase3-state', async (event) => {
    validateInvokeFor(event, 'desktop:phase3-state');
    const state = await phase3Provider.getState();
    if (state.status === 'unavailable') {
      // Backend disconnect/unavailability invalidates any handoff.
      projectContextHandoff.cancel();
    }
    return state;
  });
  ipcMain.handle('desktop:phase3-lifecycle', async (event) => {
    validateInvokeFor(event, 'desktop:phase3-lifecycle');
    return phase3Provider.getLifecycle();
  });
  ipcMain.handle('desktop:phase3-set-privacy', async (event, raw: unknown) => {
    validateInvokeFor(event, 'desktop:phase3-set-privacy');
    const item = raw as { optedIn?: unknown; mode?: unknown; paused?: unknown } | null;
    if (!item || typeof item !== 'object'
      || typeof item.optedIn !== 'boolean' || typeof item.paused !== 'boolean'
      || typeof item.mode !== 'string' || !['off', 'metadata_only', 'active_app_only', 'workspace_context', 'content_on_demand'].includes(item.mode)) {
      throw new Error('malformed phase3 privacy request');
    }
    return phase3Provider.setPrivacy({ optedIn: item.optedIn, mode: item.mode, paused: item.paused });
  });
  ipcMain.handle('desktop:phase3-search-apps', async (event, raw: unknown) => {
    validateInvokeFor(event, 'desktop:phase3-search-apps');
    if (typeof raw !== 'string' || raw.length > 256) throw new Error('malformed phase3 query');
    return phase3Provider.searchApps(raw);
  });
  // C2 focus handoff: the one-shot owner authorization is
  // established HERE, in the trusted main process - renderer IPC
  // sender validation alone is never proof of owner intent. Arming
  // requires a successful backend arm; a completion attempt is
  // admitted only while main's own handoff is live, and consumes
  // it. The backend still requires actual fresh Explorer evidence
  // captured from a verified foreground change.
  const projectContextHandoff = new ProjectContextHandoff();
  ipcMain.handle('desktop:phase3-arm-project-context', async (event) => {
    validateInvokeFor(event, 'desktop:phase3-arm-project-context');
    // Sender validation alone NEVER arms collection: the owner
    // must first confirm, in this native main-process dialog, the
    // bounded one-shot scope. Declining (or having no window to
    // confirm in) means zero backend arm calls.
    return establishProjectContextArm({
      confirm: async () => {
        if (!mainWindow || mainWindow.isDestroyed()) return false;
        const result = await dialog.showMessageBox(mainWindow, {
          type: 'warning',
          buttons: ['Cancel', 'Begin 60-second Explorer check'],
          defaultId: 0,
          cancelId: 0,
          title: 'AETHER — Explorer project check',
          message: 'Begin a one-shot Explorer project check?',
          detail: [
            'If you proceed, switch to the Explorer window showing the registered',
            'synthetic project folder within 60 seconds. AETHER remembers only',
            'that one foreground Explorer folder, only long enough to compare it',
            'with the registered synthetic workspace.',
            '',
            'Nothing is collected from any other window, state refreshes never',
            'read Explorer folders, and out-of-scope folders are discarded -',
            'never retained or shown. The attempt expires after 60 seconds and',
            'can be cancelled at any time.',
          ].join('\n'),
        });
        return result.response === 1;
      },
      armBackend: () => phase3Provider.armProjectContext(),
      handoff: projectContextHandoff,
      now: () => Date.now(),
    });
  });
  ipcMain.handle('desktop:phase3-check-project-context', async (event) => {
    validateInvokeFor(event, 'desktop:phase3-check-project-context');
    if (!projectContextHandoff.consume(Date.now())) {
      // No live main-established handoff: refuse without touching
      // the backend - a renderer click can never self-authorize.
      return {
        status: 'unavailable', reason: 'explorer_evidence_unavailable',
        projects: [], capturedAtMs: null, generation: null,
      };
    }
    return phase3Provider.checkProjectContext();
  });
  ipcMain.handle('desktop:phase3-cancel-project-context', async (event) => {
    validateInvokeFor(event, 'desktop:phase3-cancel-project-context');
    projectContextHandoff.cancel();
    return phase3Provider.cancelProjectContext();
  });
  ipcMain.handle('desktop:phase3-inspect-window', async (event, raw: unknown) => {
    validateInvokeFor(event, 'desktop:phase3-inspect-window');
    if (typeof raw !== 'string' || raw.length > 128) throw new Error('malformed phase3 window identity');
    return phase3Provider.inspectWindow(raw);
  });
  ipcMain.handle('desktop:phase3-approve-interaction', async (event, raw: unknown) => {
    validateInvokeFor(event, 'desktop:phase3-approve-interaction');
    if (typeof raw === 'string') return phase3Provider.approveFixtureInteraction(phase3TaskId(raw));
    const item = raw as { taskId?: unknown; preview?: unknown } | null;
    if (!item || typeof item !== 'object') throw new Error('malformed phase3 interaction');
    return phase3Provider.approveFixtureInteraction(phase3TaskId(item.taskId), item.preview as never);
  });
  ipcMain.handle('desktop:phase3-task', async (event, raw: unknown) => {
    validateInvokeFor(event, 'desktop:phase3-task');
    return phase3Provider.getTaskState(phase3TaskId(raw));
  });
  ipcMain.handle('desktop:phase3-pause-task', async (event, raw: unknown) => {
    validateInvokeFor(event, 'desktop:phase3-pause-task');
    return phase3Provider.pauseTask(phase3TaskId(raw));
  });
  const phase3BoundedId = (raw: unknown): string => {
    if (typeof raw !== 'string' || raw.length < 1 || raw.length > 256) {
      throw new Error('malformed phase3 identity');
    }
    return raw;
  };
  ipcMain.handle('desktop:phase3-list-windows', async (event) => {
    validateInvokeFor(event, 'desktop:phase3-list-windows');
    return phase3Provider.listWindows();
  });
  ipcMain.handle('desktop:phase3-prepare-launch', async (event, raw: unknown) => {
    validateInvokeFor(event, 'desktop:phase3-prepare-launch');
    return phase3Provider.prepareLaunch(phase3BoundedId(raw));
  });
  ipcMain.handle('desktop:phase3-prepare-activation', async (event, raw: unknown) => {
    validateInvokeFor(event, 'desktop:phase3-prepare-activation');
    return phase3Provider.prepareActivation(phase3BoundedId(raw));
  });
  ipcMain.handle('desktop:phase3-prepare-fixture', async (event, raw: unknown) => {
    validateInvokeFor(event, 'desktop:phase3-prepare-fixture');
    return phase3Provider.prepareFixture(phase3BoundedId(raw));
  });
  ipcMain.handle('desktop:phase3-approve-operation', async (event, raw: unknown) => {
    validateInvokeFor(event, 'desktop:phase3-approve-operation');
    const item = raw as { taskId?: unknown; effect?: unknown; preview?: unknown } | null;
    if (!item || typeof item !== 'object' || (item.effect !== 'app.launch' && item.effect !== 'window.activate')) {
      throw new Error('malformed phase3 operation');
    }
    return phase3Provider.approveOperation(
      phase3TaskId(item.taskId), item.effect,
      item.preview as never,
    );
  });
  ipcMain.handle('desktop:phase3-receipt', async (event, raw: unknown) => {
    validateInvokeFor(event, 'desktop:phase3-receipt');
    return phase3Provider.getReceipt(phase3TaskId(raw));
  });
  ipcMain.handle('desktop:phase3-cancel-task', async (event, raw: unknown) => {
    validateInvokeFor(event, 'desktop:phase3-cancel-task');
    return phase3Provider.cancelTask(phase3TaskId(raw));
  });
  ipcMain.handle('desktop:phase3-resume-task', async (event, raw: unknown) => {
    validateInvokeFor(event, 'desktop:phase3-resume-task');
    return phase3Provider.resumeTask(phase3TaskId(raw));
  });
  // Controlled project registration (P3-23): the directory is chosen
  // in this main-process dialog and confirmed natively; the renderer
  // never supplies an authoritative filesystem path. Registration
  // grants detection metadata only (no file read/search/open/edit).
  ipcMain.handle('desktop:phase3-register-project', async (event) => {
    validateInvokeFor(event, 'desktop:phase3-register-project');
    if (!mainWindow) return { status: 'unavailable', reason: 'window_unavailable' };
    const picked = await dialog.showOpenDialog(mainWindow, {
      title: 'Choose the synthetic project directory',
      properties: ['openDirectory'],
    });
    if (picked.canceled || picked.filePaths.length !== 1) {
      return { status: 'unavailable', reason: 'selection_cancelled' };
    }
    const directory = picked.filePaths[0]!;
    const granted = await dialog.showMessageBox(mainWindow, {
      type: 'warning',
      buttons: ['Cancel', 'Register project'],
      defaultId: 0,
      cancelId: 0,
      noLink: true,
      title: 'Register project for detection',
      message: `Allow AETHER to use this directory only as current-project detection context:\n\n${directory}`,
      detail: 'Detection metadata only: this enables no file reading, searching, opening or editing, and applies to this session only.',
    });
    if (granted.response !== 1) return { status: 'unavailable', reason: 'registration_declined' };
    try {
      return await phase3Provider.registerProject(directory);
    } catch {
      return { status: 'unavailable', reason: 'registration_failed' };
    }
  });
  // FI-02 workflow steps. The renderer requests operations; main owns
  // every identity. Project registration additionally requires a native
  // confirmation naming the directory — that dialog *is* the explicit
  // user authorization for the bounded capability scope.
  ipcMain.handle('desktop:workflow-select-project', async (event) => {
    validateInvokeFor(event, 'desktop:workflow-select-project');
    if (metadataOnly) return registerSyntheticWorkspace();
    if (!mainWindow) return { status: 'unavailable', reason: 'window_unavailable' };
    const picked = await dialog.showOpenDialog(mainWindow, {
      title: 'Choose a project directory',
      properties: ['openDirectory'],
    });
    if (picked.canceled || picked.filePaths.length !== 1) {
      return { status: 'unavailable', reason: 'selection_cancelled' };
    }
    const directory = picked.filePaths[0]!;
    const granted = await dialog.showMessageBox(mainWindow, {
      type: 'warning',
      buttons: ['Cancel', 'Grant project access'],
      defaultId: 0,
      cancelId: 0,
      noLink: true,
      title: 'Grant project access',
      message: `Allow AETHER to inspect, read, search and — only after exact-preview approval — edit files in:\n\n${directory}`,
      detail: 'Access is limited to this directory and this session. It is never broadened or silently restored after a restart.',
    });
    if (granted.response !== 1) return { status: 'unavailable', reason: 'registration_declined' };
    try {
      const project = await workflow.registerProject(directory);
      workflowProjectPath = directory;
      return { status: 'ready', project };
    } catch {
      return { status: 'unavailable', reason: 'registration_failed' };
    }
  });
  ipcMain.handle('desktop:workflow-open-file', async (event, relativePath: unknown) => {
    validateInvokeFor(event, 'desktop:workflow-open-file');
    if (typeof relativePath !== 'string' || !relativePath || relativePath.length > 512) {
      return { status: 'unavailable', reason: 'invalid_path' };
    }
    try {
      return await workflow.openFile(relativePath);
    } catch (error) {
      return { status: 'unavailable', reason: workflowFailureReason(error, 'open_failed') };
    }
  });
  ipcMain.handle('desktop:workflow-prepare-edit', async (event, find: unknown, replace: unknown) => {
    validateInvokeFor(event, 'desktop:workflow-prepare-edit');
    if (typeof find !== 'string' || typeof replace !== 'string' || find.length > 4096 || replace.length > 4096) {
      return { status: 'unavailable', reason: 'invalid_edit' };
    }
    try {
      return await workflow.prepareEdit(find, replace);
    } catch (error) {
      return { status: 'unavailable', reason: workflowFailureReason(error, 'prepare_failed') };
    }
  });
  ipcMain.handle('desktop:workflow-prepare-undo', async (event, receiptId: unknown) => {
    validateInvokeFor(event, 'desktop:workflow-prepare-undo');
    if (typeof receiptId !== 'string' || !UUID.test(receiptId)) {
      return { status: 'unavailable', reason: 'invalid_receipt' };
    }
    try {
      return await workflow.prepareUndo(receiptId);
    } catch (error) {
      return { status: 'unavailable', reason: workflowFailureReason(error, 'prepare_failed') };
    }
  });
  ipcMain.handle('desktop:workflow-receipt', async (event, receiptId: unknown) => {
    validateInvokeFor(event, 'desktop:workflow-receipt');
    if (typeof receiptId !== 'string' || !UUID.test(receiptId)) {
      return { status: 'unavailable', message: 'invalid_receipt' };
    }
    try {
      return parseEditReceipt(await backend.liveGetReceipt(receiptId));
    } catch {
      return { status: 'unavailable', message: 'receipt_unavailable' };
    }
  });
  ipcMain.handle('desktop:workflow-search', async (event, query: unknown) => {
    validateInvokeFor(event, 'desktop:workflow-search');
    if (typeof query !== 'string' || !query || query.length > 512) {
      return { status: 'unavailable', reason: 'invalid_query' };
    }
    try {
      return await workflow.searchProject(query);
    } catch (error) {
      return { status: 'unavailable', reason: workflowFailureReason(error, 'search_failed') };
    }
  });
  ipcMain.handle('desktop:workflow-open-folder', async (event) => {
    validateInvokeFor(event, 'desktop:workflow-open-folder');
    try {
      return await workflow.openProjectFolder();
    } catch (error) {
      return { status: 'unavailable', reason: workflowFailureReason(error, 'open_failed') };
    }
  });
  ipcMain.handle('desktop:workflow-state', (event) => {
    validateInvokeFor(event, 'desktop:workflow-state');
    return workflow.state();
  });

  // Phase 5: voice + ambient surface.  Sender identity is validated per
  // window ROLE against the exact file each window actually loads: the
  // ambient surface (ambient.html) on its own identity, restricted to the
  // ambient allowlist with no approval authority; the dashboard
  // (index.html) on its own identity with the channel's focus class from
  // security.ts.  Cross-role, wrong-URL, wrong-frame and unauthorized
  // senders all fail closed.
  voiceDesktop = createVoiceDesktop({
    validateInvoke: (event, channel) => {
      const role = verifyRoleSpecificSender({
        ambientWindow: ambientBrowserWindow,
        dashboardWindow: mainWindow,
        ambientFile: AMBIENT_FILE,
        dashboardFile: RENDERER_FILE,
        ambientMayUse,
      }, event.sender, event.senderFrame ?? undefined, channel);
      if (role === 'dashboard') validateMetadataGates(channel);
    },
    metadataOnly,
    backendRequest: (kind, payload) => backend.voiceRequest(kind, payload),
    broadcast: (payload) => {
      for (const target of [ambientBrowserWindow, mainWindow]) {
        if (target && !target.isDestroyed()) target.webContents.send('desktop:voice-events', payload);
      }
    },
    registrar: voiceShortcutRegistrar,
    createAmbientShell: (options) => {
      const window = new BrowserWindow({
        width: 480,
        height: 560,
        show: options.show,
        frame: options.frame,
        skipTaskbar: options.skipTaskbar,
        alwaysOnTop: options.alwaysOnTop,
        focusable: options.focusable,
        webPreferences: {
          preload: AMBIENT_PRELOAD_FILE,
          sandbox: true,
          contextIsolation: true,
          nodeIntegration: false,
          webSecurity: true,
          allowRunningInsecureContent: false,
          webviewTag: false,
          spellcheck: false,
        },
      });
      ambientBrowserWindow = window;
      const trustedUrl = pathToFileURL(AMBIENT_FILE).href;
      void window.loadFile(AMBIENT_FILE);
      window.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
      window.webContents.on('will-navigate', (event, target) => {
        if (target !== trustedUrl) event.preventDefault();
      });
      window.webContents.on('will-attach-webview', (event) => event.preventDefault());
      window.on('closed', () => { ambientBrowserWindow = undefined; });
      const shell: AmbientShell = {
        show: () => window.show(),
        present: () => {
          // P5-N01: transient raise + focus on explicit summon - visible and
          // usable above the dashboard, without permanent always-on-top.
          window.setAlwaysOnTop(true);
          window.show();
          window.moveTop();
          window.focus();
          window.setAlwaysOnTop(false);
        },
        hide: () => window.hide(),
        destroy: () => window.destroy(),
        setIgnoreMouseEvents: (ignore) => window.setIgnoreMouseEvents(ignore),
        isDestroyed: () => window.isDestroyed(),
      };
      return shell;
    },
  });
}

function createWindow(): void {
  mainWindow = new BrowserWindow({
    width: 1120,
    height: 800,
    minWidth: 720,
    minHeight: 600,
    show: false,
    webPreferences: {
      preload: PRELOAD_FILE,
      sandbox: true,
      contextIsolation: true,
      nodeIntegration: false,
      webSecurity: true,
      allowRunningInsecureContent: false,
      webviewTag: false,
      spellcheck: false,
    },
  });
  const trustedUrl = pathToFileURL(RENDERER_FILE).href;
  mainWindow.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
  mainWindow.webContents.on('will-navigate', (event, target) => {
    navigationEpoch += 1;
    liveApprovalProvider.invalidateOutstanding();
    approvalConfirmer.cancelOutstanding();
    if (target !== trustedUrl) event.preventDefault();
  });
  mainWindow.webContents.on('will-attach-webview', (event) => event.preventDefault());
  mainWindow.webContents.on('render-process-gone', () => { void backend.stop(); });
  mainWindow.once('ready-to-show', () => mainWindow?.show());
  mainWindow.on('closed', () => {
    navigationEpoch += 1;
    liveApprovalProvider.invalidateOutstanding();
    approvalConfirmer.cancelOutstanding();
    mainWindow = undefined;
  });
  void mainWindow.loadFile(RENDERER_FILE);
}

async function shutdown(): Promise<void> {
  liveApprovalProvider.invalidateOutstanding();
  approvalConfirmer.cancelOutstanding();
  for (const [code, timer] of pairingClipboardTimers) {
    clearTimeout(timer);
    await clearIfMatching(clipboard, code);
  }
  pairingClipboardTimers.clear();
  voiceDesktop?.shutdown();
  if (native04 && observedBackend) {
    const outcome = await observeBackendShutdown(observedBackend, () => backend.stop(), 30_000);
    try {
      native04.writeEvidence('backend-exit', {
        schema: 'wp03-backend-exit/1', ...native04.sessionBinding(observedBackend), ...outcome,
      });
    } catch {
      if (outcome.stopCompleted) app.exit(1);
      return;
    }
    if (outcome.stopCompleted) app.exit(outcome.method === 'normal_exit' && outcome.shutdownAcknowledged ? 0 : 1);
    return;
  }
  // WP12: quitting releases owned resources — tray, shortcuts, ambient
  // windows (voiceDesktop.shutdown) and the backend process.
  if (tray) {
    tray.destroy();
    tray = null;
  }
  await backend.stop();
  app.exit(0);
}

// Set paths before Chromium creates its default session or renderer storage.
try {
  native04 = Native04Campaign.fromEnvironment(process.env);
  if (native04) {
    if (app.commandLine.getSwitchValue('user-data-dir') !== native04.desktopProfile) throw new Error('Invalid isolated desktop profile');
    app.setPath('userData', native04.desktopProfile);
    app.setPath('sessionData', native04.desktopProfile);
    app.disableHardwareAcceleration();
    app.commandLine.appendSwitch('disable-background-networking');
  } else {
    // Ordinary launch: an explicit --user-data-dir isolates this first-run
    // development profile from the owner's existing Electron user data,
    // before Chromium creates any renderer storage.
    const isolatedProfile = resolveIsolatedProfile(app.commandLine.getSwitchValue('user-data-dir'));
    if (isolatedProfile) {
      app.setPath('userData', isolatedProfile);
      app.setPath('sessionData', isolatedProfile);
    }
  }
} catch { app.exit(1); }

app.whenReady().then(() => {
  // Deny-by-default is preserved WITHOUT exception (WP3): capture runs
  // natively in the Python voice service bound to the authenticated backend
  // voice session, so Chromium receives no media permission at all — the
  // consent-gated Chromium exception was deliberately removed.  A microphone
  // setting never grants unrelated permissions.
  session.defaultSession.setPermissionRequestHandler((webContents, permission, callback, details) => {
    const mediaType = (details as { mediaType?: string }).mediaType;
    const decision = voiceDesktop?.mediaPolicy.decide({
      webContentsId: webContents.id,
      permission,
      origin: details.requestingUrl ? new URL(details.requestingUrl).origin : '',
      mediaType: mediaType === 'audio' || mediaType === 'video' ? mediaType : 'unknown',
    }) ?? 'deny';
    callback(decision === 'allow');
  });
  session.defaultSession.setPermissionCheckHandler((webContents, permission) => {
    // WP3: the check handler validates the WebContents identity instead of
    // ignoring it, and still denies — Chromium holds no capture permission
    // (native capture lives in the Python voice service).
    return (
      (voiceDesktop?.mediaPolicy.check(permission, {
        webContentsId: webContents?.id ?? -1,
      }) ?? 'deny') === 'allow'
    );
  });
  session.defaultSession.webRequest.onHeadersReceived((details, callback) => {
    callback({ responseHeaders: { ...details.responseHeaders, 'Content-Security-Policy': [CSP] } });
  });
  registerIpc();
  createWindow();
  createTray();
  if (native04) {
    const campaign = native04;
    const offlineMonitor = setInterval(() => {
      try { campaign.assertOffline(); }
      catch { if (!shuttingDown) app.quit(); }
    }, 1000);
    offlineMonitor.unref();
    app.once('before-quit', () => clearInterval(offlineMonitor));
  }
  void (async () => {
    await backend.start();
    if (!native04 || shuttingDown) return;
    const observed = backend.observeReadySession();
    await backend.ping();
    native04.assertOffline();
    if (!observed?.isReady() || shuttingDown) return;
    native04.writeEvidence('desktop-startup', {
      schema: 'wp03-desktop-startup/1', ...native04.sessionBinding(observed),
      authenticated: true, syntheticPing: true, profile: app.getPath('userData'), at: new Date().toISOString(),
    });
    observedBackend = observed;
  })().catch(() => { /* no Native-04 startup evidence or authorization on failure */ });
  app.on('activate', () => { if (BrowserWindow.getAllWindows().length === 0) createWindow(); });
});

app.on('before-quit', (event) => {
  event.preventDefault();
  if (shuttingDown) return;
  shuttingDown = true;
  void shutdown();
});

app.on('window-all-closed', () => {
  // Hiding is not exit (WP7): while the Ghost tray exists the application
  // stays resident with no windows.  Without a tray there is no way back,
  // so the legacy quit behaviour applies.  Explicit Quit always quits.
  if (!tray && process.platform !== 'darwin') app.quit();
});

process.on('SIGINT', () => { void backend.stop().finally(() => app.exit(130)); });
process.on('SIGTERM', () => { void backend.stop().finally(() => app.exit(143)); });
process.on('exit', () => { /* best effort only; stdin EOF is the child-side parent-death signal */ });
