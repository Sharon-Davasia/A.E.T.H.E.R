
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
