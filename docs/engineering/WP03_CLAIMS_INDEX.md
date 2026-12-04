# WP03 — Claims and evidence index

Every row names a claim this checkpoint makes and the *specific test node IDs*
that would fail if the implementing behaviour were reverted. The index is
machine-checked: `backend/tests/test_wp03_claims_index.py` collects the node
IDs from pytest and fails if a row names a test that does not exist or does not
run.

Two rules make the index honest rather than decorative:

1. **A claim with no failing-capable test is not a claim.** It goes in
   [Not claimed](#not-claimed) instead.
2. **Evidence is scoped to the interpreter that produced it.** Every row here
   was produced on CPython 3.11.2 on Linux. Nothing in this file is a Windows
   result, and nothing here establishes pinned-interpreter (3.12.10)
   acceptance.

---

## Part A — artifact and VSIX identity

| Claim | Evidence |
| --- | --- |
| The VSIX is byte-reproducible from a clean build and has a stable canonical SHA-256 (`a652a5c1…f215ad`). | `apps/vscode-extension/test/artifact-identity.test.ts` |
| The packaged file inventory is stable and complete (30 files, inventory digest `509e5292…67cebc`). | `apps/vscode-extension/test/artifact-identity.test.ts` |
| A rebuilt artifact that differs in any byte is rejected rather than accepted as equivalent. | `apps/vscode-extension/test/artifact-identity.test.ts` |

The runtime SHA-256 `4acbed6d…25a3c3` is recorded but **not pinned**; see part E.

## Part B — recovery, identity and replay evidence

### B(i) Recovery promotion

| Claim | Evidence |
| --- | --- |
| A partially applied plan is promoted only when durable grant, consumption and receipt evidence agree. | `tests/test_phase2_recovery_promotion_evidence.py::test_genuine_single_step_evidence_still_settles_the_task` |
| Uncertain or open-intent attempts stay recovery-required and are never auto-promoted. | `tests/test_phase2_recovery_promotion_evidence.py::test_never_executed_task_is_not_promoted_and_not_contradictory` |
| Malformed and conflicting evidence is refused rather than resolved by choosing a side. | `tests/test_phase2_recovery_promotion_evidence.py::test_conflicting_attempt_history_never_settles` |
| Unused authority is revoked on the promotion path while consumed authority stays spent. | `tests/test_phase2_recovery_promotion_evidence.py::test_settled_historical_record_blocks_promotion_permanently` |
| Recovery closure is idempotent across repeated invocation. | `tests/test_phase2_recovery_promotion_evidence.py::test_refusals_are_reported_on_the_composition_not_on_the_store` |
| A partly executed multi-step revision can settle as `PARTIALLY_COMPLETED` — the predicate that decides this is satisfiable at all. | `tests/test_phase2_partial_revision_promotion.py::test_one_proven_step_out_of_two_is_a_complete_revision` |
| A receipt from another plan revision, an unknown step, or a duplicated receipt identity never justifies partial settlement. | `tests/test_phase2_partial_revision_promotion.py::test_a_receipt_for_another_revision_is_refused`, `tests/test_phase2_partial_revision_promotion.py::test_a_receipt_for_an_unknown_step_is_refused`, `tests/test_phase2_partial_revision_promotion.py::test_duplicate_receipt_ids_are_refused` |
| A real backend child, killed at each of six execution boundaries, reconciles without replay and without settling unproven work. | `apps/desktop/tests/coding-execution-crash.integration.test.ts` (6 scenarios) |

### B(ii) Replay refusal

| Claim | Evidence |
| --- | --- |
| A fresh authenticated session refuses replay of a spent grant. | `tests/test_phase2_replay_gates.py::test_recovered_task_gate_refuses_replay_by_itself` |
| A crash after the grant is consumed still refuses replay on the next session. | `tests/test_phase2_replay_gates.py::test_consumed_authority_gate_refuses_the_second_spend` |
| Re-registering the project root does not restore replay authority. | `tests/test_phase2_replay_gates.py::test_exact_plan_gate_refuses_without_recovered_task_state` |
| Replay refusal does not depend on the proposal still being persisted. | `tests/test_phase2_replay_gates.py::test_proposal_bytes_are_never_persisted_to_the_database` |
| A spent grant stays spent after every refusal path. | `tests/test_phase2_replay_gates.py::test_spent_authority_stays_spent_and_is_never_reissued` |
| The terminal edge refuses replay even when reached indirectly. | `tests/test_phase2_replay_gates.py::test_terminal_states_have_no_execution_edges` |

### B(iii) Receipt store shutdown

| Claim | Evidence |
| --- | --- |
| `ReceiptStore.close()` waits for an in-flight write instead of racing it. | `tests/test_phase2_receipt_shutdown.py::test_close_waits_for_an_inflight_transaction` |
| A write after close fails as `receipt_store_closed` rather than corrupting state. | `tests/test_phase2_receipt_shutdown.py::test_operations_refuse_after_shutdown` |
| Close is idempotent. | `tests/test_phase2_receipt_shutdown.py::test_close_is_idempotent` |
| Eight concurrent writers all land; none is lost to transaction interleaving. | `tests/test_phase2_receipt_shutdown.py::test_concurrent_writers_all_land` |

### B(iv) Windows recovery-identity review

| Claim | Evidence |
| --- | --- |
| The recovery reader is code-present and bounded. | `tests/test_wp03_windows_identity_review.py::test_bounded_read_still_compares_identity_before_and_after` |
| Reparse components are rejected on the recovery read path. | `tests/test_wp03_windows_identity_review.py::test_reparse_rejection_covers_junctions_and_attributes` |
| The Windows review document does not claim a native result. | `tests/test_wp03_windows_identity_review.py::test_review_states_windows_is_not_validated` |
| The four POSIX-non-transfer reasons are stated, not implied. | `tests/test_wp03_windows_identity_review.py::test_review_does_not_claim_posix_results_transfer` |

## Part C — proposal-operation lifecycle

| Claim | Evidence |
| --- | --- |
| A taken result is delivered exactly once; a second take reports `proposal_result_already_delivered`. | `tests/test_phase2_proposal_operation_lifecycle.py::test_fresh_observation_at_retrieval_delivers_once` |
| A result whose observation went stale is withheld at retrieval time, not at inference time. | `tests/test_phase2_proposal_operation_lifecycle.py::test_stale_observation_at_retrieval_withholds_the_result` |
| Failure scrubs observation evidence and source contexts. | `tests/test_phase2_proposal_operation_lifecycle.py::test_failure_scrubs_observation_evidence_and_source_contexts` |
| Cancelling a completed-but-undelivered operation invalidates it and reports `cancelled_after_delivery`. | `tests/test_phase2_proposal_operation_lifecycle.py::test_cancel_after_completion_but_before_delivery_invalidates` |
| Disconnect invalidates undelivered completed proposals and scrubs their evidence. | `tests/test_phase2_proposal_operation_lifecycle.py::test_session_disconnect_invalidates_undelivered_completion` |
| Capacity is bounded and reported as a refusal, not a silent drop. | `tests/test_phase2_proposal_operation_lifecycle.py::test_capacity_is_retained_while_a_result_is_undelivered` |
| Eviction invalidates the evicted operation's proposal before dropping it. | `tests/test_phase2_proposal_operation_lifecycle.py::test_eviction_invalidates_the_undelivered_proposal` |
| TTL expiry follows the same invalidation contract as disconnect. | `tests/test_phase2_proposal_operation_lifecycle.py::test_stale_observation_listener_invalidates_matching_operations` |

## Part D — Git review completeness and threat matrix

| Claim | Evidence |
| --- | --- |
| Review evidence states whether it is complete, and refuses a truncated record without a digest. | `tests/test_phase2_git_review_surface.py::test_contract_refuses_truncation_without_a_digest` |
| The digest binds the whole payload, not the excerpt. | `tests/test_phase2_git_review_surface.py::test_large_payload_is_marked_truncated_with_full_digest` |
| Protected paths are refused, including private-key material. | `tests/test_phase2_git_review_surface.py::test_protected_paths_never_produce_review_evidence` |
| Binary payloads are reported as binary instead of being mangled into text. | `tests/test_phase2_git_review_surface.py::test_binary_payload_is_reported_not_mangled` |
| Payloads above the review cap are refused rather than partially read. | `tests/test_phase2_git_review_surface.py::test_oversized_payload_is_refused` |
| Context binding refuses a payload that does not match the reviewed digest. | `tests/test_phase2_git_review_surface.py::test_context_binding_refuses_anything_else` |
| The public Git surface is exactly `status()` and `diff()`, both argument-free. | `tests/test_phase2_git_review_surface.py::test_argument_lists_are_literals_not_caller_supplied` |
| Hostile environment variables are denied and `-c` neutralisers are set on every invocation. | `tests/test_phase2_git_review_surface.py::test_environment_denies_configuration_and_network` |
| Hooks, config includes, filters, textconv and merge drivers cannot execute. | `tests/test_phase2_git_review_surface.py::test_hooks_are_disabled` |
| Submodules, worktrees, alternates, partial clone and symlinks are treated as layout hazards. | `tests/test_phase2_git_review_surface.py::test_layout_hazards_are_refused` |
| Trusted-binary lifetime, bounded output and deadline are enforced. | `tests/test_phase2_git_review_surface.py::test_output_and_deadline_are_bounded` |

The threat matrix itself is a document, not a claim: `WP03_GIT_THREAT_MATRIX.md`.
Its rows are pinned by `tests/test_phase2_git_review_surface.py::test_refusals_are_documented_for_operators`.

## Part E — AppContainer smoke-test readiness

| Claim | Evidence |
| --- | --- |
| The runner is still `UNAVAILABLE` and no native campaign is authorized. | `tests/test_wp03_appcontainer_smoke_readiness.py::test_native_launch_remains_unavailable` |
| No committed value pins the embeddable runtime. | `tests/test_wp03_appcontainer_smoke_readiness.py::test_runtime_pin_is_not_configured_in_the_repository` |
| No procedure downloads or launches the runtime archive. | `tests/test_wp03_appcontainer_smoke_readiness.py::test_no_procedure_launches_the_embeddable_runtime` |
| Host deletion rights are granted at every scratch-root ACL site. | `tests/test_wp03_appcontainer_smoke_readiness.py::test_host_deletion_rights_are_still_granted` |
| Owner, DACL and effective rights are read back rather than assumed. | `tests/test_wp03_appcontainer_smoke_readiness.py::test_acl_readback_covers_owner_dacl_and_effective_rights` |
| The profile SID is released with `FreeSid`, not `LocalFree`. | `tests/test_wp03_appcontainer_smoke_readiness.py::test_profile_freesid_is_used` |
| CPU and wall-clock job limits stay in distinct fields. | `tests/test_wp03_appcontainer_smoke_readiness.py::test_job_limits_remain_distinct` |
| Every smoke-test check is stated as a concrete observation. | `tests/test_wp03_appcontainer_smoke_readiness.py::test_readiness_document_covers_each_check` |

## Windows acceptance harness

| Claim | Evidence |
| --- | --- |
| The acceptance scripts are structurally sound and statically guarded. | `tests/test_wp03_windows_acceptance_scripts.py` (26 tests) |
| The harness is prepared and **not executed**. | `docs/engineering/WP03_WINDOWS_ACCEPTANCE_RUNBOOK.md` §"Not executed" |

The harness claims are the weakest kind of claim in this document: they say the
scripts are *reviewable*, not that they *work*.

---

## Not claimed

These are capabilities and results that appear plausible but are **not**
established by any evidence in this repository:

| Not claimed | Why |
| --- | --- |
| Any Windows native pass | No Windows host or `pwsh` was available; no campaign run. |
| AppContainer isolation effectiveness | Native path untested; probe only checks exports. |
| Pinned CPython 3.12.10 acceptance | Only 3.11.2 is installed here. |
| Real model/provider behaviour or cancellation | Fixture gateway is synthetic. |
| Qwen3.5-4B inference, prompt quality, offline operation | Not exercised. |
| Native approval UX | Fixture confirmation callback, not a real dialog. |
| Ordinary production file mutation | Production mutation stays closed. |
| Unisolated project-code execution | Runner stays `UNAVAILABLE`. |
| Multi-resource grant/execution | Not implemented. |
| Cloud/RSI fallback | Disabled by design. |
| Phase 3 native effect | Not authorized. |
| Electron GUI on Windows | Not launched natively. |
| Network denial inside an AppContainer | Only planned, never observed. |

Writing any of the above as achieved is a defect, and
`test_phase2_git_review_surface.py` plus the identity-review and readiness
suites exist to catch the most likely regressions.

---

## Reproducing this evidence

```bash
cd backend
./.venv/bin/python -m pytest tests/ -q
./.venv/bin/python -m ruff check aether tests
./.venv/bin/python -m mypy aether
```

At the time of writing: **1572 passed, 8 skipped**; ruff clean; mypy clean over
163 source files, on CPython 3.11.2, Linux. The desktop check (`npm run check`
in `apps/desktop`) passes 184 of 185 with one pinned-interpreter skip, and the
six crash-integration scenarios pass against a real backend child.
