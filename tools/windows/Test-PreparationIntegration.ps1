<#
.SYNOPSIS
    Executes the real preparation-to-staging boundary against built artifacts.

.DESCRIPTION
    WP03 producer-consumer integration test. This is the test the contract stage
    cannot be: it runs Prepare-Candidate.ps1 for real, consumes the record it
    actually writes, and stages against that exact root.

    It requires artifacts that already exist in the checkout -- the canonical
    VSIX, its inventory, and the desktop and extension build outputs. It does
    not build, package, canonicalize, install dependencies, launch Electron,
    launch VS Code or install an extension. If the artifacts are absent it
    reports NOT RUN and exits 3 rather than passing on a weaker claim.

    Fabricated hashes are not a substitute: a record with placeholder digests
    tests the record's shape, not the producer-consumer boundary.

.PARAMETER CandidateCommit
    The commit under review. Defaults to the checkout's HEAD. Preparation
    refuses a dirty tree, so the working tree must be clean.

.PARAMETER Parent
    An existing directory to create campaign roots under. Defaults to a
    GUID-named directory under the OS temp path.

.PARAMETER KeepRoots
    Leaves the created campaign roots in place for inspection. By default they
    are left in place too -- this script never deletes a campaign root, because
    campaign cleanup is the owner's.

.EXAMPLE
    .\Test-PreparationIntegration.ps1

.EXAMPLE
    .\Test-PreparationIntegration.ps1 -Parent D:\aether-campaign -CandidateCommit <sha>

.NOTES
    Exit codes
      0   every step passed
      1   a step failed
      3   NOT RUN: the required artifacts are absent from this checkout
#>
[CmdletBinding()]
param(
    [string]$CandidateCommit,
    [string]$Parent,
    [switch]$KeepRoots
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

. (Join-Path $PSScriptRoot 'Wp03AcceptanceCommon.ps1')

$repo = Get-RepoRoot -ScriptRoot $PSScriptRoot
$failures = 0

$script:checksPassed = 0

function Write-Check {
    param([string]$Name, [bool]$Ok, [string]$Detail = '')
    if ($Ok) {
        $script:checksPassed++
        Write-Host "  PASS  $Name" -ForegroundColor Green
    }
    else {
        $script:failures++
        Write-Host "  FAIL  $Name" -ForegroundColor Red
        if ($Detail) { Write-Host "        $Detail" -ForegroundColor DarkGray }
    }
}

function Stop-IfFailed {
    param([string]$Where)
    if ($failures -gt 0) {
        Write-Host ''
        Write-Host "  $failures failure(s) at: $Where" -ForegroundColor Red
        Write-Host '  Terminating so later stages are not measured against a broken premise.' -ForegroundColor Red
        Write-Host "  Roots left in place at $Parent" -ForegroundColor Gray
        exit 1
    }
}

function Write-NotRun {
    param([string]$Reason)
    Write-Host ''
    Write-Host '  NOT RUN' -ForegroundColor Yellow
    Write-Host "  $Reason" -ForegroundColor Yellow
    Write-Host ''
    Write-Host '  This is not a pass. The integration boundary has not been exercised.' -ForegroundColor Yellow
    exit 3
}

Write-Banner 'WP03 preparation integration (producer to consumer)'

# --- 0. Prerequisites -------------------------------------------------------
# Artifacts must already exist. This script does not produce them.

Write-Host ''
Write-Host '0. Required artifacts' -ForegroundColor White

$requiredArtifacts = [ordered]@{
    'canonical VSIX'  = 'apps\vscode-extension\aether-private-companion-0.1.0.canonical.vsix'
    'inventory'       = 'apps\vscode-extension\aether-private-companion-0.1.0.inventory.json'
    'raw VSIX'        = 'apps\vscode-extension\aether-private-companion-0.1.0.vsix'
    'renderer'        = 'apps\desktop\dist\index.html'
    'main process'    = 'apps\desktop\dist-electron\electron\main.js'
    'backend client'  = 'apps\desktop\dist-electron\electron\backend-client.js'
    'extension build' = 'apps\vscode-extension\dist\src\extension.js'
}

$missing = @()
foreach ($name in $requiredArtifacts.Keys) {
    $full = Join-Path $repo $requiredArtifacts[$name]
    $present = Test-Path -LiteralPath $full -PathType Leaf
    Write-Host ("     {0,-16} {1}" -f $name, $(if ($present) { 'present' } else { 'ABSENT' })) -ForegroundColor DarkGray
    if (-not $present) { $missing += "$name ($($requiredArtifacts[$name]))" }
}

if ($missing.Count -gt 0) {
    Write-NotRun ("the following artifacts are absent, so the producer-consumer boundary " +
        "cannot be exercised: " + ($missing -join '; ') + '. Build them with ' +
        'Prepare-Candidate.ps1 without -VerifyExistingArtifacts, then re-run this test.')
}
Write-Pass "all $($requiredArtifacts.Count) required artifacts are present"

# The canonical archive must already be the accepted artifact. If it is not,
# everything downstream measures the wrong thing and the failure would be
# reported at the staging stage instead of here.
$canonicalPath = Join-Path $repo $requiredArtifacts['canonical VSIX']
$canonicalActual = Get-Sha256 -Path $canonicalPath
Write-Check 'the canonical VSIX is the accepted artifact' (
    $canonicalActual -eq $script:ApprovedCanonicalSha256
) "on disk $canonicalActual; accepted $($script:ApprovedCanonicalSha256)"

if ($canonicalActual -ne $script:ApprovedCanonicalSha256) {
    Write-Host ''
    Write-Host '  The archive present is not the approved one; staging would be measured' -ForegroundColor Yellow
    Write-Host '  against the wrong bytes. Rebuild before running this test.' -ForegroundColor Yellow
    exit 1
}

# --- 1. Candidate -----------------------------------------------------------
Write-Host ''
Write-Host '1. Candidate' -ForegroundColor White

$headCandidate = (Invoke-Checked -FilePath 'git' -Arguments @('-C', $repo, 'rev-parse', 'HEAD')).Trim()
if (-not $CandidateCommit) { $CandidateCommit = $headCandidate }
Write-Check 'the candidate is the checkout HEAD' (
    $CandidateCommit -eq $headCandidate
) "requested $CandidateCommit; HEAD $headCandidate"

# Preparation refuses a dirty tree, so this is a precondition, not a preference.
$dirty = (Invoke-Checked -FilePath 'git' -Arguments @('-C', $repo, 'status', '--porcelain')).Trim()
Write-Check 'the working tree is clean' ($dirty.Length -eq 0) $dirty

if ($failures -gt 0) {
    Write-Host ''
    Write-Host "  $failures precondition failure(s); the integration path was not exercised." -ForegroundColor Red
    exit 1
}

if (-not $Parent) {
    $Parent = Join-Path ([System.IO.Path]::GetTempPath()) ("wp03-integration-" + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $Parent -Force | Out-Null
}
Write-Host "     roots under  $Parent" -ForegroundColor DarkGray

$vsixForStaging = $canonicalPath
$vscodeExe = $env:AETHER_TEST_VSCODE_EXE
$vscodeSha256 = $env:AETHER_TEST_VSCODE_SHA256

# --- 2. Real preparation ----------------------------------------------------
Write-Host ''
Write-Host '2. Prepare-Candidate.ps1 -VerifyExistingArtifacts' -ForegroundColor White

$rootOutput = & (Join-Path $PSScriptRoot 'New-CampaignRoot.ps1') -Parent $Parent -Label 'integration' *>&1
$rootExit = $LASTEXITCODE
$rootLine = @($rootOutput | Where-Object { $_ -is [string] -and $_ -match '^WP03-CAMPAIGN-ROOT=' })
Write-Check 'the root stage emits one tagged root line' ($rootExit -eq 0 -and $rootLine.Count -eq 1) "exit $rootExit"
if ($rootLine.Count -ne 1) { exit 1 }
$root = ([string]$rootLine[0]).Substring('WP03-CAMPAIGN-ROOT='.Length).Trim()

$prepareOutput = & (Join-Path $PSScriptRoot 'Prepare-Candidate.ps1') `
    -CandidateCommit $CandidateCommit -CampaignRoot $root -VerifyExistingArtifacts *>&1
$prepareExit = $LASTEXITCODE
$prepareText = ($prepareOutput | ForEach-Object { [string]$_ }) -join "`n"
Write-Check 'preparation exits 0' ($prepareExit -eq 0) "exit $prepareExit`n$prepareText"
Stop-IfFailed 'real preparation'

$layout = Get-CampaignLayout -CampaignRoot $root
$recordPath = Join-Path $layout.Evidence 'artifacts.json'
Write-Check 'preparation wrote evidence\artifacts.json' (Test-Path -LiteralPath $recordPath -PathType Leaf) $recordPath

if (-not (Test-Path -LiteralPath $recordPath -PathType Leaf)) { exit 1 }
$record = Get-Content -LiteralPath $recordPath -Raw | ConvertFrom-Json
Write-Check 'the record has schema wp03-artifacts/1' (
    [string]$record.schema -eq 'wp03-artifacts/1'
) ([string]$record.schema)
Write-Check 'the record names this candidate' (
    [string]$record.candidateCommit -eq $CandidateCommit
) ([string]$record.candidateCommit)
Write-Check 'the record holds the approved canonical digest' (
    [string]$record.artifacts.'extension/vsix/canonical' -eq $script:ApprovedCanonicalSha256
) ([string]$record.artifacts.'extension/vsix/canonical')

# The record must carry all three lockfile identities.
foreach ($lockName in @('apps\desktop\package-lock.json',
                        'apps\vscode-extension\package-lock.json',
                        'backend\uv.lock')) {
    $recorded = $record.lockfiles.PSObject.Properties[$lockName]
    Write-Check "the record carries the lockfile '$lockName'" (
        $null -ne $recorded -and [string]$recorded.Value -match '^[0-9a-f]{64}$'
    ) $(if ($recorded) { [string]$recorded.Value } else { 'absent' })
}
Stop-IfFailed 'preparation record contents'

# The inventory field is a FILE hash and must not equal the content digest.
$inventoryFileHash = [string]$record.artifacts.'extension/vsix/inventory'
$inventoryOnDisk = Get-Sha256 -Path (Join-Path $repo $requiredArtifacts['inventory'])
Write-Check 'the record inventory file hash matches the file on disk' (
    $inventoryFileHash -eq $inventoryOnDisk
) "record $inventoryFileHash; disk $inventoryOnDisk"
Write-Check 'the inventory file hash is distinct from the content digest' (
    $inventoryFileHash -ne $script:ApprovedInventorySha256
) 'a file hash and a JSON.stringify(entries) digest are different quantities'

# --- 3. Real staging --------------------------------------------------------
Write-Host ''
Write-Host '3. Prepare-VSCodeCampaign.ps1 against that exact root' -ForegroundColor White

# The executable is a reviewed input, so its digest is a reviewed input too.
# Staging accepts -RecordedVSCodeSha256 and fails closed when the file does not
# match, which means an unreviewed binary cannot reach the staging measurements
# this test makes.
if (-not $vscodeExe -or -not (Test-Path -LiteralPath $vscodeExe -PathType Leaf)) {
    Write-NotRun ('no reviewed Code.exe available. Set $env:AETHER_TEST_VSCODE_EXE to the ' +
        'executable the campaign is being prepared for, and re-run. Staging verifies the ' +
        'executable before anything else, so substituting a different binary would test ' +
        'the wrong contract.')
}
if (-not $vscodeSha256) {
    Write-NotRun ('no reviewed Code.exe digest supplied. Set $env:AETHER_TEST_VSCODE_SHA256 to ' +
        'the SHA-256 you independently reviewed for that executable. Without it this test ' +
        'would stage against an unverified binary and measure the wrong contract.')
}
$vscodeActualSha = Get-Sha256 -Path $vscodeExe
Write-Check 'the supplied executable is the reviewed one' (
    $vscodeActualSha -eq $vscodeSha256.ToLowerInvariant()
) "on disk $vscodeActualSha; reviewed $vscodeSha256"
Stop-IfFailed 'reviewed executable identity'

$workspaceBefore = $null
$workspacePath = Join-Path $layout.Project $script:CampaignWorkspaceName
if (Test-Path -LiteralPath $workspacePath -PathType Container) {
    $workspaceBefore = @(Get-ChildItem -LiteralPath $workspacePath -File -Recurse |
        Sort-Object FullName |
        ForEach-Object { "$($_.FullName)=$(Get-Sha256 -Path $_.FullName)" }) -join "`n"
}

$directoriesBefore = @(Get-ChildItem -LiteralPath $Parent -Directory).Count

# A pre-existing workspace with permitted content, created before staging so the
# success path is exercised rather than assumed. Two .md files, CRLF, which is
# what Start-IsolatedSession writes.
New-Item -ItemType Directory -Path $workspacePath -Force | Out-Null
[System.IO.File]::WriteAllText((Join-Path $workspacePath 'notes.md'), "# pre-existing`r`n",
    (New-Object System.Text.UTF8Encoding($false)))
[System.IO.File]::WriteAllText((Join-Path $workspacePath 'metadata.txt'), "pre-existing`r`n",
    (New-Object System.Text.UTF8Encoding($false)))

$stageOutput = & (Join-Path $PSScriptRoot 'Prepare-VSCodeCampaign.ps1') `
    -CampaignRoot $root -VSCodeExe $vscodeExe -VsixPath $vsixForStaging `
    -RecordedVSCodeSha256 $vscodeSha256 *>&1
$stageExit = $LASTEXITCODE
$stageText = ($stageOutput | ForEach-Object { [string]$_ }) -join "`n"
Write-Check 'staging exits 0' ($stageExit -eq 0) "exit $stageExit`n$stageText"

# The staged archive must be byte-identical to the approved one.
$stagedVsix = Join-Path $layout.VSCodeExt (Split-Path -Leaf $vsixForStaging)
Write-Check 'the approved VSIX is staged in the isolated extension directory' (
    (Test-Path -LiteralPath $stagedVsix -PathType Leaf) -and
    ((Get-Sha256 -Path $stagedVsix) -eq $script:ApprovedCanonicalSha256)
) $stagedVsix

Write-Check 'staging retained the same campaign root' (
    @(Get-ChildItem -LiteralPath $Parent -Directory).Count -eq $directoriesBefore
) "directories before $directoriesBefore; after $(@(Get-ChildItem -LiteralPath $Parent -Directory).Count)"

# The workspace must be untouched, or still absent.
$workspaceAfter = $null
if (Test-Path -LiteralPath $workspacePath -PathType Container) {
    $workspaceAfter = @(Get-ChildItem -LiteralPath $workspacePath -File -Recurse |
        Sort-Object FullName |
        ForEach-Object { "$($_.FullName)=$(Get-Sha256 -Path $_.FullName)" }) -join "`n"
}
Write-Check 'staging changed no workspace content' ($workspaceBefore -eq $workspaceAfter) (
    "before: $workspaceBefore`nafter:  $workspaceAfter")

Write-Check 'no launch record exists after staging' (
    -not (Test-Path -LiteralPath (Join-Path $layout.Evidence 'session.json')) -and
    -not (Test-Path -LiteralPath (Join-Path $layout.Evidence 'launch-contract.json'))
) 'session.json and launch-contract.json must both be absent'

# Write-PreparationRecord writes <root>\preparation.json (Prepare-VSCodeCampaign.ps1:64).
$stagingRecord = Join-Path $layout.Root 'preparation.json'
Write-Check 'staging wrote its own record' (Test-Path -LiteralPath $stagingRecord -PathType Leaf) $stagingRecord

# --- 4. The combined driver on a fresh root ---------------------------------
Write-Host ''
Write-Host '4. Invoke-MetadataOnlyCampaign.ps1 on a fresh root' -ForegroundColor White

$driverOutput = & (Join-Path $PSScriptRoot 'Invoke-MetadataOnlyCampaign.ps1') `
    -Parent $Parent -Label 'driverintegration' -CandidateCommit $CandidateCommit `
    -AcknowledgeNotAuthorized -VerifyExistingArtifacts *>&1
$driverExit = $LASTEXITCODE
$driverText = ($driverOutput | ForEach-Object { [string]$_ }) -join "`n"
Write-Check 'the combined driver exits 0 (stopped after preparation)' (
    $driverExit -eq 0
) "exit $driverExit`n$driverText"

Write-Check 'the driver reported that launch did NOT run' (
    $driverText -match 'launch\s+NOT RUN'
) 'the driver must stop before launch'

Write-Check 'the driver emitted exactly one tagged root line' (
    @($driverOutput | Where-Object { $_ -is [string] -and $_ -match '^WP03-CAMPAIGN-ROOT=' }).Count -eq 1
) 'its output contract must be unambiguous'

$driverRootLine = @($driverOutput | Where-Object { $_ -is [string] -and $_ -match '^WP03-CAMPAIGN-ROOT=' })
$driverRoot = ''
if ($driverRootLine.Count -ge 1) {
    $driverRoot = ([string]$driverRootLine[0]).Substring('WP03-CAMPAIGN-ROOT='.Length).Trim()
}
Write-Check 'the driver created a distinct root' (
    $driverRoot -and $driverRoot -ne $root
) "staging root $root; driver root $driverRoot"
if ($driverRoot) {
    $driverLayout = Get-CampaignLayout -CampaignRoot $driverRoot
    Write-Check 'the driver stopped before any launch record' (
        -not (Test-Path -LiteralPath (Join-Path $driverLayout.Evidence 'session.json')) -and
        -not (Test-Path -LiteralPath (Join-Path $driverLayout.Evidence 'launch-contract.json'))
    ) 'the driver must not reach the launch stage'
    $driverRecordPath = Join-Path $driverLayout.Evidence 'artifacts.json'
    $driverHasRecord = Test-Path -LiteralPath $driverRecordPath -PathType Leaf
    Write-Check 'the driver record exists' $driverHasRecord $driverRecordPath

    if ($driverHasRecord) {
        $driverRecord = Get-Content -LiteralPath $driverRecordPath -Raw | ConvertFrom-Json
        Write-Check 'the driver record has schema wp03-artifacts/1' (
            [string]$driverRecord.schema -eq 'wp03-artifacts/1'
        ) ([string]$driverRecord.schema)
        Write-Check 'the driver record names this candidate' (
            [string]$driverRecord.candidateCommit -eq $CandidateCommit
        ) ([string]$driverRecord.candidateCommit)
        Write-Check 'the driver record holds the accepted canonical identity' (
            [string]$driverRecord.artifacts.'extension/vsix/canonical' -eq $script:ApprovedCanonicalSha256
        ) ([string]$driverRecord.artifacts.'extension/vsix/canonical')
    }

    # The owner decision is the driver's own record of what it authorised.
    $decisionPath = Join-Path $driverLayout.Evidence 'owner-decision.json'
    $driverHasDecision = Test-Path -LiteralPath $decisionPath -PathType Leaf
    Write-Check 'the driver wrote owner-decision.json' $driverHasDecision $decisionPath
    if ($driverHasDecision) {
        $decision = Get-Content -LiteralPath $decisionPath -Raw | ConvertFrom-Json
        Write-Check 'the decision has schema wp03-owner-decision/1' (
            [string]$decision.schema -eq 'wp03-owner-decision/1'
        ) ([string]$decision.schema)
        Write-Check 'the decision names this candidate' (
            [string]$decision.candidate -eq $CandidateCommit
        ) ([string]$decision.candidate)
        Write-Check 'the decision records the accepted canonical identity' (
            [string]$decision.canonicalVsix -eq $script:ApprovedCanonicalSha256
        ) ([string]$decision.canonicalVsix)
        Write-Check "the decision action is 'preparation-only'" (
            [string]$decision.action -eq 'preparation-only'
        ) ([string]$decision.action)
    }

    # The driver must not have staged anything itself: staging is a separate
    # invocation, so a staged archive here would mean the driver did too much.
    Write-Check 'the driver staged no extensions' (
        -not (Test-Path -LiteralPath (Join-Path $driverLayout.VSCodeExt 'aether-private-companion-0.1.0.canonical.vsix'))
    ) 'the driver is preparation-only'
}

# --- 5. Negative cases, from genuine preparation records -------------------
#
# Each case starts from a real record produced by the real preparation stage on
# a fresh root, then modifies exactly one field or one path. That is the only way
# to prove a refusal fires at its intended boundary: a hand-built record with
# invented hashes is refused for being invented, which tests nothing.

Write-Host ''
Write-Host '5. Refusals at their intended boundaries (fresh root per case)' -ForegroundColor White

function New-GenuineRoot {
    param([string]$Label)
    $rootOutput = & (Join-Path $PSScriptRoot 'New-CampaignRoot.ps1') -Parent $Parent -Label $Label *>&1
    if ($LASTEXITCODE -ne 0) { throw "root stage failed for $Label" }
    $line = @($rootOutput | Where-Object { $_ -is [string] -and $_ -match '^WP03-CAMPAIGN-ROOT=' })
    if ($line.Count -ne 1) { throw "root stage emitted $($line.Count) root lines for $Label" }
    $freshRoot = ([string]$line[0]).Substring('WP03-CAMPAIGN-ROOT='.Length).Trim()

    $prepareOutput = & (Join-Path $PSScriptRoot 'Prepare-Candidate.ps1') `
        -CandidateCommit $CandidateCommit -CampaignRoot $freshRoot -VerifyExistingArtifacts *>&1
    if ($LASTEXITCODE -ne 0) {
        throw "preparation failed for $Label (exit $LASTEXITCODE): " +
            (($prepareOutput | ForEach-Object { [string]$_ }) -join "`n")
    }
    return (Get-CampaignLayout -CampaignRoot $freshRoot)
}

function Invoke-StagingExpecting {
    param(
        [System.Collections.IDictionary]$Layout,
        [string]$Because,
        [string]$MustMatch,
        [scriptblock]$Mutate = $null
    )
    if ($Mutate) { & $Mutate $Layout }

    $output = & (Join-Path $PSScriptRoot 'Prepare-VSCodeCampaign.ps1') `
        -CampaignRoot $Layout.Root -VSCodeExe $vscodeExe -VsixPath $vsixForStaging `
        -RecordedVSCodeSha256 $vscodeSha256 *>&1
    $exitCode = $LASTEXITCODE
    $text = ($output | ForEach-Object { [string]$_ }) -join "`n"
    Write-Check $Because (
        $exitCode -ne 0 -and $text -match $MustMatch
    ) "exit $exitCode; expected a match for '$MustMatch'"
}

# --- a record from another candidate -------------------------------------
$candidateLayout = New-GenuineRoot -Label 'negcandidate'
Invoke-StagingExpecting -Layout $candidateLayout `
    -Because 'a record naming another candidate is refused' `
    -MustMatch 'different candidate' `
    -Mutate {
        param($Layout)
        $path = Join-Path $Layout.Evidence 'artifacts.json'
        $json = Get-Content -LiteralPath $path -Raw | ConvertFrom-Json
        $json.candidateCommit = ('b' * 40)
        [System.IO.File]::WriteAllText($path, (ConvertTo-Json -InputObject $json -Depth 8),
            (New-Object System.Text.UTF8Encoding($false)))
    }

# --- a record whose canonical artifact digest is not the accepted one -----
# Only that field changes; every other field stays genuine, so the refusal can
# only come from the identity comparison.
$identityLayout = New-GenuineRoot -Label 'negidentity'
Invoke-StagingExpecting -Layout $identityLayout `
    -Because 'a record with a non-accepted canonical digest is refused' `
    -MustMatch 'not the accepted identity' `
    -Mutate {
        param($Layout)
        $path = Join-Path $Layout.Evidence 'artifacts.json'
        $json = Get-Content -LiteralPath $path -Raw | ConvertFrom-Json
        $json.artifacts.'extension/vsix/canonical' = ('c' * 64)
        [System.IO.File]::WriteAllText($path, (ConvertTo-Json -InputObject $json -Depth 8),
            (New-Object System.Text.UTF8Encoding($false)))
    }

# --- a record missing one lockfile identity ------------------------------
$lockLayout = New-GenuineRoot -Label 'neglock'
Invoke-StagingExpecting -Layout $lockLayout `
    -Because 'a record missing a lockfile identity is refused' `
    -MustMatch 'lockfile identities' `
    -Mutate {
        param($Layout)
        $path = Join-Path $Layout.Evidence 'artifacts.json'
        $json = Get-Content -LiteralPath $path -Raw | ConvertFrom-Json
        $json.lockfiles.PSObject.Properties.Remove('backend\uv.lock')
        [System.IO.File]::WriteAllText($path, (ConvertTo-Json -InputObject $json -Depth 8),
            (New-Object System.Text.UTF8Encoding($false)))
    }

# --- a root carrying a real launch record --------------------------------
$launchedLayout = New-GenuineRoot -Label 'neglaunched'
Invoke-StagingExpecting -Layout $launchedLayout `
    -Because 'a root carrying session.json is refused as already launched' `
    -MustMatch 'already been launched' `
    -Mutate {
        param($Layout)
        [System.IO.File]::WriteAllText((Join-Path $Layout.Evidence 'session.json'), '{"schema":"probe"}',
            (New-Object System.Text.UTF8Encoding($false)))
    }

# --- a workspace holding a non-permitted file ---------------------------
$execLayout = New-GenuineRoot -Label 'negexec'
$execFile = Join-Path (Join-Path $execLayout.Project $script:CampaignWorkspaceName) 'wp03-synthetic-not-a-real-binary.exe'
Invoke-StagingExpecting -Layout $execLayout `
    -Because 'a non-permitted workspace file is refused for that reason' `
    -MustMatch 'not permitted' `
    -Mutate {
        param($Layout)
        $workspace = Join-Path $Layout.Project $script:CampaignWorkspaceName
        New-Item -ItemType Directory -Path $workspace -Force | Out-Null
        [System.IO.File]::WriteAllText($execFile, 'not a real binary',
            (New-Object System.Text.UTF8Encoding($false)))
    }
Write-Check 'the refused workspace file was not deleted' (
    (Test-Path -LiteralPath $execFile -PathType Leaf) -and
    ((Get-Content -LiteralPath $execFile -Raw) -eq 'not a real binary')
) 'a refusal must preserve what it refused'

# --- a workspace holding a reparse point --------------------------------
# A junction is created only where the platform supports it; where it cannot be
# created the boundary cannot be tested and is reported as a skip, not a pass.
$reparseLayout = New-GenuineRoot -Label 'negreparse'
$junctionPath = Join-Path (Join-Path $reparseLayout.Project $script:CampaignWorkspaceName) 'junction'
New-Item -ItemType Directory -Path (Split-Path -Parent $junctionPath) -Force | Out-Null
$junctionCreated = $false
try {
    New-Item -ItemType Junction -Path $junctionPath -Target $Parent -ErrorAction Stop | Out-Null
    $junctionCreated = $true
}
catch {
    Write-Host '  SKIP  a reparse descendant could not be created on this host' -ForegroundColor Yellow
}
if ($junctionCreated) {
    $reparseOutput = & (Join-Path $PSScriptRoot 'Prepare-VSCodeCampaign.ps1') `
        -CampaignRoot $reparseLayout.Root -VSCodeExe $vscodeExe -VsixPath $vsixForStaging `
        -RecordedVSCodeSha256 $vscodeSha256 *>&1
    $reparseExit = $LASTEXITCODE
    $reparseText = ($reparseOutput | ForEach-Object { [string]$_ }) -join "`n"
    Write-Check 'a reparse descendant in the workspace is refused before descent' (
        $reparseExit -ne 0 -and $reparseText -match 'reparse point'
    ) "exit $reparseExit"
}

# --- Verdict ----------------------------------------------------------------
Write-Host ''
Write-Host 'Verdict' -ForegroundColor White
Write-Host "  passed  $($script:checksPassed)" -ForegroundColor Green
if ($failures -gt 0) {
    Write-Host "  failed  $failures" -ForegroundColor Red
    exit 1
}
Write-Host '  failed  0' -ForegroundColor Green
Write-Host ''
Write-Host "  Roots left in place at $Parent" -ForegroundColor Gray
exit 0
