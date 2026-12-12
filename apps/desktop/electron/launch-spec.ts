/**
 * The trusted backend launch specification (WP03 CP15, part A).
 *
 * This resolver was previously private to `main.ts`, which meant the launch
 * contract could only be exercised by launching the whole application. The
 * CP14 metadata-only tests spawned the backend directly with an environment
 * they constructed themselves, so they proved what the *backend* does with a
 * correct environment - not what the *application* actually passes it.
 *
 * It is now a pure function of an explicit context. There is no `process.env`
 * read and no `app.getPath()` call inside: those are injected. A test can
 * therefore exercise the real production resolver and spawn the real backend
 * with the spec it produces, which is the only way to test this contract.
 *
 * The context is deliberately not the ambient environment. A resolver that
 * reads `process.env` directly is a resolver whose behaviour depends on
 * whatever the launching shell happened to export.
 */

import { isAbsolute, join, resolve } from 'node:path';

import type { BackendLaunchSpec } from './backend-client';

/** Environment variable the backend reads to enter metadata-only mode. */
export const METADATA_ONLY_ENV = 'AETHER_METADATA_ONLY_LAUNCH';

/**
 * The metadata-only campaign namespace.
 *
 * Must match `METADATA_ONLY_MARKER` in `backend/aether/channel/app_storage.py`.
 * Deliberately distinct from the fixture marker (`AETHER-Phase2-Fixture-`):
 * fixture storage carries mutation authority through `ActivationScope`, and
 * the backend refuses a metadata-only launch configured with it.
 */
export const METADATA_ONLY_MARKER = 'AETHER-Phase2-MetadataOnly-';

/** The fixture namespace. Present here only so it can be refused. */
export const FIXTURE_MARKER = 'AETHER-Phase2-Fixture-';

/**
 * Variables that carry authority or select a different storage universe.
 *
 * A metadata-only launch must not inherit any of them. This is checked in the
 * main process as well as in the backend: the backend check is the authority,
 * but a launch that reaches it with one of these set has already made a
 * mistake that is worth failing at the source.
 */
export const CONFLICTING_AUTHORITY_ENV = [
  'AETHER_ACCEPTANCE_MODE',
  'AETHER_FIXTURE_DB',
  'AETHER_PHASE3_AUTHORIZATION',
  'AETHER_GIT_EXECUTABLE',
  'AETHER_REVIEW_DB',
  'AETHER_REVIEW_NARRATIVE',
  'AETHER_REVIEW_DEV_SEED',
] as const;

export interface LaunchSpecContext {
  /** True when installed (app.isPackaged); false for a development launch. */
  packaged: boolean;
  /** `process.resourcesPath`, used for the packaged backend location. */
  resourcesPath: string;
  /** The application root (`app.getAppPath()`). */
  appRoot: string;
  /** The per-user application-data directory (`app.getPath('userData')`). */
  userDataPath: string;
  platform: NodeJS.Platform;
  /** The main-process environment. Read, never mutated. */
  env: Record<string, string | undefined>;
}

/**
 * True when the main-process environment asks for a metadata-only launch.
 *
 * Presence, not truthiness: the backend treats `AETHER_METADATA_ONLY_LAUNCH=0`
 * as a request for the safe mode rather than as "off", and this must agree with
 * it. Two processes disagreeing about whether a launch is metadata-only is
 * precisely the failure this checkpoint exists to remove.
 */
export function metadataOnlyRequested(env: Record<string, string | undefined>): boolean {
  return METADATA_ONLY_ENV in env;
}

function metadataOnlyDbPath(env: Record<string, string | undefined>): string {
  const configured = env.AETHER_APP_DB;
  if (typeof configured !== 'string' || configured.length === 0) {
    throw new Error('metadata-only launch requires an explicit absolute application database');
  }
  if (!isAbsolute(configured)) {
    throw new Error('metadata-only application database must be an absolute path');
  }
  const absolute = resolve(configured);
  // Reject the fixture namespace here too. The backend refuses it, but the
  // launch must not construct a spec it knows will be refused, and the failure
  // should name the actual mistake.
  const parts = absolute.split(/[\\/]+/);
  if (parts.some((part) => part.startsWith(FIXTURE_MARKER))) {
    throw new Error('metadata-only launch must not use acceptance-fixture storage');
  }
  if (!parts.some((part) => part.startsWith(METADATA_ONLY_MARKER))) {
    throw new Error(
      'metadata-only application database must live under an ' +
        `${METADATA_ONLY_MARKER}* campaign root`,
    );
  }
  return absolute;
}

/**
 * Build the metadata-only environment.
 *
 * Only the marker and the isolated database path are forwarded. The marker is
 * forwarded as the exact string the operator supplied, so a value the backend
 * would reject cannot be normalised into one it accepts.
 */
function metadataOnlyEnvironment(
  base: NodeJS.ProcessEnv,
  env: Record<string, string | undefined>,
): NodeJS.ProcessEnv {
  const conflicting = CONFLICTING_AUTHORITY_ENV.filter((name) => {
    const value = env[name];
    return typeof value === 'string' && value.length > 0;
  });
  if (conflicting.length > 0) {
    throw new Error(
      'metadata-only launch refuses authority-bearing configuration: ' +
        conflicting.slice().sort().join(', '),
    );
  }
  const marker = env[METADATA_ONLY_ENV];
  if (typeof marker !== 'string' || marker.length === 0) {
    // `AETHER_METADATA_ONLY_LAUNCH=` with an empty value still requests the
    // mode (presence semantics), but forwarding an empty value would ask the
    // backend to interpret something the operator did not mean. Refuse instead
    // of inventing a value.
    throw new Error('metadata-only launch marker must not be empty');
  }
  return {
    ...base,
    [METADATA_ONLY_ENV]: marker,
    AETHER_APP_DB: metadataOnlyDbPath(env),
  };
}

/** Build the sanitized runtime environment (PATH/system variables only). */
function baseEnvironment(context: LaunchSpecContext, executable: string): NodeJS.ProcessEnv {
  const runtimeDir = executable.slice(0, Math.max(executable.lastIndexOf('/'), executable.lastIndexOf('\\')));
  if (context.platform === 'win32') {
    const systemRoot = context.env.SystemRoot ?? 'C:\\Windows';
    return {
      SYSTEMROOT: systemRoot,
      WINDIR: systemRoot,
      PATH: `${runtimeDir};${join(systemRoot, 'System32')}`,
    };
  }
  return { PATH: `${runtimeDir}:/usr/bin:/bin`, LANG: 'C.UTF-8', LC_ALL: 'C.UTF-8' };
}

/**
 * Resolve the backend launch specification.
 *
 * Throws rather than falling back. Every throw here is a refusal to start the
 * backend at all, which is the correct response to a launch that cannot be
 * described honestly.
 */
/**
 * Typed voice runtime configuration allowlist (Phase 5, blocker 2).
 *
 * Exactly the fields the backend reads are forwarded — never arbitrary
 * variables by prefix.  Engine selections are validated against their exact
 * allowed values; paths must be absolute; manifest pins must be lowercase or
 * uppercase 64-hex digests.  An invalid configured value refuses the launch
 * (throws) instead of forwarding a lie; an absent value is simply not set.
 */
export const VOICE_ENGINE_SELECTIONS: Record<string, readonly string[]> = {
  AETHER_VOICE_MIC: ['sounddevice', 'disabled'],
  AETHER_VOICE_WAKE: ['disabled', 'energy', 'openwakeword'],
  AETHER_VOICE_VAD: ['energy', 'silero'],
  AETHER_VOICE_STT: ['whisper_cpp', 'disabled'],
  AETHER_VOICE_TTS: ['kokoro', 'piper'],
  AETHER_VOICE_OUTPUT: ['sounddevice', 'none'],
};

/** Approved asset identity prefixes: path + manifest + independently pinned SHA-256. */
export const VOICE_ASSET_PREFIXES = [
  'AETHER_VOICE_WAKE_MODEL',
  'AETHER_VOICE_SILERO_MODEL',
  'AETHER_VOICE_STT_RUNTIME',
  'AETHER_VOICE_STT_MODEL',
  'AETHER_VOICE_KOKORO_RUNTIME',
  'AETHER_VOICE_KOKORO_MODEL',
  'AETHER_VOICE_KOKORO_VOICE',
  'AETHER_VOICE_PIPER_RUNTIME',
  'AETHER_VOICE_PIPER_VOICE',
] as const;

const SHA256 = /^[a-f0-9]{64}$/i;

/**
 * Approved model runtime numerics (Phase 5 Part B executable provisioning).
 *
 * Integer settings forwarded for ordinary launches only.  The ranges match
 * the backend's validated ``RuntimeSettings`` contract exactly
 * (``AETHER_GPU_LAYERS`` 0-256, ``AETHER_CONTEXT_TOKENS`` 512-4096,
 * ``AETHER_MAX_OUTPUT_TOKENS`` 1-512); an out-of-range or malformed value
 * refuses the launch instead of forwarding an unvalidated claim.
 */
export const MODEL_NUMERIC_LIMITS: Record<string, readonly [number, number]> = {
  AETHER_GPU_LAYERS: [0, 256],
  AETHER_CONTEXT_TOKENS: [512, 4096],
  AETHER_MAX_OUTPUT_TOKENS: [1, 512],
};

export function modelNumericEnvironment(
  env: Record<string, string | undefined>,
  target: NodeJS.ProcessEnv,
): void {
  for (const [name, limits] of Object.entries(MODEL_NUMERIC_LIMITS)) {
    const value = env[name];
    if (value === undefined) continue;
    const [low, high] = limits;
    if (!/^\d+$/.test(value)) throw new Error(`Invalid model numeric setting: ${name}`);
    const number = Number.parseInt(value, 10);
    if (number < low || number > high) throw new Error(`Invalid model numeric setting: ${name}`);
    target[name] = String(number);
  }
}

export function voiceRuntimeEnvironment(
  env: Record<string, string | undefined>,
  target: NodeJS.ProcessEnv,
): void {
  const root = env.AETHER_VOICE_RUNTIME_ROOT;
  if (root !== undefined) {
    if (!isAbsolute(root)) throw new Error('Invalid voice runtime root');
    target.AETHER_VOICE_RUNTIME_ROOT = resolve(root);
  }
  // Dedicated reviewed private ephemeral-WAV directory (native privacy):
  // absolute only, never a relative path.
  const sttTmpdir = env.AETHER_VOICE_STT_TMPDIR;
  if (sttTmpdir !== undefined) {
    if (!isAbsolute(sttTmpdir)) throw new Error('Invalid voice STT temporary directory');
    target.AETHER_VOICE_STT_TMPDIR = resolve(sttTmpdir);
  }
  for (const [name, allowed] of Object.entries(VOICE_ENGINE_SELECTIONS)) {
    const value = env[name];
    if (value === undefined) continue;
    if (!allowed.includes(value)) throw new Error(`Invalid voice engine selection: ${name}`);
    target[name] = value;
  }
  for (const prefix of VOICE_ASSET_PREFIXES) {
    const pathKey = `${prefix}_PATH`;
    const manifestKey = `${prefix}_MANIFEST`;
    const pinKey = `${prefix}_MANIFEST_SHA256`;
    const path = env[pathKey];
    if (path !== undefined) {
      if (!isAbsolute(path)) throw new Error(`Invalid voice asset path: ${pathKey}`);
      target[pathKey] = resolve(path);
    }
    const manifest = env[manifestKey];
    if (manifest !== undefined) {
      if (!isAbsolute(manifest)) throw new Error(`Invalid voice manifest path: ${manifestKey}`);
      target[manifestKey] = resolve(manifest);
    }
    const pin = env[pinKey];
    if (pin !== undefined) {
      if (!SHA256.test(pin)) throw new Error(`Invalid voice manifest pin: ${pinKey}`);
      target[pinKey] = pin.toLowerCase();
    }
  }
}

export function resolveBackendLaunchSpec(context: LaunchSpecContext): BackendLaunchSpec {
  const { packaged, env } = context;
  const executable = packaged
    ? join(context.resourcesPath, 'backend', context.platform === 'win32' ? 'python.exe' : 'python')
    : env.AETHER_DEV_PYTHON;
  if (!executable || !isAbsolute(executable)) throw new Error('Backend runtime is not configured');
  const absoluteExecutable = resolve(executable);

  const backendRoot = packaged
    ? join(context.resourcesPath, 'backend')
    : resolve(join(context.appRoot, '..', '..', 'backend'));

  const base = baseEnvironment(context, absoluteExecutable);
  const metadataOnly = metadataOnlyRequested(env);

  // A metadata-only launch is a third mode, not a variant of the other two.
  // It must not be able to reach fixture activation (which holds mutation
  // authority) or the ordinary application store (which belongs to the owner).
  const acceptanceFixture = env.AETHER_ACCEPTANCE_MODE === 'fixture';
  if (metadataOnly && acceptanceFixture) {
    throw new Error('metadata-only launch must not also request acceptance-fixture activation');
  }

  const spec: BackendLaunchSpec = {
    executable: absoluteExecutable,
    args: [
      '-P', '-I', '-B', '-u', '-m',
      'aether.channel.service',
    ],
    // cwd is inert for imports under -P (kept only for deterministic diagnostics).
    cwd: backendRoot,
    env: base,
  };

  if (metadataOnly) {
    spec.env = metadataOnlyEnvironment(base, env);
    if (env.AETHER_WP03_LAUNCH_SHA256 !== undefined) {
      if (!/^[a-f0-9]{64}$/.test(env.AETHER_WP03_LAUNCH_SHA256)) throw new Error('Invalid Native-04 launch pin');
      spec.env.AETHER_WP03_LAUNCH_SHA256 = env.AETHER_WP03_LAUNCH_SHA256;
    }
    // No expectedPythonVersion forwarding in this mode: the identity record is
    // produced by the campaign harness from the interpreter it verified, and a
    // value inherited from a shell would be a claim, not a measurement.
    return spec;
  }

  // --- ordinary / controlled launches (pre-existing behaviour) -------------
  const fixtureDb = env.AETHER_FIXTURE_DB;
  if (acceptanceFixture) {
    if (!fixtureDb || !isAbsolute(fixtureDb) || !fixtureDb.includes(FIXTURE_MARKER)) {
      throw new Error('acceptance fixture storage is not explicitly configured');
    }
    spec.env.AETHER_ACCEPTANCE_MODE = 'fixture';
    spec.env.AETHER_FIXTURE_DB = resolve(fixtureDb);
    spec.env.AETHER_APP_DB = resolve(fixtureDb);
  } else {
    const appDatabasePath = (!packaged && fixtureDb && isAbsolute(fixtureDb))
      ? resolve(fixtureDb)
      : join(context.userDataPath, 'aether', 'tasks.sqlite3');
    spec.env.AETHER_APP_DB = appDatabasePath;
  }
  if (!packaged && !acceptanceFixture) {
    // Development-only, absolute-path passthroughs for the trusted review
    // source. The renderer can neither see nor influence them.
    const db = env.AETHER_REVIEW_DB;
    if (db && isAbsolute(db)) spec.env.AETHER_REVIEW_DB = db;
    const narrative = env.AETHER_REVIEW_NARRATIVE;
    if (narrative && isAbsolute(narrative)) spec.env.AETHER_REVIEW_NARRATIVE = narrative;
    if (env.AETHER_REVIEW_DEV_SEED === 'synthetic-review') {
      spec.env.AETHER_REVIEW_DEV_SEED = 'synthetic-review';
    }
  }
  // A01 controlled acceptance: only an explicit owner-set absolute
  // authorization-artifact path in the main process environment (never
  // renderer input) selects the dedicated controlled backend entry point.
  const controlledAuth = !packaged ? env.AETHER_PHASE3_AUTHORIZATION : undefined;
  const controlled = typeof controlledAuth === 'string' && isAbsolute(controlledAuth);
  if (controlled) {
    spec.env.AETHER_PHASE3_AUTHORIZATION = controlledAuth;
    delete spec.env.AETHER_APP_DB;
    spec.args = ['-P', '-I', '-B', '-u', '-m', 'aether.channel.controlled_service'];
    const gitExecutable = env.AETHER_GIT_EXECUTABLE;
    if (typeof gitExecutable === 'string' && isAbsolute(gitExecutable)) {
      spec.env.AETHER_GIT_EXECUTABLE = resolve(gitExecutable);
    }
  } else {
    // Owner-provisioned inputs only. The child independently verifies both
    // manifests and the files they bind before starting either executable.
    for (const name of [
      'AETHER_CODING_GIT_MANIFEST', 'AETHER_MODEL_ROOT',
      'AETHER_MODEL_MANIFEST', 'AETHER_LLAMA_SERVER',
    ]) {
      const value = env[name];
      if (typeof value === 'string' && isAbsolute(value)) spec.env[name] = resolve(value);
    }
    for (const name of ['AETHER_CODING_GIT_MANIFEST_SHA256', 'AETHER_CODING_MODEL_MANIFEST_SHA256']) {
      const value = env[name];
      if (typeof value === 'string' && /^[a-f0-9]{64}$/.test(value)) spec.env[name] = value;
    }
    // Voice runtime provisioning (blocker 2): typed allowlist only, and only
    // for ordinary launches.  Metadata-only, controlled-entry and
    // acceptance-fixture launches are restricted modes — they carry no voice
    // configuration and the backend refuses voice operations there anyway.
    if (!acceptanceFixture) {
      voiceRuntimeEnvironment(env, spec.env);
      modelNumericEnvironment(env, spec.env);
    }
  }

  const pythonVersion = env.AETHER_DEV_PYTHON_VERSION;
  if (!packaged && typeof pythonVersion === 'string' && PYTHON_VERSION.test(pythonVersion)) {
    spec.expectedPythonVersion = pythonVersion;
  }
  return spec;
}

const PYTHON_VERSION = /^\d+\.\d+\.\d+$/;
