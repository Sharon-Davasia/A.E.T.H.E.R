<#
.SYNOPSIS
    WP03-C1 behavioral regression harness for trusted preparation and evidence validation.
#>
[CmdletBinding()]
param(
    [switch]$Keep
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'

. "$PSScriptRoot\Wp03AcceptanceCommon.ps1"

$script:Failures = 0
function Assert-True {
    param([bool]$Condition, [string]$Message)
    if (-not $Condition) {
        $script:Failures += 1
        Write-Error "FAIL: $Message" -ErrorAction Continue
    } else {
        Write-Output "PASS: $Message"
    }
}

$tmpRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("wp03-c1-" + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $tmpRoot -Force | Out-Null

try {
    # Synthetic ordinary-state directories (never touches owner's real %APPDATA%\Code or .vscode)
    $appDataCode = Join-Path $tmpRoot 'ordinary-appdata-code'
    $userVscode = Join-Path $tmpRoot 'ordinary-user-vscode'
    $userShared = Join-Path $tmpRoot 'ordinary-user-vscode-shared'
    New-Item -ItemType Directory -Path $appDataCode, $userVscode, $userShared -Force | Out-Null
    Set-Content -LiteralPath (Join-Path $appDataCode 'state.vscdb') -Value 'baseline-db' -Encoding UTF8
    Set-Content -LiteralPath (Join-Path $userShared 'shared.json') -Value '{}' -Encoding UTF8

    $targets = @(
        @{ Name = 'appdata_code'; Path = $appDataCode },
        @{ Name = 'user_vscode'; Path = $userVscode },
        @{ Name = 'user_vscode_shared'; Path = $userShared }
    )

    # 1. Baseline capture & unchanged comparison
    $baseline = Get-OrdinaryVSCodeStateFingerprint -Targets $targets
    $outcomes = Assert-OrdinaryVSCodeStatePreserved -Baseline $baseline -Targets $targets
    Assert-True ($outcomes['appdata_code'] -eq 'unchanged') 'unchanged ordinary state passes'

    # 2. Modified ordinary-state member rejected
    Set-Content -LiteralPath (Join-Path $appDataCode 'state.vscdb') -Value 'mutated-db' -Encoding UTF8
    $threw = $false
    try { $null = Assert-OrdinaryVSCodeStatePreserved -Baseline $baseline -Targets $targets } catch { $threw = $true }
    Assert-True $threw 'modified ordinary-state member is rejected'
    Set-Content -LiteralPath (Join-Path $appDataCode 'state.vscdb') -Value 'baseline-db' -Encoding UTF8

    # 3. Added ordinary-state member (including hidden file) rejected
    $hidden = Join-Path $userVscode '.hidden-sidecar'
    Set-Content -LiteralPath $hidden -Value 'x' -Encoding UTF8
    (Get-Item -LiteralPath $hidden -Force).Attributes = (Get-Item -LiteralPath $hidden -Force).Attributes -bor [System.IO.FileAttributes]::Hidden
    $threw = $false
    try { $null = Assert-OrdinaryVSCodeStatePreserved -Baseline $baseline -Targets $targets } catch { $threw = $true }
    Assert-True $threw 'added hidden ordinary-state member is rejected'
    Remove-Item -LiteralPath $hidden -Force

    # 4. Removed ordinary-state member rejected
    Remove-Item -LiteralPath (Join-Path $userShared 'shared.json') -Force
    $threw = $false
    try { $null = Assert-OrdinaryVSCodeStatePreserved -Baseline $baseline -Targets $targets } catch { $threw = $true }
    Assert-True $threw 'removed ordinary-state member is rejected'
    Set-Content -LiteralPath (Join-Path $userShared 'shared.json') -Value '{}' -Encoding UTF8

    # 5. Malformed / missing baseline member rejected
    $badBaseline = [ordered]@{ appdata_code = $baseline['appdata_code'] }
    $threw = $false
    try { $null = Assert-OrdinaryVSCodeStatePreserved -Baseline $badBaseline -Targets $targets } catch { $threw = $true }
    Assert-True $threw 'malformed baseline missing required members is rejected'

    # 6. JSON round-trip of ordinaryStateBaseline
    $baselineJson = $baseline | ConvertTo-Json -Depth 6 | ConvertFrom-Json
    $outcomesRt = Assert-OrdinaryVSCodeStatePreserved -Baseline $baselineJson -Targets $targets
    Assert-True ($outcomesRt['appdata_code'] -eq 'unchanged') 'JSON round-tripped baseline passes'

    # 7. Path budget validation (valid short path with spaces, excessive length, traversal)
    $shortCamp = Join-Path $tmpRoot 'AETHER-Phase2-MetadataOnly-c1 test'
    New-Item -ItemType Directory -Path (Join-Path $shortCamp 'project'), (Join-Path $shortCamp 'storage') -Force | Out-Null
    Assert-True (Test-CampaignPathBudget -CampaignRoot $shortCamp) 'short campaign path with spaces passes budget'

    $longCamp = Join-Path $tmpRoot ('AETHER-Phase2-MetadataOnly-' + ('x' * 130))
    $threw = $false
    try { $null = Test-CampaignPathBudget -CampaignRoot $longCamp } catch { $threw = $true }
    Assert-True $threw 'excessive campaign path length is rejected'

    $threw = $false
    try { $null = Test-CampaignPathBudget -CampaignRoot (Join-Path $tmpRoot '..\escape') } catch { $threw = $true }
    Assert-True $threw 'path traversal in campaign root is rejected'

    # 8. Start-VSCodeCampaign.ps1 -PreflightOnly integration (synthetic fake executables)
    $startScript = Join-Path $PSScriptRoot 'Start-VSCodeCampaign.ps1'
    $fakeCode = Join-Path $tmpRoot 'Code.exe'
    $fakeCmd = Join-Path $tmpRoot 'code.cmd'
    $fakeCli = Join-Path $tmpRoot 'cli.js'
    $fakeVsix = Join-Path $tmpRoot 'aether.vsix'
    Set-Content -LiteralPath $fakeCode -Value 'fake-exe' -Encoding UTF8
    Set-Content -LiteralPath $fakeCmd -Value 'fake-cmd' -Encoding UTF8
    Set-Content -LiteralPath $fakeCli -Value 'fake-cli' -Encoding UTF8
    Set-Content -LiteralPath $fakeVsix -Value 'fake-vsix' -Encoding UTF8

    $userData = Join-Path $shortCamp 'vscode-user-data'
    $extDir = Join-Path $shortCamp 'vscode-extensions'
    New-Item -ItemType Directory -Path (Join-Path $userData 'User') -Force | Out-Null
    $settingsPath = Join-Path (Join-Path $userData 'User') 'settings.json'
    Set-Content -LiteralPath $settingsPath -Value '{"update.mode":"none"}' -Encoding UTF8

    $repoRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..'))
    $actualCommit = (& git -C $repoRoot rev-parse HEAD 2>$null).Trim()
    if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($actualCommit)) {
        throw 'Could not resolve executing repository HEAD.'
    }
    $syntheticWs = Join-Path (Join-Path $shortCamp 'project') 'synthetic-workspace'
    New-Item -ItemType Directory -Path $syntheticWs -Force | Out-Null

    $prepRecord = [ordered]@{
        schema = 'wp03-vscode-prep/1'
        root = $shortCamp
        preparedRecord = [ordered]@{ candidateCommit = $actualCommit }
        vscode = [ordered]@{
            executable = $fakeCode
            sha256 = (Get-FileHash -LiteralPath $fakeCode -Algorithm SHA256).Hash
            userDataDir = $userData
            extensionsDir = $extDir
            sharedDataDir = (Join-Path $shortCamp 'vscode-shared')
        }
        vsix = [ordered]@{
            staged = $fakeVsix
            sha256 = (Get-FileHash -LiteralPath $fakeVsix -Algorithm SHA256).Hash
        }
        workspace = [ordered]@{ path = $syntheticWs }
        cliEntryPoint = [ordered]@{
            CodeCmd = $fakeCmd
            CodeCmdSha256 = (Get-FileHash -LiteralPath $fakeCmd -Algorithm SHA256).Hash
            CliJs = $fakeCli
            CliJsSha256 = (Get-FileHash -LiteralPath $fakeCli -Algorithm SHA256).Hash
        }
        ordinaryStateBaseline = $baseline
        settingsPath = $settingsPath
        settingsSha256 = (Get-FileHash -LiteralPath $settingsPath -Algorithm SHA256).Hash
    }
    $prepPath = Join-Path $shortCamp 'preparation.json'
    $prepRecord | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $prepPath -Encoding UTF8
    $prepHash = (Get-FileHash -LiteralPath $prepPath -Algorithm SHA256).Hash

    $out = & $startScript -PreparationRecordPath $prepPath -ExpectedPreparationRecordSha256 $prepHash -ExpectedCandidateCommit $actualCommit -PreflightOnly -OrdinaryStateTargets $targets
    Assert-True ($out -match 'Preflight passed') 'Start-VSCodeCampaign.ps1 -PreflightOnly accepts valid synthetic record'

    $errMsg = ''
    try { & $startScript -PreparationRecordPath $prepPath -ExpectedPreparationRecordSha256 ('0' * 64) -ExpectedCandidateCommit $actualCommit -PreflightOnly -OrdinaryStateTargets $targets } catch { $errMsg = $_.Exception.Message }
    Assert-True ($errMsg -match 'Preparation record SHA-256 mismatch') 'Start-VSCodeCampaign.ps1 -PreflightOnly rejects digest mismatch'

    # Record-candidate mismatch (record B, expected A, actual A)
    $badCand = '0' * 40
    $badCandRecord = $prepRecord.Clone()
    $badCandRecord.preparedRecord = [ordered]@{ candidateCommit = $badCand }
    $badCandPath = Join-Path $shortCamp 'preparation.json'
    $badCandRecord | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $badCandPath -Encoding UTF8
    $badCandHash = (Get-FileHash -LiteralPath $badCandPath -Algorithm SHA256).Hash
    $errMsg = ''
    try { & $startScript -PreparationRecordPath $badCandPath -ExpectedPreparationRecordSha256 $badCandHash -ExpectedCandidateCommit $actualCommit -PreflightOnly -OrdinaryStateTargets $targets } catch { $errMsg = $_.Exception.Message }
    Assert-True ($errMsg -match 'Candidate commit mismatch') 'Start-VSCodeCampaign.ps1 -PreflightOnly rejects record-candidate mismatch'

    # Actual-checkout mismatch (record B, expected B, actual A)
    $errMsg = ''
    try { & $startScript -PreparationRecordPath $badCandPath -ExpectedPreparationRecordSha256 $badCandHash -ExpectedCandidateCommit $badCand -PreflightOnly -OrdinaryStateTargets $targets } catch { $errMsg = $_.Exception.Message }
    Assert-True ($errMsg -match 'does not match ExpectedCandidateCommit') 'Start-VSCodeCampaign.ps1 -PreflightOnly rejects checkout mismatch'

    # Workspace inventory comparison (positive + drift)
    $wsFile = Join-Path $syntheticWs 'sample.txt'
    Set-Content -LiteralPath $wsFile -Value 'hello' -Encoding UTF8
    $wsBase = @(
        [ordered]@{
            relativePath = 'sample.txt'
            sha256 = (Get-FileHash -LiteralPath $wsFile -Algorithm SHA256).Hash
        }
    )
    $wsOk = Compare-WorkspaceInventory -Baseline $wsBase -WorkspacePath $syntheticWs
    Assert-True ($wsOk.Ok -eq $true) 'Compare-WorkspaceInventory accepts matching workspace'
    Set-Content -LiteralPath $wsFile -Value 'drifted' -Encoding UTF8
    $wsDrift = Compare-WorkspaceInventory -Baseline $wsBase -WorkspacePath $syntheticWs
    Assert-True ($wsDrift.Ok -eq $false) 'Compare-WorkspaceInventory rejects drifted workspace'

    $errMsg = ''
    try { & $startScript -PreparationRecordPath $prepPath -ExpectedPreparationRecordSha256 $prepHash -ExpectedCandidateCommit $actualCommit -InstallExtension -OrdinaryStateTargets $targets } catch { $errMsg = $_.Exception.Message }
    Assert-True ($errMsg -match 'OrdinaryStateTargets is permitted only with -PreflightOnly') 'Start-VSCodeCampaign.ps1 rejects OrdinaryStateTargets in effectful mode'

    $errMsg = ''
    try { & $startScript -PreparationRecordPath $prepPath -ExpectedPreparationRecordSha256 $prepHash -ExpectedCandidateCommit $actualCommit -PreflightOnly -InstallExtension } catch { $errMsg = $_.Exception.Message }
    Assert-True ($errMsg -match 'Specify exactly one of') 'Start-VSCodeCampaign.ps1 rejects combined modes'

    if ($script:Failures -gt 0) {
        throw "C1 behavioral regression failed with $($script:Failures) failure(s)."
    }
    Write-Output 'ALL C1 BEHAVIORAL CHECKS PASSED'
} finally {
    if (-not $Keep -and (Test-Path -LiteralPath $tmpRoot)) {
        Remove-Item -LiteralPath $tmpRoot -Recurse -Force -ErrorAction SilentlyContinue
    }
}
