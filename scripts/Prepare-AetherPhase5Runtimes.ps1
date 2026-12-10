<#
.SYNOPSIS
  Phase 5 Part B final native provisioning orchestrator (Windows).

.DESCRIPTION
  Distinct executable modes over one reviewed runtime root:

    Prepare          verify reviewed asset bytes against INDEPENDENT expected
                     identities, place them into FRESH bounded destinations,
                     provision the complete pinned Python 3.12 runtime
                     environment (backend uv.lock closure + voice closure +
                     controlled build dependencies + aether itself), establish
                     the fresh dedicated private STT directory with exact SID
                     ACLs, emit + backend-validate the manifests, and write
                     manifests\inventory.proposed.json plus env.proposed.ps1.
    VerifyProposal   re-verify every byte of the existing proposal with ZERO
                     writes (independent check before approval).
    Approve          consume the existing proposal, re-verify assets and
                     manifests against it (no extraction, no dependency
                     installation, no manifest regeneration), require the
                     EXACT reviewed proposal digest, and adopt
                     manifests\inventory.json + env.ps1.
    StagePackageUpdate / ApplyPackageUpdate / VerifyPackageUpdate /
    ApprovePackageUpdate / RecoverPackageUpdate
                     controlled offline update of ONLY the installed aether
                     backend package (PR #40 correction consumption):
                     staged offline wheel bound to the reviewed source
                     commit and the original approval, one owner-authorized
                     mutation with bounded backup + complete reconciliation,
                     independent verification + digest-bound revised
                     approval, and bounded recovery.  The original proposal
                     and approval artifacts are never rewritten.
    ResumePreparation  evidence-backed continuation after asset placement
                     already succeeded (e.g. preparation stopped later):
                     independently re-verify archives and models, compare
                     the COMPLETE already-extracted llama.cpp/Whisper file
                     sets against the verified ZIP entries (refusing missing,
                     unexpected, drifted, reparse-point content), then run
                     the downstream steps unchanged.  Refuses if any
                     inventory artifact already exists.  Ordinary Prepare
                     keeps its full freshness requirements.

  Trust decisions are made by scripts\phase5_provision.py (the executed and
  demonstrated trust core); this script adds the Windows-only mechanics.
  Qwen is reused from the owner's existing VERIFIED copy (read-only) against
  the independently established identity; D:\A.E.T.H.E.R is never modified.

.EXAMPLE
  .\Prepare-AetherPhase5Runtimes.ps1 -Mode Prepare -AssetsDir D:\AETHER-Phase5-Runtimes\reviewed-downloads -PythonExe C:\Python312\python.exe
.EXAMPLE
  # evidence-backed continuation after placement already succeeded:
  .\Prepare-AetherPhase5Runtimes.ps1 -Mode ResumePreparation -AssetsDir D:\AETHER-Phase5-Runtimes\reviewed-downloads -PythonExe C:\Python312\python.exe
.EXAMPLE
  .\Prepare-AetherPhase5Runtimes.ps1 -Mode VerifyProposal -AssetsDir ... -PythonExe ...
  Get-FileHash .\..\manifests\inventory.proposed.json   # independent digest
.EXAMPLE
  .\Prepare-AetherPhase5Runtimes.ps1 -Mode Approve -AssetsDir ... -PythonExe ... -ProposalDigest <reviewed-digest>
.EXAMPLE
  # Bounded successor transaction (repeatable updates from the CURRENT
  # approved revised inventory; each transaction keeps its own immutable
  # namespace under package-update\transactions\<id> and preserves every
  # prior update's artifacts).  TWO DISTINCT digests are involved:
  #   -ExpectedBaselineProposalDigest = sha256(inventory.revised.proposed.json)
  #       the PRECEDING baseline proposal (verification binding);
  #   -ProposalDigest = sha256(<transaction>\inventory.proposed.json)
  #       the NEW successor proposal that ApprovePackageUpdate approves.
  .\Prepare-AetherPhase5Runtimes.ps1 -Mode StagePackageUpdate -PythonExe ... `
      -Transaction p5b-2026-12-07 -ExpectedApprovedDigest <current-approved-sha256> `
      -ExpectedBaselineProposalDigest <preceding-baseline-proposal-sha256> `
      -ExpectedSourceCommit <reviewed-commit>
  .\Prepare-AetherPhase5Runtimes.ps1 -Mode ApplyPackageUpdate -PythonExe ... `
      -Transaction p5b-2026-12-07 -ExpectedApprovedDigest <current-approved-sha256> `
      -ExpectedBaselineProposalDigest <preceding-baseline-proposal-sha256> `
      -ExpectedStagedDigest <staged-sha256>
  # ... VerifyPackageUpdate (same bindings) ...
  .\Prepare-AetherPhase5Runtimes.ps1 -Mode ApprovePackageUpdate -PythonExe ... `
      -Transaction p5b-2026-12-07 -ExpectedApprovedDigest <current-approved-sha256> `
      -ExpectedBaselineProposalDigest <preceding-baseline-proposal-sha256> `
      -ProposalDigest <NEW-successor-proposal-sha256> `
      -ExpectedStagedDigest <staged-sha256>
  .\Prepare-AetherPhase5Runtimes.ps1 -Mode RecoverPackageUpdate -PythonExe ... `
      -Transaction p5b-2026-12-07 -ExpectedApprovedDigest <current-approved-sha256> `
      -ExpectedBaselineProposalDigest <preceding-baseline-proposal-sha256>
  # SUBSEQUENT transactions (P5-N05) additionally pass the EXPLICIT paths
  # to the PRECEDING transaction's outputs on EVERY mode invocation:
  #   -BaselineProposalInventory <prev-transaction>/inventory.proposed.json
  #   -BaselineApprovedInventory <prev-transaction>/inventory.approved.json
  # (each bound by its own digest parameter above).  Without these paths the
  # baseline falls back to manifests/inventory.revised.* which is correct
  # ONLY for the first successor after the manifests installation.
#>
[CmdletBinding()]
param(
    [ValidateSet('Prepare', 'VerifyProposal', 'Approve', 'ResumePreparation',
        'StagePackageUpdate', 'ApplyPackageUpdate', 'VerifyPackageUpdate',
        'ApprovePackageUpdate', 'RecoverPackageUpdate')]
    [string]$Mode = 'Prepare',
    [string]$AssetsDir = '',
    [Parameter(Mandatory = $true)][string]$PythonExe,
    [string]$RuntimeRoot = 'D:\AETHER-Phase5-Runtimes',
    [string]$QwenSourcePath = 'D:\A.E.T.H.E.R\models\qwen35-4b-q4_k_m\Qwen3.5-4B-Q4_K_M.gguf',
    [string]$ProposalDigest = '',
    [string]$SttTempDir = '',
    [string]$ElectronArchive = '',
    [string]$ExpectedPythonVersion = '3.12.10',
    [string]$LockFile = '',
    [string]$ExpectedSourceCommit = '',
    [string]$ExpectedStagedDigest = '',
    # Successor transaction binding (P5-B10): repeatable bounded updates
    # from the CURRENT approved revised inventory without touching any
    # prior update's artifacts.
    [string]$Transaction = '',
    [string]$ExpectedApprovedDigest = '',
    # Successor transactions only: the digest of the PRECEDING baseline
    # proposal (sha256 of the baseline proposal inventory).  This is a
    # DIFFERENT immutable artifact from -ProposalDigest (the NEW successor
    # proposal being reviewed and approved) and the two are never conflated.
    [string]$ExpectedBaselineProposalDigest = '',
    # Subsequent successor transactions (P5-N05): EXPLICIT paths to the
    # PRECEDING baseline pair - the immediately preceding transaction's own
    # outputs (inventory.proposed.json / inventory.approved.json).  The
    # manifests/inventory.revised.* files represent the PRECEDING
    # installation and no longer authorize the current package bytes once a
    # transaction namespace exists.  Each path carries its OWN exact digest
    # binding above; the two are never conflated and never copied over.
    [string]$BaselineProposalInventory = '',
    [string]$BaselineApprovedInventory = ''
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

# --- independently established identities (never hash-and-trust) -------------
$QWEN_SHA256 = '217002fa8008ef4fc6d548353a3aebef055a96e6ff8e0e2c0953ef8254a89c14'
$QWEN_SIZE = 3032091584
$ELECTRON_SHA256 = '2938040ee81382bb8a99954425a316fee17f23d55f5be0ef413275f7e793c8af'
# Original approved baseline identities (the PREPARE-AND-APPROVE run's
# artifacts).  The package-update chain verifies against these and never
# rewrites them.
$ORIGINAL_PROPOSAL_SHA256 = '68d23f0f721ade87b76986196dc6490349963d6f668b5f6898dc5e17235da0d2'
$ORIGINAL_ENV_SHA256 = '6b55872521c94f92f85596d700ef7197fcc6626211f4319332fb6d070b321097'

function Refuse([string]$Message) {
    [Console]::Error.WriteLine("REFUSED: ${Message}")
    exit 2
}

function Invoke-Core([string[]]$CoreArgs, [string]$Label, [string]$Interpreter = '') {
    $exe = $Script:PythonExeExe
    if ($Interpreter) { $exe = $Interpreter }
    & $exe $Script:CorePath @CoreArgs
    if ($LASTEXITCODE -ne 0) { Refuse "${Label} failed (trust core exit ${LASTEXITCODE})" }
}

function Write-AssetsFile([string]$Dir, [string]$Name, [array]$Assets) {
    # JSON asset plans NEVER travel in argv (Windows PowerShell 5.1 native
    # argument transport strips embedded double quotes).  Each plan is a
    # JSON ARRAY - one element for single-asset groups - written BOM-free
    # UTF-8 with explicit -InputObject semantics.
    $json = ConvertTo-Json -InputObject $Assets -Compress -Depth 4
    $path = Join-Path $Dir $Name
    [System.IO.File]::WriteAllText($path, $json, (New-Object System.Text.UTF8Encoding($false)))
    return $path
}

$Script:CorePath = Join-Path $PSScriptRoot 'phase5_provision.py'
if (-not (Test-Path -LiteralPath $Script:CorePath -PathType Leaf)) {
    Refuse 'trust core scripts\phase5_provision.py is missing'
}

# --- interpreter identity (never ambient py launcher selection) -------------
if (-not (Test-Path -LiteralPath $PythonExe -PathType Leaf)) {
    Refuse "Python interpreter not found: ${PythonExe}"
}
$Script:PythonExeExe = (Resolve-Path -LiteralPath $PythonExe).Path
$reported = & $Script:PythonExeExe --version 2>&1
if ("$reported" -ne "Python ${ExpectedPythonVersion}") {
    Refuse "interpreter identity mismatch: expected Python ${ExpectedPythonVersion}, found '${reported}'"
}
Write-Host "interpreter verified: Python ${ExpectedPythonVersion}"

# --- reviewed asset identities ---------------------------------------------
$Assets = @(
    @{ Label = 'llama.cpp b13071 CUDA 12.4 runtime'; File = 'llama-b13071-bin-win-cuda-12.4-x64.zip'
       Size = 376896868; Sha256 = 'efff30e2301cd11c7f8146f1b976dadfea65c47ad3eea880d7158d3c13b86711'; Kind = 'zip'; Dest = 'llama.cpp' },
    @{ Label = 'llama.cpp CUDA 12.4 runtime dependencies'; File = 'cudart-llama-bin-win-cuda-12.4-x64.zip'
       Size = 391443627; Sha256 = '8c79a9b226de4b3cacfd1f83d24f962d0773be79f1e7b75c6af4ded7e32ae1d6'; Kind = 'zip'; Dest = 'llama.cpp' },
    @{ Label = 'whisper.cpp b5907 BLAS CPU runtime'; File = 'whisper-blas-bin-x64.zip'
       Size = 21955392; Sha256 = '98a4691eb23a3a2afe91b0773bea5b2b4bcd5e7432a49e588724e84268711f11'; Kind = 'zip'; Dest = 'whisper.cpp' },
    @{ Label = 'whisper recognition model (reviewed)'; File = 'ggml-small.en.bin'
       Size = 0; Sha256 = 'c6138d6d58ecc8322097e0f987c32f1be8bb0a18532a3f88f734d1bbf9c41e5d'; Kind = 'file'; Dest = 'whisper-models' },
    @{ Label = 'Kokoro synthesis model (reviewed)'; File = 'kokoro-v1.0.onnx'
       Size = 325505369; Sha256 = 'beb0d1848dee9a49da392cc3df26958d46cfa35d321edf434f52949153f0df3a'; Kind = 'file'; Dest = 'kokoro' },
    @{ Label = 'Kokoro voice package (reviewed)'; File = 'voices-v1.0.bin'
       Size = 28214398; Sha256 = 'bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d'; Kind = 'file'; Dest = 'kokoro' }
)

$manifestDir = Join-Path $RuntimeRoot 'manifests'
$inventoryPath = Join-Path $manifestDir 'inventory.proposed.json'
$approvedInventory = Join-Path $manifestDir 'inventory.json'
$repoRoot = Split-Path -Parent $PSScriptRoot
$venvPython = Join-Path (Join-Path (Join-Path $RuntimeRoot 'py312') 'Scripts') 'python.exe'

if ($Mode -eq 'VerifyProposal') {
    Write-Host "== VerifyProposal (zero writes)"
    Invoke-Core @('verify-proposal', '--inventory', $inventoryPath, '--root', $RuntimeRoot) 'proposal verification'
    $digest = (Get-FileHash -LiteralPath $inventoryPath -Algorithm SHA256).Hash.ToLowerInvariant()
    Write-Host "proposal digest (independent): ${digest}"
    exit 0
}

if ($Mode -eq 'Approve') {
    Write-Host "== Approve (consume + re-verify only; no extraction, no installs, no regeneration)"
    if ($ProposalDigest -notmatch '^[0-9a-f]{64}$') {
        Refuse 'approval requires the exact reviewed proposal digest (-ProposalDigest)'
    }
    Invoke-Core @('approve', '--inventory', $inventoryPath, '--root', $RuntimeRoot,
        '--proposal-digest', $ProposalDigest, '--out', $approvedInventory) 'digest-bound approval'
    # Adopt the approved pins from the re-verified inventory's manifest digests.
    $approved = Get-Content -LiteralPath $approvedInventory -Raw | ConvertFrom-Json
    $envLines = Get-Content -LiteralPath (Join-Path $manifestDir 'env.proposed.ps1')
    $pins = [ordered]@{
        'whisper-runtime.json' = 'AETHER_VOICE_STT_RUNTIME_MANIFEST_SHA256'
        'whisper-model.json' = 'AETHER_VOICE_STT_MODEL_MANIFEST_SHA256'
        'kokoro-runtime.json' = 'AETHER_VOICE_KOKORO_RUNTIME_MANIFEST_SHA256'
        'kokoro-model.json' = 'AETHER_VOICE_KOKORO_MODEL_MANIFEST_SHA256'
        'kokoro-voice.json' = 'AETHER_VOICE_KOKORO_VOICE_MANIFEST_SHA256'
        'model.manifest.json' = 'AETHER_CODING_MODEL_MANIFEST_SHA256'
    }
    $pinLines = @()
    foreach ($entry in $pins.GetEnumerator()) {
        $digestValue = $approved.manifests.($entry.Key)
        if (-not $digestValue) { Refuse "approved inventory does not bind $($entry.Key)" }
        $pinLines += "`$env:$($entry.Value) = '$digestValue'"
    }
    ($envLines + $pinLines) | Set-Content -LiteralPath (Join-Path $manifestDir 'env.ps1') -Encoding ascii
    Write-Host "approved: $approvedInventory and env.ps1 (proposal digest $ProposalDigest)"
    exit 0
}

# ============================ Controlled backend package update ============
# The update operation chain is separated by authorization boundary:
#   StagePackageUpdate   READ-ONLY staging (writes only the package-update\
#                        staging workspace: offline wheel + staged record).
#   ApplyPackageUpdate   THE owner-authorized mutation (bounded backup,
#                        controlled install, complete reconciliation, revised
#                        inventory proposal).  Run only after reviewing the
#                        StagePackageUpdate evidence.
#   VerifyPackageUpdate  independent re-verification (zero installation
#                        writes) including the corrected-module proof under
#                        the isolated interpreter flags.
#   ApprovePackageUpdate digest-bound revised approval (explicit owner
#                        authorization before any runtime activation).
#   RecoverPackageUpdate owner-authorized restoration of the bounded backup.
function Assert-NoOwnedProcesses {
    foreach ($name in @('electron', 'llama-server', 'whisper-cli')) {
        if (Get-Process -Name $name -ErrorAction SilentlyContinue) {
            Refuse "owned application process running: ${name} (close the application first)"
        }
    }
    $pythons = @()
    try {
        $pythons = @(Get-CimInstance Win32_Process -Filter "Name like 'python%'" -ErrorAction SilentlyContinue |
            Where-Object { $null -ne $_ })
    } catch {
        $pythons = @()
    }
    foreach ($proc in $pythons) {
        if ($proc.CommandLine -and $proc.CommandLine -match 'aether\.channel\.service') {
            Refuse "owned backend process running (PID $($proc.ProcessId)); stop the application first"
        }
    }
}

if ($Mode -in @('StagePackageUpdate', 'ApplyPackageUpdate', 'VerifyPackageUpdate', 'ApprovePackageUpdate', 'RecoverPackageUpdate')) {
    if (-not (Test-Path -LiteralPath $venvPython -PathType Leaf)) {
        Refuse "runtime venv interpreter not found: ${venvPython} (run Prepare first)"
    }
    $sitePackages = Join-Path (Join-Path (Join-Path $RuntimeRoot 'py312') 'Lib') 'site-packages'
    if (-not (Test-Path -LiteralPath $sitePackages -PathType Container)) {
        Refuse "site-packages not found: ${sitePackages}"
    }
    $envProposed = Join-Path $manifestDir 'env.proposed.ps1'
    $revisedProposal = Join-Path $manifestDir 'inventory.revised.proposed.json'
    $revisedApproved = Join-Path $manifestDir 'inventory.revised.json'
    $updateWorkspace = Join-Path $RuntimeRoot 'package-update'
    $updateArgs = @(
        '--root', $RuntimeRoot, '--site-packages', $sitePackages,
        '--proposed-inventory', $inventoryPath, '--approved-inventory', $approvedInventory,
        '--env-proposed', $envProposed,
        '--expected-proposal-digest', $ORIGINAL_PROPOSAL_SHA256,
        '--expected-env-digest', $ORIGINAL_ENV_SHA256
    )
    if ($Transaction -ne '') {
        # Successor transaction (P5-B10): the baseline is the CURRENT
        # approved revised inventory (bound by its exact SHA-256) and every
        # new artifact lives in the transaction's own immutable namespace.
        if ($Transaction -notmatch '^[a-z0-9][a-z0-9-]{1,62}$') {
            Refuse 'transaction id must be a bounded lowercase identity ([a-z0-9][a-z0-9-]{1,62})'
        }
        if ($ExpectedApprovedDigest -notmatch '^[0-9a-f]{64}$') {
            Refuse 'a successor transaction requires -ExpectedApprovedDigest (the exact current approved inventory SHA-256)'
        }
        if ($ExpectedBaselineProposalDigest -notmatch '^[0-9a-f]{64}$') {
            Refuse 'a successor transaction requires -ExpectedBaselineProposalDigest (the exact PRECEDING baseline proposal SHA-256: sha256 of the baseline proposal inventory)'
        }
        if (($BaselineProposalInventory -eq '') -xor ($BaselineApprovedInventory -eq '')) {
            Refuse 'specify BOTH -BaselineProposalInventory and -BaselineApprovedInventory (the preceding baseline pair), or neither (the manifests/inventory.revised.* fallback for the first successor)'
        }
        # P5-N05: the complete baseline is verified against EXPLICIT paths
        # before any mutation.  The fallback pair covers only the first
        # successor (whose baseline is the manifests installation); every
        # subsequent transaction binds the PREVIOUS transaction's outputs.
        $baselineProposal = Join-Path $manifestDir 'inventory.revised.proposed.json'
        $baselineApproved = Join-Path $manifestDir 'inventory.revised.json'
        if ($BaselineProposalInventory -ne '') {
            foreach ($candidate in @($BaselineProposalInventory, $BaselineApprovedInventory)) {
                if (-not (Test-Path -LiteralPath $candidate -PathType Leaf)) {
                    Refuse "preceding baseline inventory not found: ${candidate}"
                }
            }
            $baselineProposal = (Resolve-Path -LiteralPath $BaselineProposalInventory).Path
            $baselineApproved = (Resolve-Path -LiteralPath $BaselineApprovedInventory).Path
        }
        $updateWorkspace = Join-Path (Join-Path $RuntimeRoot 'package-update') (Join-Path 'transactions' $Transaction)
        $revisedProposal = Join-Path $updateWorkspace 'inventory.proposed.json'
        $revisedApproved = Join-Path $updateWorkspace 'inventory.approved.json'
        $updateArgs = @(
            '--root', $RuntimeRoot, '--site-packages', $sitePackages,
            '--proposed-inventory', $baselineProposal,
            '--approved-inventory', $baselineApproved,
            '--env-proposed', $envProposed,
            '--expected-proposal-digest', $ExpectedBaselineProposalDigest.ToLowerInvariant(),
            '--expected-env-digest', $ORIGINAL_ENV_SHA256,
            '--transaction', $Transaction,
            '--expected-approved-digest', $ExpectedApprovedDigest.ToLowerInvariant()
        )
    }
}

if ($Mode -eq 'StagePackageUpdate') {
    Write-Host "== StagePackageUpdate (offline wheel build + identity staging; zero installation writes)"
    Assert-NoOwnedProcesses
    if ($ExpectedSourceCommit -notmatch '^[0-9a-fA-F]{40}$') {
        Refuse 'staging requires the exact reviewed source commit identity (-ExpectedSourceCommit)'
    }
    Write-Host '-- preflight (zero writes): baseline integrity + reviewed source identity BEFORE the wheel build'
    Invoke-Core (@('preflight-package-update') + $updateArgs + @(
        '--checkout', $repoRoot, '--source', (Join-Path $repoRoot 'backend'),
        '--expected-source-commit', $ExpectedSourceCommit.ToLowerInvariant()
    )) 'package update preflight (baseline + reviewed source identity)' $venvPython
    $stageWheelDir = Join-Path $updateWorkspace 'wheel'
    if (Test-Path -LiteralPath $stageWheelDir) {
        $existing = @(Get-ChildItem -LiteralPath $stageWheelDir -Filter '*.whl' -ErrorAction SilentlyContinue)
        if ($existing.Count -gt 0) {
            Refuse 'staging wheel workspace is not fresh (package-update\wheel holds a wheel already)'
        }
    } else {
        New-Item -ItemType Directory -Path $stageWheelDir -Force | Out-Null
    }
    Write-Host '-- offline wheel build (pinned build dependencies; no network, no resolution, no isolation downloads)'
    $savedDwb = $env:PYTHONDONTWRITEBYTECODE
    $env:PYTHONDONTWRITEBYTECODE = '1'
    & $venvPython -m pip wheel --no-deps --no-build-isolation --no-index --no-cache-dir --wheel-dir $stageWheelDir (Join-Path $repoRoot 'backend')
    $buildExit = $LASTEXITCODE
    if ($null -eq $savedDwb) { Remove-Item Env:\PYTHONDONTWRITEBYTECODE -ErrorAction SilentlyContinue } else { $env:PYTHONDONTWRITEBYTECODE = $savedDwb }
    if ($buildExit -ne 0) { Refuse 'offline wheel build failed (trust core exit not applicable)' }
    $wheels = @(Get-ChildItem -LiteralPath $stageWheelDir -Filter '*.whl')
    if ($wheels.Count -ne 1) { Refuse 'expected exactly one staged wheel in package-update\wheel' }
    Invoke-Core (@('stage-package-update') + $updateArgs + @(
        '--checkout', $repoRoot, '--source', (Join-Path $repoRoot 'backend'),
        '--wheel', $wheels[0].FullName, '--expected-source-commit', $ExpectedSourceCommit.ToLowerInvariant()
    )) 'package update staging (reviewed source + original approval binding)' $venvPython
    $stagedRecord = Join-Path $updateWorkspace 'staged-record.json'
    $stagedDigest = (Get-FileHash -LiteralPath $stagedRecord -Algorithm SHA256).Hash.ToLowerInvariant()
    Write-Host "staged record digest (bind into ApplyPackageUpdate -ExpectedStagedDigest): ${stagedDigest}"
    exit 0
}

if ($Mode -eq 'ApplyPackageUpdate') {
    Write-Host "== ApplyPackageUpdate (THE owner-authorized package mutation)"
    if ($ExpectedStagedDigest -notmatch '^[0-9a-f]{64}$') {
        Refuse 'apply requires the exact staged record digest (-ExpectedStagedDigest from StagePackageUpdate)'
    }
    Assert-NoOwnedProcesses
    $wheelDir = Join-Path $updateWorkspace 'wheel'
    $wheels = @(Get-ChildItem -LiteralPath $wheelDir -Filter '*.whl' -ErrorAction SilentlyContinue)
    if ($wheels.Count -ne 1) { Refuse 'expected exactly one staged wheel in package-update\wheel' }
    Invoke-Core (@('apply-package-update') + $updateArgs + @(
        '--wheel', $wheels[0].FullName, '--expected-staged-digest', $ExpectedStagedDigest.ToLowerInvariant(),
        '--out-revised', $revisedProposal
    )) 'bounded backup + controlled install + complete reconciliation' $venvPython
    $revisedDigest = (Get-FileHash -LiteralPath $revisedProposal -Algorithm SHA256).Hash.ToLowerInvariant()
    Write-Host "revised proposal digest (verify independently, then ApprovePackageUpdate -ProposalDigest): ${revisedDigest}"
    exit 0
}

if ($Mode -eq 'VerifyPackageUpdate') {
    Write-Host "== VerifyPackageUpdate (independent re-verification; zero installation writes)"
    if ($ExpectedStagedDigest -notmatch '^[0-9a-f]{64}$') {
        Refuse 'verification requires the exact staged record digest (-ExpectedStagedDigest)'
    }
    $wheelDir = Join-Path $updateWorkspace 'wheel'
    $wheels = @(Get-ChildItem -LiteralPath $wheelDir -Filter '*.whl' -ErrorAction SilentlyContinue)
    if ($wheels.Count -ne 1) { Refuse 'expected exactly one staged wheel in package-update\wheel' }
    Invoke-Core (@('verify-package-update') + $updateArgs + @(
        '--wheel', $wheels[0].FullName, '--expected-staged-digest', $ExpectedStagedDigest.ToLowerInvariant(),
        '--revised-inventory', $revisedProposal
    )) 'independent package update verification' $venvPython
    Write-Host '-- corrected-module proof under -P -I -B -u (step 7; bound to the REVISED approval)'
    $proofArgs = @('-P', '-I', '-B', '-u', $Script:CorePath, 'import-proof',
        '--module', 'aether.channel.voice_bridge', '--module', 'aether.channel.service',
        '--expect-attr', 'aether.channel.voice_bridge:VoiceBridge._follow_up_wire_value',
        '--approval', $revisedProposal)
    & $venvPython @proofArgs
    if ($LASTEXITCODE -ne 0) { Refuse "corrected-module import proof failed (trust core exit ${LASTEXITCODE})" }
    Write-Host 'the proof is bound to the REVISED approval; the ORIGINAL inventory.json does not authorize the new package bytes'
    $revisedDigest = (Get-FileHash -LiteralPath $revisedProposal -Algorithm SHA256).Hash.ToLowerInvariant()
    Write-Host "revised proposal digest (independent): ${revisedDigest}"
    exit 0
}

if ($Mode -eq 'ApprovePackageUpdate') {
    Write-Host "== ApprovePackageUpdate (digest-bound revised approval; no runtime activation)"
    if ($ProposalDigest -notmatch '^[0-9a-f]{64}$') {
        Refuse 'revised approval requires the exact reviewed revised proposal digest (-ProposalDigest)'
    }
    if ($ExpectedStagedDigest -notmatch '^[0-9a-f]{64}$') {
        Refuse 'revised approval requires the exact staged record digest (-ExpectedStagedDigest)'
    }
    $wheelDir = Join-Path $updateWorkspace 'wheel'
    $wheels = @(Get-ChildItem -LiteralPath $wheelDir -Filter '*.whl' -ErrorAction SilentlyContinue)
    if ($wheels.Count -ne 1) { Refuse 'expected exactly one staged wheel in package-update\wheel' }
    Write-Host '-- corrected-module proof under -P -I -B -u (must COMPLETE before the revised approval record is written)'
    $proofRecord = Join-Path $updateWorkspace ('import-proof-record-' + (Get-Date -Format 'yyyyMMddHHmmssfff') + '.json')
    $proofArgs = @('-P', '-I', '-B', '-u', $Script:CorePath, 'import-proof',
        '--module', 'aether.channel.voice_bridge', '--module', 'aether.channel.service',
        '--expect-attr', 'aether.channel.voice_bridge:VoiceBridge._follow_up_wire_value',
        '--approval', $revisedProposal, '--record', $proofRecord)
    & $venvPython @proofArgs
    if ($LASTEXITCODE -ne 0) { Refuse "corrected-module import proof failed (trust core exit ${LASTEXITCODE})" }
    Invoke-Core (@('approve-package-update') + $updateArgs + @(
        '--wheel', $wheels[0].FullName, '--expected-staged-digest', $ExpectedStagedDigest.ToLowerInvariant(),
        '--revised-inventory', $revisedProposal, '--proposal-digest', $ProposalDigest.ToLowerInvariant(),
        '--out', $revisedApproved, '--proof-record', $proofRecord
    )) 'digest-bound revised approval (proof record consumed)' $venvPython
    Write-Host "approved (revised): ${revisedApproved} (proposal digest $ProposalDigest)"
    $revisedApprovedDigest = (Get-FileHash -LiteralPath $revisedApproved -Algorithm SHA256).Hash.ToLowerInvariant()
    Write-Host "revised approved inventory digest (verify before any activation): ${revisedApprovedDigest}"
    Write-Host 'the ORIGINAL inventory.json is unchanged and does NOT approve the new package bytes'
    exit 0
}

if ($Mode -eq 'RecoverPackageUpdate') {
    Write-Host "== RecoverPackageUpdate (owner-authorized restoration of the bounded backup)"
    Assert-NoOwnedProcesses
    Invoke-Core (@('recover-package-update') + $updateArgs) 'bounded package recovery' $venvPython
    Write-Host 'recovery complete: the package area matches the original approved bytes again (exact restoration, verified against the original approved entries)'
    $recoveryRecords = @(Get-ChildItem -LiteralPath $updateWorkspace -Filter 'recovery-record-*.json' -ErrorAction SilentlyContinue)
    Write-Host ("per-run recovery records preserved: {0} (previous recovery evidence is never overwritten)" -f $recoveryRecords.Count)
    exit 0
}

# ============================ Prepare / ResumePreparation ===================
# ResumePreparation is evidence-backed continuation for a runtime root whose
# asset placement already SUCCEEDED (e.g. preparation stopped at a later
# step): it independently re-verifies the original archives and model files
# and compares the COMPLETE already-extracted llama.cpp/Whisper file sets,
# sizes and hashes against the verified ZIP entries (refusing missing,
# unexpected, drifted and reparse-point content), then continues with the
# downstream steps.  Ordinary Prepare keeps its full freshness requirements.
Write-Host "== ${Mode}"
if (-not $AssetsDir) {
    Refuse 'AssetsDir is required for Prepare/ResumePreparation'
}
if (-not (Test-Path -LiteralPath $AssetsDir -PathType Container)) {
    Refuse "assets directory not found: ${AssetsDir}"
}
if (Test-Path -LiteralPath $inventoryPath) {
    Refuse "proposal already exists (immutable): ${inventoryPath} - use VerifyProposal/Approve"
}
if (Test-Path -LiteralPath $approvedInventory) {
    Refuse "approved inventory already exists: ${approvedInventory} - no preparation or resume after approval"
}

# 1. Verify every source byte against the independently established identities.
Write-Host '-- asset identity verification'
foreach ($asset in $Assets) {
    $source = Join-Path $AssetsDir $asset.File
    $sizeArg = @()
    if ($asset.Size -gt 0) { $sizeArg = @('--size', "$($asset.Size)") }
    Invoke-Core (@('verify-source', '--file', $source, '--sha256', $asset.Sha256) + $sizeArg) $asset.Label
}
# Qwen: reuse the owner's existing VERIFIED copy (read-only), checked against
# the independently established identity - never hash-and-trust - and copied
# into the reviewed runtime root where the destination is re-verified again.
if (-not (Test-Path -LiteralPath $QwenSourcePath -PathType Leaf)) {
    Refuse "Qwen source model not found: ${QwenSourcePath}"
}
Invoke-Core @('verify-source', '--file', $QwenSourcePath, '--sha256', $QWEN_SHA256, '--size', "$QWEN_SIZE") 'Qwen weights (source, independently established identity)'

# 2. Placement (Prepare) / evidence-backed placement verification (Resume).
#    Asset plans travel as BOM-free UTF-8 JSON ARRAY files - never through
#    native argv, which strips embedded double quotes under Windows
#    PowerShell 5.1.  The trust core refuses pre-populated destinations,
#    reparse points and escaping members; every copied file is re-verified
#    at its final destination.
$provDir = Join-Path $RuntimeRoot 'provisioning'
New-Item -ItemType Directory -Path $provDir -Force | Out-Null
# 2a. BOTH llama.cpp archives share ONE destination in ONE transaction.
$llamaFile = Write-AssetsFile $provDir 'assets-llama.json' @(
    [ordered]@{ source = (Join-Path $AssetsDir 'llama-b13071-bin-win-cuda-12.4-x64.zip'); sha256 = 'efff30e2301cd11c7f8146f1b976dadfea65c47ad3eea880d7158d3c13b86711' },
    [ordered]@{ source = (Join-Path $AssetsDir 'cudart-llama-bin-win-cuda-12.4-x64.zip'); sha256 = '8c79a9b226de4b3cacfd1f83d24f962d0773be79f1e7b75c6af4ded7e32ae1d6' }
)
# 2b. whisper.cpp runtime archive (single-asset JSON array, same transport).
$whisperFile = Write-AssetsFile $provDir 'assets-whisper.json' @(
    [ordered]@{ source = (Join-Path $AssetsDir 'whisper-blas-bin-x64.zip'); sha256 = '98a4691eb23a3a2afe91b0773bea5b2b4bcd5e7432a49e588724e84268711f11' }
)
# 2c. Recognition model (single-asset JSON array).
$ggmlFile = Write-AssetsFile $provDir 'assets-ggml.json' @(
    [ordered]@{ source = (Join-Path $AssetsDir 'ggml-small.en.bin'); sha256 = 'c6138d6d58ecc8322097e0f987c32f1be8bb0a18532a3f88f734d1bbf9c41e5d' }
)
# 2d. Kokoro model + voices (one bounded transaction into shared directory).
$kokoroFile = Write-AssetsFile $provDir 'assets-kokoro.json' @(
    [ordered]@{ source = (Join-Path $AssetsDir 'kokoro-v1.0.onnx'); sha256 = 'beb0d1848dee9a49da392cc3df26958d46cfa35d321edf434f52949153f0df3a'; size = 325505369 },
    [ordered]@{ source = (Join-Path $AssetsDir 'voices-v1.0.bin'); sha256 = 'bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d'; size = 28214398 }
)
$qwenDir = Join-Path (Join-Path $RuntimeRoot 'models') 'qwen35-4b-q4_k_m'
$qwenDest = Join-Path $qwenDir 'Qwen3.5-4B-Q4_K_M.gguf'
if ($Mode -eq 'Prepare') {
    Write-Host '-- placement into fresh bounded destinations'
    Invoke-Core @('place-assets', '--assets-file', $llamaFile, '--dest', (Join-Path $RuntimeRoot 'llama.cpp'), '--kind', 'zip') 'llama.cpp runtime archives (one bounded transaction)'
    Invoke-Core @('place-assets', '--assets-file', $whisperFile, '--dest', (Join-Path $RuntimeRoot 'whisper.cpp'), '--kind', 'zip') 'whisper.cpp runtime archive'
    Invoke-Core @('place-assets', '--assets-file', $ggmlFile, '--dest', (Join-Path $RuntimeRoot 'whisper-models'), '--kind', 'file') 'whisper recognition model'
    Invoke-Core @('place-assets', '--assets-file', $kokoroFile, '--dest', (Join-Path $RuntimeRoot 'kokoro'), '--kind', 'file') 'Kokoro model + voice package (one bounded transaction into shared directory)'
    # 2e. Qwen: reuse the owner's existing VERIFIED copy (read-only source).
    Invoke-Core @('place-asset', '--source', $QwenSourcePath, '--sha256', $QWEN_SHA256, '--size', "$QWEN_SIZE",
        '--dest', $qwenDir, '--kind', 'file') 'Qwen weights placement (read-only source copy)'
} else {
    # Evidence-backed continuation: nothing is extracted, copied or moved;
    # the COMPLETE already-extracted llama.cpp and Whisper file sets are
    # compared (paths, sizes, SHA-256) against the verified ZIP entries.
    Write-Host '-- resume: verify already-extracted layouts against the verified archives'
    Invoke-Core @('verify-extraction', '--assets-file', $llamaFile, '--dest', (Join-Path $RuntimeRoot 'llama.cpp')) 'llama.cpp extraction verification (complete file set vs ZIP entries)'
    Invoke-Core @('verify-extraction', '--assets-file', $whisperFile, '--dest', (Join-Path $RuntimeRoot 'whisper.cpp')) 'whisper.cpp extraction verification (complete file set vs ZIP entries)'
}
# Shared: independent destination identity re-verification (all modes).
Invoke-Core @('verify-source', '--file', (Join-Path (Join-Path $RuntimeRoot 'whisper-models') 'ggml-small.en.bin'), '--sha256', 'c6138d6d58ecc8322097e0f987c32f1be8bb0a18532a3f88f734d1bbf9c41e5d') 'whisper recognition model (destination identity)'
Invoke-Core @('verify-source', '--file', (Join-Path (Join-Path $RuntimeRoot 'kokoro') 'kokoro-v1.0.onnx'), '--sha256', 'beb0d1848dee9a49da392cc3df26958d46cfa35d321edf434f52949153f0df3a', '--size', '325505369') 'Kokoro model (destination identity)'
Invoke-Core @('verify-source', '--file', (Join-Path (Join-Path $RuntimeRoot 'kokoro') 'voices-v1.0.bin'), '--sha256', 'bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d', '--size', '28214398') 'Kokoro voices (destination identity)'
Invoke-Core @('verify-source', '--file', $qwenDest, '--sha256', $QWEN_SHA256, '--size', "$QWEN_SIZE") 'Qwen weights (destination re-verification)'

# 3. Final executable + DLL inventory locations (exact names beside the exe).
#    The reviewed official whisper-blas-bin-x64.zip keeps its official nested
#    layout: whisper-cli.exe and its sibling runtime DLLs live under Release/.
Write-Host '-- executable/DLL location verification'
$llamaServer = Join-Path (Join-Path $RuntimeRoot 'llama.cpp') 'llama-server.exe'
$whisperRelease = Join-Path (Join-Path $RuntimeRoot 'whisper.cpp') 'Release'
$whisperCli = Join-Path $whisperRelease 'whisper-cli.exe'
foreach ($exe in @($llamaServer, $whisperCli)) {
    if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) { Refuse "required executable missing: ${exe}" }
}
if (-not (Test-Path -LiteralPath (Join-Path (Split-Path $llamaServer) 'cudart64_12.dll') -PathType Leaf)) {
    Refuse 'required CUDA runtime DLL missing beside llama-server.exe (cudart64_12.dll)'
}
foreach ($dll in @('whisper.dll', 'ggml.dll', 'ggml-base.dll', 'libopenblas.dll', 'SDL2.dll')) {
    if (-not (Test-Path -LiteralPath (Join-Path $whisperRelease $dll) -PathType Leaf)) {
        Refuse "required runtime DLL missing beside whisper-cli.exe (Release\${dll})"
    }
}

# 4. Complete pinned runtime environment (uv.lock closure + voice closure +
#    controlled build dependencies + aether itself; never an open resolver).
Write-Host '-- pinned Python 3.12 runtime environment'
if (-not $LockFile) { $LockFile = Join-Path $PSScriptRoot 'phase5-win-py312.lock' }
if (-not (Test-Path -LiteralPath $LockFile -PathType Leaf)) { Refuse "dependency lock missing: ${LockFile}" }
if (-not (Test-Path -LiteralPath $venvPython)) {
    & $Script:PythonExeExe -m venv (Join-Path $RuntimeRoot 'py312')
    if ($LASTEXITCODE -ne 0) { Refuse 'runtime venv creation failed' }
}
$wheelhouse = Join-Path $RuntimeRoot 'wheelhouse'
& $venvPython -m pip download --no-deps --only-binary :all: -d $wheelhouse -r $LockFile
if ($LASTEXITCODE -ne 0) { Refuse 'hash-checked wheel download failed' }
& $venvPython -m pip install --no-index --find-links $wheelhouse --require-hashes -r $LockFile
if ($LASTEXITCODE -ne 0) { Refuse 'hash-checked dependency installation failed' }
& $venvPython -m pip install --no-deps --no-build-isolation (Join-Path $repoRoot 'backend')
if ($LASTEXITCODE -ne 0) { Refuse 'aether installation failed (controlled build dependencies only)' }

# 5. Import proof under the ACTUAL Electron interpreter flags - via the
#    reviewed trust-core subcommand.  No inline code strings: Windows
#    PowerShell 5.1 native argument transport strips embedded double quotes,
#    so python -c payloads can never reach the interpreter intact.  The
#    subcommand itself refuses to run unless -P -I -B -u are active.
Write-Host '-- import proof under -P -I -B -u'
$proofArgs = @('-P', '-I', '-B', '-u', $Script:CorePath, 'import-proof')
foreach ($moduleName in @('aether.channel.service', 'aether.voice.production', 'aether.core.contracts.model', 'kokoro_onnx', 'sounddevice', 'onnxruntime', 'numpy', 'win32security')) {
    $proofArgs += @('--module', $moduleName)
}
& $venvPython @proofArgs
if ($LASTEXITCODE -ne 0) {
    Refuse "interpreter import proof failed (trust core exit ${LASTEXITCODE})"
}

# 6. Fresh dedicated private STT directory with exact SID ACLs.
Write-Host '-- fresh private STT directory (exact SIDs)'
if (-not $SttTempDir) {
    $SttTempDir = Join-Path (Join-Path $env:LOCALAPPDATA 'AETHER') ('stt-temp-' + [guid]::NewGuid().ToString('N'))
}
if (Test-Path -LiteralPath $SttTempDir) { Refuse "STT temp dir must be fresh: ${SttTempDir}" }
New-Item -ItemType Directory -Path $SttTempDir | Out-Null
$userSid = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
foreach ($sid in @($userSid, 'S-1-5-18', 'S-1-5-32-544')) {
    & icacls $SttTempDir /inheritance:r /grant:r "*${sid}:(OI)(CI)F" | Out-Null
    if ($LASTEXITCODE -ne 0) { Refuse "icacls SID grant failed for ${sid}" }
}
$acl = Get-Acl -LiteralPath $SttTempDir
if (-not $acl.AreAccessRulesProtected) { Refuse 'STT temp dir must disable inheritance' }
# SID translation via the security objects themselves (GetOwner /
# GetAccessRules with SecurityIdentifier) - never account-name text.
$ownerSid = $acl.GetOwner([System.Security.Principal.SecurityIdentifier]).Value
if ($ownerSid -notin @($userSid, 'S-1-5-18', 'S-1-5-32-544')) {
    Refuse "STT temp dir owner is not the current user: ${ownerSid}"
}
$accessRules = $acl.GetAccessRules($true, $true, [System.Security.Principal.SecurityIdentifier])
foreach ($rule in $accessRules) {
    $sid = $rule.IdentityReference.Value
    if ($sid -notin @($userSid, 'S-1-5-18', 'S-1-5-32-544')) {
        Refuse "STT temp dir ACL grants access to SID ${sid}"
    }
}
if ((Get-Item -Force -LiteralPath $SttTempDir).Attributes -band [IO.FileAttributes]::ReparsePoint) {
    Refuse 'STT temp dir must not be a reparse point'
}
Write-Host "private STT directory verified (SID ACLs): ${SttTempDir}"

# 7. Manifests: emit from verified/measured identities into their FINAL
#    locations, validate each against the actual backend Pydantic schemas.
Write-Host '-- manifest generation and backend schema validation'
$measured = @{
    llama_exe = (Get-FileHash -LiteralPath $llamaServer -Algorithm SHA256).Hash.ToLowerInvariant()
    whisper_exe = (Get-FileHash -LiteralPath $whisperCli -Algorithm SHA256).Hash.ToLowerInvariant()
    kokoro_init = (Get-FileHash -LiteralPath (Join-Path (Join-Path (Join-Path $RuntimeRoot 'py312') 'Lib\site-packages\kokoro_onnx') '__init__.py') -Algorithm SHA256).Hash.ToLowerInvariant()
    ggml = (Get-FileHash -LiteralPath (Join-Path (Join-Path $RuntimeRoot 'whisper-models') 'ggml-small.en.bin') -Algorithm SHA256).Hash.ToLowerInvariant()
    kokoro_model = (Get-FileHash -LiteralPath (Join-Path (Join-Path $RuntimeRoot 'kokoro') 'kokoro-v1.0.onnx') -Algorithm SHA256).Hash.ToLowerInvariant()
    kokoro_voice = (Get-FileHash -LiteralPath (Join-Path (Join-Path $RuntimeRoot 'kokoro') 'voices-v1.0.bin') -Algorithm SHA256).Hash.ToLowerInvariant()
}
function Voice-Doc([string]$component, [string]$version, [string]$sha, [string]$identity, [string]$spdx, [string]$licComponent, [string]$notes, [string]$compat) {
    return [ordered]@{
        schema_version = '1.0'; component = $component; version = $version; sha256 = $sha
        provenance = 'verified assets of D:\AETHER-Phase5-Runtimes\reviewed-downloads; measured by phase5_provision trust core'
        supported_platform = 'windows-x64'; identity = $identity
        license = [ordered]@{ spdx_id = $spdx; component = $licComponent; redistributable = $false; commercial_use = $true; notes = $notes }
        compatibility = $compat
    }
}
$plan = [ordered]@{
    manifests = @(
        @{ name = 'whisper-runtime.json'; document = (Voice-Doc 'stt.whisper_cpp.runtime' 'b5907' $measured.whisper_exe 'Release/whisper-cli.exe' 'MIT' 'runtime' 'whisper.cpp MIT; owner-reviewed local installation (official nested Release layout preserved).' 'WhisperCppSTT CLI contract -f <wav> -nt -np') },
        @{ name = 'whisper-model.json'; document = (Voice-Doc 'stt.whisper_cpp.model' 'c521a4b02f422512d734391fdf08bb08c0862f68' $measured.ggml 'ggml-small.en.bin' 'MIT' 'weights' 'ggerganov/whisper.cpp revision c521a4b0... reviewed 2026-12.' 'whisper.cpp ggml quantised English model') },
        @{ name = 'kokoro-runtime.json'; document = (Voice-Doc 'tts.kokoro.runtime' '0.6.1' $measured.kokoro_init 'site-packages/kokoro_onnx/__init__.py' 'MIT' 'runtime' 'kokoro-onnx MIT; phonemizer GPL-3.0+ and bundled espeak-ng GPL-3.0 constrain redistribution, not local use.' 'KokoroTTS binds the executing kokoro_onnx package under this installation') },
        @{ name = 'kokoro-model.json'; document = (Voice-Doc 'tts.kokoro.model' 'model-files-v1.1' $measured.kokoro_model 'kokoro-v1.0.onnx' 'Apache-2.0' 'model' 'Kokoro-82M weights via model-files-v1.1; redistribution not assumed.' 'Kokoro(model_path, voices_path) with voices-v1.0.bin') },
        @{ name = 'kokoro-voice.json'; document = (Voice-Doc 'tts.kokoro.voice_package' 'model-files-v1.1' $measured.kokoro_voice 'voices-v1.0.bin' 'Apache-2.0' 'voice_package' 'Voice package from model-files-v1.1; two-file model+voices pair (no separate npz).' 'All voices in voices-v1.0.bin') },
        @{ name = 'model.manifest.json'; document = [ordered]@{
            schema_version = '1.0'; model_id = 'Qwen3.5-4B-Q4_K_M'; publisher = 'ggml-org'
            source_repository = 'ggml-org/Qwen3.5-4B-GGUF'; source_revision = '8d43d974efc48399cb58957ad49c8b26bf5a109c'
            conversion_repository = 'ggml-org/Qwen3.5-4B-GGUF'; conversion_revision = '8d43d974efc48399cb58957ad49c8b26bf5a109c'
            architecture = 'qwen3'; quantisation = 'Q4_K_M'
            files = @([ordered]@{ filename = 'Qwen3.5-4B-Q4_K_M.gguf'; role = 'weights'; size_bytes = $QWEN_SIZE; sha256 = $QWEN_SHA256 })
            license = 'Apache-2.0 (ggml-org/Qwen3.5-4B-GGUF repository license; artifact revision 8d43d974... is not upstream provenance)'
            local_install_path = 'qwen35-4b-q4_k_m'; context_length = 4096; chat_template = 'qwen3'
            runtime = [ordered]@{ project = 'llama.cpp'; version = 'b13071'; build_id = 'b13071'; executable_sha256 = $measured.llama_exe; cuda_required = $true }
            text_generation = $true } }
    )
}
$provDir = Join-Path $RuntimeRoot 'provisioning'
New-Item -ItemType Directory -Path $provDir -Force | Out-Null
$planPath = Join-Path $provDir 'manifest-plan.json'
# BOM-free UTF-8 output (Windows PowerShell 5.1 -Encoding utf8 emits a BOM;
# the core's reader is BOM-tolerant, and the orchestrator writes without).
$planJson = $plan | ConvertTo-Json -Depth 8
[System.IO.File]::WriteAllText($planPath, $planJson, (New-Object System.Text.UTF8Encoding($false)))
Invoke-Core @('emit-manifests', '--plan', $planPath, '--out-dir', $manifestDir) 'manifest emission'
# Schema validation runs under the PROVISIONED RUNTIME interpreter (the one
# with aether + pydantic), never the bare base interpreter.
foreach ($name in @('whisper-runtime.json', 'whisper-model.json', 'kokoro-runtime.json', 'kokoro-model.json', 'kokoro-voice.json')) {
    Invoke-Core @('validate-manifest', '--file', (Join-Path $manifestDir $name), '--kind', 'voice') "manifest validation ${name}" $venvPython
}
Invoke-Core @('validate-manifest', '--file', (Join-Path $manifestDir 'model.manifest.json'), '--kind', 'model') 'model manifest validation' $venvPython

# 8. Output-only proposed activation environment (mic/wake disabled), recorded
#    BEFORE the inventory so the proposal covers it too.
$envLines = @(
    '# PROPOSED output-only activation environment - review, then -Mode Approve.',
    '# Microphone and wake word stay DISABLED for the first launch (item D).',
    "`$env:AETHER_DEV_PYTHON = '$venvPython'",
    "`$env:AETHER_MODEL_ROOT = '$RuntimeRoot\models'",
    "`$env:AETHER_MODEL_MANIFEST = '$manifestDir\model.manifest.json'",
    "`$env:AETHER_LLAMA_SERVER = '$llamaServer'",
    "`$env:AETHER_GPU_LAYERS = '32'",
    "`$env:AETHER_CONTEXT_TOKENS = '4096'",
    "`$env:AETHER_MAX_OUTPUT_TOKENS = '256'",
    "`$env:AETHER_VOICE_RUNTIME_ROOT = '$RuntimeRoot'",
    "`$env:AETHER_VOICE_STT_TMPDIR = '$SttTempDir'",
    "`$env:AETHER_VOICE_MIC = 'disabled'",
    "`$env:AETHER_VOICE_WAKE = 'disabled'",
    "`$env:AETHER_VOICE_VAD = 'energy'",
    "`$env:AETHER_VOICE_STT = 'whisper_cpp'",
    "`$env:AETHER_VOICE_STT_RUNTIME_PATH = '$whisperCli'",
    "`$env:AETHER_VOICE_STT_RUNTIME_MANIFEST = '$manifestDir\whisper-runtime.json'",
    "`$env:AETHER_VOICE_STT_MODEL_PATH = '$RuntimeRoot\whisper-models\ggml-small.en.bin'",
    "`$env:AETHER_VOICE_STT_MODEL_MANIFEST = '$manifestDir\whisper-model.json'",
    "`$env:AETHER_VOICE_TTS = 'kokoro'",
    "`$env:AETHER_VOICE_KOKORO_RUNTIME_PATH = '$RuntimeRoot\py312\Lib\site-packages\kokoro_onnx\__init__.py'",
    "`$env:AETHER_VOICE_KOKORO_RUNTIME_MANIFEST = '$manifestDir\kokoro-runtime.json'",
    "`$env:AETHER_VOICE_KOKORO_MODEL_PATH = '$RuntimeRoot\kokoro\kokoro-v1.0.onnx'",
    "`$env:AETHER_VOICE_KOKORO_MODEL_MANIFEST = '$manifestDir\kokoro-model.json'",
    "`$env:AETHER_VOICE_KOKORO_VOICE_PATH = '$RuntimeRoot\kokoro\voices-v1.0.bin'",
    "`$env:AETHER_VOICE_KOKORO_VOICE_MANIFEST = '$manifestDir\kokoro-voice.json'",
    "`$env:AETHER_VOICE_OUTPUT = 'sounddevice'",
    "# Separate development application storage - the owner's existing app database is never touched:",
    "`$env:AETHER_FIXTURE_DB = '$RuntimeRoot\dev-storage\tasks.sqlite3'"
)
$envLines | Set-Content -LiteralPath (Join-Path $manifestDir 'env.proposed.ps1') -Encoding ascii
New-Item -ItemType Directory -Path (Join-Path $RuntimeRoot 'dev-storage') -Force | Out-Null

# 9. Electron: verify and place the REVIEWED archive only (no npm lifecycle),
#    and record the FINAL Electron identity for the reviewed launch procedure
#    (the record lands in manifests/ and is bound into the inventory below).
if ($ElectronArchive) {
    Write-Host '-- Electron 44.11.5 reviewed archive placement'
    Invoke-Core @('verify-source', '--file', $ElectronArchive, '--sha256', $ELECTRON_SHA256) 'Electron 44.11.5 win32-x64 archive'
    $electronDir = Join-Path (Join-Path (Join-Path (Join-Path $repoRoot 'apps') 'desktop') 'node_modules') 'electron'
    $dist = Join-Path $electronDir 'dist'
    if (Test-Path -LiteralPath $dist) { Refuse "electron dist already exists (fresh placement required): ${dist}" }
    New-Item -ItemType Directory -Path $dist -Force | Out-Null
    Expand-Archive -LiteralPath $ElectronArchive -DestinationPath $dist
    $exe = Join-Path $dist 'electron.exe'
    if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) { Refuse 'electron.exe missing after archive placement' }
    Set-Content -LiteralPath (Join-Path $electronDir 'path.txt') -Value 'electron.exe' -Encoding ascii
    $electronExeSha = (Get-FileHash -LiteralPath $exe -Algorithm SHA256).Hash.ToLowerInvariant()
    Write-Host "electron.exe sha256 = ${electronExeSha}"
    $identity = [ordered]@{
        electron_version = '44.11.5'
        archive_sha256 = $ELECTRON_SHA256
        electron_exe_sha256 = $electronExeSha
        entry_point = 'dist-electron/electron/main.js'
    }
    $identityJson = $identity | ConvertTo-Json -Depth 4
    [System.IO.File]::WriteAllText((Join-Path $manifestDir 'electron.identity.json'), $identityJson + "`n", (New-Object System.Text.UTF8Encoding($false)))
}

# 10. Immutable inventory proposal over the complete final installed layout
#     (download caches are excluded inputs; the runtime venv and the Electron
#     identity record are bound here and re-verified at verify/approve).
Write-Host '-- immutable inventory proposal'
$manifestArgs = @()
foreach ($name in @('whisper-runtime.json', 'whisper-model.json', 'kokoro-runtime.json', 'kokoro-model.json', 'kokoro-voice.json', 'model.manifest.json')) {
    $manifestArgs += @('--manifest', (Join-Path $manifestDir $name))
}
Invoke-Core (@('build-inventory', '--root', $RuntimeRoot, '--out', $inventoryPath, '--python-version', $ExpectedPythonVersion,
    '--skip-dir', 'wheelhouse', '--skip-dir', 'reviewed-downloads') + $manifestArgs) 'inventory proposal'

Write-Host ''
Write-Host 'Prepare complete.'
Write-Host "  inventory proposal: ${inventoryPath}"
$digest = (Get-FileHash -LiteralPath $inventoryPath -Algorithm SHA256).Hash.ToLowerInvariant()
Write-Host "  proposal digest (verify independently, then approve with -ProposalDigest): ${digest}"
Write-Host '  next: -Mode VerifyProposal  |  Get-FileHash inventory.proposed.json  |  -Mode Approve -ProposalDigest <digest>'
