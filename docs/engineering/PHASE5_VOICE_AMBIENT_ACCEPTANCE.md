# Phase 5 — Local Voice + Ambient Desktop UX: Acceptance and Traceability

**Status: source-complete, Linux/synthetic verified; native Windows acceptance NOT run.** This
document is the Phase 5 status ledger, requirement→test traceability, permission/privacy model,
runtime and licence review, and the consolidated Windows acceptance procedure. Per `STATUS.md`
policy, no latency, acoustic, memory or benchmark numbers are reported: none were measured on
authorized hardware. Phase 5 acceptance is **not claimed** until the Windows gate below is
executed and recorded.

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

## 2. Test evidence (Linux synthetic; commands verbatim)

Backend (`backend/`, `uv run --no-sync python -m pytest --deselect tests/test_model_integration.py`):

* Full suite: **2205 passed, 11 skipped, 1 deselected, 1 warning** — baseline 2065 + 140 new.
* New Phase 5 files (140 tests): `test_phase5_voice_contracts.py`, `test_phase5_voice_lifecycle.py`,
  `test_phase5_wake_vad.py`, `test_phase5_stt_tts_manifests.py`, `test_phase5_playback_followup_notifications.py`,
  `test_phase5_intent_boundary.py`, `test_phase5_task_interruption.py`, `test_phase5_resource_policy.py`,
  `test_phase5_voice_service.py` (21 end-to-end pipeline tests).
* `ruff check`, `ruff format --check`, `mypy`: clean (188 source files).

Desktop (`apps/desktop/`, `npm run lint`, `npm run typecheck`, `npm run build`, `npm test`):

* Lint/typecheck/build clean. `npm test`: **259 passed, 2 skipped, 11 failed** — the 11 failures are
  the pre-existing Windows-only native gates (`coding-execution-crash.integration`,
  `coding-execution.integration`, `launch-spec.metadata-only` real-backend cases) which fail
  identically at the pristine baseline in this Linux sandbox (`git_approved_identity_missing`,
  `git_platform_unsupported`, backend launch environment). Not Phase 5 regressions.
* New Phase 5 files (35 tests, all passing): `tests/voice-contracts.test.ts`,
  `tests/notification-policy.test.ts`, `tests/push-to-talk.test.ts`, `tests/ambient-window.test.ts`,
  `tests/voice-provider.test.ts`.
* `npm run test:python` (desktop): 22 passed, 2 skipped. VS Code extension compile + 15/15 tests pass.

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

## 10. Consolidated Windows acceptance procedure (owner-run; record results)

Prereqs: Windows 11 on the target machine, backend pinned deps installed, `D:\A.E.T.H.E.R`
workspace, real runtime assets provisioned per `MODEL_INSTALLATION.md` and the Phase 5 manifests,
approved git identity configured, and the full backend suite green (2,042 / 34 skipped bar).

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
