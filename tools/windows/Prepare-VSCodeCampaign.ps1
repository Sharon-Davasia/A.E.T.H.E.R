<#
.SYNOPSIS
    Prepare (never launch) the VS Code metadata-only acceptance campaign.

.DESCRIPTION
    Adopt a fresh metadata-only root already prepared by Prepare-Candidate.ps1.
    Verify the checkout and artifacts, observe the ordinary VS Code state and
    synthetic workspace, and stage the approved VSIX and isolated settings.
    A successful run means PREPARED / NOT AUTHORIZED / NOT RUN.

.PARAMETER RecordedVSCodeSha256
    The owner's independently reviewed Code.exe digest. When omitted, the
    preparation record describes the observed executable without verifying it
    against an independent expectation.

.PARAMETER OrdinaryStateTargets
    Test-only override. The resulting record is explicitly non-operational.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$VSCodeExe,
    [string]$RecordedVSCodeSha256,
    [Parameter(Mandatory = $true)][string]$VsixPath,
    [Parameter(Mandatory = $true)][string]$CampaignRoot,
    [hashtable[]]$OrdinaryStateTargets
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

. (Join-Path $PSScriptRoot 'Wp03AcceptanceCommon.ps1')

$exitBlocked = 36
$nonOperational = $PSBoundParameters.ContainsKey('OrdinaryStateTargets')

Write-Banner 'WP03-C1 VS Code metadata-only campaign - PREPARATION ONLY'

# Everything through serialization is read-only. A failed precondition leaves
# the campaign as it was found, including any existing workspace or evidence.
try {
    Assert-Wp03OutsideUserProfile $CampaignRoot
    $null = Test-CampaignPathBudget -CampaignRoot $CampaignRoot
    $layout = Get-CampaignLayout -CampaignRoot $CampaignRoot
    $paths = Get-VSCodeCampaignPaths -Layout $layout
    if ((Get-Wp03PathKind $layout.Evidence) -ne 'directory') { throw "The campaign root has no evidence directory: $($layout.Evidence)" }
    if ((Get-Wp03PathKind $paths.Retired) -ne 'absent') { throw "Refusing reuse of retired campaign: $CampaignRoot" }
    if ((Get-Wp03PathKind $paths.Preparation) -ne 'absent') { throw "This root has already been staged: $($paths.Preparation)" }
    foreach ($launchRecord in @($paths.Session, $paths.LaunchContract)) {
        if ((Get-Wp03PathKind $launchRecord) -ne 'absent') { throw "This root has already been launched: $launchRecord" }
    }

    $stageDirectories = @($layout.VSCodeData, $layout.VSCodeExt, $layout.VSCodeSharedData, $paths.User)
    $missingDirectories = @(
        foreach ($directory in $stageDirectories) {
            $kind = Get-Wp03PathKind $directory
            if ($kind -eq 'file') { throw "A file occupies a path this stage must use as a directory: $directory" }
            if ($kind -eq 'absent') { $directory }
        }
    )
    if ((Get-Wp03PathKind $paths.StagedVsix) -ne 'absent') {
        throw "The extension directory already holds a staged archive: $($paths.StagedVsix)"
    }
    if ((Get-Wp03PathKind $paths.Settings) -ne 'absent') {
        throw "Refusing to overwrite existing campaign settings.json: $($paths.Settings)"
    }
    $workspaceState = Get-VSCodeWorkspaceState -Path $paths.Workspace

    Assert-Wp03CanonicalPath $VSCodeExe
    if ((Test-Wp03PathWithin -Parent (Join-Path $env:USERPROFILE '.vscode') -Child $VSCodeExe) -or
        (Test-Wp03PathWithin -Parent $CampaignRoot -Child $VSCodeExe)) {
        throw 'Code.exe cannot be inside the campaign or the owner regular VS Code profile.'
    }
    $cliInfo = Resolve-VSCodeCliEntryPoint -VSCodeExePath $VSCodeExe
    $exeHash = $cliInfo.VSCodeExeSha256
    $reviewedExeHash = $null
    if ($PSBoundParameters.ContainsKey('RecordedVSCodeSha256')) {
        if (-not (Test-Wp03HexDigest $RecordedVSCodeSha256) -or $exeHash -ne $RecordedVSCodeSha256) {
            throw 'The executable does not match the reviewed hash.'
        }
        $reviewedExeHash = $RecordedVSCodeSha256.ToLowerInvariant()
    }

    $repo = Get-RepoRoot -ScriptRoot $PSScriptRoot
    $preparedRecordPath = $paths.Artifacts
    if ((Get-Wp03PathKind $preparedRecordPath) -ne 'file') { throw "No prepared artifact record: $preparedRecordPath" }
    $preparedRecordHash = Get-Sha256 -Path $preparedRecordPath
    $prepared = Read-Wp03PreparedArtifactRecord -Path $preparedRecordPath -ExpectedSha256 $preparedRecordHash
    $liveCandidate = (Invoke-Checked -FilePath 'git' -Arguments @('-C', $repo, 'rev-parse', 'HEAD')).Trim()
    if ($prepared.candidateCommit -ne $liveCandidate) {
        throw 'The prepared artifact record names a different candidate than this checkout.'
    }
    $statusArgs = @('--no-optional-locks', '-c', 'core.fsmonitor=false', '-C', $repo, 'status', '--porcelain', '--untracked-files=normal')
    if ((Invoke-Checked -FilePath 'git' -Arguments $statusArgs).Trim()) { throw 'The candidate checkout is not clean.' }

    $preparedCanonical = $prepared.artifacts.'extension/vsix/canonical'
    $preparedInventoryFileHash = $prepared.artifacts.'extension/vsix/inventory'
    if ($preparedCanonical -ne $script:ApprovedCanonicalSha256) {
        throw "The prepared record's canonical digest is not the accepted identity."
    }
    foreach ($key in $script:Wp03ArtifactPaths.Keys) {
        $full = Join-Path $repo $script:Wp03ArtifactPaths[$key]
        $recorded = $prepared.artifacts.$key
        if ((Get-Wp03PathKind $full) -ne 'file' -or (Get-Sha256 -Path $full) -ne $recorded) {
            throw "The artifact '$key' on disk is not the one preparation recorded: $full"
        }
    }

    foreach ($name in $script:Wp03LockfilePaths) {
        $full = Join-Path $repo $name
        $recorded = $prepared.lockfiles.$name
        if ((Get-Wp03PathKind $full) -ne 'file' -or (Get-Sha256 -Path $full) -ne $recorded) {
            throw "The lockfile '$name' on disk is not the one preparation recorded."
        }
    }

    if ((Get-Wp03PathKind $VsixPath) -ne 'file' -or (Test-Wp03PathWithin -Parent $CampaignRoot -Child $VsixPath)) {
        throw 'The input VSIX must be a canonical file outside the campaign root.'
    }
    $vsixHash = Get-Sha256 -Path $VsixPath
    if ($vsixHash -ne $script:ApprovedCanonicalSha256) { throw 'The input VSIX is not the approved artifact.' }
    $generatedInventoryPath = Join-Path $repo $script:GeneratedVSixInventory
    $referenceInventoryPath = Join-Path $repo 'docs\engineering\WP03_VSIX_REFERENCE_INVENTORY.json'
    foreach ($inventory in @($generatedInventoryPath, $referenceInventoryPath)) {
        if ((Get-Wp03PathKind $inventory) -ne 'file') { throw "VSIX inventory is missing: $inventory" }
        $inventoryPin = @{}
        if ($inventory -eq $generatedInventoryPath) { $inventoryPin.ExpectedInventoryFileSha256 = $preparedInventoryFileHash }
        $verification = Test-ArtifactIdentity -ArchivePath $VsixPath -InventoryPath $inventory `
            -ExpectedCanonicalSha256 $script:ApprovedCanonicalSha256 `
            -ExpectedInventorySha256 $script:ApprovedInventorySha256 `
            -ExpectedEntryCount $script:ApprovedEntryCount -RepositoryRoot $repo @inventoryPin
        if (-not $verification.Ok) { throw "VSIX verification failed for ${inventory}: $($verification.Failure)" }
    }

    $ordinaryTargets = @(Get-OrdinaryVSCodeStateTargets)
    Assert-Wp03SeparateOrdinaryState -CampaignRoot $CampaignRoot -Targets $ordinaryTargets
    if ($nonOperational) { $ordinaryTargets = @(Get-OrdinaryVSCodeStateTargets -Targets $OrdinaryStateTargets) }
    Assert-Wp03SeparateOrdinaryState -CampaignRoot $CampaignRoot -Targets $ordinaryTargets
    $ordinaryStateBaseline = Get-OrdinaryVSCodeStateFingerprint -Targets $ordinaryTargets
    $null = ConvertTo-ValidatedOrdinaryState $ordinaryStateBaseline 'Captured ordinary VS Code state'

    $dirty = (Invoke-Checked -FilePath 'git' -Arguments $statusArgs).Trim()
    $candidateNow = (Invoke-Checked -FilePath 'git' -Arguments @('-C', $repo, 'rev-parse', 'HEAD')).Trim()
    if ($dirty.Length -ne 0 -or $candidateNow -ne $liveCandidate) { throw 'The reviewed checkout is no longer clean and on this candidate.' }

    $settingsJson = Get-VSCodeCampaignSettings | ConvertTo-Json -Depth 4
    $record = [ordered]@{
        schema = 'wp03-vscode-prep/2'
        status = 'PREPARED-NOT-AUTHORIZED-NOT-RUN'
        preparedAtUtc = [DateTime]::UtcNow.ToString('o')
        root = $layout.Root
        nonOperationalTestFixture = $nonOperational
        vscode = [ordered]@{
            executable = $VSCodeExe
            sha256 = $exeHash
            reviewedSha256 = $reviewedExeHash
            hashWasVerified = $null -ne $reviewedExeHash
            userDataDir = $layout.VSCodeData
            extensionsDir = $layout.VSCodeExt
            sharedDataDir = $layout.VSCodeSharedData
            profileIsRegular = $false
        }
        vsix = [ordered]@{ staged = $paths.StagedVsix; sha256 = $vsixHash; isCanonical = $true }
        workspace = $workspaceState
        preparedRecord = [ordered]@{
            path = $preparedRecordPath
            sha256 = $preparedRecordHash
            schema = $prepared.schema
            candidateCommit = $prepared.candidateCommit
            canonicalSha256 = $preparedCanonical
            inventoryFileSha256 = $preparedInventoryFileHash
            inventoryContentSha256 = $script:ApprovedInventorySha256
            entryCount = $script:ApprovedEntryCount
        }
        isolation = [ordered]@{ ownerProfileUntouched = $true }
        launchRequirements = @('separate review and explicit owner authorization', 'independently reviewed executable, CLI and launch-contract digests')
        notProven = @('extension installation or load', 'pairing or observation', 'backend workspace acceptance', 'native shutdown')
        cliEntryPoint = $cliInfo
        ordinaryStateBaseline = $ordinaryStateBaseline
        settingsPath = $paths.Settings
        settingsSha256 = Get-StringSha256 -Text $settingsJson
    }
    $recordJson = $record | ConvertTo-Json -Depth 8
    $recordBytes = [System.Text.UTF8Encoding]::new($false, $true).GetBytes($recordJson)
    if ($recordBytes.Length -gt 8MB) { throw 'Preparation record exceeds the evidence size budget.' }
    $settingsBytes = [System.Text.Encoding]::UTF8.GetBytes($settingsJson)
} catch {
    Write-Fail $_.Exception.Message
    exit $exitBlocked
}

# Apply the validated plan. Reserving preparation.json exclusively also keeps
# concurrent staging attempts from both writing. A failed write leaves this
# root single-use and without a valid record, so it cannot pass preflight.
try {
    $recordStream = [System.IO.File]::Open($paths.Preparation, 'CreateNew', 'Write', 'None')
    try {
        foreach ($directory in $missingDirectories) { [void][System.IO.Directory]::CreateDirectory($directory) }
        [System.IO.File]::Copy($VsixPath, $paths.StagedVsix, $false)
        $installedHash = Get-Sha256 -Path $paths.StagedVsix
        if ($installedHash -ne $vsixHash) { throw 'The archive copy does not match the verified source.' }

        $settingsStream = [System.IO.File]::Open($paths.Settings, 'CreateNew', 'Write', 'None')
        try {
            $settingsStream.Write($settingsBytes, 0, $settingsBytes.Length)
        } finally { $settingsStream.Dispose() }

        $recordStream.Write($recordBytes, 0, $recordBytes.Length)
    } finally { $recordStream.Dispose() }
} catch {
    Write-Fail "Staging I/O failed; use a fresh campaign root: $($_.Exception.Message)"
    exit $exitBlocked
}

Write-Step "preparation record: $($paths.Preparation)"
Write-Banner 'RESULT: PREPARED / NOT AUTHORIZED / NOT RUN'
if ($nonOperational) { Write-Observed 'This is a non-operational test fixture.' }
Write-Observed 'No application was launched. No extension was installed into any profile.'
exit 0
