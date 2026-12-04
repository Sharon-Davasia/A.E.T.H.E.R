# WP03 — Restricted Git inspection: threat matrix and refused configurations

**Status: reviewed; ordinary Git inspection stays fail-closed.**

Ordinary Git inspection remains disabled until an independently trusted Git
executable and runtime identity exists. When a trusted executable is
configured, `backend/aether/coding/workspace.py::RepositoryInspector` runs a
**fixed-argument** Git command with a sanitised environment, no network, no
helpers and bounded output. There is no generic shell and no arbitrary Git
RPC: the only public surface is `status()` and `diff()`, neither of which
accepts arguments.

This document records one row per threat, the mechanism that answers it, and
the legitimate configurations the policy therefore refuses.

---

## 1. Threat matrix

| Threat | Mechanism | Where |
| --- | --- | --- |
| Repository-local `include` / `includeIf` pulling in attacker config | local config parsed by hand; sections limited to `core`/`user`; `[...]` with subsections refused | `_preflight_repository` |
| Local config selecting an external diff/textconv/credential/fsmonitor helper | key allow-list; any other key is a refusal | `_preflight_repository` |
| Global/system config selecting helpers | `GIT_CONFIG_NOSYSTEM=1`, `GIT_CONFIG_GLOBAL=/dev/null`, `GIT_CONFIG_COUNT=0` | `_run_raw` |
| Command-line helper selection re-enabled by ambient config | `-c diff.external=`, `-c diff.textconv=`, `-c credential.helper=`, `-c core.fsmonitor=`, `-c core.editor=` | `_run_raw` |
| Hooks executing on inspection | `-c core.hooksPath=/dev/null` (POSIX) / `NUL` (Windows) | `_run_raw` |
| Attributes driving filters or text conversion | system attributes denied (`GIT_ATTR_NOSYSTEM=1`); repository `.gitattributes` refused outright; `--no-ext-diff` / `--no-textconv` on every invocation | `_preflight_repository`, `diff` |
| Nested repositories / submodule worktrees | `.git` anywhere other than the inspected root is a refusal; `.gitmodules` is a refusal | `_preflight_repository` |
| External object stores / worktrees / alternates | `commondir`, `config.worktree`, `objects/info/alternates` refused | `_preflight_repository` |
| Partial clone / promisor packs (implicit fetch) | `*.promisor` refused; `GIT_NO_LAZY_FETCH=1` | `_preflight_repository`, `_run_raw` |
| Replace objects rewriting history | `GIT_NO_REPLACE_OBJECTS=1` | `_run_raw` |
| Implicit network access | `GIT_TERMINAL_PROMPT=0`; no remote commands are ever built; lazy fetch denied | `_run_raw` |
| Protected-path disclosure (status) | `is_protected_relative` filters both sides of a rename; `--no-renames` prevents rename pairing | `status` |
| Protected-path disclosure (diff) | names filtered with `--no-renames`; diff arguments use `:(literal)` pathspecs | `diff` |
| Rename/copy disclosure of a protected old name | `--no-renames`; rename detection is never enabled | both |
| Reparse points / symlinks / junctions in the checkout | `reject_reparse_components` on every entry; symlinks and reparse points refused; `os.walk(followlinks=False)` | `_preflight_repository` |
| Unbounded output | `_communicate_bounded` caps aggregate bytes and refuses on overflow | `_communicate_bounded` |
| Hung process | deadline; `_terminate_tree` on timeout, refusal (`git_timeout`) rather than partial evidence | `_communicate_bounded` |
| Worker capacity during cancellation | inspection runs on a dedicated supervised worker; deadlines are independent of the request that started it | `_CodingTransportHost._git_inspection_slots` |
| Untrusted content treated as authority | `GitResult` is evidence only; content is marked untrusted and never authorises a mutation | module contract |
| Executable substitution | absolute path, expected basename, regular file, SHA-256 compared when a pin is configured | `_verify_identity` |

---

## 2. Legitimate configurations this policy refuses

These are normal, correct developer setups. The restricted policy refuses them
deliberately, and the refusal is a **limitation, not a finding of
misbehaviour**. An operator who hits one of these is told the reason code
(`repository_layout_unsupported`, `repository_attributes_unsupported`,
`repository_configuration_unsupported`, …) and must not "fix" it by weakening
the checks.

| Legitimate setup | Why it is refused |
| --- | --- |
| **Submodules** — a pinned dependency checkout | A submodule is a nested repository with its own config; inspecting it would bypass the root's config preflight. |
| **`git worktree`** — several branches checked out at once | `commondir` points at shared metadata outside the checkout, so containment no longer holds. |
| **`objects/info/alternates`** — shared object store, common on build farms | Objects would be read from a store the policy never inspected. |
| **`.gitattributes`** — used for line-ending normalisation, LFS, syntax highlighting | The same mechanism selects `filter` drivers and `textconv`, so any attributes file is refused rather than parsed for allow-listed keys. |
| **Clean/smudge `filter` drivers** — e.g. Git LFS | A filter is an arbitrary program run by Git on checkout. |
| **External diff / `textconv`** — e.g. `difftastic`, `pdftotext` | The helper is an arbitrary program, and its output is not bounded by this policy. |
| **Custom merge drivers** | Selected through the same config surface and can execute. |
| **Partial clone (`--filter=blob:none`)** | Missing blobs trigger lazy fetch on demand, i.e. implicit network. |
| **Symlinked files or directories inside the checkout** | A symlink can redirect a read outside the authorized root; `--no-renames` does not help because the path itself is the redirect. |
| **Bare or `core.worktree`-relocated repositories** | The worktree would live outside the inspected root. |
| **Hooks** — including legitimate pre-commit formatting | Hooks are disabled for inspection; the policy does not run user code. |
| **Global `user.name` / signing configuration** | Global config is denied wholesale; only a repo-local `user.name`/`user.email` is read (for metadata, never for signing). |
| **Git LFS checkouts** | The pointer files are fine, but the `.gitattributes` that routes them is refused. |
| **`.ssh/`, `.gnupg/`, `.aws/` directories and private keys** | Never reviewable, never diffable: protected-path evidence is withheld entirely. |

---

## 3. User-review evidence: what changed in Checkpoint 13

The refusal message used to be the only thing a reviewer saw, and the inline
diff was capped at 8,192 characters **without saying so**. A reviewer could
approve a prefix.

`GitFileEvidence` now carries:

| Field | Meaning |
| --- | --- |
| `diff_excerpt` | head of the reviewed payload, at most 8,192 characters |
| `content_digest` | SHA-256 of the **entire** reviewed payload |
| `content_bytes` | true size of the reviewed payload |
| `truncated` | whether `diff_excerpt` is the whole payload |

`aether.coding.review` builds these records and additionally:

* refuses protected paths, including private-key material that has no
  separator for the older name heuristic to key on (`id_rsa`, `.ssh/config`,
  keystores …);
* reports binary payloads as binary instead of mangling them;
* refuses payloads above 64 MiB rather than digesting a partial read;
* `bind_context()` ties a separately authorized proposal-context payload to the
  reviewed digest, and refuses a mismatch.

A message box is never the review surface. The complete evidence goes to the
review surface; the message box carries a status, not a diff.

---

## 4. Explicit non-claims

* **Not a sandbox.** Git can still read repository content; the policy bounds
  what it may *execute*, *fetch* and *emit*, not what it may read.
* **No Windows-native race claim.** The preflight is path-based; see
  `WP03_WINDOWS_IDENTITY_REVIEW.md`.
* **Not validated against real repositories on Windows.** No Windows run has
  been performed.
* **Trusted executable identity is still a prerequisite.** Without an
  independently trusted Git identity, ordinary inspection stays disabled and
  none of the above is reachable.
