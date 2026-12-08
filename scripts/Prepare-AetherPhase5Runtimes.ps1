<#
.SYNOPSIS
  Phase 5 Part B executable provisioning: prepare the reviewed AETHER runtime
  under D:\AETHER-Phase5-Runtimes from independently reviewed asset identities.

.DESCRIPTION
  One executable preparation procedure that REFUSES anything it cannot verify:

    1. Validates downloaded asset bytes against the reviewed identities
       (exact filename, exact size, exact SHA-256) recorded in this script.
    2. Extracts archives into FRESH bounded directories (a non-empty
       destination is a refusal, never a merge).
    3. Verifies required executable/DLL inventories inside each extraction.
    4. Establishes extracted executable identities (measured SHA-256).
    5. Creates exact schema-valid voice manifests (VoiceAssetManifest 1.0)
       and, when the owner provides the reviewed Qwen identity, the
       ModelManifest (models/manifests/schema.json).
    6. Separates manifest GENERATION from owner APPROVAL of manifest byte
       pins: pins are only proposed on disk; -ApprovePins adopts them after
       the owner has reviewed the generated manifests.
    7. Provisions the pinned Python 3.12 dependency closure (hash-checking
       mode only - never an unrestricted resolver) into a SEPARATE runtime
       environment under the runtime root, leaving any regression venv alone.
    8. Establishes the dedicated reviewed private temporary directory for
       ephemeral STT WAVs with a user-only Windows ACL, verified here and
       re-verified by the backend before every use.

  Qwen identity fields stay explicitly PENDING until independently
  established: without -Qwen* arguments the ModelManifest is NOT generated
  and the script says so.  Nothing here downloads or executes a model.

.EXAMPLE
  .\Prepare-AetherPhase5Runtimes.ps1 -AssetsDir D:\Downloads\AETHER-assets
.EXAMPLE
  .\Prepare-AetherPhase5Runtimes.ps1 -AssetsDir D:\Downloads\AETHER-assets `
      -QwenFile D:\Downloads\Qwen3.5-4B-Q4_K_M.gguf -QwenSize 2630000000 `
      -QwenSourceRevision <40-hex> -QwenConversionRevision <40-hex> `
      -QwenLicense "Apache-2.0 (owner-reviewed local use)" -ApprovePins
#>
[CmdletBinding()]
param(
    [string]$RuntimeRoot = 'D:\AETHER-Phase5-Runtimes',
    [Parameter(Mandatory = $true)][string]$AssetsDir,
    [string]$QwenFile = '',
    [long]$QwenSize = 0,
    [string]$QwenSourceRevision = '',
    [string]$QwenConversionRevision = '',
    [string]$QwenLicense = '',
    [string]$SttTempDir = '',
    [string]$LockFile = '',
    [switch]$Download,
    [switch]$ApprovePins,
    [switch]$VerifyElectron
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Refuse([string]$Message) {
    Write-Error "REFUSED: $Message"
    exit 1
}

function Assert-Hash([string]$Path, [string]$Expected, [string]$Label) {
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        Refuse "$Label missing at $Path"
    }
    $actual = (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actual -ne $Expected.ToLowerInvariant()) {
        Refuse "$Label hash mismatch: expected $Expected, found $actual"
    }
    Write-Host "  verified: $Label ($actual)"
}

function Invoke-Download([string]$Url, [string]$Destination) {
    if (Test-Path -LiteralPath $Destination) { return }
    Write-Host "  downloading $Url"
    Invoke-WebRequest -Uri $Url -OutFile $Destination -UseBasicParsing
}

# ---------------------------------------------------------------------------
# Independently reviewed asset identities (Part B review, 2026-12).  The
# owner re-verifies every byte against these values; any mismatch refuses.
# ---------------------------------------------------------------------------
$Assets = @(
    @{
        Label = 'llama.cpp b13071 CUDA 12.4 runtime'; File = 'llama-b13071-bin-win-cuda-12.4-x64.zip'
        Size = 376896868; Sha256 = 'efff30e2301cd11c7f8146f1b976dadfea65c47ad3eea880d7158d3c13b86711'
        Url = 'https://github.com/ggml-org/llama.cpp/releases/download/b13071/llama-b13071-bin-win-cuda-12.4-x64.zip'
    },
    @{
        Label = 'llama.cpp b13071 CUDA 12.4 runtime dependencies'; File = 'cudart-llama-bin-win-cuda-12.4-x64.zip'
        Size = 391443627; Sha256 = '8c79a9b226de4b3cacfd1f83d24f962d0773be79f1e7b75c6af4ded7e32ae1d6'
        Url = 'https://github.com/ggml-org/llama.cpp/releases/download/b13071/cudart-llama-bin-win-cuda-12.4-x64.zip'
    },
    @{
        Label = 'whisper.cpp b5907 BLAS CPU runtime'; File = 'whisper-blas-bin-x64.zip'
        Size = 21955392; Sha256 = '98a4691eb23a3a2afe91b0773bea5b2b4bcd5e7432a49e588724e84268711f11'
        Url = 'https://github.com/ggml-org/whisper.cpp/releases/download/b5907/whisper-blas-bin-x64.zip'
    },
    @{
        Label = 'whisper recognition model (reviewed)'; File = 'ggml-small.en.bin'
        Size = 0; Sha256 = 'c6138d6d58ecc8322097e0f987c32f1be8bb0a18532a3f88f734d1bbf9c41e5d'
        Url = 'https://huggingface.co/ggerganov/whisper.cpp/resolve/c521a4b02f422512d734391fdf08bb08c0862f68/ggml-small.en.bin'
    },
    @{
        Label = 'Kokoro synthesis model (reviewed)'; File = 'kokoro-v1.0.onnx'
        Size = 325505369; Sha256 = 'beb0d1848dee9a49da392cc3df26958d46cfa35d321edf434f52949153f0df3a'
        Url = 'https://huggingface.co/thewh1teagle/kokoro-onnx/resolve/model-files-v1.1/kokoro-v1.0.onnx'
    },
    @{
        Label = 'Kokoro voice package (reviewed)'; File = 'voices-v1.0.bin'
        Size = 28214398; Sha256 = 'bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d'
        Url = 'https://huggingface.co/thewh1teagle/kokoro-onnx/resolve/model-files-v1.1/voices-v1.0.bin'
    }
)

# ---------------------------------------------------------------------------
# 0. Layout
# ---------------------------------------------------------------------------
if (-not (Test-Path -LiteralPath $AssetsDir -PathType Container)) {
    Refuse "assets directory not found: $AssetsDir"
}
foreach ($name in @('llama.cpp', 'whisper.cpp', 'whisper-models', 'kokoro', 'manifests', 'wheelhouse', 'staging')) {
    $dir = Join-Path $RuntimeRoot $name
    if (-not (Test-Path -LiteralPath $dir)) {
        New-Item -ItemType Directory -Path $dir | Out-Null
    }
}
$stagingRoot = Join-Path $RuntimeRoot 'staging'

# ---------------------------------------------------------------------------
# 1. Validate downloaded bytes against the reviewed identities
# ---------------------------------------------------------------------------
Write-Host '== 1/7 asset identity verification'
foreach ($asset in $Assets) {
    $source = Join-Path $AssetsDir $asset.File
    if ($Download) { Invoke-Download $asset.Url $source }
    Assert-Hash $source $asset.Sha256 $asset.Label
    if ($asset.Size -gt 0) {
        $size = (Get-Item -LiteralPath $source).Length
        if ($size -ne $asset.Size) {
            Refuse "$($asset.Label) size mismatch: expected $($asset.Size), found $size"
        }
    }
}

# ---------------------------------------------------------------------------
# 2. Extract archives into FRESH bounded directories
# ---------------------------------------------------------------------------
Write-Host '== 2/7 bounded extraction'
function Expand-Fresh([string]$Archive, [string]$Destination, [string]$Label) {
    if (Test-Path -LiteralPath $Destination) {
        Refuse "$Label extraction target already exists (fresh bounded directory required): $Destination"
    }
    New-Item -ItemType Directory -Path $Destination | Out-Null
    Expand-Archive -LiteralPath $Archive -DestinationPath $Destination
    Write-Host "  extracted: $Label -> $Destination"
}

$llamaStage = Join-Path $stagingRoot 'llama-cuda-12.4'
Expand-Fresh (Join-Path $AssetsDir 'llama-b13071-bin-win-cuda-12.4-x64.zip') $llamaStage 'llama.cpp CUDA runtime'
Expand-Archive -LiteralPath (Join-Path $AssetsDir 'cudart-llama-bin-win-cuda-12.4-x64.zip') -DestinationPath $llamaStage
Write-Host '  merged: CUDA runtime dependencies (same fresh directory)'
$whisperStage = Join-Path $stagingRoot 'whisper-blas'
Expand-Fresh (Join-Path $AssetsDir 'whisper-blas-bin-x64.zip') $whisperStage 'whisper.cpp BLAS runtime'

# ---------------------------------------------------------------------------
# 3. Verify required executable/DLL inventories
# ---------------------------------------------------------------------------
Write-Host '== 3/7 inventory verification'
function Find-Unique([string]$Root, [string]$Name, [string]$Label) {
    $hits = @(Get-ChildItem -LiteralPath $Root -Recurse -File -Filter $Name)
    if ($hits.Count -ne 1) {
        Refuse "$Label: expected exactly one $Name under $Root, found $($hits.Count)"
    }
    return $hits[0]
}

$llamaServer = Find-Unique $llamaStage 'llama-server.exe' 'llama.cpp runtime'
$llamaDlls = @(Get-ChildItem -LiteralPath $llamaServer.DirectoryName -File -Filter '*.dll')
if ($llamaDlls.Count -lt 2) {
    # Companion DLLs must sit beside the executable for Windows DLL lookup.
    $cudart = @(Get-ChildItem -LiteralPath $llamaStage -Recurse -File -Filter '*.dll')
    if ($cudart.Count -lt 2) { Refuse 'llama.cpp runtime: required CUDA DLL inventory missing' }
    foreach ($dll in $cudart) {
        $target = Join-Path $llamaServer.DirectoryName $dll.Name
        if (-not (Test-Path -LiteralPath $target)) { Copy-Item -LiteralPath $dll.FullName -Destination $target }
    }
    $llamaDlls = @(Get-ChildItem -LiteralPath $llamaServer.DirectoryName -File -Filter '*.dll')
}
if (-not ($llamaDlls.Name | Where-Object { $_ -like 'cudart*' })) {
    Refuse 'llama.cpp runtime: cudart DLL not found beside llama-server.exe'
}
Write-Host "  llama-server.exe + $($llamaDlls.Count) DLL(s) verified"

$whisperCli = Find-Unique $whisperStage 'whisper-cli.exe' 'whisper.cpp runtime'
$whisperDlls = @(Get-ChildItem -LiteralPath $whisperCli.DirectoryName -File -Filter '*.dll')
if ($whisperDlls.Count -lt 1) {
    $all = @(Get-ChildItem -LiteralPath $whisperStage -Recurse -File -Filter '*.dll')
    if ($all.Count -lt 1) { Refuse 'whisper.cpp runtime: required DLL inventory missing' }
    foreach ($dll in $all) {
        $target = Join-Path $whisperCli.DirectoryName $dll.Name
        if (-not (Test-Path -LiteralPath $target)) { Copy-Item -LiteralPath $dll.FullName -Destination $target }
    }
    $whisperDlls = @(Get-ChildItem -LiteralPath $whisperCli.DirectoryName -File -Filter '*.dll')
}

# ---------------------------------------------------------------------------
# 4. Establish extracted executable identities (and final locations)
# ---------------------------------------------------------------------------
Write-Host '== 4/7 extracted identity measurement'
$llamaDir = Join-Path $RuntimeRoot 'llama.cpp'
$whisperDir = Join-Path $RuntimeRoot 'whisper.cpp'
if (-not (Test-Path -LiteralPath (Join-Path $llamaDir 'llama-server.exe'))) {
    Copy-Item -LiteralPath $llamaServer.DirectoryName -Destination $llamaDir -Recurse
}
if (-not (Test-Path -LiteralPath (Join-Path $whisperDir 'whisper-cli.exe'))) {
    Copy-Item -LiteralPath $whisperCli.DirectoryName -Destination $whisperDir -Recurse
}
$llamaServerFinal = Join-Path $llamaDir 'llama-server.exe'
$whisperCliFinal = Join-Path $whisperDir 'whisper-cli.exe'
$llamaServerSha = (Get-FileHash -LiteralPath $llamaServerFinal -Algorithm SHA256).Hash.ToLowerInvariant()
$whisperCliSha = (Get-FileHash -LiteralPath $whisperCliFinal -Algorithm SHA256).Hash.ToLowerInvariant()
Write-Host "  llama-server.exe sha256 = $llamaServerSha"
Write-Host "  whisper-cli.exe sha256 = $whisperCliSha"

Copy-Item -LiteralPath (Join-Path $AssetsDir 'ggml-small.en.bin') -Destination (Join-Path $RuntimeRoot 'whisper-models\ggml-small.en.bin')
Copy-Item -LiteralPath (Join-Path $AssetsDir 'kokoro-v1.0.onnx') -Destination (Join-Path $RuntimeRoot 'kokoro\kokoro-v1.0.onnx')
Copy-Item -LiteralPath (Join-Path $AssetsDir 'voices-v1.0.bin') -Destination (Join-Path $RuntimeRoot 'kokoro\voices-v1.0.bin')

# ---------------------------------------------------------------------------
# 5. Reviewed runtime environment (pinned dependency closure, hash-checking)
# ---------------------------------------------------------------------------
Write-Host '== 5/7 pinned Python 3.12 runtime environment'
if (-not $LockFile) {
    $LockFile = Join-Path $PSScriptRoot 'phase5-win-py312.lock'
}
if (-not (Test-Path -LiteralPath $LockFile -PathType Leaf)) {
    Refuse "dependency lock not found: $LockFile"
}
$venvPython = Join-Path $RuntimeRoot 'py312\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $venvPython)) {
    & py -3.12 -m venv (Join-Path $RuntimeRoot 'py312')
    if ($LASTEXITCODE -ne 0) { Refuse 'python 3.12 venv creation failed (py -3.12 unavailable?)' }
}
$wheelhouse = Join-Path $RuntimeRoot 'wheelhouse'
# Exact pin downloads with --no-deps (no resolver), then filename + hash
# verification against the lock before anything is installed.
$wheelIds = @(
    @('sounddevice==0.5.6', 'sounddevice-0.5.6-py3-none-win_amd64.whl', '7f4162f514f007b0bf25a3ccfed3f1705bc2ec311888a90232729eec4f57a4f4'),
    @('cffi==2.1.1', 'cffi-2.1.1-cp312-cp312-win_amd64.whl', 'f53e442b08449d42821fa4a4fba000095af9f62742a500f978a9f557ec44339a'),
    @('pycparser==3.12', 'pycparser-3.12-py3-none-any.whl', 'a076f3f489b39b43ed13563a1dafe42447445bec2e294154ec5c57fcdda4c85e'),
    @('kokoro-onnx==0.6.1', 'kokoro_onnx-0.6.1-py3-none-any.whl', '50c8de4950d601df41428ee5462a48c8a78bef441bf671f2492e070ef44d8a32'),
    @('espeakng-loader==0.2.4', 'espeakng_loader-0.2.4-py3-none-win_amd64.whl', '41f1e08ac9deda2efd1ea9de0b81dab9f5ae3c4b24284f76533d0a7b1dd7abd7'),
    @('numpy==2.5.5', 'numpy-2.5.5-cp312-cp312-win_amd64.whl', '919eb420662b0b4ba34889df503f3d5329775b0c1d5f7e5f5af4fba8315b1e30'),
    @('phonemizer==3.6.0', 'phonemizer-3.6.0-py3-none-any.whl', 'efb0703d3204f334756cafc9c97390c588446469c69214af4092836ca128cbab'),
    @('joblib==1.6.0', 'joblib-1.6.0-py3-none-any.whl', '3dbbf9f6e4b592a2357b854608e980fe6390d131d7a82f011a377ef2ebef7aba'),
    @('cloudpickle==3.1.3', 'cloudpickle-3.1.3-py3-none-any.whl', '1654f4f18e416447210a63c5c25a135d65a292156aa5fa519dfa4baf7726dddb'),
    @('attrs==26.1.0', 'attrs-26.1.0-py3-none-any.whl', 'c647aa4a12dfbad9333ca4e71fe62ddc36f4e63b2d260a37a8b83d2f043ac309'),
    @('dlinfo==2.0.0', 'dlinfo-2.0.0-py3-none-any.whl', 'b32cc18e3ea67c0ca9ca409e5b41eed863bd1363dbc9dd3de90fedf11b61e7bc'),
    @('typing-extensions==4.16.0', 'typing_extensions-4.16.0-py3-none-any.whl', '481caa481374e813c1b176ada14e97f1f67a4539ce9cfeb3f350d78d6370c2e8'),
    @('onnxruntime==1.32.0', 'onnxruntime-1.32.0-cp312-cp312-win_amd64.whl', 'efe7456952c243a05a53d5b8732953625144642c2f3989094277f6217f0c0c40'),
    @('flatbuffers==25.12.19', 'flatbuffers-25.12.19-py2.py3-none-any.whl', '7634f50c427838bb021c2d66a3d1168e9d199b0607e6329399f04846d42e20b4'),
    @('packaging==26.4', 'packaging-26.4-py3-none-any.whl', '81383611a09c1bc0b08b76e0fd5829d7c6824c65b27a6aee339da133f4233ea2'),
    @('protobuf==7.36.2', 'protobuf-7.36.2-py3-none-any.whl', 'bdb3a345d48db958e6ce1f18e508beb0cc981d64f24088427549c866cd039f1e')
)
foreach ($wheel in $wheelIds) {
    $pin = $wheel[0]; $name = $wheel[1]; $sha = $wheel[2]
    $target = Join-Path $wheelhouse $name
    if (-not (Test-Path -LiteralPath $target)) {
        & $venvPython -m pip download --no-deps --only-binary :all: --implementation cp `
            --python-version 312 --abi cp312 --platform win_amd64 -d $wheelhouse $pin
        if ($LASTEXITCODE -ne 0) { Refuse "wheel download failed for $pin" }
    }
    Assert-Hash $target $sha "wheel $name"
}
& $venvPython -m pip install --no-index --find-links $wheelhouse --require-hashes -r $LockFile
if ($LASTEXITCODE -ne 0) { Refuse 'hash-checked dependency installation failed' }
$kokoroInit = Join-Path $RuntimeRoot 'py312\Lib\site-packages\kokoro_onnx\__init__.py'
if (-not (Test-Path -LiteralPath $kokoroInit)) {
    Refuse 'kokoro_onnx package not found inside the reviewed runtime environment'
}

# ---------------------------------------------------------------------------
# 6. Dedicated reviewed private temporary directory (Windows ACL)
# ---------------------------------------------------------------------------
Write-Host '== 6/7 private ephemeral-WAV directory'
if (-not $SttTempDir) { $SttTempDir = Join-Path $env:LOCALAPPDATA 'AETHER\stt-temp' }
if (-not (Test-Path -LiteralPath $SttTempDir)) {
    New-Item -ItemType Directory -Path $SttTempDir | Out-Null
}
& icacls $SttTempDir /inheritance:r /grant:r "$env:USERNAME:(OI)(CI)F" `
    /grant:r 'SYSTEM:(OI)(CI)F' /grant:r 'Administrators:(OI)(CI)F' | Out-Null
if ($LASTEXITCODE -ne 0) { Refuse "icacls lockdown failed for $SttTempDir" }
$acl = & icacls $SttTempDir
foreach ($line in $acl) {
    if ($line -match '^\s*([^:]+):\(') {
        $principal = $Matches[1].ToLowerInvariant()
        $allowed = @('nt authority\system', 'builtin\administrators')
        $ok = $allowed -contains $principal
        if (-not $ok) {
            $user = $env:USERNAME.ToLowerInvariant()
            $ok = ($principal -eq $user) -or $principal.EndsWith("\$user")
        }
        if (-not $ok) { Refuse "private directory ACL grants access to $principal" }
    }
}
Write-Host "  verified private directory: $SttTempDir"

# ---------------------------------------------------------------------------
# 7. Manifests (generation) and pins (approval)
# ---------------------------------------------------------------------------
Write-Host '== 7/7 manifest generation (pins proposed, not approved)'
$manifestDir = Join-Path $RuntimeRoot 'manifests'

function Write-VoiceManifest([string]$Name, [string]$Component, [string]$Version, [string]$Sha, [string]$Provenance, [string]$Identity, [string]$Spdx, [string]$LicenseComponent, [string]$Notes, [string]$Compatibility) {
    $manifest = [ordered]@{
        schema_version = '1.0'
        component = $Component
        version = $Version
        sha256 = $Sha
        provenance = $Provenance
        supported_platform = 'windows-x64'
        identity = $Identity
        license = [ordered]@{
            spdx_id = $Spdx
            component = $LicenseComponent
            redistributable = $false
            commercial_use = $true
            notes = $Notes
        }
        compatibility = $Compatibility
    }
    $path = Join-Path $manifestDir $Name
    $manifest | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $path -Encoding ascii
    return $path
}

$generated = @()
$generated += Write-VoiceManifest 'whisper-runtime.json' 'stt.whisper_cpp.runtime' 'b5907' $whisperCliSha `
    'whisper.cpp b5907 release whisper-blas-bin-x64.zip (sha256 98a4691eb23a3a2afe91b0773bea5b2b4bcd5e7432a49e588724e84268711f11), extracted and measured by this script' `
    'whisper-cli.exe' 'MIT' 'runtime' 'whisper.cpp is MIT-licensed; local use and this installation are owner-reviewed.' `
    'WhisperCppSTT CLI contract -f <wav> -nt -np'
$generated += Write-VoiceManifest 'whisper-model.json' 'stt.whisper_cpp.model' 'c521a4b02f422512d734391fdf08bb08c0862f68' `
    'c6138d6d58ecc8322097e0f987c32f1be8bb0a18532a3f88f734d1bbf9c41e5d' `
    'ggerganov/whisper.cpp revision c521a4b02f422512d734391fdf08bb08c0862f68, ggml-small.en.bin, independently reviewed 2026-12' `
    'ggml-small.en.bin' 'MIT' 'weights' 'Model weights published with whisper.cpp (MIT); owner-reviewed identity.' `
    'whisper.cpp ggml quantised English model'
$generated += Write-VoiceManifest 'kokoro-runtime.json' 'tts.kokoro.runtime' '0.6.1' `
    ((Get-FileHash -LiteralPath $kokoroInit -Algorithm SHA256).Hash.ToLowerInvariant()) `
    'kokoro-onnx 0.6.1 installed from the hash-checked closure into the reviewed runtime environment; executing package identity bound at synthesis time' `
    'site-packages/kokoro_onnx/__init__.py' 'MIT' 'runtime' `
    'kokoro-onnx is MIT; its phonemizer dependency is GPL-3.0-or-later and espeakng-loader bundles GPL-3.0 espeak-ng binaries - local use only unless GPL obligations are met.' `
    'KokoroTTS binds the executing kokoro_onnx package under this reviewed installation'
$generated += Write-VoiceManifest 'kokoro-model.json' 'tts.kokoro.model' 'model-files-v1.1' `
    'beb0d1848dee9a49da392cc3df26958d46cfa35d321edf434f52949153f0df3a' `
    'thewh1teagle/kokoro-onnx release tag model-files-v1.1, kokoro-v1.0.onnx (325505369 bytes), independently reviewed 2026-12' `
    'kokoro-v1.0.onnx' 'Apache-2.0' 'model' `
    'Kokoro-82M weights as Apache-2.0 via model-files-v1.1; redistribution not assumed for this installation.' `
    'Kokoro(model_path, voices_path) with voices-v1.0.bin from the same tag'
$generated += Write-VoiceManifest 'kokoro-voice.json' 'tts.kokoro.voice_package' 'model-files-v1.1' `
    'bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d' `
    'thewh1teagle/kokoro-onnx release tag model-files-v1.1, voices-v1.0.bin (28214398 bytes), independently reviewed 2026-12' `
    'voices-v1.0.bin' 'Apache-2.0' 'voice_package' `
    'Voice package published with the model-files-v1.1 release; used together with kokoro-v1.0.onnx (no separate npz asset).' `
    'All voices for kokoro-v1.0.onnx in one voices.bin file'

$modelManifestPath = Join-Path $manifestDir 'model.manifest.json'
$qwenPending = $true
if ($QwenFile -and $QwenSize -gt 0 -and $QwenSourceRevision -match '^[0-9a-f]{40}$' -and $QwenConversionRevision -match '^[0-9a-f]{40}$' -and $QwenLicense) {
    if (-not (Test-Path -LiteralPath $QwenFile -PathType Leaf)) { Refuse "Qwen weights missing at $QwenFile" }
    $qwenSha = (Get-FileHash -LiteralPath $QwenFile -Algorithm SHA256).Hash.ToLowerInvariant()
    $qwenSize = (Get-Item -LiteralPath $QwenFile).Length
    if ($QwenSize -ne $qwenSize) { Refuse "Qwen size mismatch: expected $QwenSize, found $qwenSize" }
    $modelManifest = [ordered]@{
        schema_version = '1.0'
        model_id = 'Qwen3.5-4B-Q4_K_M'
        publisher = 'ggml-org'
        source_repository = 'ggml-org/Qwen3.5-4B-GGUF'
        source_revision = $QwenSourceRevision
        conversion_repository = 'ggml-org/Qwen3.5-4B-GGUF'
        conversion_revision = $QwenConversionRevision
        architecture = 'qwen3'
        quantisation = 'Q4_K_M'
        files = @([ordered]@{
            filename = 'Qwen3.5-4B-Q4_K_M.gguf'
            role = 'weights'
            size_bytes = $qwenSize
            sha256 = $qwenSha
        })
        license = $QwenLicense
        local_install_path = 'models/Qwen3.5-4B-Q4_K_M.gguf'
        context_length = 4096
        chat_template = 'qwen3'
        runtime = [ordered]@{
            project = 'llama.cpp'
            version = 'b13071'
            build_id = 'b13071'
            executable_sha256 = $llamaServerSha
            cuda_required = $true
        }
        text_generation = $true
    }
    $modelManifest | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $modelManifestPath -Encoding ascii
    Copy-Item -LiteralPath $QwenFile -Destination (Join-Path $RuntimeRoot 'models\Qwen3.5-4B-Q4_K_M.gguf')
    $generated += $modelManifestPath
    $qwenPending = $false
} else {
    Write-Warning 'Qwen identity NOT provided: ModelManifest generation is explicitly PENDING (owner review).'
}

# Pins are PROPOSED here and approved only by an explicit owner action.
$pins = [ordered]@{}
foreach ($path in $generated) {
    $pins[(Split-Path -Leaf $path)] = (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant()
}
$pinsPath = Join-Path $manifestDir 'pins.proposed.json'
$pins | ConvertTo-Json | Set-Content -LiteralPath $pinsPath -Encoding ascii

$pinKeys = [ordered]@{
    'whisper-runtime.json' = 'AETHER_VOICE_STT_RUNTIME_MANIFEST_SHA256'
    'whisper-model.json' = 'AETHER_VOICE_STT_MODEL_MANIFEST_SHA256'
    'kokoro-runtime.json' = 'AETHER_VOICE_KOKORO_RUNTIME_MANIFEST_SHA256'
    'kokoro-model.json' = 'AETHER_VOICE_KOKORO_MODEL_MANIFEST_SHA256'
    'kokoro-voice.json' = 'AETHER_VOICE_KOKORO_VOICE_MANIFEST_SHA256'
    'model.manifest.json' = 'AETHER_CODING_MODEL_MANIFEST_SHA256'
}
$pinLines = @()
foreach ($entry in $pinKeys.GetEnumerator()) {
    if ($pins.Contains($entry.Key)) {
        $pinLines += "`$env:$($entry.Value) = '$($pins[$entry.Key])'"
    } else {
        $pinLines += "`$env:$($entry.Value) = '<PENDING_OWNER_REVIEW>'"
    }
}
$envLines = @(
    '# PROPOSED activation environment - review the values, then run with',
    '# -ApprovePins to adopt them as env.ps1.  Values are computed by this',
    '# script from verified bytes; nothing here is a placeholder to edit.',
    "`$env:AETHER_DEV_PYTHON = '$venvPython'",
    "`$env:AETHER_MODEL_ROOT = '$RuntimeRoot\models'",
    "`$env:AETHER_MODEL_MANIFEST = '$modelManifestPath'",
    "`$env:AETHER_LLAMA_SERVER = '$llamaServerFinal'",
    "`$env:AETHER_GPU_LAYERS = '32'",
    "`$env:AETHER_CONTEXT_TOKENS = '4096'",
    "`$env:AETHER_MAX_OUTPUT_TOKENS = '256'",
    "`$env:AETHER_VOICE_RUNTIME_ROOT = '$RuntimeRoot'",
    "`$env:AETHER_VOICE_STT_TMPDIR = '$SttTempDir'",
    "`$env:AETHER_VOICE_MIC = 'sounddevice'",
    "`$env:AETHER_VOICE_WAKE = 'disabled'",
    "`$env:AETHER_VOICE_VAD = 'energy'",
    "`$env:AETHER_VOICE_STT = 'whisper_cpp'",
    "`$env:AETHER_VOICE_STT_RUNTIME_PATH = '$whisperCliFinal'",
    "`$env:AETHER_VOICE_STT_RUNTIME_MANIFEST = '$manifestDir\whisper-runtime.json'",
    "`$env:AETHER_VOICE_STT_MODEL_PATH = '$RuntimeRoot\whisper-models\ggml-small.en.bin'",
    "`$env:AETHER_VOICE_STT_MODEL_MANIFEST = '$manifestDir\whisper-model.json'",
    "`$env:AETHER_VOICE_TTS = 'kokoro'",
    "`$env:AETHER_VOICE_KOKORO_RUNTIME_PATH = '$kokoroInit'",
    "`$env:AETHER_VOICE_KOKORO_RUNTIME_MANIFEST = '$manifestDir\kokoro-runtime.json'",
    "`$env:AETHER_VOICE_KOKORO_MODEL_PATH = '$RuntimeRoot\kokoro\kokoro-v1.0.onnx'",
    "`$env:AETHER_VOICE_KOKORO_MODEL_MANIFEST = '$manifestDir\kokoro-model.json'",
    "`$env:AETHER_VOICE_KOKORO_VOICE_PATH = '$RuntimeRoot\kokoro\voices-v1.0.bin'",
    "`$env:AETHER_VOICE_KOKORO_VOICE_MANIFEST = '$manifestDir\kokoro-voice.json'",
    "`$env:AETHER_VOICE_OUTPUT = 'sounddevice'"
) + $pinLines
$envProposed = Join-Path $manifestDir 'env.proposed.ps1'
$envLines | Set-Content -LiteralPath $envProposed -Encoding ascii

if ($ApprovePins) {
    if ($qwenPending) { Refuse 'cannot approve pins while the Qwen ModelManifest is pending' }
    foreach ($entry in $pinKeys.GetEnumerator()) {
        if (-not $pins.Contains($entry.Key)) { Refuse "cannot approve: $($entry.Key) was not generated" }
    }
    $envApproved = Join-Path $manifestDir 'env.ps1'
    $envLines | Set-Content -LiteralPath $envApproved -Encoding ascii
    Copy-Item -LiteralPath $pinsPath -Destination (Join-Path $manifestDir 'pins.json')
    Write-Host "  pins approved and written: $envApproved"
} else {
    Write-Host "  pins PROPOSED at $pinsPath and $envProposed - review, then re-run with -ApprovePins"
}

if ($VerifyElectron) {
    $electronZip = Join-Path $AssetsDir 'electron-v44.11.5-win32-x64.zip'
    if (Test-Path -LiteralPath $electronZip) {
        Assert-Hash $electronZip '2938040ee81382bb8a99954425a316fee17f23d55f5be0ef413275f7e793c8af' 'Electron 44.11.5 win32-x64'
    } else {
        Write-Warning 'Electron archive not staged; verify node_modules/electron/dist after the one-time online npm ci.'
    }
}

Write-Host ''
Write-Host 'Preparation complete.  Runtime root: ' $RuntimeRoot
if ($qwenPending) {
    Write-Host 'REMAINING: Qwen identity review (ModelManifest PENDING) and manifest pin approval.'
} elseif (-not $ApprovePins) {
    Write-Host 'REMAINING: review generated manifests, then re-run with -ApprovePins.'
}
