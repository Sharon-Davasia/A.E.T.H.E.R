# Phase 5 Part B — Executable Provisioning and Native Acceptance Procedure

**Date:** 2026-12-07 (UTC) · **Branch:** `arena/433f20ee-a-e-t-h-e-r` ·
**Baseline:** PR #40 commit `3e9ac5e47ac7b3258f4fbef4df0ccd30831bb8e9`.
**Target:** the owner's first REAL conversation with AETHER on Windows 11
(i7-14650HX, 16 GB RAM, RTX 4050 Laptop 6 GB VRAM), output-only first,
push-to-talk second.
**This document is the single consolidated Part B deliverable**, revised
after independent review: runtime readiness audit, verified provisioning
inventory (with the reviewed identities below), corrected launch
configuration, reproducible dependency closure, executable preparation
script, native privacy closure, and the owner acceptance procedure.

> **Ground rules preserved.** No synthetic gateway, fake transcript,
> recording-only playback, or simulated speech counts as acceptance evidence.
> No real microphone capture occurs inside the Arena development environment.
> No hash below was invented; every identity is either reviewed by the owner
> (marked *reviewed*) or published by the official distribution channel
> (marked *published digest*). Nothing is auto-downloaded without the owner's
> explicit `-Download`/`npm ci` action.

---

## 0. WP1 — Runtime readiness audit (unchanged from PR #40)

| Capability | Production entry point | Real dependency | State |
|---|---|---|---|
| Conversation model | `model_runtime/supervisor.py` → `llama-server.exe` (exact argv contract, exec sha256 + build_id verified pre-launch) | llama.cpp Windows CUDA build + Qwen3.5-4B Q4_K_M GGUF | ready; Qwen identity PENDING (§2.3) |
| Speech recognition | `voice/audio/stt.py` `WhisperCppSTT` — bounded `whisper-cli -f <wav> -nt -np` | whisper.cpp b5907 BLAS + ggml-small.en.bin | ready (§2) |
| Speech synthesis | `voice/audio/tts.py` `KokoroTTS` — lazy `kokoro_onnx`, executing-package identity bound to the reviewed runtime installation | `kokoro-onnx` 0.6.1 + `kokoro-v1.0.onnx` + `voices-v1.0.bin` | ready (§2) |
| Microphone / playback | lazy `sounddevice` | `sounddevice` 0.5.6 win_amd64 (PortAudio bundled) | ready |
| VAD | `energy` default / `SileroVAD` (`onnxruntime`) | energy: none | energy default first |
| Wake word | disabled first (push-to-talk) | optional `openwakeword` (weights non-commercial) | deferred |
| Piper | unshipped GPL-3.0 fallback | — | not selected |

Configuration surface and fail-closed manifest pinning (`_manifest_asset`,
strict `AETHER_VOICE_RUNTIME_ROOT` containment, `ModelManifest` /
`VoiceAssetManifest` schemas) are unchanged from the merged baseline.

---

## 1. WP2 — Verified runtime provisioning inventory

Provisioning root: **`D:\AETHER-Phase5-Runtimes`** (never modify
`D:\A.E.T.H.E.R`; the owner's regression venv is preserved — the reviewed
runtime environment is a SEPARATE venv at `D:\AETHER-Phase5-Runtimes\py312`).

### 1.1 Six verified assets (owner-staged; every byte re-verified by the
preparation script against these identities)

| Asset | Identity | Size | SHA-256 | Provenance |
|---|---|---|---|---|
| llama.cpp CUDA runtime | `llama-b13071-bin-win-cuda-12.4-x64.zip` | 376,896,868 | `efff30e2301cd11c7f8146f1b976dadfea65c47ad3eea880d7158d3c13b86711` | *published digest* (GitHub release b13071 → commit `309dc3403ad7ce504ef0dec3d3cae079d08e0616`) — reviewed ✅ |
| llama.cpp CUDA deps | `cudart-llama-bin-win-cuda-12.4-x64.zip` | 391,443,627 | `8c79a9b226de4b3cacfd1f83d24f962d0773be79f1e7b75c6af4ded7e32ae1d6` | *published digest* — reviewed ✅ |
| whisper.cpp runtime | `whisper-blas-bin-x64.zip` (b5907) | 21,955,392 | `98a4691eb23a3a2afe91b0773bea5b2b4bcd5e7432a49e588724e84268711f11` | *published digest* — reviewed ✅ |
| whisper model | `ggml-small.en.bin` @ `ggerganov/whisper.cpp` rev `c521a4b02f422512d734391fdf08bb08c0862f68` | (measured at staging) | `c6138d6d58ecc8322097e0f987c32f1be8bb0a18532a3f88f734d1bbf9c41e5d` | **reviewed** |
| Kokoro synthesis model | `kokoro-v1.0.onnx` @ `thewh1teagle/kokoro-onnx` tag `model-files-v1.1` | 325,505,369 | `beb0d1848dee9a49da392cc3df26958d46cfa35d321edf434f52949153f0df3a` | **reviewed** |
| Kokoro voice package | `voices-v1.0.bin` (same tag) | 28,214,398 | `bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d` | **reviewed** |

**Correction (independent review):** the official Kokoro examples use exactly
these two files together (`Kokoro(model_path, voices_path)`). **No separate
npz voice asset exists or is required** — the earlier PR #40 wording is
withdrawn. Windows compatibility: CUDA 12.4 build targets sm_89 (RTX 4050
Laptop), NVIDIA driver ≥ 550 series; whisper BLAS build is CPU. Licenses:
llama.cpp/whisper.cpp MIT (code); CUDA redistributables under the NVIDIA
EULA; Kokoro-82M weights Apache-2.0 (via `model-files-v1.1`); ggml models MIT
(whisper.cpp).

### 1.2 Pinned Python 3.12 dependency closure (hash-checking only)

Exact wheel identities and hashes: `scripts/phase5-win-py312.lock` (16
packages resolved from official PyPI metadata 2026-12-07). Owner activation
NEVER uses an unrestricted resolver:

```
python -m pip install --no-index --find-links <wheelhouse> --require-hashes -r phase5-win-py312.lock
```

Closure (selected entries; the lock is authoritative): `sounddevice-0.5.6-py3-none-win_amd64.whl` (bundles PortAudio), `cffi 2.1.1` + `pycparser 3.12`, `kokoro_onnx 0.6.1`, `espeakng_loader 0.2.4` (bundles espeak-ng binaries), `numpy 2.5.5` cp312, `phonemizer 3.6.0`, `joblib 1.6.0`, `cloudpickle 3.1.3`, `attrs 26.1.0`, `dlinfo 2.0.0`, `typing-extensions 4.16.0`, `onnxruntime 1.32.0` cp312, `flatbuffers 25.12.19`, `packaging 26.4`, `protobuf 7.36.2`.
**Licensing closure (required by review):** kokoro-onnx MIT; **phonemizer
GPL-3.0-or-later** (runs in-process with the backend) and **espeak-ng
GPL-3.0** (bundled by espeakng-loader) — local owner use is permitted;
redistributing the combined runtime triggers GPL-3.0 obligations. NumPy
BSD-3; onnxruntime MIT; cffi MIT; pycparser BSD-3; sounddevice/PortAudio MIT;
everything else per the lock header.

### 1.3 Electron executable availability

Desktop tests/start require the Electron 44.11.5 binary (`node_modules/electron/dist`),
which `--ignore-scripts` installs never fetch. One-time, online, BEFORE the
campaign (never at acceptance time):

```
cd apps\desktop
npm ci          # full install, postinstall scripts enabled
node scripts\check-electron-runtime.mjs   # offline preflight (already wired to npm prestart)
```

Reviewed identity for re-use of any previously downloaded artifact:
`electron-v44.11.5-win32-x64.zip`, 158,322,092 bytes, SHA-256
`2938040ee81382bb8a99954425a316fee17f23d55f5be0ef413275f7e793c8af`
(*published digest*, GitHub release v44.11.5). `npm ci` verifies the download
against Electron's SHASUMS256.txt automatically; the preparation script's
`-VerifyElectron` re-checks the archive identity.

### 1.4 Qwen — explicitly PENDING

`Qwen3.5-4B-Q4_K_M.gguf` from `ggml-org/Qwen3.5-4B-GGUF`: the owner is
independently obtaining repository metadata and staging the verified asset.
The template `models/manifests/templates/qwen3.5-4b-q4_k_m.manifest.template.json`
carries explicit `<PENDING_OWNER_REVIEW_...>` fields (source/conversion
revisions, file size/SHA-256, license). The preparation script generates the
schema-valid `model.manifest.json` ONLY when the owner passes the reviewed
identity (`-QwenFile/-QwenSize/-QwenSourceRevision/-QwenConversionRevision/-QwenLicense`),
and refuses pin approval while it is pending.

---

## 2. WP3 — Activation blockers

### 2.1 RESOLVED in this change (essential code fixes only)

1. **Submission-registry retention** (from PR #40): settled entries removed
   at coroutine settlement on every exit path.
   **Added this change:** the admission bound now counts **unsettled live
   work including cancelled operations that have not actually terminated**
   (`CONVERSATION_MAX_PENDING` over `_submissions`), so cancel-and-resubmit
   storms cannot exceed bounded concurrency; and **every pre-start
   cancellation path settles** — a submission whose future settled before
   its first loop turn raises on its first step and performs **no inference
   work** (proven: gateway receives zero calls).
2. **Native privacy — Windows ACL reality.** `chmod(0600)` is not ACL
   enforcement on Windows. `WhisperCppSTT` now requires a **dedicated
   reviewed private temporary directory** (`AETHER_VOICE_STT_TMPDIR`),
   verified before ANY audio is written: Windows ACL principals must be the
   current user / SYSTEM / Administrators only (bounded `icacls` query, fixed
   argv, fail-closed on any other principal or an unverifiable ACL); POSIX
   requires no group/other permission bits. Ephemeral WAVs are created only
   inside that directory and deleted by **exact path** on every path — no
   wildcard, no recursive cleanup anywhere (the PR #40 runbook's
   `Remove-Item -Recurse -Force $env:TEMP\aether-stt-*` step is withdrawn).
3. **Launch configuration corrections** (desktop `launch-spec.ts`, typed
   ordinary-launch boundary; restricted-launch exclusion preserved):
   - The typed voice boundary forwards the **exact `AETHER_VOICE_*_PATH`
     names** (bare names never reach the backend through the desktop; the
     runbook and `env.proposed.ps1` use `_PATH` names only).
   - `AETHER_VOICE_KOKORO_RUNTIME_PATH` + `AETHER_VOICE_KOKORO_RUNTIME_MANIFEST`
     + `AETHER_VOICE_KOKORO_RUNTIME_MANIFEST_SHA256` are required and
     forwarded; the runtime asset binds the **installed `kokoro_onnx` module
     identity** — `KokoroTTS` refuses any executing package outside the
     reviewed runtime installation.
   - `AETHER_CODING_MODEL_MANIFEST_SHA256` is required by the coding model
     runtime (`coding_runtime.py` refuses with
     `coding_model_manifest_pin_missing` without it) and is forwarded.
   - **GPU/context configuration:** `AETHER_GPU_LAYERS` (0–256),
     `AETHER_CONTEXT_TOKENS` (512–4096), `AETHER_MAX_OUTPUT_TOKENS` (1–512)
     are now forwarded through a **typed, validated** boundary
     (`MODEL_NUMERIC_LIMITS`, exact backend ranges; malformed values refuse
     the launch). Metadata-only, controlled-entry and acceptance-fixture
     launches carry none of the new configuration (restricted-launch
     exclusion preserved and tested).
   - `AETHER_VOICE_STT_TMPDIR` forwarded (absolute only).

### 2.2 Verified in source (unchanged)

Desktop→backend env chain (`launch-spec.ts` → backend env →
`RuntimeSettings.from_env` / `build_production_voice_service`); consent-bound
mic capture; Stop acks distinguishing requested vs verified completion;
shutdown settling owned work. Production configuration reaching the selected
adapters is now proven by tests end-to-end at the launch boundary
(`launch-spec.voice.test.ts` 13/13) plus the adapter wiring tests.

---

## 3. WP4 — Owner procedure (executable provisioning and first activation)

Run on the owner's Windows 11 machine. **Abort on any refusal** — the system
fails closed by design.

**Step 1 — Verify the source candidate (separate verification checkout).**
```powershell
mkdir D:\aether-verify; cd D:\aether-verify
git clone https://github.com/Sharon-Davasia/A.E.T.H.E.R.git .
git rev-parse HEAD            # must equal the reviewed commit
git status --porcelain        # must be empty
```

**Step 2 — Stage the six verified assets** (§1.1) into `D:\Downloads\AETHER-assets`
(downloading them is an explicit owner action; `-Download` on the script does
it with per-file verification). Optionally stage the Electron archive (§1.3).

**Step 3 — Run the preparation script** (validates bytes, extracts into fresh
bounded directories, verifies DLL inventories, measures executable identities,
builds the pinned runtime venv, ACLs the private WAV directory, generates the
manifests and PROPOSES the pins):
```powershell
cd D:\aether-verify\scripts
.\Prepare-AetherPhase5Runtimes.ps1 -AssetsDir D:\Downloads\AETHER-assets `
    -Download -VerifyElectron
# after the Qwen review (§1.4), re-run adding the -Qwen* arguments, then:
.\Prepare-AetherPhase5Runtimes.ps1 -AssetsDir D:\Downloads\AETHER-assets `
    -QwenFile D:\Downloads\Qwen3.5-4B-Q4_K_M.gguf -QwenSize <measured> `
    -QwenSourceRevision <reviewed-40-hex> -QwenConversionRevision <reviewed-40-hex> `
    -QwenLicense '<reviewed SPDX and local-use terms>' -ApprovePins
```
`-ApprovePins` is the explicit owner approval of the manifest byte pins; the
script generated them from verified bytes — nothing is a placeholder to edit.

**Step 4 — Desktop toolchain and Electron (one-time, online).**
```powershell
cd D:\aether-verify\apps\desktop
npm ci        # scripts enabled: fetches the pinned Electron binary (§1.3)
node scripts\check-electron-runtime.mjs
```

**Step 5 — Configure the approved environment.**
```powershell
. D:\AETHER-Phase5-Runtimes\manifests\env.ps1   # approved by -ApprovePins
```
This sets the exact `AETHER_VOICE_*_PATH` names, the Kokoro runtime path +
manifest + pin, `AETHER_CODING_MODEL_MANIFEST_SHA256`, `AETHER_GPU_LAYERS` /
`AETHER_CONTEXT_TOKENS` / `AETHER_MAX_OUTPUT_TOKENS`, and
`AETHER_VOICE_STT_TMPDIR` — every value computed, validated and typed.

**Step 6 — Start AETHER from the verification checkout.**
```powershell
cd D:\aether-verify\apps\desktop
npm run start
```

**Step 7 — Confirm model-server readiness (local Qwen readiness test).**
```powershell
curl.exe http://127.0.0.1:9932/health
```
Then, with AETHER idle, type into the ambient input (microphone OFF — the
surface reads "Microphone off (typed input available)"): **"Confirm you are
ready and tell me which model is serving you, AETHER."** The typed request
travels the real authenticated channel (`voice.request.submit`) to the real
Qwen inference and back. A failure here is a stop, not a warning.

**Step 8 — OUTPUT-ONLY first audible response (before any microphone).**
Keep the microphone disabled and wake word disabled. Type: **"Greet me and
confirm your speech system is ready, AETHER."** AETHER's canonical response
is synthesized by real Kokoro (`kokoro-v1.0.onnx` + `voices-v1.0.bin`) and
played by real SoundDevice; the presentation layer addresses the owner as
"**Sir**" by default (`presentation.py`, `DEFAULT_PREFERRED_ADDRESS`), so the
audible greeting contains "Sir". **Source-evidence note:** no automatic
startup greeting exists in the codebase (the only startup handshake is the
channel `channel.hello` protocol message; no speech is emitted at startup) —
this typed-request step IS the real authenticated synthesis path
(`voice.request.submit`; `voice.speech.synthesize` is the direct synthesis
operation if needed).

**Step 9 — Explicit owner-consented push-to-talk activation.**
Enable the microphone in the desktop UI (per-session consent; Windows
Settings → Privacy → Microphone must permit the app). Press push-to-talk,
speak one clear question, release; expect one canonical response, displayed
and spoken, "Sir" exactly once. Then two follow-ups and one interruption.

**Step 10 — Disable and clean up (exact, no wildcards).**
Disable the microphone (consent revoke), close the desktop app, then verify:
```powershell
tasklist | findstr /i "llama-server whisper-cli"   # must return nothing
icacls $env:LOCALAPPDATA\AETHER\stt-temp            # ACL still owner-only
dir $env:LOCALAPPDATA\AETHER\stt-temp               # must be empty: WAVs self-delete by exact path
```
Never delete `D:\A.E.T.H.E.R` or anything by wildcard.

### Repeatable successor update transactions (distinct digest roles)

Every subsequent package update runs as a bounded successor transaction in
its own immutable namespace under
`D:\AETHER-Phase5-Runtimes\package-update\transactions\<id>\`; every prior
update's artifacts remain byte-preserved.  TWO DIFFERENT digests are
involved and the wrapper takes them as SEPARATE standard-user parameters -
they are never conflated:

* `-ExpectedBaselineProposalDigest` - the digest of the **PRECEDING**
  baseline proposal (`sha256(inventory.revised.proposed.json)` printed at
  the previous approval, or via `Get-FileHash`), passed to every stage /
  apply / verify / approve / recover invocation as the verification binding
  `--expected-proposal-digest`;
* `-ProposalDigest` - the digest of the **NEW** successor proposal printed
  at `ApplyPackageUpdate` and independently recomputed before approval,
  passed to `ApprovePackageUpdate` only, as the approval binding
  `--proposal-digest`.

```powershell
# Authorization boundary A - staging (read-only outside the transaction namespace):
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/Prepare-AetherPhase5Runtimes.ps1 `
    -Mode StagePackageUpdate -AssetsDir D:\AETHER-Phase5-Runtimes\reviewed-downloads `
    -PythonExe C:\Python312\python.exe -Transaction p5b-2026-12-07 `
    -ExpectedApprovedDigest <current-approved-inventory-sha256> `
    -ExpectedBaselineProposalDigest <preceding-baseline-proposal-sha256> `
    -ExpectedSourceCommit <reviewed-candidate-commit-sha>

# Authorization boundary B - the owner-authorized package mutation:
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/Prepare-AetherPhase5Runtimes.ps1 `
    -Mode ApplyPackageUpdate -AssetsDir D:\AETHER-Phase5-Runtimes\reviewed-downloads `
    -PythonExe C:\Python312\python.exe -Transaction p5b-2026-12-07 `
    -ExpectedApprovedDigest <current-approved-inventory-sha256> `
    -ExpectedBaselineProposalDigest <preceding-baseline-proposal-sha256> `
    -ExpectedStagedDigest <staged-record-digest>

# Independent verification (zero installation writes):
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/Prepare-AetherPhase5Runtimes.ps1 `
    -Mode VerifyPackageUpdate -AssetsDir D:\AETHER-Phase5-Runtimes\reviewed-downloads `
    -PythonExe C:\Python312\python.exe -Transaction p5b-2026-12-07 `
    -ExpectedApprovedDigest <current-approved-inventory-sha256> `
    -ExpectedBaselineProposalDigest <preceding-baseline-proposal-sha256> `
    -ExpectedStagedDigest <staged-record-digest>

# Authorization boundary C - digest-bound revised approval (after the proof):
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/Prepare-AetherPhase5Runtimes.ps1 `
    -Mode ApprovePackageUpdate -AssetsDir D:\AETHER-Phase5-Runtimes\reviewed-downloads `
    -PythonExe C:\Python312\python.exe -Transaction p5b-2026-12-07 `
    -ExpectedApprovedDigest <current-approved-inventory-sha256> `
    -ExpectedBaselineProposalDigest <preceding-baseline-proposal-sha256> `
    -ExpectedStagedDigest <staged-record-digest> `
    -ProposalDigest <NEW-successor-proposal-sha256>

# Recovery back to the immediately preceding approved package (if needed):
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/Prepare-AetherPhase5Runtimes.ps1 `
    -Mode RecoverPackageUpdate -AssetsDir D:\AETHER-Phase5-Runtimes\reviewed-downloads `
    -PythonExe C:\Python312\python.exe -Transaction p5b-2026-12-07 `
    -ExpectedApprovedDigest <current-approved-inventory-sha256> `
    -ExpectedBaselineProposalDigest <preceding-baseline-proposal-sha256>
```

The wrapper argument construction itself is verified by
`tests/powershell-wrapper-args.test.ts` (per-mode argv assertions for stage /
apply / verify / approve / recover: the baseline digest reaches
`--expected-proposal-digest` everywhere, the NEW proposal digest reaches
`--proposal-digest` at approve only, the two are distinct values from
distinct parameters, and the first-update behaviour stays byte-preserved).

---

## 4. WP5 — Owner speech acceptance protocol

Record measured values; synthetic substitutes are not evidence. Wispr Flow =
recognition-quality reference only; expected composure is Jarvis-like, not an
actor's voice.

| # | Criterion | Method | Target |
|---|---|---|---|
| 1 | Output-only first response | §3 step 8 | real audible greeting containing "Sir", mic disabled, no synthetic playback |
| 2 | Qwen readiness | §3 step 7 | model answers via the real channel; correct model identity |
| 3 | Recognition accuracy | 10 PTT utterances, natural accent | ≥ 9/10 intent intact (Wispr Flow-level reference) |
| 4 | Transcription fidelity | compare heard words to transcript | proper nouns/numbers correct or visibly flagged |
| 5 | Intent handling | 3 supported + 1 unsupported request | correct action or honest refusal; never claims uncompleted effects |
| 6 | Mandatory address | every spoken response | "Sir" exactly once |
| 7 | Prosody | listen to 3 responses | calm, brief, natural (Jarvis-like composure) |
| 8 | Latency | release → first spoken audio | measure; target ≤ 2 s (small.en) / ≤ 4 s |
| 9 | Interruption | talk over a response; use Stop | halts promptly; ack distinguishes requested vs verified |
| 10 | Follow-ups | 2-context follow-up | context retained across the bounded window |
| 11 | Noise robustness | one noisy utterance | correct transcription or honest low-confidence behavior |
| 12 | Offline | repeat 2 utterances offline | identical local behavior; no cloud call |
| 13 | Safe navigation | permitted + out-of-scope folder request | receipt for permitted; safe refusal otherwise |
| 14 | Privacy boundary | inspect `AETHER_VOICE_STT_TMPDIR` + `%TEMP%` during/after | no raw audio retained; WAVs deleted by exact path |
| 15 | Mic disable & shutdown | §3 step 10 | capture stops; no runtime processes remain; temp dir empty |
| 16 | Resource reality | Task Manager during a response | GPU used per `AETHER_GPU_LAYERS`; no runaway growth after 20 typed submissions |

Wake-word and acoustic tuning remain out of scope. Disposition: the first
native conversation is accepted when rows 1–16 are recorded with measured
values.

---

## 5. Evidence, limitations, and disposition

**Evidence:** source audit of the baseline and this change (paths inline);
reviewed identities per the independent review; PyPI/GitHub published digests
(2026-12-07); test evidence in §6.

**Limitations (honest):**
1. Qwen identity fields remain PENDING owner review (§1.4); the ModelManifest
   is not generated without them and pin approval refuses while pending.
2. Wheel digests are PyPI-published values; the owner's preparation script
   re-verifies every downloaded byte (refuses on mismatch).
3. No microphone, CUDA device, or Windows host exists in the development
   environment — the procedure is owner-executed by design.
4. Piper unprovisioned (GPL-3.0 fallback); openWakeWord deferred (weights
   non-commercial).
5. phonemizer (GPL-3.0+) and bundled espeak-ng (GPL-3.0) constrain
   redistribution of the combined runtime, not local use.

**Disposition:** the executable provisioning closure is complete in-repo
(preparation script, hash-pinned closure, manifest templates, typed launch
boundary, native privacy enforcement) and the remaining prerequisites are
owner-side only: stage the six assets, review Qwen identity, approve pins,
run the procedure.

## E. Exact executable provisioning, approval, launch and shutdown commands

All commands below are **owner-executed on Windows 11** in PowerShell 5.1+
(`powershell.exe` or `pwsh`). The trust decisions (expected identities,
destination freshness, reparse refusal, inventory binding, approval digest)
are executed by `scripts\phase5_provision.py` — the same core that was run and
demonstrated under Linux in `scripts/tests/provisioning_sequence_demo.py`
(27/27 checks: full prepare -> proposal -> approval sequence plus refusal of
modified assets, modified manifests, drifted dependency identities, reparse
points (including inside a layout) and pre-populated destinations). The Linux
demonstration covers the Python trust core ONLY; the Windows mechanics below
were NOT executed in the Linux environment and are the owner's commands.

### E.1 Preparation (fresh runtime root; refuses pre-existing proposals)

```powershell
cd <AETHER repo>
Set-ExecutionPolicy -Scope Process Bypass
.\scripts\Prepare-AetherPhase5Runtimes.ps1 -Mode Prepare `
  -AssetsDir D:\AETHER-Phase5-Runtimes\reviewed-downloads `
  -PythonExe C:\Python312\python.exe `
  -ElectronArchive D:\AETHER-Phase5-Runtimes\reviewed-downloads\electron-v44.11.5-win32-x64.zip
```

This verifies every asset against the INDEPENDENT identities (Qwen: published
SHA-256 `217002fa...89c14`, 3 032 091 584 bytes — checked both before accepting
the read-only source copy from `D:\A.E.T.H.E.R` and again on the destination
copy), places the archives into fresh bounded destinations, provisions the
complete pinned Python 3.12.10 environment (`phase5-win-py312.lock` =
uv.lock closure + voice closure + controlled build dependencies + aether
itself, all `--require-hashes`), proves `import aether.channel.service` etc.
under `-P -I -B -u`, establishes the fresh private STT directory with exact
SID ACLs, emits and backend-schema-validates six manifests, and writes
`D:\AETHER-Phase5-Runtimes\manifests\inventory.proposed.json` +
`env.proposed.ps1` (MIC and WAKE disabled).

**Evidence-backed continuation** (only when asset placement already
succeeded and NO inventory artifact exists - e.g. preparation stopped at a
later step; the complete already-extracted llama.cpp/Whisper file sets are
re-verified against the verified ZIP entries and nothing is re-extracted):

```powershell
.\scripts\Prepare-AetherPhase5Runtimes.ps1 -Mode ResumePreparation `
  -AssetsDir D:\AETHER-Phase5-Runtimes\reviewed-downloads `
  -PythonExe C:\Python312\python.exe `
  -ElectronArchive D:\AETHER-Phase5-Runtimes\reviewed-downloads\electron-v44.11.5-win32-x64.zip
```

### E.2 Independent proposal verification (zero writes)

```powershell
.\scripts\Prepare-AetherPhase5Runtimes.ps1 -Mode VerifyProposal -AssetsDir ... -PythonExe ...
Get-FileHash D:\AETHER-Phase5-Runtimes\manifests\inventory.proposed.json -Algorithm SHA256
```

### E.3 Separate approval (consumes the reviewed proposal; no re-extraction,
### no dependency installation, no manifest regeneration)

```powershell
.\scripts\Prepare-AetherPhase5Runtimes.ps1 -Mode Approve -AssetsDir ... -PythonExe ... `
  -ProposalDigest <the digest printed in E.1 and independently verified in E.2>
# -> writes manifests\inventory.json (bound to that digest) + env.ps1
```

### E.4 Output-only first launch (no microphone device is opened)

The backend is NOT launched by hand: `backend\aether\channel\service.py`
consumes the private authenticated bootstrap from **stdin**, which only the
Electron main process writes to its owned backend child.  Electron starts
that child itself with the reviewed interpreter and the ordinary production
launch configuration (`-P -I -B -u -m aether.channel.service`).  Run the
desktop app through the REVIEWED `electron.exe` and the ACTUAL built entry
point — never `npx electron` (which could auto-install) and no npm
lifecycle beyond the reviewed `--ignore-scripts` install.

```powershell
# one-time build (reviewed lifecycle only):
cd <AETHER repo>\apps\desktop
npm ci --ignore-scripts
npm run build            # produces dist-electron/electron/main.js

# first launch (output-only; microphone and wake word stay disabled):
. D:\AETHER-Phase5-Runtimes\manifests\env.ps1        # MIC=disabled, WAKE=disabled
& '<AETHER repo>\apps\desktop\node_modules\electron\dist\electron.exe' `
    --user-data-dir=D:\AETHER-Phase5-Runtimes\dev-storage\electron-profile `
    '<AETHER repo>\apps\desktop'
```

Use the **single-equals** argument form `--user-data-dir=D:\...` exactly as
shown - this is the syntax the owner verified on native Windows hardware.
The space-separated quoted form is NOT the documented launch contract.

`--user-data-dir` isolates the Electron user data (first-run development
profile) from the owner's existing application data; `env.ps1` isolates the
backend storage (`AETHER_FIXTURE_DB` -> `AETHER_APP_DB`).  Electron spawns
its own authenticated backend child — do NOT start `aether.channel.service`
manually and do NOT set any `AETHER_WS_URL` (the channel is the private
authenticated stdio one).

Type a request in the typed conversation route and confirm the FIRST genuine
audible response (real Qwen reply, real Kokoro speech through the physical
output device). The model server is started LAZILY by the first operation —
nothing gates on model-server health before that.

### E.5 Microphone procedure (only after the first spoken response is verified,
### separate explicit consent)

```powershell
# fresh console, after owner consent to activate the microphone:
. D:\AETHER-Phase5-Runtimes\manifests\env.ps1
$env:AETHER_VOICE_MIC='sounddevice'      # the valid enabled value (NOT 'enabled')
$env:AETHER_VOICE_WAKE='disabled'        # push-to-talk only; no wake word
& '<AETHER repo>\apps\desktop\node_modules\electron\dist\electron.exe' `
    --user-data-dir=D:\AETHER-Phase5-Runtimes\dev-storage\electron-profile `
    '<AETHER repo>\apps\desktop'
# then grant the explicit in-app microphone consent prompt (push-to-talk).
```

### E.6 Cleanup and shutdown verification

Shutdown runs through Electron's owned child-process lifecycle: close the
application (its shutdown path stops the owned backend child and exits).
Then verify nothing is left behind:

```powershell
# after the application is closed:
Get-Process -Name python,llama-server,whisper-cli -ErrorAction SilentlyContinue   # must be empty
Get-ChildItem $env:AETHER_VOICE_STT_TMPDIR       # must be empty (exact-path WAV deletion)
Remove-Item -LiteralPath $env:AETHER_VOICE_STT_TMPDIR      # exact path only, never a wildcard
```

The recording device must be confirmed absent from the active application
audio path before shutdown completes (Stop/ack semantics: requested vs
verified completion stay distinct).


### E.7 Controlled backend package update (PR #40 session-alive correction)

Consumes the reviewed serialization correction (`voice_bridge.py` response
boundary) by updating ONLY the installed `aether` package under an already
approved runtime root.  Offline; no asset redownload; no environment
recreation; the six manifests, their approved pins, and every original
proposed/approved inventory artifact stay unchanged.  Commands run in
Windows PowerShell 5.1 as the standard user from the updated checkout
(`D:\aether-p5-d6bbfec` at the frozen candidate commit recorded in the PR #40
update; confirm with `git -C D:\aether-p5-d6bbfec rev-parse HEAD` and a clean
`git status --porcelain`).

**Authorization boundary A — staging (read-only; writes only
`D:\AETHER-Phase5-Runtimes\package-update\`):**

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/Prepare-AetherPhase5Runtimes.ps1 `
    -Mode StagePackageUpdate -AssetsDir D:\AETHER-Phase5-Runtimes\reviewed-downloads `
    -PythonExe C:\Python312\python.exe -ExpectedSourceCommit <frozen-candidate-commit-sha>
```

Expected evidence: `interpreter verified: Python 3.12.10`; the PRE-FLIGHT
line (`baseline integrity + reviewed source identity BEFORE the wheel build`
- the trust core refuses on any baseline/adopted-env/identity drift before
any wheel byte exists); the offline wheel build line (`pip wheel --no-deps
--no-build-isolation --no-index --no-cache-dir`, with bytecode writes
suppressed); `staged record digest (bind into ApplyPackageUpdate
-ExpectedStagedDigest): <sha256>`; exit code 0.  Record the staged record
digest; it is the identity the authorized apply binds to.

**Authorization boundary B — the owner-authorized package mutation
(bounded backup + controlled install + complete reconciliation):**

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/Prepare-AetherPhase5Runtimes.ps1 `
    -Mode ApplyPackageUpdate -AssetsDir D:\AETHER-Phase5-Runtimes\reviewed-downloads `
    -PythonExe C:\Python312\python.exe -ExpectedStagedDigest <staged-record-digest>
```

Expected evidence: `bounded backup + controlled install + complete
reconciliation` trust-core step exit 0; `revised proposal digest (verify
independently, then ApprovePackageUpdate -ProposalDigest): <sha256>`;
exit code 0.  Any modified baseline, unrelated-file drift, wrong wheel
identity or missing backup refuses with exit code 2 and the exact reason.

**Independent verification (zero installation writes) and the corrected-module
proof under the isolated interpreter flags:**

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/Prepare-AetherPhase5Runtimes.ps1 `
    -Mode VerifyPackageUpdate -AssetsDir D:\AETHER-Phase5-Runtimes\reviewed-downloads `
    -PythonExe C:\Python312\python.exe -ExpectedStagedDigest <staged-record-digest>
Get-FileHash D:\AETHER-Phase5-Runtimes\manifests\inventory.revised.proposed.json -Algorithm SHA256
```

Expected evidence: `import_proof` JSON including
`"attributes": ["aether.channel.voice_bridge:VoiceBridge._follow_up_wire_value"]`
under `-P -I -B -u`, bound via `--approval` to the REVISED proposal; the line
`the proof is bound to the REVISED approval; the ORIGINAL inventory.json does
not authorize the new package bytes`; the independently recomputed revised
proposal digest EQUALS the digest printed at apply; exit code 0.  Passing the
ORIGINAL inventory as the proof's approval is refused by design.

**Authorization boundary C — digest-bound revised approval (before any
runtime activation).  The corrected-module proof COMPLETES FIRST and its
record is consumed by the approval - the approval record is never written
before the proof:**

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/Prepare-AetherPhase5Runtimes.ps1 `
    -Mode ApprovePackageUpdate -AssetsDir D:\AETHER-Phase5-Runtimes\reviewed-downloads `
    -PythonExe C:\Python312\python.exe -ExpectedStagedDigest <staged-record-digest> `
    -ProposalDigest <revised-proposal-digest>
```

Expected evidence, in order: `corrected-module proof under -P -I -B -u
(must COMPLETE before the revised approval record is written)` with the
import-proof JSON bound to the revised proposal and a per-run proof record
under `package-update\import-proof-record-<stamp>.json`; then `approved
(revised): D:\AETHER-Phase5-Runtimes\manifests\inventory.revised.json
(proposal digest <digest>)`; `revised approved inventory digest (verify
before any activation): <sha256>`; exit code 0.  Approving without a completed
proof record, or with a proof record bound to a different proposal, is
refused before any record is written.  The ORIGINAL `inventory.json` is
preserved unchanged and does NOT approve the new package bytes - only
`inventory.revised.json` does.

**Pre-activation verification of the revised approved inventory (zero
writes; REQUIRED before any runtime activation or launch):**

```powershell
Get-FileHash D:\AETHER-Phase5-Runtimes\manifests\inventory.revised.json -Algorithm SHA256
```

Expected evidence: the hash EQUALS the `revised approved inventory digest`
printed at `ApprovePackageUpdate`.  Only `inventory.revised.json` (verified
by this digest) authorizes the updated package bytes; the original
`inventory.json` never does.

**Post-approval native regression (one focused operation through the
production authenticated client and launch resolver; fresh isolated
diagnostic database; microphone disabled; wake word disabled; no model
inference):**

```powershell
$NodeExe = 'D:\AETHER-A-Evidence-5b02b5d18c3c4e649c469a7920b63c6a\phase3-final-desktop-a26d2da4a9c54f3cad582ec0be6861a0\node-v22.22.3-win-x64\node.exe'
& $NodeExe --version      # must print v22.22.3 (the pinned toolchain identity)
cd <AETHER repo>\apps\desktop
$env:AETHER_DEV_PYTHON = 'D:\AETHER-Phase5-Runtimes\py312\Scripts\python.exe'
& $NodeExe .\node_modules\tsx\dist\cli.mjs --test --test-concurrency=1 tests/package-update-regression.test.ts
```

`$NodeExe` is the EXACT existing pinned Node executable (the preserved
portable Node 22.22.3 toolchain) and the entry point is the LOCAL `tsx`
from `node_modules` - ambient Node selection (`node`, `npx`) is prohibited.  `AETHER_DEV_PYTHON` must name the explicit
provisioned runtime interpreter (absolute path); there is no repository-venv
or system-Python fallback and no skip path: an unavailable interpreter, a
wrong interpreter version, or a corrected module loading from outside that
interpreter's prefix all FAIL the test.  Expected evidence: `ok 1 -
post-update native regression: one authenticated session survives the
Summon refresh sequence and shuts down normally`, `# pass 1`, `# fail 0`,
`# skipped 0`, exit code 0, and the `NATIVE-REGRESSION-EVIDENCE` JSON line
(interpreter identity, exact executable identity, exact site-packages
module origin, attribute proof, request sequence and the shutdown record -
sanitized; preserve the console output as the acceptance evidence).  The
shutdown record is emitted only AFTER `client.stop()` completes and carries
the actual observed exit evidence (method, exit code, signal, time).  The
operation is authenticate -> ping -> voice.config.get -> voice.task.pulse ->
**an actual conversational submission
(`voice.request.submit` with the canonical conversational request) followed by
bounded collection of the terminal `voice.conversation.result`** - the
acceptance harness exercises the real conversational path, never only
configuration reads and ping - then ping again on the original session ->
normal shutdown (verified).  The conversational step pins the bounded
failure-code vocabulary and the canonical response shape (no raw protocol
JSON, no stale `responsePending`, no stderr or prompt text); its record is
part of the `NATIVE-REGRESSION-EVIDENCE` JSON (`conversation` block).

**Recovery (authorization boundary B again; only if the update must be
undone):**

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/Prepare-AetherPhase5Runtimes.ps1 `
    -Mode RecoverPackageUpdate -AssetsDir D:\AETHER-Phase5-Runtimes\reviewed-downloads `
    -PythonExe C:\Python312\python.exe
```

Expected evidence: `recovery complete: the package area matches the
original approved bytes again (exact restoration, verified against the
original approved entries)`; the per-run recovery record line (`per-run
recovery records preserved: <n> (previous recovery evidence is never
overwritten)`); exit code 0.  Every backup byte and the complete backup
manifest are validated BEFORE any live package deletion; the replacement is
staged and verified first and the swap is bounded and resumable.  An
interrupted replacement is completed by re-running this mode: continuation
accounts for BOTH already-restored live directories and remaining staged
directories, verifying each against the backup manifest before any further
mutation (interruption before and after every top-level replacement,
including after the final move but before completion recording).  Ambiguous
mixed directories, missing members and drifted bytes are refused with the
live package byte-identical.  The bounded backup, the replaced-package
evidence and every per-run recovery record are preserved.

### E.8 Validation expectations (independent-review correction, 2026-12-09)

The update trust core enforces these boundaries; each named refusal exits
with code 2 and leaves the live package byte-identical:

- **Original approval binding:** the approved inventory must EQUAL the
  hash-verified original proposal (root, identities, manifests, entries and
  skip directories) apart from the exactly-validated approval metadata
  (`approved_utc` + `proposal_digest`).  A forged approved document
  (modified approved entries or metadata), or an extra approval metadata
  field, is refused even when the embedded proposal digest is unchanged.
- **Adopted environment:** `manifests/env.ps1` is reconstructed from the
  hash-verified `env.proposed.ps1` plus the six approved manifest pins,
  exactly as the original approve writes it (neither file is executed), and
  refused on any unrelated configuration addition, removed assignment,
  modified value, duplicate assignment or altered manifest pin - always
  BEFORE any package mutation.
- **Recovery:** missing/modified/unexpected backup members and modified
  backup manifests are refused before any live package deletion; the backup
  identity is bound to the original approved package entries; restoration
  is exact (byte-for-byte, not a reconciliation that permits differences);
  interrupted replacements are resumed and completed; previous recovery
  evidence is never overwritten.
- **Staging/apply ordering:** baseline integrity and reviewed source
  identity are verified before the wheel build executes; bytecode writes
  are suppressed during staging and verification; a pre-existing revised
  proposal refuses the apply before mutation; the corrected-module proof
  completes before the revised approval record is written.
- **Recovery continuation:** after any interruption (before or after each
  top-level replacement, including after the final move but before
  completion recording) re-running the recovery completes the exact
  restoration; the classification is directory-granular - RESTORED = the
  complete live directory exactly matches the original expected directory
  manifest (file set included), PENDING = the complete staged directory
  exactly matches that manifest and live still requires replacement, and
  anything else refuses before any mutation; ordinary rollbacks of
  directories containing both changed and unchanged files restore normally,
  staged duplicates of already-restored directories are discarded after the
  swap, and missing members, unexpected members and drifted bytes refuse
  with the live package byte-identical.


## 7. Corrected standard-user successor deployment procedure (P5-N05)

The package-update engine's baseline for a **successor** transaction is the
immediately PRECEDING approved package.  Once a successor has been approved
and installed, `manifests/inventory.revised.*` describe the *previous*
installation and no longer authorize the live package bytes - binding a new
transaction to them fails the core's own package-entry verification.  The
wrapper therefore binds the baseline pair from **explicit paths with separate
exact digests**.

### Authorization boundaries (distinct)

| Actor | Authorizes | Never |
|---|---|---|
| Owner | The current approval digest (`-ExpectedApprovedDigest`), the baseline proposal digest (`-ExpectedBaselineProposalDigest`), the reviewed source commit + diff review, the NEW proposal digest (`-ProposalDigest`), the corrected-module proof, and the transaction identity | Runs staging/applies unreviewed; shares one digest across two roles |
| Engine (`phase5_provision.py`) | Enforces every binding: complete baseline verification before mutation, per-package backup bound to the baseline pair, no-exclusion widening, immutable per-transaction evidence namespaces | Accepts a baseline that does not match the live package |
| Standard-user operator | Runs Preflight/Stage/Approve/Verify/Recover with owner-supplied digests | Approves anything; supplies digest values of their own choosing |

### The procedure (every mode invocation carries BOTH `-Baseline*Inventory` paths)

Baseline pair for the next successor after the focused N04 correction
package (`D:\AETHER-Phase5-Runtimes\package-update\transactions\p5b-2026-12-10-5736346\`)
- **the current baseline**:

- `-BaselineApprovedInventory` = `...\p5b-2026-12-10-5736346\inventory.approved.json` (SHA-256 `2b2239f832528ada08c882640e77161936607f0896f6d0dae047fd9de9396710`)
- `-BaselineProposalInventory` = `...\p5b-2026-12-10-5736346\inventory.proposed.json` (SHA-256 `4df615a30b473afae8372861b07d16716e470b8960ff36351ec569ba08eba774`)

Superseded baseline pair (Phase 5-B acceptance package
`...\p5b-2026-12-10-fd796a9\`) - preserved as history; its approvals are
never overwritten and it remains the baseline binding of the earlier
transaction's own evidence:

- `-BaselineApprovedInventory` = `...\p5b-2026-12-10-fd796a9\inventory.approved.json` (SHA-256 `95f8bb8fcfab247452a53d2dbf83c69b1ef16103c9b8e60e2b2e9f5c327155b6`)
- `-BaselineProposalInventory` = `...\p5b-2026-12-10-fd796a9\inventory.proposed.json` (SHA-256 `60b2b5819c0447ba5c75ba09760abf555f1f2ba43b9ad30955a99069ee3dff2c`)

```powershell
$Python = 'D:\AETHER-Phase5-Runtimes\py312\Scripts\python.exe'
$Root   = 'D:\AETHER-Phase5-Runtimes'
$Txn    = 'p5b-next-<date>-<commit>'
$BaseApproved  = 'D:\AETHER-Phase5-Runtimes\package-update\transactions\p5b-2026-12-10-5736346\inventory.approved.json'
$BaseProposal  = 'D:\AETHER-Phase5-Runtimes\package-update\transactions\p5b-2026-12-10-5736346\inventory.proposed.json'
$ApprovedSha   = '2b2239f832528ada08c882640e77161936607f0896f6d0dae047fd9de9396710'
$ProposalSha   = '4df615a30b473afae8372861b07d16716e470b8960ff36351ec569ba08eba774'
$Commit        = '<reviewed successor commit>'
$NewProposalSha = '<approve step output>'

# 1. Stage - the wrapper performs the complete baseline preflight INTERNALLY
#    as the first act of this mode (trust core `preflight-package-update`:
#    complete baseline verified, nothing mutated) before the wheel build and
#    staging record.  There is NO standalone -Mode PreflightPackageUpdate;
#    the procedure below matches the executable wrapper exactly.
& .\Prepare-AetherPhase5Runtimes.ps1 -Mode StagePackageUpdate -PythonExe $Python `
    -RuntimeRoot $Root -Transaction $Txn `
    -ExpectedApprovedDigest $ApprovedSha -ExpectedBaselineProposalDigest $ProposalSha `
    -BaselineApprovedInventory $BaseApproved -BaselineProposalInventory $BaseProposal `
    -ExpectedSourceCommit $Commit

# 2. Apply
& .\Prepare-AetherPhase5Runtimes.ps1 -Mode ApplyPackageUpdate ... (same bindings + -ExpectedStagedDigest <stage output>)

# 3. Verify
& .\Prepare-AetherPhase5Runtimes.ps1 -Mode VerifyPackageUpdate ... (same bindings + -ExpectedStagedDigest)

# 4. Owner proof + approval (owner only; the NEW proposal digest gets its own role)
$Python -I -B -u scripts/phase5_provision.py import-proof --module aether.channel.voice_bridge `
    --expect-attr "aether.channel.voice_bridge:VoiceBridge._follow_up_wire_value" `
    --approval "<Txn>\inventory.proposed.json" --record "<Txn>\import-proof-record.json"
& .\Prepare-AetherPhase5Runtimes.ps1 -Mode ApprovePackageUpdate ... `
    -ProposalDigest $NewProposalSha -ExpectedStagedDigest <stage> # owner-authenticated shell

# 5. Recovery (any time) returns the immediately preceding approved package
& .\Prepare-AetherPhase5Runtimes.ps1 -Mode RecoverPackageUpdate ... (same baseline bindings)
```

Rules the wrapper + engine enforce (all covered by tests):

- **Both-or-neither** `-BaselineProposalInventory`/`-BaselineApprovedInventory`
  (an incomplete pair is refused); both paths must exist and are resolved.
- **Fallback** to `manifests/inventory.revised.*` exists ONLY for the first
  successor transaction after the original package.
- The NEW approval is written ONLY at
  `<root>\package-update\transactions\<transaction>\inventory.approved.json`.
  Nothing copies it over earlier manifests; every prior approval, proposal,
  backup, staged wheel and diagnostic record survives byte-identical.
- Backups/recovery bind the immediately preceding approved package
  (`backup-manifest.json` records the baseline pair's exact digests).
- No runtime reinstall, no exclusion widening, no administrator privileges.


### 7.1 P5-N18 native application failure and successful native recovery (owner, Windows)

These are NATIVE Windows execution facts recorded by the owner's run.  They
are kept separate from Arena's Linux test evidence; Linux execution never
constitutes native Windows acceptance.

- **Staging (native, PASS, exit 0).**  Transaction `p5b-2026-12-10-60361b8`
  over the approved baseline `p5b-2026-12-10-5736346`: Python 3.12.10, 199
  verified source files, 9,261 inventory entries; staged record SHA-256
  `c4bb6d40edf7ccf8a0064f5a174699e35f9b17502ba22620fc27a61cf88a2e38`;
  wheel SHA-256
  `eedda4cabf309de2d375b4e2ac876904763e1eebc77798d0905d006206adae39`,
  747,938 bytes.
- **Application (native, FAIL, exit 2).**  The bounded backup and
  installation replacement had already occurred when the complete
  reconciliation refused the legitimately added module as an unexpected
  file:
  `REFUSED: unexpected file in the package area: py312/Lib/site-packages/aether/voice/synthetic_capture_boundary.py`
  followed by `bounded backup + controlled install + complete reconciliation
  failed (trust core exit 2)`.  The failed `p5b-2026-12-10-60361b8`
  transaction is historical evidence only - it is NOT the next approved
  baseline and is never reused or overwritten.
- **Recovery (native, PASS, exit 0).**
  `{"recovered": true, "restored_files": 201, "changed_vs_approved": {"added": [], "removed": [], "updated": []}}`.
  Backup manifest SHA-256
  `0ad5ef9aba0112df94e0524ac7b00f612dd1c3ed59aff99178f1a7148cf7d03a`;
  recovery record `recovery-record-20261210T141931394267Z.json` SHA-256
  `705b28f02714e0f5bb6fa4066cdecef29f19b995958f9f2f283ce1277a38d928`;
  the installation was restored exactly to the approved baseline
  `573634602fd9613c9b91ad13e33758ca76cce1e1` (transaction
  `p5b-2026-12-10-5736346`, approved inventory SHA-256
  `2b2239f832528ada08c882640e77161936607f0896f6d0dae047fd9de9396710`,
  proposal SHA-256
  `4df615a30b473afae8372861b07d16716e470b8960ff36351ec569ba08eba774`).
  A.E.T.H.E.R was shut down after the recovery.
- **Residual PTT shutdown defect observed natively (P5-N18 Correction B).**
  With `desktop:voice-ptt-configure` queued behind a deferred settings
  transaction, shutdown did not revalidate when the queued operation
  executed: `{"configured": true, "triggerCount": 1, "captureAdmissionAllowed": false}`.

## 8. Native integrated conversation acceptance procedure (owner, Windows)

Run against the corrected build WITHOUT any diagnostic voice override,
with microphone and wake disabled (typed summon), the trained full pipeline
configured (llama.cpp Qwen serving, provisioned Kokoro + SoundDevice):

1. Build + restart per section 6; confirm the Voice view shows
   microphone "intentionally disabled" (muted) and runtime/audio-output
   AVAILABLE - component availability, not mic state.
2. Summon (tray or wake phrase handler): the panel must appear visible,
   usable and focused WITHOUT persistent always-on-top; the tray
   `voice:summon` payload stays authoritative over the transient raise.
3. Submit the typed prompt: `Hello Aether. Introduce yourself to me in two
   short sentences.`  (harness: `voice.request.submit`
   `{text, source:'typed'}`; poll `voice.conversation.result`).
4. Acceptance requires ALL of:
   - a genuine Qwen response DISPLAYED in the Summon panel (text
     completion is independent of speech completion);
   - the response dynamically spoken through Kokoro with the resolved
     default voice `af_sarah` (the tested initial baseline, not a
     permanent preference) - physically audible through the provisioned
     playback device;
   - the Speech block truthful at every stage (pending -> completed/
     failed/cancelled); a drained receipt claims ONLY "device stream
     drained (software receipt; audibility not verified)";
   - if synthesis or playback fails: the completed text STAYS visible and
     one bounded sanitized failure line is shown.
5. Record per section 5 evidence plus the conversation result hash.
   No diagnostic override (e.g. `AETHER_VOICE_TTS_ENGINE=kokoro`, backend
   `--voice-af-sarah`) may be active for this acceptance.

### 8.1 Native push-to-talk-only acceptance procedure (P5-N14, owner consent)

The microphone stays DISABLED by default; capture happens ONLY inside
explicitly authorized push-to-talk intervals.  Wake-word capture is
disabled and follow-up capture is disabled for this acceptance - neither
may auto-activate at any point, including after acknowledgment speech,
typed responses, consent grant or a completed push-to-talk cycle.  No
general keyboard logging exists.  Electron's media-permission policy stays
deny-all; capture runs through the backend's explicit PTT interval.  Run
the sequence EXACTLY in this order:

1. **Output-only acceptance first.**  Without any microphone configured or
   consent granted, verify typed conversation, display text, physical
   speech output, pronunciation policy and WAV cleanup.  The microphone
   must remain disabled and unopened throughout.
2. **Reviewed process-scoped sounddevice microphone configuration.**  Add
   the process-scoped `sounddevice` microphone device configuration (by
   device enumeration/ID, not a global system change) and restart the
   backend.  Review the exact device selection before any capture.
3. **Wake OFF and authoritative follow-up OFF verification.**  Confirm in
   the authoritative `voice.config.get` readback (not only the local UI)
   that `wakeWordEnabled` is false and `followUpEnabled` is false - the
   readback must reflect the LIVE follow-up window manager's operating
   state, which must stay disabled for this acceptance and never
   auto-activate.
4. **Explicit PTT registration.**  Set the push-to-talk shortcut and SAVE.
   The settings transaction must report success ONLY after the actual
   accelerator registration succeeded and the authoritative readback
   agreed field by field; a conflicting or invalid shortcut reports its
   conflict and the previous binding stays in force.
5. **Microphone setting enabled + separate in-app capture consent.**  Enable
   the microphone setting (which reaches the backend and the device
   policy), THEN grant the separate in-app capture consent as its own
   explicit step.  Consent alone must not open the capture device: no
   recording may start until the first push-to-talk trigger is admitted.
6. **Confirmed idle state without capture before the first trigger.**  With
   consent granted and before pressing anything, confirm the idle state:
   no capture interval is open, no recording indicator is shown, and the
   backend logs no capture activity.
7. **Controlled PTT-only recording, release, transcript, genuine local
   model response, physical speech and WAV cleanup.**  Press the
   registered shortcut ONCE (Electron global shortcuts report triggers,
   NOT key releases - this manager does not claim genuine key-release
   semantics; the bounded capture timeout is the explicit, documented
   toggle fallback).  Speak a short phrase and trigger again to release
   (or let the bounded timeout release).  The recording indicator appears
   ONLY after authoritative capture admission; verify the transcript, the
   genuine local model response (no synthetic substitute), physical
   speech output of that response, and post-run WAV cleanup.
8. **Cancellation/disable/revocation/shutdown verification.**  In separate
   runs: cancel an active capture (Esc/Stop), disable the microphone
   setting while capturing, revoke consent while capturing, and shut the
   app down while capturing.  Each must terminate the active capture
   interval AND propagate the cancellation to the authoritative backend;
   no recording may continue or be resumed by a stale timer afterwards.

The owner may stop at any step and retry after correction.  This
repository does not execute native microphone acceptance in this
environment and invents no native results: all automated evidence here is
Linux-only test evidence, never a native Windows acceptance claim.

## 9. Remaining Phase 5 acceptance blockers (at this candidate)

- Owner-native execution of this correction candidate on Windows (this
  sandbox is Linux): the full suites + the conversational acceptance of
  section 8 - genuine Qwen displayed in Summon and dynamically spoken
  through Kokoro WITHOUT overrides - remain owner acceptance actions.
- The native push-to-talk-only acceptance of section 8.1 (owner consent
  scope) and the native layer-2 wrapper engine tests (PowerShell host
  execution of `powershell-wrapper-args.test.ts`) plus
  `package-update-regression.test.ts` are reported native-unexecuted here
  and must run on the owner machine.
- Model TOKEN streaming into incremental synthesis is an explicit remaining
  blocker: the verified model port produces one full-text completion
  (`generate_text`), so incremental responsiveness is implemented at the
  sentence level (bounded incremental synthesis/playback) plus the
  deterministic acknowledgment layer, without weakening the architecture.
- Genuine key-release semantics for push-to-talk cannot be claimed from
  this evidence (Electron global shortcuts report triggers only); the
  bounded capture timeout and explicit toggle stand in until native
  evidence exists.

### 9.1 P5-N16 privacy lifecycle and settlement closure (Linux evidence)

- **Interval phase/ownership validation.**  Every capture interval carries
  an exact phase (`open` / `released` / `closed`); a delayed admission
  response for an interval that has closed (release, cancellation,
  revocation, disable, shutdown or replacement) can NEVER return it to
  recording - with or without a replacement interval.  An intentional
  release keeps its phase while its settlement is in flight, so
  recognition-operation adoption after a completed release is processed
  even when a newer interval exists.
- **Cancellation settlement vocabulary.**  The wire cancellation payload
  carries `cancellation.outcome` (`CANCELLATION_REQUESTED` |
  `CANCELLATION_ACKNOWLEDGED` | ...).  The desktop presents `cancelled`
  ONLY for an authoritative `CANCELLATION_ACKNOWLEDGED`; a requested
  cancellation presents as `cancelling` (settling), and unavailable,
  malformed, unverified and still-settling outcomes stay distinguishable
  (`unverified` / `refused`).  The backend measures settlement after a
  bounded wait (0.25 s) for cancelled recognition jobs to unwind - a
  teardown race never mislabels an acknowledged cancellation, and a job
  genuinely still settling reports `CANCELLATION_REQUESTED`.
- **Verified device closure requires explicit settlement.**  `mic.revoke`
  and the settings-based microphone-disable path report verified device
  closure only on an explicit `settled: true`; a missing settlement field
  is never success.  A no-op stop can never convert an unresolved capture
  into verified closure; a failed worker stop is retained and retried.
- **Synchronous privacy invalidation.**  A validated disable/revoke/
  shutdown invalidates capture authority synchronously at the user's
  request - authority epoch, local consent, the live interval and the
  admission gate - before any queued backend reconciliation.  A pending
  authorization can never return GRANTED after any privacy release, and
  PTT press never transmits a capture admission request without local
  microphone enablement and valid consent, or while a privacy release or
  shutdown is pending.  The backend remains the final capture authority;
  trusted IPC validation, metadata-only restrictions and the Chromium
  media denial are unchanged.
- **P5-N17 privacy recovery and late settlement.**  A verified privacy
  reconciliation settles ITS OWN owned pending privacy operation (token);
  an older reconciliation never clears a newer pending release, an
  unverified release is never silently settled or bypassed by a subsequent
  enable (`privacy_release_pending` refusal), and unrelated output-only
  settings updates never mark privacy operations (only an actual
  privacy-releasing TRANSITION does).  Microphone-derived release
  processing binds to the privacy AUTHORITY GENERATION in force when the
  release began: any revoke/disable/shutdown voids outstanding adoption
  authority even when no shortcut interval remains pressed, while
  legitimate completed-release adoption (including newer-interval
  coexistence) is preserved and typed tasks are untouched.  A settings
  transaction that resumes after shutdown applies nothing locally,
  registers no shortcut and rolls back the authoritative change with
  explicit evidence.
- **P5-N18 package reconciliation namespace (Linux evidence).**  The
  native failure above was reproduced on a controlled fixture through the
  ACTUAL trust core BEFORE the correction: a legitimately added wheel
  module was refused as `REFUSED: unexpected file in the package area:
  py312/site-packages/aether/voice/capture_boundary.py` (exit 2).  The
  correction makes every `_reconcile` comparison single-namespace -
  runtime-root-relative, with the site-packages prefix derived from the
  validated runtime layout - at the Apply, Verify and Approve call sites,
  without allowing arbitrary additional Python files, weakening integrity
  validation or excluding the module from the wheel.  The changed-file-set
  regression (one unchanged, one modified, one added, one removed module
  plus metadata) verifies the exact `changed.added/removed/updated`
  contents on the existing package layout AND a differently nested
  synthetic site-packages layout; unexpected non-wheel modules, missing
  members, modified members, unrelated runtime drift and path/reparse
  violations still fail closed; a failed application is followed by
  verified recovery and a fresh successor transaction from the restored
  approved baseline (the failed transaction is never reused or
  overwritten).
- **P5-N18 queued PTT shutdown revalidation (Linux evidence).**  The
  native defect above (`configured: true` after shutdown behind a deferred
  settings transaction) is reproduced by a deterministic regression
  through the actual production IPC handler and corrected at the queued
  operation's own shutdown/authority admission boundary: no shortcut is
  ever registered after shutdown begins (test 22 of 22 in the P5-N16
  lifecycle suite).  All 21 P5-N17 lifecycle regressions, authenticated
  cross-language integration, microphone consent and exact-interval
  ownership protections are preserved; no microphone redesign was
  performed.
- This evidence is Linux integration evidence and remains separate from
  native Windows acceptance.
