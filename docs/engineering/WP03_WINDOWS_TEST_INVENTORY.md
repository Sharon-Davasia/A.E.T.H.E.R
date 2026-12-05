# WP03 — Windows backend test inventory

Prepared for the pinned full-suite campaign on the existing isolated Windows
worktree. This document describes **what the backend suite contains and what it
needs**. It is not a result: no full Windows run is recorded here, and nothing
below authorizes one.

**Suite size at the current candidate: 1751 tests across 119 modules.**
Reconciled exactly: **1739 passed + 12 skipped = 1751**.

Two bytes-sets are involved, and they differ by more than the number of tests.

`14c97bd` is the first candidate the owner verified on Windows, where the suite
is **1712 across 118 modules** (1703 + 9).

This candidate is **1751 across 119 modules** — **+39 tests and +1 module**
relative to `14c97bd`. The additions land in five places:

| Module | `14c97bd` | This candidate | Delta |
| --- | ---: | ---: | ---: |
| `tests/test_phase2_metadata_only_launch.py` | 57 | 59 | +2 (portable missing-store regressions) |
| `tests/test_child_environment_support.py` | — | 16 | +16 (new module: child environment helper) |
| `tests/coding/test_runner_contract.py` | 6 | 9 | +3 (portable reconciliation, retained durable reconciliation, Windows refusal) |
| `tests/coding/test_windows_appcontainer_candidate.py` | 16 | 18 | +2 (scratch-root refusal, structural guard) |
| `tests/coding/test_git_inspection.py` | 5 | 21 | +16 (Windows configuration, secret-filter composition and whole-path predicate coverage) |

`tests/coding/test_bridge.py` stays at 17: the CRLF work changed those tests'
content, not their number. `test_phase2b_stage3.py` and
`test_phase2b_stage3_corrections.py` were refactored onto the shared helper
without changing their counts.

Earlier revisions of this paragraph said the published tree "adds two tests and
no modules". That was true of `2a4246f`, which had only the portable
missing-store regressions, and it went stale when the child-environment
correction added a whole module. It is stated here as a table because an
arithmetic phrase is what drifted.

The Windows pytest results recorded for the candidates are **focused
regressions, not full-suite runs**: 18 passed for `14c97bd` (two modules) and 1
passed for `9da906a` (the native storage-denial node). Neither is a count for
the 1751 suite, and no full Windows suite has completed.

Counts are generated from the final candidate's own JUnit XML and collection
output. They are not carried forward.

> **What this document previously got wrong.** An earlier revision reported 1691
> tests and claimed the suite spawned no native subprocess other than Python
> children. Both were wrong, for different reasons, and the corrections are
> recorded rather than quietly overwritten:
>
> - 1691 was a stale snapshot taken before the correction commits added their
>   own regressions. The suite has grown again since and is now 1751; 1712 is
>   the count at `14c97bd` only.
> - `fs_support.make_junction` runs `cmd /c mklink /J`, and
>   `test_phase2b_stage3_corrections.py` runs `icacls.exe` to apply and then
>   remove a deny ACE. Both are real operating-system subprocesses. The earlier
>   claim was produced by grepping for Windows *API names*, which cannot see a
>   tool being executed by name. §1.4 is the result of auditing execution paths
>   instead.

---

## 1. Categories

The reviewer asked for six categories, distinguished by **what each test
actually executes**, not by what it mentions. Each test is assigned to exactly
one category, so the six columns sum to the suite total: 1751.

The earlier revision warned that modules overlap where a test both spawns a
child and uses a junction, and that the counts therefore would not sum. That
applies to *modules*, not to tests: a module can appear in two categories, but
no individual test is counted twice. The published numbers are per-test and do
sum exactly.

| # | Category | Tests | Modules |
| ---: | --- | ---: | ---: |
| 1 | Pure synthetic, in-process | 1304 | 95 |
| 2 | Real backend and other *Python* subprocesses | 219 | 8 |
| 3 | Git, Node and OS utility subprocesses (`git`, `node`, `hatchling`) | 29 | 2 |
| 4 | Real Windows ACL and junction operations on disposable fixtures | 122 | 7 |
| 5 | Actual native desktop / window / hook operations | **0** | 0 |
| 6 | Optional real-model, and AppContainer activation | 77 | 7 |

### 1.1 Category 1 — pure synthetic (1304 across 95 modules)

In-process tests: storage, migrations, policy, planning, receipts, resource
registry, script-content assertions, and the WP03 evidence documents. No child
process, no Windows call, no filesystem operation outside `tmp_path`.

This category includes `tests/test_child_environment_support.py`, which holds
**16** test functions covering the shared child-environment helper: the
allowlist property, PATH and extra-variable precedence, POSIX shape, Windows
construction and separator handling, structural validation of a system root,
and a per-line check that no module hand-builds a child environment. The helper
itself is category 1 because it constructs a mapping; it does not spawn
anything. An earlier commit message said 15, which was a miscount of the file it
describes; the file has 16.

### 1.2 Category 2 — real Python subprocesses (219 across 8 modules)

These spawn a real `sys.executable` child — usually
`-m aether.channel.service` — speak the framed protocol to it, and assert on its
exit code and bytes. They are the tests that detect interpreter and environment
problems, because they fail loudly when the child cannot import the package.

| Tests | Module |
| ---: | --- |
| 53 | `tests/test_phase2b_persistence.py` |
| 51 | `tests/test_phase2c_filesystem.py` |
| 59 | `tests/test_phase2_metadata_only_launch.py` |
| 21 | `tests/test_phase2_fixture_safety.py` |
| 16 | `tests/test_phase2b_stage3.py` |
| 13 | `tests/test_phase2c_session.py` |
| 4 | `tests/test_phase2_startup_reconciliation.py` |
| 2 | `tests/test_phase2_interruption_harness.py` |

`tests/test_phase2_metadata_only_launch.py` carries the CP17 corrections, and is
now 59 rather than 57. The two additions are the portable missing-store
regressions: one injects at the `SQLiteTaskStore` construction boundary and
asserts the real `open_application_store` still returns `None`, the other drives
`service.main` in-process through its existing `env_override` seam to prove the
service's `None` guard on every platform, including where the child-process
denial test skips. Six of its tests now spawn a child and assert on the
**absence** of `channel.hello` in its output — the readiness-ordering claim
cannot be tested any other way.

`tests/coding/test_bridge.py` stays at 17 tests; the CRLF work changed their
content, not their number, so it does not move the category totals.

### 1.3 Category 3 — Git, Node and OS utility subprocesses (29 across 2 modules)

| Tests | Module | What it executes |
| ---: | --- | --- |
| 28 | `tests/test_phase2b_stage4_migration.py` | `sys.executable -m hatchling build`, and 1 test also runs `git` |
| 1 | `tests/coding/test_interop.py` | `node -e <script> <contract.js>` |

`tests/test_git_inspection.py` also shells out, but to a **Python** child
(`sys.executable -c`), so it is counted in category 2 rather than here. One of
its tests is POSIX-only and skips on Windows.

The interop test is the one whose skip state depends on build state rather than
platform: it needs `apps/vscode-extension/dist/src/evidenceContract.js` to have
been compiled. **It passes when built** — observed, not assumed.

### 1.4 Category 4 — real Windows ACL and junction operations (122 across 7 modules)

This is the category the previous inventory described inaccurately. These tests
do not merely *name* Windows mechanisms; they execute operating-system tools
against disposable fixtures under `tmp_path`.

| Tests | Module | Real operation |
| ---: | --- | --- |
| 21 | `tests/test_phase2b_stage3_corrections.py` | `icacls.exe /deny`, then `/reset` or `/remove:d` |
| 28 | `tests/test_phase2_vault_key_protection.py` | native ACLs on vault key/directory |
| 25 | `tests/test_phase2_windows_acl.py` | native ACL verification |
| 17 | `tests/test_phase2_activation_b.py` | junctions via `make_junction` |
| 11 | `tests/test_phase2_bounded_read.py` | junctions via `make_junction` |
| 11 | `tests/test_phase3_cp3_prereqs.py` | junctions via `make_junction` |
| 9 | `tests/test_phase3_workspace_layout.py` | junctions via `make_junction` |

`tests/fs_support.py::make_junction` runs
`subprocess.run(["cmd", "/c", "mklink", "/J", link, target])`. It is a *helper*,
not a module, so it contributes no tests of its own; four modules use it.

**The `icacls` case deserves a precise description**, because "applies a deny ACE"
sounds more alarming than it is. `_icacls` resolves
`%SystemRoot%/System32/icacls.exe` explicitly, skips if it is genuinely absent,
and operates on a single synthetic file inside the test's `tmp_path`. The test
denies *read* to the current user on that file, confirms the narrative is
unreadable and the system fails closed, then restores access with `/reset` (with
`/remove:d` as a retry). It never touches a file the test did not create.

Six of the tests in this category skip on Linux for lack of the mechanism and
will run for real on Windows.

### 1.5 Category 5 — native desktop, window and hook operations: zero

Still zero, and this time verified by auditing execution paths rather than by
grepping for API names.

`tests/test_phase3_n3_input_safety.py` is the only module naming Windows window
and hook APIs. It builds
`SimpleNamespace(SetWindowsHookExW=..., SetWinEventHook=...)` stand-ins and
asserts the configured ABI signatures on those stand-ins — pointer-sized
`HHOOK`/`HWND` results, `LRESULT` as `c_ssize_t`. No hook is installed, no
window is created, no message pump runs, and no subprocess is spawned.

The distinction that matters: this suite performs **real operating-system
operations on disposable fixtures** (category 4) but performs **no native
application, desktop, window or hook operation** (category 5). The first is
legitimate and necessary; the second would be an application effect.

### 1.6 Category 6 — optional real-model and AppContainer (77 across 7 modules)

| Tests | Module |
| ---: | --- |
| 31 | `tests/test_wp03_appcontainer_smoke_readiness.py` |
| 16 | `tests/coding/test_windows_appcontainer_candidate.py` |
| 12 | `tests/test_model_gateway.py` |
| 9 | `tests/test_model_supervisor.py` |
| 7 | `tests/test_model_manifest.py` |
| 1 | `tests/test_model_integration.py` |
| 1 | `tests/test_coding_runtime_retry.py` |

**Only `tests/test_model_integration.py::test_local_model_runtime_smoke` is gated
behind `AETHER_RUN_MODEL_INTEGRATION=1`.** It requires a local llama.cpp runtime
and must remain **unset**. The other 76 exercise gateway, supervisor, manifest
and AppContainer *readiness* logic against fakes and run unconditionally — the
AppContainer modules inspect policy and candidates, they do not activate.

---

## 2. Environment and fixture prerequisites

| Requirement | Detail |
| --- | --- |
| CPython | **3.12.10, AMD64, 64-bit** — the pinned interpreter, not the host default |
| Packages | `uv sync --locked --all-extras` from the candidate's own `backend/uv.lock`; 45 distributions |
| `pytest` | 8.4.2, `pytest-asyncio` 1.5.0 (`asyncio_mode = "auto"`), `httpx` 0.28.1 |
| Working directory | `backend/` — `testpaths = ["tests"]` |
| `git` on `PATH` | `tests/coding/test_git_inspection.py` and one migration test skip without it |
| `node` on `PATH` | the interop test skips without it (and without a compiled contract) |
| `uv.lock` integrity | unchanged before and after the run |

The child-process tests resolve the interpreter from the environment. They must
be given the pinned one; if they inherit a different `python`, they test a
different installation and the result describes neither.

### 2.1 Optional, and what each unlocks

| Prerequisite | Effect if absent |
| --- | --- |
| `AETHER_RUN_MODEL_INTEGRATION=1` + llama.cpp runtime | 1 skip. **Must remain unset.** |
| `hatchling` installed | 1 skip (builds a wheel, then hashes it) |
| `apps/vscode-extension/dist/src/evidenceContract.js` compiled | 1 skip; passes when built |
| a packaged VSIX in the expected location | 1 skip |
| real Windows host | 6 junction/ACL tests run instead of skipping; 1 POSIX test skips |

**Reconciling the 9 skips actually observed on Linux.** The rows above describe
what each prerequisite *would* cost, not a running total:

| Cause | Skips observed |
| --- | ---: |
| model gate (`AETHER_RUN_MODEL_INTEGRATION` unset) | 1 |
| interop contract not compiled | 1 |
| packaged VSIX absent | 1 |
| junction / ACL / access-denial (need a real Windows host) | 6 |
| `hatchling` absent | **0** — it is installed in the verified environment |
| **total** | **9** |

`hatchling` is the row that makes naive addition disagree with observation: the
table lists it as a potential skip, but with it installed the packaging test
runs. The verified environment installs it deliberately, so the observed total
is 9 rather than 10. Adding the table's rows as if they were additive yields 10;
that is the arithmetic error this table exists to prevent.

### 2.2 Fixtures

All fixtures are created under `tmp_path` per test. Nothing reads real owner
data, `AETHER_APP_DB`, the user profile, or a previously created campaign.

Campaign layout fixtures need `project/`, `storage/` and the marker file, and
`storage/` must be owner-only (`0o700`) — the store enforces this on open and
raises `database directory permissions must be owner-only` otherwise. This is a
real prerequisite: it is what the metadata-only layout validation checks.

The ACL and junction fixtures write only inside their own `tmp_path`, and the
`icacls` deny is applied to a file the test created and is removed afterwards.

---

## 3. Expected Windows deltas

| Test | Linux | Windows | Reason |
| --- | --- | --- | --- |
| `test_phase2_activation_b.py::test_project_junction_redirect_is_refused_without_elevation` | skip | **run** | junction without elevation |
| `test_phase2_bounded_read.py::test_junction_escape_refused_without_elevation` | skip | **run** | same |
| `test_phase3_workspace_layout.py::test_workspace_junction_substitution_refused` | skip | **run** | same |
| `test_phase2_vault_key_protection.py::test_windows_key_acl_is_protected_and_owner_only` | skip | **run** | native ACL |
| `test_phase2_vault_key_protection.py::test_windows_vault_directory_acl_is_owner_only` | skip | **run** | native ACL |
| `test_phase2b_stage3_corrections.py::test_narrative_unreadable_by_windows_acl_fails_closed` | skip | **run** | access-denial semantics |
| `test_phase2b_persistence.py` POSIX flock test | **run** | skip | POSIX-only cleanup assertion |

Six tests move from skip to run; one moves the other way. The remaining skips
depend on build state (wheel, interop, VSIX) or the model gate, not on platform.

**Do not compare Windows and Linux skip counts as if they ranked quality.** The
sets are different, not ranked.

---

## 4. What the result will and will not mean

A green Windows suite establishes that the Python backend behaves correctly on
the pinned interpreter, with the locked distributions, on Windows, for those
tests.

It does **not** establish any of the following:

- that the application runs, launches, or is accepted;
- that AppContainer activation works — it remains **unavailable**;
- that the native runner or any Phase 3 native effect is available;
- that the trusted runtime pin is set — it remains **unset**;
- that ordinary production mutation is permitted;
- that an application campaign was authorized. **It was not.**

The native runner remains `UNAVAILABLE`. The trusted runtime pin remains unset.
No merge, native application launch, native mutation campaign, AppContainer
activation, real-model execution, Phase 3 effect, security-setting change or
automatic cloud/RSI fallback is authorized by this document or by any result it
describes.
