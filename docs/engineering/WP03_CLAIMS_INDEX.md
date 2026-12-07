# WP03 — Claims and evidence index

Every row names a claim this checkpoint makes and the *specific test node IDs*
that would fail if the implementing behaviour were reverted. The index is
machine-checked: `backend/tests/test_wp03_claims_index.py` validates the cited
files and test definitions.

Two rules make the index honest rather than decorative:

1. **A claim with no failing-capable test is not a claim.** It goes in
   [Not claimed](#not-claimed) instead.
2. **Evidence is scoped to the interpreter and host that produced it.** The
   historical Python test rows are CPython 3.11.2 on Linux; a structural check
   is not a Windows result. The dated sections record Windows C1 and C2–C4
   build, preparation and synthetic checks. None establishes full acceptance
   on the pinned CPython 3.12.10.

---

## Part A — artifact and VSIX identity

| Claim | Evidence |
| --- | --- |
| The VSIX canonicalizes deterministically from content alone: entry ordering, timestamps, compression and external attributes cannot change the digest. | `apps/vscode-extension/test/artifact-identity.test.ts` |
| Equivalent content with different ordering, compression, attributes or timestamps produces identical canonical bytes. | `apps/vscode-extension/test/artifact-identity.test.ts` |
| A real content difference (for example CRLF versus LF) survives canonicalization rather than being smoothed over. | `apps/vscode-extension/test/artifact-identity.test.ts` |
| An ambiguous archive — duplicate entry paths, ZIP64, encryption, unsupported compression — is refused rather than normalized. | `apps/vscode-extension/test/artifact-identity.test.ts` |
| A rebuilt artifact that differs in any byte is rejected rather than accepted as equivalent, including an archive whose digest is correct but whose form is not canonical. | `apps/vscode-extension/test/artifact-identity.test.ts` |
| The packaged file inventory is stable and complete across platforms: 30 files, `inventorySha256` `6c291e1ab084c119a4bab30aab2efca20f51694354346009beefde8c673863d6`. | `docs/engineering/WP03_VSIX_ARTIFACT_IDENTITY.json`; two independent builds on each of Windows and Linux |
| The accepted canonical artifact identity is `0edd3d7dc9f6ef0d2bf33b2f23e20225bcf0a6e1ef07b95ecd4f6a2223d0ff1d`, reproduced exactly on both platforms. | `docs/engineering/WP03_VSIX_ARTIFACT_IDENTITY.json`; `backend/tests/test_wp03_windows_acceptance_scripts.py` |
| The reference inventory is auditable entry by entry without a binary artifact, and its digest reproduces from its own entries. | `docs/engineering/WP03_VSIX_REFERENCE_INVENTORY.json`; `test_the_identity_record_is_accepted_and_self_consistent` |
| Both the prepare and launch stages pin the accepted identity, and a mismatched artifact blocks preparation and is refused at launch. | `test_the_acceptance_stages_pin_the_approved_identity`, `test_a_mismatched_artifact_blocks_preparation`, `test_the_launch_stage_rechecks_the_approved_identity_independently` |
| The superseded canonical `a652a5c16fe2029e46f05d2e7b2a247a7bbe13ff8af4bac2ba45169571f215ad` and inventory `509e5292a8ceb594accfb824fb8ac2869337365edef4396b8d00dc46d867cebc` are retained as historical evidence, are not reproducible today, and pin nothing. | `docs/engineering/WP03_VSIX_ARTIFACT_IDENTITY.json` (`superseded`), `test_the_historical_identity_is_retained_as_superseded_evidence` |

The embeddable runtime SHA-256 `4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3` is
recorded but **not pinned**; see part E.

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

## Part A2 — metadata-only launch authority (CP14)

| Claim | Evidence |
| --- | --- |
| A metadata-only launch refuses to start when fixture or controlled-activation configuration is present. | `tests/test_phase2_metadata_only_launch.py::test_fixture_variables_cannot_be_smuggled_in` |
| Presence of the marker requests metadata-only; `=0` does not read as "off". | `tests/test_phase2_metadata_only_launch.py::test_presence_of_the_variable_requests_metadata_only` |
| The backend refuses every mutation, inference and Phase 3 request with `metadata_only_launch_refused`. | `tests/test_phase2_metadata_only_launch.py::test_forbidden_operations_are_refused_by_the_backend` |
| Pairing, observation, invalidation and disconnect still work. | `tests/test_phase2_metadata_only_launch.py::test_allowed_observation_kinds_still_work` |
| The allow-list contains no authority-granting kind. | `tests/test_phase2_metadata_only_launch.py::test_allowed_kinds_contain_no_authority_granting_operation` |
| The launch script assigns only the metadata-only marker and isolated database. | `tests/test_wp03_windows_acceptance_scripts.py::test_launch_never_sets_authority_variables` |

## Part A3 — the launch is actually integrated (CP15)

| Claim | Evidence |
| --- | --- |
| The production resolver forwards the metadata-only marker and the campaign database. | `apps/desktop/tests/launch-spec.metadata-only.test.ts::the resolver forwards the metadata-only marker and campaign database` |
| Presence, not truthiness, requests metadata-only mode - matching the backend. | `apps/desktop/tests/launch-spec.metadata-only.test.ts::presence, not truthiness, requests metadata-only mode` |
| The resolver refuses every authority-bearing variable. | `apps/desktop/tests/launch-spec.metadata-only.test.ts::the resolver refuses authority-bearing configuration` |
| The resolver refuses fixture storage, non-campaign paths, relative paths and absent databases - it never falls back to ordinary storage. | `apps/desktop/tests/launch-spec.metadata-only.test.ts::the resolver refuses fixture storage and non-campaign paths` |
| The real backend reaches authenticated readiness on the resolver's own spec. | `apps/desktop/tests/launch-spec.metadata-only.test.ts::the real backend reaches authenticated readiness on the resolver spec` |
| Through the application client, observation is permitted and mutation is refused. | `apps/desktop/tests/launch-spec.metadata-only.test.ts::a metadata-only launch permits observation and refuses mutation` |
| The metadata-only campaign namespace is distinct from the fixture namespace. | `tests/test_phase2_metadata_only_launch.py::test_the_metadata_only_namespace_is_distinct_from_the_fixture_namespace` |
| Fixture storage nested in a campaign root is still refused. | `tests/test_phase2_metadata_only_launch.py::test_fixture_storage_inside_a_campaign_root_is_still_refused` |
| The runbook describes the launch that actually exists. | `tests/test_wp03_windows_acceptance_scripts.py::test_runbook_documents_the_metadata_only_contract` |
| Every exit code a script returns is documented, and every documented code is reachable. | `tests/test_wp03_windows_acceptance_scripts.py::test_runbook_exit_codes_match_the_scripts` |

## Part A4 — admission is not authority (CP16)

| Claim | Evidence |
| --- | --- |
| A metadata-only launch refuses source disclosure through the real application client, before evidence is acquired. | `apps/desktop/tests/launch-spec.metadata-only.test.ts::metadata-only refuses disclosure, unrelated registration and proposals` |
| Diagnostics disclosure is refused independently of source disclosure - neither flag can mask the other. | `tests/test_phase2_metadata_only_launch.py::test_metadata_only_refuses_source_and_diagnostics_disclosure` |
| Registration is confined to `synthetic-workspace` inside the campaign root by canonical containment, not by name or string prefix. | `tests/test_phase2_metadata_only_launch.py::test_metadata_only_registration_is_confined_to_the_synthetic_workspace` |
| A metadata-only registration grants no capability that searches, edits, undoes or inspects a repository, while the ordinary bridge still grants the full workflow scope. | `tests/test_phase2_metadata_only_launch.py::test_metadata_only_registration_grants_no_source_or_edit_capability` |
| The complete observation workflow runs end to end on a metadata-only launch: pair, notify, list, authorize metadata, and reach no disclosure. | `apps/desktop/tests/launch-spec.metadata-only.test.ts::the complete metadata-only observation workflow` |
| A backend refusal of a coding request surfaces as that refusal, not as a malformed protocol frame. | `apps/desktop/tests/launch-spec.metadata-only.test.ts::metadata-only refuses disclosure, unrelated registration and proposals` |

Note on the capability claim: the granted set retains `fs.read_file`, because the
shared resource layer authorizes it merely to bind an editor URI to a root. The
claim is therefore about the operations through which that authorization could
become a read, all of which are absent from `METADATA_ONLY_ALLOWED_KINDS` - and
the test asserts both halves.

## Part A5 — the launcher reports what it actually observed (CP16)

| Claim | Evidence |
| --- | --- |
| Source contract checks follow the resolver that owns the contract (`launch-spec.ts`) and require `main.ts` to delegate to it. | `tests/test_wp03_windows_acceptance_scripts.py::test_source_contract_inspects_the_real_resolver` |
| Every path the source contract reads exists at the asserted location. | `tests/test_wp03_windows_acceptance_scripts.py::test_source_contract_targets_exist_at_the_asserted_paths` |
| Preparation no longer requires a lockfile the repository does not have, and every lock target it does verify exists. | `tests/test_wp03_windows_acceptance_scripts.py::test_prepare_candidate_does_not_require_a_root_lockfile` |
| The sustained-session check samples every interval, and a trace-back report names the first failure rather than the last exception. | `tests/test_wp03_windows_acceptance_scripts.py::test_startup_is_sustained_and_listener_ownership_is_verified` |
| Profile and database separation is asserted by canonical containment, not by a substring of the user-data path. | `tests/test_wp03_windows_acceptance_scripts.py::test_containment_is_canonical_not_string_prefix` |
| The owner's Windows syntax result is recorded verbatim and scoped to the candidate it was produced against. | `tests/test_wp03_windows_acceptance_scripts.py::test_owner_windows_syntax_evidence_is_recorded_verbatim` |
| No document claims the current scripts were never parsed, and none implies the sandbox produced a Windows result. | `tests/test_wp03_windows_acceptance_scripts.py::test_no_document_claims_windows_scripts_were_never_parsed` |

The channel endpoint probe is **not** claimed as authenticated readiness: it
performs a WebSocket 101 handshake only, because the extension channel requires
a pairing key the launcher does not hold. See
[Not claimed](#not-claimed).

## Part A6 — registration cannot become a read (CP17)

| Claim | Evidence |
| --- | --- |
| Metadata-only registration never initiates mutation reconciliation, even with valid historical evidence whose digests agree with the target on disk. | `tests/test_phase2_metadata_only_launch.py::test_metadata_only_registration_cannot_cause_a_target_read` |
| The ordinary bridge, given the same state, still reconciles - so the guard is scoped, not global. | `tests/test_phase2_metadata_only_launch.py::test_metadata_only_registration_cannot_cause_a_target_read` |

The capability set is unchanged from CP16 and deliberately retains
`fs.read_file`; this claim is about *when it can be reached*, not about the set.

## Part A7 — one designated workspace (CP17)

| Claim | Evidence |
| --- | --- |
| Registration accepts only the designated `<root>/project/synthetic-workspace`, not any same-named directory inside the root. | `tests/test_phase2_metadata_only_launch.py::test_metadata_only_registration_is_confined_to_the_synthetic_workspace` |
| A reparse point at the designated path is resolved and refused when it escapes the campaign root. | `tests/test_phase2_metadata_only_launch.py::test_metadata_only_registration_is_confined_to_the_synthetic_workspace` |
| The launcher's workspace constant equals the backend's, for both `Start-IsolatedSession.ps1` and `Prepare-VSCodeCampaign.ps1`. | `tests/test_wp03_windows_acceptance_scripts.py::test_the_campaign_workspace_contract_matches_the_backend` |
| Both scripts resolve and inspect the workspace rather than only creating it. | `tests/test_wp03_windows_acceptance_scripts.py::test_the_campaign_workspace_is_checked_not_merely_created` |

## Part A8 — preparation, dependencies and tests are three stages (CP17)

| Claim | Evidence |
| --- | --- |
| `Prepare-Candidate.ps1` runs no `pytest`, no `uv sync`, no `uv run` and no npm test target. | `tests/test_wp03_windows_acceptance_scripts.py::test_preparation_and_verification_are_separate_stages` |
| Verification installs with `--locked`, requires CPython 3.12.10 exactly, and stops rather than substituting an interpreter. | `tests/test_wp03_windows_acceptance_scripts.py::test_verification_never_substitutes_the_pinned_interpreter` |
| Verification runs in a detached worktree and requires it clean, so the result names the commit it describes. | `tests/test_wp03_windows_acceptance_scripts.py::test_verification_uses_a_detached_worktree` |
| Verification keeps its worktree and evidence instead of deleting them, and the runbook says so. | `tests/test_wp03_windows_acceptance_scripts.py::test_verification_preserves_rather_than_deletes_its_evidence` |
| The runbook separates the four stages and states that preparation does not run tests. | `tests/test_wp03_windows_acceptance_scripts.py::test_the_runbook_separates_the_four_stages` |

## Part A9 — the launcher reports what failed (CP17)

| Claim | Evidence |
| --- | --- |
| A failing sustained sample records its own reason; the by-value parameter form that could never carry one is gone. | `tests/test_wp03_windows_acceptance_scripts.py::test_the_failing_sample_records_its_actual_reason` |
| The endpoint probe validates `Sec-WebSocket-Accept` against the RFC 6455 derivation and tolerates fragmented headers. | `tests/test_wp03_windows_acceptance_scripts.py::test_the_endpoint_probe_validates_the_accept_value` |
| The probe remains unauthenticated transport evidence and fabricates no authentication. | `tests/test_wp03_windows_acceptance_scripts.py::test_the_endpoint_probe_stays_unauthenticated_transport_evidence` |

## Part A10 — readiness is established before it is claimed (CP17 stabilization)

| Claim | Evidence |
| --- | --- |
| An inherited-recovery database cannot produce a success hello: the gate runs before the composition is built and before `channel.hello`, and an unreadable journal counts as not fresh. | `tests/test_phase2_metadata_only_launch.py::test_an_inherited_recovery_database_cannot_produce_a_success_hello` |
| Lexical reparse rejection happens on the requested path, the campaign root and the designated workspace before resolution, so a redirected designated directory and its target are both refused. | `tests/test_phase2_metadata_only_launch.py::test_metadata_only_registration_is_confined_to_the_synthetic_workspace` |

## Part A11 — the verification script matches the host it runs on (CP17 stabilization)

| Claim | Evidence |
| --- | --- |
| An existing verified detached worktree can be adopted, and adoption proves it is a worktree of this repository at the candidate rather than trusting the path. | `tests/test_wp03_windows_acceptance_scripts.py::test_verification_can_adopt_an_existing_isolated_worktree` |
| The interpreter is pinned by exact version and architecture read from the interpreter itself, with auto-download disabled so a missing pinned build stops rather than appears. | `tests/test_wp03_windows_acceptance_scripts.py::test_verification_hard_pins_the_interpreter_and_forbids_downloads` |
| Environment variables the procedure sets are captured and restored. | `tests/test_wp03_windows_acceptance_scripts.py::test_verification_restores_inherited_environment_values` |
| Provenance does not assume `pip` exists in a uv-created environment. | `tests/test_wp03_windows_acceptance_scripts.py::test_verification_does_not_assume_pip_in_a_uv_environment` |
| Three owner syntax passes are recorded verbatim, each scoped to its candidate, and CP17's ten scripts are named as unparsed. | `tests/test_wp03_windows_acceptance_scripts.py::test_owner_windows_syntax_evidence_is_recorded_verbatim` |

## Part A12 — nothing that can refuse is left ahead of hello (CP17 correction)

| Claim | Evidence |
| --- | --- |
| Hello follows the pre-composition probe, composition construction and the composition's own freshness verdict, so no secondary inconsistency can occur after a successful hello. | `tests/test_phase2_metadata_only_launch.py::test_hello_is_not_emitted_before_the_composition_freshness_check` |
| A campaign database carrying prior authority, with an empty journal, is refused before readiness in a real child process. | `tests/test_phase2_metadata_only_launch.py::test_an_inherited_consumed_authority_cannot_produce_a_success_hello` |
| No open mutation intent is not the same as clean storage: inherited authority is detected even when the journal is empty. | `tests/test_phase2_metadata_only_launch.py::test_a_consumed_grant_ledger_is_not_fresh_storage` |
| The history probe does not refuse the storage the campaign is meant to use: a freshly created store is accepted. | `tests/test_phase2_metadata_only_launch.py::test_fresh_campaign_storage_is_accepted_by_both_probes` |

## Part A13 — unused storage is the startup contract (CP17 finalization)

| Claim | Evidence |
| --- | --- |
| A campaign whose storage contains anything at all refuses before any store is opened — including the consumption database, the vault, and artifacts no code anticipates. | `tests/test_phase2_metadata_only_launch.py::test_any_existing_artifact_refuses_startup` |
| The strict contract does not refuse the campaign it exists to permit: empty or not-yet-created storage is accepted. | `tests/test_phase2_metadata_only_launch.py::test_unused_campaign_storage_is_accepted` |
| A previously used campaign cannot produce a success hello, asserted in a real child process. | `tests/test_phase2_metadata_only_launch.py::test_a_used_campaign_cannot_produce_a_success_hello` |
| A metadata-only campaign refuses readiness when its trusted composition cannot be created, and only metadata-only launches are affected. | `tests/test_phase2_metadata_only_launch.py::test_a_failed_metadata_only_composition_cannot_advertise_readiness` |
| A metadata-only campaign refuses readiness when its store cannot be opened. | `tests/test_phase2_metadata_only_launch.py::test_a_metadata_only_store_that_cannot_open_cannot_advertise_readiness` |
| The Windows inventory classifies real execution paths, including `cmd /c mklink` and `icacls.exe`, rather than grepping for API names. | `tests/test_wp03_windows_acceptance_scripts.py::test_inventory_classifies_real_execution_paths_not_api_names` |
| The inventory's stated totals reconcile exactly against the suite. | `tests/test_wp03_windows_acceptance_scripts.py::test_inventory_counts_reconcile_with_the_suite` |

## Part B3 — no identity, no signal (CP15)

| Claim | Evidence |
| --- | --- |
| A legacy identity-absent record cannot close a window. | `tests/test_wp03_windows_acceptance_scripts.py::test_legacy_session_without_identity_cannot_close_a_window` |
| Both signal paths verify the exact process object they signal. | `tests/test_wp03_windows_acceptance_scripts.py::test_every_signal_revalidates_the_actual_process_object` |
| Identity verification rejects a recycled pid via the held object's creation time. | `tests/test_wp03_windows_acceptance_scripts.py::test_identity_verification_rejects_a_recycled_pid_object` |
| The script states its native handle-race limitations. | `tests/test_wp03_windows_acceptance_scripts.py::test_stop_documents_its_native_handle_race_limitations` |

## Part C2 — provider work survives eviction (CP15)

| Claim | Evidence |
| --- | --- |
| An unconfirmed cancellation keeps its slot past the 300-second TTL. | `tests/test_phase2_proposal_operation_lifecycle.py::test_unconfirmed_cancellation_survives_the_ttl` |
| Retention pressure cannot evict a reserved record. | `tests/test_phase2_proposal_operation_lifecycle.py::test_unconfirmed_cancellation_survives_capacity_eviction` |
| Repeated admission keeps refusing while work remains active. | `tests/test_phase2_proposal_operation_lifecycle.py::test_repeated_admission_while_work_remains_active` |
| The reservation is released only after confirmed termination. | `tests/test_phase2_proposal_operation_lifecycle.py::test_reservation_is_released_after_confirmed_termination` |
| An orphaned reservation still occupies capacity. | `tests/test_phase2_proposal_operation_lifecycle.py::test_an_orphaned_reservation_still_occupies_capacity` |

## Part B2 — process ownership (CP14)

| Claim | Evidence |
| --- | --- |
| Process identity binds creation time and executable digest, and fails closed. | `tests/test_wp03_windows_acceptance_scripts.py::test_process_identity_is_creation_bound_not_pid_bound` |
| Termination is preceded by identity revalidation. | `tests/test_wp03_windows_acceptance_scripts.py::test_shutdown_verifies_identity_before_terminating` |
| Nothing is terminated by image name or by a stale pid list. | `tests/test_wp03_windows_acceptance_scripts.py::test_shutdown_never_terminates_by_name_or_stale_pid_list` |
| Descendants created after launch are re-enumerated at shutdown. | `tests/test_wp03_windows_acceptance_scripts.py::test_descendants_are_reenumerated_at_shutdown` |
| Ownership evidence is written before any startup check that could abort. | `tests/test_wp03_windows_acceptance_scripts.py::test_ownership_evidence_is_recorded_immediately_after_launch` |

## Part C2 — truthful verification (CP14)

| Claim | Evidence |
| --- | --- |
| A missing candidate database is FAIL/BLOCKED, never SKIP-then-success. | `tests/test_wp03_windows_acceptance_scripts.py::test_missing_database_is_failure_not_skip` |
| Containment compares against a launch-time baseline, not a shutdown one. | `tests/test_wp03_windows_acceptance_scripts.py::test_stop_proves_containment_of_the_real_database` |
| Containment is canonical, with reparse refusal. | `tests/test_wp03_windows_acceptance_scripts.py::test_containment_is_canonical_not_string_prefix` |
| Readiness is sustained and listener ownership is inside the campaign. | `tests/test_wp03_windows_acceptance_scripts.py::test_startup_is_sustained_and_listener_ownership_is_verified` |
| Workspace hashes are verified unchanged after launch. | `tests/test_wp03_windows_acceptance_scripts.py::test_workspace_hashes_are_verified_after_launch` |
| The checkout is revalidated before launch. | `tests/test_wp03_windows_acceptance_scripts.py::test_clean_checkout_is_revalidated_immediately_before_launch` |
| Artifact identity is complete and states its own limits. | `tests/test_wp03_windows_acceptance_scripts.py::test_artifact_identity_is_complete_and_honest` |
| No abbreviated example digest is presented as evidence. | `tests/test_wp03_windows_acceptance_scripts.py::test_no_abbreviated_example_digests_are_presented_as_identity` |
| The syntax-only stage parses and executes nothing. | `tests/test_wp03_windows_acceptance_scripts.py::test_syntax_stage_is_present_and_executes_nothing` |

## Part F2 — corrected closures (CP14)

| Claim | Evidence |
| --- | --- |
| The review module is not wired into production, and that is asserted rather than assumed. | `tests/test_phase2_git_review_surface.py::test_review_module_is_not_wired_into_production` |
| The desktop refuses repository inclusion and no longer presents a bounded excerpt as review. | `tests/test_phase2_git_review_surface.py::test_desktop_refuses_repository_inclusion_with_an_explicit_reason` |
| An unconfirmed cancellation keeps its proposal capacity slot. | `tests/test_phase2_proposal_operation_lifecycle.py::test_unconfirmed_cancellation_keeps_the_capacity_slot` |
| A cancelled Git-inspection await does not release the inspection slot while the thread and its subprocess run. | `tests/test_git_inspection_slot_ownership.py::test_slot_is_released_by_the_worker_not_by_the_await` |
| The production path uses shield plus a done-callback rather than `async with`. | `tests/test_git_inspection_slot_ownership.py::test_production_path_holds_the_slot_until_the_thread_finishes` |
| Negative-access probes use synthetic canaries only. | `tests/test_wp03_appcontainer_smoke_readiness.py::test_negative_access_probes_no_real_user_or_system_data` |

## Windows acceptance harness

| Claim | Evidence |
| --- | --- |
| The acceptance scripts are structurally sound and statically guarded. | `tests/test_wp03_windows_acceptance_scripts.py` |
| The harness is prepared and **not executed**. | `docs/engineering/WP03_WINDOWS_ACCEPTANCE_RUNBOOK.md` §"Not executed" |
| The campaign never requires the channel listener before the owner pairing that creates it, so a correct system can pass. | `tests/test_wp03_windows_acceptance_scripts.py::test_the_launch_stage_does_not_require_a_listener_before_pairing` |
| The launch stage has no resume mode: it starts exactly one process and writes the session record exactly once, so a "resume" cannot relaunch. | `tests/test_wp03_windows_acceptance_scripts.py::test_the_launch_stage_has_no_resume_path` |
| Pairing verification is an observer: it cannot start a process, create storage or rewrite the session record. | `tests/test_wp03_windows_acceptance_scripts.py::test_pairing_verification_cannot_launch_a_second_instance` |
| A missing, stale or unverifiable session is refused rather than repaired. | `tests/test_wp03_windows_acceptance_scripts.py::test_pairing_verification_requires_the_existing_session_identity` |
| Evidence baselines are captured before launch and compared, never re-established, at every later checkpoint. | `tests/test_wp03_windows_acceptance_scripts.py::test_pairing_verification_never_rebaselines_the_evidence` |
| Isolation, storage separation and workspace integrity are verified before the launch stage reports awaiting-pairing. | `tests/test_wp03_windows_acceptance_scripts.py::test_the_launch_stage_verifies_isolation_before_reporting_awaiting_pairing` |
| Shutdown compares the workspace against the launch-time baseline. | `tests/test_wp03_windows_acceptance_scripts.py::test_shutdown_verifies_the_original_workspace_baseline` |
| The preparation driver stops unconditionally and cannot count down into a launch. | `tests/test_wp03_windows_acceptance_scripts.py::test_driver_cannot_count_down_into_a_launch` |
| No stage reads, accepts, prints or records a pairing credential. | `tests/test_wp03_windows_acceptance_scripts.py::test_no_stage_records_a_pairing_credential` |
| Every documented command carries the full 40-hex candidate; no printed command uses an abbreviation. | `tests/test_wp03_windows_acceptance_scripts.py::test_every_documented_command_carries_the_full_candidate` |
| The owner procedure requires the isolated extension exchange for the extension-integration gate and states that an Electron-only run omits it. | `tests/test_wp03_windows_acceptance_scripts.py::test_the_owner_procedure_states_the_required_native_exchange` |
| Every stage that uses `$repo` or `$layout` initializes it before use, and the candidate is validated before any evidence is written. | `tests/test_wp03_windows_acceptance_scripts.py::test_every_stage_initializes_repo_and_layout_before_use` |
| No stage reads a storage-fingerprint property that the producer does not return. | `tests/test_wp03_windows_acceptance_scripts.py::test_no_script_reads_a_storage_property_that_does_not_exist` |
| Storage comparison is one shared implementation covering presence, path, bytes and digest, and all three stages use it. | `tests/test_wp03_windows_acceptance_scripts.py::test_all_three_stages_use_the_one_shared_comparison` |
| A missing, truncated, duplicated or path-mismatched baseline is refused rather than compared. | `tests/test_wp03_windows_acceptance_scripts.py::test_the_shape_check_refuses_every_malformed_baseline` |
| Workspace verification detects added files as well as removed and changed ones. | `tests/test_wp03_windows_acceptance_scripts.py::test_the_workspace_comparison_detects_added_files` |
| A launched campaign root cannot be relaunched, and the refusal precedes baseline capture and launch. | `tests/test_wp03_windows_acceptance_scripts.py::test_a_launched_campaign_root_cannot_be_relaunched` |
| The owner contract stage parses every script and exercises the real data contracts without launching anything. | `tests/test_wp03_windows_acceptance_scripts.py::test_the_owner_stage_verifies_contracts_without_launching` |
| The contract stage deletes only provably scratch-local files. | `tests/test_wp03_windows_acceptance_scripts.py::test_the_contract_stage_deletes_only_its_own_scratch` |
| The storage fingerprint emits one consistent type, so the live and deserialized shapes agree. | `tests/test_wp03_windows_acceptance_scripts.py::test_the_storage_fingerprint_emits_one_consistent_type` |
| An unsupported representation is refused with an explanation rather than silently accepted. | `tests/test_wp03_windows_acceptance_scripts.py::test_an_unsupported_representation_is_refused_not_silently_accepted` |
| The five members must be the expected database and its four sidecars, not five unique arbitrary paths. | `tests/test_wp03_windows_acceptance_scripts.py::test_the_members_must_be_the_expected_database_and_sidecars` |
| Every comparison difference carries a kind and a path, and an invalid baseline is marked as invalid rather than reported as a change. | `tests/test_wp03_windows_acceptance_scripts.py::test_differences_carry_a_kind_and_a_path` |
| The workspace comparator accepts both the in-memory OrderedDictionary and the deserialized baseline. | `tests/test_wp03_windows_acceptance_scripts.py::test_the_workspace_comparator_accepts_both_baseline_types` |
| The contract stage exercises the production representation rather than converting away from it. | `tests/test_wp03_windows_acceptance_scripts.py::test_the_contract_stage_exercises_the_production_representation` |
| Six-member and five-member duplicate cases are separate regressions, and the validator ordering is unchanged. | `tests/test_wp03_windows_acceptance_scripts.py::test_the_contract_stage_separates_six_and_five_member_duplicates` |
| The quoting check evaluates executable string literals from the AST rather than scanning commentary. | `tests/test_wp03_windows_acceptance_scripts.py::test_the_quoting_check_reads_the_ast_not_the_text` |
| No display site interpolates raw difference objects. | `tests/test_wp03_windows_acceptance_scripts.py::test_no_display_site_joins_difference_objects` |
| The inventory digest is delegated to the reviewed canonicalizer, not recomputed in PowerShell. | `tests/test_wp03_windows_acceptance_scripts.py::test_the_inventory_digest_is_not_recomputed_in_powershell` |
| Artifact verification runs the canonicalizer in `--verify` mode, so a digest of a non-canonical archive cannot pass. | `tests/test_wp03_windows_acceptance_scripts.py::test_the_artifact_verification_delegates_to_the_canonicalizer` |
| The shared helper keeps the duplicate, schema and count checks that the canonicalizer's Map comparison would lose. | `tests/test_wp03_windows_acceptance_scripts.py::test_the_helper_keeps_the_checks_a_map_would_lose` |
| The campaign root stage reports its root on the success stream, and the driver treats an absent or ambiguous root as fatal. | `tests/test_wp03_windows_acceptance_scripts.py::test_the_root_stage_reports_on_the_success_stream` |
| VS Code preparation adopts the prepared root and never creates a second one. | `tests/test_wp03_windows_acceptance_scripts.py::test_vscode_preparation_adopts_and_never_creates_a_root` |
| Preparation asserts the workspace is non-executable but leaves populating it to the launcher. | `tests/test_wp03_windows_acceptance_scripts.py::test_preparation_leaves_the_workspace_to_the_launcher` |
| An existing-artifact verification path exists that does not build or package. | `tests/test_wp03_windows_acceptance_scripts.py::test_an_existing_artifact_path_does_not_repackage` |
| The inventory file hash and the archive content digest are distinct identities, and neither is overwritten to satisfy the other. | `tests/test_wp03_windows_acceptance_scripts.py::test_the_inventory_file_hash_is_not_the_content_digest` |
| Staging requires the recorded candidate to equal the live checkout, and recomputes all seven artifact hashes and the lockfiles. | `tests/test_wp03_windows_acceptance_scripts.py::test_staging_requires_the_exact_candidate` |
| Staging completes every refusal before it creates a directory or copies a file. | `tests/test_wp03_windows_acceptance_scripts.py::test_staging_refuses_before_writing_anything` |
| The producer-consumer integration test reports NOT RUN rather than passing when built artifacts are absent. | `tests/test_wp03_windows_acceptance_scripts.py::test_the_integration_test_reports_not_run_without_artifacts` |
| The contract stage does not fabricate a positive preparation path. | `tests/test_wp03_windows_acceptance_scripts.py::test_the_contract_stage_does_not_fabricate_a_positive_path` |
| No acceptance script reads a variable it never assigns; the staging record is built from names that are actually defined. | `tests/test_wp03_windows_acceptance_scripts.py::test_no_script_references_an_undefined_variable` |
| The staging record carries the inventory file hash and the semantic content digest as separate fields, and neither is derived from the other. | `tests/test_wp03_windows_acceptance_scripts.py::test_the_staging_record_names_both_inventory_identities` |
| Staging requires all three lockfiles with valid SHA-256 from the fixed trusted mapping, and refuses an absent or partial map. | `tests/test_wp03_windows_acceptance_scripts.py::test_staging_requires_all_three_lockfiles` |
| Workspace enumeration is fail-closed: hidden, inaccessible and reparse descendants are refused rather than skipped, and a junction is rejected before it is followed. | `tests/test_wp03_windows_acceptance_scripts.py::test_the_workspace_enumeration_is_fail_closed` |
| Staging refuses a root that already holds `preparation.json`, before it creates a directory or copies a file, and preserves the refused fixture. | `tests/test_wp03_windows_acceptance_scripts.py::test_staging_refuses_a_prior_staging_record` |
| The driver forwards exactly one absolute existing campaign root on the success stream, and only after preparation has succeeded. | `tests/test_wp03_windows_acceptance_scripts.py::test_the_driver_emits_its_own_root_contract` |
| Artifact-dependent staging cases are built from a genuine `Prepare-Candidate -VerifyExistingArtifacts` record on a fresh isolated root. | `tests/test_wp03_windows_acceptance_scripts.py::test_the_integration_harness_builds_genuine_baselines` |
| The artifact-independent contract stage holds no fabricated staging record and no fabricated positive preparation path. | `tests/test_wp03_windows_acceptance_scripts.py::test_the_contract_stage_keeps_no_fabricated_records` |
| The integration harness requires an independently reviewed `Code.exe` digest passed as an explicit parameter, not read from the tree. | `tests/test_wp03_windows_acceptance_scripts.py::test_the_integration_requires_a_reviewed_executable_digest` |
| The harness captures its workspace baseline after creating the fixture and immediately before staging, and exercises both the absent and permitted-present cases. | `tests/test_wp03_windows_acceptance_scripts.py::test_the_harness_workspace_baseline_is_captured_after_the_fixture` |
| Fixture content is never overwritten, and no fixture directory is created with `-Force`. | `tests/test_wp03_windows_acceptance_scripts.py::test_fixture_content_is_never_overwritten` |
| The staging helper binds the producer representation; `Get-CampaignLayout` returns `PSCustomObject`, which does not convert to `IDictionary`. | `tests/test_wp03_windows_acceptance_scripts.py::test_the_staging_helper_binds_the_producer_representation` |
| Every negative case additionally asserts that nothing was staged, no record was written, and the refused fixture survived. | `tests/test_wp03_windows_acceptance_scripts.py::test_every_negative_case_asserts_nothing_was_written` |
| The artifact-dependent staging refusals live only in the harness, because production validates artifacts before it looks at the root. | `tests/test_wp03_windows_acceptance_scripts.py::test_the_integration_has_the_artifacts_the_contract_stage_cannot` |
| The missing-evidence fixture is built with the marker and layout and without evidence, rather than created then deleted. | `tests/test_wp03_windows_acceptance_scripts.py::test_the_missing_evidence_fixture_is_built_not_deleted` |
| Both real launch records are exercised as separate refusal cases. | `tests/test_wp03_windows_acceptance_scripts.py::test_both_launch_records_are_exercised` |
| The staging record is validated field by field, including both inventory identities against their own sources and against each other. | `tests/test_wp03_windows_acceptance_scripts.py::test_the_staging_record_is_validated_not_merely_found` |
| Positive staging must succeed and fail fast before the driver and negative sections run. | `tests/test_wp03_windows_acceptance_scripts.py::test_positive_staging_must_succeed_before_the_rest_runs` |
| Source artifact hashes are captured after the presence gate and verified unchanged at the end. | `tests/test_wp03_windows_acceptance_scripts.py::test_source_artifacts_are_verified_unchanged` |
| The harness refuses a campaign parent inside the user profile before creating anything under it. | `tests/test_wp03_windows_acceptance_scripts.py::test_the_harness_parent_is_outside_the_user_profile` |
| Unresolved `GetCommandName()` results are reported and treated as violations, not filtered away. | `tests/test_wp03_windows_acceptance_scripts.py::test_the_contract_stage_does_not_discard_unresolved_invocations` |
| The modified-entry refusal is asserted by exact equality against the real verification order, with both digest values pinned. | `tests/test_wp03_windows_acceptance_scripts.py::test_the_modified_entry_assertion_matches_the_real_verification_order` |
| Entry-specific refusal coverage uses a record whose digest is the archive's, because a replayed digest can only ever fire first. | `tests/test_wp03_windows_acceptance_scripts.py::test_the_digest_cannot_be_substituted_for_the_entry_check` |
| A boundary that did not run is counted and stated in the verdict, not absorbed into a clean pass count. | `tests/test_wp03_windows_acceptance_scripts.py::test_a_skipped_boundary_is_reported_not_absorbed` |
| The driver AST check recognises only `$PSScriptRoot` plus an approved suffix under the call or dot operator, structurally and without evaluation. | `tests/test_wp03_windows_acceptance_scripts.py::test_the_recognition_rule_accepts_only_the_reviewed_form` |
| The recognition rule is tested in both directions against parsed trees: four accepted shapes and sixteen refused. | `tests/test_wp03_windows_acceptance_scripts.py::test_the_recognition_self_test_covers_both_directions` |
| Unresolved invocations still fail closed, and the approved-stage count is pinned. | `tests/test_wp03_windows_acceptance_scripts.py::test_unresolved_invocations_still_fail_closed` |
| The expected refusal carries the canonicalizer's `VERIFY FAILED: ` prefix, traced from stderr to the final comparison. | `tests/test_wp03_windows_acceptance_scripts.py::test_the_expected_failure_carries_the_canonicalizer_prefix` |
| An argument-free invocation has exactly one command element, because the operator is not an element. | `tests/test_wp03_windows_acceptance_scripts.py::test_an_argument_free_invocation_has_one_command_element` |
| Each approved target is bound to exactly one invocation operator, and a swap is refused. | `tests/test_wp03_windows_acceptance_scripts.py::test_each_approved_target_is_bound_to_one_operator` |
| Recorded and live creation times come from the same interface, so they compare exactly; CIM is corroboration only. | `tests/test_wp03_process_identity_and_readiness.py::test_identity_records_the_compared_value_from_dotnet` |
| The identity comparison is exact and tolerance-free, and the cross-interface comparison is gone. | `tests/test_wp03_process_identity_and_readiness.py::test_the_comparison_is_same_source_and_exact` |
| A record lacking the new identity field cannot acquire termination authority. | `tests/test_wp03_process_identity_and_readiness.py::test_an_old_record_cannot_gain_authority` |
| The session schema moved to `/3` and is enforced by both readers. | `tests/test_wp03_process_identity_and_readiness.py::test_the_session_schema_was_bumped_and_is_enforced` |
| Every value referenced by the shutdown evidence record is assigned before use. | `tests/test_wp03_process_identity_and_readiness.py::test_every_referenced_evidence_value_is_assigned` |
| A graceful verdict requires a request and a completed exit; absence is not success. | `tests/test_wp03_process_identity_and_readiness.py::test_graceful_requires_a_request_and_a_completion` |
| Identity refusal cannot be reported as a clean or graceful shutdown. | `tests/test_wp03_process_identity_and_readiness.py::test_identity_refusal_is_not_reported_as_clean` |
| The pairing checkpoint cannot be reached without an authenticated readiness observation. | `tests/test_wp03_process_identity_and_readiness.py::test_the_pairing_checkpoint_requires_authenticated_readiness` |
| A live process and a database file are not accepted as readiness evidence. | `tests/test_wp03_process_identity_and_readiness.py::test_process_and_database_are_not_called_readiness` |
| The native identity procedure is bounded, harmless and claims no kernel containment. | `tests/test_wp03_process_identity_and_readiness.py::test_the_native_identity_procedure_exists_and_is_safe` |
| The startup diagnostic reports only allowlisted classifications and preserves every gate. | `tests/test_wp03_process_identity_and_readiness.py::test_the_diagnostic_reports_only_allowlisted_classifications` |
| Shutdown verdict construction is exercised by construction, not by name matching. | `tests/test_wp03_shutdown_verdict_model.py::test_identity_refusal_is_not_a_graceful_shutdown` |
| The driver's launch-invocation check inspects the PowerShell AST, not prose. | `tests/test_wp03_windows_acceptance_scripts.py::test_the_driver_launch_check_reads_the_ast` |
| Refusal-message assertions capture the information stream, where `Write-Host` writes. | `tests/test_wp03_windows_acceptance_scripts.py::test_refusal_captures_include_the_information_stream` |
| Startup readiness is process and storage only; database creation is never treated as authenticated readiness. | `tests/test_wp03_windows_acceptance_scripts.py::test_startup_readiness_is_not_the_same_as_channel_readiness` |
| The launch stage holds no pairing key and cannot pair on the owner's behalf. | `tests/test_wp03_windows_acceptance_scripts.py::test_no_campaign_stage_pairs_on_the_owner_behalf` |
| Preparation can stop before any launch, and records which action the owner took. | `tests/test_wp03_windows_acceptance_scripts.py::test_the_campaign_stops_at_a_real_owner_decision` |
| Preparation enforces the approved identity: canonical digest, recomputed entry digests, undeclared-entry refusal, recomputed inventory digest. | `tests/test_wp03_windows_acceptance_scripts.py::test_preparation_enforces_the_accepted_identity` |
| The metadata-only campaign is described as Electron, not native extension integration, and the executable pin is distinguished from the runtime trust pin. | `tests/test_wp03_windows_acceptance_scripts.py::test_the_campaigns_are_described_distinctly` |

The harness claims are the weakest kind of claim in this document: they say the
scripts are *reviewable*, not that they *work*. In particular, no row above
asserts that a listener appears when the owner pairs, that a WebSocket upgrade
succeeds on Windows, or that an extension host completed a handshake — those are
runtime facts for an independently authorized Native-04 campaign.

---

## C1 Windows preparation — 2026-12-07

Tested candidate `4c9efb69ec19fd4ddfcaace9727b3a56addaf92f`, tree
`65dbcfd929c957f60270cd5b2096099106966770`. See [C1 in the status ledger](WP03_STATUS.md#3f-phase-4-ledger--c1-local-freeze-2026-12-07).

| Claim | Evidence |
| --- | --- |
| Windows PowerShell 5.1 exercised the synthetic `/2` contract, including workspace and campaign traversal, ordinary-state drift, and blocked operational requests. | `tools/windows/Test-C1PreparationContract.ps1`; 63/63; `D:\wp03-c1-tests\verification-8ad7ea29d33d4fbda2b65f8cca9aa279\run.json` (SHA-256 `9c29e9d99d69dbdf035a9d68115e466bbb2fb531981e1bb4c7ac8ef09f1ed830`) |
| The real preparation producer and read-only preflight accepted the same pinned build and reviewed CLI, with both permitted-present and absent workspaces. Specific refusals preserved state; all seven source artifacts were unchanged. | `tools/windows/Test-PreparationIntegration.ps1`; 128/128; `D:\wp03-i-dfb5671e2095\run.json` (SHA-256 `a63268e3764603ec82e1a3c4cd40da3958197dee8a365e8fe1dccd115ba36284`) |

---

## C2–C4 Windows build and contract verification — 2026-12-07

Candidate `315d84239c330b9e3134c16cf728e188600ff4fa`, parent
`56fb203ee0c0aefd2fb93d6a7d7c3db6e925f08b`, tree
`26e500214e4e838abaf8f595e94ba1eae0629a4f`. Counts and record hashes are in the
[status ledger](WP03_STATUS.md#3g-phase-4-ledger--c2c4-checkpoint-2026-12-07).

| Requirement | Implementation | Windows evidence and scope |
| --- | --- | --- |
| Exact clean candidate; all artifacts and lockfiles; read-only C1 preflight | `tools/windows/Prepare-Candidate.ps1`, `Get-Native04DesktopOutputs`, `Start-VSCodeCampaign.ps1 -PreflightOnly` | Offline build bound seven outputs, all 30 desktop output files and three lockfiles. `Test-C1PreparationContract.ps1` 63/63 and `Test-PreparationIntegration.ps1` 128/128 cover staged settings, absent/present workspaces, immutable refusal snapshots and original launch-contract binding. No application launched. |
| C2: Windows PowerShell 5.1 CLI argv, three roots, profile, updates/telemetry, output and exit deadlines | `Start-VSCodeCampaign.ps1 -InstallExtension`; `ConvertTo-Native04Arguments`, `Get-Native04CodeArguments`, `Start-Native04CodeProcess`, `Invoke-Native04CodeCli` in `tools/windows/Wp03Native04.ps1` | `Test-Native04Contract.ps1` exercises console argv round trip, failure, output limits, deadlines, isolated flags, pinned update settings, offline and SID guards. Pinned VS Code was inspected as bytes. |
| C2: exact install/listing and immutable, session-bound receipt | `Invoke-Native04Install`, `Assert-Native04InstalledInventory`, `Read-Native04InstallReceipt` | `Test-Native04Contract.ps1` checks the exact `aether-private.aether-private-companion@0.1.0` listing, 28 installed payload files with the reviewed rewrite, index fields and single-use receipt; mismatches, extra bytes and stale pins are refused. Extracted fixture only. |
| C3: separate desktop/install/GUI/pairing gates; exact workspace and process identities | `Start-IsolatedSession.ps1`, `Start-VSCodeCampaign.ps1`, `Read-Native04Startup`, `Read-Native04GuiProcess`, `Assert-Native04MetadataPeer`, `apps/desktop/electron/native04.ts` | `Test-Native04Contract.ps1` checks receipt revalidation, incomplete GUI argv/install binding, exact Windows file URI and TCP tuple. `apps/desktop/tests/native04.test.ts` checks stale/foreign receipt and authorization refusals. A console probe independently distinguished the Python launcher from its AMD64 runtime. |
| C3: observation-only registration precedes transient credential; metadata-only acknowledgment and scope refusals | `apps/desktop/electron/main.ts`, `apps/desktop/src/renderer.tsx`, `backend/aether/channel/service.py`, `backend/aether/coding/transport.py` | `apps/desktop/tests/native04.test.ts`, `apps/desktop/tests/pairing-clipboard.test.ts` and `tests/test_phase2_metadata_only_launch.py::test_native04_metadata_dispatch_and_shutdown` exercise registration, stale observations, cancellation/expiry and a non-disclosing authenticated acknowledgment. `tests/test_phase2_metadata_only_launch.py::test_forbidden_operations_are_refused_by_the_backend` and `tests/test_phase2_metadata_only_launch.py::test_metadata_only_refuses_source_and_diagnostics_disclosure` cover authority and disclosure refusals. |
| C4: session-bound graceful exit, timing/exit codes, listener removal and preservation | `apps/desktop/electron/backend-client.ts`, `backend/aether/channel/service.py`, `tools/windows/Stop-IsolatedSession.ps1`, `tools/windows/Wp03Native04Shutdown.ps1` | `apps/desktop/tests/backend-client.lifecycle.test.ts` tests authenticated completion and fallback reporting; `tests/test_phase2_metadata_only_launch.py::test_native04_shutdown_refuses_a_different_signed_session` checks stale signed shutdown. `Test-Native04Contract.ps1` distinguishes normal, unexpected, fallback, external force (constructed fact), already absent, timeout, stale session and unknown termination, and refuses exits preceding the relevant close. `tests/test_wp03_shutdown_verdict_model.py` covers precedence of cleanup and containment failures. |
| C4: incomplete cleanup requires available install and GUI evidence | `Invoke-Native04Stop` in `tools/windows/Wp03Native04Shutdown.ps1` | Five mock scenarios in the [ledger](WP03_STATUS.md#3g-phase-4-ledger--c2c4-checkpoint-2026-12-07) exercised refusal for missing review pins and entry into the desktop-only cleanup branch, without looking up or closing a process. |

Release review: `D:\wp03-vsw-f2b262b56eae\review.json` (SHA-256
`f9e0d6b80275b23f5990c42f98a6f24b4d0927109f3c2ecb3163b03bff172bb1`),
pin check `D:\wp03-vsp-fc14dc5e5b96\run.json` (SHA-256
`5ec8fbe2931c36df6a1b1703b201ac85aeece29ca759351afdfde1e2a29660d9`).
Runtime probes: `D:\wp03-lineage-ecba1a42ddf7\lineage.json` (SHA-256
`02a98b184bf961e726e1a5b812cb37736beb8c151cb109596a780be935e5e734`),
`D:\wp03-electron-4dd65b121672\run.json` (SHA-256
`b3deff01b1773a691483a75c77a3a18aad4a7d226a48e90719b9aa12ae590e93`).
Offline venv provisioning: `D:\wp03-vp-9e5da331729c\provision.json` (SHA-256
`82cd5eb756408e6851490d15715cda6f2e2b05f9a1ee0f1bb427b967933bdb91`).

---

## Not claimed

These are capabilities and results that appear plausible but are **not**
established by any evidence in this repository:

| Not claimed | Why |
| --- | --- |
| Native-04 Windows native pass | The dated checks cover build, preparation and synthetic verification. The isolated install, GUI exchange and graceful cleanup remain unrun. |
| AppContainer isolation effectiveness | Native path untested; probe only checks exports. |
| Full pinned CPython 3.12.10 acceptance | The Windows backend checks cover scoped regressions. The native Phase 4 product flow remains open. |
| Real model/provider behaviour or cancellation | Fixture gateway is synthetic. |
| Qwen3.5-4B inference, prompt quality, offline operation | Not exercised. |
| Native approval UX | Fixture confirmation callback, not a real dialog. |
| Ordinary production file mutation | Production mutation stays closed. |
| Unisolated project-code execution | Runner stays `UNAVAILABLE`. |
| Multi-resource grant/execution | Not implemented. |
| Cloud/RSI fallback | Disabled by design. |
| Phase 3 native effect | Not authorized. |
| Electron GUI on Windows for Native-04 | No Native-04 execution or authorization. |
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

At the time of writing: **1650 passed, 8 skipped**; ruff clean; mypy clean over
163 source files, on CPython 3.11.2, Linux. The desktop check (`npm run check`
in `apps/desktop`) passes 184 of 185 with one pinned-interpreter skip, and the
six crash-integration scenarios pass against a real backend child. The VS Code
extension suite passes 8 of 8, and `npm audit` reports 0 vulnerabilities after
the `cross-spawn` override.
