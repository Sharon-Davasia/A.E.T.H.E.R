# AETHER OS — Implementation Status

**What exists and what has actually been verified.** The authoritative future architecture remains `docs/architecture/MASTER_SPEC.md`; this file distinguishes source changes from local and hardware verification.

## Current phase

**Phase 2 controlled integration is merged to `main`** (PR #36, merge
commit `14614dcf99c79477dec36e1c25e10e17397cf763`; final reviewed
source head `cd3c2930340ad496f0cffc10ed65e7b73bbb08bf`;
native-tested implementation head
`35f9bb0e344441ed86878b6b22e8b9d8765de5d8`). Schema v2 is active
(`ACTIVE_SCHEMA_VERSION = 2`) for the controlled candidate, and
controlled Activation B enables production-trusted grant issuance
*only* for validated acceptance-fixture launches, bounded to the
designated fixture project subtree. Ordinary launches refuse issuance
(`grant_issuance_disabled`) and execution (`mutation_not_enabled`).

**Formal Phase 2 acceptance: COMPLETE (owner-accepted).** The owner
acceptance record, including the independently executed native
interruption harness, is locally archived with the owner (see
`docs/engineering/PHASE2_WINDOWS_ACCEPTANCE.md` §8; artifacts remain
owner-held and are not archived in this repository). Phase 3
development does not reopen Phase 2.

**Phase 3 integration/activation-readiness gate (G01–G06) is
implemented** on top of the final batch: a controlled composition
factory with trusted lifecycle and parent-owned worker bootstrap,
the complete G02 desktop workflow (no typed internal ids), scoped
schema-v3 acceptance storage (ordinary storage stays v2), integrated
takeover/dialog handling, the native fixture contract with a
reproducibly built executable, and authoritative privacy/project/
activation hardening. Automated evidence is simulated/Linux only
(including a genuine authenticated cross-process simulated workflow
to a durable receipt). The runnable P3-01…P3-25 campaign and the
activation decision package are prepared for independent review;
native activation remains disabled in ordinary operation and no
owner-side run is requested yet.

**Consolidated pre-activation corrections A–E are implemented** on
PR #37 in one correction checkpoint (Linux/fake test surface only;
not native evidence): privacy-lifetime collection gates at the
provider boundary, verified packaged-app identity via the platform
package query with runtime-AUMID observer attribution, the
canonical fuzzy/alias resolver connected to the bridge and desktop
(FTS retrieval/display only), refusal of unsupported/unverifiable
launch records before approval, main-process-owned trusted project
registration restricted to the dedicated synthetic workspace
(sibling of the acceptance database directory), and
reconciled campaign/ordinary-mode documentation. The next step is
the single consolidated owner native campaign
(`PHASE3_NATIVE_ACCEPTANCE.md`), after which independent review
decides Phase 3 acceptance; no intermediate owner runs are
requested. Residual corrections R1–R5 (live running-process package
identity, separate synthetic workspace boundary, complete privacy
generation/lifecycle enforcement, resolver outcomes preserved across
desktop IPC, and procedure consistency) are implemented on top in a
follow-up checkpoint on PR #37, same Linux/fake test surface only.

Final residual closure F1–F6 is implemented on top in a third
checkpoint on PR #37 (same Linux/fake test surface): the workspace
directory itself is filesystem-validated and identity-bound
(substitution/identity drift refused at startup and registration),
foreground Explorer collection happens only inside one explicit
owner-initiated project-context check, desktop selection validity
is bound to the exact search completion + privacy generation,
campaign procedures use a fresh campaign directory inside the
owner evidence root, and package-query buffer reads are contained
and termination-checked.

Acceptance interaction closure C1–C4 is implemented on top in a
fourth checkpoint on PR #37 (same Linux/fake test surface; native
junction and Explorer-COM behavior remain owner-verified only): a
Windows junction regression proves workspace substitution refuses
startup validation and can never become the registration boundary;
the Explorer project check runs as a one-shot focus handoff armed
by the trusted desktop main process and succeeds only on actual
Explorer evidence captured from a verified foreground change within
60 seconds (no polling; unrelated windows cannot complete it);
renderer context display is bound to the privacy generation,
lifecycle and evidence freshness, dropping late responses after
invalidation; and the activation proposal permits only the exact
known untracked fixture in its clean-tree guard with every
controlled-startup variable defined.
Completion of C2/C3: arming additionally requires an explicit
native owner confirmation in the trusted main process (declining
makes zero backend arm calls); the backend handoff enforces
privacy/expiry/revocation at the collection boundary, validates
workspace scope before retaining any evidence, rechecks
authorization after native collection, and is consumed and purged
by every completion attempt and by pause, opt-out, generation
change, revocation, shutdown and expiry; the renderer binds
retained context to the authoritative campaign lifecycle
(execution availability and expiry) in addition to generation and
the 60-second freshness window. Candidate awaits independent
review; no native activation has been performed.

Activation-security clearance AS1/AS2: the captured sample is
bound to the original handoff identity, generation and deadline,
revalidated after native collection and scope validation (a sample
crossing the deadline, or invalidated/re-armed mid-collection, is
never retained); and the renderer's context-retention timer now
re-reads authoritative backend lifecycle state, so unexpected
revocation, expiry or disconnection invalidates displayed context
and voids in-flight responses.
Completion of AS1/AS2: the final original-arm identity check and
retention/consumption are atomic under the handoff lock (never held
across native collection or scope validation; cancellation or
replacement during scope validation retains nothing and preserves
any replacement arm); lifecycle monitoring uses a lightweight
authoritative read (no project detection, Explorer, UIA or
filesystem work), covers retained context plus pending arm and
completion attempts, fails closed on unknown lifecycle authority,
and drops late lifecycle readings superseded in flight.
Native-acceptance blockers N1/N2 (pre-campaign correction):
trusted-sender IPC is split - read-only state queries admit exact
WebContents/frame/URL identity before first focus (hidden startup
window), while privileged/authorizing/effectful channels keep the
additional focus requirement, with a bounded renderer startup
recovery; AppsFolder discovery now uses the documented Shell COM
contracts (ParseDisplayName 3-tuple, SHCONTF_NONFOLDERS |
SHCONTF_FASTITEMS, SHGDN_NORMAL vs SHGDN_FORPARSING with
AUMID-shape-gated identities) with staged truthful statuses and a
read-only diagnostic; the pinned Electron runtime is preflighted
offline (check-electron-runtime, wired as prestart) so acceptance
never triggers Electron's lazy binary download.

**Phase 3 final consolidated batch (F09–F14, CP6, CP7) is implemented
fake-backed** on top of CP4–CP5: authoritative persisted UI-operation
bindings enforced end-to-end, PolicyBroker/enablement integration,
production UIA inspection through the real supervised subprocess
worker, privacy-governed collection with lifecycle-bound snapshots,
truthful outcome classes, the native Win32 fixture source
(`tools/windows-fixture/`, never executed here), current-project
detection/dialog handling/pause-resume/restart reconciliation (CP6),
and the Electron Phase 3 verification surface over the authenticated
channel (CP7). The native acceptance campaign P3-01–P3-25 is prepared
(`PHASE3_NATIVE_ACCEPTANCE.md`, not run) and the activation proposal
awaits separate owner approval
(`docs/security/PHASE3_ACTIVATION_PROPOSAL.md`). No native Windows
evidence exists; native activation remains disabled
(`phase3_native_disabled` in ordinary launches) and schema v3 remains
inactive. Implementation-present only — not platform-verified, not
native-verified, not formally accepted.

**Phase 3 foundation (CP0-CP2) plus the CP3 completion batch
(CP3-B01..B06) is in development** on
`integration/phase3-windows-state-app-control` under a bounded
parallel-development authorization (Phase 2 acceptance is not
waived): typed app/window contracts with one generation/epoch and
real session-ephemeral `window:<uuid>` resource authority,
privacy-gated in-memory WorldState, a thread-owned native observer
(source written, fake-verified, activation disabled), an in-memory
application registry with real RapidFuzz alias resolution and trusted
discovery normalization, trusted launch-authority/confirmation
separation, and a bounded `app.launch` capability executed only by the
trusted coordinator against the authoritative persisted plan,
independently verified over separate fake-platform observations,
with durable navigation evidence integrated into `SQLiteTaskStore`
on a *prepared-but-inactive* schema v3 (`ACTIVE_SCHEMA_VERSION = 2`).
Native launcher/integrity source is written but activation-disabled. No
native observation is enabled, no real application has been
launched, and no UI interaction exists. See
`docs/engineering/PHASE3_PLAN.md` and
`docs/engineering/PHASE3_R1_DESIGN.md`.

**Phase 5 (local voice + ambient desktop UX) is operationally
integrated (WP1–WP11) on `arena/433f20ee-a-e-t-h-e-r`** atop the PR #38
baseline (`9214f9e19970b7363c4d724ce55fba8680ae80e2`). The earlier
"source-complete" claim was premature — production integration was
missing — and is replaced by the exact state below. The offline voice
pipeline (typed versioned contracts, 11-state lifecycle, session-bound
microphone permission, wake-word/PTT, Silero VAD and whisper.cpp STT
behind verified-asset manifests, Kokoro/Piper TTS with cancellable
bounded playback and barge-in, safe task interruption, 6 s follow-up
window) is now composed into the authenticated backend lifecycle: voice
request/event kinds travel over the trusted channel with metadata-only
and controlled launches refusing every voice kind at the backend
authority boundary; typed and voice input share one validated routing
boundary; navigation runs through registered roots and the trusted
verifier; code inspection runs through the authenticated VS Code review
workflow or reports honest unavailable; capture is native (Python
`SoundDeviceMicrophone`) and Chromium keeps a global media denial with
the consent-gated Chromium exception removed; push-to-talk drives the
actual recording lifecycle and whisper.cpp takes ephemeral WAV files
(never raw stdin); the ambient surface has its own renderer entry under
the restricted preload with a real Electron tray (Summon, dashboard, mic
privacy toggle, voice status, explicit Quit; hiding ≠ quit), a Task
Pulse bound to authoritative backend task events, and notification
presentation decided by the authoritative backend policy. Verification
is Linux synthetic end-to-end through the real channel subprocess:
backend 2229 tests / 0 failed / 10 skipped (164 Phase 5 + integration
tests), desktop 260 passed with exactly the 11 pre-existing Windows-only
baseline failures unchanged (enumerated in the acceptance doc), VS Code
extension 15/15, lint/typecheck/mypy clean. No latency, acoustic or
resource numbers are reported, no model weights were downloaded, and
Phase 5 acceptance is **not claimed** pending the candidate-specific
Windows procedure (synthetic regression, then a separately authorized
runtime/acoustic acceptance) in
`docs/engineering/PHASE5_VOICE_AMBIENT_ACCEPTANCE.md` §10. The complete
status ledger (WP1–WP11), requirement→test traceability, licence review
and unavailable states are in that document.

Everything below this section that describes PR #14 or earlier stage
branches as open/pending is **historical** and superseded by this section.

## Phase 0 baseline

- Phase 0 repository, contracts, deny-by-default policy, fakes, docs and manual-only Windows CI are merged in `main`.
- The user reports target Windows acceptance: 43 tests passed and the backend health endpoint succeeded. This browser-based environment cannot independently inspect the target laptop. The original Phase 0 status recorded Python 3.12/PowerShell checks as pending before that user report.

## Phase 1 implementation inventory (merged through PR #4)

- `backend/aether/model_gateway/`: replaceable gateway protocol/errors, local llama.cpp HTTP transport, schema-constrained generation, tokenization, protected readiness check, one-generation semaphore, token/time metrics, model capability discovery. No remote gateway or image generation is exposed.
- `backend/aether/model_runtime/`: manifest parsing, strict local path and file-inventory checks, streaming SHA-256/size validation for model assets and the configured llama-server executable, version/build gate, direct-child process supervisor with fixed arguments and manifest ID passed as `--alias`, loopback port preflight, authenticated tokenizer readiness using the fresh child API key, no proxy/HF token/`LLAMA_ARG_*` inheritance, offline hub mode, cancellation cleanup, no restart loop, shutdown and Windows Job Object source. Concrete runtime checksum/build values remain unverified and are not fabricated.
- `backend/aether/core/contracts/`: typed chat request/response, decision/proposal and model-manifest/readiness contracts. Manifest requires immutable 40-hex source/conversion revisions, asset hashes/sizes, runtime build ID and safe relative install path.
- `backend/aether/api/`: authenticated `GET /v1/health`, typed `POST /v1/chat/turns`, per-start bearer session, numeric loopback peer check, reject-only exact loopback Origin policy, request bounds, sanitized errors/logs, and runtime-process-aware readiness. No CORS middleware/headers or browser-based cross-origin support are provided. Built-in docs/OpenAPI are disabled in this local development surface.
- `backend/aether/context/`: fixed trusted guidance, bounded server-managed conversation context, token counter with conservative fallback, explicit truncation, no invented world state/memory, and untrusted evidence labels.
- `backend/aether/core/chat_service.py`: typed decision parsing, exactly one bounded repair, registered mock schema validation, IDs, bounded in-memory task/conversation records, no model-triggered tool execution, no cloud fallback.
- `backend/aether/core/tasks/` and `core/tools/`: deterministic Phase 1 state transitions (execution/verification states cannot be entered), synthetic mock registry, no-argument `PolicyBroker` denies all real OS actions, and Phase 2A registered contracts also deny until an executor and trusted approval flow exist. Stale `AWAITING_APPROVAL` mock proposals expire to `CANCELLED` after one hour and become reclaimable; capacity exhaustion is a typed 503. `propose_plan` and `offer_rsi` are completed discussion-only text turns, not approval flows.
- `backend/aether/benchmarks/`: synthetic benchmark runner and redacted JSON report; reports require a configured separate directory. It leaves unavailable metrics null and does not infer TTFT from full-response latency.
- `scripts/configure_dev_storage.ps1`: derives uv cache (`.cache/uv`), uv's default project-local environment (`backend/.venv`) and model root (`models/`) from this clone, placing them on the clone’s drive. Cache/model variables are process-scoped; it does not set or persist `UV_PROJECT_ENVIRONMENT` at User scope, avoiding unrelated-project effects.
- `scripts/run_backend.ps1`, expanded exit-checked `scripts/verify.ps1`, manual-only Windows CI, model manifest schema and Phase 1 setup/install/benchmark/Windows runbooks.
- Removed the untracked synthetic `backend/manifest.json`; `models/manifests/` contains the generated schema only, with no selected production model/runtime manifest.
- No model weights, llama.cpp executable, network inference, real OS action, Phase 2 executor or cloud provider was downloaded or introduced.

## Phase 2A implementation in the baseline (PR #5 and hotfix PR #6 merged)

- Added explicit trusted-directory registration, Windows-aware relative path rejection, canonical broker-issued resource IDs, protected-path checks, reparse/symlink checks, fixed-volume/device identity enforcement and version-drift revalidation in `backend/aether/core/resources/`.
- Added strict typed capability schemas, explicit T0–T3 metadata, unknown-operation denial and exact scoped resource checks. T3 always denies; all built-in filesystem capability contracts are non-executable; T2 mutation is denied pending a real trusted approval channel. The no-registry broker preserves Phase 0/1 deny-all behavior.
- Added versioned exact task/plan/step/capability/arguments/effect/resource-version grant contracts with immutable tuple-based operation/resource collections and deterministic matching foundations. `ExactApprovalGrant` is the intended authoritative Phase 2B persistence contract; the legacy Phase 0 `ApprovalGrant` is not Phase 2 authorization. No trusted issuer, durable store, Electron IPC approval, bearer-token privilege, mutation endpoint or executor is implemented.
- Windows reserved-name checks include superscript COM/LPT digits and `CONIN$`/`CONOUT$`. Case-folded resource-ID collisions between different physical entries at different canonical relative paths fail closed; atomic replacement at the same path refreshes the mapping/version and makes older references stale. `fs.inspect_file` means metadata-only (no file bytes), hence T0.
- Added synthetic adversarial tests for lexical traversal/Windows device names, sibling-prefix escape, symlink escape, unknown roots/volumes, secret paths, stale/forged references, atomic `os.replace()` refresh/stale-ref denial, case-collision preservation, unknown capabilities, immutable approval operation/resource collections, exact approval drift, replay/expiry/revocation and T3/T2 deny.
- `scripts/verify.ps1` runs pytest with `--basetemp` under ignored `<repo>/.cache/pytest-tmp` on the D: checkout, keeping synthetic `tmp_path` roots outside protected `%LOCALAPPDATA%` while leaving protected-path rules unchanged.
- Security boundaries, limitations and exact Windows validation checklist are in `docs/engineering/PHASE2A_RESOURCE_POLICY.md` and `docs/security/TRUST_BOUNDARIES.md`. No new ADR was needed; existing deny-all architecture remains unchanged.
- This is broker-side protection, not a sandbox; stat-derived version tokens do not eliminate TOCTOU. The user reports Windows 11 validation after PR #6, but the NTFS case-sensitive fixture and symlink test were skipped/blocked and junction/reparse, volume-boundary, and root-replacement validation remain pending. Arena has not independently verified Windows security acceptance.

## Phase 2B-1 implementation (PR #7 and #8 merged; test-only Windows stat-result correction in PR #9)

- Added versioned SQLite migration and `SQLiteTaskStore` for persistent task state, immutable canonical plan revisions and normalized steps, append-only audit events, and immutable approval-decision audit records.
- Task/plan/step schemas use the Master Specification state vocabulary and typed dependency DAG, resource versions, expected state/effect, risk, retry/idempotency, postcondition, and recovery metadata. Explicit state adapters preserve the Phase 1 `TaskState` contract and reject states that cannot be mapped.
- Startup verifies exact packaged migration-byte checksums and a code-pinned schema fingerprint, checks SQLite/foreign-key integrity, rejects missing/changed/future schema state, and pauses in-flight work only after acquiring the single-owner lock. POSIX locks the database inode directly, so replacing the historical `.owner.lock` pathname cannot give a second process authority; Windows retains the one-byte `msvcrt.locking` sidecar and its pathname-replacement/open-file semantics still require target-machine verification. A second live store fails closed; OS lock release permits crash recovery. Fresh planning/consent is required after restart.
- Database paths are absolute, component-checked for symlink/junction/reparse, hardlink, unsafe Windows names, fixed-volume changes, and parent identity substitutions. The intended LocalAppData-shaped location is not blocked by Phase 2A protected-user-file policy.
- Audit metadata is allow-listed and plan/user-goal redaction is conservative. SQL plan/step/event/approval-audit records are immutable/append-only. Approval decisions are non-authorizing; no trusted-root rehydration, grant loader/issuer, action consumption, executor, or filesystem mutation route exists.
- POSIX database permissions are owner-only; the POSIX lock is the database inode. Windows ACL, junction/reparse, actual `msvcrt` contention, and `.owner.lock` pathname replacement behavior remain target-laptop verification requirements.
- Windows 11/Python 3.12.10 report after PR #8: locked sync, imports, Ruff and strict mypy passed (56 files); full pytest reported **209 passed, 1 failed, 7 skipped, 1 warning**. The failed test was `test_parent_identity_drift_is_rejected_before_reads`: its global `Path.stat` monkeypatch reconstructed `os.stat_result` and dropped Windows extended fields, so the failure occurred during reparse inspection before the intended identity error. The authorized correction is implemented test-only and limits mutation to the target parent's ordinary `stat()` call; the target Windows suite must be rerun before treating this regression as accepted.
- Exact names/reasons for the seven Windows skips have not been supplied with `pytest -rs` evidence; keep their identities pending confirmation rather than infer them. Windows ACLs, `msvcrt` contention/sidecar replacement, junction/reparse paths, symlink checks, and native parent replacement remain open security validation, not accepted based on the reported passing checks.
- Target Windows checklist remains open in `docs/engineering/PHASE2A_RESOURCE_POLICY.md`; no Windows security or desktop acceptance is inferred from Linux tests.

## Phase 2B-2 Stage 2 implementation (merged in PR #11)

Stage 2 adds exact-preview evidence, a dedicated trusted-review presentation path and non-authorizing audit outcomes. Stage 2 Approve means only that the user reviewed the displayed preview; it never authorizes, grants, or executes anything.

- `backend/aether/core/approval_review.py`: canonical immutable `ExactPreview` (authority fixed as `REVIEW_EVIDENCE_ONLY`), deterministic SHA-256 digest over a canonical JSON payload that binds the full diff by digest only — diff bodies never enter the preview digest payload, audit events, or approval records. Preview construction rejects unknown criticals (absolute paths, secret-like text, control characters), cross-resource diffs, non-conservative recovery classes, risk/label mismatch, non-canonical JSON, resource drift, and **conflicting resource metadata across steps** (same resource ID referenced with a different display name or expected version now fails closed instead of silently collapsing to whichever step was projected last; consistent duplicates merge their operations).
- `PreviewReviewService` presents previews only from persisted PREVIEW_READY/AWAITING_APPROVAL tasks bound to the current plan revision/hash; `present()` fails closed (`ReviewUnavailableError`) when fresh plan/consent is required (REVISE or revocation after the latest `PLAN_REVISION_SAVED`), or the task is stale/unavailable. `record_outcome()` validates the review request identity against a recomputed preview; mismatched or stale requests persist bounded non-authorizing STALE/UNAVAILABLE audit events and never an approval; **full-diff acknowledgement is required for APPROVE only** — REJECT, REVISE and CANCELLED remain possible without accepting or inspecting a proposal. REVISE transitions the task back to PLANNING and requires fresh plan/consent; CANCELLED terminates; REJECT terminates as DENIED; APPROVE records audit evidence only and leaves the task AWAITING_APPROVAL. All outcomes write `NON_AUTHORIZING_AUDIT_RECORD` audit data with no grant/execution semantics.
- `backend/aether/core/persistence/sqlite_store.py`: `record_stage2_review_outcome`, `record_preview_revocation` (idempotent `APPROVAL_PREVIEW_REVOKED` with fresh-consent requirement), replay/conflict detection for idempotent redelivery (conflicting outcome or drifted identity raises `ReviewConflictError`); the original requested outcome is now persisted in Stage 2 event metadata (`requested_outcome`, allow-listed, no schema change) and verified on replay for STALE/UNAVAILABLE/REVISE/CANCELLED events, including after closing and reopening the store; legacy events without `requested_outcome` fail closed as invalid audit events, `is_stage2_preview_blocked` (missing task, wrong state, or fresh-consent blocker after the latest saved plan), orphaned-transition consolidation into shared `_commit_transition_unlocked` used by both `transition_task` and Stage 2 writes. Event metadata allowlist gains `preview_id`/`preview_digest`; no SQL schema change, no new migration, `0001_phase2b_core.sql` fingerprint unchanged.
- `apps/desktop`: new `shared/review.ts` (strict parsers/types; `REVIEW_EVIDENCE_ONLY`; rejects authority confusion, extra fields, control characters, secret-like text, absolute paths, non-canonical ordering, risk/recovery drift, non-LF diffs), new fail-closed `TrustedReviewProvider` (`electron/review.ts`) whose default cannot render a preview or record anything, narrow `desktop:review-preview` / `desktop:record-review-outcome` IPC behind sender/frame/file-URL validation and request parsing, frozen preload `getApprovalReview()`/`recordReviewOutcome()`, and `ApprovalReviewSurface.tsx` with accessible Approve/Revise/Reject/Cancel controls, full-diff inspection with an explicit acknowledgement checkbox (required only to approve; Revise/Reject/Cancel stay enabled without it), and explicit non-authorizing wording. Non-authorizing outcomes are the only capability; no grant, no filesystem, no execution path exists in the desktop.
- `apps/desktop/shared/review-integrity.ts` (Node-only, never importable by the renderer) and `tests/fixtures/stage2-exact-preview.golden.json`: backend-generated golden fixture pinning the complete Python-to-Electron preview representation — the camelCase renderer contract, the exact `digest_payload_canonical_json` bytes Python digests, the digest and both uuid5 identities. Electron-side integrity checks recompute payload/digest/IDs byte-for-byte (test-pinned); renderer parse checks are hygiene only and are never the verification or approval authority. Digest verification before presenting/recording a live preview belongs to the future trusted main-process provider on the authenticated channel.
- **Fail-closed delivery gap (by design):** the Stage 1 authenticated child protocol carries only a synthetic ping. No trusted backend transport feeds `PreviewReviewService` output to the desktop provider yet, so the shipped provider reports "review unavailable" and cannot display or record a real preview. Wiring an authenticated review-preview/outcome message kind into the child protocol is deliberate future work, not part of this PR.
- Backend verification (Linux, Python 3.11.2 venv): Ruff passed; strict mypy passed (57 files); full pytest **250 passed, 1 skipped** (the skip is optional model integration: `AETHER_RUN_MODEL_INTEGRATION=1` is not configured). Stage 2 adds 13 tests (8 new in `test_phase2b_stage2.py`, 5 golden-fixture contract tests in `test_phase2b_stage2_golden.py`) covering canonicalization/determinism, diff-bound digest changes, unknown-resource diffs, risk/recovery/path/secret rejection, full-diff acknowledgement gating (APPROVE-only with negative tests for REJECT/REVISE/CANCELLED), Approve-without-diff, conflicting-resource-metadata rejection and consistent shared-resource merging, audit-only approve semantics, reject-after-restart replay, identical concurrent requests (8 threads → one decision), replay-with-conflicting-outcome denial for STALE/UNAVAILABLE/REVISE **after closing and reopening the store**, stale plan/revision/diff drift (STALE, never approval), REVISE fresh-consent gating, CANCELLED replay, revocation ordering and idempotency, restart recovery (PAUSED + replay audit-only), injected event-write failure rollback, unavailable-state audit, full-diff non-persistence in the database bytes, tampered approval-record and tampered Stage 2 event fail-closed replay, and forged review identity rejection.
- Desktop verification (Linux): `npm run check` passes — ESLint, both TypeScript project checks, production renderer build + asset/theme regressions, **29/29 Node tests** (14 Stage 2 tests incl. S2-1 policy, golden-fixture digest correspondence, renderer-verifier import guard), **6/6 Python child tests**, Electron main/preload compilation. Not verified on Windows in this workspace.
- Stage 2 remained within scope: no grant issuance/storage/consumption, no T2/T3 execution, no filesystem adapter, no user-file mutation, no production schema migration, no new external network surface. Stage 2 tests use synthetic, non-sensitive fixtures only.

### Phase 2B-2 Stage 3 — independent-review corrections (merged with PR #12)

Independent source review accepted the architecture direction but required three corrections before merge. All three were implemented on the Stage 3 branch and are merged in PR #12.

- **S3-1 — Lost-acknowledgement reconciliation.** New narrow, read-only operation `review.get_outcome`: same bounded request schema as `review.record_outcome`; responds with the persisted acknowledgement for the exact immutable request identity (task, plan revision/hash, preview/request identity, requested outcome) proven by the approval record or Stage 2 audit event — `idempotentReplay: true` — or `not_recorded` / `review_conflict` / bounded failures. It never writes audit data, never transitions state, never presents a preview and requires no narrative source, so it confirms a previously persisted decision after a lost acknowledgement, after a terminal transition (DENIED/CANCELLED), after a REVISE (task returned to PLANNING) or after a full process restart. No new stale decision is created; no authorization is inferred; a drifted submission is never reconciled (the provider refuses it before any send). In the provider, reconciliation also covers a lost or unparsable record response; a missing record surfaces as an explicit non-receipt error instructing the user to re-record explicitly. The operation's justification: without it, an exact idempotent retry after a lost acknowledgement cannot confirm the persisted decision the backend already committed. Transport unchanged otherwise (same HMAC/session/bounds, same frame rules).
- **S3-2 — Narrative-source I/O failure.** `ReviewBridge._load_narrative` converts source-read failures (file deleted, directory-replaced, unreadable, oversized, replaced with an invalid/cross-task/malformed seed) into the existing bounded unavailable contract (`review_unavailable`) for both `review.get_preview` and `review.record_outcome`; nothing is acknowledged, no record is written, and the channel remains usable for subsequent permitted requests. No fallback to another narrative source is performed silently.
- **S3-3 — Hardened launch.** The child is spawned with fixed `-P -I -B -u -m aether.channel.service` (`-I` implies `-E`/`-s`: ignores `PYTHON*` env including `PYTHONPATH`/`PYTHONHOME`/`PYTHONUSERBASE` and suppresses user site-packages; `-P` safe_path, Python ≥ 3.11, removes cwd/script directory from `sys.path`). Imports resolve only through the selected interpreter's own installation metadata; `-I` does not prove physical module location — an editable development install legitimately imports the source checkout via an installed `.pth`/editable finder. Development: trusted selected interpreter with a controlled editable or installed AETHER package. Packaged release (future): non-editable verified package installation with import-provenance and integrity verification per the Master Specification (not implemented in this PR). No uncontrolled `PYTHONPATH`/user-site/cwd injection remains. Regression evidence: subprocess test with a hostile `PYTHONPATH` shadow package (sentinel never loads), a `sys.path` assertion (no cwd/user-site entries), a hostile-`PYTHON*` import test and an import-origin probe reporting the module resolution path; desktop integration test asserts the exact spawned argument vector and a `PYTHON*`-free child environment.
- Corrections added 19 backend tests (`backend/tests/test_phase2b_stage3_corrections.py`), 7 desktop live-channel integration tests (total 7 incl. reconciliation-after-restart and hardened-argparse) and 8 provider unit tests (lost-ack reconciliation semantics). Backend subprocess tests now themselves use the hardened flags.
- **Windows requirements (unchanged, still pending):** run the Stage 3 child-launch verification on the target laptop — fixed `-P -I -B -u -m aether.channel.service` arguments, child environment free of `PYTHON*` variables, import provenance for the `aether` package consistent with the selected installation mechanism (editable `.pth` in development; non-editable verified installation for any future packaged release), handle-inheritance behavior, Job Object/process-cleanup behavior. No Windows claim is made.

### Phase 2B-2 Stage 3 — authenticated exact-preview delivery (merged in PR #12)

- `backend/aether/channel/service.py` (`python -P -I -B -u -m aether.channel.service`): Stage 1 bootstrap + HMAC/session authentication, `channel.hello`, and exactly three narrow typed operations — `review.get_preview`, `review.record_outcome` and `review.get_outcome` (audit-only reconciliation; see the corrections section above). Unknown kinds terminate the session. No generic privileged operation exists. All payload validation lives in the bridge's defensive entry points; malformed, extra-keyed, oversized and replay-conflicted requests return bounded typed failures (`invalid_task`, `invalid_review_request`, `review_unavailable`, `review_conflict`, `preview_too_large`) and are never raised as exceptions into the request path. A preview exceeding the 64 KiB frame bound fails closed with `preview_too_large` instead of an undeliverable frame.
- `backend/aether/channel/review_bridge.py`: the single trusted backend peer for review operations. `get_preview_payload`/`get_preview` (both object-typed, never raise) verify the task exists, is PREVIEW_READY/AWAITING_APPROVAL, is not revoked/stale and renders the exact Stage 2 digest-bound preview; narrative sourcing is trusted and bounded (`AETHER_REVIEW_NARRATIVE` absolute-path JSON, or the dev seed). `record_outcome` is the single defensive outcome path into `PreviewReviewService`. The development database (`AETHER_REVIEW_DB`, absolute path required) is opened under an exclusive owner lock; oversized or unreadable narratives fail closed.
- `backend/aether/channel/dev_seed.py`: development/test-only synthetic scenario (fixed task `123e4567-e89b-42d3-a456-4266141740a1`, capability `fs.preview_edit`, canary `SYNTHETIC-STAGE3-CANARY-6b13d2`), activated only by `AETHER_REVIEW_DEV_SEED=synthetic-review`. Restart recovery advances the persisted plan to a fresh revision (fresh consent), never resurrects a terminal scenario, and writes only development-database audit rows — no user files, no network, no OS actions. Packaged builds never set these variables. The previous `scripts/seed_review_preview.py` stand-in was removed in this stage.
- Desktop: `shared/review.ts` gains exact-key wire parsers for the `review.preview`/`review.outcome`/`review.error` payloads (bounded machine-readable reasons, fail closed). `electron/backend-client.ts` gains `reviewGetPreview(taskId)` (UUID-validated) and `reviewRecordOutcome(request)` on the same authenticated pending-request/timeout path as the ping, with per-request expected kinds enforced in `handleFrame`; a `review.error` frame rejects with typed `ReviewChannelError` (bounded reason); any other kind mismatch is a protocol violation and tears down the session. `electron/channel-review-provider.ts` implements the Stage 2 trusted-provider contract over the channel: ready-state check, wire re-parse, Python canonical digest + uuid5 identity verification **before presentation**, trusted main-process-configured task id (`AETHER_REVIEW_TASK_ID`, development-only; fixed synthetic id under the dev seed; unset and fail-closed in packaged builds; never renderer-controlled), **fresh re-fetch and field-for-field re-verification immediately before recording**, and acknowledgement validation (schema, `requestedOutcome` match, `granted: false`, `executionAvailable: false`, `auditPersisted: true`) before any success is shown. Any failure presents `unavailable` or records nothing.
- Launch wiring: main spawns the service (`args: ['-P', '-I', '-B', '-u', '-m', 'aether.channel.service']`, no `PYTHON*` variables in the child environment; the backend package must be installed in the invoked interpreter — development `uv sync` editable install / future packaged wheel in the bundled interpreter), forwards only absolute-path development review seams, and overrides the hello-frame Python version expectation only via development `AETHER_DEV_PYTHON_VERSION` (packaged default remains the 3.12.10 pin). The desktop trust posture is unchanged: the four fixed preload calls, sender/frame/file-URL/focus validation, no new renderer privilege, `shared/review-integrity.ts` and the provider remain unreachable from the renderer.
- Backend verification (Linux, Python 3.11.2 venv `/tmp/aether-stage3-venv`): Ruff passed; strict mypy passed (62 files); full pytest **285 passed, 1 skipped** (optional model integration). Stage 3 adds 35 tests (`backend/tests/test_phase2b_stage3.py` and `backend/tests/test_phase2b_stage3_corrections.py`): subprocess wire round trips (ready preview with `authority=REVIEW_EVIDENCE_ONLY`, APPROVE→persisted audit + idempotent replay, REJECT→DENIED, stale revision→STALE non-persistence, full-diff-ack gating, malformed/unknown/extra-keyed requests failing closed without teardown, unknown kind→exit 2, `preview_too_large` bounded fallback, unavailable-without-config, oversized-but-digest-bound diff rejection) and in-process bridge tests (identity forgery rejection, narrative bound checks, close/reopen audit replay).
- Desktop verification (Linux): `npm run check` passes — ESLint (zero warnings), both TypeScript project checks, renderer production build, **55/55 Node tests** (19 Stage 3 trusted-provider unit tests — forged digest/preview-id/review-request-id/task/plan-hash/action-intent/diff rejection before presentation, drifted-preview refusal before recording, replay pass-through semantics, lost-acknowledgement reconciliation from persisted audit evidence, drifted-submission never reconciles, conflicting/forged reconciliation rejected — plus 7 live-channel integration tests spawning the real hardened `aether.channel.service` against a temporary development database verifying the Python canonical digest in TypeScript, the non-authorizing persisted acknowledgement, idempotent replay, the exact hardened argument vector, `PYTHON*`-free child environment, PYTHONPATH-shadow rejection, missing-database fail-closed, lost-acknowledgement reconciliation, and reconciliation of a persisted REJECT after a full process restart; integration tests skip explicitly when no backend-importable Python is found, set `AETHER_DEV_PYTHON`), **6/6 Python child tests**, Electron main/preload compilation. No Windows run of Stage 3 has been performed; Windows claims remain pending target-laptop verification.
- Requirements → evidence map: authenticated exact-preview delivery → live-channel integration tests (`tests/stage3-review-channel.test.ts`) and `pipe.integration.test.ts`; verification before presenting/recording → `tests/stage3-review-provider.test.ts` and `tests/stage2-integrity.test.ts`; non-authorizing persistence and replay → `backend/tests/test_phase2b_stage3.py` + acknowledgement assertions; drift-before-record refusal → provider unit tests; oversized-preview fail-closed → backend `preview_too_large` test + `parseReviewGetResponse`; no renderer authority → renderer never imports `review-integrity` (source-scan test) and IPC surface unchanged; fail-closed when unconfigured → unit + integration tests (missing DB → `review_unavailable`); audit-only replay → integration replay assertion; no production-schema migration → `0001_phase2b_core.sql` fingerprint unchanged, no new migration files.
- Stage 3 remained within scope: no `ExactApprovalGrant` issuance/storage/consumption, no T2/T3 execution path, no filesystem adapter, no user-file mutation, no automatic planner or merge, no production schema migration, no Phase 2C/2D or Phase 3 work, no new external network surface. Stage 3 tests use synthetic, non-sensitive fixtures only. Independent review of PR #12 is complete and the PR is merged.

### PR #11 independent-review corrections (S2-1…S2-4)

- **S2-1** — The backend now requires the full-diff acknowledgement for **APPROVE only**; REJECT, REVISE and CANCELLED are recorded without accepting or inspecting the proposal. UI button state mirrors the rule (`canRecordOutcome` in `shared/review.ts`, negative+positive tests on both sides).
- **S2-2** — `_preview_resources` fails closed on conflicting display name/expected version for the same resource ID across steps instead of silently collapsing to the last projection; consistent duplicates merge operations. Multi-step regression tests included.
- **S2-3** — Stage 2 events now persist `requested_outcome` (allow-listed metadata key; no schema change, no migration) and the replay path verifies it; same-identity replay with a changed outcome or changed preview data raises `ReviewConflictError` consistently, including after the store is closed and reopened. Legacy events lacking `requested_outcome` fail closed as invalid.
- **S2-4** — Backend-generated golden fixtures (`scripts/generate_stage2_golden.py` → `apps/desktop/tests/fixtures/stage2-exact-preview.golden.json`) pin the complete Python-to-Electron representation: camelCase renderer contract, exact `digest_payload_canonical_json` bytes, SHA-256 digest, preview ID and review request ID (uuid5). Node-side `shared/review-integrity.ts` recomputes and verifies these byte-for-byte (never imported by the renderer; a source-scan test enforces that). Digest verification before presenting/recording a live preview is the obligation of the future trusted main-process provider over the authenticated channel; the renderer is never the authority. No `ExactApprovalGrant`, grant, or execution integration was added.
- No production schema change was required or made; `0001_phase2b_core.sql` fingerprint unchanged.

## Verified in this sandbox (Linux, Python 3.11 override)

- `uv sync --directory backend --python /usr/bin/python3.11 --all-extras --locked` — passed; dependencies remained locked.
- Hotfix Ruff lint and format checks passed; strict mypy passed for 56 source files on Linux and with `--platform win32` (type-target simulation only, not Windows execution).
- Persistence adversarial tests (`tests/test_phase2b_persistence.py`) — **53 passed**.
- Full pytest — **216 passed, 1 skipped**. The skip is optional model integration (`AETHER_RUN_MODEL_INTEGRATION=1` is not configured); the non-failing warning is Starlette/HTTPX deprecation. Existing Phase 0/1 regressions remain in the current suite.
- Linux parent-path tests passed: native substitution and deterministic identity drift. No Windows native parent-replacement behavior is inferred; WinError 5 and symlink skips remain in the target validation register.
- Built the backend wheel and confirmed its packaged migration bytes match pinned SHA-256 `709077298230c7065c6778b3149f93b679b6e678220e2d1a34d3540a348d741e`; migration SQL and schema pins were unchanged.
- Locked workflow import check and authenticated health `TestClient` check both passed (health returned HTTP 200).
- Stage 2 (this branch, Linux): Ruff and strict mypy passed (57 files); full pytest **250 passed, 1 skipped** (optional model integration); desktop `npm run check` passed (**29/29** Node tests, **6/6** Python child tests). The desktop review provider was fail-closed; Stage 3 (branch `arena/bff0ea7b-a-e-t-h-e-r`) wires the authenticated channel to the trusted backend-hosted review service. No Windows execution was performed.
- Stage 3 (merged, Linux): Ruff and strict mypy passed (62 files); full pytest **285 passed, 1 skipped**; desktop `npm run check` passed (**55/55** Node tests including 7 live-channel integration tests against the real hardened `aether.channel.service`, **6/6** Python child tests). No Windows execution was performed.
- Stage 4 (this branch, Linux, Python 3.11 venv `/tmp/aether-stage4-venv`), after the S4-9 final boundary closure (S4-1…S4-9): `ruff check` passed; `ruff format --check` passed for the Stage 4 files; strict mypy passed (**73** source files); full pytest **401 passed, 1 skipped** (the skip is optional model integration); desktop `npm run check` passed — ESLint clean, both TypeScript projects, renderer production build, **61** Node tests (54 pass / 7 skipped by design), **6/6** Python child tests, Electron main/preload build; `scripts/generate_stage2_golden.py --check` reported the golden fixture up to date. Stage 4 adds 114 tests in `tests/test_phase2b_stage4_grants.py` plus a recovery-class binding test in `tests/test_phase2_approval_binding.py`. The proposed version-2 migration bytes did not change in the S4-6…S4-9 rounds (no schema delta was required): the proposed SHA-256 remains `d2a02f54…` and the proposed schema fingerprint `dec68c2c…`. Production issuance remains disabled — there is no authenticated authorizing origin and no production preview source (`PRODUCTION_PREVIEW_AUTHORITY` is `NullPreviewAuthority`), and the default production-configured ledger refuses **all** new grant issuance (`GRANT_ISSUANCE_DISABLED`, checked from its own configuration before any permit is inspected), so no caller-supplied permit — including one minted by the central trusted decision — can enable production issuance. Reads and consumption of existing grants are unaffected. The version-1 migration bytes (`70907729…`) and schema fingerprint (`02f3cac7…`) are unchanged; the proposed version-2 migration was **not** applied, registered or fingerprinted in production code. No Windows execution was performed.
- A Starlette `TestClient`/HTTPX deprecation warning remains non-failing; no actual Windows or model compatibility is inferred from it.
- PR #14 (this branch, Linux, Python 3.11 venv): `ruff check` passed; strict mypy passed (71 files); full pytest **429 passed, 1 skipped** (the skip is optional model integration); new migration suite **28 passed**; wheel build contains both migrations with matching pins and no `proposed_migrations/` residue; desktop `npm run lint`, `typecheck`, `npm test` (**54 pass, 0 fail, 7 skipped**) and `npm run test:python` (**6 passed**) all passed. Mutation checks confirmed the new tests fail when the activation gate, the issuance gate or the active-version bound is removed. Linux only — no Windows behaviour is inferred.
- Added exact checked-in JSON-schema drift enforcement; runtime executable checksum, startup cancellation/cleanup, port conflict, authenticated readiness, post-start process exit, task TTL/capacity and controlled API-health failure tests use synthetic bytes, fake processes, and `httpx.MockTransport`.
- FastAPI tests cover authenticated health/chat with fake gateways, sanitized health timeout and dead-child status, typed errors, prompt/context limits, no auto tool execution, mock-only behavior, non-loopback/origin rejection (without CORS support), and unavailable model status.
- No real external API, model, runtime executable or Windows process operation was contacted.

A Starlette deprecation warning remains in the test environment: its TestClient currently warns about the selected HTTPX transport. It does not fail tests; no actual Windows or model compatibility is inferred from it.

## Model source and configuration — pending, no fabricated metadata

Preferred candidate supplied by the user: `https://huggingface.co/ggml-org/Qwen3.5-4B-GGUF`, file `Qwen3.5-4B-Q4_K_M.gguf`. The exact immutable revisions, size, complete SHA-256, exact license, GGUF metadata, chat template, projector needs and compatible pinned Windows CUDA build remain unverified. This environment cannot access Hugging Face. The current runtime code is generic and consumes a manifest, but **no concrete Qwen manifest is present**, and startup will fail closed without one. No weights or runtime binaries were downloaded.

The official llama.cpp server README was inspected on GitHub for its HTTP API/authentication/tool flags and documents `--alias` as the model name used by REST APIs ([server README](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md)). The supervisor now passes the manifest ID as that alias, but compatibility with the eventual pinned runtime is **not live-tested**. Exact compatible version/commit, executable SHA-256, Windows CUDA build metadata and model artifact facts remain **not pinned or verified**. Upstream `/health` is unauthenticated and loopback-restricted; readiness additionally requires the supervised child to remain alive and a bearer-authenticated tokenizer response using its fresh API key.

## Not yet verified (requires the target Windows laptop)

- `scripts/verify.ps1`, `scripts/configure_dev_storage.ps1`, and `scripts/run_backend.ps1` PowerShell execution.
- Python 3.12 on Windows (sandbox verification used 3.11 override).
- Windows Job Object struct/API behavior, interaction with Cursor’s process containment, process cleanup after backend crash, and orphan-free shutdown.
- Exact Qwen GGUF provenance/license/hash/size/template/projector facts; compatible pinned llama.cpp Windows CUDA build; no-download manual install procedure.
- RTX 4050 CUDA loading, GPU-layer sweep, VRAM/RAM, thermals, throughput, actual text/chat-template and structured JSON quality, process startup and V-01.
- Actual disconnected-network operation and firewall-level egress behavior.
- No benchmark was run here; no performance figure is claimed.

## Phase 1 acceptance status

**Phase 1 implementation ready for Windows foundation checks — not yet fully complete.** Model-specific manifest/install instructions and V-01 remain blocked on artifact/runtime verification; all actual model, CUDA, offline and hardware acceptance remains pending. The final sign-off criteria in the user directive are not yet met.

| Requirement | Status |
|---|---|
| Authenticated local chat API | Implemented; fake-gateway tests pass; target Windows API launch unverified |
| Model gateway/supervisor | Implemented generically; runtime flags/build unverified against selected artifact |
| Manifest/integrity enforcement | Implemented and tested on synthetic fixtures; no concrete Qwen manifest |
| Context/structured decision validation | Implemented; tests pass using fake gateway; model quality unverified |
| Deterministic task lifecycle | Implemented; execution transitions blocked; tests pass |
| Mock tools and deny-by-default OS policy | Implemented; synthetic-only; tests pass |
| Offline behavior | Code path constrained and mocked tests pass; real Windows offline test pending |
| Benchmark tooling | Implemented; not run against real model/hardware |
| Windows PowerShell / Python 3.12 | Pending user laptop execution |
| V-01 RTX 4050 benchmark | Pending verified assets and target laptop |

CI remains manual-only. Phase 2A is in the baseline after PR #5 and hotfix PR #6 were merged; PR #7, #8, #9 and #10 (Phase 2B-1 persistence and the Stage 1 desktop foundation) are merged. Stage 2 is on branch `arena/ac46d51a-a-e-t-h-e-r` awaiting independent review; Stage 3 is on branch `arena/bff0ea7b-a-e-t-h-e-r` awaiting independent re-review after the S3-1/S3-2/S3-3 corrections; `main` has not been modified by either. Automated secret scanning remains pending.

## Phase 5 — final worker and conversation corrections (2026-12-08)

The Phase 5 functional-integration candidate (PR #39, branch
`arena/433f20ee-a-e-t-h-e-r`) received a bounded correction assignment over
`b8db141`: owned recognition/synthesis worker execution, StageExecutor
cancellation/generation/shutdown corrections, microphone privacy and stale
result race closure (post-recognition revalidation), one unified spoken/typed
conversational boundary with session/generation-bound bounded operation
registries, and explicit desktop Stop cancellation of speech + listening +
exact conversation operations.  The authoritative acceptance/traceability
ledger is `docs/architecture/PHASE5_VOICE_AMBIENT_ACCEPTANCE.md` (§13-§14);
the engineering copy of that document is a pointer stub and must not be
re-duplicated.  Verification at `d6bbfec`: backend 2293/0/0/10 (mypy/ruff
clean), desktop 287 tests with 11 pre-existing failures (exit 1;
lint/typecheck/build clean), extension 15/15.  **Correction:** those 11 were
labelled "Linux-only" in error — 7 recurred on the December 8 Windows run
(§15 of the acceptance document); the classification is retracted.  Windows
Part A/Part B procedures and the unavailable-capability list (WebRTC-APM,
full-duplex AEC, acoustic measurement, streaming Whisper) are unchanged; no
readiness claims.

## Phase 5 — Windows Part A regression closure (2026-12-08)

Bounded correction assignment (items A-G) over `d6bbfec` on branch
`arena/433f20ee-a-e-t-h-e-r` (PR #39).  Owner Windows Part A results
(`D:\p5-check-d6bbfec\verification.txt`, Windows 11/CPython 3.12.10/Node
22.22.3): backend 2258/1 failed/34 skipped/1 deselected; desktop 278/9/0;
desktop python 22; extension 15; all lint/format/mypy/typecheck/build gates
pass.  Root causes resolved together: (A) owned backend child settlement
with verified cleanup before fixture removal; (B) reviewed test-scoped Git
runtime provisioning (`apps/desktop/tests/support/git-runtime-provisioner.ts`
carries the manifest format, inventory rules and owner identity-review
procedure; production pins and integrity controls unchanged; the
`os.name != "nt"` availability gate removed and POSIX exec bits restored in
`stage()`); (C) cross-platform voice launch-config tests with independently
derived canonical expectations; (D) bounded verified settlement of owned
backend diagnostic processes (including the Windows venv launcher tree)
before test-fixture removal; (E) VerifiedModelPort coroutine settlement with
the unawaited-coroutine RuntimeWarning treated as a test failure; (F)
authority/cancellation linearization at the dispatch boundary with
adversarial deterministic race tests.  Closure verification (actual):
backend 2302/0/0/10 exit 0 (junit), mypy/ruff clean exit 0, desktop
lint/typecheck/build clean, `npm test` 289 tests/287 pass/0 fail/2 skipped
exit 0, `test:python` 22 OK, extension 15/15 exit 0.  The "11 Linux-only
failures" classification is retracted (7 were missing Git provisioning, 4
were sandbox interpreter-resolution faults; all 11 now pass).  Inaccurate
revision dates "(2026-12-12)" corrected to the actual commit date
2026-12-08.  Remaining owner prerequisites: Windows Part A re-verification
of this candidate; optional owner-reviewed `AETHER_TEST_GIT_INSTALL`
provisioning (procedure in the provisioner module); Part B remains
separately authorized and unrun.  `D:\A.E.T.H.E.R` untouched; no readiness
or speech-quality claims.

**2026-12-08 (Phase 5 — Final Authority Preservation and Test Integrity):**
one bounded correction over published checkpoint `449b100`, commit
`56725a16ae3966a570da694c43cacbfb3f873642`, five items:
(1) Phase 4 production platform restriction restored in
`CodingTransportHost.inspect_repository` (`git_platform_unsupported` refusal
on non-Windows); the only Linux testing permit is an explicitly injected
`SyntheticGitPlatformBoundary` (`backend/aether/coding/synthetic_test_boundary.py`,
provenance `synthetic-test-fixture`) at the acceptance-fixture composition;
NO environment-variable bypass; production platform support not expanded.
(2) Test Git runtime provenance corrected in `git-runtime-provisioner.ts`:
`owner-reviewed-manifest` / `owner-reviewed-install` versus
`synthetic-test-fixture` strictly distinguished; Windows provisioning is
explicit-only (`AETHER_TEST_GIT_INSTALL` or reviewed manifest+digest) with
the COMPLETE `git.exe` + `*.dll` inventory verified and `cmd\git.exe`
launcher directories refused; owner read-only inventory command and reviewed
provisioning procedure in the module header; no silent executable
substitution; production pins never regenerated; `reviewSha256`, scope and
`reviewText` contracts preserved.
(3) Dispatch/cancellation synchronization completed in `voice/service.py`:
all invalidation paths (`disable_microphone`, `revoke_consent`,
`cancel_listening`, session replacement) run in the `_dispatch_lock`
protocol; `DispatchAdmission` bounded records make final admission+enqueue
indivisible vs cancellation (validation lock released before enqueue NEVER);
already-admitted operations keep safe-checkpoint semantics; no lock held
across inference or device I/O; 4 new barrier-controlled revocation tests
(dispatch-settlement file now 13/13).
(4) Windows test process settlement corrected in
`startup-refusal.interop.test.ts`: no `taskkill` on a historical pid (root
terminated only while alive; descendants only as pid+creation-date
re-verified identities, without `/T`); bounded taskkill with inspected
outcomes; actual descendant settlement VERIFIED before fixture removal, and
an unverifiable settlement preserves the fixture with an honest failure; no
unrelated processes touched.
(5) Final bounded checkpoint published (acceptance §16).  Linux synthetic
verification (separate from Windows acceptance): backend 2306/0/0/10 exit 0
(incl. 4 barrier tests), mypy 195 clean, ruff clean, desktop 289/287/0/2
exit 0, `test:python` 22 OK, extension 15/15.  Synthetic disclosure: the
Linux Git runtime inventory is harness tooling (`synthetic-test-fixture`,
not an operational approval); dispatch tests use deterministic port doubles;
no speech-quality claims; batch recognition only.  Owner prerequisites:
item-2 Git identity review (command/procedure in the provisioner), pinned
CPython 3.12.10, `D:\A.E.T.H.E.R` clean rebuild, Part B separately
authorized and unrun.  Forbidden scope untouched (no main merge, no hosted
CI, no mic capture, no Native-04, no AppContainer, no Phase 6, no
production pin changes).

**2026-12-08 (Phase 5 — Final Coroutine Settlement Regression):** bounded
BACKEND-only correction over checkpoint `7343b80`, after the owner's actual
Windows verification at `D:\p5-check-7343b80\verification.txt` (backend
2272 passed / 1 failed / 33 skipped / 1 deselected / 2 warnings; desktop
289/0/0; desktop python 22/22; extension 15/15; ruff/mypy/desktop
lint/typecheck/build/git-diff exit 0; ten of eleven verification commands
passed; MinGit test archive SHA-256
e3bf78351fe777fba47ddee5950082f8a98bb0f02604fdc7ba3ee2cb68ffa877;
test-only Git manifest SHA-256
3e48698dcbfd0d042385db6368694de79a00ada3eec8ed829d36913f134a6db5;
68 runtime files, valid Authenticode; all previously failing desktop tests
pass on actual Windows).  Four items: (1) `_HangingGateway` corrected to the
real `ModelGateway` protocol (`messages` positional, `max_tokens` keyword -
the `**kwargs` double raced an immediate TypeError that made
`cancel_operation` return False); the test now establishes an actual
cancellable pending generation via the gateway `started` event, with a
separate deterministic test for cancellation before coroutine execution
(loop-block barrier) and strengthened cancellation assertions; (2)
`VerifiedModelPort` shared-loop coroutine settlement: atomic submission
admission vs shutdown, queued-submission + materialized-task registry,
FIFO-barrier `close()` settlement of this port's own work on owned AND
shared loops (cancel AND await; never a cancelled-future-only proof; no
sleep counting; never touches unrelated shared-loop tasks),
`Future.cancel()` never under the lock its done callback acquires
(expiry-deadlock fix in `_prune_ops`), late completions never overwrite
cancellations, bounded settlement deadlines with honest
`coroutine_settlement_unverified` reporting, `VoiceBridge.shutdown` settles
the port before the shared loop closes, single supervised model runtime
preserved; (3) deterministic regression coverage - 8 scenarios +
honest-unverified test (dispatch-settlement now 20/20, stable across
repeated runs), never-awaited and destroyed-pending warnings treated as
test failures, all resources cleaned in finally blocks (shared-loop test
teardowns now close their loops); (4) published (acceptance §17).  Linux
synthetic verification (separate from Windows acceptance): backend
2313/0/0/11 exit 0 (the +1 skip = WP03 VSIX-digest check, artifacts absent
in this sandbox), targeted 88/88, mypy 195 clean, ruff clean.  Awaiting
owner Windows Part A re-verification; Part B separately authorized and
unrun; no readiness or speech-quality claims; batch recognition only.
Forbidden scope untouched; `D:\A.E.T.H.E.R` untouched.

**2026-12-08 (Phase 5 — Deterministic Expiry Test Correction):** isolated
TEST-ONLY correction over checkpoint `59b946f`, after the owner's actual
Windows verification at `D:\p5-check-59b946f\verification.txt` (backend
2279 passed / 1 failed / 33 skipped / 1 deselected; settlement suite 19
passed / 1 failed in EACH of three consecutive runs; ZERO unawaited-coroutine
warnings - the §17 settlement fix confirmed effective; zero unraisable
exceptions; ruff lint exit 0; ruff formatting 340 files compliant; mypy 198
source files clean; git diff exit 0; desktop rerun deferred, previous
Windows desktop evidence 289/289 at `7343b80`).  The failure
(`test_expired_operation_cancellation_without_deadlock`, assert cancelled
observed pending) was a TEST defect: the test monkeypatched
`CONVERSATION_OP_TTL_SECONDS` to 0.0 and assumed monotonic-clock
advancement, while production `_prune_ops()` correctly preserves pending
operations while `age <= TTL` (age == 0, TTL == 0 -> correctly pending).
Fix: deterministic fixture - the expired operation's recorded submission
timestamp is backdated under the registry lock to strictly older than the
ACTUAL configured TTL plus a positive margin (expiry decided by the
fixture, never clock resolution), with all preserved properties kept
exactly (protocol-conformant gateway, started-event sync, bounded polling
join, exact cancelled/detail assertions, idempotent-cancel assertion,
coroutine-warning enforcement, finally cleanup) plus the required
complement: a second unexpired operation remains pending and undisturbed.
Production expiry semantics UNCHANGED (no production defect found); no
arbitrary sleeps; no weakened assertions.  Verification: settlement suite
10 consecutive runs at 20/20 (plus 25 total repetitions of the corrected
test), full backend 2313/0/0/11 exit 0, ruff lint/format clean, mypy 195
files clean - all exit 0; zero warnings.  Awaiting owner Windows
re-verification; Part B separately authorized and unrun; no readiness or
speech-quality claims.  Forbidden scope untouched; `D:\A.E.T.H.E.R`
untouched.

**2026-12-08 (Phase 5 — Restricted Integration Acceptance Record):
DOCUMENTATION-ONLY record of the owner's consolidated Windows regression
verification of candidate `a1fd2196729966fd00c0cf9f41c961ecdd91ed3e`
(acceptance §19).  Environment: Windows 11, CPython 3.12.10, Node 22.22.3,
npm 10.9.8, separate clean checkout `D:\aether-p5-d6bbfec`.  Backend:
2280 passed / 0 failed / 33 skipped / 1 deselected; settlement suite 20/20
in each of three consecutive runs; zero unawaited-coroutine warnings; Ruff
lint and formatting passed (340 files compliant); mypy clean across 198
source files.  Desktop (consolidated runs - NOT a single 289/289 run):
full regression 284 passed / 5 failed due to
`git_runtime_verification_timeout`, all five within the six-case coding
crash/recovery suite; targeted recheck of all six cases 6 passed / 0 failed
/ 0 skipped / exit 0 (24613.4154 ms) on the exact same candidate and
independently reviewed MinGit test manifest, with no timeout changes,
source changes or security relaxation between runs; desktop Python 22/22;
every desktop test passed across the consolidated runs.  Previous Windows
candidate `7343b80` achieved 289/289 desktop tests, desktop build, lint,
typecheck and extension 15/15; source and dependency inventories unchanged.
Git test runtime: official MinGit 2.56.0.4 x64 archive (SHA-256
e3bf78351fe777fba47ddee5950082f8a98bb0f02604fdc7ba3ee2cb68ffa877),
test manifest SHA-256
3e48698dcbfd0d042385db6368694de79a00ada3eec8ed829d36913f134a6db5, 68
files, valid Authenticode; test-only provenance, NOT production runtime
approval.  Evidence: `D:\p5-check-a1fd219\verification.txt`,
`D:\p5-check-a1fd219\backend-results.xml`,
`D:\p5-check-a1fd219\git-crash-recheck\verification.txt`.  Acceptance
disposition: architect recommendation - eligible for owner-approved
RESTRICTED Phase 5 integration using consolidated Windows evidence; owner
approval of the restricted merge follows separately.  Explicit limitations
(all recorded, none waived): full single-run desktop regression reliability
not established on the final candidate; Git verification timeout
sensitivity remains an operational limitation; Native Part B unrun; Master
Specification Phase 5 full operational acceptance outstanding; real
microphone capture, local model inference, STT/TTS and acoustic quality
unverified; persistent streaming Whisper and full-duplex AEC unavailable;
submission registry retains settled records without demonstrated bounded
pruning (resolve before unrestricted runtime acceptance); Native-04 and
AppContainer blocked; no production runtime identity changes.  No
implementation, test, dependency, runtime-configuration or approved-pin
change; `D:\A.E.T.H.E.R` untouched; no main merge, no Phase 6, no hosted
CI.
