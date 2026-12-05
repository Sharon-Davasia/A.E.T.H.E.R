# WP03 — Windows backend test inventory

Prepared for the next full-suite campaign. This document describes **what the
backend suite contains and what it needs**. It is not a result: no Windows run
is recorded here, and nothing below authorizes one.

The numbers were derived from the collected suite in the supplementary
interpreter (CPython 3.11.2, Linux), by mapping the JUnit XML back to test
modules. The Windows counts will differ, and the differences are predictable —
they are named in §3.

**Suite size: 1691 tests across 118 modules.**

---

## 1. Categories

Modules overlap. A Windows-native ACL test that also spawns a child process
appears in both rows; the totals therefore do not sum to 1691.

| Category | Tests | Modules |
| --- | ---: | ---: |
| Synthetic (pure in-process, no child, no native Windows) | 1254 | 92 |
| Backend-child integration (real `subprocess`, real interpreter) | 238 | 12 |
| Windows-native ACL / junction / reparse | 169 | 9 |
| Optional real-model | 30 | 5 |
| Native process / window / hook creation | **0** | 0 |

### 1.1 Native process, window and hook creation: zero, and why

`tests/test_phase3_n3_input_safety.py` is the only module that names Windows
window and hook APIs, and it does not call them. It builds
`SimpleNamespace(SetWindowsHookExW=..., SetWinEventHook=...)` stand-ins and
asserts the configured ABI signatures on those stand-ins — pointer-sized
`HHOOK`/`HWND` results, `LRESULT` as `c_ssize_t`, and so on. No hook is
installed, no window is created, no message pump runs.

A grep for `ctypes.windll` / `SetWindowsHookExW` / `CreateWindow` across
`tests/` finds exactly those lines, all inside that module's
`SimpleNamespace` construction and its assertions about it.

**This is worth stating explicitly**, because "the suite is safe to run on an
interactive desktop" is otherwise an assumption. On Windows the same module
still installs nothing; it configures stand-ins. There is no test in the suite
that creates a native process other than a Python child interpreter, and none
that touches the desktop.

### 1.2 Synthetic (1254 across 92 modules)

Ordinary in-process tests: storage, migrations, policy, planning, receipts,
resource registry, script-content assertions, and the WP03 evidence documents.
No child process, no Windows-specific calls. These are the tests whose results
transfer between the Linux supplementary interpreter and Windows most directly.

### 1.3 Backend-child integration (238 across 12 modules)

These spawn a real `python -m aether.channel.service` (or `aether.channel.*`)
child, speak the framed protocol to it, then assert on its exit code and bytes.
They are the tests that detect interpreter and environment problems, because
they fail loudly when the child cannot import the package.

| Tests | Module |
| ---: | --- |
| 53 | `tests/test_phase2b_persistence.py` |
| 51 | `tests/test_phase2c_filesystem.py` |
| 46 | `tests/test_phase2_metadata_only_launch.py` |
| 25 | `tests/test_phase2_end_to_end.py` |
| 21 | `tests/test_phase2_fixture_safety.py` |
| 16 | `tests/test_phase2b_stage3.py` |
| 13 | `tests/test_phase2c_session.py` |
| 5 | `tests/coding/test_git_inspection.py` |
| 4 | `tests/test_phase2_startup_reconciliation.py` |
| 2 | `tests/test_phase2_interruption_harness.py` |
| 1 | `tests/coding/test_interop.py` |
| 1 | `tests/test_phase3_controlled_channel.py` |

`tests/test_phase2_metadata_only_launch.py` is the module that carried the CP17
corrections. Four of its tests spawn a child and assert on the *absence* of
`channel.hello` in the child's output — the readiness-ordering claim cannot be
tested any other way.

### 1.4 Windows-native ACL / junction / reparse (169 across 9 modules)

| Tests | Module |
| ---: | --- |
| 31 | `tests/test_wp03_appcontainer_smoke_readiness.py` |
| 28 | `tests/test_phase2_vault_key_protection.py` |
| 25 | `tests/test_phase2_windows_acl.py` |
| 21 | `tests/test_phase2b_stage3_corrections.py` |
| 17 | `tests/test_phase2_activation_b.py` |
| 16 | `tests/coding/test_windows_appcontainer_candidate.py` |
| 11 | `tests/test_phase2_bounded_read.py` |
| 11 | `tests/test_phase3_cp3_prereqs.py` |
| 9 | `tests/test_phase3_workspace_layout.py` |

**These behave differently on Windows, and the direction is favourable.** Six of
them skip on Linux for lack of the mechanism and will run for real on Windows.
One test runs on Linux and will skip on Windows:

- `tests/test_phase2b_persistence.py` — one test is
  `@pytest.mark.skipif(os.name == "nt", reason="POSIX flock pathname-replacement regression")`.

So the Windows suite is expected to be **larger and stronger** than the Linux
one, not weaker. A Windows run reporting the same skip count as Linux should be
investigated rather than accepted.

### 1.5 Optional real-model (30 across 5 modules)

| Tests | Module |
| ---: | --- |
| 12 | `tests/test_model_gateway.py` |
| 9 | `tests/test_model_supervisor.py` |
| 7 | `tests/test_model_manifest.py` |
| 1 | `tests/test_model_integration.py` |
| 1 | `tests/test_coding_runtime_retry.py` |

Only `tests/test_model_integration.py::test_local_model_runtime_smoke` is gated
behind `AETHER_RUN_MODEL_INTEGRATION=1`; it needs a local llama.cpp runtime and
must stay **off** during the campaign. The others exercise gateway and supervisor
logic with fakes and run unconditionally.

---

## 2. Environment and fixture prerequisites

### 2.1 Required for any run

| Requirement | Detail |
| --- | --- |
| CPython | **3.12.10, AMD64, 64-bit** — the pinned interpreter, not the host default |
| Packages | `uv sync --locked --all-extras` from the candidate's own `backend/uv.lock`; 45 distributions |
| `pytest` | 8.4.2, `pytest-asyncio` 1.5.0 (`asyncio_mode = "auto"`), `httpx` 0.28.1 |
| `PYTHONPATH` | the candidate worktree's `backend`; the child tests import `aether` from it |
| Working directory | `backend/` — `testpaths = ["tests"]` |
| `git` on `PATH` | `tests/coding/test_git_inspection.py` skips without it |
| `uv.lock` integrity | unchanged before and after the run |

The child-process tests resolve the interpreter from the environment. They must
be given the pinned one; if they inherit a different `python`, they test a
different installation and the result describes neither.

### 2.2 Optional, and what each unlocks

| Prerequisite | Effect if absent |
| --- | --- |
| `AETHER_RUN_MODEL_INTEGRATION=1` **and** a local llama.cpp runtime | `test_local_model_runtime_smoke` skips. **Must remain unset** during the campaign. |
| `hatchling` installed | `test_built_wheel_contains_the_verified_migration` skips (it builds a wheel, then hashes it) |
| `apps/vscode-extension/dist/src/evidenceContract.js` compiled | `test_actual_typescript_extension_payload_is_consumed_by_backend` skips; **it passes when built** — verified |
| a packaged VSIX in the expected location | `test_recorded_artifact_digests_match_the_actual_files` skips |
| real Windows host | 6 junction/ACL tests run instead of skipping; 1 POSIX test skips instead of running |

### 2.3 Fixtures

Fixtures are created under `tmp_path` per test; nothing reads real owner data.
The campaign layout fixtures need `project/`, `storage/` and the marker file,
and `storage/` must be owner-only (`0o700`) — the store enforces this on open
and raises `database directory permissions must be owner-only` otherwise. This
is a real prerequisite, not a formality: it is what the metadata-only layout
validation checks.

No fixture outside `tmp_path` is read or written. The suite does not touch
`AETHER_APP_DB`, the user profile, or any previously created campaign.

---

## 3. Expected Windows deltas

| Test | Linux | Windows | Reason |
| --- | --- | --- | --- |
| `test_phase2_activation_b.py::test_project_junction_redirect_is_refused_without_elevation` | skip | **run** | needs a junction without elevation |
| `test_phase2_bounded_read.py::test_junction_escape_refused_without_elevation` | skip | **run** | same |
| `test_phase3_workspace_layout.py::test_workspace_junction_substitution_refused` | skip | **run** | same |
| `test_phase2_vault_key_protection.py::test_windows_key_acl_is_protected_and_owner_only` | skip | **run** | native ACL |
| `test_phase2_vault_key_protection.py::test_windows_vault_directory_acl_is_owner_only` | skip | **run** | native ACL |
| `test_phase2b_stage3_corrections.py::test_narrative_unreadable_by_windows_acl_fails_closed` | skip | **run** | access-denial semantics |
| `tests/test_phase2b_persistence.py` POSIX flock test | **run** | skip | POSIX-only cleanup assertion |

Six tests move from skip to run; one moves the other way. The remaining four
Linux skips (model integration, wheel build, interop, VSIX digests) depend on
build state, not on the platform.

**Do not compare Windows and Linux skip counts as if they ranked quality.** The
sets are different, not ranked.

---

## 4. What the result will and will not mean

A green Windows suite establishes that the Python backend behaves correctly on
the pinned interpreter with the locked distributions, on Windows, for those
tests.

It does **not** establish any of the following, and none may be inferred from a
green run:

- that the application runs, launches, or is accepted;
- that AppContainer activation works — it remains **unavailable**;
- that the native runner or any Phase 3 native effect is available;
- that the trusted runtime pin is set — it remains **unset**;
- that ordinary production mutation is permitted;
- that an application campaign was authorized. **It was not.**

The native runner remains `UNAVAILABLE`. The trusted runtime pin remains unset.
No application campaign, AppContainer activation, Phase 3 effect, ordinary
production mutation, security-setting change or automatic cloud/RSI fallback is
authorized by this document or by any result it describes.
