# WP03 Checkpoint 12 — Incomplete Preservation Checkpoint

**Status: incomplete; not an acceptance claim.** This file records the preserved engineering state on branch `arena/fe75dbf4-a-e-t-h-e-r` before continuing the recovery-authorization lifecycle correction.

- Published baseline before this preservation commit: `ca454a1cad895b669caf5f9ea1601aae2df2ebfa`
- Main baseline: `891deb53b1a0c7815d00a51b91fbcc17f551789a`
- Focused crash test, most recent observed outcome: failed at `apps/desktop/tests/coding-execution-crash.integration.test.ts:320`; expected pending consumption count `0`, actual `1` (`1 !== 0`). The fixture process restarted, but verified-receipt recovery did not settle the consumption.
- Root cause confirmed: `ResourceRegistry` deliberately starts with no registered roots. Startup reconciliation runs before the authenticated project-registration pathway restores the selected root. Current target-identity checks therefore cannot authorize a target read and correctly leave recovery unresolved. Do not weaken that check or infer root authorization from journal, plan, receipt, or environment data.
- A bounded recovery-target reader and root-aware identity resolution are present, but the required two-stage lifecycle is not implemented: startup must defer root-dependent target reads, and successful authenticated root registration must trigger correlated deferred reconciliation and refresh task gates/reports.
- Generic `MutationReconciler` still needs to be unified with the trusted authorized target resolver; it must not use a journaled target path or `Path.read_bytes()` as independent authorization.
- The crash integration suite is not yet corrected to re-register roots and await a correlated result. Retain all six scenarios, test them independently, and add the requested negative/repeated-recovery cases without weakening expected values.

## Outstanding acceptance blockers

- Proposal lifecycle remains a blocker.
- Git security remains a blocker.
- Candidate-specific Windows procedure remains a blocker.
- Native runner remains **UNAVAILABLE**. Do not activate AppContainer, run native effects, configure the trusted runtime pin, or conduct a Windows campaign.
- Windows-native ACL behavior is untested.
- Previously reported mypy diagnostic: `backend/aether/core/edits/executor.py:402` — `Returning Any from function declared to return "Path" [no-any-return]`; recheck and resolve before acceptance.
- Required CPython 3.12.10 acceptance has not been established. Any supplemental interpreter result must be clearly labeled supplemental.
- Protected CRLF/no-final-newline fixture must remain intact.

## Previously observed validation (not full acceptance)

- Desktop `npm run typecheck`: passed before this preservation checkpoint.
- Focused backend Ruff and pytest set (`test_runtime_manifest_generator.py`, `test_phase2d_edits.py`, `test_phase2b_stage4_grants.py`, `test_coding_vertical_slice.py`, `test_phase2_consumption_recovery.py`): passed before this preservation checkpoint.
- `git diff --check`: passed before this preservation checkpoint.
- No focused crash-test pass, full backend suite, full desktop check, full extension suite, full relevant mypy run, or Windows-native validation is claimed.

No merge, production mutation, unisolated project execution, cloud/RSI fallback, native Phase 3 effect, or unauthorized Windows campaign is authorized by this status note.
