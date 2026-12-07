<#
.SYNOPSIS
    Preflight, isolated VSIX installation, isolated GUI startup and metadata proof.

.DESCRIPTION
    -PreflightOnly checks the prepared state before a session exists, or binds
    the original Start-IsolatedSession.ps1 launch contract when its independently
    reviewed SHA-256 is supplied. Installation and GUI startup are separate,
    single-use actions and each requires its own owner authorization.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$PreparationRecordPath,
    [Parameter(Mandatory)][string]$ExpectedPreparationRecordSha256,
    [Parameter(Mandatory)][string]$ExpectedCandidateCommit,
    [string]$ExpectedVSCodeSha256,
    [string]$ExpectedCodeCmdSha256,
    [string]$ExpectedCliJsSha256,
    [string]$ExpectedCliProcessSha256,
    [string]$ExpectedGuiSourcesSha256,
    [string]$ExpectedLaunchContractSha256,
    [string]$ExpectedDesktopVerificationSha256,
    [string]$ExpectedInstallReceiptSha256,
    [string]$ExpectedGuiReceiptSha256,
    [switch]$PreflightOnly,
    [switch]$InstallExtension,
    [switch]$AuthorizeInstall,
    [switch]$LaunchGui,
    [switch]$AuthorizeGuiLaunch,
    [string]$EnvironmentReviewPath,
    [string]$ExpectedEnvironmentReviewSha256,
    [switch]$AuthorizePairing,
    [string]$ExpectedPairingAuthorizationSha256,
    [switch]$VerifyMetadata,
    [hashtable[]]$OrdinaryStateTargets,
    [ValidateRange(1, 120)]
    [int]$InstallTimeoutSeconds = 90
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'

. "$PSScriptRoot\Wp03AcceptanceCommon.ps1"
. "$PSScriptRoot\Wp03Native04.ps1"

$modeCount = @(@($PreflightOnly, $InstallExtension, $LaunchGui, $AuthorizePairing, $VerifyMetadata) | Where-Object { $_ }).Count
if ($modeCount -ne 1) { throw 'Specify exactly one of -PreflightOnly, -InstallExtension, -LaunchGui, -AuthorizePairing, or -VerifyMetadata.' }
$hasTestTargets = $PSBoundParameters.ContainsKey('OrdinaryStateTargets')
if (-not $PreflightOnly -and $hasTestTargets) { throw 'OrdinaryStateTargets is permitted only with -PreflightOnly.' }
if ($LaunchGui -and -not $AuthorizeGuiLaunch) { throw 'GUI launch requires explicit -AuthorizeGuiLaunch.' }
if (($AuthorizeInstall -and -not $InstallExtension) -or ($AuthorizeGuiLaunch -and -not $LaunchGui) -or
    ($PreflightOnly -and ($EnvironmentReviewPath -or $ExpectedEnvironmentReviewSha256))) {
    throw 'Authorization applies only to its matching operational mode.'
}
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
if ($InstallExtension -and -not $AuthorizeInstall) { throw 'Installation requires explicit -AuthorizeInstall.' }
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

if ($PreflightOnly) {
    if ($record.nonOperationalTestFixture) {
        Write-Output "Synthetic C1 preflight passed (non-operational fixture): $campaignRoot"
    } else {
        Write-Output "C1 preflight passed (preparation evidence only): $campaignRoot"
    }
    return
}

$mutex = Enter-Native04Operation $layout.Root
try {
    $windowsUserSid = Assert-Native04Environment $EnvironmentReviewPath $ExpectedEnvironmentReviewSha256 $layout.Root $ExpectedCandidateCommit
    $null = Test-CampaignPathBudget -CampaignRoot $layout.Root
    if ((Get-Wp03PathKind $paths.Retired) -ne 'absent') { throw 'This Native-04 campaign is retired.' }
    $evidence = Get-Native04EvidencePaths $layout
    if ((Get-Wp03PathKind $evidence['native04-stop-attempt']) -ne 'absent' -or (Get-Wp03PathKind $evidence['backend-exit']) -ne 'absent') {
        throw 'This Native-04 session is closing or has exited.'
    }
    if (-not $record.vscode.hashWasVerified) { throw 'Preparation must have used the independently reviewed Code.exe SHA-256.' }
    $code = Get-Native04CodeIdentity $cli $ExpectedCliProcessSha256 $ExpectedGuiSourcesSha256
    $desktop = Read-Native04Startup $layout $evidence $ExpectedCandidateCommit $ExpectedPreparationRecordSha256 `
        $ExpectedLaunchContractSha256 $ExpectedDesktopVerificationSha256 $ExpectedEnvironmentReviewSha256
    $binding = Get-Native04Binding $record $ExpectedCandidateCommit $ExpectedPreparationRecordSha256 `
        $ExpectedDesktopVerificationSha256 $desktop.Startup $layout $paths $code $ExpectedEnvironmentReviewSha256 $windowsUserSid
    $null = Assert-Native04Preserved $layout $paths $record $binding $repo $desktop.Verification
    $inventoryRecord = Read-Wp03GeneratedInventory -Path $inventory -ExpectedSha256 $identity.inventoryFileSha256

    if ($InstallExtension) {
        Invoke-Native04Install $layout $paths $evidence $record $binding $cli $inventoryRecord $repo $InstallTimeoutSeconds $desktop.Verification
        Write-Output "WP03-INSTALL-RECEIPT-SHA256=$(Get-Sha256 $evidence['vscode-install'])"
        return
    }
    $null = Read-Native04InstallReceipt $layout $paths $evidence $binding $inventoryRecord $ExpectedInstallReceiptSha256
    if ($LaunchGui) {
        Start-Native04Gui $layout $paths $evidence $record $binding $cli $repo $ExpectedInstallReceiptSha256 $inventoryRecord `
            $desktop.Verification
        Write-Output "WP03-GUI-RECEIPT-SHA256=$(Get-Sha256 $evidence['vscode-gui'])"
        return
    }

    $gui = Read-Native04GuiReceipt $layout $paths $evidence $binding $cli $ExpectedGuiReceiptSha256 $ExpectedInstallReceiptSha256
    Assert-Native04SessionBinding $gui $desktop.Startup $ExpectedLaunchContractSha256
    Assert-Native04Offline
    if ($AuthorizePairing) {
        Assert-Native04NoListener
        Write-Native04Record $evidence['vscode-pairing-authorized'] ([ordered]@{
            schema = 'wp03-vscode-pairing-authorized/1'; launchContractSha256 = $ExpectedLaunchContractSha256
            desktopPid = $gui.desktopPid; backendPid = $gui.backendPid; backendRuntimePid = $gui.backendRuntimePid
            backendInstance = $gui.backendInstance; workspace = $paths.Workspace; processId = $gui.processId
            desktopVerificationSha256 = $ExpectedDesktopVerificationSha256; environmentSha256 = $ExpectedEnvironmentReviewSha256
            guiReceiptSha256 = $ExpectedGuiReceiptSha256; at = [DateTime]::UtcNow.ToString('o')
        })
        Write-Output "WP03-PAIRING-AUTHORIZATION-SHA256=$(Get-Sha256 $evidence['vscode-pairing-authorized'])"
        return
    }

    Assert-Native04Digest $evidence['vscode-pairing-authorized'] $ExpectedPairingAuthorizationSha256
    $gate = Read-Wp03JsonEvidence -Path $evidence['vscode-pairing-authorized'] -Label 'Pairing authorization' -ExpectedSha256 $ExpectedPairingAuthorizationSha256
    Assert-Native04SessionBinding $gate $desktop.Startup $ExpectedLaunchContractSha256
    $gateAt = ConvertFrom-Native04Utc $gate.at
    if ($gate.schema -cne 'wp03-vscode-pairing-authorized/1' -or $gate.guiReceiptSha256 -ne $ExpectedGuiReceiptSha256 -or
        $gate.desktopVerificationSha256 -ne $ExpectedDesktopVerificationSha256 -or $gate.environmentSha256 -ne $ExpectedEnvironmentReviewSha256 -or
        $gate.workspace -cne $paths.Workspace -or $gate.processId -ne $gui.processId -or $gateAt -lt (ConvertFrom-Native04Utc $gui.at) -or
        [DateTimeOffset]::UtcNow -ge $gateAt.AddMinutes(10)) { throw 'Invalid or stale pairing authorization.' }
    $ackSha = Get-Sha256 $evidence['metadata-ack']
    $ack = Read-Wp03JsonEvidence -Path $evidence['metadata-ack'] -Label 'Authenticated metadata acknowledgement' -ExpectedSha256 $ackSha
    Assert-Wp03ObjectFields $ack 'Metadata acknowledgement' @('schema', 'launchContractSha256', 'desktopPid', 'backendPid', 'backendRuntimePid',
        'backendInstance', 'workspace', 'guiReceiptSha256', 'authorizationSha256', 'activeEditorUri', 'diskSha256', 'observationId',
        'observationRevision', 'observationDigest', 'clientPort', 'documentVersion', 'expiresAt', 'includeSource', 'includeDiagnostics', 'at')
    Assert-Native04SessionBinding $ack $desktop.Startup $ExpectedLaunchContractSha256
    $ackAt = ConvertFrom-Native04Utc $ack.at
    $expires = ConvertFrom-Native04Utc $ack.expiresAt
    if ($ack.schema -cne 'wp03-metadata-ack/1' -or $ack.guiReceiptSha256 -ne $ExpectedGuiReceiptSha256 -or
        $ack.authorizationSha256 -ne $ExpectedPairingAuthorizationSha256 -or
        $ack.workspace -ne $paths.Workspace -or $ack.includeSource -isnot [bool] -or $ack.includeSource -or
        $ack.includeDiagnostics -isnot [bool] -or $ack.includeDiagnostics -or -not (Test-Wp03HexDigest $ack.observationId -Length 32) -or
        -not (Test-Wp03HexDigest $ack.observationDigest) -or -not (Test-Native04Pid $ack.observationRevision) -or
        -not (Test-Native04Pid $ack.documentVersion) -or -not (Test-Native04Pid $ack.clientPort) -or $ack.clientPort -gt 65535 -or
        $ackAt -lt $gateAt -or $ackAt -gt [DateTimeOffset]::UtcNow -or $expires -le [DateTimeOffset]::UtcNow -or
        $ack.activeEditorUri -isnot [string]) { throw 'Invalid, stale or disclosing metadata acknowledgement.' }
    $editorPath = Get-Native04EditorPath $ack.activeEditorUri
    $match = @($workspace.files | Where-Object { (Join-Path $paths.Workspace $_.name) -eq $editorPath -and $_.sha256 -eq $ack.diskSha256 })
    if ($match.Count -ne 1) { throw 'Metadata acknowledgement does not identify an exact synthetic file.' }
    $descendants = @(Get-ProcessTree $gui.processId -RequireObservation)
    $peerPid = Assert-Native04MetadataPeer -Connections (Get-Native04TcpConnections $script:ChannelPort) `
        -ClientPort $ack.clientPort -BackendPid $ack.backendRuntimePid -CodeDescendants $descendants
    $peer = Get-ProcessIdentity $peerPid
    if ($null -eq $peer -or $peer.executablePath -ne $cli.VSCodeExe -or $peer.executableSha256 -ne $binding.executableSha256 -or
        -not (Test-ProcessIdentity $peer $peerPid)) { throw 'Could not verify the VS Code extension host identity.' }
    $null = Read-Native04Startup $layout $evidence $ExpectedCandidateCommit $ExpectedPreparationRecordSha256 `
        $ExpectedLaunchContractSha256 $ExpectedDesktopVerificationSha256 $ExpectedEnvironmentReviewSha256
    $null = Read-Native04GuiReceipt $layout $paths $evidence $binding $cli $ExpectedGuiReceiptSha256 $ExpectedInstallReceiptSha256
    $null = Assert-Native04Preserved $layout $paths $record $binding $repo $desktop.Verification
    Assert-Native04Digest $evidence['vscode-pairing-authorized'] $ExpectedPairingAuthorizationSha256
    Assert-Native04Digest $evidence['metadata-ack'] $ackSha
    Assert-Native04Offline
    if ($expires -le [DateTimeOffset]::UtcNow -or $gateAt.AddMinutes(10) -le [DateTimeOffset]::UtcNow) {
        throw 'The authenticated observation or pairing authorization expired during verification.'
    }
    Write-Native04Record $evidence['vscode-metadata'] ([ordered]@{
        schema = 'wp03-vscode-metadata/1'; status = 'authenticated-metadata'; binding = $binding
        guiReceiptSha256 = $ExpectedGuiReceiptSha256; authorizationSha256 = $ExpectedPairingAuthorizationSha256
        acknowledgementSha256 = $ackSha; peer = $peer; listenerPid = $ack.backendRuntimePid; source = $false; diagnostics = $false
        at = [DateTime]::UtcNow.ToString('o')
    })
    Write-Output "WP03-METADATA-RECEIPT-SHA256=$(Get-Sha256 $evidence['vscode-metadata'])"
} finally {
    $mutex.ReleaseMutex()
    $mutex.Dispose()
}
