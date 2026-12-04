# WP03 Checkpoint 12 — Deferred, root-authorized recovery lifecycle

**Status: implementation complete and verified on supplemental CPython 3.11.2;
still not an acceptance claim.** Required CPython 3.12.10 acceptance has not
been established (see "Interpreter scope" below).

- Branch: `arena/fe75dbf4-a-e-t-h-e-r`
- Incomplete preservation checkpoint (preserved, not rewritten): `b97ab094f534fb4134a8e712a08d72a058509fcf`, parent `ca454a1cad895b669caf5f9ea1601aae2df2ebfa`
- Main baseline: `891deb53b1a0c7815d00a51b91fbcc17f551789a`

## What was wrong

`ResourceRegistry` deliberately starts every process with **no registered
roots**; re-registration after restart is the contract, and deterministic root
and resource ids do not restore authority. `TrustedComposition.build()`
nevertheless ran full reconciliation at startup, before any authenticated
project registration. It could not establish target identity, so it correctly
left work unresolved — but the lifecycle had no second stage to ever resolve
it. The integration test had compensated by expecting resolution without
restoring root authority, i.e. the test encoded the very assumption the
security check existed to refuse.

Two further defects were confirmed by review and fixed:

1. `MutationReconciler._reconcile_one` preferred the journaled `target_path`
   over registry resolution and fell back to `Path.read_bytes()`, so the
   composition-level root checks could be bypassed by the generic reconciler.
2. `_receipt_for` returned the *first* matching receipt, so ambiguous or
   conflicting duplicate evidence could be silently selected.

## What the implementation now does

**Stage 1 — startup (metadata only).** Persistence is opened and validated,
interrupted tasks are paused, and pending consumptions / open intents /
unresolved receipts are enumerated. Unused authority is revoked; consumed
authority is never changed. Root-dependent target reads are reported as
`DEFERRED` (`reconcile_authorization_deferred`) and no filesystem target is
opened. Backend communication becomes ready while affected mutations stay
blocked.

**Stage 2 — authenticated root registration.** `LiveBridge.register_project`
registers the explicitly selected root, then calls
`reconcile_after_root_registration(root_id)`, which returns a correlated
result. Settlement revalidates the historical root identity (volume, device,
file id), re-resolves the exact resource through `ResourceRegistry`, requires
the scope to permit recovery reads, and only then performs a bounded read
that refuses reparse points, symlinks, hard-link ambiguities, non-regular
files, oversize files, and any identity change during the read.

**Authorization unified.** Both recovery paths now read exclusively through
the intent-aware `read_target` resolver. The journaled path is treated as a
historical assertion, never as permission. If authorization is missing the
reconciler returns a specific deferred verdict *before* touching the
filesystem.

**Exact settlement.** A consumption and journal intent resolve only when task
identity, plan revision and hash, step identity and capability, exact
resource identity, approved argument and effect hashes, approval identity,
authoritative consumption identity, local projection, mutation intent
identity, snapshot identity and pre-image hash, a *unique* verified receipt,
intended and observed post-image hashes, and the current authorized target
identity all agree. Each disagreeing field reports its own reason code. The
settlement is idempotent across interruption, recomputes unresolved-task
gates and recovery reports after reconciliation, and a task is reported
resolved only when every recovery record naming it is settled.

Root registration grants **identity authority for recovery reads only**. It
does not restore a spent grant, does not restore lost plan bytes, and never
authorizes replay.

## Focused crash integration — 6/6 scenarios pass

`apps/desktop/tests/coding-execution-crash.integration.test.ts`, driven by a
real backend child with `AETHER_DEV_PYTHON` set to the repo venv. Each
scenario is an independent test so one failure cannot mask the rest. Every
row below re-registers the fixture root through the trusted registration
pathway and awaits the correlated result (no sleeps). Hashes were verified
against the expected pre/post images.

| # | Scenario | Fault boundary | Child exit | Before re-registration | Deferred result | Final state | Pending | Open intents | Receipts | Replay |
|---|----------|----------------|-----------|------------------------|-----------------|-------------|---------|--------------|----------|--------|
| 1 | consumed before File A mutation | after grant spend, before journal intent | yes (`offline`) | PAUSED, pending 1, intents 0 | `recovery_required` / `recovery_required` | PAUSED | 1 | 0 | none | refused |
| 2 | replaced before File A verification | after atomic replace, before receipt | yes (`offline`) | PAUSED, pending 1, intents 1 | `recovery_required` / `recovery_receipt_missing_or_ambiguous` | PAUSED | 1 | 1 | none | refused |
| 3 | verified File A receipt | after verified receipt, before promotion | yes (`offline`) | PAUSED, pending 1, intents 1 | `ready` / `recovery_settled` | **PARTIALLY_COMPLETED** | 0 | 0 | 1 (`f7139c96…`) | refused |
| 4 | consumed before File B mutation | after grant spend, before journal intent | yes (`offline`) | PAUSED, pending 1, intents 0 | `recovery_required` / `recovery_task_unresolved` | PAUSED | 1 | 0 | 1 prior (File A) | refused |
| 5 | replaced before File B verification | after atomic replace, before receipt | yes (`offline`) | PAUSED, pending 1, intents 1 | `recovery_required` / `recovery_receipt_missing_or_ambiguous` | PAUSED | 1 | 1 | 1 prior (File A) | refused |
| 6 | verified File B receipt | after verified receipt, before promotion | yes (`offline`) | PAUSED, pending 1, intents 1 | `ready` / `recovery_verified` + `recovery_settled` | **COMPLETED** | 0 | 0 | 2 unique | refused |

Observed file hashes (SHA-256):

- `File A` original `bb90d2b3…a42eeb914`; post `aecc013c…5ad8a8c76`
- `File B` original `bf9b927b…1c919edbe`; post `457f6353…e103c6ebd`

In every scenario the authoritative spend record is preserved (1 for File A
targets, 2 for File B targets), no new mutation was applied, and the replay
attempt was refused (`coding_session_unavailable`) both before and after
re-registration.

## Negative and repeated-recovery cases — 14/14 pass

`backend/tests/test_phase2_deferred_recovery_authorization.py` (new) drives
the real composition and executor with a real crash at a real checkpoint:

- startup without registered roots defers and reads nothing;
- startup completes and stays deferred even when the journaled target has
  been moved away (structural proof no read occurs);
- missing root authorization keeps recovery required;
- a substituted directory at the same path cannot settle;
- changed target contents keep recovery required;
- a missing receipt keeps recovery required and no receipt is fabricated;
- conflicting duplicate receipts are not arbitrarily selected;
- mismatched mutation-intent / consumption identity is refused with its exact
  field reason code;
- repeated recovery invocation is independently correlated and settles
  nothing twice;
- a second restart during settlement preserves the spend and leaves the task
  paused;
- attempted reuse of consumed authority is refused, and unused authority is
  revoked while consumed authority stays spent;
- the consumed-before-any-intent window stays pending with no intent;
- the generic reconciler never prefers the journaled path and never reads
  without authorization.

## Verification (supplemental interpreter only)

Backend venv is **CPython 3.11.2**; required **CPython 3.12.10 has not been
run** in this sandbox (`python3.12` is not installed). Results below are
supplemental and are labelled as such.

| Check | Result |
|-------|--------|
| Focused crash suite (6 tests) | **6 passed, 0 failed** |
| New deferred-authorization suite | **14 passed, 0 failed** |
| Full backend pytest | **1398 passed, 8 skipped, 0 failed** (plus 3 consecutive order-randomized runs, all clean) |
| Full desktop `npm run check` | **passed** (lint, typecheck, 183 of 185 renderer+electron tests with 2 skipped, 8 python tests with 2 skipped, electron build) |
| Full extension `npm test` | **5 passed, 0 failed** |
| Ruff (`backend`) | **All checks passed** |
| mypy (`backend/aether`, 162 files) | **no issues found** |
| `git diff --check` | **clean** |
| Runtime-manifest generator tests | 3 passed |
| Windows ACL module tests (POSIX-side) | 25 passed |

## Third defect found during verification — concurrent receipt loss

Full-suite verification intermittently failed
`test_two_interleaved_operations_each_resolve_their_own_consumption`. It was
not a flaky test. `ReceiptStore` shares one SQLite connection across
execution threads (`check_same_thread=False`) but, unlike `MutationJournal`
(11 lock sites) and `ConsumptionLedger` (15), it held **no lock at all**. Two
threads interleaving `BEGIN IMMEDIATE` on that single connection raise
"cannot start a transaction within a transaction", and the losing edit was
refused as `receipt_unavailable: ... receipt_write_failed` *after* its grant
had already been spent — a lost spend with a mutated-looking outcome.

`ReceiptStore` now serializes the whole begin/insert/commit sequence, and its
read paths take the same lock. A deterministic regression test
(`test_concurrent_receipts_are_not_lost_to_transaction_interleaving`) drives
eight threads through a barrier: it fails **6/6** without the lock and passes
**6/6** with it. The flaky interleaving test now passes **25/25**.

## Secondary implementation debt — resolved

The previously reported `no-any-return` diagnostics had one root cause: the
`ResourceRegistry._synchronized` decorator was typed `Callable[..., Any]`,
which erased every decorated method's return type. It is now a `TypeVar`
-preserving decorator, and two casts it had made redundant were removed.

- **Before this checkpoint:** mypy reported 6 errors —
  `aether/core/resources/registry.py:269`, `:401`,
  `aether/core/fs/executor.py:167`, `:385`,
  `aether/core/edits/executor.py:402` (the reported diagnostic), and
  `aether/core/apps/composition.py:1212` (unused ignore).
- **After:** `Success: no issues found in 162 source files`.

Pre-existing test debt inherited from the preservation checkpoint was also
repaired **in fixtures, never by weakening a gate**: four suites
(`test_phase2_receipt_evidence`, `test_phase2_execution_states`,
`test_phase2_mutation_journal`, `test_phase2_interruption_harness`,
`test_phase2_orphan_consumption`) constructed receipts without the plan /
post-image / consumption binding the checkpoint's own stricter gate requires,
and constructed reconcilers that relied on the removed journal-path read.
Those fixtures now bind the exact plan, post-image and consumption and grant
reads only through the intent-aware reader.

## Windows tooling review (review only)

- `tools/windows/generate_embed_runtime_manifest.py`: inventories the official
  `python-3.12.10-embed-amd64.zip` by SHA-256, refuses non-official archives
  unless an explicit synthetic-fixture flag is passed, enforces archive,
  expanded-size and file-count caps, and never extracts or executes the
  archive. Manifest generation is deterministic and normalizes names.
  **Reviewed only — the trusted runtime pin was not configured.**
- `backend/aether/coding/windows_appcontainer.py` plus the POSIX-runnable ACL
  tests were reviewed; the Windows-native paths remain **untested** because
  the native runner is **UNAVAILABLE**. No AppContainer activation, native
  effect or Windows campaign was performed.

## Outstanding acceptance blockers

- Proposal lifecycle remains a blocker.
- Git security remains a blocker.
- Candidate-specific Windows procedure remains a blocker.
- Native runner remains **UNAVAILABLE**.
- Windows-native ACL behavior is untested.
- Required CPython 3.12.10 acceptance has not been established.
- The protected CRLF/no-final-newline fixture is intact and unmodified
  (`backend/tests/fixtures/coding/line_endings/crlf_no_final_newline.py`,
  verified byte-for-byte: `\r\n` line ending, no trailing newline).

No merge, ordinary production mutation, unisolated project execution,
AppContainer activation, Phase 3 native effect, automatic cloud/RSI fallback,
or unauthorized Windows campaign is claimed or authorized by this status.
