<#
.SYNOPSIS
    Separately authorized VS Code VSIX installation and isolated GUI launch for WP03 Native-04.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$PreparationRecordPath,
    [Parameter(Mandatory)][string]$ExpectedPreparationRecordSha256,
    [Parameter(Mandatory)][string]$ExpectedCandidateCommit,
    [string]$ExpectedVSCodeSha256,
    [string]$ExpectedCodeCmdSha256,
    [string]$ExpectedCliJsSha256,
    [switch]$PreflightOnly,
    [switch]$InstallExtension,
    [switch]$LaunchGui,
    [switch]$AuthorizeGuiLaunch,
    [hashtable[]]$OrdinaryStateTargets,
    [int]$InstallTimeoutSeconds = 90
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'

. "$PSScriptRoot\Wp03AcceptanceCommon.ps1"

$modeCount = @($PreflightOnly, $InstallExtension, $LaunchGui | Where-Object { $_ }).Count
if ($modeCount -ne 1) {
    throw 'Specify exactly one of -PreflightOnly, -InstallExtension, or -LaunchGui.'
}
if (($InstallExtension -or $LaunchGui) -and $PSBoundParameters.ContainsKey('OrdinaryStateTargets')) {
    throw 'OrdinaryStateTargets is permitted only with -PreflightOnly.'
}
if ($LaunchGui -and -not $AuthorizeGuiLaunch) {
    throw 'GUI launch requires explicit -AuthorizeGuiLaunch.'
}

if (-not (Test-Path -LiteralPath $PreparationRecordPath -PathType Leaf)) {
    throw "Preparation record not found: $PreparationRecordPath"
}
if (Test-ReparsePointOnPath -Path $PreparationRecordPath) {
    throw "Reparse point refused on preparation record: $PreparationRecordPath"
}

$actualRecordHash = (Get-FileHash -LiteralPath $PreparationRecordPath -Algorithm SHA256).Hash
if ($actualRecordHash -ne $ExpectedPreparationRecordSha256) {
    throw "Preparation record SHA-256 mismatch: expected $ExpectedPreparationRecordSha256, got $actualRecordHash"
}

$record = Get-Content -LiteralPath $PreparationRecordPath -Raw -Encoding UTF8 | ConvertFrom-Json
foreach ($required in @('schema', 'root', 'preparedRecord', 'vscode', 'vsix', 'workspace', 'cliEntryPoint', 'ordinaryStateBaseline', 'settingsPath', 'settingsSha256')) {
    if (-not ($record.PSObject.Properties.Name -contains $required) -or $null -eq $record.$required) {
        throw "Preparation record missing required field: $required"
    }
}
if ([string]$record.schema -ne 'wp03-vscode-prep/1') {
    throw "Unsupported preparation schema: $($record.schema)"
}
if ([string]$record.preparedRecord.candidateCommit -ne $ExpectedCandidateCommit) {
    throw "Candidate commit mismatch: expected $ExpectedCandidateCommit, got $($record.preparedRecord.candidateCommit)"
}

$repoRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..'))
$actualHead = (& git -C $repoRoot rev-parse HEAD 2>$null).Trim()
if ($LASTEXITCODE -ne 0 -or $actualHead -ne $ExpectedCandidateCommit) {
    throw "Executing repository HEAD ($actualHead) does not match ExpectedCandidateCommit ($ExpectedCandidateCommit)."
}
$dirty = (& git -C $repoRoot status --porcelain 2>$null)
if ($LASTEXITCODE -ne 0 -or @($dirty).Count -gt 0) {
    throw 'Executing repository checkout is not clean; refusing to proceed.'
}

$campaignRoot = [string]$record.root
$expectedPrepPath = [System.IO.Path]::GetFullPath((Join-Path $campaignRoot 'preparation.json'))
$actualPrepPath = [System.IO.Path]::GetFullPath($PreparationRecordPath)
if ($actualPrepPath -ne $expectedPrepPath) {
    throw "Preparation record is not at canonical location (<CampaignRoot>\preparation.json): $PreparationRecordPath"
}
if (-not $PreflightOnly -and ($record.PSObject.Properties.Name -contains 'nonOperationalTestFixture') -and [bool]$record.nonOperationalTestFixture) {
    throw 'Non-operational test fixture cannot be used for operational installation or GUI launch.'
}

foreach ($nested in @(
    @('preparedRecord', 'candidateCommit'),
    @('vscode', 'executable'),
    @('vscode', 'sha256'),
    @('vscode', 'userDataDir'),
    @('vscode', 'extensionsDir'),
    @('vscode', 'sharedDataDir'),
    @('vsix', 'staged'),
    @('vsix', 'sha256'),
    @('workspace', 'path'),
    @('cliEntryPoint', 'CodeCmd'),
    @('cliEntryPoint', 'CodeCmdSha256'),
    @('cliEntryPoint', 'CliJs'),
    @('cliEntryPoint', 'CliJsSha256')
)) {
    $parentObj = $record.($nested[0])
    if (-not ($parentObj.PSObject.Properties.Name -contains $nested[1]) -or [string]::IsNullOrWhiteSpace([string]$parentObj.($nested[1]))) {
        throw "Preparation record missing required nested field: $($nested[0]).$($nested[1])"
    }
}
if (Test-Path -LiteralPath (Join-Path $campaignRoot 'campaign-retired.json')) {
    throw "Refusing reuse of retired campaign: $campaignRoot"
}
$null = Test-CampaignPathBudget -CampaignRoot $campaignRoot
$null = Assert-OrdinaryVSCodeStatePreserved -Baseline $record.ordinaryStateBaseline -Targets $OrdinaryStateTargets
$layout = Get-CampaignLayout -CampaignRoot $campaignRoot
$userDataDir = [string]$record.vscode.userDataDir
$extensionsDir = [string]$record.vscode.extensionsDir
$sharedDataDir = [string]$layout.VSCodeSharedData

if ($userDataDir -ne $layout.VSCodeData) {
    throw "Profile mismatch: prepared userDataDir ($userDataDir) != layout.VSCodeData ($($layout.VSCodeData))"
}
if ($extensionsDir -ne $layout.VSCodeExt) {
    throw "Profile mismatch: prepared extensionsDir ($extensionsDir) != layout.VSCodeExt ($($layout.VSCodeExt))"
}
if ([string]$record.vscode.sharedDataDir -ne $layout.VSCodeSharedData) {
    throw "Profile mismatch: prepared sharedDataDir ($($record.vscode.sharedDataDir)) != layout.VSCodeSharedData ($($layout.VSCodeSharedData))"
}
$expectedWorkspace = Join-Path $layout.Project $script:CampaignWorkspaceName
if ([string]$record.workspace.path -ne $expectedWorkspace) {
    throw "Workspace path mismatch: $($record.workspace.path) != $expectedWorkspace"
}

$expectedSettingsPath = Join-Path (Join-Path $userDataDir 'User') 'settings.json'
if ([string]$record.settingsPath -ne $expectedSettingsPath) {
    throw "Settings path mismatch: $($record.settingsPath) != $expectedSettingsPath"
}
$actualSettingsHash = (Get-FileHash -LiteralPath ([string]$record.settingsPath) -Algorithm SHA256).Hash
if ($actualSettingsHash -ne [string]$record.settingsSha256) {
    throw 'Campaign settings.json SHA-256 mismatch; refusing to proceed.'
}
$actualVsixHash = (Get-FileHash -LiteralPath ([string]$record.vsix.staged) -Algorithm SHA256).Hash
if ($actualVsixHash -ne [string]$record.vsix.sha256) {
    throw 'VSIX SHA-256 mismatch; refusing to proceed.'
}
$actualCodeHash = (Get-FileHash -LiteralPath ([string]$record.vscode.executable) -Algorithm SHA256).Hash
if ($actualCodeHash -ne [string]$record.vscode.sha256) {
    throw 'Code.exe SHA-256 mismatch; refusing to proceed.'
}
$actualCmdHash = (Get-FileHash -LiteralPath ([string]$record.cliEntryPoint.CodeCmd) -Algorithm SHA256).Hash
if ($actualCmdHash -ne [string]$record.cliEntryPoint.CodeCmdSha256) {
    throw 'code.cmd SHA-256 mismatch; refusing to proceed.'
}
$actualCliHash = (Get-FileHash -LiteralPath ([string]$record.cliEntryPoint.CliJs) -Algorithm SHA256).Hash
if ($actualCliHash -ne [string]$record.cliEntryPoint.CliJsSha256) {
    throw 'cli.js SHA-256 mismatch; refusing to proceed.'
}
if (-not $PreflightOnly) {
    if ([string]::IsNullOrWhiteSpace($ExpectedVSCodeSha256) -or $actualCodeHash -ne $ExpectedVSCodeSha256) {
        throw 'Code.exe identity does not match reviewed expectation.'
    }
    if ([string]::IsNullOrWhiteSpace($ExpectedCodeCmdSha256) -or $actualCmdHash -ne $ExpectedCodeCmdSha256) {
        throw 'code.cmd identity does not match reviewed expectation.'
    }
    if ([string]::IsNullOrWhiteSpace($ExpectedCliJsSha256) -or $actualCliHash -ne $ExpectedCliJsSha256) {
        throw 'cli.js identity does not match reviewed expectation.'
    }
}

$campFull = [System.IO.Path]::GetFullPath($campaignRoot).TrimEnd('\')
foreach ($dir in @($userDataDir, $extensionsDir, $sharedDataDir)) {
    if (Test-Path -LiteralPath $dir) {
        if (-not (Test-Path -LiteralPath $dir -PathType Container)) {
            throw "Expected directory but found non-directory: $dir"
        }
        if (-not (Test-CanonicalContainment -Parent $campaignRoot -Child $dir)) {
            throw "Directory escapes campaign root: $dir"
        }
        if (Test-ReparsePointOnPath -Path $dir) {
            throw "Reparse point refused: $dir"
        }
    } else {
        $parentDir = Split-Path -Parent $dir
        $parentFull = [System.IO.Path]::GetFullPath($parentDir).TrimEnd('\')
        if ($parentFull -ne $campFull -and -not (Test-CanonicalContainment -Parent $campaignRoot -Child $parentDir)) {
            throw "Parent directory escapes campaign root: $parentDir"
        }
        if (Test-ReparsePointOnPath -Path $parentDir) {
            throw "Reparse point refused on parent: $parentDir"
        }
    }
}

if ($PreflightOnly) {
    Write-Output "Preflight passed for $campaignRoot"
    return
}

foreach ($dir in @($userDataDir, $extensionsDir, $sharedDataDir)) {
    if (-not (Test-Path -LiteralPath $dir)) {
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
    }
}

$receiptPath = Join-Path $campaignRoot 'install-receipt.json'

if ($InstallExtension) {
    $codeCmd = [string]$record.cliEntryPoint.CodeCmd
    $args = @(
        '--user-data-dir', $userDataDir,
        '--extensions-dir', $extensionsDir,
        '--shared-data-dir', $sharedDataDir,
        '--install-extension', [string]$record.vsix.staged
    )
    $proc = Start-Process -FilePath $codeCmd -ArgumentList $args -NoNewWindow -PassThru
    if (-not $proc.WaitForExit($InstallTimeoutSeconds * 1000)) {
        throw "VSIX installation timed out after $InstallTimeoutSeconds seconds; no automatic retry."
    }
    if ($proc.ExitCode -ne 0) {
        throw "VSIX installation failed with exit code $($proc.ExitCode)."
    }
    $installed = @(Get-ChildItem -LiteralPath $extensionsDir -Directory -ErrorAction Stop)
    if ($installed.Count -eq 0) {
        throw 'VSIX installation completed with zero installed extension directories.'
    }
    $pkgMatches = @(Get-ChildItem -LiteralPath $extensionsDir -Filter 'package.json' -Recurse -ErrorAction Stop)
    if ($pkgMatches.Count -eq 0) {
        throw 'VSIX installation completed without any extension package.json.'
    }
    $receipt = [ordered]@{
        installedAtUtc = [DateTime]::UtcNow.ToString('o')
        vsixSha256     = $actualVsixHash
        extensionsDir  = $extensionsDir
        packageCount   = $pkgMatches.Count
    }
    $receipt | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $receiptPath -Encoding UTF8
    Write-Output "VSIX installed into isolated extensions dir: $extensionsDir (receipt: $receiptPath)"
}

if ($LaunchGui) {
    if (-not (Test-Path -LiteralPath $receiptPath -PathType Leaf)) {
        throw "Refusing GUI launch without verified installation receipt: $receiptPath"
    }
    $launchContractPath = Join-Path $layout.Evidence 'launch-contract.json'
    if (-not (Test-Path -LiteralPath $launchContractPath -PathType Leaf)) {
        throw "Refusing GUI launch without launch-contract.json: $launchContractPath"
    }
    $launchContract = Get-Content -LiteralPath $launchContractPath -Raw -Encoding UTF8 | ConvertFrom-Json
    if (-not ($launchContract.PSObject.Properties.Name -contains 'workspaceHashes') -or $null -eq $launchContract.workspaceHashes) {
        throw 'launch-contract.json missing workspaceHashes.'
    }
    $wsCheck = Compare-WorkspaceInventory -Baseline $launchContract.workspaceHashes -WorkspacePath $expectedWorkspace
    if (-not $wsCheck.Matched) {
        throw "Synthetic workspace inventory drift detected: $($wsCheck.Error)"
    }
    $guiArgs = @(
        '--user-data-dir', $userDataDir,
        '--extensions-dir', $extensionsDir,
        '--shared-data-dir', $sharedDataDir,
        '--new-window',
        [string]$record.workspace.path
    )
    $guiProc = Start-Process -FilePath ([string]$record.vscode.executable) -ArgumentList $guiArgs -PassThru
    Write-Output "Isolated VS Code GUI launched (PID $($guiProc.Id)) into $($record.workspace.path)"
}
