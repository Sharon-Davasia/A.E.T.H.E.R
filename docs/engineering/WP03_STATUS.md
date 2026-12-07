# WP03 — status

**Phase 4 WP03: C1 is frozen; the C2–C4 Windows build and non-operational
verification are complete. Native-04 is pending independent authorization.
Phase 4 is incomplete and not accepted for release, production or native use.**

The original Checkpoint 17 baseline used **Linux with CPython 3.11.2** and
produced no Windows result. Later Windows measurements, including use of the
pinned **CPython 3.12.10**, are scoped to their named candidates and checks.
See [C1](#3f-phase-4-ledger--c1-local-freeze-2026-12-07) and
[C2–C4](#3g-phase-4-ledger--c2c4-checkpoint-2026-12-07) for the current evidence.

| | |
| --- | --- |
| Branch | `arena/fe75dbf4-a-e-t-h-e-r` |
| Main baseline | `891deb53b1a0c7815d00a51b91fbcc17f551789a` |
| Preservation checkpoint | `b97ab094f534fb4134a8e712a08d72a058509fcf` (preserved, not rewritten) |
| CP13 commits | `cbf3ffb`, `dbd09cb`, `289008d`, `f49a884`, `60b746f`, `6c22be5`, `ffb6043` |
| CP14 commits | `48a2239`, `e30846d`, `8d5816c`, `a41d2c5`, `4e9cc78` |
| CP15 commits | `b3dd790` |
| CP16 commits | `6f9327e` |
| CP17 commits | `dfa5143` |
| Claims → evidence | `WP03_CLAIMS_INDEX.md`, machine-checked |

This file replaces both earlier status documents. The checkpoint-11 text that
lived here is superseded; the checkpoint-12 technical record is retained
verbatim at `docs/wp03/WP03_STATUS_checkpoint12_archive.md`, and the
checkpoint-10 snapshot at `docs/wp03/WP03_STATUS_checkpoint10_archive.md`. The
root `WP03_STATUS.md` is removed so there is exactly one place to read the
current state.

---

## 1. Verification (supplemental interpreter)

Two bytes-sets are involved and they must not be mixed.

Three candidates carry Windows results, and they must not be mixed:

| Candidate | Windows result | Scope |
| --- | --- | --- |
| `14c97bd` | 18 passed, 0 failed | two-module focused coding regression |
| `2a4246f` | 20 passed, 1 failed | focused; the failure was a harness defect |
| `9da906a` | **1 passed** | the native storage-denial regression, now passing |

At `14c97bd` the backend suite collects 1712; this candidate collects 1751.

Every check in the table below was run on the **published tree** on Linux with
CPython 3.11.2, where the suite reports **1739 passed, 12 skipped**. The Windows
results above are focused regressions: none is a full-suite run, none carries to
a different candidate, and the `2a4246f` failure is not retroactively marked as
passed — it is superseded by a separate result on later bytes.

**The Windows backend suite passed at `28ea5bf`**: 1751 collected, **1716
passed, 35 skipped, 0 failed, 0 errors**, 274.11 s, complete execution.
`FullBackendPassed: true`. Every previously identified Windows backend failure is
closed (§2.16g of the evidence document).

**That result is candidate-scoped to `28ea5bf` and does not carry to `72c27a5`.**
No fresh complete backend run has been performed at `72c27a5`, and none is
claimed. The two commits differ in no backend path — the changes are one desktop
test script line, one desktop test file and three documents — so the result is
unaffected in substance. That is an argument about which files changed, not
evidence from a new run, and the distinction is deliberate: a result belongs to
the bytes that produced it.

The immediately preceding run at `d86ebb3` failed exactly one node
(1715 passed, 1 failed, 35 skipped); that node was
`test_retention_does_not_expire_a_snapshot_a_receipt_references`, a real-clock
assumption in the test rather than a vault defect, corrected in `28ea5bf`. The
one outcome that changed between the two runs is that node moving into the passed
column; the skip count is unchanged.

An earlier run at `9da906a` was interrupted after 1402 outcomes against a
collection of 1730, so its 29 skips were never a baseline for the 35 measured on
a complete run.

**Backend verification passing is not Phase 4 acceptance.** Desktop and VSIX
verification have not run at these bytes, two skips are artifact-dependent and
await extension compilation and VSIX packaging, the native runner remains
UNAVAILABLE and the trusted runtime pin remains unset.

**Desktop verification has run twice and is incomplete, not unexecuted.** The
first run reported 180 outcomes with 15 failures. Three environment mechanisms
were identified and each accounted for a measured group — extension dependencies
missing before the desktop tests load `rpcClient`, a bare `python` rather than an
explicit interpreter, and synthetic roots created under protected `AppData` (the
last being the protected-path predicate working correctly). The remaining two
live-workflow and five Stage 3 failures stopped failing after the environment
change but were **never separately diagnosed**; they are not classified as
conclusively environmental.

The corrected second run reported **194 total, 191 passed, 3 failed**. Two of
those three — the pairing-dependent nodes — have since **passed individually and
sequentially**, which supports test-process contention over the fixed loopback
endpoint 47652 (§2.16k). The bind exception itself remains unmeasured. The third,
node 49, is a confirmed test portability defect awaiting Windows execution.

The desktop harness now runs with `--test-concurrency=1`, preserving the complete
test inventory and all concurrency internal to individual integration tests. No
production transport, port, authentication or pairing behaviour was changed, and
no test was deleted or newly skipped.

**The serialized desktop TypeScript suite then passed complete on Windows at
`72c27a5`: 194 passed, 0 failed, 0 skipped** (39.01 s; extension 8/8; lint,
typecheck and renderer build passed; `CandidateClean` and
`OriginalCheckoutPreserved` true; §2.23). All three corrected-run failures are
resolved.

**The desktop Python unittest stage failed 2 of 8 and blocked the wrapper.** Both
failing nodes launch `aether.channel.service` with a hand-built replacement
environment that omitted `SYSTEMROOT`/`WINDIR`; on Windows the child dies at
`import asyncio` before writing a protocol byte, and both tests discarded stderr
so the cause was invisible (§2.24). The two tests now build that environment
through the shared `backend/tests/child_env_support.restricted_child_env` policy.
The six nodes that passed were not changed: `channel_child.py` imports no
`asyncio`, so they never needed a system root.

Startup diagnosis does **not** retain raw child stderr. A channel child's stderr
is not a controlled channel: bytes on it can include fragments of a bootstrap
payload carrying the session key, authentication key and synthetic gesture key,
and redacting one encoding of a key does not sanitise arbitrary payload material.
The harness instead extracts an allowlisted set of facts — exit status, exception
class names, `WinError`/`errno` codes — and reports only those. A diagnostic that
names the failure without quoting the stream.

Teardown was also reordered. It previously closed stdin, closed the stderr reader,
then waited — but closing a buffered stream while the reader thread is still
blocked in `read` can block on the buffer lock, and both callers reached it while
the child was alive. Reproduced against a live child, the old ordering did not
finish within twelve seconds and left the child unreaped. The corrected order
closes stdin, waits for exit, terminates only the exact test-owned process if it
does not, and drains stderr only after exit is confirmed; the same child tears
down in 0.50 s.

Consequently `DesktopPassed` was false for that run and the final desktop build,
VSIX packaging and artifact-dependent backend regressions were not reached. The
simulated workflow remains fake-provider supplemental evidence, not native
Phase 3 acceptance.

**Two dependency advisories are recorded, not fixed** — `cross-spawn` (high) and
`minimatch` (low), both transitive and dev-only via ESLint, neither reachable from
the two production dependencies. See `docs/security/DESKTOP_DEPENDENCY_ADVISORY.md`.

The 12 failures are recorded in §2.16 of the evidence document. All twelve now
have confirmed tracebacks. **Ten are corrected** in this tree — child environment
(2), mocked AppContainer harness (6), the unavailable-runner argument validation
(1) and the receipt reconciliation (1), each fixing a POSIX assumption in a test
without changing production behaviour. **All twelve are now resolved.** The last two -- both git
inspection nodes -- were a genuine Windows repository compatibility limitation,
not a malformed fixture: `git init` on Windows records `core.symlinks = false`
and `core.ignorecase = true`, which the allowlist rejected. Production now
accepts exactly those two keys with exactly those values (§2.21). This is the
only production behaviour change in this candidate.

The Phase 3 node that the interrupt landed on **passes on Windows**: 1 collected,
1 passed, 0.98 s, exit code 0 (§2.22). That is fake-platform test evidence, not
native Phase 3 acceptance, and no observer, synchronization, privacy or shutdown
logic was changed.

| Check | Result (corrected tree) |
| --- | --- |
| Backend pytest (`tests/`) | **1739 passed, 12 skipped** (1751 collected) |
| Ruff (`aether`, `tests`) | **All checks passed** |
| mypy (`aether`) | **no issues found, 166 source files** |
| Desktop tests | **194 tests, 193 pass, 1 skip** |
| Desktop ESLint | **clean** (`--max-warnings 0`) |
| Crash integration (`coding-execution-crash.integration.test.ts`) | **6/6 scenarios** |
| VS Code extension `npm test` | **8 passed** |
| `git diff --check` | clean |

The single desktop skip is the pinned-3.12.10 prerequisite, and it is the
honest one: the check does not pretend to have run it.

The skip count above is the **uncompiled-tree** state, which is the baseline
this document records. It is genuinely conditional: if
`apps/vscode-extension` has been compiled, row 1 below stops skipping and the
test runs and passes for real (verified - the count becomes 9). Neither state
is better evidence than the other, because they describe different trees. The
recorded number is the one that holds without a prior build, so that it can be
reproduced from a clean checkout.

The skips come from **8 reasons**, which is worth stating because
the counts differ and the difference has been mistaken for a missing test:

| # | Node | Reason |
| ---: | --- | --- |
| 1 | `tests/coding/test_interop.py::test_actual_typescript_extension_payload_is_consumed_by_backend` | extension not compiled |
| 2 | `tests/test_model_integration.py::test_local_model_runtime_smoke` | `AETHER_RUN_MODEL_INTEGRATION` unset |
| 3 | `tests/test_phase2_activation_b.py::test_project_junction_redirect_is_refused_without_elevation` | Windows junction |
| 4 | `tests/test_phase2_bounded_read.py::test_junction_escape_refused_without_elevation` | Windows junction |
| 5 | `tests/test_phase3_workspace_layout.py::test_workspace_junction_substitution_refused` | Windows junction |
| 6 | `tests/test_phase2_vault_key_protection.py::test_windows_key_acl_is_protected_and_owner_only` | native Windows ACL |
| 7 | `tests/test_phase2_vault_key_protection.py::test_windows_vault_directory_acl_is_owner_only` | native Windows ACL |
| 8 | `tests/test_phase2b_stage3_corrections.py::test_narrative_unreadable_by_windows_acl_fails_closed` | Windows access-denial semantics |
| 9 | `tests/test_phase2b_stage4_migration.py::test_built_wheel_contains_the_verified_migration` | hatchling not installed |
| 10 | `tests/test_wp03_status_single_source.py::test_recorded_artifact_digests_match_the_actual_files` | VSIX artifacts not built here |

Rows 3-5 share one reason, which is why eight reasons produce ten skips (nine
when row 1 has been built out). Row 1 has been observed in both states and
passes when it runs, which is the only reason it is trusted as an environment
skip rather than a hidden failure. Row 10 is likewise a build artifact: it
skips because the VSIX is absent here, not because the digests disagree.

Every one is an environment fact, none is a code gap, and none is a pass.

There is no randomness-relaxed rerun. The concurrent-receipt failure from
checkpoint 12 is now a deterministic barrier test, not a flake to be rerun away.

### A defect the desktop suite caught that review did not

`_is_complete_approved_revision` could never return `True`. Its first guard
required every step of the revision to be proven, while its only caller
reaches it with fewer steps proven than the plan contains. Partial promotion —
the entire purpose of the helper — was dead code.

A two-step approved plan whose first step had been applied, verified and
receipted across a restart therefore stayed `PAUSED` forever and reported
`recovery_task_unresolved`. Nothing failed, because the evidence was sound;
the task simply never progressed. That is the failure mode recovery code must
not have, and it took a real multi-step integration run to surface it. Fixed in
`60b746f`; pinned by 6 tests that build a genuine two-step plan through
`build_coding_plan`, and restoring the old guard fails
`test_one_proven_step_out_of_two_is_a_complete_revision`.

---

## 2. What checkpoint 13 closed

Six parts. Each "closed" claim names a test that fails if the behaviour is
reverted; the table in `WP03_CLAIMS_INDEX.md` carries the node IDs.

### A — Artifact and VSIX identity

The packaged extension is byte-reproducible **within a platform**, and the
artifact identity was, until this correction, **not reproducible across
platforms**.

**Historical identity — retained as superseded evidence.** Canonical VSIX SHA-256
`a652a5c16fe2029e46f05d2e7b2a247a7bbe13ff8af4bac2ba45169571f215ad`,
`inventorySha256` `509e5292a8ceb594accfb824fb8ac2869337365edef4396b8d00dc46d867cebc`.
This is retained as historical evidence and is now superseded. It cannot be
reproduced today from any candidate with the current toolchain, and its original
per-entry inventory was never preserved, so it cannot be audited entry by entry.
It is not overwritten to match a newly observed digest.

**Why it was not reproducible.** A Windows checkout with `core.autocrlf=true`
shipped CRLF in three packaged entries — `extension/.gitignore` (8 sequences),
`extension/package.json` (60) and `extension/readme.md` (62) — for 130 bytes of
content difference in a build whose compiled JavaScript and `ws` dependency were
byte-identical to the Linux build. Two further differences were structural rather
than content: the two archives emitted `package.json` and `README.md` in opposite
order, and stamped external attributes `0100666` against Linux's `0100644`. The
old canonicalizer normalized timestamps but preserved all three of the others, so
it solved one platform difference out of four.

**Correction.** Line endings are pinned at the source — `.gitattributes` sets
`text eol=lf` on each extension packaging input, and `tsconfig.json` sets
`newLine: "lf"` — so the packaged bytes agree rather than being normalized in
flight. The canonicalizer now derives the archive from content alone: entries
sorted by path, every timestamp 1980-01-01, every entry stored, every external
attribute `0100644`, fixed version tuple. It refuses rather than normalizes
encrypted entries, ZIP64, unsupported compression, duplicate paths and
size mismatches, and `--verify` rejects any archive that does not re-canonicalize
to itself.

**Accepted identity, reproduced on both platforms.** Canonical
`0edd3d7dc9f6ef0d2bf33b2f23e20225bcf0a6e1ef07b95ecd4f6a2223d0ff1d` with
`inventorySha256` `6c291e1ab084c119a4bab30aab2efca20f51694354346009beefde8c673863d6`
over 30 entries. Two independent builds on Linux at the published candidate
`44dac93` produced byte-identical canonical archives and inventories, differing
only in the raw archive's packaging clock. Two independent Windows builds then
reproduced **both digests exactly**. The record is
`docs/engineering/WP03_VSIX_ARTIFACT_IDENTITY.json` and the 30-entry reference
inventory is `docs/engineering/WP03_VSIX_REFERENCE_INVENTORY.json`, so the
identity can be audited entry by entry without a binary artifact.

The corrected inventory digest is **not** unchanged from the historical build:
that one was `509e5292a8ceb594accfb824fb8ac2869337365edef4396b8d00dc46d867cebc`. It is unchanged from the pre-correction *Linux content*
inventory of the same content, which is the meaningful comparison — the content
never differed on Linux, only the archive representation. Two different claims
were being run together; this is the narrower, correct one.

Chronology, because it matters for what each measurement attributes to: the
correction was first measured at the unpublished predecessor `47f789c`
(canonical `0edd3d7dc9f6ef0d2bf33b2f23e20225bcf0a6e1ef07b95ecd4f6a2223d0ff1d`, inventory `6c291e1ab084c119a4bab30aab2efca20f51694354346009beefde8c673863d6`); the published candidate `44dac93`
then reproduced that measurement on Linux and was independently reproduced on
Windows. The accepted identity belongs to `44dac93`.

An artifact that does not match this identity is refused at preparation and
re-checked at the launch boundary, so a mismatched build cannot become eligible
for native acceptance.

### B — Recovery, identity and replay evidence

- **B(i)** Partial-plan promotion requires agreeing grant, consumption and
  receipt evidence; uncertain or open-intent work stays recovery-required;
  conflicting evidence is refused rather than arbitrated. 7 tests.
- **B(ii)** Replay is refused on a fresh authenticated session, after a crash
  *following* consumption, and after root re-registration. Root registration
  grants identity authority for recovery reads and nothing else. 6 tests.
- **B(iii)** `ReceiptStore.close()` races were real: one SQLite connection
  shared across threads with no lock. Close now waits for in-flight writes,
  post-close writes report `receipt_store_closed`, and eight concurrent writers
  all land. 4 tests.
- **B(iv)** `WP03_WINDOWS_IDENTITY_REVIEW.md` states four reasons the POSIX
  result does not transfer and recommends a handle-based design — as a
  recommendation, explicitly not implemented. 9 guard tests, including a
  forbidden-claim scan.

### C — Proposal-operation lifecycle

Capacity, cancellation, delivery and cleanup are closed as one contract:

- A result is delivered **once**; a second take reports
  `proposal_result_already_delivered`.
- Observation freshness is re-checked **at retrieval**, not only at inference,
  so a result that went stale while queued is withheld as
  `coding_context_stale`.
- Cancelling a completed-but-undelivered operation settles as
  `cancelled_after_delivery` and scrubs the evidence; cancel after actual
  delivery still invalidates the proposal, and a repeated cancel is idempotent.
- Disconnect, stale-observation listeners, TTL expiry and capacity eviction all
  invalidate undelivered completed proposals and release source authority.
- Capacity is bounded (2 concurrent, 32 retained, 300 s TTL) and refusal is
  reported as `proposal_operation_capacity`, never a silent drop.

14 tests. Mutation proof: reverting take-once plus retrieval freshness fails
three of them.

### D — Git review completeness and threat matrix

The review surface previously showed a silently truncated excerpt, so a
reviewer could approve a change while reading a prefix of it. That is a
consent defect, not a formatting one.

- `GitFileEvidence` now carries `content_digest` (SHA-256 of the whole
  reviewed payload), `content_bytes` and `truncated`. The contract refuses a
  truncated record with no digest, a malformed digest, or a byte count smaller
  than the excerpt it claims to contain.
- `aether/coding/review.py` builds those records: protected paths refused,
  binary payloads flagged as binary rather than mangled, payloads above 64 MiB
  refused rather than partly read, and `bind_context()` refuses a context
  payload that does not match the reviewed digest.
- `is_protected_relative` now also refuses private-key material the older
  separator heuristic missed — `id_rsa`, `id_ed25519`, `.ssh/`, `.gnupg/`,
  `.aws/` and keystore suffixes. Failing closed hides one file from review;
  failing open discloses a credential.
- `WP03_GIT_THREAT_MATRIX.md` records each threat with the mechanism that
  answers it, and — the part most likely to be discovered the hard way by an
  operator — the legitimate configurations the policy deliberately refuses:
  submodules, worktrees, alternates, `.gitattributes`, filters, textconv, merge
  drivers, partial clone, symlinks, hooks.

35 tests. The public Git surface remains exactly `status()` and `diff()`, both
argument-free: no generic shell, no arbitrary Git RPC, no remotes, no network.

### E — AppContainer smoke-test readiness

Not a run. `WP03_APPCONTAINER_SMOKE_PREP.md` states the fixed-payload procedure
as concrete observations — token identity, capability set, job containment,
positive and negative I/O against synthetic paths, loopback denial seen by a
host listener, child-token inheritance, timeout termination, host-only cleanup,
crash reconciliation.

The preserved checkpoint-12 ACL work is now pinned structurally. A mutation
test showed the first version of these guards could not fail: deleting a grant
still matched the constant definitions elsewhere in the file. Both mutations
(drop the grant, weaken the readback) now fail the suite.

28 tests. The document records the runtime archive as **not downloaded, not
executed, not pinned**, and separates the embeddable candidate interpreter from
the pinned dev interpreter.

### F — Claims and evidence index

`WP03_CLAIMS_INDEX.md` pairs each claim with the pytest node IDs that would fail
if it were reverted, and `test_wp03_claims_index.py` checks the index against
the test tree. A renamed or deleted test fails the suite instead of leaving a
citation pointing at nothing. The index also has a **Not claimed** section.

The first mechanical check found eleven invented node IDs in my own draft. That
is the argument for the check, not an embarrassment to hide.

---

## 2b. Checkpoint 14 — the launch contract was unsafe

Two P0 defects were found by independent review, and both were real.

### The campaign had mutation authority it claimed not to have

`Start-IsolatedSession.ps1` set `AETHER_ACCEPTANCE_MODE=fixture`. The backend
reads that variable as *fixture activation*: acceptance-fixture storage plus an
`ActivationScope`, which sets `mutation_enabled=True` and enables
production-trusted grant issuance and edit execution. The campaign was
documented as metadata-only. Its own "disabled" list named only Phase 3, and
Phase 3 being off does not turn Phase 2 mutation off.

The launch now uses the ordinary non-fixture path with an explicit isolated
database and a metadata-only marker. The backend validates that contract before
opening storage and refuses to start (exit 4) if any fixture or
controlled-activation variable is present — absence of a variable is not
evidence, because a launch can inherit one. Every non-observational request is
refused in the backend with `metadata_only_launch_refused`; pairing, metadata
observation, invalidation and disconnect still work.

34 process-boundary tests spawn the real service and attempt each forbidden
operation. Disabling the request gate fails 20 of them.

One of those tests had to be fixed before it was worth anything: it exited 2
because the child interpreter was a bare system Python, which looked identical
to a clean refusal. It now resolves an interpreter that can actually import the
backend and asserts on the refusal payload.

### Pids were trusted as identities

`Stop-IsolatedSession.ps1` recorded pids at launch and terminated them at
shutdown. A pid is reusable, so that is a bet that whatever occupies the number
is ours. Processes are now bound to (pid, creation ticks, parent, executable
path, executable SHA-256), verified immediately before any signal, and the tree
is re-enumerated at shutdown so descendants created after the launch snapshot
are seen. Anything unprovable is left running and reported as
`cleanup-uncertain` (34) or `ownership-unverified` (35). No image-name killing.

Ownership evidence is now written immediately after launch, before any startup
check that could abort — previously such a failure stranded a running process
with no record at all.

### Launch verification said less than it appeared to

- The real-database baseline was hashed at **shutdown**, so containment compared
  the campaign against itself and could never fail. It is captured before
  launch, persisted, and compared including SQLite sidecars.
- A missing candidate database was SKIP-then-success; it is now FAIL/BLOCKED.
- Readiness must be sustained; listener ownership is checked against the
  campaign tree; synthetic workspace hashes are verified unchanged.
- Containment is canonical path comparison with reparse refusal, not
  `StartsWith`.
- The checkout is revalidated clean at the recorded commit immediately before
  launch.
- Artifact identity records real hashes for the Electron image, package
  metadata, interpreter, every backend module, desktop sources, lockfiles and
  the canonical VSIX — and states in the record itself what those hashes do
  **not** prove.

### Overstated closures corrected

- **Git review.** `main.ts` still showed a native message box with bounded text
  and asked the user to authorise inclusion. `aether/coding/review.py` is
  imported by **no production path**, so citing it as an implemented control
  was false. The inclusion path now refuses with
  `repository_review_surface_unavailable`. A truncated excerpt plus a digest is
  not full review.
- **Worker capacity.** Two defects, one of them two layers down.
  `cancellation_unconfirmed` did not count against proposal admission, so an
  unkillable *operation* stopped reserving a slot while its computation might
  still be running. Separately, Git inspection held its one slot with
  `async with semaphore:` around `asyncio.to_thread` - and leaving that block
  on cancellation releases the semaphore while the thread and its Git
  subprocess are still alive. The limit read as honoured with work behind it.

  The slot is now acquired explicitly and released by a done-callback on the
  inspection future, held in a set so the event loop cannot collect a pending
  future before its callback runs; the await is shielded, so cancelling the
  waiter does not touch the thread. Both are pinned by regressions that fail
  when the old form is restored.
- **AppContainer canaries.** The negative-access table named `%USERPROFILE%`,
  the real `%APPDATA%` database and `%SystemRoot%\System32\config`. Those are
  exactly the locations a reviewer cannot consent to having probed, and they
  make the test depend on the host's ACLs. They are replaced by
  campaign-created synthetic canaries; the runner stays `UNAVAILABLE` and the
  runtime pin stays unset.

### The VS Code campaign was never staged

The layout had `vscode-user-data` and `vscode-extensions` directories and no
script that ever put anything in them. "Prepared" described directories.

`Prepare-VSCodeCampaign.ps1` is now a separate, reviewable stage that the owner
can run and inspect without anything starting:

- verifies the reviewed `Code.exe` by SHA-256, refuses a reparse point on the
  path, and refuses an executable inside the owner's `.vscode`;
- refuses a campaign root inside the user profile, and a reparse point above it;
- stages the exact canonical `.vsix` (`a652a5c1…`, full hash in the record) into
  the isolated extension directory and re-hashes the copy;
- builds a three-file synthetic workspace and records each digest;
- writes `preparation.json` recording status
  `PREPARED-NOT-AUTHORIZED-NOT-RUN`, every path and hash, the launch
  requirements, and a `notProven` list.

That `notProven` list is the point. Preparation proves the artifacts exist and
are the ones reviewed. It does not prove the extension loads, that pairing
succeeds, that observation receives metadata, or that the backend accepts the
workspace — none of which has run. **Status: PREPARED / NOT AUTHORIZED / NOT
RUN.**

## 2c. Checkpoint 15 — the launch contract was not actually integrated

CP14 built a correct metadata-only backend contract and tested it by spawning
the backend with an environment the tests constructed themselves. The
application never passed that environment. Three defects, all real.

### The application dropped the metadata-only contract

`resolveBackendLaunchSpec()` in `main.ts` had no metadata-only branch at all.
It read `AETHER_ACCEPTANCE_MODE`, `AETHER_FIXTURE_DB` and the ordinary
per-user application-data directory - and nothing else. So a campaign that set
`AETHER_METADATA_ONLY_LAUNCH=1` and an explicit `AETHER_APP_DB` got a backend
launched in the **ordinary** mode, against **per-user storage**, with mutation
available. The marker was discarded silently; the database path was discarded
silently. Every CP14 backend test passed, because none of them went through the
resolver.

The resolver now lives in `electron/launch-spec.ts` as a pure function of an
explicit context, so it can be tested without launching the application, and
`main.ts` delegates to it with no decisions of its own. Metadata-only mode:

- is requested by **presence** of the marker, matching the backend (`0` is a
  request, not "off");
- forwards the marker verbatim and the database path;
- requires an absolute path inside the `AETHER-Phase2-MetadataOnly-*` namespace;
- refuses `AETHER_ACCEPTANCE_MODE`, `AETHER_FIXTURE_DB`,
  `AETHER_PHASE3_AUTHORIZATION`, `AETHER_GIT_EXECUTABLE`, `AETHER_REVIEW_DB`,
  `AETHER_REVIEW_NARRATIVE`, `AETHER_REVIEW_DEV_SEED`;
- never falls back to ordinary storage, and never selects the controlled entry.

Seven tests exercise the real resolver; two of them spawn the **real backend**
from the spec it produces and assert authenticated readiness, that
`coding.pairing.create` succeeds, and that `task.create` is refused with
`metadata_only_launch_refused`. Removing the metadata-only branch fails five.

### The campaign created roots the backend refuses

`validate_metadata_only_launch()` rejects fixture-marked storage;
`New-CampaignRoot.ps1` named every root `AETHER-Phase2-Fixture-*`. The campaign
as written could not have launched. There is now a separate
`AETHER-Phase2-MetadataOnly-*` namespace with its own validated layout
(`<root>/storage`), and the fixture refusal is **unchanged** - a fixture path
nested inside a campaign root is still rejected. The PowerShell tooling refuses
to adopt a fixture root at all, and the source contract asserts both markers
match `app_storage.py` and differ from each other.

### A legacy session could still be signalled

`Stop-IsolatedSession.ps1:123` read:

```
$verified = -not $identityKnown -or (Test-ProcessIdentity ...)
```

An identity-absent record therefore reached `CloseMainWindow()`, which posts
WM_CLOSE and terminates the application. The else-branch above had just decided
*not* to act, and had populated `$rootProcess` only for reporting - so the
bypass contradicted the branch it followed. It is now
`$identityKnown -and (...)`. Both signal paths also verify the **exact process
object** they will signal, not a pid re-resolved afterwards: the forced path
does `$target = Get-Process`, verifies `$target`, and calls `$target.Kill()`.

The honest limitation is documented in the script: this is check-then-act over
Windows process APIs, not a kernel binding. A Job Object with
`KILL_ON_JOB_CLOSE` is the real fix and is **not implemented**. The failure
mode that occurs in practice is refusing to terminate something unprovable
(exit 34/35), not killing a stranger.

### Provider capacity survived only until eviction

CP14 counted `cancellation_unconfirmed` against admission, but TTL eviction and
capacity eviction both remove the *record* - and a removed record is not
evidence that the worker stopped. Provider work now holds an independent
reservation keyed by operation id, released only when the operation settles
cancelled/failed/stale or completes. Admission counts reservations whose record
is gone, and neither eviction path will drop a reserved record.

Five tests: past the 300-second TTL, under retention pressure, ten repeated
admission attempts while work stays active, release after confirmed
termination, and an orphaned reservation with no record at all. Removing the
release call fails three; releasing on unconfirmed cancellation fails four.

### Dependency security

`cross-spawn` 7.0.6 → 7.1.0 via a `package.json` `overrides` entry, fixing two
critical Windows injection advisories. `npm audit` reports 0 vulnerabilities.
The package remains dev-only (`eslint`), and appears nowhere in
`dist-electron/`. Committed separately.

## 2d. Checkpoint 16 — the campaign could still be talked into its own defeat

Four defects, each found by asking what the code would do if the peer were
hostile rather than cooperative. None of them are framework bugs; all are this
project's own gates, checked against their own stated purpose.

### The admission gate was a list of operation names

CP15 gave the metadata-only launch an allowlist. An allowlist of *kind* is
necessary and not sufficient: `coding.context.authorize` is on it, and the
same kind asks for metadata (fine) or for the buffer (not fine). The
difference is in the payload, so the payload is where it is now decided;
`includeSource` and `includeDiagnostics` are refused independently, a missing
flag is refused rather than defaulted, and `project.register` is confined to
`synthetic-workspace` *inside* the campaign root by canonical containment.

Two things the first version of the tests did not catch, and the reason the
tests changed rather than the claim: a grouped case asking for **both** flags
passed while a mutation that removed the diagnostics guard alone went
undetected, so each flag is now asserted on its own; and a traversal literal
was refused by the *name* check before containment was ever consulted, so the
containment proof needed an impostor directory - correct name, wrong parent.

### Admission was mistaken for authority

`register_project` granted every registered root `fs.apply_approved_edit`,
`fs.undo_edit` and `fs.search` regardless of launch mode, so a peer the channel
had admitted could acquire capabilities the campaign claims the process does
not have. `LiveBridge` now takes `metadata_only` and constrains the granted
set.

Writing that, the obvious move - strip `fs.read_file` too - turned out to
**break observation entirely**: the shared resource layer authorizes
`fs.read_file` merely to bind an editor URI to a registered root
(`coding/workspace.py`), so without it the campaign cannot even name the editor
and fails with `capability_outside_root_scope`. The capability set therefore
keeps it, with the reason recorded at `METADATA_ONLY_PROJECT_CAPABILITIES`, and
the test asserts the property that actually matters - that none of the kinds
which could turn that authorization into a read (`coding.sources.authorize`,
`coding.repository.inspect`, `coding.goal.start`, `edit.execute`) is admitted.
The tidier-looking test would have been vacuous.

### Every coding refusal was reported as a protocol error

All eleven `BackendClient` coding calls expected only their success kind. The
backend answers a refusal with `live.error`, so the *correct* behaviour of the
backend surfaced in the desktop as `malformed backend protocol frame` - a
message that is neither true nor actionable, and which would have hidden the
campaign's own refusals from whoever read the log. Each call now accepts
`live.error`; removing it from a single call fails the boundary test.

### The sustained-session check could not report what failed

The launcher sampled liveness in a loop and reported the exception text, so a
session that died on sample 3 and one that died on sample 300 produced the same
output. `Test-Sustained` now records every sample, the count, and the first
failure, and reports that rather than the last exception. `Test-ChannelEndpoint`
replaces a check that had been written against `Invoke-BackendPing`, a function
that does not exist - it performs a real WebSocket 101 handshake and **does not
claim authenticated readiness**, because the channel requires a pairing key the
launcher does not hold. The Electron profile check no longer greps for
`<userData>/aether`; it asserts canonical containment of the profile and
ordinary-database separation.

### What this checkpoint does not establish

Nothing above ran on Windows. The 9 PowerShell scripts have **not** been parsed
on Windows since CP15 changed them (see §3), so all of the launcher work in this
checkpoint is unverified on its target platform. That is the largest open risk
here, and it is a re-run of `Test-ScriptSyntax.ps1` away from being either
confirmed or falsified.

## 2e. Checkpoint 17 — the last reads, and which candidate the evidence covers

Checkpoint 16 closed four gates. This one closes two that survived it, and
corrects a set of documents that had drifted from the code.

### The retained capability was still reachable through registration

CP16 kept `fs.read_file` in the metadata-only capability set because the
resource layer authorizes it merely to bind an editor URI to a root. That was
correct and is unchanged. What CP16 missed is that the *same* capability gates
`reconcile_after_root_registration`, which proves a historical post-image by
reading the target file (`_recovery_resolver().read_target(intent)`). A
campaign database carrying inherited mutation intents therefore had a path to a
real read, through registration, using a capability retained for identity.

Registration now never initiates reconciliation under a metadata-only launch,
and startup refuses to become ready when the journal holds any mutation intent
at all. The regression plants genuine journal rows whose digests *agree* with a
real file on disk - so a passing result cannot be explained by the evidence
failing closed - and asserts the file is never opened, while the ordinary
bridge with the same state still reconciles. Removing the guard fails that test
on the read assertion, not on a shape mismatch.

### Three paths designated the workspace; two of them were wrong

The backend accepts exactly `<root>/project/synthetic-workspace`.
`Start-IsolatedSession.ps1` created `<root>/project/workspace`, which no
backend check would accept - a mismatch that fails only at launch, on the
owner's host. The name is now a single shared constant, checked against the
Python constant so the two cannot drift, and the acceptance path requires the
*designated* directory rather than any directory with a matching basename.

The distinction is not pedantry: a basename check accepts
`project/decoy/synthetic-workspace`. The original test suite proved this by
passing a mutation that reverted the exact-path check to a basename check -
every existing case was refused by an earlier guard. The nested-substitution
case was added, and the mutation now fails.

### Preparation was described as verification

The runbook said a build-only run established that "dependency install,
typecheck, unit tests and packaging succeed". `Prepare-Candidate.ps1` performs
`npm ci`, two builds and VSIX packaging. It does not install backend
dependencies, run pytest, run desktop tests or run extension unit tests. The
runbook now separates four stages with four commands and four evidence records,
and a test fails if preparation grows a test invocation.

`Test-CandidateVerification.ps1` is new: a detached worktree at the candidate,
`uv sync --locked` into a candidate-local environment, CPython 3.12.10 required
exactly, and recorded provenance including the resolved `aether` package path.
The owner's editable backend installation is not used or modified.

This sandbox produced an unplanned demonstration of why `--locked` matters.
Rebuilding the environment with plain `pip install` resolved `fastapi 0.165.1`
and `opentelemetry-api 1.46.0` against a lock that pins `0.163.1` and `1.45.2`.
Eighteen unrelated tests failed, because FastAPI's telemetry module calls
OpenTelemetry's `get_logger` with three positional arguments and the newer API
does not accept them. Nothing in this repository changed. `uv sync --locked`
refuses that resolution instead of performing it.

### The probe and the report

The sustained condition could never carry its reason: PowerShell binds
`& $Condition $detail` by value, so every failure reported the generic "failed
at sample N" while the condition knew exactly what was wrong. Conditions now
write into a shared hashtable.

The WebSocket probe checked only that a 101 arrived. It now compares
`Sec-WebSocket-Accept` against `base64(SHA-1(key + GUID))` and reads until the
header block terminates, because a single `Read` can split the status line from
the headers. It remains explicitly **unauthenticated transport evidence**: the
channel needs a pairing key the launcher does not hold.

### Both owner syntax passes recorded; neither covers the current bytes

Two real Windows results now exist - CP14 at `4e9cc78` and CP15 at `b3dd790`,
both 9/9 parsed, both `CampaignExecuted: false`. The previous document said
CP15 had not been parsed; it has been since, and that sentence is corrected.

**The current scripts are still NOT PARSED ON WINDOWS**, and CP17 edits three
of them again. This remains the largest open risk, and no amount of local
structural testing substitutes for it.

Two further document corrections: the syntax evidence described an owner
campaign as "authorized" - no application campaign has been authorized - and
the runbook carried an abbreviated VSIX digest (`46a5c54e…`) plus a
"mutations/runner disabled" framing. The digest is now the full canonical value
and inventory identity; the framing now says authority is *absent*, not
switched off.

## 2f. Checkpoint 17 stabilization — the reads behind the readiness claim

The reviewer found two more ordering defects, and asked for two diagnostics to
be stated precisely rather than waved at. No new capability was added.

### 2f.1 Readiness was reported before it was established

`main()` emitted `channel.hello` and then constructed `TrustedComposition`, and
only *after both* checked whether the campaign database carried inherited
mutation intents. The consequences are not cosmetic:

- a peer received an **authenticated success hello** from a process that was
  about to refuse, so the refusal looks like a mid-session failure rather than
  a refusal to start;
- the composition was **constructed over the state it was meant to reject**,
  and construction is where journal, consumption, vault and receipt stores are
  opened and startup reconciliation can run.

The first pass moved the gate ahead of composition construction but left hello
between the two checks. The reviewer caught the residual: a *secondary*
mismatch - the file probe saying fresh while the composition's own journal view
disagreed - could still occur **after** a successful hello. The fix moved hello
to the one place where nothing that can refuse remains ahead of it.

The order is now, and is asserted as a structural invariant by
`test_hello_is_not_emitted_before_the_composition_freshness_check`:

1. the read-only file probe, before the composition exists;
2. `TrustedComposition.build`;
3. the composition's own `recovery_is_fresh()`, cross-checked against the probe;
4. `channel.hello`.

Step 1 is what stops an inherited database *before* recovery processing can
begin; step 3 is not a substitute for it and does not replace it. A mismatch
refuses (`recovery_state_inconsistent`) for **every** campaign, not only
metadata-only ones — a readiness decision should not be narrower than the
readiness claim.

Both probes are read-only (`mode=ro`), never create or migrate a journal, and
treat "unreadable" as not fresh rather than as empty.

There is exactly one hello emission on the startup path, and it is
unconditional: making it conditional on a composition existing would withhold
readiness from launches that legitimately carry no composition (the
controlled-entry and review paths). An earlier draft of this correction did
exactly that and made those launches hang waiting for a hello that never came;
`test_phase3_controlled_channel.py` caught it.

### 2f.1a A journal with no intents is not clean storage

The journal probe answers one question: are there mutation intents? That is not
the same as "has this campaign ever run". A database can inherit a grant ledger
whose intents were all resolved, leaving nothing for the journal gate to see
while still holding the authority that produced them, the consumption records
that prove they were spent, and the receipts binding them to real effects.

`metadata_only_database_carries_no_history` answers the second question. It is
read-only, and it counts rows in every table that can carry historical
authority: `exact_approval_grants`, `exact_approval_grant_state`,
`exact_approval_grant_events`, `exact_approval_grant_consumptions`,
`approval_records`, `tasks`, `task_plans`, `task_steps`, `task_events`. It also
checks the separate receipts database (`<name>.receipts.sqlite3`).

`schema_migrations` is deliberately excluded: it is the migration ledger, it
holds two rows in every store including a brand-new one, and it carries no
authority. Including it would make every campaign refuse, so
`test_fresh_campaign_storage_is_accepted_by_both_probes` exists to catch that
mistake specifically.

A refusal here reports `inherited_campaign_history` and deliberately does not
report *which* table or how many rows: that would tell the peer how much history
the host holds.

### 2f.1b The startup contract is "unused storage", not "no known tables"

The history probe in §2f.1a was still the wrong *shape*. It listed tables, and it
missed an entire database: `TrustedComposition` creates
`<name>.consumption.sqlite3`, whose schema in
`backend/aether/core/grants/consumption.py` holds `capability_grant_budgets`,
`capability_grant_consumptions` and `capability_grant_attempts` — historical
authority records the list did not name.

Adding those three tables would have fixed the instance and preserved the
defect. A list of known artifacts can only cover what was known when it was
written, and the next store someone adds is invisible to it by construction.

**The contract is now inverted.** A metadata-only campaign is disposable: it is
created once, runs once, and is discarded. So its storage must be *unused*, and
"unused" means the storage directory is **empty**. `metadata_only_storage_is_unused`
checks exactly that, read-only, before `open_application_store` creates the
schema and before any composition creates the four sidecars
(`.consumption.sqlite3`, `.journal.sqlite3`, `.receipts.sqlite3`, `.vault`).

Two properties follow, and the second is the one worth having:

- an artifact the code knows about makes the directory non-empty;
- **an artifact nobody anticipated also makes the directory non-empty.**

`_METADATA_ONLY_SIDECARS` still exists, but only to *explain* a refusal, never to
decide one. The historical probes from §2f.1a are kept as defence in depth; they
are no longer the contract, and this document no longer claims that a table
inventory proves fresh storage, because it does not.

A missing storage directory counts as unused — a campaign whose storage does not
exist cannot have inherited anything. An **unreadable** directory does not: it
is treated as used, because unreadable is not the same as empty.

This applies only to disposable metadata-only campaigns. Ordinary application
storage is untouched: refusing a used store would make the application unable to
start twice, which is the normal case, not an error.

### 2f.1c A metadata-only campaign cannot be ready without storage or composition

The unconditional hello is still correct for ordinary, review and controlled-entry
launches — a review surface is independent of the trusted tier, so failing closed
there does not remove readiness. A metadata-only campaign has no such fallback:
its entire purpose is a trusted composition over disposable storage.

Two narrow refusals were added, both before hello:

- `campaign_storage_unavailable` when the campaign store cannot be opened;
- `campaign_composition_unavailable` when `TrustedComposition` cannot be built.

Both are scoped to `metadata_only_root is not None` and neither changes any
other launch shape. Reporting readiness without either would advertise a campaign
that cannot serve a single metadata read.

### 2f.2 Resolution could launder a substituted workspace

The designated-workspace check resolved both paths and compared the results. If
the designated directory is moved aside and a link is put in its place, both
resolve to the same target and the comparison **passes** - so a substituted
workspace was indistinguishable from the real one.

Lexical validation now happens on both paths *before* any resolution: the
requested path, the campaign root, and the designated workspace are each
rejected for reparse components on their names as they appear on disk. The
in-campaign redirect case was added because the outside-root case could not
detect this; the outside-root test passed even with the designated-path check
removed, which is precisely why both tests exist.

### 2f.3 The two diagnostics, stated exactly

**The "ninth" skip.** There are ten skipped tests, but only eight skip reasons.
The discrepancy is one reason covering three tests: "directory junctions are a
Windows reparse-point mechanism" skips
`tests/test_phase2_activation_b.py::test_project_junction_redirect_is_refused_without_elevation`,
`tests/test_phase2_bounded_read.py::test_junction_escape_refused_without_elevation`
and `tests/test_phase3_workspace_layout.py::test_workspace_junction_substitution_refused`.
The complete set is recorded by node ID in §1.

**The intermittent desktop failure.** It was `not ok 52`, test
`the complete metadata-only observation workflow` in
`apps/desktop/tests/launch-spec.metadata-only.test.ts`, with diagnostic
`capability_outside_root_scope: the coding handler refused the request` and
duration ~440 ms.

It is **not** a timing flake and must not be recorded as "passed on rerun".
It occurred during CP17 work in a tree whose backend module still carried the
CP16-era capability set - `fs.inspect_file` and `fs.open_folder` without
`fs.read_file` - while the desktop test already exercised the CP17 flow. The
resource layer needs `fs.read_file` to bind the active editor to a root, so the
refusal is deterministic. Reproduced deliberately by restoring that capability
set: 2 of 2 runs failed with the identical node, diagnostic and duration. With
the correct set, the test passes 193/193 across repeated full runs.

The honest reading: the tree was momentarily inconsistent, not the test. The
underlying hazard - that a stale module produces a *confusing* error rather
than a clear one - is why §1 records node IDs for skips and why the capability
constant carries its rationale in the code.

### 2f.4 Verification script corrections

`Test-CandidateVerification.ps1` gained what the owner's procedure needs:
adopting an already-verified detached worktree (`-AdoptExisting`, which proves
the tree is a worktree of *this* repository, detached, clean and at the
candidate, rather than trusting the path), a hard version **and architecture**
pin read from the interpreter itself (`AMD64`, 64-bit), and
`UV_PYTHON_DOWNLOADS=never` plus `--no-python-downloads` so a missing pinned
interpreter is a stop rather than a silent download.

It also no longer assumes `pip`: `uv sync` does not install pip, so
`python -m pip freeze` fails in exactly the environment this procedure creates.
Provenance comes from `uv pip freeze --python`, falling back to
`importlib.metadata`. Every environment variable it sets is captured and
restored.

## 2g. Commit preservation and the correction artifacts

Two commits exist beyond the published candidate and both are preserved
unrewritten:

| Commit | Parent | What it is |
| --- | --- | --- |
| `2127842` | `b992c83` | the CP17 stabilization correction |
| `8f35b9f` | `2127842` | the ordering and clean-storage correction recorded in §2f.1/§2f.1a |

Neither is published. **The remote remains at `b992c83`** and the publication
freeze is in force: no candidate is pushed until the owner's focused pinned
dependency verification result is collected and reviewed.

### 2g.1 Patch artifacts

See `WP03_OPEN_BLOCKERS.md` §B-2: the first export of these artifacts **mislabelled
two of them**. Two files were produced by the same `git format-patch
b992c83..HEAD` command under different names, so their identical SHA-256 values
reported in that delivery were a duplicate, not a corroboration. The reviewer
caught it. The set below is the corrected one, with each name matching exactly
one range.

| Artifact | Scope | SHA-256 |
| --- | --- | --- |
| `exports/cp17-correction-1-2127842.patch` | `-1 2127842` | `bca6c1e5e12820748cca44e92554b3de7c2623ad9e9e485c7f077573d35857b3` |
| `exports/cp17-correction-2-08c839b.patch` | `-1 08c839b` | `1fd6efde4f071c0e42a701bf0f9d3156f01d435f1708d9a47ea833f5d552ee7b` |
| `exports/cp17-corrections-b992c83-to-0f33432.patch` | `b992c83..HEAD` (3) | `eba9024d966b91662dbd5e2f90845db8d5bed26fb5a3291a258191c3dab9c42e` |
| `exports/cp17-full-line-a0916da-to-0f33432.patch` | `a0916da..HEAD` (5) | `03b957929996a344b2539094c9d96975f9e821957338fd639a592ee1195b75f2` |

Four artifacts, four distinct digests. **Verified by reconstruction**: each was
applied to a tree exported from its own base commit and the resulting tree hashes
compared against `0f33432`. A patch that has not been applied somewhere is a
claim about a patch, not evidence of one.

**What "commit-preserving" does and does not mean.** The patch preserves the
author, date, message, diff and the original commit SHA in its `From` header.
Replaying it on a different base produces a *different* object name, because a
commit's name covers its parent as well as its content. That is inherent to git,
not a defect in the artifact: the work is preserved and identifiable, while the
exact object identity belongs to this repository's history.

## 3. Windows acceptance: prepared, not executed

`WP03_WINDOWS_ACCEPTANCE_RUNBOOK.md` is an executable PowerShell 5.1 procedure
covering artifact capture, isolated sessions, campaign roots and metadata-only
launch. 92 structural guards hold it together
(`backend/tests/test_wp03_windows_acceptance_scripts.py`), each asserting a
property of the scripts themselves rather than of a run.

No campaign has been run and none is authorized. The Arena sandbox has no
Windows host and no `pwsh`, so nothing here can produce a Windows result.

The **owner** has run the syntax-only stage four times on Windows, all under
Windows PowerShell `5.1.26100.9818` with 0 failures and `CampaignExecuted: false`.
The first three parsed 9 scripts; CP17 parsed **10**:

| Candidate | Checkpoint | Archive SHA-256 |
| --- | --- | --- |
| `4e9cc78` | CP14 | `5ED6038A203DA58C4BCC9D28EF8DBDCE29F90C85AE9D3BF3488394550C88226D` |
| `b3dd790` | CP15 | `E9D61D96B0035E6A658C4A6C3D1452F6F5F735DAA1B928A1AFFBC8778BAEB7FF` |
| `a0916da` | CP16 | `EF8636676A1A1E0A75C57592B474C2DDFFB2F63D210B762D53DB7F09730A146A` |
| `b992c83` | CP17 | *not archived; 10 scripts parsed* |

All three are real Windows results, recorded verbatim in
`WP03_WINDOWS_SYNTAX_EVIDENCE.md`. They are narrow ones: they prove nine files
parsed on 5.1, that no stage works and that no campaign ran.

**The published candidate is now covered.** CP17's parse result arrived and
covered all ten scripts, including the new `Test-CandidateVerification.ps1`.

**The unpublished correction is not covered.** Its scripts changed again and
have not been parsed on Windows. Its result must not be inferred from CP17's,
for the same reason CP17's could not be inferred from CP16's: a parse covers the
bytes it was given.

The owner has also completed **candidate-local locked dependency installation**
for `b992c83` on Windows: CPython `3.12.10` 64-bit, `uv 0.13.8`, 45 packages
installed from the candidate's own `uv.lock`, locks unchanged, candidate clean,
original checkout preserved, `Tests executed: false`, `Application launched:
false`. The pinned runtime and a locked environment now exist on the owner host.
That is a **dependency-preparation** result: it establishes the environment
exists and matches the lock. It does not establish that any test passed.

The owner also prepared an isolated detached CP16 worktree at
`D:\AETHER-WP03-Build-3156b81daaa2487692881589339788bf\source`: source
preparation passed, the original checkout was preserved, the candidate was
clean, all three lockfiles were hashed, and no dependencies were installed and
no application was launched. That is a **preparation** result - it is not a
dependency-installation result, not a test result, and not acceptance.

No sentence anywhere may present a POSIX result as Windows evidence, and
several suites exist specifically to catch that drift.

---

## 3a. Native backend authentication at `12ab439`

The standalone backend diagnostic now has an **owner-executed Windows result**.
It is recorded here at exact candidate scope, and it is not generalized past the
commit it was produced against.

**Candidate.** `12ab43924af0d4bd675bb935a29bcbd6549a4ab6`, tree
`a16e1507d18d0e900795f472df23c9ab2fcfc10f`.

**Native PowerShell parser (owner-reported, Windows).** 17/17 passed.

**Native descendant observation regression (owner-reported, Windows).** 36/36
passed.

**Carried forward unchanged:** process identity 31/31 at `ffde986`, shutdown
verdict 16/16 at `ffde986`. Neither was re-run for this candidate and neither is
re-claimed here.

### The one authorized backend diagnostic

A single disposable metadata-only backend diagnostic was separately authorized
and executed by the owner. Recovered original stdout, verbatim:

```
classification  verified
frameOutcome        complete
bytesReceived       440
frameBytes          440
bodyBytes           436
pythonVersionMatches  True
elapsedMs           593
exitedNaturally     True
terminated          True
readerStopped       True
bytesDiscardedBeyondFrame  0
stderrStopped       True
stderrBytesDiscarded  0
stderrBytesDrained  0
cleanupOk           True
a correctly authenticated channel.hello was received
```

`STDOUT_BYTES=478`, `STDERR_BYTES=0`, `RELEVANT_RUNTIME_PROCESSES=0`,
`CHANNEL_LISTENERS=0`.

Ordinary storage and extended ordinary storage fingerprints were unchanged.
Approved artifacts, lockfiles and historical evidence were unchanged. The final
candidate checkout remained clean. The recovery was read-only; no backend
relaunch occurred.

Evidence root (owner host):

```
D:\AETHER-A-Evidence-5b02b5d18c3c4e649c469a7920b63c6a\wp03-backend-diagnostic-12ab439-8b1b26ed2d094686acb82d888e9e58a3
```

Campaign: `campaigns\AETHER-Phase2-MetadataOnly-startup-diag-20261206T204406Z`

Owner-reported digests, reverified locally during read-only recovery:

| file | SHA-256 |
| --- | --- |
| `startup-diagnostic.stdout.txt` | `F930CFA338B6C05ED82DB5CA363A844A226E5F30A63BFF7B598FE64F58AD2C5F` |
| `startup-diagnostic.stderr.txt` | `E3B0C44298FC1C149AFBF4C8996FB92427AE41E4649B934CA495991B7852B855` |
| `campaign.jsonl` | `0F358320ABAED15AA84D57657FDA390BDD4FB7D0AB6CB030151B3F4E26C1C18B` |
| `native-backend-diagnostic.log` | `5A26FDAC32D7BD62B2915C98FDE07AC1DCC525AEF0F9F46248231FB130A0D1C3` |

### What this establishes, and what it does not

**Established.** The real backend, launched by the real native wrapper on the
owner's Windows host, emitted a correctly authenticated `channel.hello` and
cleaned up its Python child naturally.

**Established, separately.** The PowerShell wrapper itself failed on that run,
and its full structured cleanup assessment was not completed. The failure was
`NonStringKeyInDictionary` while writing the execution-observation evidence line,
raised **after** two execution samples and three descendants had been observed and
**before** the classification was reported. The classification was therefore
measured and then lost.

**NOT established.** The original failed Electron startup verdict and the failed
automated shutdown verdict stand exactly as recorded. They are not rewritten
here, and this diagnostic does not supersede them. A standalone harness that
reads stdout itself is a different execution path from Electron's
`BackendClient`; success in the former is not evidence about the latter.

---

## 3b. Evidence control flow corrected, and P1 implemented

Candidate scope: this commit's parent is `b38f4aa6`; the work below is the next
direct child.

### The evidence control-flow regression

`Test-BackendStartupDiagnostic.ps1` had two source-confirmed defects introduced
by the previous correction, both fatal under `Set-StrictMode -Version 2.0`:

1. `Write-EvidenceOrReport` was **invoked** before it was **defined**. The
   definition sat roughly thirty lines below the first call.
2. `$script:evidenceWriteFailures` was **read** at the first evidence write and
   **initialised** several hundred lines later. Under StrictMode 2.0 that is a
   terminating error, so the counter would have aborted the campaign it existed
   to protect.

Both are corrected: the helper is defined in the function-definition region at
the top of the file, and the counter is initialised exactly once, before the
first evidence-writing operation, and is never reset. Cleanup uncertainty still
outranks evidence-write failure (`exit 18` precedes `exit 19`), and the
classification is still reported before either.

Every evidence-writing path now routes through the failing-open writer -- six
sites, not the three that carried the observed lineage. The `helper-identity`
write precedes the classification; the `wrapper-timeout` write precedes a
`Stop-Campaign -Code 17`; the `helper-unverified` write precedes the `exit 18`
cleanup verdict. Any of those raising would have replaced the outcome the
operator needed to see.

### The serialization regression

`tools/windows/Test-EvidenceSerialization.ps1` is a standalone native check that
needs no Python, no Electron and no backend. It lifts `ConvertTo-EvidenceLineage`
and `Write-EvidenceOrReport` out of the shipped diagnostic with the same
`Get-FunctionText` convention the descendant-observation and shutdown-verdict
regressions already use, so it runs the shipped bodies rather than copies.

It asserts: the integer-keyed map is refused by `ConvertTo-Json` (the reported
`NonStringKeyInDictionary` fault); a three-identity map converts with exact
Int64 ticks that survive a JSON round-trip; an empty map becomes an empty array
and not `null`; the actual `Write-Evidence` accepts the converted form and the
written ticks remain exact; a controlled write failure is counted and does not
raise; and the tally accumulates without being reset.

**Native execution: NOT RUN.** PowerShell is unavailable in this environment.

### P1

Implemented in `backend-client.ts`; see
`WP03_ELECTRON_PYTHON_STARTUP_COMPATIBILITY.md` §9. The demonstration is Linux
execution. It is **not** a reproduction or resolution of the owner's original
native Electron startup failure, and it is not described as one.

---

## 3c. Compiled artifacts needing rebuilding

`backend-client.ts` is compiled by `tsc -p tsconfig.electron.json` into
`apps/desktop/dist-electron/`. That directory is gitignored and is not present in
this workspace, so **no compiled artifact was produced, and none is claimed**.

Rebuilding after this commit requires owner approval and would regenerate:

- `apps/desktop/dist-electron/electron/backend-client.js` -- the file that
  actually carries the P1 correction at runtime;
- `apps/desktop/dist-electron/electron/backend-client.js.map`, if source maps are
  emitted;
- `apps/desktop/dist-electron/package.json` -- written by
  `scripts/write-electron-package.js` during `npm run build:electron`, which is
  why it is listed even though its content does not change;
- `apps/desktop/dist-electron/electron/main.js` and every other module under
  `dist-electron/electron/` and `dist-electron/shared/`, because the build
  recompiles the whole `tsconfig.electron.json` project rather than one file;
- any packaged VSIX or installer that embeds `dist-electron/`, which is
  explicitly out of scope here and must not be rebuilt in this checkpoint.

Nothing was rebuilt. No VSIX was repackaged.

---

## 3d. Native-02 metadata-only campaign and automated shutdown (`42155f1e`)

Owner-reported native Windows execution at baseline `42155f1e` (compiled
`backend-client.js` SHA-256
`8C15FBA92CC16EE4FE033D3D287A871F377D2CD651987427A66ADF399B8E2C9A`):

- **Campaign:** `campaigns\AETHER-Phase2-MetadataOnly-native-02-20261206T214805Z`
- **Evidence root:** `D:\AETHER-A-Evidence-5b02b5d18c3c4e649c469a7920b63c6a\wp03-native-campaign-42155f1-b61be37a7772486da1d0a7e4bbb11586`
- **Native process/storage startup:** PASSED (ordinary storage, extended storage, approved artifacts, lockfiles and synthetic workspace unchanged).
- **Actual Electron integration:** **FAILED** (`offline: Backend channel failed closed`, `Phase 3 surface unavailable: backend_unavailable`, console: `Error occurred in handler for 'desktop:phase3-state': Error: unsolicited or invalid backend response`). Startup authorization consumed; campaign must not be reused.
- **Native automated shutdown:** **PASS** (`SHUTDOWN_EXIT=0`, `GRACEFUL_SHUTDOWN_VERIFIED=True`, `NATIVE_AUTOMATED_SHUTDOWN=PASS`, `status=clean`, `schemaSupported=true`, all four recorded PIDs matched: `5352, 21420, 24500, 14364`, `closeAttempted=true`, `closeAccepted=true`, `exitObserved=true`, `gracefulRequested=true`, `gracefulSucceeded=true`, `observedAbsent=true`, `forcedTermination=false`, `identityRefusals=[]`, `unverified=[]`, `survivors=[]`, `portOwnersAfter=[]`, remaining relevant runtime processes `0`, recorded PIDs remaining `0`, channel listeners `0`, storage/artifacts/lockfiles/synthetic workspace unchanged, original campaign events preserved, candidate checkout clean, shutdown timestamp `2026-12-07T03:06:32Z`).
  - Accepted for this offline-session scope; do not infer successful shutdown of a healthy paired backend session.
- **Owner-reported evidence hashes:**
  - `native-startup.log`: `AD0813DBA6075CD396F96E0717CAF8DF6AF88A3AA0301645C0DC8D009AC7D90C`
  - `native-shutdown.log`: `1349104A8BAF7560CADAF92A24140C22953585414D3963A85C523E435974D83B`
  - `owner-ordinary-storage-after-shutdown.json`: `24B24600335E3B98AD202E2458CF5270FC94380281A198549FC650FAC36B9A3E`
  - `final campaign.jsonl`: `173CB3EFEB0AC7599792B07AEF855B1D013D51294B4941B1BDE062AE7E3AE8C9`

---

## 3e. Native-03 observed Windows evidence and Native-04 infrastructure corrections (`de458078`)

### Native-03 disposition (retired permanently)

Native-03 ran on Windows 11 (PowerShell 5.1, CPython 3.12.10, Microsoft VS Code 1.146.0):

- **Accepted observations:** clean pinned candidate and verified artifacts; isolated AETHER desktop startup; authenticated local backend readiness and synthetic ping; metadata-only refusal handling without loss of the authenticated backend channel; ordinary AETHER database preservation; exact two-file synthetic workspace preservation; trusted pairing initiation; loopback WebSocket transport sustained for 16 seconds across nine successful samples (`authenticated: false`, transport log SHA-256 `D9198BCE95657FAF34ED201B0A798459605B48E2D4A8B6801D28FAEAAF3A8DFB`, campaign journal SHA-256 `50AA2675416241FB50A67C443267E85845AC81E575797C8B3E9F78D94A9366BB`); listener owned by campaign backend process; zero foreign or non-loopback listeners.
- **Failed VS Code integration:** direct `Code.exe --install-extension` launched an unintended graphical VS Code instance (root PID 27540, timed out, 0 installed companions); incomplete two-flag isolation touched `%USERPROFILE%\.vscode-shared\sharedStorage\state.vscdb`; automatic update activity spawned `CodeSetup-stable-fd90a6deb021003d28f232fd2199a70348aa3d28.exe` (later cancelled/disabled via `update.mode: none` under controlled recovery); Chromium cache/logging path errors; independent guarded shutdown exited all 7 processes with code 0 (`17064`, `22196`, `11236`).

### Native-04 infrastructure corrections (post-`a574325` rejection)

Candidate `a574325` was **rejected** by independent review because `-GracefulOnly`
was declared without guarding `$target.Kill()`, the `Prepare-VSCodeCampaign.ps1`
helpers were defined after `exit $exitPrepared`, `Test-VSCodeIsolationSupport`
relied on `code.cmd --help`, `Get-OrdinaryVSCodeStateFingerprint` only recorded
`fileCount`/`lastWriteUtc`, `Write-CampaignVSCodeSettings` lacked containment
and `settingsSync.enable=false`, and `lastTermination` was never assigned.

Those discrepancies are now corrected in executable paths:

- **Graceful-only enforcement (`Stop-IsolatedSession.ps1`):** `if ($GracefulOnly)`
  guards the forced-termination loop before `$target.Kill()`, reporting failure
  and preserving surviving processes with `$forcedTermination = $false`.
- **Reachable VS Code helpers (`Prepare-VSCodeCampaign.ps1`):** `Resolve-VSCodeCliEntryPoint`,
  `Test-VSCodeIsolationSupport`, `Get-OrdinaryVSCodeStateFingerprint`,
  `Compare-OrdinaryVSCodeStateFingerprint`, and `Write-CampaignVSCodeSettings`
  are defined before `exit $exitPrepared` and invoked during preparation.
- **Version-specific capability detection:** `Resolve-VSCodeCliEntryPoint` parses
  the exact `cli.js` path from `bin\code.cmd`; `Test-VSCodeIsolationSupport`
  verifies `user-data-dir`, `extensions-dir`, and `shared-data-dir` in `cli.js`.
- **Ordinary-state integrity:** `Get-OrdinaryVSCodeStateFingerprint` records
  per-member relative path, byte length, and SHA-256 with reparse-point refusal
  and `absent`/`unchanged`/`modified`/`unverifiable` comparison outcomes.
- **Update & sync prevention:** `Write-CampaignVSCodeSettings` enforces
  canonical campaign containment (`Assert-InsideRoot`), refuses overwrite, and
  sets `update.mode: none`, `extensions.autoUpdate: false`,
  `extensions.autoCheckUpdates: false`, `telemetry.telemetryLevel: off`, and
  `settingsSync.enable: false`.
- **Termination telemetry (`backend-client.ts`):** `stopSession` records
  `internal_fallback_kill` before `session.child.kill()`, and `start()` resets
  `lastTermination` per generation.
- **Native-04 status:** **BLOCKED** pending independent review, controlled
  Electron rebuild, and explicit owner authorization. Arena Linux results are
  not Windows acceptance.

---

## 3f. Phase 4 ledger — C1 local freeze, 2026-12-07

**C1 passed locally on Windows.** Tested source commit
`4c9efb69ec19fd4ddfcaace9727b3a56addaf92f`, parent
`97fb723f9517f138a230916b85d2f741183227e8`, tree
`65dbcfd929c957f60270cd5b2096099106966770`. The C1 ledger/index publication is a
separate documentation commit. Neither C1 test launches VS Code or Electron.

| Gate | Windows PowerShell 5.1.26100.9818 result | Retained evidence |
| --- | --- | --- |
| `Test-C1PreparationContract.ps1 -Parent D:\wp03-c1-tests -Keep` | Exit 0; 63 passed, 0 failed/skipped; completion marker present | `D:\wp03-c1-tests\verification-8ad7ea29d33d4fbda2b65f8cca9aa279\run.json`; fixture `D:\wp03-c1-tests\wp03-c1-2daaace7a9e44dbd94c7bb80ea5bcda1` |
| `Test-PreparationIntegration.ps1 -Parent D:\wp03-i-dfb5671e2095 -CandidateCommit 4c9efb69ec19fd4ddfcaace9727b3a56addaf92f -KeepRoots` | Exit 0; 128 passed, 0 failed/skipped; 18 roots | `D:\wp03-i-dfb5671e2095\run.json`, `transcript.txt`, `stdout.log`, `stderr.log`, and per-case roots |
| `New-CampaignRoot.ps1 -Label buildonly` → `Prepare-Candidate.ps1 -CandidateCommit 4c9efb69ec19fd4ddfcaace9727b3a56addaf92f` | Exit 0; seven artifacts and three lockfiles bound to clean HEAD | `D:\wp03-b-93b1b4001b96\verification.json` (SHA-256 `796f806e27922615f111cf889d6d11e3c11fef12f656132b228bee504062b186`) and `transcript.txt` |

The first genuine attempt on `97fb723…` exited 1 (50 passed, one failed,
later stages not reached) on the present-workspace no-write snapshot. The
diagnostic saw only the three directory last-write timestamps lagging staging;
the harness now refreshes metadata before comparison and still compares paths,
attributes, last-write timestamps, lengths and content hashes. The failed
attempt and diagnostic are retained at `D:\wp03-i-cf4a6b49901e` and
`D:\wp03-d-393eca686215`. The corrected commit was rebuilt offline before its
fresh synthetic and genuine runs.

Portable Node 22.22.3/npm 10.9.8 and CPython 3.12.10 AMD64 were selected by
process-local PATH; execution policy was process-scoped `RemoteSigned`.
`npm` resolved to `npm.ps1` and `npm.cmd` separately to the same portable tree.
Locked checkout-local `npm ci` used a scratch copy of a cache verified against
282 desktop and 123 extension Windows x64 lock entries (383 distinct tarballs).
Dependency lifecycle scripts were disabled after reviewing download fallbacks
in `esbuild` and `@vscode/vsce-sign`. The build did not need an Electron runtime.

The artifact record SHA-256 is
`6ff8e240ac261272472eabfe3e1f8561430b0204330f17f3158f351637c1e489`.
Canonical VSIX SHA-256:
`0edd3d7dc9f6ef0d2bf33b2f23e20225bcf0a6e1ef07b95ecd4f6a2223d0ff1d`;
30-entry content digest:
`6c291e1ab084c119a4bab30aab2efca20f51694354346009beefde8c673863d6`;
generated inventory **file** SHA-256:
`4cdcd08e32fd9871b8a7d046f43d50ec5f8e560f74f38ae807020c8500577f22`.
The genuine run used `-VerifyExistingArtifacts` and separately reviewed
`Code.exe`, `code.cmd` and Microsoft-release `cli.js` identities. The
reference comparison is in
`D:\wp03-c1-tests\cli-reference-2616c2ac01174d63a8a2c246db9b9b86\review.json`
(SHA-256 `8790ebc47767ed29bbd7cda6e098a27f733d16a945fef9742f8a49196e9208c3`).

At the C1 freeze, operational installation and GUI launch remain closed.
C2 (isolated installation and receipt), C3 (GUI and authenticated metadata),
and C4 (graceful shutdown proof) require their own checkpoint. Native-04 remains
unauthorized; Phase 4 acceptance remains open.

---

## 3g. Phase 4 ledger — C2–C4 checkpoint, 2026-12-07

**Source candidate:** `315d84239c330b9e3134c16cf728e188600ff4fa`, parent
`56fb203ee0c0aefd2fb93d6a7d7c3db6e925f08b` (frozen C1), tree
`26e500214e4e838abaf8f595e94ba1eae0629a4f`. The separate ledger/runbook commit is
for publication; use the exact clean source candidate for the artifact and
campaign identity. See the [claims index](WP03_CLAIMS_INDEX.md) for the
requirement-to-test mapping and the [Native-04 owner runbook](WP03_NATIVE04_OWNER_RUNBOOK.md)
for separate authorization checkpoints. Native-02 and retired Native-03
remain historical.

| Gate on the source candidate | Result | Retained evidence and SHA-256 |
| --- | --- | --- |
| `New-CampaignRoot.ps1 -Label buildonly` → `Prepare-Candidate.ps1 -CandidateCommit 315d84239c330b9e3134c16cf728e188600ff4fa` | Seven outputs, all 30 desktop output files and three lockfiles; 37 distinct artifact/lockfile files plus two evidence copies in `D:\wp03-b-e4df91fda4ad\verified-artifacts` | `D:\wp03-b-e4df91fda4ad\verification.json` — `06686638207743b788bd2841c6391c3a33bdb8db3a67f86bb805bcd9e0fa584d` |
| `Test-C1PreparationContract.ps1 -Parent D:\wp03-s-74fac08ee284 -Keep` | 63 passed, 0 failed/skipped; synthetic fixture retained | `D:\wp03-s-74fac08ee284\run.json` — `497876d4c97cd7f649cd89e2e2e79a1991c2a9dc49c930e64aec3fc5529addb9` |
| `Test-PreparationIntegration.ps1 -Parent D:\wp03-i-a308c62c68e0 -CandidateCommit 315d84239c330b9e3134c16cf728e188600ff4fa -KeepRoots` | 128 passed, 0 failed/skipped; 18 roots retained | `D:\wp03-i-a308c62c68e0\run.json` — `44b693b4ea450e4faacfaa1c39bed87d8deb7a9aa8c406e87f36c2132cba4bf8` |
| `Test-ScriptSyntax.ps1` | 23/23 scripts parsed on Windows PowerShell 5.1.26100.9818 | `D:\wp03-ps-a25367eea935\syntax.log` — `980c4d003155ff4990797b6d63738060383a0930f4e18d27a3191674d5836284` |
| `Test-Native04Contract.ps1 -Parent D:\wp03-ps-671c38e55dcb -PythonExe <pinned CPython>` | 49/49; console probes, fixture extraction, receipt, process and TCP facts | `D:\wp03-ps-671c38e55dcb\native04-contract-ce72632bfa2c\run.json` — `8fdc399a12c2ee4e77be6b3c3c44cf46fbf124d711697016faa9e2769b607abd` |
| `tsx --test --test-concurrency=1 tests/native04.test.ts tests/pairing-clipboard.test.ts tests/backend-client.lifecycle.test.ts` | 46/46 on portable Node 22.22.3; both desktop TypeScript projects passed `tsc --noEmit` | `D:\wp03-final-js-cd388cb2dd\lifecycle.log` — `e9c6379bd075bea18e87fd95c069839c4121b3ba9925ef5b0bea363a9c29087a`; `typecheck-status.txt` — `54bea1a63b42a040a2bd0de03e61f7145563e407d40654584226cd557447e546` |
| CPython 3.12.10 AMD64, `pytest` on `test_phase2_metadata_only_launch.py` and all `test_wp03*.py` | 475/475; two existing `SyntaxWarning`s; exact arguments in `command.txt` | `D:\wp03-final-py-151e3fc80f\regression.log` — `6e91cd20c1833304b0ae5a1c8da8a76bfce65cc264bc7b51832cf567b51ce42d` |
| Mocked `Invoke-Native04Stop -IncompleteAttempt` receipt guards | 5/5; missing review pins refused before process lookup; verified desktop-only path reached the guarded attempt write | `D:\wp03-c4-mock-d165c0849d\run.json` — `01c05bd7ad681218bd95c8a47ca84d5df2c2d4dfa96b04d1808517e20f975330` |

The offline build used process-local PATH and `RemoteSigned`; both portable npm
shims reported 10.9.8 with portable Node 22.22.3. Locked, checkout-local `npm ci`
ran against a scratch copy of 383 unique integrity-checked tarballs, covering
282 desktop and 123 extension Windows x64 lock entries. Dependency lifecycle
scripts and the reviewed `esbuild` and `@vscode/vsce-sign` download fallbacks
were disabled. Prior artifacts were retained in `D:\wp03-b-e4df91fda4ad\prior-artifacts`.
The reviewed driver is `D:\wp03-b-50acb9580b6c\build-driver.ps1` (SHA-256
`d5d3b33d194add8634c800ec87bc11d28cfdb55e93c0952781461f82febe0d26`), run with
`-Root D:\wp03-b-e4df91fda4ad -Candidate 315d84239c330b9e3134c16cf728e188600ff4fa`.
The same parent retains `transcript.txt` (SHA-256
`67626af88c510b5fadb523c4ae137deaac70fd26b65b1a579075d884ee900ceb`) and
`verified-inputs.json` (SHA-256
`7c75c5db956895414d4873c35039ee80b62dccbf989165b91cc4e8f25736747c`).

Build-only evidence is in `D:\wp03-b-e4df91fda4ad\AETHER-Phase2-MetadataOnly-buildonly-20261207T110525Z\evidence`:
`artifacts.json` SHA-256 `97f852741d09833b882796ec5d92876bb23635309726d91ddbe25363cd8c79e3`;
`desktop-outputs.json` SHA-256 `794804b8adef93a388f215907c48779013f5429a6462f16a7752adeb0708a3b5`.
The approved VSIX remained 218,888 bytes, SHA-256
`0edd3d7dc9f6ef0d2bf33b2f23e20225bcf0a6e1ef07b95ecd4f6a2223d0ff1d`;
the 30-entry **content** digest is
`6c291e1ab084c119a4bab30aab2efca20f51694354346009beefde8c673863d6` and the
inventory **file** SHA-256 is
`4cdcd08e32fd9871b8a7d046f43d50ec5f8e560f74f38ae807020c8500577f22`.
The read-only audit rehashed the checkout and archive files, both C1 logs and
the cited build and source-test evidence, and checked all 18 retained integration
roots for launch/install attempts: `D:\wp03-audit-50b6e591d4\run.json`, SHA-256
`b9b5319c641597f5ae6ac1efc2757fbb8ff4117a309fb8ee59b431652e93e3f9`.

**C2:** Isolated CLI install/list use CRT arguments and three distinct
directories. Static review of VS Code 1.146.0 explained staging
`extensions.autoUpdate: "off"` directly, the allowed install transformation
and why the index remains pinned: the CLI already writes `relativeLocation`
and `size`; the stale/obsolete cleanup paths have no matching entries in the
expected inventory. No pinned Code process ran. The native procedure needs a
disconnected host and disposable Windows user because CLI install can query
the Marketplace and the GUI retains its Windows AppUserModelID.

**C3:** The console-only Python probe identified the venv launcher and CPython
runtime separately. Electron runtime ZIP/member hashes were verified without
extraction; GUI startup, registration, one-time pairing and authenticated
metadata acknowledgment were covered by contracts or mocks. No VS Code
extension host ran and no Native-04 credential was issued.

**C4:** Signed shutdown dispatch and distinct exit classifications were
exercised with simulated facts or synthetic pipes. A native pass needs the
bound shutdown acknowledgment, accepted window closes, zero process exit
codes, listener removal and preservation. Incomplete attempts require reviewed
desktop evidence and any applicable install and GUI/process receipts; they
cannot pass. Disappearance alone provides no evidence of external force; the
classifier models that outcome when separate evidence establishes it.

The earlier signed-pipe failure (`D:\wp03-pyt-6228ba205d7c`) exposed a missing
`datetime` import; the next regression (`D:\wp03-pyt-59f232cf0240`) exposed two
structural failures in help text. Both attempts were retained, fixed and
rerun in fresh roots. The mock profile-guard harness failure
(`D:\wp03-c4-mock-b241ee06b0`) was corrected by using real scratch sentinels.
The supplemental audit retains the earlier audit roots and criteria corrections.
The campaign-facing scripts ran only in parse, preparation, preflight or
synthetic test modes.

---

## 3g. PR #38 Final Restricted Integration Checkpoint (`9b568fc`)

PR #38 (`https://github.com/Sharon-Davasia/A.E.T.H.E.R/pull/38`, targeting
`main`) consolidates the Phase 4 integration candidate on
`arena/fe75dbf4-a-e-t-h-e-r`:

- **Implemented & verified on Arena Linux:**
  - Python focused (9 suites): **452 passed, 0 failed, 1 skipped**.
  - Desktop TypeScript (`native04`, `backend-client.lifecycle`, `startup-refusal.interop`, `channel`): **55 passed, 0 failed, 0 todo**.
  - VS Code extension (`apps/vscode-extension` `tsc -p .` + `npm test`): **15 passed, 0 failed, 0 todo**.
  - Desktop Electron `tsc --noEmit -p tsconfig.electron.json`: **clean**.
- **Disabled / unfinished / restricted capabilities:**
  - **AppContainer production runner:** **UNAVAILABLE** until independent Windows isolation acceptance.
  - **Native-04 Windows campaign:** **BLOCKED** pending independent review, controlled Electron + VS Code extension rebuild, and explicit owner authorization.
  - **Owner-side Windows build & synthetic regression order:**
    1. Rebuild Electron (`cd apps/desktop && npm run build:electron`).
    2. Rebuild & package VS Code extension (`cd apps/vscode-extension && npm run compile && npm run package`), recording new reproducible VSIX SHA-256 without overwriting approved pins until independent review.
    3. Run synthetic PowerShell 5.1 regressions (`Test-Native04Contract.ps1`, `Test-C1PreparationContract.ps1`, `Test-PreparationIntegration.ps1`).
    4. Obtain explicit owner authorization before any Native-04 campaign.

---

## 4. Blocking limitations

1. **No pinned-interpreter acceptance.** The scoped CPython 3.12.10 results
   do not exercise the full Phase 4 flow on the current candidate.
2. **No Windows result for Native-04 acceptance.** Sections 3f–3g cover Windows
   build, preparation and synthetic verification. The independently authorized
   Native-04 sequence is still pending, as are native selected-source and
   diagnostics evidence.
3. **AppContainer runner `UNAVAILABLE`; trusted runtime pin unset.** Export and
   contract checks do not establish the runner's ACL, filesystem, process or
   network isolation.
4. **Real model/provider boundary unproven.** The fixture gateway's
   cancellation acknowledgement is not evidence that Qwen3.5-4B or any other
   provider stops. Confirmed and requested remain distinguished.
5. **Native approval UX unproven.** The fixture uses an injected confirmation
   callback, not a real dialog.
6. **Production mutation closed.** No ordinary workspace mutation, unisolated
   project execution, multi-resource grant/execution, cloud/RSI fallback or
   Phase 3 native effect is authorized.
7. **Git backing still unavailable for coding inclusion.** The policy is now
   defensible and the review evidence honest, but trusted-external-binary
   identity is unsolved: until an independently trusted Git executable and
   runtime identity exist, ordinary Git inspection remains fail-closed.
8. **Pinned bug-corpus gate open.** The [Master Spec Phase 4 gate](../architecture/MASTER_SPEC.md#phase-4---coding-assistant-and-vs-code-integration)
   requires dependency-aware patch plans and user-reviewed diffs, controlled
   writes without raw shell privilege, risk-classified local test execution,
   and success/failure receipts on a pinned corpus.

---

## 5. Host facts (owner-reported, not independently observed)

Windows 11 Home Single Language x64, build 26300; Acer Nitro AN5P16-73G2;
Core i7-14650HX; RTX 4050 6 GB; 15.73 GB RAM; PowerShell 5.1.26100.9818;
Python 3.12.10 AMD64; non-elevated, not in Administrators; 34/34 native exports
with no DLL load errors. Hypervisor presence was reported, so negative VM
processor flags are inconclusive. These are reported facts, not observations
made by this workspace. Do not repeat generic discovery, assume Pro or admin
rights, change BIOS/boot/VBS/Memory Integrity, or run an unauthorized campaign.

---

## 6. What this document does not authorize

No merge, ordinary production mutation, unisolated project execution,
AppContainer activation, Phase 3 native effect, automatic cloud/RSI fallback, or
new Windows campaign is authorized by this status.

---

## 7. Campaign orchestration corrected (artifact identity approved)

The accepted artifact identity was approved and is authoritative: canonical
`0edd3d7d…`, inventory `6c291e1a…`, 218,888 B over 30 entries. Superseded digests
remain in the record as history, not as alternatives. Canonicalization itself is
closed; this section concerns only the campaign that would exercise it.

Five defects were found by reading the campaign as an operator would run it.

**The campaign asked for a consequence of a step it had not reached.** Production
creates the channel listener lazily inside `create_pairing_code()`, which runs
only when the owner clicks the pairing button. The launch stage required a
sustained WebSocket on 47652 as a startup condition, so it could not pass on a
correct system: the listener it demanded could not exist until an interaction the
campaign had not requested. The procedure was wrong, not production. The gate is
now five separate checkpoints — isolated startup, owner pairing, listener
ownership with sustained WebSocket readiness, authenticated exchange, shutdown
with verified cleanup — and the startup checkpoint deliberately requires only
process and storage. **Database creation is never treated as authenticated
readiness**, and a WebSocket upgrade is transport evidence, not authentication.

**The checkpoint was not a boundary.** The driver printed artifact identities and
continued into the launch, so an operator who did not read the output got the same
result as one who did. `-PrepareOnly` now prepares, verifies and stops with exit 0
before anything launches, and writes `owner-decision.json` recording which action
was taken. Pairing cannot be automated: the launch stage holds no pairing key, and
there is no code path by which it could pair on the owner's behalf.

**Enforcement was circular.** `Prepare-Candidate.ps1` described an artifact and
then checked it against its own description. It now reads the approved record,
requires the canonical digest to match exactly, opens every inventory entry from
the archive and recomputes its size and hash, refuses an archive entry the
inventory does not describe, and recomputes the inventory digest from its own
entries so a stale `inventorySha256` field cannot pass. A mismatch stops the
campaign rather than being repaired.

**Two different campaigns shared one description.** The metadata-only driver
launches Electron. It does not start VS Code and cannot exercise an extension
host. `RecordedVSCodeSha256` pins a `Code.exe` file; it is not an AppContainer
runtime trust pin, and the trust pin remains unset. `WP03_NATIVE_METADATA_ONLY_PROCEDURE.md`
states this per step, and instructs the owner to record that native extension
integration was **not** exercised if the manual checkpoint is skipped.

**What this does not change.** The native runner is still `UNAVAILABLE`, the
trusted runtime pin still `UNSET`, `AETHER_RUN_MODEL_INTEGRATION` still unset, and
the pinned bug corpus still not exercised. A green metadata-only campaign is one
gate, not Phase 4 acceptance. `pwsh` is absent here, so the four scripts were
validated structurally only — brace, parenthesis and here-string balance, plus an
undefined-variable scan. Windows PowerShell 5.1 syntax validation and preparation
are the owner's, before any launch is authorized.
