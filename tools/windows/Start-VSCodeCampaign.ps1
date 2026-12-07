<#
.SYNOPSIS
    Read-only WP03-C1 preflight for the VS Code metadata-only campaign.

.DESCRIPTION
    -PreflightOnly checks the prepared state before a session exists, or binds
    the original Start-IsolatedSession.ps1 launch contract when its independently
    reviewed SHA-256 is supplied. Install and GUI requests are blocked in C1
    even when all evidence and identity checks pass.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$PreparationRecordPath,
    [Parameter(Mandatory)][string]$ExpectedPreparationRecordSha256,
    [Parameter(Mandatory)][string]$ExpectedCandidateCommit,
    [string]$ExpectedVSCodeSha256,
    [string]$ExpectedCodeCmdSha256,
    [string]$ExpectedCliJsSha256,
    [string]$ExpectedLaunchContractSha256,
    [switch]$PreflightOnly,
    [switch]$InstallExtension,
    [switch]$LaunchGui,
    [switch]$AuthorizeGuiLaunch,
    [hashtable[]]$OrdinaryStateTargets,
    # Retain parameter binding for existing callers while installation is closed.
    [int]$InstallTimeoutSeconds = 90
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'

. "$PSScriptRoot\Wp03AcceptanceCommon.ps1"

$modeCount = @(@($PreflightOnly, $InstallExtension, $LaunchGui) | Where-Object { $_ }).Count
if ($modeCount -ne 1) { throw 'Specify exactly one of -PreflightOnly, -InstallExtension, or -LaunchGui.' }
$hasTestTargets = $PSBoundParameters.ContainsKey('OrdinaryStateTargets')
if (-not $PreflightOnly -and $hasTestTargets) { throw 'OrdinaryStateTargets is permitted only with -PreflightOnly.' }
if ($LaunchGui -and -not $AuthorizeGuiLaunch) { throw 'GUI launch requires explicit -AuthorizeGuiLaunch.' }
if (-not (Test-Wp03HexDigest $ExpectedPreparationRecordSha256) -or -not (Test-Wp03HexDigest $ExpectedCandidateCommit -Length 40)) {
    throw 'A full expected preparation record SHA-256 and candidate commit are required.'
}

Assert-Wp03CanonicalPath $PreparationRecordPath
$campaignRoot = [System.IO.Path]::GetDirectoryName($PreparationRecordPath)
Assert-Wp03OutsideUserProfile $campaignRoot
$null = Test-CampaignPathBudget -CampaignRoot $campaignRoot
$layout = Get-CampaignLayout -CampaignRoot $campaignRoot
$paths = Get-VSCodeCampaignPaths -Layout $layout
if (-not [string]::Equals($PreparationRecordPath, $paths.Preparation, [StringComparison]::OrdinalIgnoreCase)) {
    throw 'Preparation record is not at its canonical location (<CampaignRoot>\preparation.json).'
}
if ((Get-Wp03PathKind $paths.Retired) -ne 'absent') { throw "Refusing reuse of retired campaign: $campaignRoot" }
$record = Read-Wp03JsonEvidence -Path $paths.Preparation -Label 'Preparation record' -ExpectedSha256 $ExpectedPreparationRecordSha256
$schema = $record.PSObject.Properties['schema']
if ($null -eq $schema -or $schema.Value -isnot [string] -or -not $schema.Value.Equals('wp03-vscode-prep/2')) {
    throw 'Unsupported preparation record schema; expected wp03-vscode-prep/2.'
}
Assert-Wp03ObjectFields $record 'Preparation record' @('schema', 'status', 'preparedAtUtc', 'root', 'nonOperationalTestFixture',
    'preparedRecord', 'vscode', 'vsix', 'workspace', 'cliEntryPoint', 'ordinaryStateBaseline', 'settingsPath', 'settingsSha256',
    'isolation', 'launchRequirements', 'notProven')
if ($record.status -isnot [string] -or -not $record.status.Equals('PREPARED-NOT-AUTHORIZED-NOT-RUN') -or
    $record.preparedAtUtc -isnot [string] -or $record.nonOperationalTestFixture -isnot [bool] -or
    $record.root -isnot [string] -or -not [string]::Equals($record.root, $layout.Root, [StringComparison]::OrdinalIgnoreCase)) {
    throw 'Invalid preparation record status, campaign root or fixture marker.'
}
$preparedAt = [DateTime]::MinValue
if (-not [DateTime]::TryParseExact($record.preparedAtUtc, 'o', [Globalization.CultureInfo]::InvariantCulture,
        [Globalization.DateTimeStyles]::RoundtripKind, [ref]$preparedAt) -or $preparedAt.Kind -ne 'Utc') {
    throw 'Invalid preparation UTC timestamp.'
}
if ($record.nonOperationalTestFixture -and -not $PreflightOnly) {
    throw 'Non-operational test fixture cannot be used for operational installation or GUI launch.'
}
if ($record.nonOperationalTestFixture -ne $hasTestTargets) {
    throw 'Only a marked non-operational test fixture may be checked with explicit OrdinaryStateTargets, and it requires them.'
}
Assert-Wp03ObjectFields $record.preparedRecord 'Prepared artifact identity' @('path', 'sha256', 'schema', 'candidateCommit',
    'canonicalSha256', 'inventoryFileSha256', 'inventoryContentSha256', 'entryCount')
if (-not (Test-Wp03HexDigest $record.preparedRecord.candidateCommit -Length 40) -or
    $record.preparedRecord.candidateCommit -ne $ExpectedCandidateCommit) {
    throw 'Candidate commit mismatch in preparation record.'
}

$reviewedPins = [ordered]@{
    ExpectedVSCodeSha256 = 'VSCodeExeSha256'
    ExpectedCodeCmdSha256 = 'CodeCmdSha256'
    ExpectedCliJsSha256 = 'CliJsSha256'
}
foreach ($parameter in $reviewedPins.Keys) {
    if ($PreflightOnly -and -not $PSBoundParameters.ContainsKey($parameter)) { continue }
    if (-not (Test-Wp03HexDigest $PSBoundParameters[$parameter])) { throw "An independently reviewed -$parameter is required." }
}
$checkLaunchContract = $PSBoundParameters.ContainsKey('ExpectedLaunchContractSha256')
if ($checkLaunchContract -or -not $PreflightOnly -or (Get-Wp03PathKind $paths.LaunchContract) -ne 'absent' -or
    (Get-Wp03PathKind $paths.Session) -ne 'absent') {
    if (-not (Test-Wp03HexDigest $ExpectedLaunchContractSha256)) {
        throw 'An independently reviewed -ExpectedLaunchContractSha256 is required for an existing session or an operational request.'
    }
    $checkLaunchContract = $true
}

$repo = Get-RepoRoot -ScriptRoot $PSScriptRoot
$actualHead = (Invoke-Checked -FilePath 'git' -Arguments @('-C', $repo, 'rev-parse', 'HEAD')).Trim()
if ($actualHead -ne $ExpectedCandidateCommit) { throw "Executing repository HEAD ($actualHead) does not match ExpectedCandidateCommit." }
$dirty = (Invoke-Checked -FilePath 'git' -Arguments @('--no-optional-locks', '-c', 'core.fsmonitor=false', '-C', $repo,
    'status', '--porcelain', '--untracked-files=normal')).Trim()
if ($dirty.Length -ne 0) { throw 'Executing repository checkout is not clean; refusing to proceed.' }

foreach ($directory in @($layout.Evidence, $layout.VSCodeData, $layout.VSCodeExt, $layout.VSCodeSharedData, $paths.User)) {
    if ((Get-Wp03PathKind $directory) -ne 'directory') { throw "Required campaign directory is missing: $directory" }
}
Assert-Wp03ObjectFields $record.isolation 'Preparation isolation' @('ownerProfileUntouched')
if ($record.isolation.ownerProfileUntouched -isnot [bool] -or -not $record.isolation.ownerProfileUntouched) {
    throw 'The preparation record does not describe an isolated profile.'
}
foreach ($field in @('launchRequirements', 'notProven')) {
    if ($record.$field -isnot [array] -or $record.$field.Length -eq 0) { throw "Invalid preparation field: $field" }
    foreach ($entry in $record.$field) {
        if ($entry -isnot [string] -or [string]::IsNullOrWhiteSpace($entry)) { throw "Invalid entry in preparation field: $field" }
    }
}

Assert-Wp03ObjectFields $record.vscode 'Prepared VS Code identity' @('executable', 'sha256', 'reviewedSha256', 'hashWasVerified',
    'userDataDir', 'extensionsDir', 'sharedDataDir', 'profileIsRegular')
$expectedDirectories = @{ userDataDir = $layout.VSCodeData; extensionsDir = $layout.VSCodeExt; sharedDataDir = $layout.VSCodeSharedData }
foreach ($field in $expectedDirectories.Keys) {
    if ($record.vscode.$field -isnot [string] -or
        -not [string]::Equals($record.vscode.$field, $expectedDirectories[$field], [StringComparison]::OrdinalIgnoreCase)) {
        throw "Profile mismatch in prepared $field."
    }
}
if ($record.vscode.profileIsRegular -isnot [bool] -or $record.vscode.profileIsRegular -or
    $record.vscode.hashWasVerified -isnot [bool] -or -not (Test-Wp03HexDigest $record.vscode.sha256) -or
    ($record.vscode.hashWasVerified -and (-not (Test-Wp03HexDigest $record.vscode.reviewedSha256) -or
        $record.vscode.reviewedSha256 -ne $record.vscode.sha256)) -or
    (-not $record.vscode.hashWasVerified -and $null -ne $record.vscode.reviewedSha256)) {
    throw 'Invalid prepared executable identity or profile flags.'
}
Assert-Wp03CanonicalPath $record.vscode.executable
if ((Test-Wp03PathWithin -Parent $campaignRoot -Child $record.vscode.executable) -or
    (Test-Wp03PathWithin -Parent (Join-Path $env:USERPROFILE '.vscode') -Child $record.vscode.executable)) {
    throw 'Code.exe cannot be inside the campaign or the owner regular VS Code profile.'
}
$cli = Resolve-VSCodeCliEntryPoint -VSCodeExePath $record.vscode.executable
Assert-Wp03ObjectFields $record.cliEntryPoint 'Prepared CLI entry point' @($cli.Keys)
foreach ($field in $cli.Keys) {
    if ($record.cliEntryPoint.$field -isnot [string] -or
        -not [string]::Equals($cli[$field], $record.cliEntryPoint.$field, [StringComparison]::OrdinalIgnoreCase)) {
        throw "Executable or CLI identity mismatch: $field"
    }
}
if ($cli.VSCodeExeSha256 -ne $record.vscode.sha256) { throw 'Code.exe SHA-256 mismatch.' }
foreach ($parameter in $reviewedPins.Keys) {
    if ($PSBoundParameters.ContainsKey($parameter) -and $cli[$reviewedPins[$parameter]] -ne $PSBoundParameters[$parameter]) {
        throw "VS Code identity does not match independently reviewed -$parameter."
    }
}

if ($record.settingsPath -isnot [string] -or
    -not [string]::Equals($record.settingsPath, $paths.Settings, [StringComparison]::OrdinalIgnoreCase) -or
    -not (Test-Wp03HexDigest $record.settingsSha256)) { throw 'Invalid campaign settings path or digest.' }
$settings = Read-Wp03JsonEvidence -Path $paths.Settings -Label 'Campaign settings.json' -ExpectedSha256 $record.settingsSha256
$expectedSettings = Get-VSCodeCampaignSettings
Assert-Wp03ObjectFields $settings 'Campaign settings.json' @($expectedSettings.Keys)
foreach ($name in $expectedSettings.Keys) {
    if ($null -eq $settings.$name -or $settings.$name.GetType() -ne $expectedSettings[$name].GetType() -or
        -not $settings.$name.Equals($expectedSettings[$name])) { throw "Unsafe or invalid campaign setting: $name" }
}

$ordinaryTargets = @(Get-OrdinaryVSCodeStateTargets)
Assert-Wp03SeparateOrdinaryState -CampaignRoot $campaignRoot -Targets $ordinaryTargets
if ($hasTestTargets) { $ordinaryTargets = @(Get-OrdinaryVSCodeStateTargets -Targets $OrdinaryStateTargets) }
Assert-Wp03SeparateOrdinaryState -CampaignRoot $campaignRoot -Targets $ordinaryTargets
$null = Assert-OrdinaryVSCodeStatePreserved -Baseline $record.ordinaryStateBaseline -Targets $ordinaryTargets

$workspace = Get-VSCodeWorkspaceState -Path $paths.Workspace
if ($checkLaunchContract) {
    Assert-VSCodeLaunchContract -Layout $layout -Workspace $workspace `
        -CandidateCommit $ExpectedCandidateCommit -ExpectedSha256 $ExpectedLaunchContractSha256 `
        -NonOperationalTestFixture:$record.nonOperationalTestFixture
}
Assert-VSCodeWorkspacePreserved -Baseline $record.workspace -Current $workspace -LaunchContractVerified:$checkLaunchContract

$identity = $record.preparedRecord
if ($identity.path -isnot [string] -or -not [string]::Equals($identity.path, $paths.Artifacts, [StringComparison]::OrdinalIgnoreCase) -or
    $identity.schema -isnot [string] -or -not $identity.schema.Equals('wp03-artifacts/1') -or
    -not (Test-Wp03HexDigest $identity.sha256) -or -not (Test-Wp03HexDigest $identity.inventoryFileSha256) -or
    -not (Test-Wp03HexDigest $identity.canonicalSha256) -or $identity.canonicalSha256 -ne $script:ApprovedCanonicalSha256 -or
    -not (Test-Wp03HexDigest $identity.inventoryContentSha256) -or $identity.inventoryContentSha256 -ne $script:ApprovedInventorySha256 -or
    -not (Test-Wp03ByteCount $identity.entryCount) -or $identity.entryCount -ne $script:ApprovedEntryCount -or
    $identity.inventoryFileSha256 -eq $identity.inventoryContentSha256) {
    throw 'Invalid prepared archive or inventory identity.'
}
$artifacts = Read-Wp03PreparedArtifactRecord -Path $paths.Artifacts -ExpectedSha256 $identity.sha256
if ($artifacts.candidateCommit -ne $ExpectedCandidateCommit -or
    $artifacts.artifacts.'extension/vsix/canonical' -ne $script:ApprovedCanonicalSha256 -or
    $artifacts.artifacts.'extension/vsix/inventory' -ne $identity.inventoryFileSha256) {
    throw 'Prepared artifact record no longer binds the candidate, archive and inventory file.'
}
$inventory = Join-Path $repo $script:GeneratedVSixInventory
Assert-Wp03ObjectFields $record.vsix 'Staged VSIX identity' @('staged', 'sha256', 'isCanonical')
if ($record.vsix.staged -isnot [string] -or -not [string]::Equals($record.vsix.staged, $paths.StagedVsix, [StringComparison]::OrdinalIgnoreCase) -or
    $record.vsix.isCanonical -isnot [bool] -or -not $record.vsix.isCanonical -or -not (Test-Wp03HexDigest $record.vsix.sha256)) {
    throw 'Invalid canonical staged VSIX path or identity.'
}
if ((Get-Wp03PathKind $paths.StagedVsix) -ne 'file') { throw 'The canonical staged VSIX file is missing.' }
$stagedSha = Get-Sha256 -Path $paths.StagedVsix
if ($stagedSha -ne $record.vsix.sha256) {
    throw 'Staged VSIX SHA-256 mismatch against the preparation record.'
}
if ($stagedSha -ne $script:ApprovedCanonicalSha256) { throw 'Staged VSIX does not match the independently approved archive SHA-256.' }
$verification = Test-ArtifactIdentity -ArchivePath $paths.StagedVsix -InventoryPath $inventory `
    -ExpectedCanonicalSha256 $script:ApprovedCanonicalSha256 -ExpectedInventorySha256 $script:ApprovedInventorySha256 `
    -ExpectedEntryCount $script:ApprovedEntryCount -RepositoryRoot $repo -ExpectedInventoryFileSha256 $identity.inventoryFileSha256
if (-not $verification.Ok) { throw "Staged VSIX failed approved artifact identity: $($verification.Failure)" }

if (-not $PreflightOnly) {
    throw 'WP03-C1 blocks VSIX installation and GUI launch pending separate review and owner authorization.'
}
if ($record.nonOperationalTestFixture) {
    Write-Output "Synthetic C1 preflight passed (non-operational fixture): $campaignRoot"
} else {
    Write-Output "C1 preflight passed (preparation evidence only; install and GUI remain blocked): $campaignRoot"
}
