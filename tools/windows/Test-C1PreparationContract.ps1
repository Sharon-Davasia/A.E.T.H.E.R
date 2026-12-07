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

    if ($script:Failures -gt 0) {
        throw "C1 behavioral regression failed with $($script:Failures) failure(s)."
    }
    Write-Output 'ALL C1 BEHAVIORAL CHECKS PASSED'
} finally {
    if (-not $Keep -and (Test-Path -LiteralPath $tmpRoot)) {
        Remove-Item -LiteralPath $tmpRoot -Recurse -Force -ErrorAction SilentlyContinue
    }
}
