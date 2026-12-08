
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
