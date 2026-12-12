## 2026-12-12 — Phase 5 P5-N27 immutable typed submission sequence (desktop-only correction)

**One minimal successor commit on `arena/433f20ee-a-e-t-h-e-r` atop P5-N26 `6a2449546179e8a72a2b829605c6cbf30b58469e` (required tree `b267015c47c0f47d36561c1b13cd6f79462a82e8`, verified exact before work began); PR #40 stays OPEN/unmerged; no Phase 6, no MASTER_SPEC modification.**  Desktop-ONLY correction of one confirmed defect: `ConversationOperationOwner.submit()` awaited `runSubmit()` and then attached the response metadata from the shared mutable `lastSubmitSequence`, so a superseded submission whose response resolved after a newer typed submission inherited the NEWER submission's admission sequence and its superseded marker overwrote the newer answer.  The shared mutable field is **deleted**; each submission's immutable local admission sequence is threaded through its OWN outcome and every async boundary (`ConversationSubmitBody` submitted variant carries `admissionSequence: generation` at all 8 submitted return sites; the wrapper builds `meta` from `outcome.admissionSequence`).  Superseded markers can never overwrite currently owned content: the marker carries the older sequence and the existing fallback/staleness gates reject it.  All P5-N26 presentation-authority corrections preserved unchanged; stale-event rejection not weakened.  The entire backend subtree remains **byte-identical** (`d641a3d876266372994a5e28f12a948857ddc2f5` before and after; zero backend files touched; phase5 backend spot checks 40 passed).  Reproducers-first: the new regressions were executed against the UNCORRECTED P5-N26 candidate first and failed exactly as diagnosed ("BEFORE late A: unavailable" - A's late superseded marker overwrote B's displayed answer; A's outcome carried B's sequence), then passed after the correction.  Totals first (Linux, this commit): the mandated three-operation interleaving through the ACTUAL Summon form/consumer/IPC closures (typed A deferred -> mic recognition supersedes and completes -> typed B completes and displays -> A's late marker must not overwrite B), the secondary-fallback case (a superseded response never overwrites a newer admitted answer), and the identity-preservation case **3 = 3 passed**; combined desktop regressions **98 = 98 passed** (focused group 89 + P5-N26 6 + P5-N27 3, no skips/failures); desktop full suite **481 = 476 passed / 1 failed / 4 skipped** (the single failure is the unchanged native-gated `package-update-regression.test.ts`, fail-closed without `AETHER_DEV_PYTHON`; no flake observed); VS Code extension **15 = 15 passed**; `tsc --noEmit` renderer + electron clean; renderer vite build and electron `tsc` emit + `write-electron-package.js` passed.  Desktop execution remains `tsx --test --test-force-exit --test-concurrency=1` - **FORCED EXIT, not clean-shutdown evidence** (pre-existing runner event-loop drain outstanding).  No Windows hardware acceptance is claimed from this Linux execution.

## 2026-12-12 — Phase 5 P5-N26 presentation authority propagation

**One reviewed successor commit on `arena/433f20ee-a-e-t-h-e-r` atop required parent `a90cee11266609c9e642651b774d63f91d446261` (P5-N25, parent tree `9996dc33bdfff209ce066993b3844910caaa9971`, verified exact before work began); PR #40 stays OPEN/unmerged; no Phase 6, no MASTER_SPEC modification; authority `docs/architecture/MASTER_SPEC.md`.**  Desktop-ONLY correction: one consistent authoritative presentation identity (operation identity, provenance, admission privacy generation, admission ordering) across live conversation broadcasts, typed submission IPC responses, revalidated recognition snapshots, privacy invalidation and successful authority replacement.  The entire backend subtree remains **byte-identical to P5-N25** (`d641a3d876266372994a5e28f12a948857ddc2f5` before and after; zero backend files touched; the 7 P5-N25 manual-PTT endpointing regressions re-run green as preservation evidence).  Reproducers-first: the three independent review reproducers plus the mandated delayed-typed case were executed against the UNCORRECTED P5-N25 candidate first and failed exactly as reviewed (recorded below), then passed after the corrections.  Totals first (Linux, this commit): desktop **478 = 473 passed / 1 failed / 4 skipped** (the single failure is the unchanged native-gated `package-update-regression.test.ts`, fail-closed without `AETHER_DEV_PYTHON`; no flake observed); focused regression group (p5n16, p5n20, p5n21, p5n22, p5n23, both p5n24 files, both p5n25 desktop files, ambient-presentation) **89 = 89 passed** (the preserved P5-N25 focused group, all green); VS Code extension **15 = 15 passed**; `tsc --noEmit -p tsconfig.renderer.json` and `-p tsconfig.electron.json` clean; production renderer build and `tsc -p tsconfig.electron.json` emit + `write-electron-package.js` passed.  Desktop execution is `tsx --test --test-force-exit --test-concurrency=1 tests/*.test.ts` - **FORCED EXIT, not clean-shutdown evidence** (pre-existing runner event-loop drain remains outstanding).  No Windows hardware acceptance is claimed from this Linux/synthetic execution.

**Before-evidence (against the UNCORRECTED P5-N25 candidate; `tests/p5n26-presentation-authority.test.ts` = 4/6 FAILED).**  R1 (recovered typed answer loses provenance): after a full typed conversation completed BEFORE Summon opened, the recovered answer painted through the actual snapshot IPC and consumer with NO provenance (`acceptRecoveredSnapshotResponse()` returned only the nested view and dropped the envelope identity) and `desktop:voice-mic-revoke` ERASED the recovered typed answer.  R2 (typed form response overwrites provenance): the live broadcasts painted the typed answer with provenance `typed`, then the actual Summon form's submission IPC response applied with no metadata and reset the reply provenance to null - revocation erased the typed answer (the normal production delivery order: broadcasts sent during the submission reach the surface before the invoke reply).  R3 (fresh explicit authorization leaves superseded microphone presentation): `desktop:voice-mic-enable` with successful backend settlement advanced the authority generation but broadcast nothing, so the prior microphone answer remained visible.  The mandated delayed-typed case: a delayed deterministic typed response (its terminal broadcast and form response both carrying no ordering metadata) painted over a newer admitted spoken operation.  The two pinning cases (recovered microphone content clears on revoke and old microphone events never restore it; a REFUSED fresh authorization never manufactures success or clears content) passed before and after.

**Task list and root-cause corrections.**  Uniform identity (`electron/conversation-operation.ts`, `electron/voice-desktop.ts`, `electron/voice-summon.ts`, `src/ambient-presentation.ts`): every state emission now carries the operation's monotonic admission sequence (not only its admission emission) alongside provenance and admission privacy generation; `snapshotWithAuthority()` and the recognition-snapshot IPC envelope carry the same identity including admission ordering; `acceptRecoveredSnapshotResponse()` returns the adopted view WITH the revalidated envelope identity (never the nested view alone); the typed submission IPC response (`summonReply`) carries the submission's OWN admission sequence (`lastSubmitSequence`, captured at that submission's admission - never a newer operation's ordering metadata that emitted while it ran), and even a superseded marker carries it so the consumer can reject it as stale without publishing it.  Consumer (`src/ambient.ts`): a non-admission response whose admission sequence is OLDER than the currently owned operation is a stale asynchronous response or superseded content and never paints (typed responses included; the non-presentable fallback is gated by the same ordering rule); known authoritative provenance is NEVER erased or overwritten merely because a secondary response omits metadata; the surface tracks the admission ordering of recovered content too; an explicitly SUCCESSFUL fresh authority generation (`voice-privacy` `reauthorized`, broadcast only from the `remote.status === 'ready'` branch of the real `desktop:voice-mic-enable` handler) reconciles the presentation exactly as an invalidation - applicable prior MICROPHONE-derived presentation is invalidated, typed content is preserved, and a refused or unavailable authorization never manufactures success or a cancellation settlement (the P5-N24 settlement contracts are untouched).

**Mandatory regression coverage (all over the ACTUAL Summon form and consumer with the real desktop IPC closures).**  `tests/p5n26-presentation-authority.test.ts` (6): R1 recovered typed content survives revocation; R2 the typed form response arriving after its live broadcasts retains correct provenance across revocation (the harness models the production delivery order at the IPC-response boundary); R3 fresh successful authorization invalidates prior microphone presentation; a delayed typed response cannot overwrite a newer admitted operation; recovered microphone content clears on revoke and old microphone events never restore it; a fresh refused authorization never manufactures success or clears content.  Existing typed and consecutive spoken-request behaviour remains intact - the preserved 89-test focused group (including both p5n25 desktop files) is fully green.

**File changes (5 modified + 1 new).**  Desktop production: `electron/conversation-operation.ts` (uniform emission sequence, submission identity meta, snapshot admission ordering), `electron/voice-desktop.ts` (snapshot identity, successful-reauthorization broadcast), `electron/voice-summon.ts` (identity-bearing submission responses), `src/ambient-presentation.ts` (recovery helper returns the authoritative identity), `src/ambient.ts` (ordering rejection, provenance preservation, reauthorization reconciliation).  Tests: new `apps/desktop/tests/p5n26-presentation-authority.test.ts` (6).  NO backend changes - the backend subtree is byte-identical to P5-N25; both TypeScript gate projects compile clean; no `any`, no ts-ignore, no strictness weakening; no new dependencies; dependency pins unchanged; no durable transcript or raw-audio retention introduced.

**Deployment note.**  The approved controlled package transaction remains the P5-N24 transaction `p5b-2026-12-12-444dc51` (inventory SHA-256 `52fd6a2d4d05ee9812d3029e78eeb2114678f3cef03721c964d3ca90abda7621`, proposal SHA-256 `789378bde07533c7f4727df12854016956c6afed4446f1d1ab945442067f3c99`) and is preserved as-is.  P5-N26 is desktop-only, but the cumulative P5-N25 backend changes still require a fresh controlled `Stage -> Apply -> Verify -> Approve` package transaction after independent review before native activation - never direct installed-package edits and never a full reprovisioning.  Awaiting independent approval before further native deployment.

**Outstanding reliability items (retained, unchanged):** long-response speech collection-boundary issue; settlement-waiter ownership concern; desktop test-runner event-loop drain (forced-exit only); native-gated `package-update-regression.test.ts`.

## 2026-12-12 — Phase 5 P5-N25 native voice reliability: invalidation of rendered mic content, consecutive spoken answers, manual PTT endpointing

**One reviewed successor commit on `arena/433f20ee-a-e-t-h-e-r` atop required parent `444dc51f10ad98c620e8fa35b523d757ce84b326` (P5-N24, parent tree `7c2494b932f28fbdab835c8bedb6de64114c7804`, verified exact before work began); PR #40 stays OPEN/unmerged; no Phase 6, no MASTER_SPEC modification; authority `docs/architecture/MASTER_SPEC.md` (blob `1c09555b368a7291172d046c5796e4f48d3ab642`, unchanged).**  Scope exactly three defects - two desktop presentation corrections and ONE behavioural backend correction (the controlled manual PTT endpointing contract); no other backend change.  Reproducers-first: every mandatory regression was executed against the UNCORRECTED P5-N24 candidate first and failed at the exact reviewed defects (recorded below), then passed after the corrections.  Totals first (Linux, this commit): desktop **472 = 467 passed / 1 failed / 4 skipped** (the single failure is the unchanged native-gated `package-update-regression.test.ts`, fail-closed without `AETHER_DEV_PYTHON`; no flake observed); focused privacy + settlement group (p5n16, p5n20, p5n21, p5n22, p5n23, both p5n24, both p5n25 desktop files, ambient-presentation unit file) **89 = 89 passed** (the preserved 66-test privacy group all green); backend **2476 = 2466 passed / 0 failed / 10 skipped** (2469 preserved + 7 new; the 10/11 skip variance is one environment-dependent skip as at P5-N24); VS Code extension **15 = 15 passed**; Ruff clean; `tsc --noEmit -p tsconfig.renderer.json` and `-p tsconfig.electron.json` clean; production renderer build and `tsc -p tsconfig.electron.json` emit + `write-electron-package.js` passed.  Desktop execution is `tsx --test --test-force-exit --test-concurrency=1 tests/*.test.ts` - **FORCED EXIT, not clean-shutdown evidence** (pre-existing runner event-loop drain remains outstanding).  No Windows hardware acceptance is claimed from this Linux/injected-frame execution; the backend regressions run production service and adapter paths with faithful injected frames and devices only.

**Before-evidence (against the UNCORRECTED P5-N24 candidate).**  P0 `p5n25-invalidation-presentation.test.ts` **5/6 FAILED**: a completed microphone answer stayed visible after `desktop:voice-mic-revoke` (cached reply state included - a theme rebuild re-rendered it), disable-while-visible left it, revocation during generation and during speech settlement left it and delayed live events kept it, a delayed old-generation result after revoke+regrant painted, and hide/reopen resurrected it (only the typed-survival case passed).  P1 `p5n25-consecutive-answers.test.ts` **5/5 FAILED** at the replacement assertions (`second spoken answer displayed` / `first answer replaced`): `isStalePresentation` rejected the new operation's events because `ambient.ts` never transferred presentation ownership on `adoptForRecognition`'s `generating` emission (it had no admission semantics), so consecutive spoken answers never replaced the displayed one, stale events painted over, interruption recovery failed and mixed typed/spoken turns wedged.  Backend `test_phase5_p5n25_manual_ptt_endpointing.py` **3/7 FAILED** at exactly the reviewed defect (`a pause must never dispatch during a manual capture`, `Stop before release must never dispatch`, `revocation before release must never dispatch` - `stt.calls == 1` before any release): `_offer_frame()` natural endpointing finalized and dispatched during the held manual capture at the first ordinary pause.  The other 4 backend cases (one-dispatch-per-release pin, empty-speech honesty, timeout-never-authorizes pin, non-PTT wake endpointing unchanged) passed before and must pass after - they pin pre-existing guarantees.

**Task list and root-cause corrections.**  P0 rendered-content invalidation (`src/ambient.ts`, `src/renderer.tsx`): the consumer binds live conversation presentation to the authoritative operation identity, provenance and admission privacy generation carried by every emission; `voice-privacy` `invalidated` now CLEARS the already-rendered microphone-derived content (cached reply/answer state, settlement and capture-line state - not merely the DOM text), advances the microphone privacy floor so microphone-derived presentation admitted under an invalidated generation can never paint (delayed live events, async responses, cancellation settlements and snapshot retrievals included), and leaves TYPED responses and typed interaction fully functional; the dashboard clears its cached capture-line/rebinding state on the same invalidation.  Typed reply content is provenance-tagged and survives mic invalidation exactly as the contract requires.  P1 authoritative admission (`electron/conversation-operation.ts`, `electron/voice-desktop.ts`, `src/ambient-presentation.ts`, `src/ambient.ts`): every state emission now carries `ConversationEmissionMeta` {provenance, privacyGeneration, admission, admissionSequence}; the ADMISSION emission of a newly owned operation (submit's `loading`, `adoptForRecognition`'s `generating`) carries the owner's monotonic admission sequence, and the consumer transfers presentation ownership ONLY for a strictly newer authoritative admission - never for every different operation id - while genuinely stale events from older or invalidated operations are rejected by the existing binding (capture interval, recognition operation and displayed response stay bound consistently).  P1 controlled manual PTT endpointing (`backend/aether/voice/service.py`, `backend/aether/voice/audio/vad.py`): a `controlled` segmenter mode (opened by `ptt_press`) never endpoints naturally - ordinary pauses, even longer than the natural endpoint interval, keep the utterance OPEN so resumed speech joins it; the SECOND intentional shortcut (`ptt_release`) closes the bounded utterance explicitly (`SpeechSegmenter.finish()` under the existing atomic `_finalization_lock`) and authorizes recognition of exactly that utterance once; a duration limit reached while held terminates capture honestly (`UTTERANCE_TOO_LONG`) and a timeout NEVER silently authorizes a partial command; empty speech is rejected honestly (`NO_UTTERANCE`, `UTTERANCE_TOO_SHORT` unchanged); Stop, revocation, disablement, device failure and shutdown before release never dispatch and a late release never resurrects recognition; non-PTT (wake) captures keep their natural endpointing and release-adoption behaviour unchanged.  All duration/memory/resource bounds, stream start, UTC frame timing, worker ownership, close-failure handling and capture cleanup are preserved; no confidence values or thresholds are invented.

**Mandatory regression coverage (all through the actual Summon consumer and actual PTT callback wiring).**  P0 (`tests/p5n25-invalidation-presentation.test.ts`, 6): completed mic answer visible pre-revoke -> absent post-revoke (cached state and theme rebuild included); disable while visible; revoke during generation AND during speech settlement; delayed old result after revoke and regrant never paints; typed answer functional across mic invalidation (typed content survives, typed interaction works); hide/reopen never resurrects.  P1 (`tests/p5n25-consecutive-answers.test.ts`, 5): three consecutive distinct spoken requests over the real shortcut callback -> `voice.ptt.press`/`voice.ptt.release` -> operation adoption, each new answer replacing its predecessor; an older delayed event cannot overwrite the current answer; interruption of the middle operation (Stop) then the next operation presents; mixed typed and mic turns; revocation after the latest spoken answer clears the correct content.  Backend (`backend/tests/test_phase5_p5n25_manual_ptt_endpointing.py`, 7): a pause longer than the endpoint interval never dispatches before release and both speech halves join the released utterance; the closing shortcut authorizes exactly one dispatch per released interval (duplicate release never re-dispatches); empty speech rejected honestly; Stop / revocation / disable before release never dispatch; duration timeout before release never authorizes; non-PTT wake endpointing dispatches unchanged and a late release adopts it exactly once (the preserved lost-adoption guarantee).

**Justified legacy-test rework (each pinned the pre-contract dispatch point; every guarantee preserved).**  `test_phase5_capture_to_conversation.py::test_natural_endpointing_before_explicit_release_adopts_once` and `test_phase5_p5n22_regressions.py::test_endpointing_then_release_settles_exactly_once` re-cast as NON-PTT wake-path regressions (same exactly-once dispatch + lost-adoption + atomic settlement guarantees - the manual-PTT equivalent is the new pause/release contract); `test_late_worker_settlement_never_contaminates_another_operation` dispatches at the release (per-dispatch settlement guarantee unchanged); `test_phase5_final_corrections.py` (Stop-responsive-during-recognition, revocation-cancels-recognition, shutdown-honesty) and `test_phase5_dispatch_settlement.py::test_microphone_disable_propagates_cancellation_to_active_workers` start their recognitions at the release (all downstream guarantees unchanged); `tests/ambient-presentation.test.ts` two exact-shape assertions extended with the new authoritative identity fields (the presentation contract legitimately grew).  All other backend capture/cancellation/teardown regressions pass unchanged, including the full P5-N21/22/23 files and the 66-test desktop privacy group.

**File changes (8 modified + 3 new).**  Desktop production: `electron/conversation-operation.ts` (authoritative emission meta + admission sequence), `electron/voice-desktop.ts` (identity-bearing broadcasts), `src/ambient-presentation.ts` (identity fields), `src/ambient.ts` (privacy floor + invalidation clear + authoritative admission ownership), `src/renderer.tsx` (dashboard cached-state clear).  Backend production (ONE behavioural correction only): `aether/voice/audio/vad.py` (controlled endpointing + explicit `finish()`), `aether/voice/service.py` (controlled capture flag + release-closed utterance).  Tests: new `apps/desktop/tests/p5n25-invalidation-presentation.test.ts` (6), new `apps/desktop/tests/p5n25-consecutive-answers.test.ts` (5), new `backend/tests/test_phase5_p5n25_manual_ptt_endpointing.py` (7) + the justified legacy reworks above.  Both TypeScript gate projects compile clean; no `any`, no ts-ignore, no strictness weakening; no new dependencies; dependency pins unchanged; no durable transcript or raw-audio retention introduced; no keyboard hooks, continuous listening or automatic follow-up.

**Deployment note.**  The approved controlled package transaction `p5b-2026-12-12-444dc51` (inventory SHA-256 `52fd6a2d4d05ee9812d3029e78eeb2114678f3cef03721c964d3ca90abda7621`, proposal SHA-256 `789378bde07533c7f4727df12854016956c6afed4446f1d1ab945442067f3c99`) and its evidence are preserved as-is; this milestone contains backend production changes (the manual-PTT endpointing contract), so any future native deployment of them requires a fresh controlled `Stage -> Apply -> Verify -> Approve` package transaction after independent review - never direct installed-package edits and never a full reprovisioning.  Awaiting independent approval before further native deployment.

**Outstanding reliability items (retained, unchanged):** long-response speech collection-boundary issue; settlement-waiter ownership concern; desktop test-runner event-loop drain (forced-exit only); native-gated `package-update-regression.test.ts`.

## 2026-12-12 — Phase 5 P5-N24 invalidated conversation ownership settlement

**One reviewed successor commit on `arena/433f20ee-a-e-t-h-e-r` atop required parent `cc3f063bc3f47f86b5a8ccd68a44694f0bdd2071` (P5-N23, parent tree `e26d45c2291c7174d071c8258fec2b28109dff7f`, verified exact before work began); PR #40 stays OPEN/unmerged; no Phase 6, no backend production changes, no model replacement, no dependency-pin or provisioning changes; surgical desktop-only correction (authority `docs/architecture/MASTER_SPEC.md`).**  Reproducers-first: the exact pending-response reproducer and every mandatory regression were executed against the UNCORRECTED P5-N23 candidate first and failed as reviewed (recorded below), then passed after the corrections.  Totals first (Linux, this commit): desktop **461 = 456 passed / 1 failed / 4 skipped** (the single failure is the unchanged native-gated `package-update-regression.test.ts`, fail-closed without `AETHER_DEV_PYTHON`; no flake observed in this run); focused privacy + settlement group (p5n16 privacy-lifecycle, p5n20 controlled-ptt, p5n21, p5n22, p5n23, both p5n24 files) **66 = 66 passed**; backend **2469 = 2459 passed / 0 failed / 10 skipped** (backend code UNCHANGED - preservation evidence only; one environment-dependent skip at P5-N23 ran and passed this session, hence 10 not 11); VS Code extension **15 = 15 passed**; Ruff clean (unchanged backend); `tsc --noEmit -p tsconfig.renderer.json` and `-p tsconfig.electron.json` clean; production renderer build passed; `tsc -p tsconfig.electron.json` emit + `write-electron-package.js` passed.  Desktop execution is `tsx --test --test-force-exit --test-concurrency=1 tests/*.test.ts` - **FORCED EXIT, not clean-shutdown evidence** (the pre-existing runner event-loop drain remains outstanding).  No Windows hardware acceptance is claimed from this Linux/synthetic execution.

**Before-evidence (against the UNCORRECTED P5-N23 candidate).**  P0 `p5n24-invalidation-settlement.test.ts` **10/10 FAILED** at the exact reviewed defect: after `grant -> adopt -> defer conversation.result -> revoke -> regrant -> resolve {state: 'pending'}`, the invalidated collector returned `failure: 'superseded'` but `isBusy()` stayed **true** and the subsequent typed submission was refused (`duplicate_submission`) - the authority-invalid branch in `collectLoop()` returned without reconciling or releasing the exact owned active operation (the existing regressions resolved deferred responses with COMPLETED records which reach `finish()` and concealed the leak).  P1 `p5n24-snapshot-recovery.test.ts` **4/5 FAILED** (the positive control passed): `acceptRecoveredSnapshotResponse()` claimed operation-and-generation revalidation but checked only that both responses carried views - a delayed response was adopted across operations and generations; the actual Summon consumer painted a stale recovered view across operations, adopted despite an intervening live event, and adopted when privacy invalidation landed while the second retrieval was in flight.

**Task list and root-cause corrections.**  P0 invalidated collector ownership (`apps/desktop/electron/conversation-operation.ts`): `ActiveOperation` now carries its immutable `OperationAuthority`; the INVALIDATED ownership is reconciled and released EXACTLY - `releaseInvalidatedSlot(exactGeneration)` frees the slot only while it still belongs to the affected microphone operation (a newer operation's ownership is never overwritten; typed operations are never microphone-invalidated) and is called synchronously from `markPrivacyInvalidated` AND `markPrivacyReauthorized` (a new authority generation also kills earlier-generation microphone operations) AND from the `collectLoop()` authority-invalid branch AND the `collect()` wrapper (which also converts any dead-authority return into the internal `superseded` marker - an invalidated collector NEVER resolves with a presentable result: no resurrection, even for a COMPLETED reply arriving after invalidation or while speech was still settling).  No active-operation slot is ever abandoned: typed interaction recovers after revoke, disable, shutdown or regrant; transport rejection after invalidation never resurrects and never disturbs newer ownership.  Cancellation accounting stays honest: the release manufactures NO terminal view, NO broadcast and NO cancellation acknowledgement; `awaitSettlement` now reports `null` (not-observed) when the most recent outcome was an abandoned - never settled - operation, instead of returning an older operation's terminal view as a manufactured settlement (the pinned idle-after-settlement behaviour is unchanged).  P1 snapshot consumer authority (`src/ambient-presentation.ts`, `src/ambient.ts`, `electron/voice-desktop.ts`): the ENFORCED recovery contract is exactly what it claims - a delayed recovered snapshot is adopted only when the FRESH retrieval revalidates the SAME `operationId` AND `privacyGeneration` (missing generation evidence fails closed), and adoption follows the fresh view; the actual Summon consumer (`src/ambient.ts`, driven end to end in tests) additionally guards recovery with the LIVE EVENT EPOCH - any live event delivered while the recovery is in flight owns the surface and the delayed snapshot is dropped entirely (two consecutive retrievals alone are never sufficient); `invalidatePrivacyAuthority` now broadcasts `{kind: 'voice-privacy', event: 'invalidated', ...}` so a privacy invalidation landing while a retrieval is in transit reaches every live surface and aborts the adoption (the exact reviewed race).  The P5-N23 helper test case that pinned adoption across operations is corrected to the enforced contract (cross-operation/cross-generation responses are never adopted; matched responses adopt the fresh view) - the P5-N23 DESIGNED contract ("accept only if both views present + operationId + privacyGeneration match") is what is now enforced.

**Mandatory regression coverage (all through the ACTUAL desktop IPC closures with DEFERRED transport responses).**  P0: pending reply after revoke; pending reply after revoke AND regrant (the exact reviewer reproducer); invalidation during the polling sleep (synchronous release - typed recovers immediately); disable during the polling sleep; transport rejection after invalidation; invalidation while speech is still settling; completed reply after invalidation (no resurrection); newer-operation ownership preservation (typed AND newer microphone); invalidation never manufactures a cancellation acknowledgement; typed operations unaffected by microphone privacy changes; a successful typed conversation follows every applicable case.  P1: the helper contract (adopt on SAME operation + generation only) plus the ACTUAL Summon consumer (the real `src/ambient.ts` module over a minimal DOM, bridged to the real IPC handlers): valid recovery adopts; a delayed response is never adopted across operations; an intervening live event aborts the recovery; privacy invalidation while the second retrieval is in flight never adopts.  Test-runtime additions: `tests/electron-alias.mjs` resolves stylesheet imports to a new inert `tests/css-stub.mjs` so the production ambient module runs unmodified under Node.

**File changes (6 modified + 3 new; nothing else touched).**  Desktop production: `electron/conversation-operation.ts` (P0 ownership settlement), `electron/voice-desktop.ts` (invalidation broadcast), `src/ambient-presentation.ts` (enforced recovery contract), `src/ambient.ts` (live-event epoch recovery guard).  Tests: new `tests/p5n24-invalidation-settlement.test.ts` (10), new `tests/p5n24-snapshot-recovery.test.ts` (5), new `tests/css-stub.mjs`, `tests/electron-alias.mjs` (css resolution), `tests/p5n23-privacy-provenance.test.ts` (one helper case aligned to the enforced contract).  NO backend changes; all Python `py_compile`-clean (unchanged); both TypeScript gate projects compile clean; no `any`, no ts-ignore, no strictness weakening; no new dependencies; dependency pins unchanged.

**Verification commands (independent reproducibility).**  `apps/desktop`: `./node_modules/.bin/tsx --test --test-force-exit --test-concurrency=1 tests/*.test.ts` -> 461 (456 passed / 1 failed / 4 skipped; the failure is the native-gated `package-update-regression.test.ts`; FORCED EXIT, not clean-shutdown evidence); focused `tests/p5n16-privacy-lifecycle.test.ts tests/p5n20-controlled-ptt.test.ts tests/p5n21-recognition-settlement.test.ts tests/p5n22-snapshot-privacy.test.ts tests/p5n23-privacy-provenance.test.ts tests/p5n24-invalidation-settlement.test.ts tests/p5n24-snapshot-recovery.test.ts` -> 66/66; `node node_modules/typescript/bin/tsc --noEmit -p tsconfig.renderer.json` and `-p tsconfig.electron.json` -> clean; `node node_modules/vite/bin/vite.js build` -> built; `node node_modules/typescript/bin/tsc -p tsconfig.electron.json && node scripts/write-electron-package.js` -> emitted and packaged.  Backend preservation (code unchanged): `backend/.venv/bin/python -m pytest backend/tests -q -p no:cacheprovider --junit-xml=/tmp/p5n24-backend.xml` -> 2469 (2459 passed / 0 failed / 10 skipped); `ruff check backend/` -> All checks passed.  `apps/vscode-extension`: `npm test` -> 15/15.  Outstanding limitations: (1) the desktop test runner's pre-existing event-loop drain - forced-exit runs are labelled as such; (2) `package-update-regression.test.ts` stays native-gated; (3) the native Windows acceptance sequence is owner-run and pending the fresh successor package transaction below.

**Windows handoff.**  P5-N24 is desktop-only, but the cumulative P5-N21 through P5-N23 backend corrections still require a FRESH controlled successor backend package transaction before native physical PTT acceptance (`StagePackageUpdate -> ApplyPackageUpdate -> VerifyPackageUpdate -> ApprovePackageUpdate`).  The approved backend at `p5b-2026-12-10-acd0b9d` remains unchanged and preserved until that deployment approval; no full reprovisioning and no direct installed-package modification is requested or permitted.  No Windows hardware acceptance is claimed from this Linux or injected-test execution.

## 2026-12-12 — Phase 5 P5-N23 privacy provenance and failed-capture closure correction

**One reviewed successor commit on `arena/433f20ee-a-e-t-h-e-r` atop required parent `0d6d3c2c9d6f2f0623db4b89049f63222dc07e48` (P5-N22, parent tree `6357138d694292c9f963af0ce2deb2428b3eb6e6`, verified exact before work began); PR #40 stays OPEN/unmerged; no Phase 6, no model replacement, no dependency-pin or provisioning changes; focused acceptance-blocker correction only (authority `docs/architecture/MASTER_SPEC.md`).**  Reproducers-first: every new regression was run against the UNCORRECTED candidate and failed as the review predicted (recorded below), then passed after the corrections.  Totals first (Linux, this commit): backend **2469 = 2458 passed / 0 failed / 11 skipped** (2466 P5-N22 + 3 new P0-2 regressions; same skips); desktop **446 = 440 passed / 2 failed / 4 skipped** (440 P5-N22 net +7 new P5-N23 -1 vacuous P5-N22 test; the 2 failures are the unchanged native-gated `package-update-regression.test.ts` (fail-closed without `AETHER_DEV_PYTHON`) and `voice-integration.test.ts` "cross-language PTT integration" which timed out once under full-suite load and passed standalone and on rerun - the same transient flake class documented at P5-N22, reported not hidden); focused desktop run (p5n21+p5n22+p5n23) **17 = 17 passed**; VS Code extension **15 = 15 passed**; Ruff clean; `tsc --noEmit -p tsconfig.renderer.json` and `-p tsconfig.electron.json` clean; production renderer build passed; `tsc -p tsconfig.electron.json` emit + `write-electron-package.js` passed.  Desktop execution is `tsx --test --test-force-exit --test-concurrency=1 tests/*.test.ts` - **FORCED EXIT, not clean-shutdown evidence** (the pre-existing runner event-loop drain remains outstanding).  No Windows hardware acceptance is claimed from this Linux/synthetic execution.

**Before-evidence (new reproducers against the UNCORRECTED P5-N22 candidate).**  Backend `test_phase5_p5n23_failed_capture.py` **3/3 FAILED** with `close_calls=0` - the physical capture stream was never closed after a capture read failure (the exact review defect).  Desktop `p5n23-privacy-provenance.test.ts` **6/7 FAILED** with the exact review symptoms: the initial generating view of an adopted recognition was mislabeled `provenance: 'typed'` (not `'voice-microphone'`), survived revocation, survived a fresh grant, and the OLD deferred completion broadcast and re-adopted snapshot after regrant; overlapping typed/recognition collectors misattributed provenance; shutdown/disable did not invalidate the in-flight mic collector; the consumer revalidation contract (`acceptRecoveredSnapshotResponse`) did not exist; an unbound capture line was settled by a foreign terminal event.  (The 7th - the real registered PTT callback driving admission + authenticated release with exact interval-to-operation binding - passed before and after: the binding itself was sound; the P5-N22 coverage was the gap.)

**Task list and root-cause corrections.**  P0-1 immutable operation-bound microphone provenance (`apps/desktop/electron/conversation-operation.ts`): the shared mutable `emittingMicrophoneView` collector-wide flag is DELETED; every operation now receives an immutable `OperationAuthority {operationId, microphoneDerived, admittedGeneration}` created at admission (the FIRST line of `adoptForRecognition` and `submit`, before any await) and threaded explicitly through `emit`, `finish`, `collect`, `collectLoop`; `microphoneAuthorityLive` dies at `markPrivacyInvalidated` (revoke/disable/shutdown-begin) and revives at `markPrivacyReauthorized`; a microphone operation admitted while authority is dead binds `admittedGeneration = -1` and can NEVER become recoverable; validity is per-operation (non-mic always valid; mic valid only while its admission generation is the live generation); `emit` DROPS invalid microphone-derived views entirely (no broadcast, no snapshot record); `snapshotWithAuthority()` now reports the admission generation OF THE STORED OPERATION (not the current counter); the in-flight mic collector stops at its next async boundary on invalidation (early-break, no self-join concerns); late responses from invalidated generations never broadcast and never become recoverable; fresh authorization cannot rehabilitate old mic operations; typed operations remain independent and functional across mic invalidation (regression: typed submission completes after revocation).  Delayed snapshot revalidation (P1): new shared consumer contract `acceptRecoveredSnapshotResponse(delayed, fresh)` in `src/ambient-presentation.ts` - a delayed recovered snapshot is adopted only through the FRESH revalidated response (never the stale one) and never after invalidation; the Summon recovery flow (`ambient.ts`) double-fetches the snapshot through it; the dashboard and Summon capture-line consumers now share the single binding rule in `captureLineAfterTerminalRecognition` (an UNBOUND line is never settled by ANY terminal event; the inline `tracked === null`/`currentLineOperationId !== null` guards were removed as duplicated logic).  PTT presentation (P1): the vacuous P5-N22 operation-binding test (which only checked an empty broadcast collection) is REPLACED by a regression that drives the ACTUAL registered `ShortcutRegistrar` PTT callback through press and authenticated release and asserts the exact interval-to-operation binding (`voice-ptt` note recording -> released note carrying `operationId` -> recognition adoption under that operation).  P0-2 physical stream settlement after capture failure (`backend/aether/voice/service.py`): `on_error` now runs the owned teardown in order - capture-error count + record, segmenter cleared, interval settled as structured `DEVICE_LOST` (before the stopping gate), `_capture_failed = True`, `_capture_stopping = True`, then the NEW idempotent `_close_capture_stream()` (attempts `microphone.close()` immediately; a failed closure records `capture_close_failed` honestly and is NEVER claimed as verified; the ended capture worker is never stopped from its own callback - no self-join); the explicit `ptt_release` adoption branches (segmenter-None and STALE-error) retry the outstanding closure without bypassing it; recognition-failure settlement is never treated as device closure; `_open_capture` clears the failed state only after the adapter verified the previous closure (fail-closed admission preserved); `DEVICE_LOST` versus other structured errors and synchronous privacy invalidation are preserved.  Regressions (`test_phase5_p5n23_failed_capture.py`) use faithful SoundDevice-compatible doubles asserting the ACTUAL close invocation and stream ownership immediately after read failure AND after release - BEFORE harness shutdown or a second capture - plus combined read+closure failure (ownership retained, never falsely verified, fresh capture refused), closure retry, fresh consent and successful recovery capture without restart.

**File changes (5 modified + 2 new + 1 trimmed; nothing else touched).**  Backend: `aether/voice/service.py` (`_close_capture_stream`, `_capture_failed` scoping, `on_error` owned teardown, release-branch closure retry, `_open_capture` recovery clear).  Desktop: `electron/conversation-operation.ts` (P0-1 `OperationAuthority` model), `src/ambient-presentation.ts` (`acceptRecoveredSnapshotResponse`, unbound-line rule), `src/ambient.ts` (shared consumer rule + recovery double-fetch revalidation), `src/renderer.tsx` (shared consumer rule); new `tests/p5n23-privacy-provenance.test.ts` (7, actual IPC closures incl. the mandatory deferred old-generation race); `tests/p5n22-snapshot-privacy.test.ts` (vacuous PTT test #6 removed, 5 valid regressions preserved); new `backend/tests/test_phase5_p5n23_failed_capture.py` (3).  All Python `py_compile`-clean; both TypeScript gate projects compile clean; no `any`, no ts-ignore, no strictness weakening; no new dependencies; dependency pins unchanged.

**Verification commands (independent reproducibility).**  `backend/.venv/bin/python -m pytest backend/tests -q -p no:cacheprovider --junit-xml=/tmp/p5n23-backend.xml` -> 2469 (2458 passed / 0 failed / 11 skipped); `backend/.venv/bin/python -m ruff check backend/` -> All checks passed; `apps/desktop`: `node node_modules/typescript/bin/tsc --noEmit -p tsconfig.renderer.json` and `-p tsconfig.electron.json` -> clean; `node node_modules/vite/bin/vite.js build` -> built; `node node_modules/typescript/bin/tsc -p tsconfig.electron.json && node scripts/write-electron-package.js` -> emitted and packaged; `./node_modules/.bin/tsx --test --test-force-exit --test-concurrency=1 tests/*.test.ts` -> 446 (440 passed / 2 failed / 4 skipped - the native-gated `package-update-regression.test.ts` and one transient `voice-integration.test.ts` timeout under full-suite load that passes standalone/rerun); focused `tests/p5n21-recognition-settlement.test.ts tests/p5n22-snapshot-privacy.test.ts tests/p5n23-privacy-provenance.test.ts` -> 17/17; `apps/vscode-extension`: `npm test` -> 15/15.  Outstanding limitations: (1) the desktop test runner's pre-existing event-loop drain - forced-exit runs are labelled as such; (2) `package-update-regression.test.ts` stays native-gated; (3) `voice-integration.test.ts` shows residual timing sensitivity under full-suite load (one timeout this run, green standalone/rerun) - reported not hidden; (4) the native Windows acceptance sequence is owner-run and pending the fresh successor package transaction below.

**Windows handoff.**  P5-N23 changes PRODUCTION PYTHON (`aether/voice/service.py`) and production TypeScript (`apps/desktop/electron/conversation-operation.ts`, `apps/desktop/src/*`).  A FRESH controlled successor backend package transaction remains MANDATORY before launching the corrected desktop against an updated backend (`StagePackageUpdate -> ApplyPackageUpdate -> VerifyPackageUpdate -> ApprovePackageUpdate`); do NOT run native acceptance of P5-N22/N23 against the unchanged `acd0b9d` backend; the approved install `p5b-2026-12-10-acd0b9d` is PRESERVED unchanged until that deployment approval; no direct installed-package editing and no full reprovisioning.

## 2026-12-12 — Phase 5 P5-N22 production clock, capture closure and recognition authority correction

**One reviewed successor commit on `arena/433f20ee-a-e-t-h-e-r` atop required parent `72c3430ae11d8290d4d0869ecbcc1047b21787cf` (parent tree `e975967bc7ae1fc0d18d59c3e475a6ac8a9910d2`, verified exact before work began); PR #40 stays OPEN/unmerged; no Phase 6, no model replacement, no dependency-pin or provisioning changes; focused acceptance-blocker correction only (authority `docs/architecture/MASTER_SPEC.md`).**  Totals first (Linux, this commit): backend **2466 = 2455 passed / 0 failed / 11 skipped** (skips = the Windows-native ACL/junction/elevation set + `test_local_model_runtime_smoke` + `test_recorded_artifact_digests_match_the_actual_files` + `test_actual_typescript_extension_payload_is_consumed_by_backend`, whose prerequisite `apps/vscode-extension/node_modules` was rebuilt this session and which runs when its native precondition is met); desktop **440 = 435 passed / 1 failed / 4 skipped** (final captured run `/tmp/p5n22_desktop_final.txt`; the single failure is the unchanged native-gated `package-update-regression.test.ts`, which fails closed without `AETHER_DEV_PYTHON`; one intermediate full run under parallel load showed a second, transient failure that passed on every subsequent run and standalone - reported honestly, not hidden); VS Code extension **15 = 15 passed / 0 failed / 0 skipped**; new P5-N22 backend regressions **11 = 11 passed**; new desktop snapshot-privacy IPC-closure regressions **6 = 6 passed**; Ruff clean (`ruff check backend/`); `tsc --noEmit -p tsconfig.renderer.json` clean; `tsc --noEmit -p tsconfig.electron.json` clean; production renderer build passed; `tsc -p tsconfig.electron.json` emit + `write-electron-package.js` passed.  Desktop test execution is `tsx --test --test-force-exit --test-concurrency=1 tests/*.test.ts` - **`--test-force-exit` is a FORCED RUNNER EXIT, not clean-shutdown evidence**; the pre-existing runner event-loop drain (the `npm test` runner never exits on its own after all tests complete; present on the stashed P5-N21 baseline; `voice-integration.test.ts` alone exits clean) remains an outstanding limitation and is NOT claimed as clean shutdown.  No Windows hardware acceptance is claimed from this Linux/synthetic execution.

**Task list and root-cause corrections.**  P0-1 production clock: `SoundDeviceMicrophone`'s default timestamp clock was naive `datetime.now` while service, segmentation and release timestamps are UTC-aware - the real capture-to-release path raised `TypeError: can't subtract offset-naive and offset-aware datetimes`; the default is now module-level `_utc_now()` (UTC-aware) AND the production composition in `production.py` binds the SHARED `now` clock into `SoundDeviceMicrophone(..., clock=now)` so capture, segmentation and explicit release run on one timeline; the regression exercises the ACTUAL production-default clock contract (default-clock adapter frames through the REAL `SpeechSegmenter` and a release-style final offer; no virtual clock anywhere conceals the mismatch) plus a direct UTC-aware/subtraction-safety assertion; unexpected finalization exceptions can no longer bypass device cleanup or leave the recognition registry permanently pending (`_offer_frame` settles its owned record on the error path before re-raising; `_begin_finalization` claims each interval exactly once and never orphans an earlier record's callbacks).  P0-2 verified closure: `close()` previously discarded `self._stream` BEFORE calling the underlying `close()` - a failed close lost the handle and a second close falsely reported success; `close()` now retains ownership until the underlying close VERIFIES (a close failure raises `MicrophoneError(DEVICE_LOST, retriable=True)` and keeps the reference so closure can be retried and verified; only a successful underlying close releases it); `open()` refuses new capture while a previous stream is open or its closure is unresolved (`INVALID_STATE_TRANSITION`, fail-closed); startup failure combined with closure failure retains ownership of the partially started stream and reports the combined condition honestly; `_open_capture` resolves prior closure before admitting a new capture; immediate logical privacy invalidation and bounded physical settlement are preserved; `CaptureWorker.stop()` called from inside the loop (self-join impossible) now returns `False` - a self-stop never falsely establishes thread termination (verified by regression).  Regressions cover: successful closure, failed closure, repeated closure attempts, eventual recovery (fresh consent + device reconnect - the honest post-loss production path), startup+closure combined failure.  P0-3 snapshot privacy authority: `desktop:voice-recognition-snapshot` now returns the view's OPERATION PROVENANCE (`voice-microphone`/`typed`), its PRIVACY-GENERATION binding and its `operationId` (`ConversationOperationOwner.snapshotWithAuthority()`); `invalidatePrivacyAuthority` (revoke, disable, shutdown) synchronously advances the privacy generation, clears microphone-derived snapshot authority and drops any microphone-derived view; a late (deferred) recognition completion can never restore an invalidated snapshot; reauthorization opens a NEW authority generation and can never recover a previous generation's microphone result; ordinary typed interaction stays fully functional; no persistent transcript storage was added; trusted IPC role checks are unchanged.  Regressions use the ACTUAL desktop IPC closures (the real `createVoiceDesktop` handlers invoked exactly as the renderer/Summon surfaces reach them): successful recognition -> snapshot retrieval with provenance; revoke/disable/shutdown -> snapshot retrieval; deferred recognition completion; fresh consent; typed interaction after invalidation.  P0-4 recognition adoption/cancellation ownership: `VoiceBridge._publish_to_adopters` previously copied the source outcome into the adopter UNCONDITIONALLY - a cancelled, expired, replaced or privacy-invalidated operation could be resurrected by a late source settlement; the publication boundary now REVALIDATES the adopter's pending state and authority (session/generation) before any copy; natural endpointing and explicit release share an ATOMIC interval finalization protocol - `_offer_frame` and `ptt_release` serialize the segmenter offer and record claim under one reentrant `_finalization_lock` (the P5-N21 `_adopt_with_retry` 25x2ms polling is REMOVED); the interval id is cleared only after the atomic handoff so a racing endpoint always binds its own interval; capture read failure settles ITS OWN interval with `DEVICE_LOST` (structured) and closes the segmenter so a later release adopts that settlement instead of a bare no-utterance outcome over a dead device; a teardown-race read error never clobbers an owned recognition settlement and never fabricates one (`_capture_stopping` gate); per-dispatch `on_settled(error, details)` delivers THIS dispatch's transcript/presented/route/conversation-op (one-argument consumers remain supported through a signature-normalizing adapter and are never invoked twice) - no mutable global recognition/response fields contaminate another operation (regression: two sequential recognitions each adopt their own transcript).  Regressions cover: cancellation before adoption, cancellation after adoption, simultaneous release and endpointing (exactly-once settlement, exactly one STT dispatch), late worker callbacks, read failure, subsequent successful capture without restart.  P1 exact interval-to-operation presentation binding: `ptt-wiring.ts` notes now carry `operationId` (bound from the authenticated release response `{intervalId, operationId}` BEFORE any further note for that interval; unbound notes carry `operationId: null`); the dashboard (`renderer.tsx`) and Summon (`ambient.ts`) consumers bind the capture line to its actual recognition operation and no longer settle a newer capture line on an unrelated typed conversation or a previous recognition's terminal event (the unbound line is never settled by foreign terminals); snapshot recovery rejects delayed responses belonging to superseded operations or invalidated privacy generations (P0-3 generation binding).

**Windows handoff (CORRECTED - supersedes the P5-N21 guidance).**  P5-N22 changes PRODUCTION PYTHON MODULES (`aether/voice/audio/microphone.py`, `aether/voice/service.py`, `aether/voice/workers.py`, `aether/voice/production.py`, `aether/channel/voice_bridge.py`) and production TypeScript (`apps/desktop/electron/*`, `apps/desktop/src/*`).  The owner must therefore perform a FRESH controlled successor package transaction before any native acceptance: `StagePackageUpdate -> ApplyPackageUpdate -> VerifyPackageUpdate -> ApprovePackageUpdate`.  Do NOT launch this changed desktop against the unchanged `acd0b9d` backend as native acceptance of P5-N21/N22 - the acceptance-critical corrections live in the changed backend modules.  No full provisioning, no dependency reinstallation and no direct installed-package edits are requested or permitted.  The approved install `p5b-2026-12-10-acd0b9d` (inventory `63155802b546689032ea32223887f7915fc0e8da5ff2eafda547e9446ca8c390`, proposal `ea8bd0c90732789e34ac34da646b313483a0fee1abe7853d72a090d71f8de105`, wheel `eedda4cabf309de2d375b4e2ac876904763e1eebc77798d0905d006206adae39`, 202 files, 4 stages exit 0) is PRESERVED unchanged until that deployment approval.  (This entry's predecessor, P5-N21, instructed confirming the capture/recognition fixes on the existing installed desktop first; that guidance is MISLEADING for P5-N21+N22 together and is corrected here as directed.)

**File changes (10 modified + 2 new; nothing else touched).**  Backend: `aether/voice/audio/microphone.py` (UTC-aware default clock `_utc_now`, verified-closure `close()` with retained ownership, `open()` refusal while closure unresolved, startup+close combined failure handling), `aether/voice/production.py` (shared-clock binding into `SoundDeviceMicrophone`), `aether/voice/workers.py` (truthful self-stop), `aether/voice/service.py` (atomic `_finalization_lock` handoff, `_settle_capture_failure`, per-op `on_settled(error, details)` + `_settlement_callback` normalizer, `_begin_finalization` once-per-interval, `_capture_stopping` gate, interval-clear after handoff, `_open_capture` closure resolution, dispatch exception safety), `aether/channel/voice_bridge.py` (`_settle_recognition` details-authoritative, `_publish_to_adopters` pending+authority revalidation under the caller-held lock); new `tests/test_phase5_p5n22_regressions.py` (11).  Desktop: `electron/conversation-operation.ts` (`ConversationSnapshotAuthority`, `privacyGeneration`/`markPrivacyInvalidated`/`markPrivacyReauthorized`/`snapshotWithAuthority`, emit-time provenance binding), `electron/voice-desktop.ts` (snapshot handler provenance + generation authority, invalidation hooks in `invalidatePrivacyAuthority`/grant/shutdown, `conversationOps` test seam on the `VoiceDesktop` interface), `electron/ptt-wiring.ts` (operation-bound `voice-ptt` notes), `src/renderer.tsx` + `src/ambient.ts` (interval-to-operation consumer binding, unbound-line protection); new `tests/p5n22-snapshot-privacy.test.ts` (6, actual IPC closures).  All Python `py_compile`-clean; both production TypeScript projects compile clean (the P5-N19 gate pair); no `any`, no ts-ignore, no strictness weakening; no new dependencies; dependency pins unchanged.

**Verification commands (independent reproducibility).**  `backend/.venv/bin/python -m pytest backend/tests -q -p no:cacheprovider --junit-xml=/tmp/p5n22_backend.xml` -> 2466 (2455 passed / 0 failed / 11 skipped); `backend/.venv/bin/python -m ruff check backend/` -> All checks passed; `apps/desktop`: `node node_modules/typescript/bin/tsc --noEmit -p tsconfig.renderer.json` and `-p tsconfig.electron.json` -> clean; `node node_modules/vite/bin/vite.js build` -> built; `node node_modules/typescript/bin/tsc -p tsconfig.electron.json && node scripts/write-electron-package.js` -> emitted and packaged; `./node_modules/.bin/tsx --test --test-force-exit --test-concurrency=1 tests/*.test.ts` -> 440 (435 passed / 1 failed / 4 skipped; the failure is `package-update-regression.test.ts`, fail-closed without `AETHER_DEV_PYTHON`; FORCED EXIT, not clean-shutdown evidence); `apps/vscode-extension`: `npm ci` (rebuilt this session after the workspace recycle) then `npm test` -> 15 (15 passed / 0 failed / 0 skipped).  Outstanding limitations: (1) the desktop test runner's pre-existing event-loop drain - `npm test` never exits on its own; forced-exit runs are labelled as such and are not clean-shutdown evidence; (2) `package-update-regression.test.ts` stays native-gated; (3) the native Windows acceptance sequence is owner-run and pending the fresh successor package transaction above; (4) one transient second desktop failure observed under parallel load disappeared on rerun and standalone - a residual timing sensitivity worth independent review, reported not hidden.

## 2026-12-11 — Phase 5 P5-N21 native physical PTT capture and recognition settlement correction

**One reviewed successor commit on `arena/433f20ee-a-e-t-h-e-r` atop parent `7c1827b5e1be77c0dd0c1109fea752c96f966e3e` (required parent tree `41498ca68d021b6a22be1b2ad8c654b347c48124`, verified exact before work began); PR #40 stays OPEN/unmerged; no Phase 6.**  Native Windows evidence (owner-run, SEPARATE from this Linux execution): Summon open -> PTT -> `recording - capture admitted (interval 1)` -> speak "Aether, explain what a neutron star is in two sentences." -> PTT again -> `request failed (operation_unavailable)` + `capture released (interval 1) - processing` -> NO audible response, across sessions; overnight private STT directory held zero residuals; hardware SoundDevice 0.5.6, `Microphone (Realtek(R) Audio), MME`, device ID 1, 16000 Hz mono int16, wake-word disabled, follow-up disabled, session-bound consent, PTT Ctrl+Shift+Space; approved backend install `p5b-2026-12-10-acd0b9d` (202 files, 4 stages exit 0) PRESERVED - the owner repeats no provisioning.  Totals first (Linux, this commit): backend **2455 = 2445 passed / 0 failed / 10 skipped** (skips are the Windows-native ACL/junction/elevation set + model smoke + artifact-digest revalidation); desktop **434 = 429 passed / 1 failed / 4 skipped** (the single failure is the unchanged native-gated `package-update-regression`, which fails closed without `AETHER_DEV_PYTHON`); VS Code extension **15 = 15 passed / 0 failed / 0 skipped**; new physical-adapter lifecycle regressions **6 = 6 passed**; new production-like capture-to-conversation regressions **10 = 10 passed** (3x consecutive full-green reruns after race corrections); new desktop recognition-settlement regressions **5 = 5 passed**; Ruff clean; `tsc --noEmit -p tsconfig.renderer.json` clean; `tsc --noEmit -p tsconfig.electron.json` clean; production renderer build passed; `tsc -p tsconfig.electron.json` emit + `write-electron-package.js` passed.  No Windows hardware acceptance is claimed from this environment.

**Task list and root-cause corrections.**  P0-1 (production `SoundDeviceMicrophone` only): `open()` now constructs the real input stream, calls `start()` and only then publishes capture admission; construction and startup failures are handled independently (each `note_device_unavailable` + structured `MicrophoneError(DEVICE_UNAVAILABLE, retriable=True)`); a partially constructed stream is closed on failure (close errors suppressed so they never mask the startup failure); a failed startup never publishes successful admission (reads are refused with `INVALID_STATE_TRANSITION`); explicit permission + selected-device binding preserved (no default-device fallback, no automatic recording, no global keyboard hooks); `read()` also honours the adapter contract `AudioFrame | None` and gained the same `clock` seam `SyntheticMicrophone` already had.  Regressions use a faithful SoundDevice-compatible stream double REQUIRING `start()` before `read()` (synthetic microphone alone is insufficient), including startup-failure and cleanup paths.  P0-2 (capture ownership and recognition): the observed chain was (a) `_offer_frame` autonomous endpointing dispatched recognition with no `on_settled` while `VoiceBridge` opened the recognition operation only at `ptt_release` (lost adoption -> release `INVALID_STATE_TRANSITION` -> the native symptom), (b) `_stop_capture.cancel_all()` at ordinary capture end prematurely cancelled an earlier owned recognition, (c) model-operation-keyed results vs the desktop polling the recognition operation, (d) an empty release mislabelled `UTTERANCE_TOO_SHORT`.  Corrections: per-dispatch `_CaptureFinalization` records with `_begin/_complete/_adopt` (settlement always reaches the record's own callbacks; adoption is interval-bound so an earlier interval's finalization is never adopted by a later release); `_stop_capture(*, cancel_recognition=True)` default with release/endpointing passing `False` (privacy/stop teardown keeps cancel-all); `ptt_release` adopts an already-finalized capture through a bounded retry (25 x 2 ms) and both stale-interval guards honour a pending finalization; `VoiceBridge` maps model op -> recognition op (`_conversation_adoptions`, `_publish_to_adopters`, reverse-mapped cancel) so model inference and speech settle under the operation id the desktop polls; empty releases settle `NO_UTTERANCE`; and `ptt_press` claims the interval identity BEFORE opening the capture (the acquisition worker starts inside `_open_capture` and a fast device could finalize first - reproduced and fixed).  P0-3: `_settle_recognition` reads the structured `error.failure` (VoiceFailureCode value + our bounded message, `CancelledError` -> `CANCELLED`, else `INTERNAL_ERROR`; the model-runtime classifier is NOT applied to voice errors); the sync `VoiceServiceError` catch in `VoiceBridge.ptt_release()` sets `failureCode`; a failed recognition adopts NO global `last_transcript`/`last_presented_text` (stale transcript/response adoption eliminated); an in-flight conversation keeps its entry `pending` (never `completed` with an empty response); `VoiceFailureCode.NO_UTTERANCE` added; `apps/desktop/shared/voice.ts` mirrors the complete `VoiceFailureCode` vocabulary as `VOICE_FAILURE_CODES` (cross-language agreement); `boundedFailure` accepts voice codes UNION `RUNTIME_FAILURE_CODES` UNION bounded code-shaped reasons (P5-B05 `fail_slow`/`rate_limited`/`tool_timeout` distinctions preserved) and still replaces anything else with the fallback - never raw stderr, audio, secrets, bootstrap information or exception strings.  P1 (desktop, existing trusted IPC only): `captureLineAfterTerminalRecognition` ends the capture line's `- processing` claim with `- settled` at an operation-bound terminal recognition (completion, failure, cancellation), wired into both the Summon surface (`ambient.ts`, stale presentations never transition a newer line) and the dashboard (`renderer.tsx` now consumes `voice-recognition`, previously a P5-N20 gap); read-only `desktop:voice-recognition-snapshot` (ambient-readonly channel + preload + `ConversationOperationOwner.snapshot()` returning the current bounded view, `null` under shutdown pending) gives explicit Summon open bounded recovery of a result broadcast before the window existed, through `describeVoiceEvent` with stale-operation rejection (no replay after privacy invalidation; canonical answer text stays independent of speech settlement).

**File changes (12 modified + 3 new; nothing else touched).**  Backend: `aether/voice/audio/microphone.py` (P0-1 lifecycle + clock seam + None mapping), `aether/voice/service.py` (capture finalization ownership, `_stop_capture` gate, `ptt_press`/`ptt_release`/`_offer_frame` corrections, `finalization_pending_for`/`_adopt_with_retry`), `aether/channel/voice_bridge.py` (`_conversation_adoptions`, `_publish_to_adopters`, structured `_settle_recognition`, `failureCode` on sync errors, stale-guard awareness), `aether/voice/contracts.py` (`NO_UTTERANCE`); tests `test_phase5_physical_adapter.py` (6), `test_phase5_capture_to_conversation.py` (10).  Desktop: `shared/voice.ts` (`VOICE_FAILURE_CODES`), `electron/conversation-operation.ts` (`boundedFailure` extension, `snapshot()`/`lastView`), `electron/voice-desktop.ts` (snapshot IPC), `electron/ambient-window.ts` (readonly channel), `electron/ambient-preload.ts` (recovery call), `src/ambient-presentation.ts` (`captureLineAfterTerminalRecognition`), `src/ambient.ts`, `src/renderer.tsx` (terminal transition + recovery); test `tests/p5n21-recognition-settlement.test.ts` (5).  All Python changes `py_compile`-clean; both production TypeScript projects compile clean (the P5-N19 gate pair, not the retired default tsconfig).

**Windows install/uninstall state.**  Unchanged: approved backend `p5b-2026-12-10-acd0b9d` (inventory `63155802b546689032ea32223887f7915fc0e8da5ff2eafda547e9446ca8c390`, proposal `ea8bd0c90732789e34ac34da646b313483a0fee1abe7853d72a090d71f8de105`, wheel `eedda4cabf309de2d375b4e2ac876904763e1eebc77798d0905d006206adae39`, 202 files, all four stages exit 0) stays installed and is the pinned runtime for native acceptance; no provisioning, dependency-pin, model, permission or lifecycle changes were made.

**Limitations (explicit).**  (1) No Windows hardware acceptance is claimed: every result above is Linux execution over controlled injected dependencies (scripted physical stream, SyntheticSTT, scriptable conversation model - clearly distinguished from production hardware); the corrected lifecycle, adoption and failure vocabulary require the owner's native repro rerun.  (2) Plain `npm test` in this sandbox drains its event loop indefinitely after the suite's tests complete (reproduced identically on the unmodified baseline via `git stash push -- apps/desktop`; voice-integration exits cleanly when run alone); the complete suite evidence is the identical tsx test run with the runner's `--test-force-exit` flag - 434 tests, 429 passed / 1 failed (native-gated) / 4 skipped, 49 s.  (3) The 34 P5-N20 native privacy regressions are rerun inside the desktop suite above (all pass); their native Windows rerun is part of acceptance.

**Commands (reproducible) and expected outputs.**  `backend/.venv/bin/python -m pytest backend/tests -q -p no:cacheprovider` -> 2455 tests, 2445 passed, 10 skipped, 0 failed; `backend/.venv/bin/python -m ruff check backend/` -> All checks passed; `cd apps/desktop && node node_modules/typescript/bin/tsc --noEmit -p tsconfig.renderer.json && node node_modules/typescript/bin/tsc --noEmit -p tsconfig.electron.json` -> both exit 0; `cd apps/desktop && node node_modules/vite/bin/vite.js build` -> built; `cd apps/desktop && node node_modules/typescript/bin/tsc -p tsconfig.electron.json && node scripts/write-electron-package.js` -> both exit 0; `cd apps/desktop && ./node_modules/.bin/tsx --test --test-force-exit --test-concurrency=1 tests/*.test.ts` -> 434 tests, 429 passed, 1 failed (`tests/package-update-regression.test.ts`, native-gated fail-closed), 4 skipped; `cd apps/vscode-extension && npm test` -> 15 passed.  Controlled Windows acceptance (owner-run): install nothing; use the existing approved backend `p5b-2026-12-10-acd0b9d`; from `apps/desktop` run the production build chain above, then repeat the native repro: Summon open -> PTT -> speak the neutron-star prompt -> PTT again -> EXPECT `capture released (interval 1) - settled` (not a frozen `- processing`), no `operation_unavailable`, an audible answer for the typed/captured question, and - after an answer broadcast before Summon existed - its bounded recovery at the next explicit Summon open.

## 2026-12-10 — Phase 5 P5-N18 native package reconciliation and final shortcut shutdown correction (review of 60361b8)

**One narrowly scoped corrective commit on top of `60361b8d6a3ae854cc14ea161d590244e9141365`, PR #40 (UNMERGED, frozen).**  P5-N14/N15/N16/N17 work, all 21 P5-N17 lifecycle regressions, the authenticated integration harness and every accepted test are preserved and rerun.  Totals first: backend **2439 = 2428 passed / 0 failed / 11 skipped**; desktop **417 = 412 passed / 1 failed / 4 skipped** (the single failure is the unchanged native-gated `package-update-regression`, which fails closed without `AETHER_DEV_PYTHON`); VS Code extension **15 = 15 passed / 0 failed / 0 skipped**; P5-N16/17/18 lifecycle suite **22 = 22 passed / 0 failed / 0 skipped** (repro on unfixed code: 21 passed / 1 failed); successor update regressions **4 = 4 passed**; authenticated cross-language integration **1 = 1 passed** on 2 consecutive runs; extended provisioning sequence demonstration **252 checks passed / 0 failed** (exit 0); Ruff clean; `tsc --noEmit` clean.

- **Correction A - package reconciliation path namespace (root cause).**
  `_reconcile()` compared wheel members (site-packages-relative) against
  installed inventory paths (runtime-root-relative) in incompatible
  namespaces, so a legitimately added wheel module was refused as
  `REFUSED: unexpected file in the package area: py312/Lib/site-packages/aether/voice/synthetic_capture_boundary.py`
  (the actual native application failure, exit 2), and removed-file
  classification relied on a vacuous membership test.  The correction makes
  every `_reconcile()` comparison single-namespace: runtime-root-relative
  POSIX, with the site-packages prefix derived from the ACTUAL validated
  runtime layout (`site_packages.resolve().relative_to(root.resolve())`,
  refusing a site-packages outside the runtime root) and every member
  normalized through the same bounded path rules the wheel verification
  uses - no hardcoded Windows string, no basename matching.  Both call
  sites (Apply, and `_verify_update_state` shared by Verify and Approve)
  pass the validated `site_packages`.  Exact wheel-member verification,
  complete package file-set verification, refusal of missing/unexpected/
  modified/reparse-point content, unrelated-file integrity verification,
  bounded backup and recovery semantics, immutable inventory schemas and
  digest bindings are preserved; the classification of added, removed and
  modified package members stays exact and root-relative.  The defect was
  NOT fixed by allowing arbitrary additional Python files, weakening
  integrity validation or excluding the new module from the wheel.
- **Mandatory reproduction BEFORE the correction.**  The native failure was
  reproduced on a controlled fixture through the ACTUAL trust core first
  (pre-fix run: `expected exit 0, got 2` with
  `REFUSED: unexpected file in the package area: py312/site-packages/aether/voice/capture_boundary.py`,
  log `/tmp/p5n18-repro.log`), then the correction was applied and the same
  scenario went green.
- **Changed-file-set regression (genuinely changed package file set).**
  A complete successor transaction whose wheel carries 1 unchanged, 1
  modified, 1 legitimately added, 1 removed Python module plus package
  metadata runs baseline preflight; Stage; Apply (exact `changed.added`,
  `changed.removed`, `changed.updated` contents verified); Verify; Approve
  (digest-bound + corrected-module proof); recovery and exact baseline
  verification.  It exercises the existing package layout
  (`py312/site-packages`) AND a differently nested synthetic layout
  (`py312/Lib/site-packages`).  Negative regressions show unexpected
  non-wheel modules, missing members, modified members, unrelated runtime
  drift and path/reparse violations still fail closed.  A failed
  application is followed by verified recovery and a fresh successor
  transaction from the restored approved baseline (different transaction
  id and wheel; the failed transaction's evidence is preserved and never
  reused or overwritten).
- **Correction B - queued PTT configuration shutdown boundary.**
  `desktop:voice-ptt-configure` checked shutdown only at handler entry;
  a request queued behind a deferred settings transaction registered a
  shortcut after shutdown began (native actual result
  `{"configured": true, "triggerCount": 1, "captureAdmissionAllowed": false}`).
  The queued operation now revalidates the shutdown/authority admission
  boundary at the point of execution and returns `configured: false`
  without registering anything.  Deterministic regression #22 runs through
  the actual production IPC handler including the deferred preceding
  settings transaction (repro on unfixed code: `configured:true` after
  shutdown, 21/1/0; fixed: 22/22).  All 21 P5-N17 lifecycle regressions,
  authenticated cross-language integration, microphone consent and
  exact-interval ownership protections are preserved; no microphone
  redesign was performed.
- **Documentation correction.**  The readiness document described a
  standalone PowerShell mode `PreflightPackageUpdate` that the executable
  wrapper does not expose; the wrapper performs the baseline preflight
  internally as the first act of `StagePackageUpdate` (trust core
  `preflight-package-update`).  The procedure is corrected to match the
  executable wrapper; no new provisioning mode was introduced.  The actual
  native application failure and the successful native recovery
  (`recovery-record-20261210T141931394267Z.json`, restored_files 201,
  exact restoration to baseline `5736346`) are recorded separately from
  Arena's Linux test evidence; Linux execution never constitutes native
  Windows acceptance.
- **Baseline preservation.**  The authoritative installed baseline remains
  commit `573634602fd9613c9b91ad13e33758ca76cce1e1`, transaction
  `p5b-2026-12-10-5736346`, approved inventory SHA-256
  `2b2239f832528ada08c882640e77161936607f0896f6d0dae047fd9de9396710`,
  proposal SHA-256
  `4df615a30b473afae8372861b07d16716e470b8960ff36351ec569ba08eba774`.
  The failed `p5b-2026-12-10-60361b8` transaction is historical evidence
  only and is NOT the next approved baseline.  No dependency reinstall,
  model download, asset replacement, manifest mutation, approval overwrite
  or complete provisioning repetition was performed.
- **Delivery.**  ONE corrective commit on `60361b8`, pushed only to
  `arena/433f20ee-a-e-t-h-e-r`; PR #40 stays OPEN and UNMERGED; frozen for
  independent review; Phase 6 not begun.

## 2026-12-10 — Phase 5 P5-N17 focused privacy recovery and late settlement correction (review of a13b6e2)

**One narrowly scoped corrective commit on top of `a13b6e2087afdd11d29fb015c12a3c12e30645b6`, PR #40 (UNMERGED).**  P5-N14/N15/N16 corrections, the authenticated integration harness and all accepted tests are preserved and rerun.

- **Correction 1 - settings privacy reconciliation settles its own pending
  operation.**  `VoiceProvider` pending privacy state is now OWNED by a
  settlement token: `markPrivacyPending()` returns the token; only a
  VERIFIED reconciliation (`settled: true`) settles exactly its own token;
  an older reconciliation can never clear a newer pending release; an
  unverified release is never silently settled and can never be bypassed
  by a subsequent enable (the mic-enable handler refuses with
  `privacy_release_pending` while the release is unsettled - fresh explicit
  authorization restores capture authority only when the applicable
  privacy prerequisites are settled).  The settings transaction receives
  the handler's token and settles it on verified revocation (the exact
  repro: verified disable -> re-enable -> fresh consent -> PTT admission
  now recovers).  Privacy operations are marked ONLY on an actual
  privacy-releasing TRANSITION (`before && !candidate` microphone
  enablement) - unrelated output-only settings updates never become
  permanently pending.  The capture gate is unchanged (never weakened);
  synchronous invalidation and the explicit `settled: true` rule are
  retained.
- **Correction 2 - released-interval adoption is bound to the privacy
  authority generation.**  `VoiceProvider` tracks an authority GENERATION
  bumped by every privacy invalidation (revoke/disable/pending release/
  shutdown).  The production PTT wiring binds each release's processing to
  the generation in force when the release began: a delayed release reply
  after a verified revoke (or settings disable, or shutdown) produces NO
  stale `voice-ptt released` note and NO stale recognition adoption - even
  when no shortcut interval remains pressed.  Legitimate completed-release
  adoption without privacy invalidation is preserved, including the
  accepted newer-interval coexistence case, and no broad cancellation of
  typed tasks or previously approved effectful operations is introduced.
- **Correction 3 - shutdown boundary.**  A settings transaction that
  resumes after shutdown (deferred authoritative readback) applies nothing
  locally, re-registers no global shortcut, publishes no new active
  microphone state, and rolls back the authoritative change with explicit
  evidence (`shutdown in progress; settings were not applied locally`).
  The mic-enable and ptt-configure handlers also refuse after shutdown.
  Proven through a deterministic deferred-readback test against the actual
  IPC handler.
- **Mandatory focused tests (extended actual-handler suite).**  The
  P5-N16 actual-handler regression suite (`apps/desktop/tests/
  p5n16-privacy-lifecycle.test.ts`) is extended by 10 P5-N17 cases driven
  through the REAL settings and consent IPC handlers (initial conditions
  not established exclusively through direct provider mutation): full
  default-state settings enable -> consent -> PTT admission; verified
  disable -> re-enable -> fresh consent -> PTT admission recovery;
  output-only update neutrality; unverified revocation not bypassable;
  older-vs-newer reconciliation ownership; released interval + verified
  revoke / settings disable / shutdown -> no stale adoption; legitimate
  completed-release adoption preserved; shutdown during deferred readback.
  Reproduction on the unfixed candidate captured first (8 of 10 cases fail
  exactly as the review reports - including the stale
  `voice-recognition op-stale-1 generating` broadcast and the stuck
  `privacyPending=true`), then all 21 cases pass.

**Evidence (Linux only; native Windows = owner acceptance, separate):**
backend **2438 = 2427 passed / 11 skipped / 0 failed**; desktop **416 =
411 passed / 1 failed (`package-update-regression.test.ts` fail-closed
without the native provisioning environment) / 4 skipped** (incl. the
preserved cross-language integration harness - rerun green - and the 21
actual-handler cases); vscode 15/15; `ruff check backend/` clean;
`tsc --noEmit` clean.  Sandbox note (environment recovery, not a
deliverable change): the platform container was recycled mid-task and the
non-persisted environments were rebuilt from the project metadata -
`backend/.venv` (python3.11, `-e backend[dev]`, plus the project's own
declared build backend `hatchling` so the wheel-packaging check runs as
before) and `node_modules` via `npm ci` from the committed lockfiles; no
manifest, dependency or installation-change.  Immutable successor baseline
preserved (transaction `p5b-2026-12-10-5736346`, approved inventory
`2b2239f8…`, proposal `4df615a3…`).

---

## 2026-12-10 — Phase 5 P5-N16 privacy lifecycle and settlement closure (review of 5aa35eb)

**One narrowly scoped corrective commit on top of `5aa35eb5f30a1fa48883dfffe2cd7ce078cb3916`, PR #40 (UNMERGED).**  A focused lifecycle correction - WP1-WP7 functionality and the P5-N15 cross-language interval contract and integration harness are preserved unchanged.

- **Immediate privacy invalidation (critical).**  The validated disable/
  revoke/shutdown now invalidates capture authority SYNCHRONOUSLY at the
  user's request - authority epoch, local consent, the live PTT interval
  and the capture-admission gate - BEFORE any queued backend
  reconciliation.  Previously `applyPrivacyRelease()` bumped the epoch only
  inside the serialized queue, so a revoke issued while authorization was
  awaiting its backend response left the local state REQUESTED, did not
  dispatch revocation, let `voice.ptt.press` transmit, and the late
  authorization returned GRANTED.  Now: the epoch is captured at the USER'S
  REQUEST in the mic-enable handler; a late authorization can never return
  GRANTED (refused `privacy_release_during_authorization` + compensating
  revoke); the settings-based microphone disable applies the same protocol
  through a side-effect-free validated pre-check; shutdown applies it
  too; and PTT press NEVER transmits a capture admission request when
  local microphone enablement or valid consent is absent or a privacy
  release/shutdown is pending (`VoiceProvider.captureAdmissionAllowed`).
  The backend remains the final capture authority; trusted IPC,
  metadata-only restrictions and the Chromium media denial are unchanged.
- **Closed-interval response suppression (high).**  `ptt-wiring.ts` no
  longer decides staleness by `highestSeen > intervalId`: each interval
  carries an exact phase (`open`/`released`/`closed`) with ownership.
  A delayed admission response for an interval that has ALREADY CLOSED
  (release, cancellation, revocation, disable, shutdown, replacement) can
  never return it to recording - with or without a replacement - and never
  touches a newer interval's state.  An intentional release keeps its
  phase while its settlement is in flight: recognition-operation adoption
  after a completed release is processed even when a newer interval
  exists (a press only supersedes OPEN intervals).  Presentation notes
  remain stale-suppressed for older intervals (zero regression of a newer
  presentation).
- **Truthful cancellation and privacy settlement (high).**  The desktop
  presents `cancelled` ONLY for authoritative
  `cancellation.outcome == CANCELLATION_ACKNOWLEDGED`; a
  `CANCELLATION_REQUESTED` outcome presents as `cancelling` (settling),
  and unavailable/malformed/unverified/still-settling outcomes stay
  distinguishable.  Verified device closure (`mic.revoke` and the
  settings-based disable path) requires EXPLICIT `settled: true` - a
  missing settlement field is never success.  Backend `_stop_capture`
  review: a no-op stop never converts an unresolved capture into verified
  closure (including a device-close failure on the no-op call itself); a
  failed worker stop is retained and retried; `cancel_listening` measures
  settlement after a bounded 0.25 s wait for cancelled recognition jobs to
  unwind (teardown races never mislabel an acknowledged cancellation; the
  Stop-responsiveness contract < 1.0 s during blocked recognition is
  preserved and still accepted).
- **Mandatory targeted tests (P0-4).**  `apps/desktop/tests/
  p5n16-privacy-lifecycle.test.ts` runs 11 cases against the ACTUAL
  `createVoiceDesktop()` IPC handler closures through a narrow injectable
  registration seam (`VoiceDesktopDeps.ipcHandle` + an inert 'electron'
  import stub) - never a direct backend-request race substitute: deferred
  authorization + actual revoke handler; synchronous invalidation before
  authorization resolves; no PTT admission during pending privacy release;
  late authorization never GRANTED; settings-based disable while
  authorization pending; shutdown during pending authorization; late
  admission after close without replacement; late admission after
  replacement; valid release + recognition adoption preserved; cancellation
  requested vs acknowledged vs malformed; revocation settled=false/missing
  never verified; backend disconnect unverified and cannot restore capture
  authority.  `backend/tests/test_phase5_p5n16_privacy_settlement.py`
  covers the 6 settlement-closure cases (no-op closure honesty, failed
  stop retention/retry, real-cycle recovery, bounded-unwind ACKNOWLEDGED,
  genuinely-settling REQUESTED, wire outcome payloads).  The real
  authenticated cross-language integration harness is preserved and rerun.

**Evidence (Linux only; native Windows = owner acceptance, separate):**
backend **2438 = 2427 passed / 11 skipped / 0 failed**; desktop **406 =
401 passed / 1 failed (`package-update-regression.test.ts` fail-closed
without the native provisioning environment) / 4 skipped** (incl. the
preserved cross-language integration harness and the 11 new P5-N16 cases,
green); vscode 15/15; `ruff check backend/` clean; `tsc --noEmit` clean.
Model token streaming and the Electron key-release limitation remain
explicitly outstanding; no dependency, manifest, model or installation
changes; immutable successor baseline preserved (transaction
`p5b-2026-12-10-5736346`, approved inventory `2b2239f8…`, proposal
`4df615a3…`).

---

## 2026-12-10 — Phase 5 P5-N15 final cross-language integration correction (review of 2cdda0f)

**One narrowly scoped corrective commit on top of `2cdda0f4b940825da11bdb452bd6528538ace72f`, PR #40 (UNMERGED).**

- **P0-1 (cross-language interval contract):** ONE bounded, validated identity - a JSON
  NUMBER (positive integer, 1..2^31-1) - used consistently across the desktop manager,
  the protocol, the backend, events and tests.  Reproduced BEFORE the fix through the
  real production boundary: the actual `PushToTalkManager`/`ptWireBackend` wiring
  serializes `{"intervalId":1}` and the real `VoiceBridge._interval_evidence` refused it
  as `invalid_interval_id`.  The validator now accepts exactly the numeric contract and
  refuses strings, booleans, zero, negatives and out-of-range values; the desktop
  validates every response echo before reporting success.
- **P0-2 (authoritative interval ownership):** `VoiceService` binds the capture
  interval identity (`capture_interval_id`): interval-specific release/cancellation
  affect only their own interval; stale, duplicate, mismatched or superseded requests
  never terminate or transcribe a newer capture (and never open a conversation
  operation); the GLOBAL Stop (no identity) and privacy revocation keep their
  intentional cancel-all authority; a rejected segment now SETTLES its release
  (previously the operation pended forever).  Desktop-side: stale admission/release/
  cancel responses never update a newer interval, never cancel it and never present
  stale recording state; unverified settlements are shown honestly.
- **P0-3 (consent + truthful presentation):** `grantConsent` is granted-but-IDLE -
  recording is presented only on VERIFIED backend capture admission for the current
  interval (`beginCaptureActivity`/`endCaptureActivity`).  The `voice-ptt` events are
  consumed by the actual dashboard (`renderer.tsx`) and ambient presentation
  (`describePttEvent`: admission/recording, release, cancellation, refusal, unverified
  settlement) with stale events never updating a newer interval.  All mic-disable/
  revoke entry points converge on ONE fail-closed privacy lifecycle (immediate local
  authority removal + interval termination + authoritative revocation, never verified
  when unavailable or still settling - backend now reports `settled` from the real
  capture-stop settlement).  Consent authorization racing disable/revoke/settings/
  shutdown cannot re-establish capture authority (privacy epoch + one serial queue for
  consent, revoke, PTT configuration, shutdown and settings).  Electron media denial
  and the trusted-IPC sender/focus/metadata-only restrictions are preserved.
- **P0-4 (partial settings failure + monotonic privacy):** applied-but-unverified
  changes (config applied, readback failed/threw) now carry explicit rollback evidence
  (`verified`/`unverified`) - `not-required` only when nothing was ever applied; the
  rollback baseline is the AUTHORITATIVE configuration read before applying (local
  settings never assumed identical to backend state); the user's privacy-disable
  direction is monotonic - rollback never re-enables microphone or follow-up capture
  (local floor + wire floor).
- **Mandatory integration evidence (Linux; never a native Windows claim):** the real
  cross-language stack - actual TypeScript PTT manager + production `ptWireBackend`
  wiring (extracted to `electron/ptt-wiring.ts`, the ONE implementation shared with
  Electron), the real authenticated `BackendClient`/channel transport, the actual
  Python `VoiceBridge` + `VoiceService`, and ONLY the hardware adapters synthetic
  (`SyntheticMicrophone`/`SyntheticSTT` via an explicitly injected
  `SyntheticVoiceCaptureBoundary` - test-host-only injection, NO environment switch,
  mirroring `SyntheticGitPlatformBoundary`).  `tests/voice-integration.test.ts` covers:
  consent-idle, shortcut trigger -> backend capture admission, exact interval release,
  recognition/conversation operation adoption, cancellation + verified settlement,
  disable/revoke during capture, stale cancel/release for older intervals, delayed
  admission success/refusal after replacement, backend refusal/disconnect, applied
  settings + failed readback, registration conflict after a privacy-releasing change,
  consent racing revocation, presentation driven by authoritative capture results, and
  the actual serialized interval identity reaching the real Python validator and
  capture owner.

**Evidence (Linux only; native Windows = owner acceptance, separate):** backend
**2432 = 2421 passed / 11 skipped / 0 failed**; desktop **395 = 390 passed / 1 failed
(`package-update-regression.test.ts` fail-closed without the native provisioning
environment) / 4 skipped** (incl. the cross-language integration harness, green);
vscode 15/15; `ruff check backend/` clean; `tsc --noEmit` clean.  Native microphone
acceptance is NOT executed here and no native results are invented.  Model token
streaming and the Electron key-release limitation remain explicitly outstanding.

---

## 2026-12-10 — Phase 5 P5-N14 focused pre-deployment corrections (review of d01bf10)

**One bounded corrective commit on top of `d01bf10d2be3dbc217fd6123a78743aa0c833095`, PR #40 (UNMERGED).**

- **Correction 1 (critical, `push-to-talk.ts`):** capture intervals are OWNED - exact
  interval identity on every event/state, a retained cancellable timeout bound to that
  identity (a stale timer is inert against a newer interval), disable/reconfigure/
  cancellation/revocation/shutdown terminate the interval AND propagate the
  cancellation to the backend, same-accelerator configuration is idempotent, and an
  invalid or conflicting replacement preserves the previous registration.  No
  key-release claims; the bounded toggle fallback is kept; no global hooks or
  keylogging; no new dependencies.
- **Correction 2 (critical, settings + consent):** `settings-transaction.ts` implements
  ONE serialized fail-closed authoritative settings operation: non-mutating validation,
  privacy releases first (`ptt.cancel` + `voice.mic.revoke`), `voice.config.set` with
  per-field `applied` evidence, field-by-field authoritative readback, explicit
  partial-failure/disconnection/conflict/mismatch handling, and rollback reported ONLY
  with evidence (`verified`/`unverified`).  Local state and actual shortcut
  registration change only after authoritative acceptance.  The mic-enable entry point
  refuses backend authorization when the local microphone-enable prerequisite is
  absent; the backend `mic_authorize`/`enable_microphone` path never opens the capture
  device (capture opens only at `ptt_press`); Electron's unconditional media denial and
  the trusted-IPC sender/focus/metadata-only restrictions are preserved.
- **Correction 3 (follow-up/wake):** `voice.config.set` drives the LIVE
  `FollowUpWindowManager` through a new `reconfigure()` (config and operating state
  update as one step; the current window closes and the new bounds apply from the next
  window); `voice.config.get` readback reflects actual operating state.  `resourcePolicy`
  is actually applied to the runtime configuration.  Follow-up and wake remain OFF for
  the next owner acceptance and never auto-activate; readiness 8.1 is rewritten to the
  exact 8-step owner sequence (output-only first; reviewed process-scoped sounddevice
  configuration; wake OFF + authoritative follow-up OFF; explicit PTT registration;
  mic setting + separate in-app consent; confirmed idle without capture; controlled
  PTT-only record/release/transcript/genuine local model response/speech/WAV cleanup;
  cancellation/disable/revocation/shutdown verification).
- **Correction 4 (`_fire_ack` + synthesis):** acknowledgment admission is now
  INDIVISIBLE with its enqueue relative to cancellation, operation replacement and
  arriving answers (an `_ack_claim` is set under the dispatch lock and re-checked inside
  `_speak`'s locked admission; every cancellation path clears it).  An ack never
  overwrites canonical presented text (`canonical=False`), never acquires follow-up
  capture authority (`open_follow_up=False` on its playback completion), and cannot
  delay the answer.  `piece[:max_pending_syntheses]` omission is fixed: ALL produced
  chunks drain in bounded batches (no omission or duplication beyond the queue bound),
  preserving receipt accounting, cancellation ownership and truthful device-failure
  reporting.
- **Correction 5 (evidence):** production-wiring regressions - 10 new backend tests
  (`test_phase5_p5n14_corrections.py`: deterministic ack-vs-Stop and ack-vs-answer
  race reproducers at the production `_speak` admission seam, ack canonical/follow-up
  independence, multi-chunk fallback piece beyond the queue bound, live follow-up
  manager + readback, resourcePolicy application, interval-identity evidence) and 12
  new desktop tests (`p5n14-corrections.test.ts`: owned interval identity, stale-timer
  inertness, disable/reconfigure/shutdown cancellation propagation, idempotent
  same-accelerator configuration, conflict preservation, fail-closed settings
  transaction: privacy-release ordering, refusal visibility, readback-mismatch
  rollback evidence, registration-conflict rollback, serialized concurrent settings
  operations).  All previously accepted tests are preserved unchanged.

**Evidence (Linux only; native Windows = owner acceptance, separate):** backend
**2429 = 2418 passed / 11 skipped / 0 failed**; desktop **388 = 383 passed / 1 failed
(`package-update-regression.test.ts` fail-closed without the native provisioning
environment) / 4 skipped**; `ruff check backend/` clean; `tsc --noEmit` clean.
Native microphone acceptance is NOT executed in this environment and no native results
are invented.  Model token streaming and the Electron key-release limitation remain
explicitly outstanding.

---


## Phase 5 Native Conversation, Responsiveness and Microphone Integration — WP1–WP7 (2026-12-07 UTC)

One coherent candidate on top of the accepted N04 baseline `5736346`, pushed
to PR #40 (not merged).  Microphone privacy, correct intent classification
and native reliability are prioritized; responsiveness changes are bounded
and independently testable.  The Dec 10 2026 native-accepted behaviours
(Qwen inference, Kokoro without overrides, full playback, Summon
visibility, health, interruption, canonical response preservation,
subsequent speech) are preserved.

**WP1 (P5-N06/N07) intent + presentation.**  The owner-reported
misclassification ("Aether, explain the difference between artificial
intelligence and human intelligence in approximately 100 words." answered
with the capability-unavailable chain and `request failed (empty_response)`)
was REPRODUCED first as a defect family: the exact quote classified
correctly at baseline, but a variant battery pinned the brittle substring
class ("what is"->STATUS, "open" inside prose->OPEN_REGISTERED_FOLDER,
"review" in "the review process"->CODE_INSPECTION, "help me understand"->HELP).
The classifier now matches bounded command markers ONLY in command position
(after natural address/politeness prefixes), with collocation carve-outs
("open a discussion", "open source") and question/explanation heads
(explain/compare/tell me/what/why/how...) routing to conversation; "what
is"->STATUS is dropped.  Effectful requests still clarify (never
auto-authorized); injection refusal, spoken-confirmation refusal and
ambiguity handling are unchanged.  Non-model responses (deterministic
fallback, status/help, clarifications, refusals, capability refusals) now
carry ONE canonical response - `TextSubmission.response` is exactly the
substantive content its speech job speaks - so display and speech can never
disagree and the desktop envelope never arrives empty; refusals speak the
canonical refusal.  A spoken clarification prompt returns the lifecycle to
CLARIFICATION_REQUIRED (it previously only stayed there because the
prompt's speech crashed on an illegal transition).

**WP2 (P5-N08/N12/N13).**  A deliberate Stop aborting the active device
write is now verified INTENTIONAL cancellation: the chunk retires
STOPPED/INTERRUPTED with reason `aborted by intentional stop` (added to
`_PLAYBACK_CANCEL_REASONS`) without raising `PlaybackError`; genuine
unexpected device failures keep the `failed`/`playback_error` outcome.
Stale settlement state is cleared at admission of a new operation and
stale updates from older operations never paint (`isStalePresentation`).
The startup readiness race is handled by a bounded (2 s) readiness wait for
still-authenticating sessions only - authenticated channel enforcement,
shutdown/exit-terminal fast-fail and the exact failure string are unchanged.

**WP3 (P5-N09).**  Speech-only pronunciation normalization: "AI" renders
"A. I." (was "A I"), common technical acronyms added, and a bounded
owner-configurable vocabulary (<=32 entries, `PersonalityConfig.pronunciation`
+ `voice.config` `pronunciation` key) overrides built-ins.  Displayed
answers, code, documents and receipts keep the canonical text; meaning is
never changed; Kokoro assets and the `af_sarah` default are untouched.

**WP4 (P5-N10).**  Deterministic contextual acknowledgments ("Of course,
Sir. Let me explain that for you." etc.) from bounded phrase families keyed
by request shape with rotation and varied address - pure phrase
bookkeeping, never model inference, no caching.  The visual ack returns in
the submit envelope synchronously (<200 ms measured); the audible ack is
armed at 700 ms for the EXACT operation only and is skipped for fast
responses (the arriving answer disarms it), cancelled by Stop, new request,
session replacement, shutdown, quiet mode and DND.  Phrases claim no
research, files, execution, approval or completed work.

**WP5 (P5-N11).**  Sentence-level incremental synthesis and playback with
bounded buffers: exact sentence partition (nothing duplicated or omitted),
natural boundaries (acronyms like "A. I." never split), first audio starts
after the first sentence instead of the complete synthesis (Linux
measurement evidence only - no native performance claims), cancellation
between sentences synthesizes nothing further, and a mid-stream synthesis
failure falls back to ONE complete stream of the remaining text.  Per-chunk
receipt accounting, immediate interruption and the canonical final text
are unchanged.  Model TOKEN streaming is an EXPLICIT REMAINING BLOCKER
(the verified model port is a single full-text `generate_text` await); the
acknowledgment layer covers the perceived-latency gap without weakening
the architecture.

**WP6 (P5-N14).**  Settings-to-runtime integration completed: the
`desktop:voice-settings` flow now performs the ACTUAL push-to-talk
registration (honest conflict reporting, previous binding preserved) and
the authoritative backend `voice.config.set` with readback; success is
displayed ONLY when the runtime accepted the change (a refusal reverts the
view with a bounded reason).  `followUpEnabled` now defaults to OFF
(backend `VoiceConfig.follow_up_enabled=False` and desktop default) for the
consented PTT-only acceptance; microphone/wake stay off by default.  The
PTT manager gets a bounded 30 s capture timeout (missed-release safety
valve; no genuine key-release semantics are claimed from Electron global
shortcuts).  Capture remains deny-all at the Electron media layer and only
within explicitly authorized PTT intervals.  The native PTT-only acceptance
procedure is documented in `docs/engineering/PHASE5_PARTB_RUNTIME_READINESS.md`
section 8.1.

**WP7.**  Section 7 records the NEW explicit successor baseline pair
(`p5b-2026-12-10-5736346`, approved `2b2239f832528ada08c882640e77161936607f0896f6d0dae047fd9de9396710`,
proposal `4df615a30b473afae8372861b07d16716e470b8960ff36351ec569ba08eba774`)
with the mechanism unchanged and the previous pair preserved as history;
no dependency reinstall, model download, manifest edit or overwritten
approval.

Evidence at this candidate (Linux workspace; native Windows execution
remains the owner's acceptance step and is reported SEPARATELY): backend
2419 tests = 2408 passed / 11 skipped (Windows/env-gated) / 0 failed /
0 errors (30 new focused regressions: 9 intent/recognition, 6
acknowledgements, 5 sentence synthesis, 6 pronunciation, 2 intentional-
stop, plus 2 extended existing); apps/desktop 376 tests = 371 passed /
1 failed (`package-update-regression.test.ts`, the known fail-closed
native path) / 4 skipped (native-unexecuted); apps/vscode-extension 15/15
passed; ruff and tsc clean.  Native-unexecuted on this machine: the
package-update regression suite (fails closed without the Windows
provisioned runtime), the PowerShell wrapper engine layers, the section 8
conversational acceptance and the section 8.1 PTT-only acceptance.


## Focused N04 Corrections — speech outcome truthfulness (2026-12-07 UTC)

Independent review of candidate `f8f13a4` reproduced three N04 defects;
corrected in one narrow commit on PR #40 (not merged).  The reviewed Kokoro
default-voice correction, Summon presentation correction and explicit
successor baseline paths are PRESERVED untouched.  **1. False successful
playback outcome:** `VoiceService._play_next_chunks` no longer equates an
exhausted queue with successful playback - the terminal job outcome is
derived from the exact job's chunk identities and the sinks' ACTUAL
receipts, and drained/completed requires DRAINED receipts with complete
frame accounting for every chunk.  Interrupted, failed, stale, discarded,
empty (`no_audio_produced`) or partially played (`playback_incomplete`)
output is never successful completion; cancelled queued workers
(`StageJobCancelled`/dropped futures) and unexpected worker exceptions get
honest terminal outcomes (bounded `scheduling_failed`, raw exception text
never leaked).  Negative regressions cover interrupted receipts, failed
receipts, partial frame accounting, zero chunks, cancellation during
playback, cancelled queued workers and crashing workers.  **2. Intermediate
progress:** the collector EMITS every changed intermediate speech state
(scheduled/synthesizing/playing/...) while the completed canonical text
stays visible, and renders the honest local terminal `unobserved` outcome
when the speech observation deadline expires (never a stale pending
stage).  **3. Stop preserves completed text:** the ambient Stop handler
writes ONLY the separate settlement line (bound to the exact operation via
the settlement's `operationId`); a cancellation never erases a completed
answer, and cancellation is never inferred from a bare local request.

Evidence at this correction candidate (Linux workspace; native Windows
execution remains the owner's acceptance step): backend/tests 2389 tests =
2378 passed / 11 skipped / 0 failed / 0 errors (includes 7 focused
negative regressions); apps/desktop 373 tests = 368 passed / 1 failed
(`package-update-regression.test.ts`, the known fail-closed native path) /
4 skipped (native-unexecuted: CPython 3.12.10 prerequisite, backend
observation-id bridge test, P0-1 + P5-N05 wrapper engine layers);
apps/vscode-extension 15/15 passed; provisioning sequence demo 174/174
passed; ruff and tsc clean.


## Native Speech Integration Corrections — P5-N01…P5-N05 (2026-12-07 UTC)

Five native acceptance findings against candidate `fd796a9` corrected in one
narrow commit on PR #40 (not merged). **P5-N01 (Summon visibility):**
`AmbientShell.present()` + `summon()` = `setIgnoreMouseEvents(false)` ->
`present()` (input enable BEFORE presentation); the `createAmbientShell`
factory presents via a transient raise sequence
(`setAlwaysOnTop(true)` -> `show()` -> `moveTop()` -> `focus()` ->
`setAlwaysOnTop(false)`) with no permanent always-on-top and no unsolicited
focus stealing; the tray `voice:summon` command no longer calls
`mainWindow.show()` - the payload remains authoritative. **P5-N02 (runtime
health):** one validated backend/IPC/renderer contract
`{component,state,kind,reason,detail}` (state AVAILABLE|UNAVAILABLE|
DEGRADED|STOPPED|FAULTED; kind microphone|runtime|audio_output|capability)
with bounded refresh/retry; microphone-intentionally-disabled, component
unavailability, active runtime failure and audio-output health are distinct
presentations; nothing infers successful synthesis from asset verification.
**P5-N03 (Kokoro default voice):** `resolve_kokoro_voice_id()` resolves the
engine-specific placeholder to the tested initial default `af_sarah` at the
configuration boundary (TTS construction + production module); explicit
valid selections are preserved; unavailable explicit selections fail honestly
(`TtsError`, component `tts.kokoro`, detail `voice:<id>`) with no silent
substitution and no weakened asset verification. **P5-N04 (honest
speech/progress):** `speak_presented` returns a job identity; per-job speech
outcome states (`not_scheduled|scheduled|synthesizing|playing|drained|
discarded|failed` x `none|pending|completed|failed|cancelled`) with bounded
sanitized failure detail (<=128 chars, no prompts/credentials/diagnostics);
text completion is independent of speech completion - completed text is never
withdrawn on speech failure and a drained receipt claims only "device stream
drained (software receipt; audibility not verified)"; exact-operation
ownership, generation checks, cancellation and stale-result protections are
preserved. **P5-N05 (successor deployment baseline):** the wrapper's
successor baseline binds the immediately PRECEDING approved package through
explicit `-BaselineApprovedInventory`/`-BaselineProposalInventory` paths
(both-or-neither, existence-checked, resolved) with separate exact digest
bindings; `manifests/inventory.revised.*` remains the fallback for the first
successor only; backups/recovery bind the preceding approved package; every
prior approval/proposal/backup/staged-wheel/diagnostic record is preserved
byte-identical and no approval is ever copied over earlier manifests.
Consecutive successor transactions are tested end to end through the actual
deployment argument path (`test_successor_update.py`, engine-level) plus
wrapper structural and native-engine layers
(`powershell-wrapper-args.test.ts`).

Evidence at this candidate (this workspace is Linux - native Windows
execution remains the owner's acceptance step): backend/tests 2382 tests =
2370 passed / 12 skipped / 0 failed / 0 errors; apps/desktop 367 tests =
362 passed / 1 failed (`package-update-regression.test.ts`, the known
fail-closed native path requiring the owner's pinned CPython 3.12.10) /
4 skipped (native-unexecuted: CPython 3.12.10 prerequisite, backend
observation-id bridge test, P0-1 + P5-N05 wrapper engine layers);
apps/vscode-extension 15/15 passed; provisioning sequence demo 174/174
passed; ruff and tsc clean.  The native integrated conversational acceptance
procedure (genuine Qwen displayed in Summon and dynamically spoken through
Kokoro without diagnostic overrides) is documented in
docs/engineering/PHASE5_PARTB_RUNTIME_READINESS.md section 8; the corrected
standard-user successor deployment procedure with distinct authorization
boundaries is section 7.


## Focused Independent Review Corrections — P0-1/P0-2/P0-3/P1-1/P1-2 (2026-12-07 UTC)

Five focused findings against candidate `e959e84` corrected, one narrow
commit on PR #40 (not merged). **P0-1:** successor transactions now carry
SEPARATE digest roles end to end — `-ExpectedBaselineProposalDigest`
(sha256 of the preceding `inventory.revised.proposed.json`) feeds
`--expected-proposal-digest` in stage/apply/verify/approve/recover while
`-ProposalDigest` (the NEW successor proposal) feeds `--proposal-digest`
at approve only; the first-update behaviour is byte-preserved.
`_verify_baseline` re-checks the strict schema-specific approval metadata
(original schema: exactly `approved_utc` + `proposal_digest`; revised:
exactly five fields) plus the exact provenance bindings (baseline approval,
source commit, wheel sha256) with negative regressions in
`test_successor_update.py`; wrapper argument construction is verified per
mode by `tests/powershell-wrapper-args.test.ts` (structural bindings
executed everywhere; the real-engine layer executes under any PowerShell
host with a stub argv log and is skip-labelled native-unexecuted where no
PowerShell host exists). **P0-2/P0-3/P1-1:** `conversation-operation.ts`
corrected — cancellation survives acknowledgement and cancels the exact
operation over the authenticated channel; `finish()` gates on exact
ownership; superseded return values are never published (presentation seam
`summonReply`/`shouldBroadcastSummon`); after every async boundary exact
ownership is revalidated (the deferred-poll regression); at the safety
deadline the exact operation is cancelled first and ownership is retained
until the operation is cancelled or its settlement is honestly accounted
for; the approved bounded failure-code vocabulary propagates with no raw
stderr/prompt/credential strings (end-to-end desktop + native harness
coverage). **P1-2:** runtime identity parsing rejects over-limit output
(no silent truncation-then-accept), rejects malformed identity-bearing
lines and contradictory identities, while preserving SHA-256 identity
matching, the probe exit-code gate, exact build matching, Windows Job
Object enforcement and the b13071 owner match. Native acceptance harness
and its documented procedure now exercise real conversational submission
(`voice.request.submit`) and bounded terminal result collection
(`voice.conversation.result`) — not only configuration reads and ping.
Evidence: backend 2,371 collected → 2,359 passed + 12 skipped, 0 failed
(exit 0); desktop 345 tests → 341 passed + 3 skipped with the native
acceptance harness failing CLOSED by design on this Linux host (requires
the provisioned Python 3.12 interpreter via `AETHER_DEV_PYTHON`;
unexecuted-native, never a silent pass); provisioning sequence demo 174
checks; successor update sequence + negative regressions pass; ruff,
compileall and desktop typecheck clean.

## Phase 5 Part B — Real Voice Runtime and Owner Acceptance Readiness (2026-12-07 UTC)

Consolidated Part B deliverable published:
`docs/engineering/PHASE5_PARTB_RUNTIME_READINESS.md` over main baseline
`6ae96576` (PR #39 merged). WP1 audit: all adapters real (whisper.cpp CLI
batch, kokoro-onnx, sounddevice, onnxruntime Silero VAD, optional
openWakeWord; Piper unshipped); configuration is the documented fail-closed
env contract. WP2 inventory: published PyPI/GitHub digests recorded for
sounddevice 0.5.6, kokoro-onnx 0.6.1, onnxruntime 1.32.0 (cp312),
openwakeword 0.6.0, llama.cpp b13071 win-cuda-12.4 (+cudart), whisper.cpp
b5907 win binaries (v1.9.6 tag ships no binaries); HuggingFace assets
(Qwen3.5-4B Q4_K_M, Kokoro-82M + voices, whisper ggml models, Silero ONNX)
remain explicit owner-review prerequisites with verification commands — no
hashes invented, no binaries approved, nothing auto-downloaded. WP3: the
documented submission-registry retention issue is RESOLVED — settled entries
are removed at coroutine settlement on every exit path (bounded by live
work; cancellation retains ownership until demonstrated completion),
demonstrated by `test_submission_registry_is_bounded_by_live_work_only`;
launch path, mic consent binding, 0600 ephemeral-WAV deletion, and Stop
controls verified in source. Gates: settlement suite 21/21 × 3 exit 0;
backend 2315/0/0/12 exit 0; ruff clean; mypy `aether` 195 files clean. WP4
owner PowerShell runbook (10 steps, push-to-talk first) and WP5 speech
acceptance protocol (measured vs targets) are in the report. Scope closed:
runtime-readiness deliverable + the one code blocker fix only.

## Phase 5 Part B — Executable Provisioning Closure (2026-12-07 UTC)

Closes the independent-review blockers over PR #40 baseline `3e9ac5e`.
Launch configuration corrected at the typed desktop boundary: exact
`AETHER_VOICE_*_PATH` names, Kokoro runtime path/manifest/pin (executing
`kokoro_onnx` module identity bound), `AETHER_CODING_MODEL_MANIFEST_SHA256`,
and typed validated GPU/context numerics (0-256 / 512-4096 / 1-512) with
restricted-launch exclusion preserved and tested. Reproducible dependency
provisioning: `scripts/phase5-win-py312.lock` (16 hash-pinned wheels incl.
phonemizer GPL-3.0+ / espeak-ng GPL-3.0 licensing closure) installed only via
`--require-hashes` into a separate runtime venv under
`D:\AETHER-Phase5-Runtimes` (regression venv preserved); Electron 44.11.5
win32-x64 identity `2938040e...c8af` with the one-time `npm ci` procedure.
`scripts/Prepare-AetherPhase5Runtimes.ps1` validates reviewed bytes, extracts
into fresh bounded directories, verifies DLL inventories, measures extracted
executable identities, emits schema-valid manifests (Qwen fields explicitly
PENDING), and separates manifest generation from `-ApprovePins` owner
approval. Native privacy: dedicated ACL-verified private WAV directory
(`AETHER_VOICE_STT_TMPDIR`; chmod is not ACL enforcement on Windows) with
exact per-file cleanup and no wildcard deletion. Registry: admission bounds
now count unsettled live work including cancelled-but-unterminated
operations; pre-start cancellations dispatch zero inference work. Kokoro
asset correction: `kokoro-v1.0.onnx` + `voices-v1.0.bin` (tag
model-files-v1.1) together — no separate npz asset. Output-only first
response documented from source evidence (no automatic startup greeting;
typed ambient input drives the real authenticated synthesis path).
Gates: backend 2320/0/0/12 exit 0; settlement+STT suites 3x exit 0; ruff
clean; mypy aether 195 files clean; desktop lint/typecheck clean and
290/0/2. Remaining prerequisites are owner-side only.

## 2026-12-08 — Phase 5 Part B final native provisioning closure (PR #40)

- `local_install_path` contract resolved (`model_root / local_install_path / filename`): templates corrected to `qwen35-4b-q4_k_m`; Qwen identity ESTABLISHED (ggml-org/Qwen3.5-4B-GGUF artifact revision `8d43d974...`, `Qwen3.5-4B-Q4_K_M.gguf` 3 032 091 584 bytes, SHA-256 `217002fa...89c14`; owner-verified copy reused read-only from `D:\A.E.T.H.E.R`).
- Dependency closure v2 `scripts/phase5-win-py312.lock`: `uv export --locked` (backend uv.lock, 32 hash blocks) merged with the 13 reviewed voice wheels and the controlled hatchling build closure — ZERO version/hash conflicts; installs always `--require-hashes`.
- `scripts/phase5_provision.py`: executed provisioning trust core (verify-source / check-destination / place-asset / emit-manifests / validate-manifest / build-inventory / verify-proposal / approve). `scripts/tests/provisioning_sequence_demo.py` executed under Linux: **27/27** — full prepare -> proposal -> approval sequence plus refusal of modified assets, modified manifests, drifted dependency identities, wrong proposal digests, reparse points (incl. inside layouts) and pre-populated destinations.
- `scripts/Prepare-AetherPhase5Runtimes.ps1` rewritten as the Windows orchestrator over that core: genuine Prepare / VerifyProposal / Approve modes (approval consumes + re-verifies only), independently-embedded Qwen identity verified at source AND destination, PS 5.1-safe syntax, fresh bounded archive placement with executable/DLL verification, `models\qwen35-4b-q4_k_m` creation, fresh SID-ACL private STT directory, manifest emission validated against the actual backend Pydantic schemas, immutable `inventory.proposed.json` + digest-bound `inventory.json`.
- `backend/aether/voice/audio/stt.py`: Windows privacy is now exact-SID based (current user + S-1-5-18 + S-1-5-32-544; owner + complete ACE set + disabled inheritance + reparse refusal via the security API — no localized icacls text parsing, no name-suffix matching); POSIX refusal strengthened to include symlinks; ephemeral WAVs are recorded as owned temporary resources and deleted by exact path.
- Gates (actually executed under Linux): backend pytest **2308 passed / 12 skipped / 0 failed** exit 0, ruff clean, mypy `aether` 195 clean; desktop **290 passed / 0 failed / 2 skipped**.
- Owner commands for preparation, independent verification, separate approval, output-only launch, consented mic procedure and cleanup verification: `docs/engineering/PHASE5_PARTB_RUNTIME_READINESS.md` §E. Windows PowerShell execution, ACL acceptance and native runtime acceptance were NOT performed from this Linux environment.

## 2026-12-08 — Phase 5 Part B provisioning integration defects (PR #40, over fe07b6f)

Independent review defects corrected, one bounded change:
1. Kokoro shared destination: `place-assets` ONE bounded placement transaction for several independently verified assets (both Kokoro files land in their final shared `kokoro/` directory; the two llama.cpp archives share `llama.cpp/` the same way); pre-populated destinations and reparse points still refused; every copied file re-verified at its destination. The old two-call failure is reproduced in the demonstration as a refusal case.
2. Windows PowerShell 5.1 UTF-8 BOM: core reads every JSON input with a BOM-tolerant reader (`utf-8-sig`); the orchestrator writes its plan BOM-free (`UTF8Encoding($false)`); a BOM-containing plan is demonstrated accepted.
3. Manifest schema validation now runs under the provisioned RUNTIME interpreter (aether + pydantic) via `Invoke-Core -Interpreter $venvPython`; a bare interpreter is refused fail-closed (demonstrated).
4. Windows ACL integration: SID translation via `GetOwner`/`GetAccessRules` with `SecurityIdentifier` (never account-name text); the Python side already verifies the complete protected DACL + actual owner via the security API. No Windows acceptance is claimed from mocked results.
5. Exact installed inventory: verify/approve now enforce complete file-set equality (unexpected additional files refused) and refuse directory reparse points (traversal redirects); excluded download caches are recorded in the inventory itself (`skip_dirs`); the runtime venv and the final Electron identity (`manifests/electron.identity.json`) are bound into the reviewed proposal.
6. Launch architecture corrected: Electron starts its own authenticated backend child (private stdin bootstrap) with the reviewed interpreter (`-P -I -B -u -m aether.channel.service`); the manual standalone backend command and `AETHER_WS_URL` are removed from the owner instructions; launch uses the actual built entry `dist-electron/electron/main.js` and the reviewed `electron.exe` (no `npx`, no unreviewed lifecycle); ordinary launches isolate Electron userData via `--user-data-dir` (new `desktop-profile.ts` + focused tests) and backend storage via `AETHER_FIXTURE_DB`; first launch keeps `AETHER_VOICE_MIC=disabled`/`WAKE=disabled`; the mic-enabled launch uses `AETHER_VOICE_MIC=sounddevice` (never `enabled`) followed by explicit UI consent; shutdown runs through Electron's owned child-process lifecycle.
7. Executed demonstration extended to the production operation order and destination layout (55/55): both Kokoro files in the shared directory, BOM'd plan, runtime-interpreter validation, additional-file drift refusal, directory reparse refusal, separate prepare/verify/approve stages, and the actual Electron launch contract checked against the real sources.
Gates (executed under Linux): backend pytest 2308 passed / 12 skipped / 0 failed, ruff clean, mypy `aether` 195 clean; desktop 295 passed / 0 failed / 1 skipped (typecheck + lint clean).

## 2026-12-08 — Phase 5 Part B Windows PowerShell transport correction (PR #40, over 4ff9400)

Owner Windows evidence (PowerShell 5.1.26100.9818): script syntax PASS, CPython 3.12.10 PASS, Node 22.22.3/npm 10.9.8 PASS, desktop builds EXIT 0; JSON argument transport FAILED - PS 5.1 native argument passing strips embedded double quotes (JSON in argv arrives mangled). Corrected, one minimal change:
1. `phase5_provision.py place-assets` gains `--assets-file`: bounded (64 KiB / 32 assets), BOM-tolerant UTF-8 JSON array input; the file path must be a plain file (reparse refusal); strict structure validation (source/sha256/size only); all existing source/destination identity checks preserved. `--assets-json` retained for tests.
2. Prepare-AetherPhase5Runtimes.ps1: all asset plans (llama, whisper, ggml, kokoro) now travel as BOM-free UTF-8 JSON ARRAY files written via `ConvertTo-Json -InputObject` + `UTF8Encoding($false)`, referenced by absolute path (`--assets-file`); JSON never enters argv.
3. The inline `python -c` import proof is replaced by the reviewed `import-proof` trust-core subcommand run under `-P -I -B -u`; the subcommand refuses to run unless those exact flags are active. No inline code strings remain in the orchestrator (remaining native invocations are quote-free tokens/paths).
4. Demonstration extended to the exact production llama, Whisper and Kokoro placement groups via the file transport: **66/66 checks passed** (incl. legacy `--assets-json` parity, seven assets-file input refusals, import-proof positive/negative/flag-refusal).
Gates (focused, actually executed under Linux): demo 66/66; ruff clean on both scripts; PS 5.1 scans clean (no ambiguous colon interpolation, no quote artifacts). Full backend/desktop suites unchanged by this transport-only correction (prior green gates preserved as evidence; desktop build by owner preserved).

## 2026-12-08 — Phase 5 Part B Windows archive layout + preparation resume (PR #40, over def1f1e)

Owner Windows evidence: all seven asset placements + Qwen copy PASS; preparation refused at executable location verification because the reviewed official whisper-blas-bin-x64.zip keeps its nested Release/ layout. Corrected (minimal):
1. Whisper executable/DLL/manifest/env paths now use the actual reviewed location `whisper.cpp\Release\whisper-cli.exe` (manifest identity `Release/whisper-cli.exe`, AETHER_VOICE_STT_RUNTIME_PATH via the same variable); explicit reviewed DLL set verified beside it (whisper.dll, ggml.dll, ggml-base.dll, libopenblas.dll, SDL2.dll); the official archive layout is preserved (never flattened) and mirrored by the demonstration's mock archive.
2. New `-Mode ResumePreparation`: evidence-backed continuation when placement already succeeded - refuses if any inventory artifact exists, independently re-verifies archives and models, compares the COMPLETE already-extracted llama.cpp/Whisper file sets, sizes and SHA-256 hashes against the verified ZIP entries (new `verify-extraction` trust-core subcommand; refuses missing, unexpected, drifted and reparse-point content), verifies the copied model assets and Qwen destination, then continues with dependency installation, import proof, ACL preparation, manifest validation, Electron extraction and proposed inventory generation. Ordinary Prepare keeps full freshness requirements.
3. Demonstration extended: nested Release/ layout, resume gates, exact archive-to-installed-set verification with changed/missing/unexpected/reparse refusals, and a resume scenario that reaches proposed inventory generation without re-extraction: **80/80 checks passed**.
Gates (focused, actually executed under Linux): demo 80/80; ruff clean on both scripts; PS 5.1 scans clean. No unrelated suites repeated; CPython not rebuilt.


## 2026-12-08 — Phase 5 Part B desktop IPC integration correction (PR #40, over 05572f8)

Owner preparation evidence: preparation PASSED (deps, backend install + import proof, 6 manifests schema-validated, 7831-entry inventory verified, 73 Electron files verified; proposal SHA256 `68d23f0f721ade87b76986196dc6490349963d6f668b5f6898dc5e17235da0d2`).

Source review defect (corrected): `main.ts` routed the shared voice/ambient IPC surface channel-first: `ambientMayUse(channel)` decided the branch, and the ambient branch validated senders against `RENDERER_FILE` (index.html) although the ambient window loads `AMBIENT_FILE` (ambient.html). `security.ts` `isTrustedSender` requires the exact `pathToFileURL(expectedFile).href` of the file the window actually loads, so ALL legitimate ambient requests were refused (the ambient UI's typed/summon submit), and dashboard senders of ambient-listed channels were refused by the ambient branch.

Correction (desktop-only; no backend, manifest, dependency or provisioning change):
1. `security.ts`: new `verifyRoleSpecificSender` — role-specific sender validation admitting each surface ONLY on its own exact identity (its window's WebContents, main frame, and the exact file URL it loads): the ambient surface on `AMBIENT_FILE`, restricted to the ambient allowlist (`ambientMayUse` — never approval/grant/execution authority; no focus requirement, matching the existing N1 tests that prove read-only trusted identity runs before first focus); the dashboard on `RENDERER_FILE` with the existing focus class (read-only identity-only, effectful/privileged focus-bound). An ambient WebContents presenting a wrong URL/frame is refused AS an ambient violation and never falls through to the dashboard class. Unknown channels and every inexact sender stay fail-closed (deny-by-default).
2. `main.ts`: the `createVoiceDesktop` `validateInvoke` seam routes through `verifyRoleSpecificSender` with the exact identities (`AMBIENT_FILE` ambient, `RENDERER_FILE` dashboard); metadata-only gates extracted to `validateMetadataGates`, applied to dashboard-class calls as before. All existing IPC channel restrictions (`READ_ONLY_IPC_CHANNELS`, `AMBIENT_READONLY_CHANNELS`/`AMBIENT_COMMAND_CHANNELS`), exact WebContents/frame checks, approval boundaries and deny-by-default policies preserved.
3. `voice-summon.ts` (new): the typed/summon submission extracted as the pure `performSummonSubmit` seam (same pattern as `voice-stop.ts`); `voice-desktop.ts` `desktop:voice-summon-submit` runs it — the typed request still enters the REAL authenticated backend request path `voice.request.submit` (`{text, source:'summon'}`) over the trusted channel, then polls the bounded operation registry.
4. New tests (existing tests untouched): `ipc-role-routing.test.ts` (real ambient routing, real dashboard routing + focus class, wrong URL, wrong sender, wrong frame, destroyed window/sender, unauthorized/privileged/unknown channels, cross-role refusals with role-naming failures); `voice-summon.test.ts` (typed text reaches `voice.request.submit` with `source: summon`, 2000-char bound, empty/non-string input never reaches the backend, pending model response completed via `voice.conversation.result`, poll failure leaves the deterministic response authoritative and unmodified).

Gates (focused, actually executed under Linux): desktop suite `npx tsx --test --test-concurrency=1 tests/*.test.ts` = 309 run / 308 passed / 1 skipped / 0 failed; `npm run lint` exit 0 (`--max-warnings 0`); `npx tsc --noEmit` exit 0; `npm run build` exit 0. Windows acceptance remains with the owner; no Windows execution claimed from Linux.


## 2026-12-08 — PR #40 correction: authenticated session survives Summon voice-settings reads (over 72ebaf6)

**Native evidence:** Electron authenticated, GUI ping succeeded; opening Summon was followed by "Backend channel failed closed", Task Pulse unavailable, both observed Python processes disappearing before typed submission. Confirmed defect: the ambient refresh reads notification state, which calls `voice.config.get` before `voice.task.pulse`; `VoiceBridge.config_get` returns `followUpWindowSeconds` from `VoiceConfig` (Python float `6.0`); the production Python canonical serializer emits `6.0` while the production TypeScript parser reserializes the parsed number as `6` and rejects the frame as non-canonical; the notification handler catches the rejection and the next request finds an offline session (fail closed).

**1. Reproduction on parent `72ebaf6` (real BackendClient + real Python channel service, ordinary isolated test launch, mic/wake disabled, disposable fixture DB, no model weights/inference/audio hardware/owner storage)** — new `apps/desktop/tests/voice-config.interop.test.ts`: authenticate -> ping -> `voice.config.get` (defaults) -> `voice.task.pulse` -> ping again on ONE session. Result on parent: 1 passed / 2 failed. First failing operation: **`voice.config.get (defaults)` -> "backend sent an invalid or non-canonical envelope"** (also `voice.config.set (whole 5)` fails identically; the fractional 0.5 round-trip already passed on parent — only whole-number floats diverge).

**2. Correction (smallest, Python voice configuration response boundary only):** `backend/aether/channel/voice_bridge.py` gains `VoiceBridge._follow_up_wire_value` — the response boundary emits a JSON integer for a whole-number follow-up duration (`6.0` -> `6`) and preserves supported fractional durations (`0.5` -> `0.5`). Applied to the `config_get` value AND the `config_set` acknowledgement. Internal duration semantics stay floating-point (`float(window)` storage unchanged); range/type validation unchanged (0.5-60 bounds, `invalid_follow_up_window` refusals; explicit JSON null remains a preserved no-op). No protocol change: canonical-byte, MAC, sequence, replay, session and sender checks untouched (`protocol.py` unmodified); production timeouts and fail-closed behavior untouched (`backend-client.ts` unmodified). The separate voice-settings sender refusal remains OPEN and out of scope.

**3. Proof:** new `backend/tests/test_voice_config_wire_boundary.py` (11 tests): default read emits JSON integer 6 on the canonical wire (internal 6.0 float preserved); whole set ack + readback emit integers; fractional 0.5 preserved; existing range/type validation unchanged; production-TypeScript canonical round-trip (JS whole-float number semantics) accepted for 6/5/0.5/59.25. Interop tests prove the default read, Task Pulse and the final ping all succeed on the ORIGINAL authenticated session, and set/readback for whole (5) and fractional (0.5) values on one session. **Revert experiment executed:** restoring the parent's `voice_bridge.py` reproduces the default-case failure exactly (`operation voice.config.get (defaults) failed: backend sent an invalid or non-canonical envelope`; whole-value set also fails; boundary default-case test fails), and restoring the correction returns both suites to green. Applicable existing protocol rejection tests retained unmodified and passing.

**4. Scope:** only `voice_bridge.py` modified + two NEW test files. No inference, TTS, Bluetooth, manifest, installation, runtime-authority or PR-merge changes.

**Executed gates (Linux, rebuilt dev CPython 3.12.10):** backend `pytest backend/tests -p no:warnings` = **2319 passed / 12 skipped / 0 failed** (11 new); `ruff check` exit 0; `mypy aether` exit 0 (195 files); desktop `npx tsx --test --test-concurrency=1 tests/*.test.ts` = **312 run / 311 passed / 1 skipped / 0 failed** (3 new); `npm run lint` exit 0; `npx tsc --noEmit` exit 0; `npm run build` exit 0. Environment note (honesty): the sandbox toolchain was rebuilt after a workspace restore (CPython 3.12.10, OpenSSL 3.0.15, SQLite 3.38.2); the first full-suite run showed 2 unrelated Phase 3 FTS5 failures traced to the rebuilt sqlite lacking FTS5 — the toolchain was corrected (FTS5 enabled) and the full suites re-run to the numbers above. No Windows execution claimed from Linux.

**Windows consumption (identification only — the owner's installation and approved inventory are NOT altered here):** the corrected component is the installed **`aether` backend package** in the provisioned runtime venv — `D:\AETHER-Phase5-Runtimes\py312\Lib\site-packages\aether\channel\voice_bridge.py` (installed from `backend/` by `pip install --no-deps --no-build-isolation` under `D:\AETHER-Phase5-Runtimes\py312\Scripts\python.exe`). Consuming the fix requires updating that installed package through the established controlled procedure and re-verifying the inventory afterwards; no runtime asset (llama.cpp, Whisper, ggml-small, Kokoro, Qwen, Electron) is affected. Native acceptance remains pending independent review and owner verification.


## 2026-12-08 — Phase 5 Part B controlled backend package update (PR #40, over 2a34e30)

Owner Windows evidence (isolated production BackendClient diagnostic vs the 72ebaf6 install): PREFLIGHT=PASS, backend ready (STARTUP_MS=707), PING ok, CHILD_EXIT_CODE=0, STOP_METHOD=normal_exit, STDERR_BYTES=0; installed voice_bridge.py SHA-256 2BD947F87BBF2065E764A19FFCF0A40D7C0390A10530AC13102B7C619E7DD796, CORRECTION_PRESENT=False. Initial authenticated backend startup proven on Windows.

Implemented a narrowly scoped, OFFLINE, controlled procedure for updating only the installed aether-os backend package from the reviewed corrected source (2a34e30's voice_bridge.py response-boundary fix), over the approved runtime root (7,831-file inventory; original proposal 68d23f0f...; original env.proposed.ps1 6b558725...). The existing Prepare/Resume/VerifyProposal/Approve protections are NOT bypassed; the original proposal and approval artifacts are read-only inputs and are preserved byte-identical.

Trust core (scripts/phase5_provision.py): new subcommands stage-package-update (original approval binding + runtime integrity + installed-package identity + exact reviewed source identity via clean git commit + offline wheel content verification against the reviewed source bytes, then an immutable staged record), apply-package-update (owner-authorized: bounded immutable backup of the package area, controlled wheel install, complete post-update reconciliation against the ORIGINAL approved inventory refusing any unrelated change, explicit accounting of env.ps1 (content-hashed) and the exact dev-storage subtree (presence/size only - private database contents never read), and a separately identified revised inventory proposal schema aether.phase5.inventory-revised/1 binding the new package, wheel, source commit, unchanged runtime assets and reviewed configuration), verify-package-update (independent zero-write re-verification printing the revised digest), approve-package-update (digest-bound revised approval; the original inventory is never made to approve new bytes), recover-package-update (bounded backup restoration + reconciliation vs the original approved baseline). import-proof gained --expect-attr (module:attr, dotted paths) for the corrected-module proof under the isolated flags.

Orchestrator (Prepare-AetherPhase5Runtimes.ps1): new modes StagePackageUpdate / ApplyPackageUpdate / VerifyPackageUpdate / ApprovePackageUpdate / RecoverPackageUpdate separated by authorization boundary; offline wheel build via the runtime venv pip with --no-deps --no-build-isolation --no-index --no-cache-dir (pinned build dependencies only; no network, no resolution, no isolation downloads); owned-application-process absence check (electron/llama-server/whisper-cli and aether.channel.service processes) before staging/apply/recovery. PS 5.1 scans clean.

Native regression (apps/desktop/tests/package-update-regression.test.ts, new): ONE focused operation through the PRODUCTION BackendClient and resolveBackendLaunchSpec - authenticate -> ping -> voice.config.get -> voice.task.pulse -> ping again on the original session -> normal shutdown - with a fresh isolated diagnostic database (AETHER_FIXTURE_DB), microphone disabled, wake word disabled, no model inference.

Focused executed tests (Linux, CPython 3.12.10): provisioning demo 80 -> **122 checks passed** (new: modified baseline refusal x2, manual untracked installed-source modification refusal, unrelated-file drift refusal before AND after the update x3, reviewed source commit mismatch, unclean checkout, wrong wheel contents, out-of-area wheel member, wrong staged-record digest (approval mismatch), wrong wheel identity post-stage, staging/approval immutability, staged-record binding, bounded backup evidence, exact package delta in the revised inventory, separately identified schema, source-commit/wheel/original-approval binding, dev-storage presence-only accounting, digest-bound revised approval + wrong-digest refusal, original-artifacts-preserved check, recovery exactness/repeatability/no-backup refusal, import-proof corrected-attribute positive + negative + malformed-spec); ruff clean; PS 5.1 scans clean; package-update-regression.test.ts 1/1 passed via the real launch resolver; eslint exit 0; tsc --noEmit exit 0; REAL backend wheel built offline (pip wheel --no-deps --no-build-isolation --no-index --no-cache-dir; aether_os-0.1.0-py3-none-any.whl, 201 members = 198 source files + 3 dist-info) and byte-matched to the reviewed source by the trust-core manifests. Unrelated full suites deliberately not repeated (the changed code is provisioning tooling + docs + one new test file; backend/desktop product code untouched).

Scope limits held: no Qwen/llama/Whisper/Kokoro/Electron redownload; no runtime preparation or environment recreation; no desktop rebuild; no manual untracked installed-source modification; the six manifests and approved pins unchanged; no weakening of authentication/canonical serialization/sender validation/approval; no persistent execution-policy change or elevation; D:\A.E.T.H.E.R untouched; no mic/wake/inference/RSI activation; owner evidence and dev storage preserved; not the Phase 9 updater; the separate voice-settings sender refusal remains open; PR #40 remains open.

Owner procedures: docs/engineering/PHASE5_PARTB_RUNTIME_READINESS.md new section E.7 - copyable Windows PowerShell 5.1 commands separated by authorization boundary (staging read-only / owner-authorized apply / independent verification + corrected-module proof / digest-bound revised approval / post-approval native regression / recovery), with the exact expected evidence per operation.


## 2026-12-09 — PR #40 controlled package update: independent-review corrections (over 7ec145d)

Deployment remained withheld after independent review reproduced three P0 defects and one P1 requirement against 7ec145d. All are corrected in one narrowly scoped commit; for each independently reproduced defect the failing case against the parent and the passing case against the correction were demonstrated (repro harness outputs recorded in the PR #40 freeze report).

P0-1 recovery destroyed the live package before validating the backup (parent: refused "backup member missing or drifted: aether/channel/voice_bridge.py" AFTER deleting the live package - live file gone). Correction: recovery now (a) validates the complete backup manifest and EVERY backup byte (exact file sets, paths, sizes, hashes, reparse-point absence) before any live mutation, (b) binds the backup identity to the original independently verified approved package entries, (c) stages and verifies the complete replacement contents before mutating, (d) swaps with bounded, resumable interruption recovery (replaced bytes preserved as evidence), (e) requires EXACT restoration of the original package bytes (strict verification against the approved entries, never a reconciliation that permits differences), and (f) checks output-artifact freshness before mutation and preserves previous recovery evidence in per-run records. Required negatives all leave the live package byte-identical: missing backup member, modified backup member, modified backup manifest, unexpected backup member, pre-existing revised proposal (apply freshness moved before mutation), interrupted replacement (verification refuses; recovery resumes and completes), drifted replacement staging.

P0-2 original approval binding was incomplete (parent: forged approved document with modified metadata and forged entries accepted). Correction: the hash-verified original proposal is the authoritative baseline; the approved inventory must deep-equal it (root, identities, manifests, entries, skip_dirs) apart from the exactly-validated approval metadata (exactly approved_utc + proposal_digest; proposal_digest must bind the verified original digest); all stage/apply/verify/approve/recovery operations bind to those exact entries. Explicit regression reproducing the independent finding is in the demo (forged approved inventory refusal + extra approval metadata field refusal).

P0-3 adopted environment configuration was not validated (parent: arbitrary env.ps1 accepted). Correction: manifests/env.ps1 is reconstructed from the hash-verified env.proposed.ps1 plus the six approved manifest pins EXACTLY as the original PowerShell Approve implementation writes it (env.proposed lines then six $env:NAME = '<manifest digest>' lines, ASCII), validated as pure text (never executed/dot-sourced), with named refusals for unrelated additions, removed assignments, modified values, duplicate assignments and altered manifest pins - always before package mutation (live-package byte-identity asserted after each refusal).

P1 native regression (apps/desktop/tests/package-update-regression.test.ts, rewritten): AETHER_DEV_PYTHON MUST name the explicit provisioned runtime interpreter (absolute path); probe failures FAIL (no skip path; # skipped stays 0); the probe verifies Python 3.12.x, executable identity and that aether.channel.voice_bridge loads from that interpreter's prefix (repository-venv/system-Python fallbacks prohibited - demonstrated: unset interpreter fails, editable repo-venv origin fails); corrected attribute verified; tooling is pinned local node_modules/.bin/tsx (no npx network resolution); PYTHONDONTWRITEBYTECODE=1 for the backend child; sanitized NATIVE-REGRESSION-EVIDENCE line emitted for preservation. The original authenticated-session request sequence is retained (authenticate -> ping -> voice.config.get -> voice.task.pulse -> ping on the original session -> normal shutdown).

Ordering corrections: new zero-write preflight-package-update runs baseline integrity + reviewed source identity BEFORE the wheel build (PS StagePackageUpdate order); bytecode writes suppressed during staging/verification (sys.dont_write_bytecode + PYTHONDONTWRITEBYTECODE around the pip build + -B on proofs + test env); the corrected-module import proof completes and its record (import-proof-record-*.json, bound to the exact revised proposal digest) is consumed by approve-package-update BEFORE the revised approval record is written (PS ApprovePackageUpdate reordered accordingly); post-update baseline verification now handles only explicitly staged package additions (package area is excluded from the original-entry check and verified exactly against the staged record's wheel manifest); the corrected-module proof binds to the REVISED approval via import-proof --approval (the original approval is explicitly refused as binding material for new bytes).

Executed focused tests (Linux, CPython 3.12.10): provisioning demo 122 -> **161 checks passed** (all previous labels retained + the full independent-review matrix); ruff clean; PS 5.1 scans clean (balanced, no ambiguous path literals, no backslash quotes); native regression 1/1 passed through the production BackendClient and resolveBackendLaunchSpec with a WHEEL-INSTALLED provisioned venv (aether_os-0.1.0 wheel, origin under interpreter prefix); interpreter failure modes verified (missing = fail; editable repo-venv origin = fail; both with # skipped 0); eslint exit 0; tsc --noEmit exit 0. Distinguished from pending native Windows execution: the PS modes remain scan-verified and demo-exercised (not executed under a real PS 5.1 host) and the authorized Windows apply/verification chain remains owner-only. Scope limits held: no product behavior change, no Phase 9 updater work, serialization correction untouched, no manifest/asset/pin changes, no downloads, no unrelated suites, PR #40 remains open with deployment withheld until owner execution.


## 2026-12-09 — PR #40 final targeted recovery correction (over ee1af25)

Independent review reproduced one remaining P0 with the candidate implementation: recovery continuation FAILED after a COMPLETED top-level swap (repro: `REFUSED: replacement member missing: aether/file`, `RESUME_PREFLIGHT_EXIT 2`, live left MIXED - `LIVE_AETHER b'original'` / `LIVE_METADATA b'updated'`).  `_validate_staged_tree()` demanded the COMPLETE expected set in staging, but a completed move had already consumed one top-level directory from staging.  The pre-existing demo fixture only exercised interruption BEFORE the staged directory moved.

Correction (one focused commit): recovery continuation now accounts for BOTH already-restored live directories and remaining staged directories (`_verify_replacement_state`), verifying each group against the independently verified original backup manifest before any further mutation; each top-level directory must be coherently RESTORED (live bytes match) or PENDING (staged replacement matches); ambiguous mixed directories, missing members and drifted bytes refuse with the live package byte-identical.  `_swap_package_area` is now state-based (per-run replaced-evidence directories, restored tops untouched with byte-identical staged duplicates discarded, top removal supported).  The demo fixture's updated wheel now carries byte-different installation metadata (realistic RECORD/METADATA/INSTALLER delta) and the continuation matrix covers interruption BEFORE and AFTER each top-level replacement, including after the final move but before completion recording, plus the ambiguous/missing/drifted refusals and evidence-preservation checks (per-run recovery records + replaced-evidence directories + backup).

P1 native acceptance evidence (two narrow corrections): `probePython()` now compares the probe's actual `sys.executable` (realpath) against the supplied AETHER_DEV_PYTHON and requires the corrected module to load from the interpreter's EXACT site-packages (`site.getsitepackages()`, realpath), not merely its prefix; the NATIVE-REGRESSION-EVIDENCE block is now emitted only AFTER `client.stop()` completes and records the actual observed child-process termination (`observeReadySession().termination()`: method, exit code, signal, time) - shutdown is no longer claimed before it occurred.  The owner regression command now uses the exact existing pinned Node executable (the preserved portable Node 22.22.3 toolchain at the Phase-3 evidence root) with the local tsx entry point (`node_modules\tsx\dist\cli.mjs`) - ambient Node selection prohibited.  Owner-side activation is now preceded by explicit verification of the actual revised approved inventory digest (`Get-FileHash manifests\inventory.revised.json` equal to the `revised approved inventory digest` printed at ApprovePackageUpdate; the trust-core approve output carries `approved_revised_sha256`).

Executed targeted tests (Linux, CPython 3.12.10): the independent review scenario (SIMULATED_INTERRUPTION_AFTER_FIRST_COMPLETED_SWAP) demonstrated failing against ee1af25 (exact repro output in the freeze report) and passing against the correction (exit 0, exact original restoration, repeatable, per-run records + replaced evidence + backup preserved); provisioning demo 161 -> **171 checks passed** (all previous labels retained + the continuation matrix); ruff clean; PS 5.1 scans clean; native regression 1/1 via the pinned local tsx entry with the wheel-installed provisioned venv (executable identity + exact site-packages origin enforced; shutdown evidence recorded post-exit); interpreter failure modes re-verified (fail, never skip); eslint + tsc --noEmit exit 0.  No product behavior changes, no new dependencies, no downloads; accepted review areas (approval binding, adopted environment, backup-before-mutation) untouched.  Deployment remains withheld; the owner's laptop and approved runtime remain unchanged.

## 2026-12-09 — PR #40 third independent review: ordinary rollback classification corrected (over 08e51ca)

Third review of PR #40 accepted the previous correction commit `08e51ca2b8aa8a00e2be5032edd3082a48f069be` for its reviewed scope (completed-swap continuation, native interpreter identity with post-shutdown exit evidence, approved revised digest). One residual blocker remained: `_verify_replacement_state` classified replacement state per FILE, so an ordinary rollback of a top-level directory holding both changed and unchanged files refused with "ambiguous mixed replacement state". The independent two-file result was reproduced exactly against `08e51ca` (`REFUSED: ambiguous mixed replacement state for: aether`, preflight exit 2, live `common.py` unchanged + `voice_bridge.py` corrected, complete valid staging) AND with the real wheel-installed backend layout (204 package files where only `aether/channel/voice_bridge.py` differed) - the owner's ordinary recovery step would have been refused.

Correction (one focused commit over `08e51ca`): the classification is now directory-granular - RESTORED = the complete live directory exactly matches the original expected directory manifest including its file set; PENDING = the complete staged directory exactly matches that manifest and the live directory still requires replacement; REFUSED = neither location provides a complete verified replacement, or staged contents are unexpected/drifted. A complete valid staged directory is never rejected merely because live files already match the original (it is discarded as a byte-identical duplicate after the swap), and unchanged modules inside an otherwise updated directory never refuse. All previous security invariants held: backup identity binding verified before any mutation, staged strict walk (unexpected and drifted members refuse first), reparse-point refusal, live-byte-identical refusals, per-run replaced-evidence directories with byte-identical restored tops left untouched.

Executed focused tests (Linux, CPython 3.12.10): the independent two-file failure reproduced against `08e51ca` and corrected with exact restoration (live `common.py` unchanged-original + `voice_bridge.py` back to original); the wheel-installed real-layout rollback (204 real files, only the corrected module differing) reproduced and corrected likewise; provisioning demo 171 -> **175 checks passed** (all previous labels retained, including the before/after-swap continuation cases; the realistic fixture now carries five unchanged modules alongside the corrected one; new cases cover ordinary rollback with exact restoration and an unexpected-staged-member refusal leaving live byte-identical); P0 resume continuation re-run against the correction (exit 0, repeatable); missing/modified/unexpected staged members still refuse before any live package deletion; ruff clean; lint/tsc clean (no TS changes this round). Scope limits held: recovery classification and its focused regression tests only, minimal status documentation; no new dependencies, downloads, full-suite runs, product changes or provisioning redesign; PR #40 remains open with deployment withheld until owner execution.

## 2026-12-07 — Phase 5 Part B: consolidated native Windows blocker resolution (P5-B01…B10) over b237b78

Owner executed the app on real Windows hardware and returned a consolidated correction list (P5-B01…P5-B10); this entry records the implementation over baseline `b237b7836272aa19c2323a822e353848cd79c89b` on PR #40. **B01 runtime identity** (`backend/aether/model_runtime/supervisor.py` + `RuntimeCompatibility.commit`): strict llama.cpp version parsing from the owner's exact stderr (`version: 1.1.1-dev (build 13071, commit 309dc3403)`, `VERSION_STRING_MATCH=False` root cause - the old equality against the manifest version string); verify order SHA-256 -> exit -> parse -> version -> build -> commit pin; probe exceptions map to `runtime_version_probe_failed` (never fabricated completion). `test_runtime_identity.py` 21 tests. **B02/B03 conversational route** (`backend/aether/voice/{contracts,intent,service}.py`): the INVALID_STATE_TRANSITION refusal on the owner's exact intro prompt ("Hello Aether. Introduce yourself to me in two short sentences.") is corrected along a genuine effectful-vs-non-effectful axis (not greeting keywords): injection/confirmation attempts REFUSED, effectful-ambiguous -> CLARIFICATION_REQUIRED, ordinary conversation CONVERSATIONAL -> model route with the model text never executed as an operation; mic-disabled typed route + speech output preserved. 155 voice tests green incl. `test_phase5_conversational_route.py` (owner prompt + purpose question + ambiguous action + refused authorization + mic-disabled). **B05 runtime failure observability** (`model_gateway/base.py`, `channel/coding_runtime.py`, `channel/voice_bridge.py`): bounded sanitized canonical failure codes (runtime_version_mismatch, integrity/port-conflict/containment/startup-timeout/premature-exit/inference-timeout/malformed class) flow Supervisor -> CodingModelRuntime -> VerifiedModelPort -> conversation result -> desktop `failureCode`/`detail`, no secrets/stderr/bootstrap leaks, no fallback/cloud/network. `test_runtime_failure_observability.py` 7 tests. **B04 owned bounded async operation lifecycle** (`electron/conversation-operation.ts` new; `voice-summon.ts`, `voice-desktop.ts` `ptWireBackend`, `src/ambient.ts` presentation): the 40x250 ms loops that returned the raw `{"responsePending":true}` ack are replaced by ONE owned collector (loading/generating/completed/failed/cancelled states with exact operation identity, canonical answer collected however long generation takes, safety cap ends as `failed` never silence, Stop = exact-op cancellation with racing completions REJECTED, duplicate submissions refused, superseded collectors never present stale completions, transport hiccups retried, presentation is the canonical string - never raw protocol JSON). `tests/conversation-operation.test.ts` + rewritten `tests/voice-summon.test.ts` 14 tests. **B06** `package-update-regression.test.ts` non-audio harness carries `AETHER_VOICE_STT: 'disabled'` (harness-only; production Whisper private-dir enforcement untouched). **B07** the malformed outer Join-Path after StagePackageUpdate (`scripts/Prepare-AetherPhase5Runtimes.ps1` line 270: one argument, PowerShell prompts for ChildPath -> interactive hang) is fixed, and `tests/powershell-join-path-contract.test.ts` adds an INVOCATION-level regression (parameter-count validation self-proven on the exact defect class, not parse-only). **B08** documented Electron launch uses the owner-verified single-equals `--user-data-dir=D:\AETHER-Phase5-Runtimes\dev-storage\electron-profile` (isolated dev storage + approved env preserved). **B09** `desktop:voice-settings` untrusted-sender failure corrected ON the intended trusted settings surface only (`src/settingsCommit.ts` FocusSafeSettingsCommit + `VoiceSettingsSurface` wiring): text edits commit on Enter, in-window blur, or window refocus - a blur caused by window focus loss defers instead of firing the focus-bound write; NO ambient whitelisting, NO origin weakening, NO read-only reclassification (`tests/settings-commit.test.ts` pins all three non-weakenings). **B10 bounded successor update transaction** (`scripts/phase5_provision.py` + `backend/tests/test_successor_update.py`): all six update commands accept `--transaction <id>` + `--expected-approved-digest <sha256>` (the exact current approved inventory digest - modified baseline refused); distinct immutable `package-update/transactions/<id>/` namespace (repeated transaction refused); new wheel bound to the exact reviewed source commit; backup bound to the immediately preceding approved package; full reconciliation refusing unrelated drift; interrupted-apply detection (recover-first, never overwrite); altered-evidence refusal before mutation; recovery restores the immediately preceding package with per-run records + replaced-evidence; all prior first-update artifacts preserved byte-identical; dev DBs/Electron profile/private STT storage preserved. `test_successor_update.py` drives a complete two-successive-update sequence with real wheel layouts (changed + unchanged files in the same package directory) through subprocess CLIs.

Executed tests (Linux): backend full suite **2,368 collected, exit 0 (all passed)**; targeted new files 21+7+7+1(10-phase sequence); provisioning demo **174 checks** (default flow unchanged; demo must run under the runtime venv interpreter - bare interpreters fail closed as designed); desktop suite **327 passed + 2 skipped** (`npm test` via pinned tsx; `package-update-regression.test.ts` is the owner-side native harness and fails closed without the provisioned Python 3.12 `AETHER_DEV_PYTHON` - by design, never skipped); ruff clean on every changed Python file; `tsc --noEmit` clean on both configs. No native Windows acceptance is claimed from Linux: the native acceptance procedure (genuine Qwen reply to the exact intro prompt, canonical answer in Summon, audible Kokoro, no mic/wake-word, authenticated channel + Task Pulse, clean shutdown) remains owner-executed on the laptop against `D:\AETHER-Phase5-Runtimes`, using this successor transaction for deployment. PR #40 remains open and unmerged; Phase 6 not begun.
