
## 13. Functional Integration Closure (2026-12-12) — four blockers resolved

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
3. Run the desktop test suite (`npm test` in `apps/desktop`). Windows expectations: all
   tests pass INCLUDING the 11 crash/restart + metadata-only tests that fail on Linux with
   `git_approved_identity_missing`/`git_platform_unsupported`. If any failure differs from
   the recorded Linux baseline, stop and report it.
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
