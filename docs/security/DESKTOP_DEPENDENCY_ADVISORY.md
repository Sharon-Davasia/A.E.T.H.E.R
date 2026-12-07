# AETHER OS — Desktop Dependency Advisory

**Status:** advisory only. No lockfile change, no `npm audit fix`, no dependency
upgrade has been made. The frozen candidate is unchanged.

**Scope:** `apps/desktop/package-lock.json` at candidate
`28ea5bfbe3bfefdf369a02e23c2bd9eaac779817` (tree
`e8a59f6a174974f2acc9cd10cffe121b9f399b3a`).

## Why this exists

`npm ci` during Windows desktop verification reported **two** dependency
vulnerabilities. Reporting them is the whole purpose of this document; nothing
has been changed in response. An advisory that quietly disappears because a
lockfile was regenerated is worse than one that is recorded and assessed.

## Summary

| Package | Severity | Advisory | Installed | Fix available |
| --- | --- | --- | --- | --- |
| `cross-spawn` | **high** | GHSA-w3gc-668g-rf8f | 7.1.0 | yes (7.1.1) |
| `minimatch` | **low** | GHSA-3924-r96c-gp9w | 11.0.9 | yes (>11.0.9) |

Both were obtained by auditing the **committed lockfile** (`npm audit
--package-lock-only`), so the finding is attributed to the exact bytes under
verification rather than to an interpreter's local `node_modules`.

## Advisory detail

### `cross-spawn` — high

- **Advisory:** GHSA-w3gc-668g-rf8f
- **Title:** command injection on Windows when the command is not a plain program
  name or path
- **Affected range:** `>=7.0.0 <7.1.1`; installed **7.1.0**
- **Dependency chain:** `eslint@10.15.0 → cross-spawn@^7.0.6`
- **Direct dependency?** No. Transitive, and **dev-only** (`dev: true` in the
  lockfile).
- **Already constrained:** `apps/desktop/package.json` carries an existing
  `overrides: { "cross-spawn": "7.1.0" }`. The override is what pins 7.1.0, so
  this is a deliberately constrained range awaiting a bump, not an unmanaged
  transitive.

### `minimatch` — low

- **Advisory:** GHSA-3924-r96c-gp9w
- **Title:** proto key bypasses cache-key weighting in minimatch's shared matcher
  cache
- **Affected range:** `>=11.0.6 <=11.0.9`; installed **11.0.9**
- **Dependency chains:** three, all from lint tooling, each requiring the
  `minimatch@^11` range —
  `eslint@10.15.0 → minimatch@^11.0.5`,
  `@eslint/config-array@0.23.6 → minimatch@^11.0.5`,
  `@typescript-eslint/typescript-estree@8.73.0 → minimatch@^11.0.1`
- **Direct dependency?** No. Transitive, and **dev-only**.

## Runtime applicability

**Neither package is reachable from the production dependency graph.** That is a
claim about the committed manifest. It is **not** a claim that the packages are
absent from a distribution: exclusion from a built artifact requires inspecting
that artifact, and no desktop package or VSIX has been built or inspected here.
Read the rest of this section as scoping the dependency graph, not as
distribution evidence:

- The desktop package declares exactly two **production** dependencies: `react`
  and `react-dom`. Every other dependency is in `devDependencies`, so neither
  affected package is reachable from the production dependency graph.
- Both are flagged `dev: true` in the lockfile, and both are reached solely
  through `eslint`.
- No module under `apps/desktop/electron/`, `src/` or `shared/` imports
  `cross-spawn` or `minimatch`; a grep of the shipped sources returns nothing.

**Consequences, stated precisely:**

- `cross-spawn`'s Windows command-injection advisory is a **developer-toolchain**
  concern here. The attack path runs through a process that spawns commands based
  on untrusted input; in this project that process is ESLint during linting, on a
  developer or CI host. It is not reachable from the packaged application.
- `minimatch` is a cache-key weighting defect in a glob matcher. Its practical
  impact in this project is limited to lint tooling correctness on crafted
  patterns.

**This is not a claim that the advisories are harmless, and not a claim of
absence from a distributed artifact.** It is a scoping claim about the dependency
graph: neither package is reachable from the production dependencies, and neither
is imported by the shipped sources. The advisories do not affect AETHER's
filesystem, storage, approval, authentication or launch restrictions, none of
which are implemented in JavaScript dependency code.

## What has deliberately not been done

- No lockfile modification.
- No `npm audit fix`, with or without `--force`.
- No dependency upgrade, including the available patch fixes.
- No `overrides`/`resolutions` block introduced to force a version.

Rebuilding the lockfile to make `npm ci` report zero vulnerabilities would change
the bytes under verification and would also invalidate the lockfile-identity
checks that the Windows run depends on. Upgrading is a dependency change, which
is outside this phase's authorization.

## Recommended follow-up

When a dependency change *is* authorized, both advisories are addressable by
patch-level upgrades within the existing major versions (`cross-spawn` 7.1.1+,
`minimatch` beyond 11.0.9), which should make it a low-risk change. It should be a
deliberate, reviewed commit with its own verification run — not a side effect of
CI hygiene.

**Tracked as a separate dependency-security checkpoint before release.** It is
deliberately not part of the WP03 verification checkpoint: mixing a dependency
change into a verification candidate would invalidate the lockfile-identity
evidence this phase rests on.

**On the dev-only classification.** Independent review confirmed the committed
lockfile versions and the development-only classification. That classification
describes the *dependency graph*, and it is the reason the runtime exposure is
considered absent. It does **not** by itself establish that the packages are
excluded from a distributed artifact: that requires inspecting a built artifact
and confirming the files are not present. No such artifact inspection has been
performed here — VSIX packaging was not reached, and no desktop package was
built. Until that evidence exists, "dev-only" should be read as "not reachable
from the production dependency graph", not as "proven absent from distribution".
