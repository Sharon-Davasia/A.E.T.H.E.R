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

# The executable identity is not what this test is about; use the real one if
# the operator supplied it, otherwise the staging stage will refuse before
# reaching anything this test measures.
if (-not $vscodeExe -or -not (Test-Path -LiteralPath $vscodeExe -PathType Leaf)) {
    Write-NotRun ('no reviewed Code.exe available. Set $env:AETHER_TEST_VSCODE_EXE to the ' +
        'executable the campaign is being prepared for, and re-run. Staging verifies the ' +
        'executable before anything else, so substituting a different binary would test ' +
        'the wrong contract.')
}

$workspaceBefore = $null
$workspacePath = Join-Path $layout.Project $script:CampaignWorkspaceName
if (Test-Path -LiteralPath $workspacePath -PathType Container) {
    $workspaceBefore = @(Get-ChildItem -LiteralPath $workspacePath -File -Recurse |
        Sort-Object FullName |
        ForEach-Object { "$($_.FullName)=$(Get-Sha256 -Path $_.FullName)" }) -join "`n"
}

$directoriesBefore = @(Get-ChildItem -LiteralPath $Parent -Directory).Count

$stageOutput = & (Join-Path $PSScriptRoot 'Prepare-VSCodeCampaign.ps1') `
    -CampaignRoot $root -VSCodeExe $vscodeExe -VsixPath $vsixForStaging *>&1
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
    Write-Check 'the driver record exists' (
        Test-Path -LiteralPath (Join-Path $driverLayout.Evidence 'artifacts.json') -PathType Leaf
    ) 'preparation ran under the driver'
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
