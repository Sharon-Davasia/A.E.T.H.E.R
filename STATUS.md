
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
