/**
 * Test-scoped Git runtime PROVENANCE provisioning (item 2).
 *
 * PURPOSE.  The coding workspace inspector executes Git only from an
 * independently approved runtime identity: a manifest
 * (`aether-coding-git-runtime/1`) that pins every runtime file by SHA-256,
 * plus a byte pin (the SHA-256 of the manifest itself).  Production NEVER
 * provisions this at runtime, production pins are never generated or
 * approved here, and approved executables are never silently substituted.
 *
 * PROVENANCE (this is not operational approval).  Every provision carries an
 * explicit provenance label and the two are strictly distinguished:
 *
 *   - `owner-reviewed-manifest` / `owner-reviewed-install`: the inventory
 *     came from an INDEPENDENT REVIEW (identity review procedure below).
 *   - `synthetic-test-fixture`: an explicitly synthetic, test-only runtime
 *     assembled by the harness (Linux integration runs).  It is a fixture,
 *     NEVER an operational approval, and results obtained with it are
 *     synthetic test evidence only.
 *
 * SOURCE SELECTION.
 *   1. `AETHER_TEST_GIT_MANIFEST` + `AETHER_TEST_GIT_MANIFEST_SHA256` -
 *      an independently reviewed manifest and its reviewed digest.  The
 *      pin is VERIFIED against the manifest bytes (read-only) and passed
 *      through unchanged; nothing is copied or regenerated.
 *   2. `AETHER_TEST_GIT_INSTALL` - an explicit, owner-supplied Git runtime
 *      installation directory.  The COMPLETE runtime inventory (the actual
 *      `git.exe`/`git` executable plus every sibling `*.dll`) is copied and
 *      pinned per-file.  On Windows at least one sibling DLL is REQUIRED:
 *      a bare `cmd\git.exe` launcher directory is refused with instructions
 *      to point at the real runtime directory (e.g. `<Git>\mingw64\bin`),
 *      because the launcher is not the actual runtime executable and the
 *      DLL inventory would be incomplete.
 *   3. Windows: there is NO discovery fallback.  If neither reviewed input
 *      is configured, provisioning FAILS with the exact owner prerequisite
 *      (below).  PATH tooling is never discovered, copied or auto-pinned on
 *      Windows.
 *   4. Non-Windows ONLY: the harness git tooling may be copied as an
 *      explicitly SYNTHETIC TEST FIXTURE (`provenance:
 *      'synthetic-test-fixture'`), with per-file identities recorded.  The
 *      channel executes only the hash-verified staged copy from this
 *      inventory - never a PATH-discovered executable at runtime - but the
 *      inventory itself is labelled synthetic and is not an approval.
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
 * OWNER PROCEDURE - WINDOWS REVIEWED PROVISIONING.
 *
 * Step 1 (READ-ONLY inventory; run exactly as-is, it only reads files):
 *
 *   > $dir = "C:\Program Files\Git\mingw64\bin"
 *   > Get-ChildItem $dir -File |
 *       Where-Object { $_.Name -ieq 'git.exe' -or $_.Extension -ieq '.dll' } |
 *       Sort-Object Name |
 *       ForEach-Object {
 *         "{0}`t{1}`t{2}" -f $_.Name, $_.Length,
 *           (Get-FileHash $_.FullName -Algorithm SHA256).Hash.ToLower()
 *       }
 *
 *   Choose `$dir` as the directory that contains the ACTUAL runtime
 *   (`mingw64\bin` for Git for Windows).  `cmd\git.exe` is a launcher shim
 *   and will be refused.
 *
 * Step 2 (identity review): compare each SHA-256 against the vendor-published
 *   checksums for that Git for Windows release; confirm the listing contains
 *   `git.exe` and the complete `*.dll` set; keep the listing with the
 *   acceptance log.
 *
 * Step 3 (provisioning, either form):
 *   (a) Set `AETHER_TEST_GIT_INSTALL` to the reviewed directory, e.g.
 *       > $env:AETHER_TEST_GIT_INSTALL = "C:\Program Files\Git\mingw64\bin"
 *   (b) Or write the manifest (format above) with the reviewed SHA-256
 *       values and compute its reviewed digest:
 *       > certutil -hashfile <manifest> SHA256
 *       then set `AETHER_TEST_GIT_MANIFEST` and
 *       `AETHER_TEST_GIT_MANIFEST_SHA256`.
 *
 * Step 4: run the desktop suite (`cd apps\desktop; npm test`).  A missing
 *   reviewed input fails with `git_test_runtime_prerequisite_missing` - that
 *   is the expected honest outcome, never a silent fallback.
 *
 * Everything this module writes lives in a synthetic temp root OUTSIDE the
 * project under test and OUTSIDE the repository, per the loader's path
 * rules.  The two seam values `AETHER_CODING_GIT_MANIFEST` and
 * `AETHER_CODING_GIT_MANIFEST_SHA256` are passed through the launch spec
 * ONLY inside test fixtures, in a sanitized environment.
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
import { basename, isAbsolute, join, resolve } from 'node:path';
import { createHash } from 'node:crypto';

const NAME_PATTERN = /^[a-zA-Z0-9][a-zA-Z0-9._+-]{0,120}\.(?:dll|exe)$/;
const MAX_FILE_BYTES = 256 * 1024 * 1024;
const MAX_TOTAL_BYTES = 256 * 1024 * 1024;

export type GitRuntimeProvenance =
  | 'owner-reviewed-manifest'
  | 'owner-reviewed-install'
  | 'synthetic-test-fixture';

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
  provenance: GitRuntimeProvenance;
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
  let locations: string;
  try {
    locations = execFileSync(process.platform === 'win32' ? 'where' : 'which', ['git'], {
      encoding: 'utf8',
    });
  } catch (error) {
    throw new Error('git_test_runtime_source_missing: no harness git tooling found', {
      cause: error,
    });
  }
  const found = locations
    .split(/\r?\n/)
    .map((line) => line.trim())
    .find((line) => line.length > 0);
  if (!found) {
    throw new Error('git_test_runtime_source_missing: no harness git tooling found');
  }
  return resolve(found);
}

function validateInventory(
  inventory: GitRuntimeInventoryEntry[],
  options: { requireDll: boolean },
): void {
  if (inventory.length === 0) throw new Error('git_runtime_inventory_empty');
  const names = new Set<string>();
  let total = 0;
  let exes = 0;
  let dlls = 0;
  for (const entry of inventory) {
    if (!NAME_PATTERN.test(entry.name)) throw new Error(`git_runtime_name_invalid: ${entry.name}`);
    if (names.has(entry.name.toLowerCase())) {
      throw new Error(`git_runtime_name_duplicate: ${entry.name}`);
    }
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
    } else {
      dlls += 1;
    }
  }
  if (exes !== 1) throw new Error('git_runtime_exe_count_invalid');
  if (total > MAX_TOTAL_BYTES) throw new Error('git_runtime_total_too_large');
  if (options.requireDll && dlls < 1) {
    // The Windows runtime executable links its DLL set; a directory with
    // only git.exe is a launcher shim (e.g. <Git>\cmd), not the runtime.
    throw new Error(
      'git_runtime_inventory_incomplete: no sibling DLLs found - this looks like a ' +
        'Git launcher directory (e.g. <Git>\\cmd); point AETHER_TEST_GIT_INSTALL at ' +
        'the actual runtime directory (e.g. <Git>\\mingw64\\bin) with its complete DLL set',
    );
  }
}

/**
 * Provision one Git runtime for a fixture launch.  Idempotent per call: each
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
  const repository = realpathSync(resolve(options.repositoryRoot));

  // ---- Mode 1: independently reviewed manifest + digest (no copying) ----
  const reviewedManifest = process.env.AETHER_TEST_GIT_MANIFEST;
  const reviewedDigest = process.env.AETHER_TEST_GIT_MANIFEST_SHA256;
  if (reviewedManifest || reviewedDigest) {
    if (!reviewedManifest || !reviewedDigest || !isAbsolute(reviewedManifest)) {
      throw new Error(
        'git_test_runtime_prerequisite_missing: AETHER_TEST_GIT_MANIFEST and ' +
          'AETHER_TEST_GIT_MANIFEST_SHA256 must both be set (absolute manifest path ' +
          'and its reviewed digest)',
      );
    }
    const bytes = readFileSync(reviewedManifest);
    const digest = createHash('sha256').update(bytes).digest('hex');
    if (digest !== reviewedDigest.toLowerCase()) {
      throw new Error(
        'git_runtime_manifest_hash_mismatch: the reviewed digest does not match the ' +
          'manifest bytes; nothing is regenerated or substituted',
      );
    }
    const manifest = JSON.parse(bytes.toString('utf8')) as {
      schema_version?: string;
      directory?: string;
      files?: Array<{ name: string; size_bytes: number; sha256: string }>;
    };
    if (manifest.schema_version !== 'aether-coding-git-runtime/1') {
      throw new Error('git_runtime_manifest_invalid: unexpected schema_version');
    }
    const directory = realpathSync(resolve(manifest.directory ?? ''));
    if (directory.startsWith(repository) || repository.startsWith(directory)) {
      throw new Error('git_runtime_path_rule_violation: overlaps the repository');
    }
    const inventory: GitRuntimeInventoryEntry[] = (manifest.files ?? []).map((entry) => ({
      name: entry.name,
      size_bytes: entry.size_bytes,
      sha256: entry.sha256,
      source: `owner-reviewed-manifest:${basename(reviewedManifest)}`,
    }));
    validateInventory(inventory, { requireDll: process.platform === 'win32' });
    return {
      manifestPath: realpathSync(reviewedManifest),
      manifestSha256: digest,
      provenance: 'owner-reviewed-manifest',
      inventory,
      env: {
        AETHER_CODING_GIT_MANIFEST: realpathSync(reviewedManifest),
        AETHER_CODING_GIT_MANIFEST_SHA256: digest,
      },
    };
  }

  // ---- Mode 2: explicit installation directory (complete inventory) ----
  const explicitInstall = process.env.AETHER_TEST_GIT_INSTALL;
  if (explicitInstall && isAbsolute(explicitInstall)) {
    const runtimeDir = join(provisionRoot, 'runtime');
    mkdirSync(runtimeDir, { recursive: true });
    const names = readdirSync(explicitInstall).sort((a, b) => a.localeCompare(b));
    const executableName = process.platform === 'win32' ? 'git.exe' : 'git';
    const dllNames = names.filter((name) => name.toLowerCase().endsWith('.dll'));
    const inventory: GitRuntimeInventoryEntry[] = [];
    const stageInto = (source: string, name: string) => {
      const target = join(runtimeDir, name);
      copyFileSync(source, target);
      const { size, sha256 } = sha256File(target);
      inventory.push({ name, size_bytes: size, sha256, source });
    };
    if (!names.includes(executableName)) {
      throw new Error(
        `git_test_runtime_prerequisite_missing: ${explicitInstall} does not contain ` +
          `the runtime executable ${executableName}`,
      );
    }
    stageInto(join(explicitInstall, executableName), 'git.exe');
    for (const name of dllNames) {
      stageInto(join(explicitInstall, name), name);
    }
    validateInventory(inventory, { requireDll: process.platform === 'win32' });

    const realRuntimeDir = realpathSync(runtimeDir);
    const realProvisionRoot = realpathSync(provisionRoot);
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
    return {
      manifestPath: realpathSync(manifestPath),
      manifestSha256,
      provenance: 'owner-reviewed-install',
      inventory,
      env: {
        AETHER_CODING_GIT_MANIFEST: realpathSync(manifestPath),
        AETHER_CODING_GIT_MANIFEST_SHA256: manifestSha256,
      },
    };
  }
  if (explicitInstall) {
    // An explicit but unusable value must fail loudly: never fall through to
    // discovery and silently substitute a different executable.
    throw new Error(
      'git_test_runtime_prerequisite_missing: AETHER_TEST_GIT_INSTALL must be an ' +
        'absolute path to the reviewed runtime directory',
    );
  }

  // ---- Mode 3: Windows has NO discovery fallback ----
  if (process.platform === 'win32') {
    throw new Error(
      'git_test_runtime_prerequisite_missing: Windows requires an explicit reviewed ' +
        'test runtime - set AETHER_TEST_GIT_INSTALL (e.g. <Git>\\mingw64\\bin with its ' +
        'complete DLL set) or AETHER_TEST_GIT_MANIFEST + AETHER_TEST_GIT_MANIFEST_SHA256, ' +
        'following the identity-review procedure in ' +
        'apps/desktop/tests/support/git-runtime-provisioner.ts',
    );
  }

  // ---- Mode 4: non-Windows synthetic test fixture (NOT approval) ----
  const runtimeDir = join(provisionRoot, 'runtime');
  mkdirSync(runtimeDir, { recursive: true });
  const gitSource = harnessGitExecutable();
  const inventory: GitRuntimeInventoryEntry[] = [];
  const target = join(runtimeDir, 'git.exe');
  copyFileSync(gitSource, target);
  const { size, sha256 } = sha256File(target);
  inventory.push({
    name: 'git.exe',
    size_bytes: size,
    sha256,
    source: `synthetic-harness-tooling:${gitSource}`,
  });
  validateInventory(inventory, { requireDll: false });

  const realRuntimeDir = realpathSync(runtimeDir);
  const realProvisionRoot = realpathSync(provisionRoot);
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
  return {
    manifestPath: realpathSync(manifestPath),
    manifestSha256,
    provenance: 'synthetic-test-fixture',
    inventory,
    env: {
      AETHER_CODING_GIT_MANIFEST: realpathSync(manifestPath),
      AETHER_CODING_GIT_MANIFEST_SHA256: manifestSha256,
    },
  };
}

/** Informational record for test logs (provenance is explicit). */
export function describeProvision(provision: GitRuntimeProvision): string {
  const files = provision.inventory
    .map(
      (entry) =>
        `${entry.name}=${entry.sha256.slice(0, 12)} (${entry.size_bytes}B from ${entry.source})`,
    )
    .join(', ');
  return `git-runtime provision [${provision.provenance}]: ${files}`;
}

/** statSync is re-exported for tests that assert staged-mode behaviour. */
export { statSync };
