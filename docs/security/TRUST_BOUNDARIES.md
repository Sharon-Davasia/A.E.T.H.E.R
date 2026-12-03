# AETHER OS — Trust Boundaries (Phase 1 foundation)

**Status:** Phase 1 boundaries plus the merged Phase 2A resource/policy contract foundation, merged Phase 2B-1 persistence, merged Phase 2B-2 Stages 2–3 non-authorizing review-evidence presentation and transport, and the Stage 4 exact-approval-grant *foundation* (capability contracts, fail-closed validation and a schema-version-2 ledger that is proposed, not applied). Still no filesystem execution, no production grant issuance and no mutations.

## Phase 1 process and module layout

| Process/module | Trust and allowed responsibility |
|---|---|
| FastAPI backend | Normal user, developer launcher binds `127.0.0.1`; peer-loopback check, ephemeral bearer session, exact-origin allowlist; typed chat/status only |
| `model_gateway` | Internal HTTP client constrained to numeric loopback, requires model-server key for inference/tokenization; no filesystem writers, shell, credentials or Windows automation imports |
| llama.cpp server | Separate ordinary-user process, `127.0.0.1`, authenticated protected routes; no tools/agent/MCP; no independent OS-action privileges |
| `model_runtime` supervisor | Verifies manifest and files, launches an exact configured executable with fixed arguments and `shell=False`, starts one server, no automatic restart; Windows Job Object containment is generated but needs target Windows validation |
| Mock tool registry | In-memory deterministic synthetic handlers only; proposals are validated but never dispatched from chat |
| `PolicyBroker` | Continues to deny every real OS action, independent of model output |

The llama.cpp server exposes an upstream minimal `/health` endpoint without API-key authentication. It is loopback-only and contains no paths or secrets. Chat and tokenization routes require a random in-memory API key passed via child environment, never command-line arguments. Loopback is not treated as authentication: backend routes separately require a bearer token. The local API token is generated at developer-server startup and displayed once in the interactive terminal, not logged or stored in the repository.

## Trust hierarchy and untrusted content

- The user is the sole authorizing principal for future consequential actions; Phase 1 does not implement approvals or actions.
- Trusted system guidance is assembled separately from user content. Only server-created user/assistant history is accepted. External evidence, if provided internally for tests, is explicitly labelled `UNTRUSTED_SOURCE`.
- Labels, system prompts, constrained JSON and Pydantic validation are not security boundaries by themselves. Security derives from module separation, authenticated loopback transport, deterministic registry validation and the deny-all real-OS broker.
- No real world-state, memory, browser, file or Windows context is available. The implementation says so rather than inventing observations.
- A local logged-in user with Windows-level access can inspect or modify same-user processes/files; AETHER does not claim to defeat a compromised local account.

## Phase 1 network and process policy

- The FastAPI developer launcher binds to `127.0.0.1`; middleware rejects non-loopback peers. Non-allowlisted `Origin` values are rejected as a request boundary. No CORS middleware or CORS response headers are present; browser-based cross-origin clients are not supported.
- The gateway accepts only numeric loopback HTTP URLs and disables ambient proxy configuration. No cloud model/provider classes or fallback exist.
- The model server binds only to `127.0.0.1` on a configurable port distinct from backend port 9931. Its protected routes use an ephemeral API key. The model server health route is public but minimal and loopback-restricted.
- Supervisor passes no user/model-generated CLI flags, does not invoke a shell, removes inherited proxy/model-hub credentials and `LLAMA_ARG_*` overrides, and sets model-hub offline mode. Built-in tools, agent and MCP proxy options are explicitly disabled.
- A model can suggest `request_tool` or `offer_rsi`; these are typed proposals only. Unknown tool IDs, invalid mock arguments and malformed structures are rejected. No output runs a command or changes policy.
- The offline unit tests constrain code paths and mock transports; they do not prove Windows firewall-level egress policy.

## Existing broader-phase risks

## Phase 2A security foundation (not executable)

The current feature branch adds `ResourceRegistry`, typed capability contracts, a configured deterministic policy path and exact approval grant contracts; details, limitations and target-Windows validation guidance are in `docs/engineering/PHASE2A_RESOURCE_POLICY.md`. This code is not yet reviewed or merged. The no-argument broker still denies all, built-in filesystem capabilities have no executor, T2 is denied because no trusted approval issuer exists, and T3 is always denied. A client-supplied approval ID or the contract's `trusted-electron` label is never authorization. No filesystem API/action or mutation surface is exposed by Phase 2A.

The resource resolver rejects unsupported path syntax (including Win32 reserved device names), registered-root escape, protected names, reparse points and volume/device identity changes. On Windows-semantics paths, a case-folded ID collision between distinct physical entries denies before replacing the existing registry mapping. Its stat-derived version token is only a freshness indicator, not a content hash or a protection against post-check races. Exact approval scope uses immutable tuple collections; `ExactApprovalGrant` is the intended authoritative Phase 2B persisted contract, while the legacy Phase 0 `ApprovalGrant` is not authorization. These broker-side checks are not an OS sandbox. No target Windows execution has been performed here, so Windows path/reparse/volume safety remains unverified. PR 2B must operationalize trusted persistent Electron approvals; PR 2C may add only verified read-only adapters; PR 2D may add only exact approved mutations and recovery after 2B/Windows security tests pass. RSI disclosure, script-worker isolation and unrelated higher-phase capabilities remain outside this milestone.

## Phase 2B-2 Stage 2 — review evidence only, never authority

Stage 2 adds an exact-preview evidence path and a trusted-review presentation. It does not add authorization.

- The backend canonical preview (`ExactPreview`) is immutable, bound to the current persisted plan revision/hash and to a lowercase SHA-256 digest of its canonical JSON. Full diff bodies never enter the digest payload, audit events, or approval records — only their SHA-256 digest does. Diff text remains user-visible evidence on the review surface, not an audit payload.
- Every Stage 2 outcome is a `NON_AUTHORIZING_AUDIT_RECORD`: Approve records audit evidence only and leaves the task `AWAITING_APPROVAL`; it grants nothing and can be replayed idempotently. REVISE returns the task to `PLANNING` and requires a fresh plan revision plus fresh consent before any later preview can be presented. REJECT terminates as `DENIED`; CANCELLED terminates as `CANCELLED`. Stale, mismatched, forged or unavailable requests never create an approval and are audited as non-authorizing STALE/UNAVAILABLE outcomes.
- Revocation (`APPROVAL_PREVIEW_REVOKED`) is an idempotent, non-authorizing invalidation event that forces fresh plan and consent for the same preview; `present()` and the persistence layer fail closed while a fresh-consent blocker exists after the latest saved plan.
- Desktop trust posture is unchanged: sandbox, context isolation, CSP, `file://`-only navigation, per-launch HMAC session, authenticated child transport, fixed narrow IPC with sender/frame/focus validation. Stage 2 adds exactly two channels (`desktop:review-preview`, `desktop:record-review-outcome`) whose arguments are re-parsed in main before reaching an interface-bound provider. The shipped provider is fail-closed: the review surface reports unavailable and no control can record anything. No `ExactApprovalGrant` issuance, storage or consumption, no T2/T3 path, no filesystem adapter, no user-file mutation, and no generic privileged renderer IPC are introduced.
- The Stage 1 authenticated child protocol still carries only a synthetic ping; no backend review transport is wired to the desktop provider. Displaying or recording a real preview requires a future, separately reviewed protocol change.
- Stage 2 is Linux-verified only for the code paths exercised; no Windows execution or security acceptance is claimed for it. Review-surface wording keeps review evidence, authorization and execution distinct; a user clicking Approve performs no action and issues no capability.

## Phase 2B-2 Stage 3 — authenticated exact-preview delivery and non-authorizing decision transport

Stage 3 transports the Stage 2 review evidence over the Stage 1 authenticated channel. It does not add authorization. The independent review of PR #12 produced corrections S3-1 (audit-only lost-acknowledgement reconciliation via the added `review.get_outcome` operation, justified above), S3-2 (narrative-source I/O failures converted into bounded unavailable responses) and S3-3 (hardened `-P -I -B -u` launch). No correction changes the boundary: nothing here issues, stores or consumes a grant.

- The only backend operation kinds are `review.get_preview`, `review.record_outcome` and `review.get_outcome` (`python -P -I -B -u -m aether.channel.service`; the hardened launch implies `-E`/`-s` via `-I` and safe-path via `-P`, so the child imports only from the interpreter's own site-packages). No generic privileged operation exists; an unknown kind terminates the session. All request payload validation lives in the bridge's defensive entry points: malformed/extra-keyed/oversized requests produce bounded typed failures and are never raised as exceptions into the request path. Narrative-source I/O failures (deleted, unreadable, directory-replaced or oversized seed file) convert into the same bounded `review_unavailable` contract and never raise into the request path.
- `review.get_outcome` is an audit-only reconciliation operation added for lost acknowledgements. It is strictly read-only: no audit event, no state transition, no preview presentation, no narrative requirement. It verifies the exact immutable request identity (task, plan revision/hash, preview identity, request id, requested outcome) against the persisted approval record or Stage 2 audit event and returns the persisted acknowledgement (`idempotentReplay: true`); otherwise it answers `not_recorded` or `review_conflict`. It creates no new stale decision, infers no authorization, and reports persistence only on authoritative persisted evidence. Its justification: without it, an exact idempotent retry after a lost acknowledgement could not confirm a previously persisted decision (especially after a terminal transition such as DENIED/CANCELLED, where no preview is presentable), forcing either a false failure receipt for a persisted decision or a fresh, user-visible re-decision.
- `review.get_preview` returns either a typed `ready` preview bound to one reviewable persisted PREVIEW_READY/AWAITING_APPROVAL task, or a typed non-success (`review_unavailable`, `invalid_task`, `preview_too_large`). The preview is the same canonical artifact digest-bound in Stage 2; the full diff never enters the digest payload, audit events, or approval records.
- `review.record_outcome` records exactly one Stage 2 bounded outcome (APPROVE/REJECT/REVISE/CANCELLED) through `PreviewReviewService` and returns either the non-authorizing acknowledgement (`NON_AUTHORIZING_AUDIT_RECORD`, `granted: false`, `executionAvailable: false`, `auditPersisted: true`, carrying `requestedOutcome` and `idempotentReplay`) or a bounded typed failure (`invalid_review_request`, `review_unavailable`, `review_conflict`). Failure never produces an acknowledgement; nothing is persisted on the failure paths.
- Trusted main-process provider (`electron/channel-review-provider.ts`) verification order: (1) backend state must be `ready`; (2) wire payloads re-parse as the exact bounded contract; (3) `verifyExactPreviewDigest` plus `previewIdForDigest`/`reviewRequestIdForDigest` must match the backend-supplied identity fields; (4) the delivered `taskId` must equal the trusted main-process-configured task (never renderer-controlled; unset in packaged builds — fail closed); (5) recording re-fetches and re-verifies the current persisted preview and requires the submitted request to match it field-for-field, refusing drift before any byte is sent; (6) the acknowledgement must parse, carry the submitted `requestedOutcome` and non-granting semantics — otherwise no success is shown. Every failure mode is `unavailable` (presentation) or an error without receipt (recording).
- Development-only synthetic scenario (`AETHER_REVIEW_DEV_SEED=synthetic-review`, fixed synthetic task id, synthetic canary) exists so end-to-end evidence can be produced with real persistence and real digests without touching user data; it writes only development-database audit rows and is never activated by packaged builds. `AETHER_REVIEW_DB`/`AETHER_REVIEW_NARRATIVE` are absolute-path-only development seams; the renderer can neither see nor influence them. A narrative-source failure is never silently masked by falling back to another source; without configuration the review surface reports unavailable by design. No production narrative source exists yet (the future Phase 2 planner is that source).
- Desktop trust posture is unchanged: four fixed preload calls, sender/frame/file-URL/focus validation in main, no renderer access to `shared/review-integrity.ts` or the provider, per-launch HMAC session, bounded frames, no new ports or hosts. `review.error` frames reject with a bounded machine-readable reason (`invalid_review_request`, `review_unavailable`, `review_conflict`, `not_recorded`); unexpected kinds/pending mismatches are protocol violations and tear down the session. Oversized previews fail closed with `preview_too_large` rather than an undeliverable frame. In the provider, a drifted submission is never reconciled (drift refusal stands); reconciliation runs only when the preview is not presentable, the record acknowledgement was lost or unparsable, and it returns only persisted audit evidence — never a fresh decision.
- Launch posture: the child is spawned with `-P -I -B -u -m aether.channel.service`. `-I` implies `-E` (ignores `PYTHON*` environment variables including `PYTHONPATH`, `PYTHONHOME`, `PYTHONUSERBASE`) and `-s` (suppresses user site-packages); `-P` (Python >= 3.11, safe_path) removes the cwd/script directory from `sys.path`. Imports therefore resolve only through the selected interpreter's own installation metadata. `-I` does not prove that every module physically resides in `site-packages`: an editable development install legitimately imports the AETHER source checkout through an installed `.pth`/editable finder. Development expects a trusted, selected interpreter with a controlled editable or installed AETHER package; packaged releases (future) must use a non-editable, verified package installation with independent import-provenance and dependency/integrity verification as required by the Master Specification. No uncontrolled `PYTHONPATH`/user-site/cwd injection exists at run time. The child environment is a fixed minimal allowlist (plus absolute-path development review seams) with no `PYTHON*` entries. The parent-side interpreter selection remains environment-controlled in development (`AETHER_DEV_PYTHON`) and pinned in expectation (`AETHER_DEV_PYTHON_VERSION`, packaged default 3.12.10).
- Replay semantics are audit-only and idempotent: an exact replay of a persisted request returns the recorded outcome as `idempotentReplay: true` and never a new grant; a changed outcome or drifted preview fails closed (`review_conflict` / refused at verification).
- No production schema migration is included or authorized; `0001_phase2b_core.sql` fingerprint unchanged (the reconciliation lookup reuses the Stage 2 read paths and adds no storage). No `ExactApprovalGrant` issuance/storage/consumption, no T2/T3 path, no filesystem adapter, no user-file mutation, no auto-merge, no Phase 3 work. Independent review of this stage is pending; merging is a separate decision.
- Stage 3 is Linux-verified only; no Windows execution or security acceptance is claimed. Requirements-to-test mapping lives in the Stage 3 desktop README section and the PR description.
- **Digest verification ownership:** the renderer is never the verification or approval authority. The trusted main-process provider on the authenticated channel (future milestone) must recompute and verify the canonical digest, preview ID and review request ID against backend-supplied values before returning a preview to the renderer and before recording any outcome. Node-side verification helpers (`shared/review-integrity.ts`) are pinned to the backend by a generated golden fixture and are never imported by renderer code. Until a trusted provider exists, the default provider is fail-closed and no preview can be shown or recorded.
- Stage 2 outcomes distinguish review evidence from authorization: the full-diff acknowledgement is required for APPROVE only; REJECT/REVISE/CANCELLED never imply inspection or acceptance. Audit events persist the requested outcome (`requested_outcome`) so replay with a changed outcome or changed preview data fails closed, including across store close/reopen.

## Phase 2B Stage 4 — exact approval-grant foundation (authorizes nothing)

Stage 4 implements the durable machinery an exact grant will need and keeps authorization
unavailable. Merge state: Phase 2B-1 (PR #7–#10), Stage 2 (PR #11) and Stage 3 (PR #12) are
merged; Stage 4 is a new branch from merged `main`.

- **Authorization ceiling.** The strongest T2 outcome the broker can now produce is
  `allowed=False, reason_code="GRANT_VALIDATED_EXECUTOR_NOT_ENABLED"`, meaning the persisted
  grant matched the proposed action exactly and nothing was authorized, consumed or executed.
  There is no execution adapter, no mutation, no shell and no renderer IPC route in this stage.
- **Production issuance is disabled by an injected trust seam, not by class identity.**
  `AuthorizationAttestation` is validated *data* binding the authorization identity, trusted
  authority id, exact task, plan revision/hash, preview id/digest, approved-scope digest and a
  ≤60-minute window. Trust is decided by an injected `AttestationVerifier`; production ships
  only `NullAttestationVerifier`, which rejects everything. No proof subclass ships, no
  `isinstance` check grants trust, and nothing test-only is exported (the simulation lives in
  the test suite). A renderer `APPROVE`, a client claim of `trusted-electron`, a persisted
  `NON_AUTHORIZING_AUDIT_RECORD`, a model proposal, a synthetic dev preview and any
  `AETHER_REVIEW_*` development seam can never produce a grant. Source-scan tests assert no
  module outside `aether/core/grants` constructs an issuer or an attestation.
- **The trusted authorizing interaction does not exist yet, and neither does a production
  preview source.** The Master-required path —
  explicit user gesture authenticated at the Electron-main/backend boundary, plus a production
  planner/narrative source — is future work. Until it exists, issuance stays disabled and the
  Stage 3 approve button is untouched (not upgraded into a second, ambiguous approval).
- **Production issuance is denied by configuration, not by credential (S4-9).**
  `IssuancePermit` is *not* authentication: it is an ordinary Python object, and no field
  check on it can establish that a verifier or preview source ever ran.
  `GrantLedger.open(store)` — the production configuration — therefore refuses **all** new
  grant issuance with `GRANT_ISSUANCE_DISABLED`, decided from the ledger's own configuration
  *before* any permit is inspected or spent. No caller-supplied permit changes this, including
  a correctly labelled, correctly bound one or one minted by `authorize_issuance()` itself;
  zero grant/state/event/consumption rows are written. Reads, status, revocation and
  consumption of existing grants are unaffected. The single central decision
  (`aether.core.grants.authorization.authorize_issuance`) plus the attestation and
  authoritative-preview contracts are preserved for future integration and exercised on the
  test-scoped path. Enabling production issuance requires implementing and separately
  reviewing the authenticated authorizing boundary and changing this gate in code — it is not
  a runtime flag, constructor argument, environment variable or permit kind.
  Test-only persistence requires three independent conditions (test-scoped ledger instance,
  allow-listed requesting module, `test_simulation` permit), none reachable from a production
  configuration, and neither the factory nor `open_tests_scoped` is exported from
  `aether.core.grants`. No Python object, subclass check, private name or module constant is
  claimed to be an unforgeable capability: arbitrary in-process code can reach module
  internals, and the guarantee is the structural one above — production has no verifier and
  no preview source, so the decision cannot succeed. `GrantLedger.open` also takes the
  store's lock for construction and its initial integrity/schema reads.
- **Authorization is established before storage, and storage cannot authorize (S4-6).**
  `GrantLedger.issue()` no longer exists. The single write primitive is private
  (`GrantLedger._persist_verified_grant`) and requires a single-use `IssuancePermit` that
  only `GrantIssuer.issue()` mints, after both trust decisions succeed. A permit is bound to
  one scope digest and one issuer identity and is consumed on first use; passing `None`, an
  ordinary object, a namespace or any other stand-in raises `AUTHORIZATION_EVIDENCE_REQUIRED`
  before the database is touched. Python class identity and inheritance remain irrelevant:
  there is no capability class, no subclass check, and the permit is valued by its data plus
  its one-shot state, not by its type. Test-only simulation stays in `backend/tests/`.
- **Preview identity is verified against authoritative evidence (S4-6).** The
  `preview_id`/`preview_digest` inside an attestation is a *claim*. `GrantIssuer` resolves the
  authoritative preview for that exact task/plan revision/hash through an injected
  `PreviewAuthority` and requires them to match (`PREVIEW_IDENTITY_MISMATCH`,
  `PREVIEW_SOURCE_MISMATCH`, `PREVIEW_SOURCE_UNAVAILABLE`). No production preview source
  exists in this phase, so the shipped default is `NullPreviewAuthority`, which always raises:
  the verification is explicitly *unavailable* and production issuance stays disabled. A
  preview value carried in the attestation alone never authorizes anything. No authorizing
  IPC or trusted renderer→backend grant channel was added.
- **Fresh consent is checked inside the writing transaction (S4-7).** Both the grant insert
  and the use decrement call `GrantLedger._check_fresh_consent`, which reuses the store's
  existing Stage 2 predicate (`SQLiteTaskStore.is_stage2_preview_blocked`, i.e. the
  `APPROVAL_PREVIEW_REVOKED` / `requires_fresh_plan_and_consent` audit semantics) on the
  transaction's own connection. A revocation that lands after the pre-check, or after
  issuance but before use, denies with `CONSENT_INVALIDATED` and leaves no grant row, no
  consumption row and no decrement — even when task state and plan identity are unchanged.
  A standalone ledger (no owning store) cannot verify consent and fails closed with
  `CONSENT_AUTHORITY_UNAVAILABLE`.
- **No success without current-plan authority (S4-8).** `GrantAuthority` fails closed with
  `GRANT_CURRENT_PLAN_AUTHORITY_REQUIRED` when it has no store, so scope verification can
  never report success without checking the authoritative current task/plan; historical
  grants deny after supersession regardless. Grant reads and current task/plan/consent reads
  happen inside one consistent snapshot under the store's lock, and `GrantLedger.open(store)`
  adopts that same lock (`ledger._lock is store._lock`), so an unsynchronized read cannot
  observe uncommitted task or grant state. The one-owner/one-connection design is unchanged:
  still exactly one connection and one serialization mechanism.
- **Issuance prerequisites (all enforced).** A verified attestation and an authoritative
  preview match; the *current persisted* plan loaded
  through the store's integrity-verifying path (never a caller-supplied plan); exact
  step/capability/tier/argument-hash/effect-hash/resource-version/recovery-class binding;
  lifetime ≤ 60 minutes; 1–8 uses; no T3; and an idempotent issuance identity whose replay
  with a different scope is a conflict rather than a second grant.
- **Scope is immutable; state is separate.** Approved scope (digest, JSON, plan revision/hash,
  tier ceiling, approval origin, issuance identity, issued/expiry times) lives in
  `exact_approval_grants`, protected by a no-update trigger. Uses and revocation live in
  `exact_approval_grant_state`, whose guarded-update trigger permits only −1 use/+1 consumption
  or a one-way revocation. Spending a use can never rewrite the hashed scope. Lifecycle events
  and consumption rows are append-only.
- **Verification, not assumption.** `GrantLedger` refuses to open unless `user_version = 2`,
  the exact 30-object schema fingerprint matches the pinned value, the version-2 migration-ledger
  row matches the proposed file's SHA-256, and `quick_check`/`foreign_key_check` pass. Persisted
  scope JSON is re-validated through Pydantic, its digest recomputed, and use accounting must
  agree across the state row, the consumption table and `CONSUMED` events. The ledger never
  applies or registers a migration; version-1 databases fail closed with
  `GrantUnavailableError`.
- **Prepared migration requires separate approval to activate.**
  `backend/aether/core/persistence/migrations/0002_phase2b_stage4_grants.sql`
  (SHA-256 `d2a02f54…`; the earlier `a91b431c…` proposal is superseded and unapproved) is
  registered in the store's `_EXPECTED_MIGRATIONS` / `_EXPECTED_SCHEMA_SHA256` and its bytes
  and fingerprint are verified on every open, but it is **not applied and not activated**:
  `ACTIVE_SCHEMA_VERSION = 1` and version 2 is in `PENDING_MIGRATION_VERSIONS`. A build whose
  active version is 1 creates version-1 databases and refuses version-2 databases as newer
  than the application. Activation is a separate, explicitly approved change; the evidence
  and residual risks are in `docs/engineering/PHASE2B_STAGE4_MIGRATION.md`.
- **One owner, one connection.** `GrantLedger.open(store)` *shares* the store's already-held
  owner lock and its single connection; it never opens a second connection or a second lock.
  Grant writes join the store's `BEGIN IMMEDIATE` transaction, which re-verifies the database
  location before and after each commit, so grant and task writes cannot interleave and crash
  recovery stays all-or-nothing. `GrantLedger.read_only()` is a `mode=ro` verification handle
  that is not an authorization path; the path-only `GrantLedger(...)` constructor exists for
  tests/diagnostics and refuses to open while a store owns the database.
- **Audit metadata is bounded.** Grant events store only allow-listed keys whose values are
  booleans, small integers, lowercase hex digests/UUIDs, bounded codes or ISO timestamps.
  Revocation and consumer identity are bounded machine-readable codes (`REVOCATION_CODES`,
  `CONSUMED_BY_CODES`), never free text, so no secret-bearing string can reach grant
  metadata.
- **Trust limitations.** SQLite is not a hardware root of trust: a same-user attacker with write
  access to the file can tamper with it, though schema/digest/accounting/migration tampering is
  detected and fails closed. Expiry comparisons trust the caller-supplied clock; there is no
  attested time source. Consumption is not yet bound to a real action, so "one use = one action"
  is proven transactionally, not end-to-end.
- Stage 4 is Linux-verified only (401 passed / 1 skipped backend, desktop `npm run check`,
  golden fixture check). No Windows filesystem, ACL, reparse, process or resource-security
  behavior is inferred from those results; the Windows acceptance items remain open. T3 remains
  unavailable until a dedicated authorization design and its prerequisites are separately approved.
  Details and the requirements→code→test matrix: `docs/engineering/PHASE2B_STAGE4_GRANTS.md`.

# Phase 4 coding companion additions

The existing Electron main/preload, backend child channel, resource registry, policy broker, persisted plan/preview, grant ledger, mutation executor and receipts remain the authority for existing workflows. The renderer and VS Code extension are presentation/evidence peers, not authorities.

## VS Code transport

The companion uses a fixed localhost WebSocket endpoint. The listener is started lazily only after an explicitly invoked trusted desktop operation; IPv4 loopback binding is mandatory, not a LAN bind. A five-minute one-time pairing code bootstraps an independent, memory-only session HMAC key. Every RPC is authenticated, correlated, sequence checked, nonce checked, timestamp bounded, size bounded and schema/method allowlisted. A new backend process starts without sessions; disconnect, expiry and workspace-root changes invalidate a session. The trusted desktop's gesture key and any grant authority are never delivered to the extension.

This is application authentication, not Windows process isolation. A malicious process, extension or injected code running as the same Windows user may read the extension process or clipboard, capture a code/key, impersonate the extension or race local endpoints. Same-identity attacks require OS isolation and are not solved by localhost, HMAC or an obscure port.

## Current scope and default state

- The only implemented extension-originated business request is explicitly user-invoked, privacy-gated workspace context evidence against registered roots.
- Protected file filtering, resource identity and source/disk hash checks fail closed; Git inspection is a backend fixed-argument capability requiring its own per-root scope and executable hash verification.
- Backend local model proposal generation can build and persist a review-only exact plan in an isolated service. It is not yet wired into the end-user extension/desktop route.
- No coding mutation executor is added to the ordinary broker. The pre-existing `fs.apply_approved_edit` capability remains subject to its existing default-off executor/gesture/grant conditions.
- The extension refuses `coding.editor.apply` and `coding.test.run`; the backend runner returns `UNAVAILABLE` without starting a process. No project-code execution is classified as passing.
- Native VS Code diff is never authorization. Dirty-buffer changes, save races, asynchronous WorkspaceEdit compare-and-swap semantics and cross-file transaction atomicity are unsupported.

The new typed coding capability definitions do not activate Phase 3 native launch, UIA, global hooks, or generic app effects. ADR-014 and ADR-015 remain proposed.
