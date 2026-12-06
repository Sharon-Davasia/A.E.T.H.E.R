<#
.SYNOPSIS
    WP03: Windows PowerShell 5.1 non-launch verification of the campaign.

.DESCRIPTION
    This stage exists because the repository's automated tests run on Linux with
    no PowerShell. They read the scripts as text. That can establish ordering and
    reachability, but it cannot establish that the scripts PARSE, that
    Get-StorageFingerprint builds the shape its consumers expect, or that a
    malformed baseline is actually refused at runtime.

    This stage answers those questions by running the real code on the real
    platform. It is deliberately narrow:

        * it parses every campaign script with the 5.1 parser;
        * it exercises the storage fingerprint and workspace inventory helpers
          against synthetic files it creates in a temporary directory;
        * it exercises the refusal paths for a missing or malformed baseline;
        * it checks the duplicate-launch refusal and preparation-only behaviour
          by inspection of the guard, not by launching anything;
        * it re-checks the approved artifact identity.

    NOTHING here starts Electron or VS Code. Nothing creates a campaign root,
    writes to a campaign root, or reads a real user profile. The only files this
    stage creates are five small files in a temporary directory, deleted at the
    end.

    Must be run with Windows PowerShell 5.1 to be a 5.1 claim. Running it under
    PowerShell 7 proves 7 behaviour.

.PARAMETER CandidateCommit
    The full 40-hex candidate. Defaults to the checkout HEAD when omitted.

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File .\Test-CampaignContract.ps1

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File .\Test-CampaignContract.ps1 `
        -CandidateCommit 0123456789abcdef0123456789abcdef01234567

.NOTES
    Exit codes
        0   every check passed
        1   at least one check failed
        11  the parser is unavailable or this is not Windows PowerShell 5.1

    Each check prints PASS or FAIL with the reason. A failure here blocks native
    execution; it does not itself execute anything.
#>
[CmdletBinding()]
param(
    [string]$CandidateCommit = ''
)

$ErrorActionPreference = 'Stop'

Write-Host ''
Write-Host 'WP03: campaign contract verification (no launch)' -ForegroundColor Cyan
Write-Host ''

if ($PSVersionTable.PSVersion.Major -ne 5) {
    Write-Host ("  This stage must run under Windows PowerShell 5.1 to be a 5.1 claim. " +
        "This host reports $($PSVersionTable.PSVersion).") -ForegroundColor Red
    exit 11
}

$failures = 0
$passes = 0

function Write-Check {
    param([string]$Name, [bool]$Ok, [string]$Detail = '')
    if ($Ok) {
        $script:passes++
        Write-Host "  PASS  $Name" -ForegroundColor Green
    }
    else {
        $script:failures++
        Write-Host "  FAIL  $Name" -ForegroundColor Red
        if ($Detail) { Write-Host "        $Detail" -ForegroundColor Red }
    }
}

$scriptRoot = $PSScriptRoot

# --------------------------------------------------------------------------
# 1. Real parser results, every campaign script
# --------------------------------------------------------------------------
Write-Host '1. Parser results (Windows PowerShell 5.1)' -ForegroundColor White

$scripts = @(Get-ChildItem -LiteralPath $scriptRoot -Filter '*.ps1' -File | Sort-Object Name)
if ($scripts.Count -eq 0) {
    Write-Check 'campaign scripts found' $false "no .ps1 files in $scriptRoot"
}
else {
    foreach ($script in $scripts) {
        $tokens = $null
        $errors = $null
        try {
            [void][System.Management.Automation.Language.Parser]::ParseFile(
                $script.FullName, [ref]$tokens, [ref]$errors)
        }
        catch {
            Write-Check "$($script.Name) parses" $false $_.Exception.Message
            continue
        }
        if ($errors -and $errors.Count -gt 0) {
            $first = $errors[0]
            Write-Check "$($script.Name) parses" $false (
                "$($errors.Count) error(s); first at line $($first.Extent.StartLineNumber): $($first.Message)")
        }
        else {
            Write-Check "$($script.Name) parses" $true
        }
    }
}

# --------------------------------------------------------------------------
# 2. The helpers load, and the storage fingerprint has the documented shape
# --------------------------------------------------------------------------
Write-Host ''
Write-Host '2. Storage fingerprint construction' -ForegroundColor White

. (Join-Path $scriptRoot 'Wp03AcceptanceCommon.ps1')

$scratch = Join-Path ([System.IO.Path]::GetTempPath()) ("aether-wp03-contract-" + [guid]::NewGuid().ToString('N'))
$syntheticDb = Join-Path $scratch 'tasks.sqlite3'
$sidecars = @('-journal', '-wal', '-shm', '-wal-journal')

$fingerprint = $null
$comparison = $null
try {
    New-Item -ItemType Directory -Path $scratch -Force | Out-Null

    # The six situations the contract must distinguish. Each is exercised as a
    # separate fingerprint taken here and compared against the empty baseline.
    $empty = Get-StorageFingerprint -Path $syntheticDb

    $shapeError = Test-StorageFingerprintShape -Fingerprint $empty -ExpectedPath $syntheticDb
    Write-Check 'an all-absent fingerprint is well formed' ($null -eq $shapeError) $shapeError

    Write-Check 'the fingerprint exposes path and files' (
        $null -ne $empty.PSObject.Properties['path'] -and $null -ne $empty.PSObject.Properties['files']
    )
    Write-Check 'the fingerprint has exactly five members' (@($empty.files).Count -eq 5) (
        "observed $(@($empty.files).Count)")

    $expectedPaths = @($syntheticDb) + @($sidecars | ForEach-Object { "$syntheticDb$_" })
    $observedPaths = @($empty.files | ForEach-Object { [string]$_.path })
    Write-Check 'members are the database and its four sidecars, in order' (
        ($observedPaths -join '|') -eq ($expectedPaths -join '|')
    ) ("observed: $($observedPaths -join ', ')")

    Write-Check 'the consumers read path/files, not a second schema' (
        $null -eq $empty.PSObject.Properties['applicationDatabase'] -and
        $null -eq $empty.PSObject.Properties['databaseSha256'] -and
        $null -eq $empty.PSObject.Properties['sidecarFingerprints']
    ) 'the fingerprint must not also present the schema its consumers used to read'

    # ---- unchanged: comparison against itself ----
    $comparison = Compare-StorageFingerprint -Expected $empty -Actual $empty
    Write-Check 'unchanged storage compares equal' $comparison.Ok ($comparison.Differences -join '; ')

    # ---- database creation ----
    [System.IO.File]::WriteAllText($syntheticDb, 'database v1')
    $created = Get-StorageFingerprint -Path $syntheticDb
    $comparison = Compare-StorageFingerprint -Expected $empty -Actual $created
    Write-Check 'database creation is detected' (-not $comparison.Ok) 'creation was not reported'

    # ---- unchanged after creation ----
    $comparison = Compare-StorageFingerprint -Expected $created -Actual (Get-StorageFingerprint -Path $syntheticDb)
    Write-Check 'an unchanged database compares equal' $comparison.Ok ($comparison.Differences -join '; ')

    # ---- mutation ----
    [System.IO.File]::WriteAllText($syntheticDb, 'database v2 - different length')
    $comparison = Compare-StorageFingerprint -Expected $created -Actual (Get-StorageFingerprint -Path $syntheticDb)
    Write-Check 'database mutation is detected' (
        (-not $comparison.Ok) -and (($comparison.Differences -join ' ') -match 'content changed')
    ) ($comparison.Differences -join '; ')

    # ---- deletion ----
    $afterMutation = Get-StorageFingerprint -Path $syntheticDb
    Remove-Item -LiteralPath $syntheticDb -Force
    $comparison = Compare-StorageFingerprint -Expected $afterMutation -Actual (Get-StorageFingerprint -Path $syntheticDb)
    Write-Check 'database deletion is detected' (
        (-not $comparison.Ok) -and (($comparison.Differences -join ' ') -match 'presence changed')
    ) ($comparison.Differences -join '; ')

    # ---- sidecar creation ----
    [System.IO.File]::WriteAllText($syntheticDb, 'database v1')
    $baseline = Get-StorageFingerprint -Path $syntheticDb
    [System.IO.File]::WriteAllText("$syntheticDb-wal", 'write-ahead log')
    $comparison = Compare-StorageFingerprint -Expected $baseline -Actual (Get-StorageFingerprint -Path $syntheticDb)
    Write-Check 'sidecar creation is detected' (
        (-not $comparison.Ok) -and (($comparison.Differences -join ' ') -match '-wal')
    ) ($comparison.Differences -join '; ')

    # ---- sidecar deletion ----
    $withWal = Get-StorageFingerprint -Path $syntheticDb
    Remove-Item -LiteralPath "$syntheticDb-wal" -Force
    $comparison = Compare-StorageFingerprint -Expected $withWal -Actual (Get-StorageFingerprint -Path $syntheticDb)
    Write-Check 'sidecar deletion is detected' (-not $comparison.Ok) ($comparison.Differences -join '; ')

    # ---- malformed baselines must fail closed ----
    $comparison = Compare-StorageFingerprint -Expected $null -Actual (Get-StorageFingerprint -Path $syntheticDb)
    Write-Check 'a missing baseline fails closed' (
        (-not $comparison.Ok) -and (($comparison.Differences -join ' ') -match 'invalid')
    ) ($comparison.Differences -join '; ')

    $malformed = [pscustomobject]@{ path = $syntheticDb }
    $comparison = Compare-StorageFingerprint -Expected $malformed -Actual (Get-StorageFingerprint -Path $syntheticDb)
    Write-Check 'a baseline with no files array fails closed' (-not $comparison.Ok) 'it was accepted'

    $truncated = [pscustomobject]@{ path = $syntheticDb; files = @($baseline.files[0]) }
    $comparison = Compare-StorageFingerprint -Expected $truncated -Actual $baseline
    Write-Check 'a baseline with fewer than five members fails closed' (
        (-not $comparison.Ok) -and (($comparison.Differences -join ' ') -match '5 are required')
    ) ($comparison.Differences -join '; ')

    $duplicated = [pscustomobject]@{
        path  = $syntheticDb
        files = @($baseline.files) + @($baseline.files[0])
    }
    $shapeError = Test-StorageFingerprintShape -Fingerprint $duplicated
    Write-Check 'a baseline with a duplicate member fails closed' (
        $null -ne $shapeError -and $shapeError -match 'twice'
    ) [string]$shapeError

    $wrongPath = [pscustomobject]@{ path = 'C:\somewhere\else\tasks.sqlite3'; files = @($baseline.files) }
    $comparison = Compare-StorageFingerprint -Expected $baseline -Actual $wrongPath
    Write-Check 'a fingerprint for another path fails closed' (-not $comparison.Ok) 'it was accepted'
}
catch {
    Write-Check 'storage fingerprint checks completed' $false $_.Exception.Message
}

# --------------------------------------------------------------------------
# 3. Workspace inventory: added and removed files
# --------------------------------------------------------------------------
Write-Host ''
Write-Host '3. Workspace inventory comparison' -ForegroundColor White

$workspace = Join-Path $scratch 'synthetic-workspace'
try {
    New-Item -ItemType Directory -Path $workspace -Force | Out-Null
    [System.IO.File]::WriteAllText((Join-Path $workspace 'metadata.txt'), 'metadata')
    [System.IO.File]::WriteAllText((Join-Path $workspace 'notes.md'), 'notes')

    $inventory = [ordered]@{}
    foreach ($file in @(Get-ChildItem -LiteralPath $workspace -File)) {
        $inventory[$file.FullName] = Get-Sha256 -Path $file.FullName
    }
    $baselineInventory = [pscustomobject]$inventory

    $result = Compare-WorkspaceInventory -WorkspacePath $workspace -Baseline $baselineInventory
    Write-Check 'an unchanged workspace compares equal' $result.Ok ($result.Error)

    $result = Compare-WorkspaceInventory -WorkspacePath $workspace -Baseline $null
    Write-Check 'a missing workspace baseline fails closed' (
        (-not $result.Ok) -and $result.Error
    ) 'a missing baseline was accepted'

    [System.IO.File]::WriteAllText((Join-Path $workspace 'extra.txt'), 'unexpected')
    $result = Compare-WorkspaceInventory -WorkspacePath $workspace -Baseline $baselineInventory
    Write-Check 'an ADDED workspace file is detected' (
        (-not $result.Ok) -and (@($result.Added).Count -eq 1)
    ) "added=$(@($result.Added) -join ',')"
    Remove-Item -LiteralPath (Join-Path $workspace 'extra.txt') -Force

    Remove-Item -LiteralPath (Join-Path $workspace 'notes.md') -Force
    $result = Compare-WorkspaceInventory -WorkspacePath $workspace -Baseline $baselineInventory
    Write-Check 'a REMOVED workspace file is detected' (
        (-not $result.Ok) -and (@($result.Removed).Count -eq 1)
    ) "removed=$(@($result.Removed) -join ',')"

    [System.IO.File]::WriteAllText((Join-Path $workspace 'metadata.txt'), 'tampered')
    $result = Compare-WorkspaceInventory -WorkspacePath $workspace -Baseline $baselineInventory
    Write-Check 'a CHANGED workspace file is detected' (
        (-not $result.Ok) -and (@($result.Changed).Count -eq 1)
    ) "changed=$(@($result.Changed) -join ',')"
}
catch {
    Write-Check 'workspace inventory checks completed' $false $_.Exception.Message
}
finally {
    if (Test-Path -LiteralPath $scratch) {
        Remove-Item -LiteralPath $scratch -Recurse -Force -ErrorAction SilentlyContinue
    }
}

# --------------------------------------------------------------------------
# 4. Guard presence: duplicate launch, initialization, preparation-only
# --------------------------------------------------------------------------
Write-Host ''
Write-Host '4. Stage guards' -ForegroundColor White

$launchText = Get-Content -LiteralPath (Join-Path $scriptRoot 'Start-IsolatedSession.ps1') -Raw
$pairingText = Get-Content -LiteralPath (Join-Path $scriptRoot 'Test-IsolatedPairing.ps1') -Raw
$driverText = Get-Content -LiteralPath (Join-Path $scriptRoot 'Invoke-MetadataOnlyCampaign.ps1') -Raw

Write-Check 'the launch stage initializes $repo and $layout' (
    $launchText -match '(?m)^\$repo = Get-RepoRoot' -and $launchText -match '(?m)^\$layout = Get-CampaignLayout'
) 'an uninitialized variable would be $null at first use'

Write-Check 'the pairing stage initializes $repo and $layout' (
    $pairingText -match '(?m)^\$repo = Get-RepoRoot' -and $pairingText -match '(?m)^\$layout = Get-CampaignLayout'
) 'an uninitialized variable would be $null at first use'

Write-Check 'the launch stage refuses a previously launched root' (
    $launchText -match 'has already been launched' -and $launchText -match '-Code 27'
) 'duplicate launch must be refused before any baseline is captured'

Write-Check 'the driver cannot launch' (
    $driverText -notmatch 'Start-Process' -and $driverText -notmatch 'Start-Sleep'
) 'the preparation driver must not start a process or wait into one'

Write-Check 'no script builds a command with backtick-quote continuations' (
    $launchText -notmatch '``"' -and $driverText -notmatch '`"'
) 'a backtick inside a double-quoted string is an escape, not a continuation'

# --------------------------------------------------------------------------
# 5. Approved artifact identity
# --------------------------------------------------------------------------
Write-Host ''
Write-Host '5. Approved artifact identity' -ForegroundColor White

$approvedCanonical = '0edd3d7dc9f6ef0d2bf33b2f23e20225bcf0a6e1ef07b95ecd4f6a2223d0ff1d'
$approvedInventory = '6c291e1ab084c119a4bab30aab2efca20f51694354346009beefde8c673863d6'
$repoRoot = Split-Path -Parent (Split-Path -Parent $scriptRoot)
$identityPath = Join-Path $repoRoot 'docs\engineering\WP03_VSIX_ARTIFACT_IDENTITY.json'

if (-not (Test-Path -LiteralPath $identityPath -PathType Leaf)) {
    Write-Check 'the accepted identity record exists' $false $identityPath
}
else {
    $record = Get-Content -LiteralPath $identityPath -Raw | ConvertFrom-Json
    Write-Check 'the record is ACCEPTED' ([string]$record.status -eq 'ACCEPTED') ([string]$record.status)
    Write-Check 'the record carries the approved canonical digest' (
        [string]$record.artifact.canonicalSha256 -eq $approvedCanonical
    ) ([string]$record.artifact.canonicalSha256)
    Write-Check 'the record carries the approved inventory digest' (
        [string]$record.artifact.inventorySha256 -eq $approvedInventory
    ) ([string]$record.artifact.inventorySha256)

    $inventoryPath = Join-Path $repoRoot 'apps\vscode-extension\aether-private-companion-0.1.0.inventory.json'
    if (Test-Path -LiteralPath $inventoryPath -PathType Leaf) {
        $inventory = Get-Content -LiteralPath $inventoryPath -Raw | ConvertFrom-Json
        Write-Check 'the staged inventory matches the approved digest' (
            [string]$inventory.inventorySha256 -eq $approvedInventory
        ) ([string]$inventory.inventorySha256)
    }
    else {
        Write-Check 'the staged inventory exists' $false $inventoryPath
    }
}

if ($CandidateCommit) {
    if ($CandidateCommit -notmatch '^[0-9a-fA-F]{40}$') {
        Write-Check 'the supplied candidate is a full 40-hex SHA' $false $CandidateCommit
    }
    else {
        Write-Check 'the supplied candidate is a full 40-hex SHA' $true
    }
}

# --------------------------------------------------------------------------
# Verdict
# --------------------------------------------------------------------------
Write-Host ''
Write-Host 'Verdict' -ForegroundColor White
Write-Host "  passed  $passes" -ForegroundColor Green
if ($failures -gt 0) {
    Write-Host "  failed  $failures" -ForegroundColor Red
}
else {
    Write-Host '  failed  0' -ForegroundColor Green
}
Write-Host ''
Write-Host '  No Electron or VS Code process was started by this stage.' -ForegroundColor Gray
Write-Host '  A clean result establishes parsing, the data contracts and the guards.' -ForegroundColor Gray
Write-Host '  It does not establish that a campaign runs, and authorizes nothing.' -ForegroundColor Gray
Write-Host ''

if ($failures -gt 0) { exit 1 }
exit 0
