<#
.SYNOPSIS
    Executes the real preparation-to-staging boundary against built artifacts.

.DESCRIPTION
    WP03 producer-consumer integration test. This is the test the contract stage
    cannot be: it runs Prepare-Candidate.ps1 for real, consumes the record it
    actually writes, stages against that exact root, and passes its genuine
    preparation.json to Start-VSCodeCampaign.ps1 -PreflightOnly.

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
    An explicit, existing, short scratch directory outside the user profile
    and the checkout. The harness does not create a parent automatically.

.PARAMETER KeepRoots
    Leaves the created campaign roots in place for inspection. By default they
    are left in place too -- this script never deletes a campaign root, because
    campaign cleanup is the owner's.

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
        "cannot be exercised: " + ($missing -join '; ') + '. This test requires pre-existing reviewed artifacts.')
}
Write-Pass "all $($requiredArtifacts.Count) required artifacts are present"

# Every source artifact is hashed before anything runs and again at the end. The
# harness stages a copy; it must never modify what it read. Captured only after
# the presence check above, so an absent artifact reports NOT RUN rather than
# throwing on a missing file.
$sourceHashesBefore = [ordered]@{}
foreach ($name in $requiredArtifacts.Keys) {
    $sourceHashesBefore[$name] = Get-Sha256 -Path (Join-Path $repo $requiredArtifacts[$name])
}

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
    Write-Host '  against the wrong bytes. Use existing artifacts with the approved identity.' -ForegroundColor Yellow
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
$dirty = (Invoke-Checked -FilePath 'git' -Arguments @('--no-optional-locks', '-c', 'core.fsmonitor=false', '-C', $repo,
    'status', '--porcelain', '--untracked-files=normal')).Trim()
Write-Check 'the working tree is clean' ($dirty.Length -eq 0) $dirty

if ($failures -gt 0) {
    Write-Host ''
    Write-Host "  $failures precondition failure(s); the integration path was not exercised." -ForegroundColor Red
    exit 1
}

if (-not $Parent) {
    Write-NotRun 'Pass -Parent with an existing scratch directory, for example D:\wp03-c1-tests.'
}

# Stated as a precondition rather than left to fail inside staging: an operator
# who passes a parent under their profile should be told so before anything is
# created under it.
Assert-Wp03OutsideUserProfile $Parent
Write-Check 'the campaign parent is outside the user profile' $true $Parent
if ((Get-Wp03PathKind $Parent) -ne 'directory' -or (Test-Wp03PathWithin -Parent $repo -Child $Parent) -or
    (Join-Path $Parent ($script:MetadataOnlyMarker + ('x' * 40) + '-00000000T000000Z')).Length -gt 120) {
    throw 'The test parent must be an existing, short scratch directory outside the checkout.'
}
Write-Host "     roots under  $Parent" -ForegroundColor DarkGray

$vsixForStaging = $canonicalPath
$vscodeExe = $env:AETHER_TEST_VSCODE_EXE
$vscodeSha256 = $env:AETHER_TEST_VSCODE_SHA256
$reviewedPins = @{
    ExpectedVSCodeSha256 = $vscodeSha256
    ExpectedCodeCmdSha256 = $env:AETHER_TEST_CODE_CMD_SHA256
    ExpectedCliJsSha256 = $env:AETHER_TEST_CLI_JS_SHA256
}
if (-not $vscodeExe -or -not (Test-Wp03HexDigest $vscodeSha256) -or
    -not (Test-Wp03HexDigest $reviewedPins.ExpectedCodeCmdSha256) -or -not (Test-Wp03HexDigest $reviewedPins.ExpectedCliJsSha256)) {
    Write-NotRun ('Set AETHER_TEST_VSCODE_EXE and independently reviewed SHA-256 values in ' +
        'AETHER_TEST_VSCODE_SHA256, AETHER_TEST_CODE_CMD_SHA256, and AETHER_TEST_CLI_JS_SHA256.')
}
$cli = Resolve-VSCodeCliEntryPoint -VSCodeExePath $vscodeExe
Write-Check 'Code.exe, code.cmd and cli.js match the independently reviewed identities' (
    $cli.VSCodeExeSha256 -eq $vscodeSha256 -and $cli.CodeCmdSha256 -eq $reviewedPins.ExpectedCodeCmdSha256 -and
    $cli.CliJsSha256 -eq $reviewedPins.ExpectedCliJsSha256
)
Stop-IfFailed 'reviewed executable and CLI identities'

# Capture the whole campaign, including empty directories and hidden files.
# Never follow a reparse point introduced by a negative test.
function Get-StagingState {
    param([psobject]$Layout)
    $pending = [System.Collections.Generic.Stack[string]]::new()
    $pending.Push($Layout.Root)
    [string[]]$entries = @(
        $rootItem = Get-Item -LiteralPath $Layout.Root -Force -ErrorAction Stop
        $rootItem.Refresh()
        "$($rootItem.FullName)=$($rootItem.Attributes):$($rootItem.LastWriteTimeUtc.Ticks)"
        while ($pending.Count -gt 0) {
            foreach ($item in Get-ChildItem -LiteralPath ($pending.Pop()) -Force -ErrorAction Stop) {
                # Windows directory enumeration can return cached timestamps
                # from before staging. Query the entry directly before comparing.
                $item.Refresh()
                $metadata = "$($item.FullName)=$($item.Attributes):$($item.LastWriteTimeUtc.Ticks)"
                if ($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) {
                    $metadata
                } elseif ($item.PSIsContainer) {
                    $metadata
                    $pending.Push($item.FullName)
                } else {
                    "${metadata}:$(Get-Sha256 -Path $item.FullName)"
                }
            }
        }
    )
    [System.Array]::Sort($entries, [StringComparer]::Ordinal)
    return $entries -join "`n"
}

function Invoke-C1PreflightCheck {
    param([psobject]$Layout, [string]$Name, [string]$MustRefuse, [hashtable]$Override = @{})
    $preflightPath = Join-Path $Layout.Root 'preparation.json'
    $parameters = @{
        PreparationRecordPath = $preflightPath
        ExpectedPreparationRecordSha256 = Get-Sha256 -Path $preflightPath
        ExpectedCandidateCommit = $CandidateCommit
        PreflightOnly = $true
        ExpectedVSCodeSha256 = $reviewedPins.ExpectedVSCodeSha256
        ExpectedCodeCmdSha256 = $reviewedPins.ExpectedCodeCmdSha256
        ExpectedCliJsSha256 = $reviewedPins.ExpectedCliJsSha256
    }
    foreach ($key in $Override.Keys) { $parameters[$key] = $Override[$key] }
    $before = Get-StagingState -Layout $Layout
    $refusal = ''
    $result = @()
    try { $result = @(& (Join-Path $PSScriptRoot 'Start-VSCodeCampaign.ps1') @parameters) }
    catch { $refusal = $_.Exception.Message }
    if ($MustRefuse) {
        Write-Check $Name ($refusal -match $MustRefuse) "Expected '$MustRefuse'; got '$refusal'"
    } else {
        Write-Check $Name (-not $refusal -and $result.Count -eq 1 -and $result[0] -like 'C1 preflight passed*') $refusal
    }
    $after = Get-StagingState -Layout $Layout
    $detail = ''
    if ($after -cne $before) {
        $changes = Compare-Object -ReferenceObject ($before -split "`n") -DifferenceObject ($after -split "`n") -CaseSensitive
        $detail = ($changes | ForEach-Object { "$($_.SideIndicator) $($_.InputObject)" }) -join "`n"
    }
    Write-Check "$Name - preflight wrote nothing" ($after -ceq $before) $detail
}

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

$workspacePath = Join-Path $layout.Project $script:CampaignWorkspaceName
$directoriesBefore = @(Get-ChildItem -LiteralPath $Parent -Directory).Count

# A SHA-256 of every file under a directory, plus the directory list, so two
# states can be compared exactly. Absent and empty are different answers and are
# reported differently: "$null" for absent, "" for present but empty.
function Get-WorkspaceFingerprint {
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path -PathType Container)) { return 'ABSENT' }
    # Ordinal, not Sort-Object: Sort-Object is culture-aware even with
    # -CaseSensitive, so two runs under different cultures could order the same
    # files differently and report a change that did not happen.
    $files = @(Get-ChildItem -LiteralPath $Path -File -Recurse -Force |
        ForEach-Object { "$($_.FullName)=$(Get-Sha256 -Path $_.FullName)" })
    if ($files.Count -eq 0) { return 'EMPTY' }
    [string[]]$ordered = $files
    [System.Array]::Sort($ordered, [System.StringComparer]::Ordinal)
    return ($ordered -join "`n")
}

# --- 3a. The permitted-present workspace ------------------------------------
# The fixture is created FIRST and its baseline captured immediately before
# staging. The previous revision captured the baseline before creating the
# fixture, so a correct staging run was compared against "absent" and always
# reported a change: the assertion could not pass, and the success path was
# never actually exercised.
#
# Three permitted files, CRLF, which is what Start-IsolatedSession writes. They
# are written with .NET so nothing is appended to an existing file: if the path
# already holds content, this fails rather than overwriting it.
Write-Host ''
Write-Host '3a. Staging with a permitted pre-existing workspace' -ForegroundColor White

New-Item -ItemType Directory -Path $workspacePath -ErrorAction Stop | Out-Null
# Flat like the workspace Start-IsolatedSession.ps1 inventories.
$fixtureFiles = [ordered]@{
    'notes.md'      = "# pre-existing note`r`n"
    'metadata.txt'  = "pre-existing metadata`r`n"
    'review-01.md'  = "# pre-existing review`r`n"
}
foreach ($relative in $fixtureFiles.Keys) {
    $target = Join-Path $workspacePath $relative
    if (Test-Path -LiteralPath $target) {
        Write-Check "the fixture file '$relative' was absent before the fixture" $false (
            'this test refuses to overwrite existing content')
        Stop-IfFailed 'workspace fixture creation'
    }
    [System.IO.File]::WriteAllText($target, [string]$fixtureFiles[$relative],
        (New-Object System.Text.UTF8Encoding($false)))
}
Write-Check 'the permitted workspace fixture is in place' (
    @(Get-ChildItem -LiteralPath $workspacePath -File -Recurse).Count -eq $fixtureFiles.Count
) "$($fixtureFiles.Count) files expected under $workspacePath"

# Baseline captured here -- immediately before staging, after the fixture exists.
$workspaceBefore = Get-WorkspaceFingerprint -Path $workspacePath
$fixtureHashesBefore = [ordered]@{}
foreach ($relative in $fixtureFiles.Keys) {
    $fixtureHashesBefore[$relative] = Get-Sha256 -Path (Join-Path $workspacePath $relative)
}
Write-Check 'the baseline was captured with the fixture present' (
    $workspaceBefore -ne 'ABSENT' -and $workspaceBefore -ne 'EMPTY'
) 'a baseline captured before the fixture exists compares against nothing'

$stageOutput = & (Join-Path $PSScriptRoot 'Prepare-VSCodeCampaign.ps1') `
    -CampaignRoot $root -VSCodeExe $vscodeExe -VsixPath $vsixForStaging `
    -RecordedVSCodeSha256 $vscodeSha256 *>&1
$stageExit = $LASTEXITCODE
$stageText = ($stageOutput | ForEach-Object { [string]$_ }) -join "`n"
Write-Check 'staging exits 0' ($stageExit -eq 0) "exit $stageExit`n$stageText"
Stop-IfFailed 'positive staging with a permitted workspace'

# The staged archive must be byte-identical to the approved one.
$stagedVsix = Join-Path $layout.VSCodeExt (Split-Path -Leaf $vsixForStaging)
Write-Check 'the approved VSIX is staged in the isolated extension directory' (
    (Test-Path -LiteralPath $stagedVsix -PathType Leaf) -and
    ((Get-Sha256 -Path $stagedVsix) -eq $script:ApprovedCanonicalSha256)
) $stagedVsix

Write-Check 'staging retained the same campaign root' (
    @(Get-ChildItem -LiteralPath $Parent -Directory).Count -eq $directoriesBefore
) "directories before $directoriesBefore; after $(@(Get-ChildItem -LiteralPath $Parent -Directory).Count)"

# The workspace must be byte-identical, not merely still present.
$workspaceAfter = Get-WorkspaceFingerprint -Path $workspacePath
Write-Check 'staging changed no workspace content' ($workspaceBefore -eq $workspaceAfter) (
    "before: $workspaceBefore`nafter:  $workspaceAfter")
foreach ($relative in $fixtureFiles.Keys) {
    $now = Join-Path $workspacePath $relative
    Write-Check "the permitted file '$relative' is byte-identical after staging" (
        (Test-Path -LiteralPath $now -PathType Leaf) -and
        ((Get-Sha256 -Path $now) -eq $fixtureHashesBefore[$relative])
    ) $now
}

# --- 3b. The record staging wrote -------------------------------------------
# Existence is not evidence. The record is read and every field a consumer reads
# is checked against what this run actually used.
$stagingRecord = Join-Path $layout.Root 'preparation.json'
$hasRecord = Test-Path -LiteralPath $stagingRecord -PathType Leaf
Write-Check 'staging wrote its own record' $hasRecord $stagingRecord
Stop-IfFailed 'staging wrote no record'

$prep = Read-JsonFile $stagingRecord
Write-Check 'the record has schema wp03-vscode-prep/2' (
    $prep.schema -is [string] -and $prep.schema -ceq 'wp03-vscode-prep/2'
) ([string]$prep.schema)
Write-Check 'genuine staging records an explicit false fixture marker' (
    $prep.nonOperationalTestFixture -is [bool] -and -not $prep.nonOperationalTestFixture
) ([string]$prep.nonOperationalTestFixture)
Write-Check 'the record is prepared, not authorized, not run' (
    [string]$prep.status -eq 'PREPARED-NOT-AUTHORIZED-NOT-RUN'
) ([string]$prep.status)
Write-Check 'the record names the exact campaign root' (
    [string]$prep.root -eq $layout.Root
) "record $([string]$prep.root); root $($layout.Root)"

# The two inventory identities, checked separately and against their own source.
$recordedFileHash = [string]$prep.preparedRecord.inventoryFileSha256
$recordedContentHash = [string]$prep.preparedRecord.inventoryContentSha256
Write-Check 'the record carries the inventory FILE hash from the artifact record' (
    $recordedFileHash -eq [string]$record.artifacts.'extension/vsix/inventory'
) "record $recordedFileHash; artifact record $([string]$record.artifacts.'extension/vsix/inventory')"
Write-Check 'the record carries the inventory CONTENT digest, not the file hash' (
    $recordedContentHash -eq $script:ApprovedInventorySha256
) "record $recordedContentHash; approved $($script:ApprovedInventorySha256)"
Write-Check 'the two identities in the record are distinct' (
    $recordedFileHash -ne $recordedContentHash -and $recordedFileHash -and $recordedContentHash
) 'one identity substituted for the other would pass every comparison for the wrong reason'
Write-Check 'the record carries the archive entry count' (
    [int]$prep.preparedRecord.entryCount -eq $script:ApprovedEntryCount
) ([string]$prep.preparedRecord.entryCount)
Write-Check 'the record names this exact candidate' (
    [string]$prep.preparedRecord.candidateCommit -eq $CandidateCommit
) ([string]$prep.preparedRecord.candidateCommit)
Write-Check 'the record names the accepted canonical identity' (
    [string]$prep.preparedRecord.canonicalSha256 -eq $script:ApprovedCanonicalSha256
) ([string]$prep.preparedRecord.canonicalSha256)

# The executable digest, and that it was actually verified rather than observed.
Write-Check 'the record carries the reviewed executable digest' (
    [string]$prep.vscode.reviewedSha256 -eq $vscodeSha256.ToLowerInvariant()
) ([string]$prep.vscode.reviewedSha256)
Write-Check 'the record marks the executable digest as verified' (
    $prep.vscode.hashWasVerified -eq $true
) ([string]$prep.vscode.hashWasVerified)
Write-Check 'the record carries the observed executable digest' (
    [string]$prep.vscode.sha256 -eq $vscodeSha256.ToLowerInvariant()
) ([string]$prep.vscode.sha256)

# The workspace state must describe the workspace that was there.
Write-Check "the record says the workspace was present" (
    [string]$prep.workspace.state -eq 'present'
) ([string]$prep.workspace.state)
Write-Check 'the record lists exactly the permitted files' (
    @($prep.workspace.files).Count -eq $fixtureFiles.Count
) "$(@($prep.workspace.files).Count) recorded; $($fixtureFiles.Count) on disk"
foreach ($entry in @($prep.workspace.files)) {
    $name = [string]$entry.name
    Write-Check "the record carries the hash of '$name'" (
        $fixtureHashesBefore.Contains($name) -and
        [string]$entry.sha256 -eq $fixtureHashesBefore[$name]
    ) "$name -> $([string]$entry.sha256)"
}
Write-Check 'the record marks the workspace untouched' (
    $prep.workspace.untouched -eq $true
) ([string]$prep.workspace.untouched)

Write-Check 'the record carries the staged archive digest' (
    [string]$prep.vsix.sha256 -eq $script:ApprovedCanonicalSha256
) ([string]$prep.vsix.sha256)

Write-Check 'no launch record exists after staging' (
    -not (Test-Path -LiteralPath (Join-Path $layout.Evidence 'session.json')) -and
    -not (Test-Path -LiteralPath (Join-Path $layout.Evidence 'launch-contract.json'))
) 'session.json and launch-contract.json must both be absent'
Stop-IfFailed 'genuine preparation record checks'
Invoke-C1PreflightCheck -Layout $layout -Name 'real preflight consumes the present-workspace preparation record'
Invoke-C1PreflightCheck -Layout $layout -Name 'real preflight refuses an independently wrong CLI digest' `
    -MustRefuse 'does not match independently reviewed -ExpectedCliJsSha256' -Override @{ ExpectedCliJsSha256 = ('0' * 64) }
Stop-IfFailed 'present-workspace preflight'

# --- 3c. The absent workspace ----------------------------------------------
# The other half of the contract: a root with no synthetic workspace must stage
# successfully and record the absence, rather than failing or inventing one.
Write-Host ''
Write-Host '3c. Staging with no workspace present' -ForegroundColor White

$absentRootLine = & (Join-Path $PSScriptRoot 'New-CampaignRoot.ps1') -Parent $Parent -Label 'absentws' *>&1
Write-Check 'a second campaign root was created for the absent case' (
    $LASTEXITCODE -eq 0
) "exit $LASTEXITCODE"
$absentRoots = @($absentRootLine | Where-Object { $_ -is [string] -and $_ -match '^WP03-CAMPAIGN-ROOT=' })
$absentRoot = ''
if ($absentRoots.Count -eq 1) {
    $absentRoot = ([string]$absentRoots[0]).Substring('WP03-CAMPAIGN-ROOT='.Length).Trim()
}
Write-Check 'the absent-case root is unambiguous' ($absentRoots.Count -eq 1) "$($absentRoots.Count) root lines"
Stop-IfFailed 'absent-workspace root creation'

$absentPrepare = & (Join-Path $PSScriptRoot 'Prepare-Candidate.ps1') `
    -CandidateCommit $CandidateCommit -CampaignRoot $absentRoot -VerifyExistingArtifacts *>&1
Write-Check 'the absent-case root is prepared' ($LASTEXITCODE -eq 0) (
    ($absentPrepare | ForEach-Object { [string]$_ }) -join "`n")
Stop-IfFailed 'absent-case preparation'

$absentLayout = Get-CampaignLayout -CampaignRoot $absentRoot
$absentWorkspace = Join-Path $absentLayout.Project $script:CampaignWorkspaceName
Write-Check 'no workspace exists before the absent-case staging' (
    -not (Test-Path -LiteralPath $absentWorkspace)
) $absentWorkspace

$absentOutput = & (Join-Path $PSScriptRoot 'Prepare-VSCodeCampaign.ps1') `
    -CampaignRoot $absentRoot -VSCodeExe $vscodeExe -VsixPath $vsixForStaging `
    -RecordedVSCodeSha256 $vscodeSha256 *>&1
Write-Check 'staging with no workspace exits 0' ($LASTEXITCODE -eq 0) (
    ($absentOutput | ForEach-Object { [string]$_ }) -join "`n")
Stop-IfFailed 'staging with an absent workspace'

Write-Check 'staging did not create the workspace' (
    -not (Test-Path -LiteralPath $absentWorkspace)
) 'the launch stage creates it; preparation records the absence'
$absentRecordPath = Join-Path $absentLayout.Root 'preparation.json'
if (Test-Path -LiteralPath $absentRecordPath -PathType Leaf) {
    $absentRecord = Read-JsonFile $absentRecordPath
    Write-Check 'the record says the workspace was absent' (
        [string]$absentRecord.workspace.state -eq 'absent'
    ) ([string]$absentRecord.workspace.state)
    Write-Check 'the absent record still carries the accepted canonical identity' (
        [string]$absentRecord.preparedRecord.canonicalSha256 -eq $script:ApprovedCanonicalSha256
    ) ([string]$absentRecord.preparedRecord.canonicalSha256)
}
else {
    Write-Check 'the absent case wrote a record' $false $absentRecordPath
}

Stop-IfFailed 'absent-workspace preparation record checks'
Invoke-C1PreflightCheck -Layout $absentLayout -Name 'real preflight consumes the absent-workspace preparation record'
Stop-IfFailed 'absent-workspace preflight'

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

# Get-CampaignLayout returns [pscustomobject]. Declaring this parameter as
# IDictionary did not merely weaken the check -- PSCustomObject does not convert
# to IDictionary, so the call failed at parameter binding and no case ever ran.
# The parameter is typed to the actual producer representation.
function Invoke-StagingExpecting {
    param(
        [Parameter(Mandatory = $true)][psobject]$Layout,
        [string]$Because,
        [string]$MustMatch,
        [string]$Fixture = '',
        [scriptblock]$Mutate = $null,
        [hashtable]$Options = @{}
    )
    if ($Mutate) { & $Mutate $Layout }

    # Snapshot after the mutation and before staging: whatever this case put in
    # place is the baseline the refusal must preserve.
    $stateBefore = Get-StagingState -Layout $Layout

    $output = & (Join-Path $PSScriptRoot 'Prepare-VSCodeCampaign.ps1') `
        -CampaignRoot $Layout.Root -VSCodeExe $vscodeExe -VsixPath $vsixForStaging `
        -RecordedVSCodeSha256 $vscodeSha256 @Options *>&1
    $exitCode = $LASTEXITCODE
    $text = ($output | ForEach-Object { [string]$_ }) -join "`n"
    Write-Check $Because (
        $exitCode -ne 0 -and $text -match $MustMatch
    ) "exit $exitCode; expected a match for '$MustMatch'`n$text"

    # The refusal must not be accompanied by a partial write.
    #
    # This is a before/after comparison rather than an assertion that these paths
    # are absent. Some cases deliberately put something there -- a directory
    # occupying the archive destination, a prior preparation.json -- and the
    # requirement is that the refusal left it exactly as it was, not that the
    # path is free. Asserting absence would fail those cases for being correct.
    $stateAfter = Get-StagingState -Layout $Layout
    Write-Check "$Because - the refusal wrote nothing" (
        $stateAfter -ceq $stateBefore
    ) "before: $stateBefore`nafter:  $stateAfter"

    # And a path supplied by the caller must survive the refusal intact.
    if ($Fixture) {
        Write-Check "$Because - the refused fixture is preserved" (
            Test-Path -LiteralPath $Fixture
        ) $Fixture
    }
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

# --- both real launch records, exercised separately ----------------------
# Production refuses either one. Testing only session.json would leave the
# launch-contract.json branch unexercised, and a regression there is a root that
# can be staged twice.
foreach ($launchRecord in @('session.json', 'launch-contract.json')) {
    $launchLabel = 'neglassed-' + ($launchRecord -replace '[^a-z]', '')
    $launchedLayout = New-GenuineRoot -Label $launchLabel
    $launchPath = Join-Path $launchedLayout.Evidence $launchRecord
    Invoke-StagingExpecting -Layout $launchedLayout `
        -Because "a root carrying $launchRecord is refused as already launched" `
        -MustMatch 'already been launched' `
        -Fixture $launchPath `
        -Mutate {
            param($Layout)
            [System.IO.File]::WriteAllText($launchPath, '{"schema":"probe"}',
                (New-Object System.Text.UTF8Encoding($false)))
        }
    Write-Check "the refused $launchRecord is preserved byte for byte" (
        (Test-Path -LiteralPath $launchPath -PathType Leaf) -and
        ((Get-Content -LiteralPath $launchPath -Raw) -eq '{"schema":"probe"}')
    ) $launchPath
}

# --- a prior preparation record ------------------------------------------
$priorLayout = New-GenuineRoot -Label 'negprior'
$priorRecord = Join-Path $priorLayout.Root 'preparation.json'
Invoke-StagingExpecting -Layout $priorLayout `
    -Because 'a root already carrying preparation.json is refused as staged' `
    -MustMatch 'already been staged' `
    -Fixture $priorRecord `
    -Mutate {
        param($Layout)
        [System.IO.File]::WriteAllText((Join-Path $Layout.Root 'preparation.json'), '{"schema":"prior"}',
            (New-Object System.Text.UTF8Encoding($false)))
    }
Write-Check 'the prior preparation record is preserved unmodified' (
    (Get-Content -LiteralPath $priorRecord -Raw) -eq '{"schema":"prior"}'
) 'staging must not repair or overwrite an earlier attempt'

# --- an evidence directory that is missing altogether --------------------
# Built with the correct marker and the layout directories that must exist, and
# with evidence absent from the start. Creating evidence and then deleting it
# would exercise nothing this stage does, and no campaign script deletes.
$noEvidenceRoot = Join-Path $Parent ('AETHER-Phase2-MetadataOnly-noevidence-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $noEvidenceRoot -ErrorAction Stop | Out-Null
foreach ($required in @('project', 'storage')) {
    New-Item -ItemType Directory -Path (Join-Path $noEvidenceRoot $required) -ErrorAction Stop | Out-Null
}
Write-Check 'the no-evidence fixture has the marker and layout but no evidence' (
    (Split-Path -Leaf $noEvidenceRoot) -like 'AETHER-Phase2-MetadataOnly-*' -and
    (Test-Path -LiteralPath (Join-Path $noEvidenceRoot 'project') -PathType Container) -and
    (Test-Path -LiteralPath (Join-Path $noEvidenceRoot 'storage') -PathType Container) -and
    -not (Test-Path -LiteralPath (Join-Path $noEvidenceRoot 'evidence'))
) $noEvidenceRoot

$noEvidenceDirsBefore = @(Get-ChildItem -LiteralPath $noEvidenceRoot -Directory).Count
$noEvidenceOutput = & (Join-Path $PSScriptRoot 'Prepare-VSCodeCampaign.ps1') `
    -CampaignRoot $noEvidenceRoot -VSCodeExe $vscodeExe -VsixPath $vsixForStaging `
    -RecordedVSCodeSha256 $vscodeSha256 *>&1
Write-Check 'a campaign root with no evidence directory is refused for that reason' (
    $LASTEXITCODE -ne 0 -and
    ((($noEvidenceOutput | ForEach-Object { [string]$_ }) -join "`n") -match 'no evidence directory')
) "exit $LASTEXITCODE"
Write-Check 'the no-evidence refusal created nothing' (
    @(Get-ChildItem -LiteralPath $noEvidenceRoot -Directory).Count -eq $noEvidenceDirsBefore -and
    -not (Test-Path -LiteralPath (Join-Path $noEvidenceRoot 'vscode-extensions'))
) "$noEvidenceDirsBefore directories before and after; no vscode-extensions"
Write-Check 'the no-evidence fixture is preserved' (
    (Test-Path -LiteralPath (Join-Path $noEvidenceRoot 'project') -PathType Container) -and
    (Test-Path -LiteralPath (Join-Path $noEvidenceRoot 'storage') -PathType Container)
) $noEvidenceRoot

# --- an object occupying the staged archive destination ------------------
# A directory where the archive must go. Production must refuse before creating
# the extension directory or copying anything.
$occupadoLayout = New-GenuineRoot -Label 'negoccupied'
$occupiedTarget = Join-Path $occupadoLayout.VSCodeExt (Split-Path -Leaf $vsixForStaging)
Invoke-StagingExpecting -Layout $occupadoLayout `
    -Because 'a directory occupying the staged archive path is refused' `
    -MustMatch 'already holds a staged archive' `
    -Fixture $occupiedTarget `
    -Mutate {
        param($Layout)
        New-Item -ItemType Directory -Path $Layout.VSCodeExt -ErrorAction Stop | Out-Null
        New-Item -ItemType Directory -Path (Join-Path $Layout.VSCodeExt (Split-Path -Leaf $vsixForStaging)) -ErrorAction Stop | Out-Null
    }
Write-Check 'the occupying directory still holds no archive' (
    (Test-Path -LiteralPath $occupiedTarget -PathType Container) -and
    @(Get-ChildItem -LiteralPath $occupiedTarget -Force).Count -eq 0
) $occupiedTarget

# --- a file where a required directory must go --------------------------
$blockedLayout = New-GenuineRoot -Label 'negblocked'
$blockedPath = Join-Path $blockedLayout.Root 'vscode-user-data'
Invoke-StagingExpecting -Layout $blockedLayout `
    -Because 'a file occupying a required directory path is refused' `
    -MustMatch 'a file occupies a path this stage must use as a directory' `
    -Fixture $blockedPath `
    -Mutate {
        param($Layout)
        [System.IO.File]::WriteAllText((Join-Path $Layout.Root 'vscode-user-data'), 'not a directory',
            (New-Object System.Text.UTF8Encoding($false)))
    }
Write-Check 'the blocking file is preserved' (
    (Test-Path -LiteralPath $blockedPath -PathType Leaf) -and
    ((Get-Content -LiteralPath $blockedPath -Raw) -eq 'not a directory')
) $blockedPath

# --- a workspace holding a non-permitted file ---------------------------
$execLayout = New-GenuineRoot -Label 'negexec'
$execFile = Join-Path (Join-Path $execLayout.Project $script:CampaignWorkspaceName) 'wp03-synthetic-not-a-real-binary.exe'
Invoke-StagingExpecting -Layout $execLayout `
    -Because 'a non-permitted workspace file is refused for that reason' `
    -MustMatch 'not permitted' `
    -Mutate {
        param($Layout)
        $workspace = Join-Path $Layout.Project $script:CampaignWorkspaceName
        if (-not (Test-Path -LiteralPath $workspace -PathType Container)) {
            New-Item -ItemType Directory -Path $workspace -ErrorAction Stop | Out-Null
        }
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
$junctionWorkspace = Split-Path -Parent $junctionPath
if (-not (Test-Path -LiteralPath $junctionWorkspace -PathType Container)) {
    New-Item -ItemType Directory -Path $junctionWorkspace -ErrorAction Stop | Out-Null
}
$junctionCreated = $false
try {
    New-Item -ItemType Junction -Path $junctionPath -Target $reparseLayout.Evidence -ErrorAction Stop | Out-Null
    $junctionCreated = $true
}
catch {
    Write-Host '  SKIP  a reparse descendant could not be created on this host' -ForegroundColor Yellow
}
if ($junctionCreated) {
    Invoke-StagingExpecting -Layout $reparseLayout `
        -Because 'a reparse descendant in the workspace is refused before descent' -MustMatch 'reparse point' -Fixture $junctionPath
}

$settingsLayout = New-GenuineRoot -Label 'negsettings'
Invoke-StagingExpecting -Layout $settingsLayout -Because 'existing settings are refused before staging' -MustMatch 'overwrite existing campaign settings.json' `
    -Mutate {
        param($Layout)
        $user = Join-Path $Layout.VSCodeData 'User'
        [void][System.IO.Directory]::CreateDirectory($user)
        [System.IO.File]::WriteAllText((Join-Path $user 'settings.json'), '{}')
    }

$longDescendantLayout = New-GenuineRoot -Label 'negdescendant'
Invoke-StagingExpecting -Layout $longDescendantLayout -Because 'the path budget checks existing descendants' -MustMatch 'descendant exceeds path budget' `
    -Mutate {
        param($Layout)
        New-Item -ItemType Directory -Path $Layout.VSCodeSharedData -ErrorAction Stop | Out-Null
        $name = 'x' * (221 - $Layout.VSCodeSharedData.Length - 1)
        [System.IO.File]::WriteAllText((Join-Path $Layout.VSCodeSharedData $name), 'over budget')
    }

$ordinaryLayout = New-GenuineRoot -Label 'negordinary'
Invoke-StagingExpecting -Layout $ordinaryLayout -Because 'an invalid ordinary-state override is refused before staging' `
    -MustMatch 'Exactly three ordinary VS Code state targets' -Options @{ OrdinaryStateTargets = @() }

# Change only disposable staged bytes in a separate test root, never the repo
# artifact or a successful integration root. Re-pinning the edited record and
# its internal file hash must still fail the independently approved identity.
$tamperedLayout = New-GenuineRoot -Label 'negarchive'
$tamperedStageOutput = & (Join-Path $PSScriptRoot 'Prepare-VSCodeCampaign.ps1') `
    -CampaignRoot $tamperedLayout.Root -VSCodeExe $vscodeExe -VsixPath $vsixForStaging `
    -RecordedVSCodeSha256 $vscodeSha256 *>&1
Write-Check 'staging succeeded before testing staged archive tampering' ($LASTEXITCODE -eq 0) ($tamperedStageOutput -join "`n")
Stop-IfFailed 'archive tampering prerequisite'
$tamperedPaths = Get-VSCodeCampaignPaths -Layout $tamperedLayout
$tamperedRecord = Read-JsonFile $tamperedPaths.Preparation
[System.IO.File]::AppendAllText($tamperedPaths.StagedVsix, 'WP03-C1 tamper probe')
$tamperedRecord.vsix.sha256 = Get-Sha256 -Path $tamperedPaths.StagedVsix
[System.IO.File]::WriteAllText($tamperedPaths.Preparation, (ConvertTo-Json -InputObject $tamperedRecord -Depth 8))
Invoke-C1PreflightCheck -Layout $tamperedLayout -Name 'a staged archive matching its edited record still fails the approved pin' `
    -MustRefuse 'Staged VSIX does not match the independently approved archive SHA-256'

# --- Every source artifact is unchanged ------------------------------------
Write-Host ''
Write-Host '6. Source artifacts' -ForegroundColor White
foreach ($name in $requiredArtifacts.Keys) {
    $nowHash = Get-Sha256 -Path (Join-Path $repo $requiredArtifacts[$name])
    Write-Check "the source artifact '$name' is unchanged" (
        $nowHash -eq $sourceHashesBefore[$name]
    ) "before $($sourceHashesBefore[$name]); now $nowHash"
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
