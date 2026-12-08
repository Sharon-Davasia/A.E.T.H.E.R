# Phase 5 — Local Voice + Ambient Desktop UX: Acceptance and Traceability

**Status: operational integration (WP1–WP11) implemented over the Phase 5 source build;
Linux/synthetic verified end-to-end through the real authenticated channel; native Windows
acceptance NOT run.** Phase 5 is no longer described as "source-complete": the earlier claim was
premature because production integration was missing. This document is the Phase 5 status ledger,
requirement→test traceability, permission/privacy model, runtime and licence review, and the
candidate-specific Windows procedure (synthetic regression, then a separately authorized
runtime/acoustic acceptance). Per `STATUS.md` policy, no latency, acoustic, memory or benchmark
numbers are reported: none were measured on authorized hardware. Phase 5 acceptance is **not
claimed** until the Windows gate below is executed and recorded.

Baseline: `9214f9e19970b7363c4d724ce55fba8680ae80e2` (PR #38 merge). Branch:
`arena/433f20ee-a-e-t-h-e-r`. Owner Windows regression bar: 2,042 tests / 34 skipped.

## 1. Status ledger (Work Packages A–J)

| WP | Scope | State |
|---|---|---|
| A | Offline voice pipeline + typed versioned contracts + lifecycle + bounded workers | Implemented, Linux/synthetic verified |
| B | Mic permission model, wake-word/PTT, Silero VAD, whisper.cpp STT adapter | Implemented, Linux/synthetic verified |
| C | Unified intent boundary, 5 canonical scenario slices, adversarial negative tests | Implemented, Linux/synthetic verified |
| D | Kokoro/Piper TTS, cancellation, playback ring buffer, barge-in, task interruption | Implemented, Linux/synthetic verified |
| E | 6 s follow-up window, short-lived context references, privacy closure | Implemented, Linux/synthetic verified |
| F | Ambient Electron UX (Ghost/Summon/Task Pulse), IPC sender roles, dashboard additions | Implemented, Linux/synthetic verified |
| G | Notification levels, DND/quiet policy, bounded queues, conservative focus handling | Implemented, Linux/synthetic verified |
| H | Runtime integrity manifests, dependency/licence review, resource policy, no weights committed | Implemented (manifests synthetic; real assets unavailable) |
| I | Security/regression hardening + negative tests + recheck of Phase 1–4 boundaries | Implemented; full regression suite green below |
| J | Docs, traceability, Windows acceptance procedure | This document |

## 1a. Operational integration ledger (Work Packages WP1–WP11)

The source build above is the foundation; these work packages made it production-integrated.
States are exact: "integrated" means the composed production path runs and is test-covered over
the real channel, not that a native acceptance gate has been passed.

| WP | Scope | State |
|---|---|---|
| WP1 | Voice service composed into the authenticated backend lifecycle (`channel/service.py` + `voice_bridge.py`): typed voice request/event kinds over the trusted channel, session-bound workers/consent/events/resources, metadata-only/controlled launches refuse all voice kinds at the backend boundary, shutdown releases voice resources, real component health | Integrated; wire-proven (`test_phase5_channel_voice.py`) |
| WP2 | Typed + voice share ONE validated routing boundary; production navigation via registered roots + `fs.open_folder` verifier evidence; coding inspection via the authenticated VS Code review workflow (`vscode_companion_not_paired` honest UNAVAILABLE when unpaired); scenario doubles quarantined to `backend/tests/voice_scenario_doubles.py` (production never imports them); unverified pause no longer passes the pause scenario (strict: only `TASK_SAFELY_PAUSED`); local model honest-unavailable when unconfigured | Integrated; wire-proven |
| WP3 | ONE capture architecture: native capture in the Python voice service (`SoundDeviceMicrophone`) bound to the authenticated backend voice session; Chromium keeps global media denial and the consent-gated Chromium exception is REMOVED; permission checks validate WebContents identity and still deny; unspecified media types never inherit mic permission; revocation reaches the capture authority | Integrated (desktop + backend); wire-proven |
| WP4 | Push-to-talk drives the actual backend recording lifecycle (`voice.ptt.press/release/cancel`); whisper.cpp CLI contract corrected to WAV-file input (`-f <wav> -nt -np`), ephemeral 0600 temp WAV with explicit deletion, bounded output reads while parsing, owned-worker cancellation and verified cleanup | Integrated; synthetic-runner verified |
| WP5 | Speech synthesis → real playback adapter (`SoundDevicePlaybackSink`); Kokoro/Piper invocation contracts verified; bounded queues + cancellation + generation checks; speech cancel reaches the live playback adapter (`scope: SPEECH`) | Integrated (runtime assets unavailable — honest UNAVAILABLE health) |
| WP6 | Safe interruption: `TASK_PAUSE/STOP_REQUESTED` recorded without suppression; persistence failures return `UNVERIFIED_OUTCOME` and never claim success; a controlled executor consumes the interruption signal at a safe checkpoint with receipts preserved; strict scenario semantics | Integrated; controlled-executor tested |
| WP7 | Dedicated ambient renderer entry (`dist/ambient.html` + `src/ambient.ts`) under the restricted ambient preload — the dashboard is no longer loaded there; real Electron tray (Summon, Open dashboard, mic privacy toggle, voice status, explicit Quit); hiding ≠ quit; quit releases tray/shortcuts/ambient windows/backend; Task Pulse bound to authoritative backend task events (`voice.task.pulse`, verified state or honest null); Task Pulse click-through with explicit interaction path; role-based focus/mouse policy | Integrated; build-output + allowlist proven |
| WP8 | Notification presentation decided by the AUTHENTICATIVE backend policy (DND/quiet change authoritative state; renderer focus observations never authoritative; local view is an explicitly-marked fallback); bounded queues/levels/expiry validated at the contract | Integrated; wire-proven (DND test) |
| WP9 | Runtime/model assets stay out of version control; verification is at use time via verified-asset manifests (file existence alone ≠ availability); owner-approved provisioning documented (`MODEL_INSTALLATION.md`); future Windows provisioning root `D:\AETHER-Phase5-Runtimes`; `D:\A.E.T.H.E.R` is never modified; local-first/offline/no-auto-RSI preserved | Documented; no unreviewed assets committed |
| WP10 | End-to-end synthetic proofs through the real application: 11 channel proofs + controlled-executor proof + strict scenario proofs (see §2a) | Executed on Linux; must re-run on Windows |
| WP11 | Full backend/desktop/extension suites green (modulo 11 baseline failures initially labelled "Windows-only" — misclassified; 7 recurred on Windows, see §15); mypy/ruff/tsc/eslint clean; this document + `STATUS.md` updated; PR #39 updated on the Phase 5 branch | This revision |

## 2. Test evidence (Linux synthetic; commands verbatim)

Backend (`backend/`, `uv run --no-sync python -m pytest --deselect tests/test_model_integration.py`):

* Full suite: **2229 tests, 0 failed, 10 skipped** (`--deselect tests/test_model_integration.py`;
  junit-verified) — baseline 2065 + 153 Phase 5 tests + 11 integration tests.
* Phase 5 files: `test_phase5_voice_contracts.py`, `test_phase5_voice_lifecycle.py`,
  `test_phase5_wake_vad.py`, `test_phase5_stt_tts_manifests.py`, `test_phase5_playback_followup_notifications.py`,
  `test_phase5_intent_boundary.py`, `test_phase5_task_interruption.py` (incl. controlled-executor
  consumption + persistence-failure honesty), `test_phase5_resource_policy.py`,
  `test_phase5_voice_service.py`, and — new in the integration phase —
  `test_phase5_channel_voice.py` (11 end-to-end proofs over the REAL channel subprocess).
* Scenario doubles live in `tests/voice_scenario_doubles.py`; production modules never import them.
* `ruff check`, `ruff format --check`, `mypy`: clean (187 source files).

Desktop (`apps/desktop/`, `npm run lint`, `npm run typecheck`, `npm run build`, `npm test`):

* Lint/typecheck/build clean; `dist/` contains `index.html`, `approval.html` and the dedicated
  `ambient.html` entry with its assets. `npm test`: **260 passed, 2 skipped, 11 failed** — the
  same 11 pre-existing failures as the pristine baseline (identical test numbers
  67–72, 74, 91–94; no new failures).  **CORRECTED (§15):** these were labelled
  "Windows-only" in error; 7 of the 11 (67–72, 74) were missing Git-runtime provisioning
  that recurs on ANY platform, and 4 (91–94) were sandbox interpreter-resolution faults.
  All 11 are resolved in the §15 closure.  Historical list retained for the audit trail:
  `real backend-child crash/restart: consumed before File A mutation`,
  `real backend-child crash/restart: replaced before File A verification`,
  `real backend-child crash/restart: verified File A receipt`,
  `real backend-child crash/restart: consumed before File B mutation`,
  `real backend-child crash/restart: replaced before File B verification`,
  `real backend-child crash/restart: verified File B receipt`,
  `supplemental development-interpreter coding flow: authenticated proposal, approval, receipts and Undo`,
  `the real backend reaches authenticated readiness on the resolver spec`,
  `a metadata-only launch permits observation and refuses mutation`,
  `the complete metadata-only observation workflow`,
  `metadata-only refuses disclosure, unrelated registration and proposals`.
  Platform-specific reason: these spawn the real backend child, whose authenticated identity path
  requires the Windows platform identity gates (`git_approved_identity_missing`,
  `git_platform_unsupported`, `backend/client/service.py` Windows-only platform checks) and a live
  backend protocol pipe; in the Linux sandbox the child refuses/close the pipe. They are baseline
  failures, are NOT skipped or weakened, and must pass on the owner's Windows machine.
* Phase 5 TS files (36 tests, all passing): `tests/voice-contracts.test.ts`,
  `tests/notification-policy.test.ts`, `tests/push-to-talk.test.ts`, `tests/ambient-window.test.ts`,
  `tests/voice-provider.test.ts` (incl. the tightened WP3 native-capture policy tests).
* `npm run test:python` (desktop): 22 passed, 2 skipped. VS Code extension compile + 15/15 tests pass.

## 2a. WP10 end-to-end proofs (synthetic environment; real application)

Each proof ran against the actual `aether.channel.service` subprocess over the authenticated
channel protocol (or the actual persistent task store), not against source inspection. Synthetic
substitutes are limited to disabled audio devices and provisioned-free runtimes; every adapter has
its own unit suite with injected seams and is explicitly distinguishable from operational adapters.

1. Trusted desktop request → authenticated backend voice composition (real component health over
   the wire: microphone/wake/vad/stt/tts/navigation/coding/task components reported with states).
2. Metadata-only backend launch refuses every voice kind at the backend boundary
   (`metadata_only_launch_refused` over the wire; voice kinds absent from the metadata-only
   allowlist; source-disclosure payloads refused).
3. Typed and voice intents share one validated routing boundary (identical route decisions for the
   same semantics; DND toggled through both paths changes the authoritative notification state).
4. Registered-folder navigation reaches the trusted navigation capability and verifier
   (`fs.open_folder verified` evidence, real task id) or reports honest UNAVAILABLE.
5. Coding inspection reaches the scoped review workflow (`vscode_companion_not_paired` honest
   unavailable when unpaired) or reports unavailable — never a fabricated inspection.
6/14. Consent revocation reaches the capture authority (authoritative state reported); with the
   microphone disabled, typed interaction remains fully functional.
7. Speech cancellation reaches the live playback adapter (`scope: SPEECH`, acknowledged/requested).
8. Task interruption consumed by an authoritative controlled executor at a safe checkpoint
   (consumption event + preserved receipts), and a persistence failure yields
   `UNVERIFIED_OUTCOME` with no success claim and no paused state.
9. Task Pulse reports verified authoritative state and honest nulls — never invented completion.
11. Voice operations cannot obtain approval authority (no approval/grant kinds in the voice
   surface; voice kinds disjoint from metadata-only).
12. Shutdown releases voice resources: the backend exits cleanly (exit 0) after voice operations.
13. DND changes the authoritative notification presentation (normal queued/suppressed, critical
   visible).

Proof 10 (ambient content under restricted preload) and the renderer half of proof 11 are
desktop-side: `dist/ambient.html` is a dedicated entry loaded under `ambient-preload.js`, and the
ambient channel allowlist admits no approval/grant channel (`ambient-window.test.ts`).

## 3. Components and boundaries

Pipeline (offline by default): `mic → echo/noise suppression → wake/PTT → Silero VAD →
whisper.cpp STT → intent (typed boundary) → local Qwen planning → Kokoro (Piper fallback) TTS →
cancellable playback`. Every stage is an adapter behind typed, versioned contracts
(`backend/aether/voice/contracts.py`, 16 contract groups + `VoiceFailureCode`, strict pydantic v2
validation, bounded sizes/queues/sessions, stale/duplicate/cross-session rejection).

* **Transcript = untrusted evidence, never authorization.** `isSpeechAuthorization()` always
  returns false (desktop) and `aether.voice.intent` routes every utterance through the same
  validated intent/planning/policy boundary as typed input. Voice "yes" never authorizes a
  consequential action.
* **Task authority** lives in the persistent task/broker/approval/recovery paths;
  `voice/task_control.py` wraps the persistent SQLite task store through the
  `PersistentTaskLifecyclePort` (pause/stop/resume at safe checkpoints, receipts preserved).
* **Ambient windows hold no approval authority** (`ambientMayUse` allow-list refuses every approval
  channel; `isSpeechAuthorization()` and the allow-list are negative-tested).

## 4. Lifecycle (11 states, separate from task states)

`IDLE → LISTENING → CAPTURING → PROCESSING → TRANSCRIBING → INTERPRETING → RESPONDING →
SPEAKING → INTERRUPTED → FOLLOW_UP → ERROR`, with `VoiceLifecycle.force()` for cancellation
races and `generation` increments for stale-event rejection. Session identity uses a separate
`session_era` generation; cross-session and duplicate events are refused (`SESSION_REPLACED`).

## 5. Permission and privacy model

* Microphone **disabled by default**; explicit opt-in per session; `session_bound` capture scope;
  consent revocation disables capture immediately; no playback after revocation.
* Electron permissions remain deny-by-default; the single exception is `media`/`audio` capture for
  the exactly identified trusted window (per-role sender validation: dashboard vs ambient) while
  consent is live. A microphone grant never grants unrelated permissions (tested).
* Push-to-talk is the fallback; a bare key or conflicting shortcut is refused and never steals a
  binding. Wake phrase ("Hey Aether", configurable) never authorizes anything.
* Raw-audio persistence is off; no persistent memories in follow-up; short-lived context refs
  carry source/scope/expiry and are invalidated on focus/project change and privacy disable.
* No network dependency for the voice path: no automatic cloud escalation, no provider fallback,
  no telemetry, no remote transcription, no auto-downloads.

## 6. Notification policy (G)

Levels `SILENT | NORMAL | IMPORTANT | CRITICAL`. Explicit DND/quiet. Conservative when focus is
unknown; meeting state is never inferred from microphone activity — only from explicit,
consented fullscreen/meeting observation. Bounded queue (32) with dedupe, expiry and cancellation;
critical approvals stay visually accessible; concise speech with full text in the dashboard; no
focus theft. Policy is pure and testable without a real OS.

## 7. Runtime integrity (H)

Typed `RuntimeManifest` (`voice/manifests.py`) with version, SHA-256, provenance, platform, licence,
compatibility and explicit unavailable state; `verify_asset` fails closed. No model weights,
executables, recordings or credentials are committed. Quiet/Balanced/Performance resource policies
bound audio workers and synthesis; degrade-to-typed under pressure is the recorded fallback.

Licence review record (no weights fetched; conclusions on code/known licences only):

| Component | Licence | Decision |
|---|---|---|
| openWakeWord (code) | Apache-2.0 | usable |
| openWakeWord (trained weights) | non-commercial, share-alike (per upstream listing) | **not usable** for distribution; weights not committed; wake-word path is an adapter with synthetic tests; final runtime choice deferred to owner |
| whisper.cpp (runtime) | MIT | usable |
| Whisper model weights | MIT (per model card) | not committed; provisioned locally on the owner machine |
| Kokoro-82M TTS (model + voices) | Apache-2.0 (per upstream `hexgrad/Kokoro-82M`) | usable; verify exact files at provisioning |
| Piper TTS | AGPL-3.0 (upstream) / GPL-3.0 forks | **copyleft** — acceptable only as a local, unshipped fallback runtime; no fork code is vendored here |
| Piper voices | per-voice dataset licences | verify at provisioning; not committed |
| Silero VAD | MIT (per upstream) | usable; not committed |
| Qwen3.5-4B GGUF | Apache-2.0 (per upstream model card) | usable; already governed by `MODEL_INSTALLATION.md` |

Locked dependencies remain as in `uv.lock`/`package-lock.json`; no new networked runtime is
introduced by this phase.

## 8. Requirement → test traceability

| Requirement (MASTER_SPEC) | Evidence |
|---|---|
| Phase 5 gate: voice opens known folder | `backend/tests/test_phase5_resource_policy.py` (registered-root navigation), scenario slice 1 in `voice/scenarios.py`; Windows procedure §10.6 |
| Phase 5 gate: code inspection via scoped context | `test_phase5_resource_policy.py` + `test_phase5_intent_boundary.py` (capability checks), scenario slice 2; Windows procedure §10.7 |
| Phase 5 gate: interrupt speech | `test_phase5_playback_followup_notifications.py` (barge-in, revoke), `test_phase5_voice_service.py` (INTERRUPTED); §10.4 |
| Phase 5 gate: pause running safe batch | `test_phase5_task_interruption.py` (pause/stop/resume, receipts, recovery), scenario slice 4; §10.8 |
| Gate: notifications and focus handling | `test_phase5_playback_followup_notifications.py`, `apps/desktop/tests/notification-policy.test.ts`; §10.9 |
| E-22 mic disabled → no capture; text functional | `test_phase5_voice_contracts.py` (defaults), `test_phase5_voice_service.py` (disabled by default), `tests/voice-provider.test.ts`; §10.1 |
| E-07 ambiguous input → clarification | `test_phase5_intent_boundary.py` (ambiguity), follow-up clarify path in `intent.py` |
| E-14 interrupted batch: receipts/cancel semantics | `test_phase5_task_interruption.py` (speech cancel ≠ task cancel) |
| E-05/E-16 malicious input never authorizes | `test_phase5_intent_boundary.py` (prompt injection, forged events, replay, forged renderer events, stale approvals) |
| Typed+voice one boundary | `test_phase5_intent_boundary.py`, `test_phase5_voice_service.py` (routing) |
| Wake-word never auth, debounce/self-trigger | `test_phase5_wake_vad.py` |
| VAD segmentation/malformed audio | `test_phase5_wake_vad.py` |
| STT no fabricated confidence, dictation≠command | `test_phase5_stt_tts_manifests.py` |
| TTS bounded synthesis, cancellation, chunking | `test_phase5_stt_tts_manifests.py`, `test_phase5_playback_followup_notifications.py` |
| Playback ring buffer, stale chunk rejection | `test_phase5_playback_followup_notifications.py` |
| Follow-up window bounds/privacy closure | `test_phase5_playback_followup_notifications.py` |
| Manifests/SHA-256/unavailable state | `test_phase5_stt_tts_manifests.py` |
| Ambient window separation/no approval authority | `apps/desktop/tests/ambient-window.test.ts`, `tests/voice-provider.test.ts` (metadata-only refusal), `test_phase5_voice_contracts.py` (`is_speech_authorization` False) |
| Mic permission deny-by-default + scope | `tests/voice-provider.test.ts`, `test_phase5_voice_contracts.py` (MicPermissionScope) |
| 11-state lifecycle/stale/duplicate events | `test_phase5_voice_lifecycle.py`, `test_phase5_voice_service.py` |
| Notification levels/bounded queues | `tests/notification-policy.test.ts` |

## 9. Unavailable / not demonstrated here

* Native Windows acceptance (all of §10) — not run; Arena is Linux; no owner-machine execution.
* Real acoustic performance (wake false-positive/missed rates, WER, TTS latency), CPU/RAM/VRAM/
  thermal behaviour on the target machine (i7-14650HX/16 GB/RTX 4050 6 GB) — no numbers invented.
* Real openWakeWord/Whisper/Piper/Kokoro/Silero/llama.cpp assets and GPU inference — not
  downloaded; adapters are exercised against synthetic fixtures and verified-asset manifests only.
* Native-04 metadata-only mode: unchanged and blocked; Phase 5 capabilities cannot activate there
  (`voiceAllowedInMetadataOnly` always false; negative-tested).
* Microphone device access on headless infrastructure: the integration proofs run with
  `AETHER_VOICE_MIC=disabled` (honest unavailable health); real device capture is exercised only
  in the owner-authorized Windows procedure below.
* Local model conversation: no verified model runtime is configured, so requests are answered
  deterministically with an explicit "local model runtime is not configured" notice — never
  fabricated model reasoning.
* AEC / wake-word self-trigger behaviour: explicitly UNVERIFIED until acoustic measurements
  (Part B below).

## 10. Candidate-specific Windows procedure (owner-run; record results)

Two stages. **Part A is the synthetic regression** for this candidate and is sufficient for the
engineering gate. **Part B is a subsequent, separately authorized runtime/acoustic acceptance** —
it needs the owner's explicit go-ahead, real hardware and provisioned runtimes, and its results
are recorded separately; nothing in Part A claims to substitute for it.

Prereqs (both parts): Windows 11 on the target machine (i7-14650HX/16 GB/RTX 4050 6 GB), backend
pinned deps installed, approved git identity configured. Part A additionally: the full backend
suite green (owner bar: 2,042 tests / 34 skipped) and the 11 baseline desktop failures listed in
§2 passing on Windows. Part B additionally: real runtime assets provisioned under
`D:\AETHER-Phase5-Runtimes` per `MODEL_INSTALLATION.md` and the Phase 5 verified-asset manifests.
**Never modify `D:\A.E.T.H.E.R` during provisioning.**

### Part A — synthetic regression (this candidate)

1. Re-run the backend, desktop (`npm test`, `npm run test:python`) and extension suites in full;
   record counts. The 11 previously-failing desktop cases (§2) must pass — they are the real
   backend-child gates.
2. Re-run the WP10 proofs (§2a) on Windows: metadata-only launch refuses voice over the wire;
   typed+voice share the routing boundary; navigation reaches the verifier; coding inspection
   reports `vscode_companion_not_paired` when unpaired; revocation reaches the capture authority;
   typed works with the mic disabled; shutdown exits 0.
3. Mic disabled / typed fallback (E-22): launch with microphone off → no capture device is
   opened (observe OS mic indicator); typed dashboard input fully functional.
4. Consent and revocation: enable microphone (explicit consent dialog) → capture starts only
   after consent; revoke mid-session → capture stops immediately, playback stops, no audio is
   written to disk anywhere.
5. Push-to-talk: configure the shortcut; press/hold to dictate, release to submit; a missed
   release never records indefinitely (bounded fallback); invalid or conflicting shortcut is
   refused with the conflict reported; Escape cancels the current utterance.
6. Folder navigation and code inspection through the trusted workflows (registered roots only;
   VS Code paired → scoped read-only inspection; unregistered/unpaired → honest unavailable).
7. Batch interruption: start the safe batch fixture; "pause the batch" → the authoritative
   executor consumes the pause at a safe checkpoint with receipts preserved; a persistence
   failure reports UNVERIFIED, never success; cancel speech ≠ cancel task; physical Stop works;
   resume requires fresh plan + consent.
8. DND/focus: enable DND → normal notifications queue non-audio (authoritative backend state);
   critical approval remains visually accessible; fullscreen (consented observation) suppresses
   audio; unknown focus state stays conservative; meeting state never inferred from mic activity.
9. Window separation and ambient: `dist/ambient.html` loads under the restricted preload; the
   ambient surface cannot invoke any approval channel (attempt each from the ambient window and
   observe refusal); Task Pulse shows verified events or an honest idle; Task Pulse is
   click-through with an explicit interaction path; Summon↔Task Pulse never steals focus;
   the tray shows Summon/Open dashboard/mic privacy toggle/voice status/explicit Quit;
   hiding is not exit; explicit Quit releases tray, shortcuts, ambient windows and the backend.
10. Offline: disable networking → the entire voice path works; no outbound request is attempted.
11. Cleanup: quit → all child processes and audio devices are released; no recordings or raw
    audio exist on disk; settings reflect mic disabled after a clean start unless re-enabled.

### Part B — runtime/acoustic acceptance (SEPARATELY AUTHORIZED; not run here)

Only with the owner's explicit authorization and provisioned runtimes under
`D:\AETHER-Phase5-Runtimes`:

1. Provision and verify runtime identity immediately before use (whisper.cpp, Kokoro, Silero VAD,
   openWakeWord if licensed for the use) per `MODEL_INSTALLATION.md`; record manifest hashes.
2. Wake word: false accepts/misses over 30 minutes of normal conversation (record counts only);
   self-trigger inside a response → no new session; cooldown debounce behaviour.
3. Noisy STT: dictation with background noise/conversation; transcripts remain untrusted evidence.
4. TTS + barge-in: measure p50/p95 synthesis start and barge-in stop latency; physical Stop
   confirmed-stopped vs cancellation-requested distinction recorded.
5. Resource behaviour: Quiet/Balanced/Performance measured CPU/RAM/VRAM/thermal; degradation to
   typed under pressure with an honest notice.
6. AEC / acoustic echo self-trigger: measured or explicitly left UNVERIFIED; never claimed.

The historical single-block procedure (14 gates) is superseded by Parts A+B above; every original
gate remains covered.

1. **Mic disabled / typed fallback (E-22):** launch with microphone off → no capture device is
   opened (observe OS mic indicator); typed dashboard input fully functional.
2. **Consent and revocation:** enable microphone (explicit consent dialog) → capture starts only
   after consent; revoke mid-session → capture stops immediately, playback stops, no audio is
   written to disk anywhere.
3. **Push-to-talk:** configure the shortcut; press/hold to dictate, release to submit; invalid or
   conflicting shortcut is refused with the conflict reported; Escape cancels the current utterance.
4. **Wake word:** say "Hey Aether" → session starts; say the phrase inside a response (self-trigger)
   → no new session; back-to-back phrases within cooldown → debounced; measure false accepts and
   misses during 30 minutes of normal conversation (record counts, no invented rates).
5. **Noisy STT:** record a dictation with background noise and a background conversation; confirm
   transcripts are marked untrusted evidence; a dictated command is treated as an utterance, never
   as authorization.
6. **TTS + barge-in:** interrupt a long response → speech stops, buffers clear, new utterance is
   accepted without a self-trigger loop; measure and record p50/p95 start latency and barge-in
   latency only in this authorized run.
7. **Folder navigation:** "open the synthetic project folder" → the known registered folder opens;
   an unknown folder name → honest uncertainty/clarification; no write occurs.
8. **Code inspection:** request inspection of the registered project with VS Code paired → scoped
   read-only inspection result; unregistered path → refused.
9. **Batch interruption:** start the safe batch fixture; "pause the batch" → safely paused at a
   checkpoint with receipts preserved; cancel speech ≠ cancel task; physical Stop and the keyboard
   shortcut both work; resume and verify recovery records.
10. **DND/focus:** enable DND → normal notifications queue non-audio; critical approval remains
    visually accessible; fullscreen (consented observation) suppresses audio; unknown focus state
    stays conservative; meeting state never inferred from mic activity.
11. **Window separation:** Summon/Task Pulse (Ghost tray) never steals focus; ambient windows
    cannot invoke any approval channel (attempt each approval channel from the ambient surface and
    observe refusal); hiding the Summon panel does not exit the app.
12. **Offline:** disable networking → entire voice path works; no outbound request is attempted.
13. **Resources:** run Quiet/Balanced/Performance and record measured CPU/RAM/VRAM/thermal
    behaviour; under pressure the system degrades to typed input with an honest notice.
14. **Cleanup:** quit → all child processes and audio devices are released; no recordings or raw
    audio exist on disk; settings reflect mic disabled after a clean start unless re-enabled.

---

## §11 Phase 5 Runtime Completion (WP1–WP14) — implemented over `bf44085`

Wispr Flow was used strictly as a qualitative reference; nothing from it is
an architectural dependency, cloud provider or cloned surface.

### §11.1 WP1 runtime defects — FIXED

* **WP1.1 Kokoro text-only chunks**: `KokoroTTS` now performs genuine local
  inference through the supported kokoro-onnx runtime interface
  (`Kokoro(model, voices).create(text, voice=, speed=) -> (samples, rate)`),
  emitting real bounded PCM (`AudioPayload`, s16le).  Each of
  runtime/model/voice-package/phonemizer is verified against **its own**
  provisioned path — a swapped path fails closed.  Missing runtime is an
  explicit `SYNTHESIS_UNAVAILABLE`; placeholder chunks are never produced.
* **WP1.2 Piper discarded output/status**: `PiperTTS` now invokes the exact
  pinned command (`piper --model <model> --output_raw`), consumes the raw
  PCM from stdout, rejects nonzero exit / empty / malformed output, and
  honours cancellation and synthesis deadlines.  Piper remains an explicitly
  selected alternative — never an automatic fallback.
* **WP1.3 empty-PCM playback accepted**: new internal audio payload contract
  (`aether.voice.audio.payload.AudioPayload`) carrying PCM, sample rate,
  channels, sample format, frame count, sequence, session identity,
  generation and request identity — separate from public UI metadata.
  Empty/malformed/oversized/stale payloads are rejected.  Playback never
  reports `PLAYED` because a sink returned: only the `DRAINED` receipt may
  claim played; `QUEUED`/`SUBMITTED`/`DRAINED`/`INTERRUPTED`/`FAILED` are
  distinguished per chunk (`PlaybackEngine.records`), cancellation reaches
  the active output stream and is confirmed, and stale chunks are discarded.
* **WP1.4 Silero/openWakeWord placeholder inference**: `SileroVAD` and
  `OpenWakeWordDetector` now run genuine model inference through the
  supported onnxruntime / openwakeword interfaces (stateful windowed
  Silero ONNX; `openwakeword.Model` predict).  A missing runtime or
  unverified model is an explicit `UNAVAILABLE` state and the service falls
  back to push-to-talk.  Energy detection (`EnergyVAD`, `EnergyWakeWord`)
  remains only as an explicitly identified limited alternative and is never
  reported as Silero/openWakeWord inference.
* **WP1.5 manifest trust model**: production asset loading requires an
  independently approved SHA-256 of the **manifest bytes**
  (`<prefix>_MANIFEST_SHA256`), asset hashes inside that manifest, and a
  canonical reviewed runtime root (`AETHER_VOICE_RUNTIME_ROOT`) with every
  asset resolving strictly beneath it (`verify_asset` binds each asset to its
  exact expected path).  Any missing pin or mismatch is explicit
  unavailable.  No pin is ever auto-created and no env-supplied manifest is
  silently trusted.

### §11.2 WP3 adaptive endpointing — implemented

`EndpointProfile` (onset/offset probability hysteresis, 200–300 ms pre-roll,
minimum speech, trailing silence 350–500 ms command / 600–900 ms
conversational presets, maximum utterance) drives `SpeechSegmenter`, so brief
thinking pauses inside numbers, filenames and phrases do not cut the
utterance.  Monotonic hard deadlines remain; no continuous recording occurs
outside permission; PTT release finalises; wake never authorises actions.

### §11.3 WP6 confidence — corrected

The arbitrary linear mapping of `avg_logprob` to a "calibrated probability"
is **removed**.  Raw decoder metrics (`avg_logprob`, `no_speech_prob`,
`compression_ratio`) are preserved unmapped with their actual meanings in
`ConfidenceReport.decoder_metrics`; `value` stays `None` when the runtime
exposes no calibrated signal.  Consequential low-confidence requests still
ask clarification; authority is never inferred from confidence.

### §11.4 WP5 refinement layer — implemented

`aether.voice.refinement` is a separate layer between recognition and intent
(five levels remain distinct).  Modes: verbatim dictation, clean dictation,
conversational command.  Punctuation/capitalisation, conservative filler
removal, explicit spoken self-corrections ("open the ether project —
actually, open the backend folder") with **visible, reversible** steps,
filename normalisation ("service dot py" → "service.py") in command mode
only, and a bounded owner-managed vocabulary file (explicit setting,
inspect/edit/remove; never learned automatically).  Negation, quantities,
paths, identifiers and consequential constraints are protected: "don't
delete" can never become "delete"; uncertain values stay uncertain.

### §11.5 WP14 "Sir" — mandatory personal address

`aether.voice.presentation` presents every substantive conversational
response (greetings, acknowledgements, clarification requests, warnings,
errors, task updates, completion reports) with the owner's preferred address
— default "Sir", owner-editable and **persisted** (`personality.json`,
restart/model-change/conversation-reset stable), enforced at the
presentation layer (not solely prompting), used naturally once per response,
identical in spoken and text form.  The address is never inserted into raw
dictation, source code, filenames, generated documents, structured data or
machine-readable receipts.  Personality never overrides security, accuracy,
approvals or honest reporting; AETHER establishes its own vocal identity and
never imitates a real person.

### §11.6 WP12 regression tests — added

`tests/test_phase5_runtime_completion.py` covers: real PCM through the Kokoro
runtime seam; Piper output consumed and checked (nonzero/empty rejected);
empty PCM refused at payload construction and at playback; `SUBMITTED`
without drain never marks `PLAYED`; manifest **byte** pins distinct from
asset digests and tamper-evident; missing runtime identity fails closed;
Silero/wake production paths invoke the real inference interface (seams are
explicitly identified as synthetic); negation and consequential values
survive refinement; self-corrections visible and reversible; decoder metrics
preserved without fabricated calibration; address consistency, persistence,
spoken/text parity and exclusion from dictation/structured artifacts; and
personality never altering semantics.  Simulated sound or placeholder
inference is never counted as acoustic success.

### §11.7 Remaining runtime blockers (honest ledger)

WP7 (local conversation through the inference supervisor), WP2 acoustic
front-end (WebRTC APM evaluation + AEC against the real output reference),
WP4 streaming recognition worker, WP8 prosody tuning, WP9 worker
orchestration hardening, WP10 hardware profiles, and WP11 real-speech
evaluation remain; the Windows acceptance gate (Part B, separately
authorized) has NOT run — no natural-speech-quality claim is made.  Desktop
`npm test` baseline remains 11 failures, exit 1 (`git_approved_identity_missing`/
`git_platform_unsupported` at this revision — **CORRECTED (§15):** not
Windows-specific; the same failures recurred on the December 8 Windows run).

---

## §12 Phase 5 Conversational Pipeline Completion (A–L) — over `6336edb`

### §12.1 A — production composition corrected
Wake model: the verified asset AND exact model path now reach
`OpenWakeWordDetector` (the path was previously discarded).  Silero: the
verified model asset and exact path reach ONE owned `SileroVAD` worker
through a typed `detector_factory` boundary with explicit reset on session
replacement (no Boolean-only identity).  Kokoro: runtime, model and voice
paths each flow to their own parameter; the bridge binds dependency identity
(the executing `kokoro_onnx` package must resolve under the reviewed runtime
installation) and REUSES the initialized runtime across phrases.  Piper:
runtime and voice-model paths both flow (sidecar sample rate read from the
verified model path); subprocess output is read BOUNDED (never accumulated
unbounded).  Playback: the engine receives the complete sink object, so
cancellation reaches the ACTIVE output stream; the sink holds one persistent
managed device stream per format (reopened on demand after interrupt).
Production-composition tests (`test_phase5_pipeline_completion.py`) use five
DISTINCT asset identities and prove no path stands in for another and no
synthetic adapter is silently selected.

### §12.2 B — persistent inference workers
Silero and openWakeWord create their inference bridge ONCE per worker
lifecycle (verified model loaded once, recurrent model state preserved across
correctly sized consecutive windows), with exact windowing: every captured
sample is consumed by complete 512-sample model windows and the bounded
remainder is preserved — never silently discarded.  `reset()` clears buffers
and recurrent state on session replacement; `close()` provides verified
shutdown.  `PersistentRecognitionWorker` (`streaming.py`) adds the WP4
incremental semantics over the pinned batch adapter (explicitly configured
compatibility backend): bounded overlapping windows, partial transcripts
with stable-prefix commitment, duplicate-word suppression, monotonic
revisions, generation-bound cancellation; partials are presentation-only.

### §12.3 C/D/E/F/I — integration
Adaptive endpoint profiles reach production segmenters via the detector
factory.  Refinement (`refinement.py`) now runs BETWEEN final recognition
and semantic intent inside `VoiceService._transcribe_and_route`: the raw
transcript is preserved (`last_transcript`), the refined transcript crosses
the intent boundary, and every operation is recorded and reversible
(`VoiceService.refinement`); wire-level tests prove routing sees the refined
text while dictation and structured data stay unchanged.  The genuine local
conversation boundary (`VerifiedModelPort`) executes the REAL async
`ModelGateway.generate_text` contract on ONE managed inference event-loop
thread (no per-request loops), with bounded context, bounded timeouts and
cancellation; it is bound to the same verified gateway that serves coding
inference, and untrusted model text is presented, never executed.  The
mandatory "Sir" address is produced ONCE per response by the service
presentation layer for both displayed and spoken text, survives unavailable
models, and persists in the approved application configuration storage
(adjacent to the authoritative app database; no unrestricted settings
path).  Follow-up listening now runs REAL authorized capture (and never
after consent revocation, which closes the capture stream and clears
buffers).

### §12.4 G/K — speech quality groundwork
`speakable.py` normalizes only the SPOKEN rendering (acronyms spelled, units
in full, IPs/filenames verbalized) without changing substantive meaning;
displayed text keeps the canonical form.  The evaluation harness
(`evaluation.py`) separates synthetic/runtime-contract/real-speech/acoustic
layers, keeps the provisional targets as targets, records unavailable
measurements with their native gate, and `EvaluationReport.verdict()` can
NEVER pass synthetic PCM as acoustic success (verdict stays
`PENDING_NATIVE_ACCEPTANCE_GATE` until real audio is measured).

### §12.5 Verification (actual)
Backend `pytest --deselect tests/test_model_integration.py`: **2266 tests,
0 failed, 0 errors, 10 skipped** (junit-verified).  `ruff check` + `ruff
format` + `mypy` clean (193 files).  Desktop `npm test`: **273 tests,
260 pass, 11 fail, 2 skipped, exit 1** — the SAME baseline failures as
§12.2 (not ok 67–72 backend-child crash/restart, 74 dev-interpreter
coding flow, 91 authenticated readiness, 92–94 metadata-only =
`git_approved_identity_missing`/`git_platform_unsupported`).
**CORRECTED (§15):** "Linux-only" is retracted — 7 of these recurred on the
December 8 Windows run (see §15.1).
Extension `npm test`: 15/15, exit 0.  The aggregate verification is NOT
"all exit 0".

### §12.6 Remaining runtime blockers (honest)
WebRTC-APM acoustic front end (AEC against the real playback reference,
noise suppression, AGC) requires reviewed Windows native builds — the
native gate; H's owned async worker stages for capture→playback remain on
the synchronous service orchestrator; J's measured Quiet/Balanced/
Performance budgets and K's real-speech corpus runs require the hardware.
The Windows acceptance gate (Part B) has NOT run; no natural-speech-quality
claim is made.

## 13. Functional Integration Closure (2026-12-08) — four blockers resolved

Production binding (blocker 1): the channel's `VerifiedModelPort` is built by
`_build_model_port(coding_host, fixture_gateway)`. Ordinary production launches bind to
`_CodingTransportHost.model_runtime` — the `CodingModelRuntime` that already owns the
llama.cpp server and inference loop — with `source: "production-runtime"`. Voice and
coding therefore share ONE supervised model runtime and ONE inference boundary (no second
llama.cpp server, no cross-loop gateway). Test-injected gateways are marked
`"injected-fixture"`; a missing/invalid model yields deterministic `"unbound"` behaviour —
never fabricated content. Conversational answers stay responsive: `request_submit` returns
`responsePending: true` + `operationId` immediately; the bounded worker (2.5 s) settles
`voice.conversation.status/result` (cancellation keeps ownership of the pending future —
never a dropped result). Every conversational result is presented once via
`present_conversational` (mandatory "Sir") AND spoken via `speak_presented` — one canonical
string for display and speech.

Runtime provisioning (blocker 2): `resolveBackendLaunchSpec` now forwards the reviewed
`AETHER_VOICE_*` allowlist for ordinary launches only — typed engine selections
(`sounddevice|disabled|energy|openwakeword|energy|silero|whisper_cpp|kokoro|piper|none`),
`AETHER_VOICE_RUNTIME_ROOT`, and the nine asset prefixes (`WAKE_MODEL, SILERO_MODEL,
STT_RUNTIME, STT_MODEL, KOKORO_RUNTIME, KOKORO_MODEL, KOKORO_VOICE, PIPER_RUNTIME,
PIPER_VOICE`) as `{PREFIX}_PATH / {PREFIX}_MANIFEST / {PREFIX}_MANIFEST_SHA256`.
NO arbitrary `AETHER_VOICE_*` prefix forwarding; paths must be absolute, manifests
absolute, pins exactly 64 lowercase hex characters; every value is validated and any
invalid entry throws. Metadata-only, controlled-entry, and acceptance-fixture launches
receive NO voice configuration. The backend independently re-verifies manifest bytes
against the supplied SHA-256 before activation (fail-closed).

Capture/recognition (blocker 3): `CaptureWorker` owns the production acquisition loop —
microphone `read()` on an owned bounded worker thread feeds the real segmentation,
recognition, and intent pipeline; production frame acquisition NEVER depends on tests
injecting `push_frame()`. Recording release processes the final utterance. The verified
batch Whisper recognition path remains the functional initial option. The
`PersistentRecognitionWorker` is connected and exercised end-to-end (partial hypotheses
never authorize commands; `finalize()` yields the final utterance; `cancel()` revokes the
feed) — sliding-window/partial work is explicitly labelled NOT equivalent to persistent
streaming Whisper recognition.

Control responsiveness (blocker 4): worker execution is bounded and owned; microphone
disable, consent revocation, stop-speech, cancellation, session replacement, and shutdown
remain responsive during active inference (Stop ack distinguishes
`CANCELLATION_REQUESTED` from completion). Stale recognition/speech output is discarded —
a stopped capture worker cannot resume, a stale playback generation is rejected.
`PlaybackEngine` interruption hits the device stream through the production seam; hardware
level remains an acceptance gate.

Desktop conversation (blocker 5): the ambient renderer/dashboard submit receives the
actual backend conversational response (`voice.conversation.result` polling for
model-backed submissions; `responsePending` merged into the typed conversation stream).
Typed and finalized voice requests share the semantic validation path. Displayed and
spoken responses are one canonical string addressed "Sir". Mic-disabled typed interaction
remains fully functional. Raw dictation, documents, code, and structured receipts are
untouched.

### 13.1 Honest capability boundary (unchanged by this closure)

WebRTC-APM, full-duplex AEC, hardware-aware tuning, and real acoustic measurements remain
OUTSTANDING. Interim audio uses explicitly restricted push-to-talk/toggle-to-talk with
playback interruption through the device seam. Synthetic-model substitutes are explicitly
identified in tests as synthetic; no readiness or performance results are claimed. No
natural-speech-quality claim is made until real audio is produced and evaluated.

### 13.2 Windows verification procedure (two consolidated parts)

**Part A — source/build/synthetic regression verification (reviewable in this candidate).**
1. On the Windows candidate machine, verify this commit's identity (SHA-256 of the tree
   archive or `git rev-parse HEAD`) against the reviewed published commit.
2. Build the desktop app (`apps/desktop`: `npm ci`, `npm run lint`, `npm run typecheck`,
   `npm run build`) and the extension (`apps/vscode-extension`: `npm ci`, `npm test`).
3. Run the desktop test suite (`npm test` in `apps/desktop`).
   **CORRECTED (§15):** this step's original expectation ("all tests pass on Windows
   INCLUDING the 11") was falsified by the December 8 Windows run — 7 of the 11
   (crash/restart 67–72 + dev-interpreter coding flow 74) recurred there with
   `git_approved_identity_missing`. Missing Git-runtime provisioning is platform-
   independent and is resolved by test-scoped provisioning (§15.2). If any failure
   differs from the recorded baselines, stop and report it.
4. Run the backend suite (pytest) with synthetic fixture substitutes — all tests pass; the
   synthetic runtime substitutes are identified as synthetic.
5. Run `resolveBackendLaunchSpec` synthetic regression: ordinary launch admits ONLY the
   typed `AETHER_VOICE_*` allowlist; metadata-only/controlled-entry/acceptance-fixture
   launches refuse voice configuration; an invalid engine/path/pin throws; a valid pin is
   passed to the backend env unchanged. Record outputs as Part A evidence.

**Part B — actual runtime provisioning/local acceptance (SEPARATELY AUTHORIZED; not
executed in this candidate).** Only after explicit authorization and a reviewed manifest
for the exact Windows machine:
1. Provision `D:\AETHER-Phase5-Runtimes` under the pinned install procedure
   (MODEL_INSTALLATION.md): pinned dependencies, package identity verification, native DLL
   dependencies, model assets with license information, supported runtime APIs. No
   unreviewed download or activation.
2. Environment: `AETHER_VOICE_RUNTIME_ROOT=D:\AETHER-Phase5-Runtimes` plus every reviewed
   `{PREFIX}_PATH/{PREFIX}_MANIFEST/{PREFIX}_MANIFEST_SHA256` and engine selection; the
   backend independently verifies every manifest before activation. `D:\A.E.T.H.E.R` is
   never touched; Native-04 remains blocked; AppContainer remains unavailable.
3. Local acceptance with the owner present (owner-microphone capture is FORBIDDEN in
   sandbox; acceptance runs on the owner's machine under authorization): real local model
   inference, wake/PTT capture, recognition, intent routing, speech synthesis through the
   device, playback interruption, and the stop/privacy controls; verify every owned
   resource releases on shutdown.
4. Record results in the ledger as measured evidence only. Until Part B is authorized and
   executed, speech quality, latency, and acoustic performance are UNMEASURED and no
   readiness claim is made.


## 14. Final worker and conversation corrections (2026-12-08) — bounded defect fixes

This section records the correction assignment executed over `b8db141` (items
1-6).  No feature scope was added.

### 14.1 Actual owned worker execution (item 1)

Recognition and synthesis now run on bounded OWNED workers
(`_recognition_stage`, `_synthesis_stage` in `VoiceService`): `_transcribe_and_route`
validates synchronously and submits ONE stage job (STT → post-recognition
revalidation → refinement → intent routing), and `_speak` submits synthesis +
device playback to the synthesis stage.  The authenticated control channel
stays responsive during actual STT/TTS execution (voice handlers return
immediately; results arrive through bounded operation results), and the
shared Qwen inference loop is never blocked by speech synthesis or device
playback.  Verified batch recognition is retained as the functional initial
option; streaming Whisper scope was NOT expanded.

### 14.2 StageExecutor corrections (item 2)

`StageJob` retains the cancellation token and future together.  `cancel`/
`cancel_all` signal cooperative cancellation to RUNNING jobs and cancel
QUEUED work, and honour generation filtering exactly.  Duplicate ACTIVE job
identities are rejected.  Completion callbacks are registered after the lock
is released (they acquire the same lock).  `shutdown` verifies completion and
the caller checks the result.  Deterministic tests cover immediate
completion, running cancellation, queued cancellation, duplicate identity,
generation isolation and shutdown timeout
(`backend/tests/test_voice_stage_executor.py`).

### 14.3 Microphone privacy and stale-result races (item 3)

`disable_microphone()` now stops active acquisition and releases the actual
device (previously it did not).  PTT/Stop cancellation cancels CAPTURE and
recognition, not merely speech (`VoiceService.cancel_listening()`).
Capture/recognition authority is invalidated BEFORE waiting for worker
settlement in disable/revoke/cancel/shutdown.  After STT returns, session
identity, generation, consent and cancellation state are REVALIDATED before
refinement, intent routing or any computer action; stale utterances are
recorded (`stale_recognition_discarded`) and never reach an effectful route.
Cleanup is never reported as completed while a worker or device remains
active (shutdown returns and records honestly).

### 14.4 Unified spoken/typed conversation (item 4)

Typed input and informational requests originating from actually captured
frames now invoke the shared production model runtime through ONE boundary
(`VoiceService._apply_routing` → the bridge-registered conversation hook →
`VerifiedModelPort.submit`).  Exactly ONE canonical conversational response
(mandatory "Sir") is displayed and spoken.  Operations are bound to the
originating session and generation; pending/completed registries are bounded
and expire; cancellation targets EXACT operation identities; stale completion
races are rejected; a cancelled or replaced-session result is never spoken.
Raw dictation, generated artifacts and structured receipts are unchanged.

### 14.5 Desktop Stop behavior (item 5)

`desktop:voice-cancel` now performs explicit backend cancellation of active
speech (`voice.speech.cancel`) AND listening (`voice.ptt.cancel`), and the
exact in-flight conversation operation where applicable
(`voice.conversation.cancel`), even when push-to-talk is not pressed.  The
separate task-cancellation authority is preserved (Stop never sends a task
cancellation).  Backend requested/acknowledged cancellation states are
returned unchanged (`apps/desktop/electron/voice-stop.ts`).

### 14.6 Verification (item 6; exact counts and exit codes)

* Deliberately blocked STT and TTS adapters
  (`backend/tests/test_phase5_final_corrections.py`): Stop responsive during
  recognition (<1s) and synthesis (<1s); microphone disable and consent
  revocation release the capture device and stop the worker; cancelled
  recognition never executes a stale command; captured conversational speech
  reaches the configured model gateway through the same boundary as typed
  input; displayed and spoken answers carry "Sir" exactly once and match;
  shutdown does not falsely report resource release; the authenticated
  channel boundary reports accurate SPEECH/LISTENING cancellation acks and
  refuses unknown conversation operations; task authority stays separate.
* Backend: 2293 tests / 0 failures / 0 errors / 10 skipped; `mypy aether`
  clean (194 files); `ruff check` + `ruff format --check` clean.
* Desktop: 287 tests / 274 pass / 11 fail / 2 skip, exit code 1 — the 11
  failures are the pre-existing Linux-only crash/restart + metadata-only
  failures (`git_approved_identity_missing`, `git_platform_unsupported`),
  unchanged; lint/typecheck/build exit 0.
* Extension: 15/15 pass, exit 0.
* Existing security restrictions remain intact (metadata-only refusal,
  no-approval-authority allowlist proof, authenticated channel tests all
  green; no security assertion weakened).

### 14.7 Remaining native prerequisites (unchanged)

Windows Part A source/build/synthetic regression and the separately
authorized Part B runtime provisioning/real acceptance remain as recorded in
§13.2.  WebRTC-APM, full-duplex AEC, hardware-aware tuning, real acoustic
measurements and persistent streaming Whisper recognition remain unavailable/
outstanding; no readiness or speech-quality claims are made.

---

## 15. Phase 5 Windows Part A regression closure (2026-12-08) — items A–F resolved over `d6bbfec`

Bounded correction assignment over the published candidate `d6bbfec` (the §14
revision).  Scope: resolve the Windows Part A integration failures together,
honestly; no Phase 5 feature expansion.  `D:\A.E.T.H.E.R` remains untouched.

### 15.1 Owner Windows Part A results (actual, December 8, 2026)

Source: `D:\p5-check-d6bbfec\verification.txt` (owner machine: Windows 11,
CPython 3.12.10, Node 22.22.3, npm 10.9.8, Windows PowerShell 5.1, locked
offline dependencies, synthetic temp roots outside USERPROFILE/AppData).
Verbatim counts:

| Gate | Result |
| --- | --- |
| Backend `pytest --deselect tests/test_model_integration.py` | **2258 passed, 1 failed, 34 skipped, 1 deselected** |
| Desktop `npm test` | **278/9/0 as recorded in the owner artifact** (9 failures enumerated below) |
| Desktop `npm run test:python` | 22 tests, OK |
| Extension `npm test` | 15 tests, pass |
| `ruff check` / `ruff format --check` / `mypy` | pass |
| Desktop `npm run lint` / `npm run typecheck` / `npm run build` | pass |
| `git diff --check` | pass |

Failures and root causes (the complete set for this revision):

* **A — backend, 1 failure.** `test_phase5_channel_voice.py` Stop-ack test:
  `WinError 32` removing `appdb\app.sqlite3` — an owned backend child still
  held the file: process cleanup verified nothing before fixture removal.
* **B — desktop, 7 failures.** `coding-execution-crash.integration.test.ts`
  (6 crash/restart cases) and `coding-execution.integration.test.ts` (the
  dev-interpreter coding flow, incl. the `repository_layout_unsupported`
  case) all at `git_approved_identity_missing`: no independently approved
  Git-runtime identity was provisioned for fixture launches.  **Retraction
  (correction of earlier claims):** these were previously characterised as
  "Linux-only" failures and §13.2 predicted they would pass on Windows.
  Wrong on both counts: missing Git-runtime provisioning is
  platform-independent and the identical failures recurred on Windows.  The
  "11 Linux-only failures" classification is retracted in full; 7 of the 11
  were this defect and 4 were sandbox interpreter-resolution faults (§15.2).
* **C — desktop, 1 failure.** `launch-spec.voice.test.ts` `/opt/aether-runtimes`
  vs `D:\opt\aether-runtimes`: the tests hardcoded POSIX synthetic paths while
  the resolver canonicalises with NATIVE `node:path`.
* **D — desktop, 1 failure.** `startup-refusal.interop.test.ts`: `EBUSY`
  removing `tasks.sqlite3.consumption.sqlite3` — owned backend diagnostic
  processes (the Windows venv launcher tree) were not settled before fixture
  removal.
* **E — backend warning (not counted as a failure).**
  `RuntimeWarning: coroutine 'VerifiedModelPort.submit.<locals>.run' was
  never awaited` surfaced during `test_persistent_recognition_worker_runs_over_
  the_batch_backend`: submitted coroutines could leak when the owned event
  loop closed under a submit/cancel/shutdown race.

### 15.2 Corrections implemented (this candidate)

* **A — verified owned-child settlement.** `settle_owned_process` in
  `backend/tests/test_phase5_channel_voice.py`: stdin close → bounded wait →
  bounded kill+wait fallback → close owned pipe handles → raise if unsettled;
  no sleeps, no ignored errors, no unrelated-process termination.
  `ChannelProcess.close()`, the constructor failure path and the `channel`
  fixture all settle BEFORE temporary storage is removed.  The Stop-ack test
  closes via `channel.close()`.  Stop-ack assertions preserved.
* **B — reviewed test-scoped Git runtime provisioning.** New
  `apps/desktop/tests/support/git-runtime-provisioner.ts` (the full manifest
  format `aether-coding-git-runtime/1`, runtime inventory rules, owner
  identity-review procedure and owner commands are documented in that
  module).  A synthetic approved runtime — inventory + manifest + byte pin,
  per-file SHA-256 identities recorded — is built in a temp root OUTSIDE the
  repository and passed ONLY through fixture launch env
  (`AETHER_CODING_GIT_MANIFEST`, `AETHER_CODING_GIT_MANIFEST_SHA256`).
  Source selection is explicit: `AETHER_TEST_GIT_INSTALL` (owner-reviewed
  install) or the harness git tooling with recorded identities; the channel
  executes only the hash-verified staged copy — never a PATH-discovered
  executable.  Production Git integrity, protected-path controls and
  production pins are unchanged; no production pin is generated or approved.
  The `os.name != "nt"` availability gate in `channel/service.py` `inspect()`
  is removed (it is not an integrity control; the approved-runtime manifest
  and repository layout checks are), and `git_runtime.stage()` restores the
  POSIX exec bit on staged files (content hashes unchanged).  Three latent
  test/client contract drifts unmasked once these tests could run past the
  gate were corrected at the test level (repository-authorize `reviewSha256`,
  sources-authorize scope object, inspection evidence read from
  `reviewText`); no assertion was weakened.
* **C — cross-platform voice launch config tests.** `launch-spec.voice.test.ts`
  now constructs native-platform synthetic absolute paths (POSIX `/opt/...`,
  Windows `D:\...`) and derives every canonical expectation independently
  through the explicit `win32`/`posix` path API — never through the resolver
  under test — with explicit Windows-compatible coverage and an added
  production-validation-preserved case.  All allowlist/runtime-root/asset-
  path/manifest-byte-pin/relative-refusal/malformed-digest/controlled-and-
  metadata-only-exclusion assertions preserved.
* **D — desktop startup diagnostic settlement.** `startup-refusal.interop.test.ts`
  settles every owned backend child with bounded verified cleanup
  (`settleOwnedChild`): graceful EOF, owned process-tree settlement (Windows
  `taskkill /PID <pid> /T /F` on the owned tree only; POSIX owned process
  group), verified exit within a deadline, and only then fixture removal.
  No retrying deletes; no unrelated Python processes are terminated;
  runtime-mismatch classification and fail-closed offline behaviour preserved.
* **E — VerifiedModelPort coroutine settlement.** Submissions that race a
  closing loop close their coroutine explicitly (no never-awaited leak) and
  record an honest `unavailable` operation; owned-loop `close()` drains every
  submission callback into a task, cancels and COLLECTS the tasks before the
  loop stops, and the loop thread closes its loop deterministically.
  New `backend/tests/test_phase5_dispatch_settlement.py` treats the
  `never awaited` RuntimeWarning as a TEST FAILURE and covers immediate
  cancellation, shutdown races, submit-after-shutdown, shared-loop
  non-interference and a concurrent submit/cancel/close storm.
* **F — authority/cancellation linearization.** `voice/service.py` gained a
  short control lock (`_dispatch_lock`) and `_final_admission` revalidation of
  exact session/generation identity, cancellation and consent at the dispatch
  boundary (LLM/conversation dispatch, task dispatch, speech scheduling and
  the synthesis worker start) — the lock is never held across inference or
  blocking device I/O.  `voice_bridge.py` revalidates exact operation
  identity and cancellation atomically with the completion record at the
  speech boundary, so a racing exact-op cancellation or session replacement
  never speaks or resurrects a stale result.  `enable_microphone`,
  `disable_microphone` and `revoke_consent` propagate cancellation to the
  active recognition/synthesis workers (task/conversation registries remain
  separate authority).  Already-admitted effectful operations retain
  safe-checkpoint semantics.  Adversarial deterministic race tests live in
  `test_phase5_dispatch_settlement.py`.
* **G — honest reporting.** The "Linux-only"/"Windows-only" claims in §2,
  §11, §12.5, §13.2 are corrected inline above; the inaccurate revision
  dates "(2026-12-12)" in §13/§14 are corrected to the actual commit dates
  (2026-12-08, per git history).  This section records the actual Dec 8
  Windows results and the actual closure verification.

### 15.3 Closure verification (actual, this candidate over `d6bbfec`)

| Gate | Result | Exit |
| --- | --- | --- |
| Backend `pytest --deselect tests/test_model_integration.py` | **2302 tests, 0 failed, 0 errors, 10 skipped** (junit-verified) | 0 |
| `mypy aether` | no issues (194 files) | 0 |
| `ruff check aether tests` / `ruff format --check` | clean / 338 formatted | 0 / 0 |
| Desktop `npm run lint` / `typecheck` / `build` | clean | 0 |
| Desktop `npm test` | **289 tests, 287 passed, 0 failed, 2 skipped** | 0 |
| Desktop `npm run test:python` | 22 tests, OK (2 environment skips) | 0 |
| Extension `npm test` | **15/15** | 0 |

The 2 desktop skips are the pinned-CPython-3.12.10 acceptance prerequisites
that skip on the 3.11 sandbox interpreter and RUN on the owner's 3.12.10
machine.  Targeted new coverage: `test_phase5_channel_voice.py` +
`test_phase5_final_corrections.py` (22/22) and
`test_phase5_dispatch_settlement.py` (9/9) with zero
never-awaited-coroutine warnings.

### 15.4 Remaining owner-provisioned Windows prerequisites

1. **Windows Part A re-verification of this candidate** (the §13.2 procedure,
   with §15.2's corrections): the A–F fixes are verified on Linux; the owner
   must re-run the consolidated Part A gates on Windows and record counts.
2. **Owner-reviewed Git runtime (optional but recommended):** the provisioner
   runs in harness-tooling mode (recorded identities) unless
   `AETHER_TEST_GIT_INSTALL` is set.  For the owner-reviewed mode, follow the
   identity-review procedure and commands documented in
   `apps/desktop/tests/support/git-runtime-provisioner.ts` (manifest
   `aether-coding-git-runtime/1`, per-file SHA-256 records verified against
   the vendor release, `certutil -hashfile`).
(SUPERSEDED by §16 item 2: Windows provisioning is explicit-only.)
3. **Part B** (runtime/model provisioning at `D:\AETHER-Phase5-Runtimes`,
   real-speech acceptance) remains separately authorized and unrun — no
   readiness or speech-quality claims; unavailable capabilities (WebRTC-APM,
   full-duplex AEC, acoustic measurement, streaming Whisper) unchanged.

## 16. Phase 5 final authority preservation and test integrity (2026-12-08) — bounded correction over `449b100`

One bounded correction (five items), on top of the published `449b100`
checkpoint.  No new voice features, acoustic work, streaming engines, UI
redesigns or unrelated refactoring were introduced; production pins, path
controls, security checks and refused capabilities are unchanged.

### 16.1 The five corrections

1. **Phase 4 production platform restriction restored.**
   `CodingTransportHost.inspect_repository` again refuses with
   `git_platform_unsupported` on non-Windows when no explicit test permit is
   present (the identity-missing gate stays first).  The ONLY permit is an
   explicitly injected `SyntheticGitPlatformBoundary`
   (`backend/aether/coding/synthetic_test_boundary.py`, opaque object,
   provenance `synthetic-test-fixture`), injected in exactly one place: the
   acceptance-fixture composition when a fixture gateway is constructed.
   There is NO environment-variable bypass and production platform support
   was not expanded for tests.

2. **Test Git runtime provenance corrected.**
   `apps/desktop/tests/support/git-runtime-provisioner.ts` now distinguishes
   provenance from approval: `owner-reviewed-manifest` /
   `owner-reviewed-install` (independently reviewed) versus
   `synthetic-test-fixture` (explicitly synthetic; results using it are
   synthetic evidence only).  Windows has NO discovery fallback: provisioning
   requires `AETHER_TEST_GIT_INSTALL` (explicit reviewed runtime directory)
   or `AETHER_TEST_GIT_MANIFEST` + `AETHER_TEST_GIT_MANIFEST_SHA256`
   (independently reviewed manifest and digest, verified byte-for-byte and
   passed through unchanged).  The COMPLETE required inventory is verified:
   the actual runtime executable plus every sibling `*.dll`; a bare
   `cmd\git.exe` launcher directory is refused (`git_runtime_inventory_incomplete`)
   instead of being silently accepted.  The module header documents the
   owner's precise read-only inventory command (PowerShell `Get-FileHash`
   listing) and the four-step reviewed provisioning procedure.  Executables
   are never silently substituted and approved production pins are never
   regenerated; the `reviewSha256`, source-scope and `reviewText` contracts
   of the desktop API are untouched.

3. **Dispatch/cancellation synchronization completed.**
   `disable_microphone()`, `revoke_consent()`, `cancel_listening()` and
   session replacement now participate in the SAME authority protocol as
   `_dispatch_lock`: every authority flip (epoch/permission/session/segmenter/
   lifecycle force) is performed under the lock, while device I/O, playback
   revocation and microphone release stay outside it.  Effect admission is
   indivisible: `_speak` allocates its bounded `DispatchAdmission` record and
   enqueues the synthesis task inside ONE lock hold (validation and enqueue
   cannot straddle a cancellation), the worker re-validates its permit at its
   own admission point, and `wait()` and all inference/device work run
   outside the lock.  Task routing uses the same admission records;
   already-admitted operations retain their safe-checkpoint and receipt
   semantics and are never converted to new dispatches.  Deterministic
   barrier-controlled tests revoke authority BETWEEN the final validation
   and dispatch: `test_phase5_dispatch_settlement.py` now 13/13 (4 new).

4. **Windows test process settlement corrected.**
   `startup-refusal.interop.test.ts` never runs `taskkill` on a pid after the
   original process exited: the root tree is terminated only while the
   ChildProcess is provably alive (pid reuse impossible), and surviving
   descendants are settled only as individually RE-VERIFIED identities
   (Windows pid + creation-date match against a read-only CIM query), without
   `/T`.  Termination operations are bounded (`execFileSync` timeouts) with
   their outcomes inspected (a "not found" result counts as settlement;
   anything else is reported).  Actual descendant settlement is VERIFIED
   (re-queried identities / POSIX group probe) before fixture storage is
   removed; if verification fails the fixture is PRESERVED and the failure
   reported with its path.  No unrelated process is ever terminated.

5. **This checkpoint.**  Commit `56725a16ae3966a570da694c43cacbfb3f873642`
   (parent `449b100eb8d23f69a7bc427b75856515ddef5f45`, tree
   `753ddb8817f7d33cb178270a471e7cd629e257cd`), branch
   `arena/433f20ee-a-e-t-h-e-r`, PR #39 head.  Results below.

### 16.2 Results — LINUX SYNTHETIC RUN (test evidence; separate from Windows acceptance)

All commands exit 0 unless noted.  Runtime interpreter is the sandbox
CPython 3.11; the backend declares 3.12 and `uv --no-sync` reports that
environment note (known harness condition, unchanged).

| Gate | Result | Exit |
| --- | --- | --- |
| Backend `pytest --deselect tests/test_model_integration.py` | **2306 tests, 0 failed, 0 errors, 10 skipped** (includes the 4 new barrier tests) | 0 |
| `mypy aether` | no issues (195 files) | 0 |
| `ruff check` / `ruff format --check` | clean / 339 formatted | 0 |
| Targeted `test_phase5_dispatch_settlement.py` | **13/13** | 0 |
| Targeted barrier set (dispatch + final-corrections + channel-voice + voice service/lifecycle) | 71/71 | 0 |
| Desktop lint/typecheck/build | clean | 0 |
| Desktop `npm test` | **289 tests, 287 passed, 0 failed, 2 skipped** | 0 |
| Desktop `npm run test:python` | 22 tests, OK (2 environment skips) | 0 |
| Extension `npm test` | **15/15** | 0 |

**Synthetic-substitute disclosure (explicit).**  The Git runtime inventory
used in this Linux run is the harness tooling copied under
`provenance: synthetic-test-fixture` — it is NOT an independent operational
approval and the desktop results above are synthetic test evidence.  The
dispatch tests exercise real service code over deterministic in-process port
doubles (gated TTS/STT barriers), not recorded audio or model inference; no
speech-quality or acoustic result is claimed.  Batch recognition only —
streaming Whisper is unavailable and is never claimed.

### 16.3 Windows acceptance status and owner prerequisites

The December 8 owner results (§15.1/§15.2, commit `d6bbfec`) stand for the
PREVIOUS checkpoint; this correction was verified on Linux and must be
re-verified by the owner's Windows Part A run (§13.2 procedure) before any
acceptance claim.  Owner prerequisites for this candidate:

1. **Item 2 Git identity review (required for the Windows coding tests):**
   follow the read-only inventory command and reviewed provisioning
   procedure in `apps/desktop/tests/support/git-runtime-provisioner.ts`
   (complete `git.exe` + `*.dll` listing with SHA-256, vendor-checksum
   review, then `AETHER_TEST_GIT_INSTALL=<Git>\mingw64\bin` or a reviewed
   manifest + digest).  Without it the coding tests fail with
   `git_test_runtime_prerequisite_missing` — that honest failure is the
   designed outcome, never a silent fallback.
2. **Pinned CPython 3.12.10** for the 2 pinned-CPython desktop tests and the
   2 `test:python` skips (owner-side only).
3. **Clean rebuild at `D:\A.E.T.H.E.R`** (outside VS Code terminals) for
   `fsevents.node`-patched binding residue.
4. **Part B** remains separately authorized and unrun; no readiness or
   speech-quality claims.

### 16.4 Preserved guarantees (verified unchanged)

Production manifest byte pins and path validation (root drives, canonical
absolute paths, repo overlap, relative/digest refusals); the exact voice env
allowlist and controlled/metadata-only launch exclusion; protected-root
controls and runtime/companion allowlists; fail-closed offline behaviour and
runtime-mismatch classification; the dedicated Stop authority and
requested-vs-verified cleanup reporting; task-cancellation and receipt
semantics; every security assertion and refusal retained.  Forbidden scope
(main merge, hosted CI, microphone capture, Native-04, AppContainer, Phase
6, production pin changes) untouched.

## 17. Phase 5 final coroutine settlement regression (2026-12-08) — bounded correction over `7343b80`

One bounded BACKEND-only correction (four items) over checkpoint `7343b80`.
No desktop changes, no dependency changes, no Git runtime changes, no
production platform restriction changes; forbidden scope (main merge,
hosted CI, Phase 6, native microphone activation, Native-04, AppContainer)
untouched; `D:\A.E.T.H.E.R` never modified.

### 17.1 Actual Windows verification at checkpoint `7343b80` (owner, 2026-12-08)

Evidence: `D:\p5-check-7343b80\verification.txt`.  Results verbatim:

- Backend: **2272 passed, 1 failed, 33 skipped, 1 deselected, 2 warnings.**
- Desktop: **289 passed, 0 failed, 0 skipped.**
- Desktop Python: **22/22 passed.**
- Extension: **15/15 passed.**
- Ruff lint, formatting, mypy, desktop lint, typecheck, build and git diff
  check all exit 0.  Ten of eleven verification commands passed.
- Official MinGit test archive SHA-256:
  `e3bf78351fe777fba47ddee5950082f8a98bb0f02604fdc7ba3ee2cb68ffa877`.
- Test-only Git manifest SHA-256:
  `3e48698dcbfd0d042385db6368694de79a00ada3eec8ed829d36913f134a6db5`.
- 68 runtime files; valid Authenticode signature.
- All previously failing desktop tests now pass on actual Windows.

The single backend failure was
`test_phase5_dispatch_settlement.py::test_immediate_cancellation_settles_without_coroutine_warning`
(`assert port.cancel_operation(operation_id) is True` returned `False`), and
the two warnings were `RuntimeWarning: coroutine
'VerifiedModelPort.submit.<locals>.run' was never awaited` (surfacing during
`test_phase5_functional_integration.py::test_persistent_recognition_worker_runs_over_the_batch_backend`
at the garbage collection of an earlier leaked coroutine).

### 17.2 The correction

1. **Gateway test double corrected.**  `_HangingGateway.generate_text`
   accepted only `**kwargs`, while the real `ModelGateway` protocol receives
   `messages` POSITIONALLY and `max_tokens` as a KEYWORD argument; the
   resulting immediate `TypeError` raced the cancellation assertion.  The
   double now conforms exactly to the protocol, records its call arguments,
   and the test establishes an ACTUAL cancellable pending generation through
   the gateway's `started` event (deterministic gates, no polling sleeps).
   A separate test retains cancellation issued BEFORE the coroutine begins
   execution (deterministic loop-block barrier proves the submission is
   still queued at cancellation).  Cancellation assertions were strengthened,
   never weakened: outcomes must be genuine `cancelled` records with no
   answer, never an "unavailable" substitute.
2. **Shared-loop coroutine settlement corrected.**  `VerifiedModelPort`
   submission admission now closes ATOMICALLY against shutdown under the
   same lock; every submission (queued coroutines AND materialized tasks) is
   tracked in a bounded registry; `close()` settles this port's OWN work on
   owned AND shared loops by a FIFO-ordered barrier coroutine (deterministic
   - no sleep counting), cancelling AND awaiting each materialized task (a
   cancelled `concurrent` future is never taken as proof the coroutine
   stopped) and reclaiming unmaterialized coroutines outright.  Unrelated
   tasks on a shared inference loop are never stopped or cancelled.
   `Future.cancel()` is never called while holding the lock its synchronous
   done callback acquires (`_prune_ops` returns expired futures to the
   caller, cancelled after release - the expiry-deadlock fix).  Late
   completions can never overwrite a cancellation record.  Operation
   identity and generation binding are unchanged.  Settlement is bounded
   (`SETTLE_TIMEOUT_SECONDS`) and an unverifiable shutdown raises
   `coroutine_settlement_unverified` instead of reporting success.
   `VoiceBridge.shutdown` settles the model port before the shared loop
   closes (the channel exit-stack order already runs it first); the owned
   loop thread's backstop remains bounded and closes the loop only after
   collection.  The single supervised model runtime is unchanged.
3. **Deterministic regression coverage.**  Eight scenarios in
   `test_phase5_dispatch_settlement.py` (now 20/20): cancellation before
   task materialization; cancellation during actual awaited inference;
   completion racing cancellation (both orderings, late completion
   demonstrably never overwrites); submission racing shutdown (storm, every
   admitted operation settles); shared-loop settlement with unrelated tasks
   remaining operational; owned-loop settlement and verified closure;
   expired-operation cancellation without deadlock; and a load test with
   zero never-awaited-coroutine and zero destroyed-pending-task warnings.
   Plus the honest-unverified-shutdown report test.  Every test cleans up
   resources in `finally` blocks even when assertions fail; the shared-loop
   test teardowns now settle the port, stop and CLOSE the loop.  The
   `RuntimeWarning: ... was never awaited` (and pending-task destruction)
   are treated as test failures throughout.
4. **Published** below.

### 17.3 Results — LINUX SYNTHETIC RUN of this correction (separate from Windows acceptance)

All commands exit 0 unless noted.  Sandbox CPython 3.11.2 (backend declares
3.11+; the 3.12 pin is the development target).

| Gate | Result | Exit |
| --- | --- | --- |
| Backend `pytest --deselect tests/test_model_integration.py` | **2313 tests, 0 failed, 0 errors, 11 skipped** | 0 |
| Targeted settlement + functional + corrections + voice suites | **88/88** | 0 |
| `test_phase5_dispatch_settlement.py` repeated 5x | **20/20 each run** | 0 |
| `mypy aether` | no issues (195 files) | 0 |
| `ruff check` / `ruff format --check` | clean / 339 formatted | 0 |

The 11th skip (vs 10 at the previous Linux checkpoint) is
`test_recorded_artifact_digests_match_the_actual_files`, which skips when
the packaged VSIX artifacts are absent from the checkout (this sandbox;
the owner's checkout has them).  Linux synthetic disclosure: tests use
deterministic in-process gateways and loop barriers over real service code;
no model inference, recorded audio, acoustic or speech-quality result is
claimed; batch recognition only - streaming Whisper is unavailable and never
claimed.

### 17.4 Windows status and owner prerequisites

The §17.1 Windows results stand for checkpoint `7343b80`; this correction
(the 1 backend failure + the 2 warnings) is verified on Linux synthetic and
awaits the owner's Windows Part A re-verification (§13.2 procedure) with:
pinned CPython 3.12.10 for the pinned desktop tests; the reviewed Git test
runtime already provisioned (`AETHER_TEST_GIT_INSTALL` / manifest from the
item-2 procedure in `git-runtime-provisioner.ts`); a clean rebuild at
`D:\A.E.T.H.E.R`.  Part B remains separately authorized and unrun; no
readiness or speech-quality claims.  All §16.4 preserved guarantees remain
preserved.

## 18. Phase 5 deterministic expiry test correction (2026-12-08) — isolated test fix over `59b946f`

One isolated correction restricted to the expiry test and documentation.
No production change was needed: independent investigation confirms the
production expiry semantics are correct and were left untouched.  No
architecture rewrite; no desktop, dependency or Git runtime changes; no
main merge, hosted CI, Phase 6, microphone capture, Native-04 or
AppContainer; `D:\A.E.T.H.E.R` untouched.

### 18.1 Actual Windows verification at checkpoint `59b946f` (owner, 2026-12-08)

Evidence: `D:\p5-check-59b946f\verification.txt`.  Results verbatim:

- Backend: **2279 passed, 1 failed, 33 skipped, 1 deselected.**
- Settlement suite: **19 passed, 1 failed in EACH of three consecutive runs.**
- **Zero unawaited-coroutine warnings.  Zero unraisable-exception failures.**
  (The prior checkpoint's two `was never awaited` warnings are confirmed
  eliminated by the §17 settlement correction.)
- Ruff lint: exit 0.  Ruff formatting: 340 files compliant.  Mypy: 198
  source files clean.  Git diff check: exit 0.
- Desktop rerun intentionally deferred; previous Windows desktop evidence
  stands: **289/289 passed at `7343b80`**.

The single failure was
`test_phase5_dispatch_settlement.py::test_expired_operation_cancellation_without_deadlock`
(line 521: `assert outcome.state == "cancelled"` observed `"pending"`).

### 18.2 Diagnosis and correction

Independent source diagnosis: the test monkeypatched
`CONVERSATION_OP_TTL_SECONDS` to `0.0` and assumed `time.monotonic()` had
advanced between submission and polling.  Production `_prune_ops()`
correctly preserves pending operations while `age <= TTL`; when submission
and polling observe the same monotonic-clock value, `age == 0` and `TTL ==
0`, so the operation correctly remains pending.  The test depended on
clock resolution and thread scheduling - a test defect, not a production
defect.

The corrected test is deterministic by construction: the expired
operation's RECORDED submission timestamp is backdated, under the registry
lock, to strictly older than the ACTUAL configured expiry TTL plus a
positive margin (`CONVERSATION_OP_TTL_SECONDS + 10.0`), so the expiry
comparison is decided by the fixture - never by clock resolution or
scheduling.  All required properties are preserved exactly: the
protocol-conformant gateway; the started-event synchronization; the bounded
polling-thread join (deadlock proof); the exact `cancelled`-state assertion;
the exact `operation expired` detail assertion; the idempotent
`cancel_operation(...) is True` assertion; never-awaited-coroutine
enforcement; and finally-block cleanup.  No arbitrary sleeps; no weakened
assertions; production expiry semantics unchanged.  The test now ALSO
verifies the required complement: a second, UNEXPIRED operation remains
`pending` under the same production comparison and is undisturbed by the
idempotent cancel (observed last, since registry-bound hygiene retires aged
SETTLED records on later registry passes - after the exact-identity
assertions).

### 18.3 Results - LINUX SYNTHETIC RUN of this correction (separate from Windows acceptance)

| Gate | Result | Exit |
| --- | --- | --- |
| `test_phase5_dispatch_settlement.py` x10 consecutive | **20/20 each run** | 0 |
| `test_expired_operation_cancellation_without_deadlock` x25 total | pass each | 0 |
| Backend `pytest --deselect tests/test_model_integration.py` | **2313 tests, 0 failed, 0 errors, 11 skipped** | 0 |
| `ruff check aether tests` | clean | 0 |
| `ruff format --check aether tests` | 339 files compliant | 0 |
| `mypy aether` | no issues (195 files) | 0 |

Counts are as measured in this Linux environment; the owner's Windows
inventory counts (340 formatted files, 198 mypy source files) reflect that
checkout's file set and are recorded verbatim in §18.1.  Zero
unawaited-coroutine and zero unraisable-exception warnings in all runs.
Synthetic disclosure: deterministic in-process gateways and registry
fixtures over real service code; no model inference, acoustic or
speech-quality result claimed; batch recognition only - streaming Whisper
is unavailable and never claimed.

### 18.4 Windows status

The correction awaits the owner's Windows Part A re-verification (§13.2
procedure; pinned CPython 3.12.10; the reviewed Git test runtime of §16;
clean rebuild at `D:\A.E.T.H.E.R`).  Part B remains separately authorized
and unrun; no readiness or speech-quality claims.  All §16.4 preserved
guarantees remain preserved.

## 19. Phase 5 restricted integration acceptance record (2026-12-08) — consolidated Windows verification at `a1fd219`

**DOCUMENTATION-ONLY record** of the owner's consolidated Windows regression
verification.  No implementation, test, dependency, runtime-configuration
or approved-pin change accompanies this section.  Candidate:
`a1fd2196729966fd00c0cf9f41c961ecdd91ed3e` (the §18 candidate).

### 19.1 Environment

- Windows 11
- CPython 3.12.10
- Node 22.22.3
- npm 10.9.8
- Separate clean checkout: `D:\aether-p5-d6bbfec`

### 19.2 Backend results (actual)

- **2280 passed, 0 failed, 33 skipped, 1 deselected.**
- Settlement suite: **20/20 in each of three consecutive runs.**
- **Zero unawaited-coroutine warnings.**
- Ruff lint and formatting passed; **340 files formatting-compliant**;
  **mypy clean across 198 source files**.

### 19.3 Desktop results (actual — consolidated runs; not a single 289/289 run)

- Full regression: **284 passed, 5 failed due to
  `git_runtime_verification_timeout`.**
- The five failures were within the six-case coding crash/recovery suite.
- Targeted recheck of all six cases: **6 passed, 0 failed, 0 skipped,
  exit 0**.  Targeted recheck duration: **24613.4154 ms**.
- The recheck used the exact same candidate and the independently reviewed
  MinGit test manifest, with **no timeout changes, source changes or
  security relaxation between runs**.
- Desktop Python: **22/22 passed.**
- **Every desktop test passed across the consolidated runs.**  The
  full-suite result on this candidate is explicitly NOT a single 289/289
  passing run: the full run is **284 passed with 5
  `git_runtime_verification_timeout` failures**, and each of those five
  cases passed in the targeted recheck of the same six-case suite.
- Previous Windows candidate `7343b80` achieved **289/289 desktop tests**,
  desktop build, lint, typecheck and extension **15/15**.  Their source and
  dependency inventories remain unchanged.

### 19.4 Git test runtime (test-only provenance; NOT production runtime approval)

- Official MinGit 2.56.0.4 x64 archive.
- Archive SHA-256:
  `e3bf78351fe777fba47ddee5950082f8a98bb0f02604fdc7ba3ee2cb68ffa877`.
- Test manifest SHA-256:
  `3e48698dcbfd0d042385db6368694de79a00ada3eec8ed829d36913f134a6db5`.
- 68 files; valid Authenticode signature.
- Test-only provenance; not production runtime approval.

### 19.5 Evidence paths (exact)

- `D:\p5-check-a1fd219\verification.txt`
- `D:\p5-check-a1fd219\backend-results.xml`
- `D:\p5-check-a1fd219\git-crash-recheck\verification.txt`

### 19.6 Acceptance disposition

Architect recommendation: **eligible for owner-approved RESTRICTED Phase 5
integration using consolidated Windows evidence.**  Owner approval of the
restricted merge will follow separately.

Explicit limitations — all recorded, none waived:

1. Full single-run desktop regression reliability is not established on the
   final candidate.
2. Git verification timeout sensitivity remains an operational limitation.
3. Native Part B is unrun.
4. Master Specification Phase 5 full operational acceptance remains
   outstanding.
5. Real microphone capture, local model inference, STT/TTS and acoustic
   quality remain unverified.
6. Persistent streaming Whisper and full-duplex AEC remain unavailable.
7. Submission registry retains settled records without demonstrated bounded
   pruning; resolve before unrestricted runtime acceptance.
8. Native-04 and AppContainer remain blocked.
9. No production runtime identity changes.
