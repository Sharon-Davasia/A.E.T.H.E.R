/**
 * Test-scoped approved Git runtime provisioning (item B).
 *
 * PURPOSE.  The coding workspace inspector executes Git only from an
 * INDEPENDENTLY APPROVED runtime identity: a manifest
 * (`aether-coding-git-runtime/1`) that pins every runtime file by SHA-256,
 * plus a byte pin (the SHA-256 of the manifest itself).  Production NEVER
 * provisions this at runtime and production pins are never generated or
 * approved here.  This module exists so the test harness can build a
 * SYNTHETIC approved runtime for fixture launches only: the two seam values
 * `AETHER_CODING_GIT_MANIFEST` and `AETHER_CODING_GIT_MANIFEST_SHA256` are
 * passed through the launch spec ONLY inside test fixtures, in a sanitized
 * environment that does not inherit unrelated host authority.
 *
 * MANIFEST FORMAT (`aether-coding-git-runtime/1`, <= 65536 bytes):
 *
 *   {
 *     "schema_version": "aether-coding-git-runtime/1",
 *     "directory": "<absolute real path of the runtime directory>",
 *     "files": [
 *       { "name": "git.exe", "size_bytes": 123456, "sha256": "<64 lowercase hex>" }
 *     ]
 *   }
 *
 * RUNTIME INVENTORY RULES (enforced by `ApprovedGitRuntime.load`):
 *   - file names match ^[a-zA-Z0-9][a-zA-Z0-9._+-]{0,120}\.(?:dll|exe)$;
 *   - exactly ONE `.exe`, named `git.exe`; any siblings are `.dll`;
 *   - per-file size 1 .. 256 MiB; inventory total <= 256 MiB;
 *   - names unique case-insensitively;
 *   - manifest and directory absolute, already canonical
 *     (`resolve(strict=true) === path`, use realpath output), with no
 *     reparse/symlink components; the volume must be FIXED;
 *   - the runtime directory must neither live inside nor contain the
 *     repository under inspection.
 *
 * SOURCE SELECTION (never silent PATH trust in the production path):
 *   1. `AETHER_TEST_GIT_INSTALL` - an owner-supplied, owner-reviewed Git
 *      installation directory (explicit).  Files are copied from there.
 *   2. Otherwise the HARNESS git tooling is copied and its per-file
 *      identities are RECORDED into the manifest.  The runtime that the
 *      channel eventually executes is the staged, hash-verified copy from
 *      this inventory - never a PATH-discovered executable.  The mode is
 *      reported in `sourceMode` so runs stay honest about what was used.
 *
 * IDENTITY REVIEW PROCEDURE (owner-artifact path, e.g. genuine Windows
 * provisioning):
 *   1. Choose the Git installation to approve (example:
 *      `C:\Program Files\Git\mingw64\bin` containing `git.exe`).
 *   2. Record every file identity: `certutil -hashfile <file> SHA256` for
 *      `git.exe` and each `*.dll` beside it, and note the byte sizes.
 *   3. Compare the hashes against the vendor-published checksums for that
 *      Git for Windows release; keep the record with the acceptance log.
 *   4. Build the manifest exactly as specified above (the SHA-256 values
 *      from step 2), compute the byte pin:
 *      `certutil -hashfile <manifest> SHA256`.
 *   5. Set `AETHER_TEST_GIT_INSTALL` to that reviewed installation
 *      directory (or set `AETHER_CODING_GIT_MANIFEST` and
 *      `AETHER_CODING_GIT_MANIFEST_SHA256` directly for a hand-reviewed
 *      manifest) before running the desktop test suite.
 *
 * OWNER COMMANDS (PowerShell, from the repository root):
 *   > $env:AETHER_TEST_GIT_INSTALL = "C:\Program Files\Git\mingw64\bin"
 *   > cd apps\desktop
 *   > npm test
 *
 * Everything this module writes lives in a synthetic temp root OUTSIDE the
 * project under test and OUTSIDE the repository, per the loader's path
 * rules.
 */

import { execFileSync } from 'node:child_process';
import {
  copyFileSync,
  mkdirSync,
  mkdtempSync,
  readFileSync,
  readdirSync,
  realpathSync,
  statSync,
  writeFileSync,
} from 'node:fs';
import { tmpdir } from 'node:os';
import { isAbsolute, join, resolve } from 'node:path';
import { createHash } from 'node:crypto';

const NAME_PATTERN = /^[a-zA-Z0-9][a-zA-Z0-9._+-]{0,120}\.(?:dll|exe)$/;
const MAX_FILE_BYTES = 256 * 1024 * 1024;
const MAX_TOTAL_BYTES = 256 * 1024 * 1024;

export interface GitRuntimeInventoryEntry {
  name: string;
  size_bytes: number;
  sha256: string;
  /** Where the bytes came from (identity review record). */
  source: string;
}

export interface GitRuntimeProvision {
  manifestPath: string;
  manifestSha256: string;
  sourceMode: 'explicit-install' | 'harness-tooling';
  inventory: GitRuntimeInventoryEntry[];
  /** The exact seam values; pass ONLY through fixture launch specs. */
  env: { AETHER_CODING_GIT_MANIFEST: string; AETHER_CODING_GIT_MANIFEST_SHA256: string };
}

function sha256File(path: string): { size: number; sha256: string } {
  const bytes = readFileSync(path);
  return {
    size: bytes.length,
    sha256: createHash('sha256').update(bytes).digest('hex'),
  };
}

function harnessGitExecutable(): string {
  const fromEnv = process.env.AETHER_TEST_GIT_EXE;
  if (fromEnv && isAbsolute(fromEnv)) return fromEnv;
  const found = execFileSync(process.platform === 'win32' ? 'where' : 'which', ['git'], {
    encoding: 'utf8',
  })
    .split(/\r?\n/)
    .map((line) => line.trim())
    .find((line) => line.length > 0);
  if (!found) throw new Error('git_runtime_source_missing: no harness git tooling found');
  return resolve(found);
}

/**
 * Provision one synthetic approved Git runtime.  Idempotent per call: each
 * call creates its own inventory directory (under `provisionRoot`), so no
 * test ever shares mutable runtime state with another.
 */
export function provisionGitRuntime(options: {
  /** Synthetic root OUTSIDE the project and outside the repository. */
  provisionRoot?: string;
  /** The repository that will be inspected (path-rule checks). */
  repositoryRoot: string;
}): GitRuntimeProvision {
  const provisionRoot =
    options.provisionRoot ?? mkdtempSync(join(tmpdir(), 'AETHER-git-runtime-'));
  mkdirSync(provisionRoot, { recursive: true });
  const runtimeDir = join(provisionRoot, 'runtime');
  mkdirSync(runtimeDir, { recursive: true });

  const explicitInstall = process.env.AETHER_TEST_GIT_INSTALL;
  const sourceMode: GitRuntimeProvision['sourceMode'] =
    explicitInstall && isAbsolute(explicitInstall) ? 'explicit-install' : 'harness-tooling';

  let gitSource: string;
  const dllSources: string[] = [];
  if (sourceMode === 'explicit-install') {
    gitSource = join(explicitInstall!, process.platform === 'win32' ? 'git.exe' : 'git');
    for (const name of readdirSync(explicitInstall!)) {
      if (name.toLowerCase().endsWith('.dll')) {
        dllSources.push(join(explicitInstall!, name));
      }
    }
  } else {
    gitSource = harnessGitExecutable();
  }

  const inventory: GitRuntimeInventoryEntry[] = [];
  const stageInto = (source: string, name: string) => {
    const target = join(runtimeDir, name);
    copyFileSync(source, target);
    const { size, sha256 } = sha256File(target);
    inventory.push({ name, size_bytes: size, sha256, source });
  };
  stageInto(gitSource, 'git.exe');
  for (const dll of dllSources) {
    const name = dll.slice(dll.lastIndexOf('/') + 1).slice(dll.lastIndexOf('\\') + 1);
    stageInto(dll, name);
  }

  // Enforce the loader's inventory rules locally so failures are loud here.
  if (inventory.length === 0) throw new Error('git_runtime_inventory_empty');
  const names = new Set<string>();
  let total = 0;
  let exes = 0;
  for (const entry of inventory) {
    if (!NAME_PATTERN.test(entry.name)) throw new Error(`git_runtime_name_invalid: ${entry.name}`);
    if (names.has(entry.name.toLowerCase())) throw new Error(`git_runtime_name_duplicate: ${entry.name}`);
    names.add(entry.name.toLowerCase());
    if (entry.size_bytes < 1 || entry.size_bytes > MAX_FILE_BYTES) {
      throw new Error(`git_runtime_size_invalid: ${entry.name}`);
    }
    total += entry.size_bytes;
    if (entry.name.toLowerCase().endsWith('.exe')) {
      exes += 1;
      if (entry.name.toLowerCase() !== 'git.exe') {
        throw new Error(`git_runtime_unexpected_exe: ${entry.name}`);
      }
    }
  }
  if (exes !== 1) throw new Error('git_runtime_exe_count_invalid');
  if (total > MAX_TOTAL_BYTES) throw new Error('git_runtime_total_too_large');

  // Canonical absolute paths (realpath; no symlink components on POSIX).
  const realRuntimeDir = realpathSync(runtimeDir);
  const realProvisionRoot = realpathSync(provisionRoot);
  const repository = realpathSync(resolve(options.repositoryRoot));
  if (realRuntimeDir.startsWith(repository) || repository.startsWith(realRuntimeDir)) {
    throw new Error('git_runtime_path_rule_violation: overlaps the repository');
  }

  const manifest = {
    schema_version: 'aether-coding-git-runtime/1',
    directory: realRuntimeDir,
    files: inventory.map((entry) => ({
      name: entry.name,
      size_bytes: entry.size_bytes,
      sha256: entry.sha256,
    })),
  };
  const manifestBytes = Buffer.from(`${JSON.stringify(manifest, null, 2)}\n`, 'utf8');
  if (manifestBytes.length > 65536) throw new Error('git_runtime_manifest_too_large');
  const manifestPath = join(realProvisionRoot, 'git-runtime-manifest.json');
  writeFileSync(manifestPath, manifestBytes);
  const manifestSha256 = createHash('sha256').update(manifestBytes).digest('hex');
  const realManifestPath = realpathSync(manifestPath);

  return {
    manifestPath: realManifestPath,
    manifestSha256,
    sourceMode,
    inventory,
    env: {
      AETHER_CODING_GIT_MANIFEST: realManifestPath,
      AETHER_CODING_GIT_MANIFEST_SHA256: manifestSha256,
    },
  };
}

/** Informational record for test logs (synthetic provenance is explicit). */
export function describeProvision(provision: GitRuntimeProvision): string {
  const files = provision.inventory
    .map((entry) => `${entry.name}=${entry.sha256.slice(0, 12)} (${entry.size_bytes}B from ${entry.source})`)
    .join(', ');
  return `git-runtime provision [${provision.sourceMode}]: ${files}`;
}

/** statSync is re-exported for tests that assert staged-mode behaviour. */
export { statSync };
