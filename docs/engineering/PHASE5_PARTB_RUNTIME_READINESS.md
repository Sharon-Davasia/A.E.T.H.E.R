# Phase 5 Part B — Real Voice Runtime and Owner Acceptance Readiness

**Date:** 2026-12-07 (UTC) · **Branch:** `arena/433f20ee-a-e-t-h-e-r` ·
**Baseline:** main `6ae96576132ee822364f92da2c11fe4edb67efde` (tree
`a3972588c37a5c02f66a55a5449f3a801ac5cbdb`) — PR #39 merged.
**Target:** the owner's first REAL conversation with AETHER on Windows 11
(i7-14650HX, 16 GB RAM, RTX 4050 Laptop 6 GB VRAM), push-to-talk first.
**This document is the single consolidated Part B deliverable** (WP1–WP5):
runtime readiness audit, verified provisioning inventory, activation-blocker
status, owner PowerShell runbook, and owner speech acceptance protocol.

> **Ground rules preserved.** No synthetic gateway, fake transcript,
> recording-only playback, or simulated speech counts as native acceptance
> evidence. No real microphone capture occurs inside the Arena development
> environment. Nothing below was executed against a microphone or a real
> model: every runtime claim is either a source-level contract reading or a
> digest captured from an official distribution channel, and every
> HuggingFace-hosted artifact is an explicit **owner-review prerequisite**
> (the development environment cannot reach HuggingFace). No hash below was
> invented; no binary was approved without an upstream identity; no model or
> runtime was auto-downloaded.

---

## 0. WP1 — Runtime readiness audit (merged production vs Master Spec)

Adapters, entry points, and their real dependencies were audited in the
merged tree. Everything needed for the first conversation exists in code;
what is missing on any fresh machine is **provisioned runtime assets** and
their **manifest byte pins** (WP2/WP3).

| Capability | Production entry point | Real dependency | Windows state |
|---|---|---|---|
| Conversation model | `model_runtime/supervisor.py` → `llama-server.exe` (exact argv contract: `--model <file> --host 127.0.0.1 --port <p> --alias <model_id> --ctx-size <n> --parallel 1 --n-gpu-layers <n> --no-agent --no-webui-mcp-proxy [--mmproj]`, API key via child env, `WindowsJob` containment) | llama.cpp Windows CUDA build + Qwen3.5-4B Q4_K_M GGUF | **BLOCKED on assets** (WP2); code ready; executable sha256 + build_id verified pre-launch by `ModelManifest.RuntimeCompatibility` |
| Speech recognition | `voice/audio/stt.py` `WhisperCppSTT` — bounded subprocess: `whisper-cli -f <wav> -nt -np`, deadline + kill-on-cancel | whisper.cpp Windows build + ggml model | **BLOCKED on assets** (WP2); code ready |
| Speech synthesis | `voice/audio/tts.py` `KokoroTTS` — lazy `import kokoro_onnx` | `kokoro-onnx` pip package + Kokoro-82M ONNX + voices.bin + voice .npz | **BLOCKED on assets** (WP2); code ready |
| Microphone | `voice/audio/microphone.py` `SoundDeviceMicrophone` — lazy `import sounddevice` | `sounddevice` (bundles PortAudio) | package pin published (WP2); consent-bound capture verified in source (WP3) |
| Playback | `voice/audio/playback.py` `PlaybackEngine` — lazy `import sounddevice` | `sounddevice` | package pin published (WP2) |
| VAD | `voice/audio/vad.py` `EnergyVAD` (default) / `SileroVAD` — `import onnxruntime`, model asset must be verified | energy: none; silero: `onnxruntime` + Silero VAD ONNX | energy default is provision-free; silero optional (WP2) |
| Wake word | `voice/audio/wake_word.py` `DisabledWakeWord` (default) / energy / openWakeWord — `importlib.util.find_spec("openwakeword")` | optional `openwakeword` + weights (non-commercial terms — acceptance §7) | **optional, deferred** (push-to-talk is the first acceptance mode) |
| Piper TTS | `voice/audio/tts.py` `PiperTTS` — unshipped GPL-3.0 fallback | Piper + voice | **not selected** (licensing: only if the owner separately selects and verifies it) |

**Configuration surface (exact, fail-closed):**
`RuntimeSettings.from_env` — `AETHER_BACKEND_PORT` (9931), `AETHER_MODEL_PORT`
(9932; must differ from backend), `AETHER_CONTEXT_TOKENS` (512–4096),
`AETHER_MAX_OUTPUT_TOKENS` (1–512), `AETHER_GPU_LAYERS` (0–256),
`AETHER_MODEL_ROOT`, `AETHER_MODEL_MANIFEST`, `AETHER_LLAMA_SERVER`,
`AETHER_MODEL_STARTUP_TIMEOUT` (1–300), `AETHER_MODEL_REQUEST_TIMEOUT` (1–300).
Voice env allowlist (`voice/production.py` `build_production_voice_service`):
`AETHER_VOICE_MIC` (sounddevice|disabled), `AETHER_VOICE_WAKE`
(disabled|energy|openwakeword), `AETHER_VOICE_VAD` (energy|silero),
`AETHER_VOICE_STT` (whisper_cpp|disabled) + `AETHER_VOICE_STT_RUNTIME(_PATH)` /
`AETHER_VOICE_STT_MODEL(_PATH)`, `AETHER_VOICE_TTS` (kokoro|piper) +
`AETHER_VOICE_KOKORO_RUNTIME/MODEL/VOICE(_PATH)` /
`AETHER_VOICE_PIPER_RUNTIME/VOICE(_PATH)`, `AETHER_VOICE_OUTPUT`
(sounddevice|none), `AETHER_VOICE_SILERO_MODEL(_PATH)`,
`AETHER_VOICE_WAKE_MODEL(_PATH)`, `AETHER_VOICE_RUNTIME_ROOT` (every asset
must resolve STRICTLY under it), and per-asset `*_MANIFEST` +
`*_MANIFEST_SHA256` byte pins (`_manifest_asset` fails closed without them).

**Manifests (actual schemas, in-repo):** `models/manifests/schema.json` —
`ModelManifest` (id/revision/source_repo/license, `ModelFile`
{filename `^[A-Za-z0-9._-]+$`, role weights|projector, size_bytes, sha256},
`RuntimeCompatibility` {project `llama.cpp`, version, build_id,
executable_sha256, cuda_required}, capability record); `VoiceAssetManifest`
schema 1.0 (`voice/manifests.py`) — component levels
code/runtime/weights/model/voice_package with `AssetLicenseRecord`
{spdx_id, component, redistributable, commercial_use, notes} and
`load_pinned_manifest(path, pinned_sha256)` byte-pin enforcement.

**API-compatibility notes (source-verified):**
- The supervisor requires a `llama-server` supporting `--no-agent` and
  `--no-webui-mcp-proxy` (recent builds; the pinned candidate below qualifies).
- `WhisperCppSTT` expects a `whisper-cli` accepting `-f <wav> -nt -np` with
  plain transcription text on stdout (whisper.cpp ≥ v1.6 naming; the older
  `main.exe` name is not used).
- `kokoro-onnx` is imported as module `kokoro_onnx`; `sounddevice` and
  `onnxruntime` are lazy imports — a missing package surfaces as a clear
  runtime-unavailable record, never a crash.

---

## 1. WP2 — Verified runtime provisioning inventory
**Provisioning root: `D:\AETHER-Phase5-Runtimes`** (never modify
`D:\A.E.T.H.E.R`). Dev-environment probes ran 2026-12-07 UTC against PyPI
JSON metadata and GitHub Releases API (`api.github.com`) — the published
digests below are those channels' own SHA-256 values for the exact asset
names; the owner RE-VERIFIES every downloaded file against the value in this
table (and the upstream identity) before it is admitted. Any mismatch =
refuse the file.

### 1.1 Python packages (installed into the owner's AETHER Python 3.12 venv)

| Package (module) | Version | Exact wheel | Size (bytes) | Published SHA-256 (PyPI) | License / local-use |
|---|---|---|---|---|---|
| `sounddevice` | 0.5.6 | `sounddevice-0.5.6-py3-none-win_amd64.whl` | 1,009,630 | `7f4162f514f007b0bf25a3ccfed3f1705bc2ec311888a90232729eec4f57a4f4` | MIT (bundles PortAudio binaries — same terms) |
| `kokoro-onnx` | 0.6.1 | `kokoro_onnx-0.6.1-py3-none-any.whl` | 26,084 | `50c8de4950d601df41428ee5462a48c8a78bef441bf671f2492e070ef44d8a32` | MIT |
| `onnxruntime` (Silero VAD) | 1.32.0 | `onnxruntime-1.32.0-cp312-cp312-win_amd64.whl` | 16,698,767 | `efe7456952c243a05a53d5b8732953625144642c2f3989094277f6217f0c0c40` | MIT |
| `openwakeword` (optional) | 0.6.0 | `openwakeword-0.6.0-py3-none-any.whl` | 60,690 | `6f423a4e3ae9dd0e3cd12b50ff8abf69679f687b4ab349d7c82c021c0e2abc9d` | code: per PyPI classifiers; **weights carry separate non-commercial/share-alike terms (acceptance §7) — optional and deferred** |

Transitive dependencies (numpy, scipy, etc.) resolve through pip against
these pinned top-level wheels; the owner verifies the resolution report
(`pip freeze`) against `docs/engineering/PHASE5_OWNER_PRELAUNCH_TEST_MATRIX.md`
expectations. CPython target: 3.12 (cp312 wheel above matches the owner tool
chain in §19: CPython 3.12.10).

### 1.2 Native runtimes (Windows x64)

**llama.cpp** — release `b13071` (2026-12-08; tag → commit
`309dc3403ad7ce504ef0dec3d3cae079d08e0616`) — license: MIT (code); NVIDIA
CUDA redistributables under NVIDIA EULA (runtime package):

| Asset (exact name) | Size (bytes) | Published SHA-256 (GitHub release digest) |
|---|---|---|
| `llama-b13071-bin-win-cuda-12.4-x64.zip` | 376,896,868 | `efff30e2301cd11c7f8146f1b976dadfea65c47ad3eea880d7158d3c13b86711` |
| `cudart-llama-bin-win-cuda-12.4-x64.zip` | 391,443,627 | `8c79a9b226de4b3cacfd1f83d24f962d0773be79f1e7b75c6af4ded7e32ae1d6` |

Windows compatibility: CUDA 12.4 build targets RTX 40-series (sm_89 —
RTX 4050 Laptop) and requires an NVIDIA driver with CUDA 12.4 support
(GeForce ≥ 550 series). The zip contains `llama-server.exe` (the only binary
the supervisor launches); the cudart zip supplies the CUDA DLLs that must sit
beside it or on PATH. The `ModelManifest` record for the model must carry
this build's `build_id` (`b13071`) and the **file** SHA-256 of
`llama-server.exe` (measured after extraction — see runbook step 4).

**whisper.cpp** — the newest tagged release `v1.9.6` (tag
`00c1630c14fc8fc187aa4c5ae3975d81ac2e6517`) ships **no binary assets**
(source-only). The newest immutable build tag that publishes Windows
binaries with GitHub release digests is **`b5907`** (2026-11-20) — license MIT:

| Asset (exact name) | Size (bytes) | Published SHA-256 (GitHub release digest) | Use |
|---|---|---|---|
| `whisper-blas-bin-x64.zip` | 21,955,392 | `98a4691eb23a3a2afe91b0773bea5b2b4bcd5e7432a49e588724e84268711f11` | **recommended first-conversation runtime** (CPU + BLAS; `whisper-cli.exe`) |
| `whisper-bin-x64.zip` | 9,168,428 | `ecca07b277d943e9b9f4712856a144b857271a6b333104e511e1988e80db582b` | CPU without BLAS (fallback) |
| `whisper-bin-win-cuda-12.4.0-x64.zip` | 735,571,214 | `34f872ce724ca1ff0a4afca481853e5ee74250f8cb22153e499f953562846039` | optional GPU recognition (shares the CUDA 12.4 stack) |

### 1.3 Owner-review prerequisites (upstream identity/revision NOT
establishable from this environment — HuggingFace unreachable)

Each item below must be fetched by the owner from the named official repo,
hashed, license-reviewed, and recorded in the matching manifest before the
runbook proceeds past step 3. **No value may be filled in from memory or
guessed.**

| Asset | Official source (owner-verified identity required) | Required record |
|---|---|---|
| `Qwen3.5-4B-Q4_K_M.gguf` | `ggml-org/Qwen3.5-4B-GGUF` (HF) | exact revision, filename, size, SHA-256, license + local-use terms → `ModelManifest` per `models/manifests/schema.json` |
| `kokoro-82M.onnx`, `voices.bin`, voice `.npz` (e.g. `af_heart`) | kokoro-onnx model repository (`thewh1teagle/kokoro-onnx`, HF) | revision + SHA-256 + license for model, voices file, and each voice package → `VoiceAssetManifest` 1.0 |
| whisper ggml model (e.g. `ggml-small.en.bin` or `ggml-medium.en.bin`) | `gggerganov/whisper.cpp` (HF) | revision + SHA-256 + MIT license → `VoiceAssetManifest` 1.0 |
| Silero VAD ONNX (optional) | `snakers4/silero-vad` (MIT) | revision + SHA-256 → `VoiceAssetManifest` 1.0 |
| openWakeWord pretrained weights (optional, deferred) | `dscripka/openwakeword` / openWakeWord docs | revision + SHA-256 + **non-commercial/share-alike weight terms** → `VoiceAssetManifest` 1.0 |

Owner verification command for every downloaded file (runbook step 3):

```powershell
Get-FileHash -Algorithm SHA256 .\Qwen3.5-4B-Q4_K_M.gguf
```

### 1.4 Dependency closure for `D:\AETHER-Phase5-Runtimes`

```
D:\AETHER-Phase5-Runtimes\
  models\Qwen3.5-4B-Q4_K_M.gguf                (owner-reviewed; WP2 §1.3)
  models\manifest.json                          (ModelManifest — schema.json; executable_sha256 of llama-server.exe)
  llama.cpp\llama-server.exe + DLLs             (b13071 cuda-12.4 zip + cudart zip)
  whisper.cpp\whisper-cli.exe + DLLs            (b5907 whisper-blas-bin-x64.zip)
  whisper-models\ggml-*.bin                     (owner-reviewed; §1.3)
  kokoro\kokoro-82M.onnx, voices.bin            (owner-reviewed; §1.3)
  kokoro\voices\*.npz                           (owner-reviewed; §1.3)
  silero\silero_vad.onnx                        (optional; §1.3)
  manifests\*.json + .sha256 pins               (VoiceAssetManifest 1.0; byte pins for AETHER_VOICE_*_MANIFEST_SHA256)
```

Full dependency closure by layer: OS = Windows 11 x64 + NVIDIA driver
(≥ 550) for the CUDA build; Python 3.12 venv with the four wheels in §1.1;
Node 22 + npm for the desktop shell; the AETHER repository checkout
(verification checkout — runbook step 1). Every asset referenced through
`AETHER_VOICE_RUNTIME_ROOT=D:\AETHER-Phase5-Runtimes` must resolve strictly
under that root (production containment — assets outside are refused).

---

## 2. WP3 — Activation blockers

### 2.1 RESOLVED in this change: submission-registry resource retention

`VerifiedModelPort` (backend/aether/channel/voice_bridge.py) retained every
settled submission entry (`_submissions`) for the life of a long-running
process — settled entries were never pruned (documented as the gating
limitation in `PHASE5_VOICE_AMBIENT_ACCEPTANCE.md` §19). **Resolved:** a
submission's registry entry is now settled and removed at the exact moment
its coroutine stops — every exit path (completion, exception, or a late
completion after the concurrent future was cancelled) — so the registry is
bounded by LIVE owned work only. Cancellation alone deliberately does not
prune: while the coroutine may still be alive the entry stays registered
(ownership is retained until demonstrated settlement). Verified by
`test_submission_registry_is_bounded_by_live_work_only` plus the existing
settlement suite (21/21, three consecutive runs) and the full backend
regression (2315 tests, 0 failures, 0 errors, 12 skipped, exit 0). Operation
records (`_ops`) keep their existing bounded-pruning and expiry semantics
unchanged; public APIs unchanged.

### 2.2 Verified in source (no change required)

- **Desktop→backend launch path carries model/speech configuration.**
  `apps/desktop/electron/launch-spec.ts` forwards the exact voice env
  allowlist (`AETHER_VOICE_MIC/WAKE/VAD/STT/TTS/OUTPUT`, `AETHER_VOICE_*_PATH`
  keys, `AETHER_VOICE_SILERO_MODEL`, `AETHER_VOICE_WAKE_MODEL`,
  `AETHER_VOICE_RUNTIME_ROOT` — resolved) and the model keys
  (`AETHER_MODEL_ROOT`, `AETHER_MODEL_MANIFEST`, `AETHER_LLAMA_SERVER`) into
  the backend process; the backend consumes them through
  `RuntimeSettings.from_env` and `build_production_voice_service`
  (fail-closed `_manifest_asset` pins).
- **Microphone capture is consent-bound.** Open/capture requires a granted
  session consent through `MicrophonePermissionController`; disabling the
  microphone propagates cancellation to active workers (settlement suite F).
- **No raw-audio retention.** `WhisperCppSTT` writes a 0600 ephemeral WAV in
  a private temp directory (`tempfile.mkstemp(prefix="aether-stt-")`,
  `chmod 0o600`) and deletes it on every path (`os.unlink` in success and
  error paths); it is never stored under the workspace, model root, or any
  persistent store (`docs/engineering/MODEL_INSTALLATION.md` privacy
  contract).
- **Stop/privacy controls.** Stop acknowledges `requested` vs verified
  completion separately; shutdown settles every owned submission before loop
  closure; microphone disable/consent revoke are terminal for capture.

### 2.3 Remaining preconditions (require the OWNER, outside Arena)

1. Owner-reviewed runtime assets and manifest byte pins (WP2 §1.3) — nothing
   runs without them (fail closed by design).
2. Windows execution of the runbook below (WP4) — the Arena environment is
   Linux and cannot exercise PortAudio, CUDA, or the real model stack.

---

## 3. WP4 — Owner PowerShell runbook (exact commands)

Run on the owner's Windows 11 machine. Push-to-talk first: wake-word is
disabled in this runbook. **Abort on any hash mismatch or manifest pin
failure** — the system is designed to refuse unverified assets; do not
override it.

**Step 1 — Verify the source candidate (separate verification checkout).**
```powershell
mkdir D:\aether-verify; cd D:\aether-verify
git clone https://github.com/Sharon-Davasia/A.E.T.H.E.R.git .
git rev-parse HEAD            # must equal the reviewed commit
git status --porcelain        # must be empty
```

**Step 2 — Prepare reviewed runtime assets (owner-authorized download).**
Download from the official sources ONLY (§1.1–§1.3), then verify every file:
```powershell
Get-FileHash -Algorithm SHA256 .\llama-b13071-bin-win-cuda-12.4-x64.zip   # efff30e2…6711
Get-FileHash -Algorithm SHA256 .\cudart-llama-bin-win-cuda-12.4-x64.zip  # 8c79a9b2…e1d6
Get-FileHash -Algorithm SHA256 .\whisper-blas-bin-x64.zip                 # 98a4691e…8f11
```
Compare against §1.2 exactly. For §1.3 assets, compare against the
owner-recorded official revision/hash — then extract the zips and lay out
`D:\AETHER-Phase5-Runtimes` per §1.4. Measure the extracted binaries
(`Get-FileHash .\llama.cpp\llama-server.exe`) and record their SHA-256 in
`models\manifest.json` (`RuntimeCompatibility.executable_sha256`,
`build_id: "b13071"`).

**Step 3 — Configure the approved local environment.**
```powershell
cd D:\aether-verify\backend
py -3.12 -m venv .venv
.\.venv\Scripts\python -m pip install --upgrade pip
# pin exactly the §1.1 wheels (verify hashes against the PyPI values):
.\.venv\Scripts\python -m pip install `
  ".\..\requirements"  # or explicit: sounddevice==0.5.6 kokoro-onnx==0.6.1 onnxruntime==1.32.0
.\.venv\Scripts\python -m pip freeze > D:\AETHER-Phase5-Runtimes\pip-freeze.txt
```
Create the voice manifest pins under `D:\AETHER-Phase5-Runtimes\manifests\`
(VoiceAssetManifest 1.0 for each asset in §1.4) and write each manifest's
own SHA-256 beside it (`*.sha256`).

**Step 4 — Set the approved configuration (fail-closed contract).**
```powershell
$env:AETHER_BACKEND_PORT = "9931"
$env:AETHER_MODEL_PORT   = "9932"          # must differ from backend
$env:AETHER_CONTEXT_TOKENS = "4096"
$env:AETHER_MAX_OUTPUT_TOKENS = "256"
$env:AETHER_GPU_LAYERS = "32"              # tune after first run; 0 = CPU-only
$env:AETHER_MODEL_ROOT = "D:\AETHER-Phase5-Runtimes\models"
$env:AETHER_MODEL_MANIFEST = "D:\AETHER-Phase5-Runtimes\models\manifest.json"
$env:AETHER_LLAMA_SERVER = "D:\AETHER-Phase5-Runtimes\llama.cpp\llama-server.exe"

$env:AETHER_VOICE_RUNTIME_ROOT = "D:\AETHER-Phase5-Runtimes"
$env:AETHER_VOICE_MIC = "sounddevice"
$env:AETHER_VOICE_WAKE = "disabled"        # push-to-talk first
$env:AETHER_VOICE_VAD = "energy"           # silero only after owner review
$env:AETHER_VOICE_STT = "whisper_cpp"
$env:AETHER_VOICE_STT_RUNTIME = "D:\AETHER-Phase5-Runtimes\whisper.cpp\whisper-cli.exe"
$env:AETHER_VOICE_STT_MODEL = "D:\AETHER-Phase5-Runtimes\whisper-models\ggml-small.en.bin"
$env:AETHER_VOICE_TTS = "kokoro"
$env:AETHER_VOICE_KOKORO_MODEL = "D:\AETHER-Phase5-Runtimes\kokoro\kokoro-82M.onnx"
$env:AETHER_VOICE_KOKORO_VOICE = "D:\AETHER-Phase5-Runtimes\kokoro\voices.bin"
$env:AETHER_VOICE_OUTPUT = "sounddevice"
# byte-pin EVERY voice asset (values = SHA-256 of each manifest file):
$env:AETHER_VOICE_STT_RUNTIME_MANIFEST = "D:\AETHER-Phase5-Runtimes\manifests\whisper-runtime.json"
$env:AETHER_VOICE_STT_RUNTIME_MANIFEST_SHA256 = "<sha256-of-that-manifest>"
$env:AETHER_VOICE_STT_MODEL_MANIFEST = "D:\AETHER-Phase5-Runtimes\manifests\whisper-model.json"
$env:AETHER_VOICE_STT_MODEL_MANIFEST_SHA256 = "<sha256-of-that-manifest>"
$env:AETHER_VOICE_KOKORO_MODEL_MANIFEST = "D:\AETHER-Phase5-Runtimes\manifests\kokoro-model.json"
$env:AETHER_VOICE_KOKORO_MODEL_MANIFEST_SHA256 = "<sha256-of-that-manifest>"
$env:AETHER_VOICE_KOKORO_VOICE_MANIFEST = "D:\AETHER-Phase5-Runtimes\manifests\kokoro-voice.json"
$env:AETHER_VOICE_KOKORO_VOICE_MANIFEST_SHA256 = "<sha256-of-that-manifest>"
```

**Step 5 — Start AETHER from the verification checkout.**
```powershell
cd D:\aether-verify\apps\desktop
npm install
npm run build
npm run start        # launches the desktop shell; it spawns the backend with
                     # the allowlisted env above (launch-spec.ts)
```

**Step 6 — Confirm model-server readiness.** In a second terminal:
```powershell
curl.exe http://127.0.0.1:9932/health     # llama-server readiness probe
# backend log must show: manifest verified, llama-server started (b13071),
# startup probe passed within AETHER_MODEL_STARTUP_TIMEOUT.
```
A failure here must surface as an honest unavailable record — treat it as a
stop, not a warning.

**Step 7 — Real audible greeting.** Confirm the desktop shows AETHER idle and
you hear the greeting spoken through the default output device (Kokoro
voice). No greeting = stop and check the backend log and `AETHER_VOICE_OUTPUT`.

**Step 8 — Explicit microphone consent.** Grant consent in the desktop UI when
prompted. Windows privacy settings must permit the desktop app's microphone
access (Settings → Privacy → Microphone). Consent is per-session and
revocable; the capture path refuses to open without it.

**Step 9 — First push-to-talk conversation.** Use the push-to-talk control,
speak one clear question, release, and wait for the canonical response (one
response, displayed and spoken, addressed "Sir" exactly once). Then two
follow-ups and one interruption (talking over a response and stopping it).

**Step 10 — Disable the microphone and clean up.** Disable the microphone in
the UI (consent revoke), then close the desktop app. Verify settlement:
```powershell
tasklist | findstr /i "llama-server whisper-cli"   # must return nothing after shutdown
Remove-Item -Recurse -Force $env:TEMP\aether-stt-*  # normally empty: ephemeral WAVs self-delete
```
Only after the process check is clean may `D:\AETHER-Phase5-Runtimes` temp
files be reviewed. Never delete or modify `D:\A.E.T.H.E.R`.

---

## 4. WP5 — Owner speech acceptance protocol

Record observations honestly; every row is measured vs the stated target.
Synthetic or recorded playback is NOT evidence — this protocol runs only
against the live system from §3. Wispr Flow is a recognition-quality
reference only; the expected composure is "Jarvis-like" — calm, brief,
respectful — not an actor's voice.

| # | Criterion | Method | Target |
|---|---|---|---|
| 1 | Recognition accuracy (accent) | 10 push-to-talk utterances, owner's natural accent | ≥ 9/10 transcribed with intent intact (Wispr Flow-level reference) |
| 2 | Transcription fidelity | compare heard words to on-screen transcript | proper nouns and numbers correct or visibly flagged |
| 3 | Intent handling | ask time/navigation/model questions + one unsupported request | correct action or honest refusal; never claims granted permissions or completed side effects |
| 4 | Mandatory address | every spoken response | "Sir" exactly once per response — no more, no fewer |
| 5 | Prosody | listen to 3 responses | calm, brief, natural phrasing (Jarvis-like composure); no actor impression |
| 6 | Latency | stopwatch: release of push-to-talk → first spoken audio | target ≤ 2 s small.en / ≤ 4 s medium.en on this hardware; record measured |
| 7 | Endpointing & interruption | talk over a long response; use Stop | response halts promptly; Stop ack distinguishes `requested` from verified completion |
| 8 | Follow-up coherence | 2-context follow-up ("and tomorrow?", "the second one") | context retained across the bounded window |
| 9 | Noise robustness | one utterance with steady background noise | either correct transcription or an honest low-confidence behavior |
| 10 | Offline behavior | disconnect network, repeat 2 utterances | identical local behavior; no cloud call attempted or claimed |
| 11 | Safe folder navigation | ask to open a permitted folder; ask for one outside the roots | permitted action with receipt; out-of-scope request refused safely |
| 12 | Mic disable & shutdown | step 10 of §3 | capture stops immediately; no `llama-server`/`whisper-cli` processes remain; no `aether-stt-*` WAVs remain in `%TEMP%` |
| 13 | Privacy boundary | inspect `%TEMP%` and workspace during/after the session | no raw audio retained anywhere (ephemeral WAV 0600 → deleted) |
| 14 | Resource reality | Task Manager during a response | GPU used by llama.cpp per `AETHER_GPU_LAYERS`; no runaway memory growth after 20 submissions |

Disposition: the first native conversation is accepted when rows 1–14 are
recorded with measured values and no synthetic substitution. Wake-word and
acoustic tuning are explicitly out of scope for this acceptance (later
phase).

---

## 5. Evidence, limitations, and disposition

**Evidence for this report:** source audit of the merged baseline
`6ae96576` (paths cited inline); PyPI JSON metadata and GitHub Releases API
digests (probed 2026-12-07 UTC, §1); test evidence from the change in this
branch: `backend/tests/test_phase5_dispatch_settlement.py` 21/21 × 3 runs
exit 0; full backend suite 2315 tests / 0 failures / 0 errors / 12 skipped
exit 0 (junit `/tmp/junit-partb.xml`); `ruff check` clean; `mypy aether`
195 source files clean. The 12th skip is the recorded-artifact digest test
(self-skipping without rebuilt VSIX artifacts in this environment).

**Limitations (honest):**
1. HuggingFace-hosted artifacts (§1.3) were NOT downloaded and NOT hashed
   here — owner-review prerequisites only. Their sizes/hashes are
   deliberately absent until the owner measures them.
2. The wheel digests are PyPI's published values and the native-runtime
   digests are GitHub's published release digests, captured over the network
   from those official channels; the owner re-verifies each downloaded file
   against them (any mismatch = refuse).
3. No microphone, CUDA device, or Windows host exists in the development
   environment — WP3's Windows execution and WP5's speech protocol are
   owner-executed (WP4 runbook).
4. Piper is not provisioned (GPL-3.0 fallback; separate owner selection).
5. openWakeWord is optional and deferred (weights carry non-commercial
   terms); push-to-talk is the first acceptance mode by design.
6. The whisper.cpp recommendation pins build tag `b5907` because the newer
   `v1.9.6` tag publishes no Windows binaries; if the owner prefers a newer
   build, re-verify digests against that build's release page.

**Disposition:** the merged production surface plus this change are ready
for the owner's real Windows conversation once the §1.3 owner-review
prerequisites are satisfied. The one activation blocker fixable in code
(submission-registry retention) is resolved in this change with demonstrated
bounded pruning; the remaining blockers are asset provisioning and
owner-side execution only.
