import { createHash } from 'node:crypto';
import { closeSync, fstatSync, fsyncSync, lstatSync, openSync, readSync, readdirSync, realpathSync, writeFileSync } from 'node:fs';
import { networkInterfaces } from 'node:os';
import { basename, dirname, isAbsolute, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import type { BackendExitObservation, ObservedBackendSession } from './backend-client';
import type { CodingContextSession } from './coding-context';

const SHA256 = /^[a-f0-9]{64}$/;
const WORKSPACE_FILES = ['metadata.txt', 'notes.md'] as const;
const MAX_RECORD_BYTES = 256 * 1024;
const METADATA_ACK_FIELDS = ['status', 'includeSource', 'includeDiagnostics', 'observationId', 'observationRevision',
  'observationDigest', 'activeEditorUri', 'documentVersion', 'diskSha256', 'expiresAt', 'clientPort'];

function canonicalPath(path: string): string {
  return process.platform === 'win32' ? path.toLowerCase() : path;
}

function assertRealDirectory(path: string): void {
  if (!lstatSync(path).isDirectory() || canonicalPath(realpathSync.native(path)) !== canonicalPath(path)) {
    throw new Error('Native-04 requires a canonical campaign directory');
  }
}

function readBoundedFile(path: string): Buffer {
  if (!lstatSync(path).isFile() || canonicalPath(realpathSync.native(path)) !== canonicalPath(path)) {
    throw new Error('Native-04 evidence must be a canonical file');
  }
  const fd = openSync(path, 'r');
  try {
    const { size } = fstatSync(fd);
    if (size <= 0 || size > MAX_RECORD_BYTES) throw new Error('Native-04 file exceeds bounds');
    const bytes = Buffer.alloc(size + 1);
    let used = 0;
    while (used < bytes.length) {
      const n = readSync(fd, bytes, used, bytes.length - used, null);
      if (n === 0) break;
      used += n;
    }
    if (used !== size) throw new Error('Native-04 file changed during read');
    return bytes.subarray(0, size);
  } finally {
    closeSync(fd);
  }
}

function parseRecord(bytes: Buffer): Record<string, unknown> {
  const value: unknown = JSON.parse(bytes.toString('utf8').replace(/^\uFEFF/, ''));
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('Invalid Native-04 record');
  return value as Record<string, unknown>;
}

function hash(bytes: Buffer): string {
  return createHash('sha256').update(bytes).digest('hex');
}

export class Native04Campaign {
  readonly workspace: string;
  readonly desktopProfile: string;
  private readonly evidence: string;
  private readonly fileHashes = new Map<string, string>();

  constructor(
    readonly root: string,
    readonly launchContractSha256: string,
    private readonly hasExternalAddress = () => Object.values(networkInterfaces()).some((rows) => rows?.some((row) => !row.internal)),
  ) {
    if (!isAbsolute(root) || root !== resolve(root) || !basename(root).startsWith('AETHER-Phase2-MetadataOnly-') ||
        !SHA256.test(launchContractSha256)) throw new Error('Invalid Native-04 launch binding');
    this.evidence = join(root, 'evidence');
    this.workspace = join(root, 'project', 'synthetic-workspace');
    this.desktopProfile = join(root, 'electron-user-data');
    assertRealDirectory(this.evidence);
    const bytes = readBoundedFile(join(this.evidence, 'launch-contract.json'));
    if (hash(bytes) !== launchContractSha256) throw new Error('Native-04 launch contract changed');
    const contract = parseRecord(bytes);
    if (contract.schema !== 'wp03-launch-contract/1' || contract.metadataOnly !== true ||
        contract.workspace !== this.workspace || contract.fixtureDb !== join(root, 'storage', 'tasks.sqlite3') ||
        !contract.workspaceHashes || typeof contract.workspaceHashes !== 'object' ||
        Object.keys(contract.workspaceHashes).length !== WORKSPACE_FILES.length) {
      throw new Error('Invalid Native-04 workspace binding');
    }
    const hashes = contract.workspaceHashes as Record<string, unknown>;
    for (const name of WORKSPACE_FILES) {
      const value = hashes[join(this.workspace, name)];
      if (typeof value !== 'string' || !SHA256.test(value)) throw new Error('Invalid Native-04 file identity');
      this.fileHashes.set(name, value);
    }
    this.assertWorkspace();
  }

  static fromEnvironment(env: NodeJS.ProcessEnv): Native04Campaign | undefined {
    const digest = env.AETHER_WP03_LAUNCH_SHA256;
    if (digest === undefined) return undefined;
    if (env.AETHER_METADATA_ONLY_LAUNCH !== '1' || !env.AETHER_APP_DB || !isAbsolute(env.AETHER_APP_DB)) {
      throw new Error('Native-04 requires the isolated metadata-only launch');
    }
    const campaign = new Native04Campaign(dirname(dirname(env.AETHER_APP_DB)), digest);
    if (env.AETHER_APP_DB !== join(campaign.root, 'storage', 'tasks.sqlite3')) throw new Error('Invalid Native-04 database');
    campaign.assertOffline();
    return campaign;
  }

  assertOffline(): void {
    if (this.hasExternalAddress()) throw new Error('Native-04 network boundary changed');
  }

  assertWorkspace(): void {
    assertRealDirectory(this.workspace);
    // os-level path/entry bounds are also enforced in the PowerShell launcher.
    const names = readdirSync(this.workspace).sort();
    if (names.length !== WORKSPACE_FILES.length || !names.every((name, i) => name === WORKSPACE_FILES[i])) {
      throw new Error('Native-04 workspace inventory changed');
    }
    for (const [name, expected] of this.fileHashes) {
      if (hash(readBoundedFile(join(this.workspace, name))) !== expected) throw new Error('Native-04 workspace changed');
    }
  }

  sessionBinding(backend: ObservedBackendSession) {
    return {
      launchContractSha256: this.launchContractSha256,
      desktopPid: process.pid,
      backendPid: backend.backendPid,
      backendRuntimePid: backend.backendRuntimePid,
      backendInstance: backend.backendInstance,
    };
  }

  pairingGate(backend: ObservedBackendSession, now = Date.now()) {
    try {
      this.assertOffline();
      if (!backend.isReady()) return undefined;
      assertRealDirectory(this.evidence);
      if (lstatSync(join(this.evidence, 'native04-stop-attempt.json'), { throwIfNoEntry: false })) return undefined;
      if (hash(readBoundedFile(join(this.evidence, 'launch-contract.json'))) !== this.launchContractSha256) return undefined;
      const binding = this.sessionBinding(backend);
      const authorized = readBoundedFile(join(this.evidence, 'vscode-pairing-authorized.json'));
      const gate = parseRecord(authorized);
      const guiBytes = readBoundedFile(join(this.evidence, 'vscode-gui.json'));
      const gui = parseRecord(guiBytes);
      const guiReceiptSha256 = hash(guiBytes);
      const desktop = readBoundedFile(join(this.evidence, 'desktop-verified.json'));
      const verified = parseRecord(desktop);
      const guiBinding = gui.binding as Record<string, unknown> | undefined;
      const gateAt = typeof gate.at === 'string' ? Date.parse(gate.at) : NaN;
      const expiresAtMs = gateAt + 10 * 60_000;
      if (gate.schema !== 'wp03-vscode-pairing-authorized/1' || gate.guiReceiptSha256 !== guiReceiptSha256 ||
          verified.schema !== 'wp03-desktop-verified/2' || verified.launchContractSha256 !== this.launchContractSha256 ||
          typeof verified.environmentSha256 !== 'string' || !SHA256.test(verified.environmentSha256) ||
          gate.environmentSha256 !== verified.environmentSha256 || guiBinding?.environmentSha256 !== gate.environmentSha256 ||
          gate.desktopVerificationSha256 !== hash(desktop) || guiBinding.desktopVerificationSha256 !== gate.desktopVerificationSha256 ||
          !Object.entries(binding).every(([key, value]) => gate[key] === value) ||
          gate.workspace !== this.workspace || gate.processId !== gui.processId ||
          typeof gui.at !== 'string' || !(Date.parse(gui.at) <= gateAt && gateAt <= now && now < expiresAtMs)) return undefined;
      if (gui.schema !== 'wp03-vscode-gui/1' || gui.status !== 'ready' || gui.workspace !== this.workspace ||
          !Object.entries(binding).every(([key, value]) => gui[key] === value) ||
          typeof gui.processId !== 'number' || !Number.isInteger(gui.processId) || gui.processId <= 0 || gui.processId > 0x7fffffff ||
          typeof gui.processSha256 !== 'string' || gui.processSha256 !== hash(readBoundedFile(join(this.evidence, 'vscode-gui-process.json'))) ||
          typeof gui.installReceiptSha256 !== 'string' || !SHA256.test(gui.installReceiptSha256) ||
          gui.installReceiptSha256 !== hash(readBoundedFile(join(this.evidence, 'vscode-install.json')))) return undefined;
      // Signal 0 only checks existence. The authorization and metadata stages
      // independently verify executable, creation time, argv and TCP ownership.
      process.kill(gui.processId, 0);
      this.assertWorkspace();
      return { guiReceiptSha256, authorizationSha256: hash(authorized), expiresAtMs };
    } catch {
      return undefined;
    }
  }

  matchesObservation(target: CodingContextSession, now = Date.now()): boolean {
    if (target.roots.length !== 1 || target.roots[0].alias !== 'synthetic-workspace' ||
        canonicalPath(target.roots[0].path) !== canonicalPath(this.workspace) ||
        !target.expiresAt || !(Date.parse(target.expiresAt) > now)) return false;
    try {
      const editor = fileURLToPath(target.activeEditorUri);
      const expected = this.fileHashes.get(basename(editor));
      return expected !== undefined && canonicalPath(editor) === canonicalPath(join(this.workspace, basename(editor))) &&
        target.diskSha256 === expected && target.bufferSha256 === expected;
    } catch {
      return false;
    }
  }

  writeEvidence(name: 'desktop-startup' | 'metadata-ack' | 'backend-exit', body: object): void {
    assertRealDirectory(this.evidence);
    const fd = openSync(join(this.evidence, `${name}.json`), 'wx');
    try {
      writeFileSync(fd, `${JSON.stringify(body)}\n`, 'utf8');
      fsyncSync(fd);
    } finally {
      closeSync(fd);
    }
  }
}

export function metadataAcknowledgement(value: unknown, target: CodingContextSession) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return undefined;
  const ack = value as Record<string, unknown>;
  if (Object.keys(ack).length !== METADATA_ACK_FIELDS.length || !METADATA_ACK_FIELDS.every((key) => Object.hasOwn(ack, key)) ||
      ack.status !== 'authorized' || ack.includeSource !== false || ack.includeDiagnostics !== false ||
      typeof ack.observationId !== 'string' || !/^[a-f0-9]{32}$/.test(ack.observationId) ||
      ack.observationId === target.observationId || ack.observationRevision !== target.observationRevision + 1 ||
      typeof ack.observationDigest !== 'string' || !SHA256.test(ack.observationDigest) ||
      ack.activeEditorUri !== target.activeEditorUri || ack.documentVersion !== target.documentVersion ||
      ack.diskSha256 !== target.diskSha256 || !target.expiresAt || typeof ack.expiresAt !== 'string' ||
      !(Date.parse(ack.expiresAt) > Date.now() && Date.parse(ack.expiresAt) <= Date.parse(target.expiresAt)) ||
      typeof ack.clientPort !== 'number' || !Number.isInteger(ack.clientPort) ||
      ack.clientPort < 1 || ack.clientPort > 65535) return undefined;
  return {
    observationId: ack.observationId, observationRevision: ack.observationRevision, observationDigest: ack.observationDigest,
    clientPort: ack.clientPort, documentVersion: target.documentVersion, expiresAt: new Date(ack.expiresAt).toISOString(),
  };
}

export function metadataRegistration(value: unknown) {
  if (!value || typeof value !== 'object') return undefined;
  const record = value as { rootId?: unknown; alias?: unknown; deferredRecovery?: Record<string, unknown> };
  const recovery = record.deferredRecovery;
  if (record.alias !== 'synthetic-workspace' || typeof record.rootId !== 'string' ||
      !/^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/.test(record.rootId) ||
      recovery?.rootId !== record.rootId || recovery.status !== 'observation_only' || recovery.fresh !== true ||
      recovery.reconciliation !== 'not_attempted_metadata_only' || !Array.isArray(recovery.results) || recovery.results.length !== 0) {
    return undefined;
  }
  return { rootId: record.rootId, alias: record.alias };
}

export async function observeBackendShutdown(backend: ObservedBackendSession, stop: () => Promise<void>, timeoutMs: number) {
  const quitAt = new Date().toISOString();
  const readyAtQuit = backend.isReady();
  const before = backend.termination();
  let timer: NodeJS.Timeout | undefined;
  let shutdownAcknowledged = false;
  const close = async () => {
    if (readyAtQuit) shutdownAcknowledged = await backend.acknowledgeShutdown().catch(() => false);
    await stop();
    return true;
  };
  let stopCompleted: boolean;
  try {
    stopCompleted = await Promise.race([
      close().catch(() => false),
      new Promise<false>((resolveTimeout) => { timer = setTimeout(() => resolveTimeout(false), timeoutMs); }),
    ]);
  } finally {
    clearTimeout(timer);
  }
  const exit: BackendExitObservation = backend.termination();
  let method = exit.method;
  if (before.exitObserved && method !== 'internal_fallback_kill') method = 'already_absent';
  else if (method !== 'internal_fallback_kill' && (!readyAtQuit || !shutdownAcknowledged || !exit.exitObserved || exit.exitCode !== 0 || exit.signal !== null)) {
    method = 'unknown_termination';
  }
  return { quitAt, readyAtQuit, stopCompleted, shutdownAcknowledged, ...exit, method, observedMethod: exit.method };
}
