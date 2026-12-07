<#
.SYNOPSIS
    Separately authorized VS Code VSIX installation and isolated GUI launch for WP03 Native-04.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$PreparationRecordPath,
    [switch]$InstallExtension,
    [switch]$LaunchGui,
    [switch]$AuthorizeGuiLaunch,
    [int]$InstallTimeoutSeconds = 90
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'

. (Join-Path $PSScriptRoot 'Wp03AcceptanceCommon.ps1')

if (-not $InstallExtension -and -not $LaunchGui) {
    throw 'Specify -InstallExtension and/or -LaunchGui.'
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

$record = Get-Content -LiteralPath $PreparationRecordPath -Raw -Encoding UTF8 | ConvertFrom-Json
foreach ($required in @('campaignRoot', 'vsixPath', 'vsixSha256', 'vscodeExe', 'vscodeSha256', 'cliEntryPoint', 'ordinaryStateBaseline', 'settingsPath', 'settingsSha256', 'syntheticWorkspace')) {
    if (-not ($record.PSObject.Properties.Name -contains $required) -or $null -eq $record.$required) {
        throw "Preparation record missing required field: $required"
    }
}

$campaignRoot = [string]$record.campaignRoot
$userDataDir = Join-Path $campaignRoot 'vscode-data'
$extensionsDir = Join-Path $campaignRoot 'vscode-ext'
$sharedDataDir = Join-Path $campaignRoot 'vscode-shared'

foreach ($dir in @($userDataDir, $extensionsDir, $sharedDataDir)) {
    if (-not (Test-Path -LiteralPath $dir)) {
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
    }
    if (-not (Test-CanonicalContainment -Parent $campaignRoot -Child $dir)) {
        throw "Directory escapes campaign root: $dir"
    }
    if (Test-ReparsePointOnPath -Path $dir) {
        throw "Reparse point refused: $dir"
    }
}

$actualSettingsHash = (Get-FileHash -LiteralPath ([string]$record.settingsPath) -Algorithm SHA256).Hash
if ($actualSettingsHash -ne [string]$record.settingsSha256) {
    throw 'Campaign settings.json SHA-256 mismatch; refusing to proceed.'
}
$actualVsixHash = (Get-FileHash -LiteralPath ([string]$record.vsixPath) -Algorithm SHA256).Hash
if ($actualVsixHash -ne [string]$record.vsixSha256) {
    throw 'VSIX SHA-256 mismatch; refusing to proceed.'
}
$actualCodeHash = (Get-FileHash -LiteralPath ([string]$record.vscodeExe) -Algorithm SHA256).Hash
if ($actualCodeHash -ne [string]$record.vscodeSha256) {
    throw 'Code.exe SHA-256 mismatch; refusing to proceed.'
}
$actualCliHash = (Get-FileHash -LiteralPath ([string]$record.cliEntryPoint.CliJs) -Algorithm SHA256).Hash
if ($actualCliHash -ne [string]$record.cliEntryPoint.CliJsSha256) {
    throw 'cli.js SHA-256 mismatch; refusing to proceed.'
}

if ($InstallExtension) {
    $codeCmd = [string]$record.cliEntryPoint.CodeCmd
    $args = @(
        '--user-data-dir', $userDataDir,
        '--extensions-dir', $extensionsDir,
        '--shared-data-dir', $sharedDataDir,
        '--install-extension', [string]$record.vsixPath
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
    Write-Output "VSIX installed into isolated extensions dir: $($extensionsDir)"
}

if ($LaunchGui) {
    $guiArgs = @(
        '--user-data-dir', $userDataDir,
        '--extensions-dir', $extensionsDir,
        '--shared-data-dir', $sharedDataDir,
        '--new-window',
        [string]$record.syntheticWorkspace
    )
    $guiProc = Start-Process -FilePath ([string]$record.vscodeExe) -ArgumentList $guiArgs -PassThru
    Write-Output "Isolated VS Code GUI launched (PID $($guiProc.Id)) into $($record.syntheticWorkspace)"
}
