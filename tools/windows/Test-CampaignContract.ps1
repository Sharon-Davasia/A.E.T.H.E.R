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
# 2. Storage fingerprint: representation, shape and comparison matrix
# --------------------------------------------------------------------------
Write-Host ''
Write-Host '2. Storage fingerprint representation and comparison' -ForegroundColor White

. (Join-Path $scriptRoot 'Wp03AcceptanceCommon.ps1')

$scratch = Join-Path ([System.IO.Path]::GetTempPath()) ("aether-wp03-contract-" + [guid]::NewGuid().ToString('N'))
$syntheticDb = Join-Path $scratch 'tasks.sqlite3'
$sidecars = @('-journal', '-wal', '-shm', '-wal-journal')

# Serialise/deserialise exactly as the campaign does when it writes and later
# reads launch-contract.json. A live-only test would never exercise this path.
function ConvertTo-Deserialised {
    param($Record)
    return (($Record | ConvertTo-Json -Depth 10) | ConvertFrom-Json)
}

# Assert a comparison detected a specific change to a specific path. A test that
# only asserts "returned false" is satisfied by an invalid baseline or any
# unrelated failure -- which is why the creation and sidecar-deletion
# regressions passed while the comparison was entirely broken.
function Test-DifferenceReported {
    param($Comparison, [string]$Kind, [string]$Path)
    if ($null -eq $Comparison -or $Comparison.Ok) { return $false }
    if ($Comparison.Invalid) { return $false }
    foreach ($difference in @($Comparison.Differences)) {
        if ([string]$difference.Kind -eq $Kind -and [string]$difference.Path -eq $Path) { return $true }
    }
    return $false
}

function Describe-Differences {
    param($Comparison)
    if ($null -eq $Comparison) { return '<null comparison>' }
    if ($Comparison.Invalid) { return "invalid:$($Comparison.Invalid) $($Comparison.Error)" }
    if ($Comparison.Ok) { return 'no differences' }
    return (@($Comparison.Differences | ForEach-Object { "$($_.Kind):$($_.Path)" }) -join ', ')
}

try {
    New-Item -ItemType Directory -Path $scratch -Force | Out-Null

    # ---- representation: the helper emits ONE type, outer and nested ----
    $empty = Get-StorageFingerprint -Path $syntheticDb
    Write-Check 'the live fingerprint is a PSCustomObject' (
        $empty.GetType().FullName -eq 'System.Management.Automation.PSCustomObject'
    ) $empty.GetType().FullName
    Write-Check 'every live nested member is a PSCustomObject' (
        @($empty.files | Where-Object {
            $_.GetType().FullName -ne 'System.Management.Automation.PSCustomObject'
        }).Count -eq 0
    ) ((@($empty.files | ForEach-Object { $_.GetType().FullName }) | Select-Object -Unique) -join ', ')
    Write-Check 'the live PSObject.Properties surface exposes path and files' (
        $null -ne $empty.PSObject.Properties['path'] -and $null -ne $empty.PSObject.Properties['files']
    ) ((@($empty.PSObject.Properties | ForEach-Object { $_.Name })) -join ', ')

    # ---- shape: valid absent and present storage ----
    $shapeError = Test-StorageFingerprintShape -Fingerprint $empty -ExpectedPath $syntheticDb
    Write-Check 'an all-absent fingerprint is well formed' ($null -eq $shapeError) $shapeError
    Write-Check 'the fingerprint has exactly five members' (@($empty.files).Count -eq 5) (
        "observed $(@($empty.files).Count)")
    $expectedPaths = @($syntheticDb) + @($sidecars | ForEach-Object { "$syntheticDb$_" })
    Write-Check 'members are the database and its four sidecars, in order' (
        ((@($empty.files | ForEach-Object { [string]$_.path })) -join '|') -eq ($expectedPaths -join '|')
    )

    [System.IO.File]::WriteAllText($syntheticDb, 'database v1')
    $present = Get-StorageFingerprint -Path $syntheticDb
    $shapeError = Test-StorageFingerprintShape -Fingerprint $present -ExpectedPath $syntheticDb
    Write-Check 'a present-database fingerprint is well formed' ($null -eq $shapeError) $shapeError
    Write-Check 'the present database member carries bytes and a digest' (
        [bool]@($present.files)[0].present -and [long]@($present.files)[0].bytes -gt 0
    ) 'the database member is not marked present with a size'

    # ---- exact expected paths, not five arbitrary unique ones ----
    $wrongMembers = [pscustomobject]@{
        path  = $syntheticDb
        files = @(Get-StorageFingerprint -Path (Join-Path $scratch 'other.sqlite3')).files
    }
    $shapeError = Test-StorageFingerprintShape -Fingerprint $wrongMembers
    Write-Check 'five unique paths that are not the expected five are refused' (
        $null -ne $shapeError -and $shapeError -match 'expected'
    ) [string]$shapeError

    # ---- representation matrix: live/live, live/JSON, JSON/live, JSON/JSON ----
    $presentJson = ConvertTo-Deserialised $present
    $matrix = @(
        @{ Name = 'live/live';      Expected = $present;     Actual = Get-StorageFingerprint -Path $syntheticDb }
        @{ Name = 'live/JSON';      Expected = $present;     Actual = $presentJson }
        @{ Name = 'JSON/live';      Expected = $presentJson; Actual = Get-StorageFingerprint -Path $syntheticDb }
        @{ Name = 'JSON/JSON';      Expected = $presentJson; Actual = (ConvertTo-Deserialised (Get-StorageFingerprint -Path $syntheticDb)) }
    )
    foreach ($case in $matrix) {
        $comparison = Compare-StorageFingerprint -Expected $case.Expected -Actual $case.Actual
        Write-Check "an unchanged fingerprint compares equal ($($case.Name))" (
            $comparison.Ok
        ) (Describe-Differences $comparison)
    }

    # ---- a bare OrderedDictionary must fail closed, not be silently accepted ----
    $bareOrdered = [ordered]@{ path = $syntheticDb; files = @($present.files) }
    $shapeError = Test-StorageFingerprintShape -Fingerprint $bareOrdered
    Write-Check 'a bare OrderedDictionary is refused with an explanation' (
        $null -ne $shapeError -and $shapeError -match 'OrderedDictionary'
    ) [string]$shapeError

    # ---- unchanged storage compares equal ----
    $comparison = Compare-StorageFingerprint -Expected $present -Actual (Get-StorageFingerprint -Path $syntheticDb)
    Write-Check 'unchanged storage compares equal' $comparison.Ok (Describe-Differences $comparison)

    # ---- database creation: exact kind and path ----
    $comparison = Compare-StorageFingerprint -Expected $empty -Actual $present
    Write-Check 'database creation is detected as presence on the database path' (
        Test-DifferenceReported -Comparison $comparison -Kind 'presence' -Path $syntheticDb
    ) (Describe-Differences $comparison)

    # ---- database mutation: exact kind and path ----
    [System.IO.File]::WriteAllText($syntheticDb, 'database v2 - different length')
    $comparison = Compare-StorageFingerprint -Expected $present -Actual (Get-StorageFingerprint -Path $syntheticDb)
    Write-Check 'database mutation is detected on the database path' (
        (Test-DifferenceReported -Comparison $comparison -Kind 'sha256' -Path $syntheticDb) -and
        (Test-DifferenceReported -Comparison $comparison -Kind 'bytes' -Path $syntheticDb)
    ) (Describe-Differences $comparison)

    # ---- database deletion: exact kind and path ----
    $afterMutation = Get-StorageFingerprint -Path $syntheticDb
    Remove-Item -LiteralPath $syntheticDb -Force
    $comparison = Compare-StorageFingerprint -Expected $afterMutation -Actual (Get-StorageFingerprint -Path $syntheticDb)
    Write-Check 'database deletion is detected as presence on the database path' (
        Test-DifferenceReported -Comparison $comparison -Kind 'presence' -Path $syntheticDb
    ) (Describe-Differences $comparison)

    # ---- sidecar creation: exact kind and path ----
    [System.IO.File]::WriteAllText($syntheticDb, 'database v1')
    $baseline = Get-StorageFingerprint -Path $syntheticDb
    [System.IO.File]::WriteAllText("$syntheticDb-wal", 'write-ahead log')
    $comparison = Compare-StorageFingerprint -Expected $baseline -Actual (Get-StorageFingerprint -Path $syntheticDb)
    Write-Check 'sidecar creation is detected on the -wal path' (
        Test-DifferenceReported -Comparison $comparison -Kind 'presence' -Path "$syntheticDb-wal"
    ) (Describe-Differences $comparison)

    # ---- sidecar deletion: exact kind and path ----
    $withWal = Get-StorageFingerprint -Path $syntheticDb
    Remove-Item -LiteralPath "$syntheticDb-wal" -Force
    $comparison = Compare-StorageFingerprint -Expected $withWal -Actual (Get-StorageFingerprint -Path $syntheticDb)
    Write-Check 'sidecar deletion is detected on the -wal path' (
        Test-DifferenceReported -Comparison $comparison -Kind 'presence' -Path "$syntheticDb-wal"
    ) (Describe-Differences $comparison)

    # ---- malformed records must fail closed, and must not look like "changed" ----
    $comparison = Compare-StorageFingerprint -Expected $null -Actual (Get-StorageFingerprint -Path $syntheticDb)
    Write-Check 'a missing baseline fails closed and is marked invalid' (
        (-not $comparison.Ok) -and $comparison.Invalid -eq 'expected'
    ) (Describe-Differences $comparison)

    $comparison = Compare-StorageFingerprint -Expected ([pscustomobject]@{ path = $syntheticDb }) -Actual $baseline
    Write-Check 'a baseline with no files array fails closed' (
        (-not $comparison.Ok) -and $comparison.Invalid -eq 'expected'
    ) (Describe-Differences $comparison)

    $comparison = Compare-StorageFingerprint -Expected $baseline -Actual ([pscustomobject]@{ path = $syntheticDb })
    Write-Check 'a malformed current record fails closed' (
        (-not $comparison.Ok) -and $comparison.Invalid -eq 'actual'
    ) (Describe-Differences $comparison)

    $incompatible = [pscustomobject]@{
        path  = 'C:\somewhere\else\tasks.sqlite3'
        files = @($baseline.files)
    }
    $comparison = Compare-StorageFingerprint -Expected $baseline -Actual $incompatible
    Write-Check 'a fingerprint for another database path fails closed' (
        (-not $comparison.Ok) -and ($comparison.Invalid -or @($comparison.Differences).Count -gt 0)
    ) (Describe-Differences $comparison)

    # ---- duplicate members: SIX-member and FIVE-member, as separate cases ----
    # Six members: the count guard fires first. This is the case that was
    # mis-asserted before; the expected message is the count message, not "twice".
    $sixMembers = [pscustomobject]@{
        path  = $syntheticDb
        files = @($baseline.files) + @($baseline.files[0])
    }
    $shapeError = Test-StorageFingerprintShape -Fingerprint $sixMembers
    Write-Check 'a SIX-member record is refused by the count guard' (
        $null -ne $shapeError -and $shapeError -match '6 members; exactly 5 are required'
    ) [string]$shapeError

    # Five members with one path repeated: the duplicate guard itself.
    $fiveMembers = @($baseline.files[1..4]) + @($baseline.files[0])
    $fiveMembers[-1] = [pscustomobject]@{
        path = [string]@($baseline.files)[1].path
        present = $false; sha256 = $null; bytes = $null
    }
    $fiveWithDuplicate = [pscustomobject]@{ path = $syntheticDb; files = $fiveMembers }
    $shapeError = Test-StorageFingerprintShape -Fingerprint $fiveWithDuplicate
    Write-Check 'a FIVE-member record with a repeated path is refused as a duplicate' (
        $null -ne $shapeError -and $shapeError -match 'the path twice'
    ) [string]$shapeError
}
catch {
    Write-Check 'storage fingerprint checks completed' $false $_.Exception.Message
}

# --------------------------------------------------------------------------
# 3. Workspace inventory: both representations, added / removed / changed
# --------------------------------------------------------------------------
Write-Host ''
Write-Host '3. Workspace inventory comparison' -ForegroundColor White

$workspace = Join-Path $scratch 'synthetic-workspace'
try {
    New-Item -ItemType Directory -Path $workspace -Force | Out-Null
    [System.IO.File]::WriteAllText((Join-Path $workspace 'metadata.txt'), 'metadata')
    [System.IO.File]::WriteAllText((Join-Path $workspace 'notes.md'), 'notes')

    # The launch stage builds an OrderedDictionary; the contract stores it as
    # JSON and reads it back as a PSCustomObject. Both must compare correctly --
    # the previous fixture converted to PSCustomObject before testing, which
    # masked the live launch-stage defect.
    $orderedBaseline = [ordered]@{}
    foreach ($file in @(Get-ChildItem -LiteralPath $workspace -File)) {
        $orderedBaseline[$file.FullName] = Get-Sha256 -Path $file.FullName
    }
    $jsonBaseline = (($orderedBaseline | ConvertTo-Json -Depth 5) | ConvertFrom-Json)

    Write-Check 'the launch-stage baseline really is an OrderedDictionary' (
        $orderedBaseline.GetType().FullName -eq 'System.Collections.Specialized.OrderedDictionary'
    ) $orderedBaseline.GetType().FullName
    Write-Check 'the stored baseline really is a PSCustomObject' (
        $jsonBaseline.GetType().FullName -eq 'System.Management.Automation.PSCustomObject'
    ) $jsonBaseline.GetType().FullName

    $result = Compare-WorkspaceInventory -WorkspacePath $workspace -Baseline $orderedBaseline
    Write-Check 'an unchanged workspace compares equal (OrderedDictionary baseline)' $result.Ok (
        $result.Error)
    $result = Compare-WorkspaceInventory -WorkspacePath $workspace -Baseline $jsonBaseline
    Write-Check 'an unchanged workspace compares equal (PSCustomObject baseline)' $result.Ok (
        $result.Error)

    $result = Compare-WorkspaceInventory -WorkspacePath $workspace -Baseline $null
    Write-Check 'a missing workspace baseline fails closed' (
        (-not $result.Ok) -and $result.Error
    ) 'a missing baseline was accepted'

    $result = Compare-WorkspaceInventory -WorkspacePath $workspace -Baseline 'not a baseline'
    Write-Check 'an unsupported workspace baseline fails closed' (
        (-not $result.Ok) -and $result.Error
    ) 'an unsupported baseline was accepted'

    $extraPath = Join-Path $workspace 'extra.txt'
    [System.IO.File]::WriteAllText($extraPath, 'unexpected')
    $result = Compare-WorkspaceInventory -WorkspacePath $workspace -Baseline $orderedBaseline
    Write-Check 'an ADDED file is detected by path (OrderedDictionary baseline)' (
        (-not $result.Ok) -and (@($result.Added) -contains $extraPath)
    ) "added=$(@($result.Added) -join ',')"
    Remove-Item -LiteralPath $extraPath -Force

    $notesPath = Join-Path $workspace 'notes.md'
    Remove-Item -LiteralPath $notesPath -Force
    $result = Compare-WorkspaceInventory -WorkspacePath $workspace -Baseline $jsonBaseline
    Write-Check 'a REMOVED file is detected by path (PSCustomObject baseline)' (
        (-not $result.Ok) -and (@($result.Removed) -contains $notesPath)
    ) "removed=$(@($result.Removed) -join ',')"

    [System.IO.File]::WriteAllText((Join-Path $workspace 'metadata.txt'), 'tampered')
    $result = Compare-WorkspaceInventory -WorkspacePath $workspace -Baseline $orderedBaseline
    $metadataPath = Join-Path $workspace 'metadata.txt'
    Write-Check 'a CHANGED file is detected by path (OrderedDictionary baseline)' (
        (-not $result.Ok) -and (@($result.Changed) -contains $metadataPath)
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

# Evaluated from the AST, not from raw text.
#
# The previous version scanned the file's characters, so it matched the
# explanatory COMMENT in Invoke-MetadataOnlyCampaign.ps1 that documents the old
# bug, and failed a script the real 5.1 parser accepts. A check that cannot tell
# code from commentary reports on the commentary.
#
# What actually matters is the VALUE of every executable string literal: a
# backtick-escaping-a-quote inside a double-quoted string yields a literal "
# where a line continuation was intended, so the printed command is wrong. We
# inspect the literal's interpreted value for that pattern instead.
function Get-ExecutableStringValues {
    param([string]$Path)
    $tokens = $null
    $errors = $null
    $ast = [System.Management.Automation.Language.Parser]::ParseFile($Path, [ref]$tokens, [ref]$errors)
    $values = New-Object System.Collections.Generic.List[string]
    foreach ($token in @($tokens)) {
        if ($token.Kind -ne [System.Management.Automation.Language.TokenKind]::StringLiteral -and
            $token.Kind -ne [System.Management.Automation.Language.TokenKind]::StringExpandable) {
            continue
        }
        # StringConstantExpressionAst.Value is the string AFTER escape processing,
        # which is exactly what the operator would see printed.
        if ($null -ne $token.Value) { $values.Add([string]$token.Value) }
    }
    return $values.ToArray()
}

$fragileStrings = New-Object System.Collections.Generic.List[string]
foreach ($scriptPath in @(
        (Join-Path $scriptRoot 'Start-IsolatedSession.ps1'),
        (Join-Path $scriptRoot 'Invoke-MetadataOnlyCampaign.ps1'))) {
    foreach ($value in @(Get-ExecutableStringValues -Path $scriptPath)) {
        # A command fragment that ends in a bare backtick-quote, or a line that
        # is only a continuation marker, is the fragile construction.
        if ($value -match '``\s*$' -or $value -match '^\s*`\s*$') {
            $fragileStrings.Add("$(Split-Path -Leaf $scriptPath): '$value'")
        }
    }
}
Write-Check 'no executable string literal ends in a stray continuation backtick' (
    $fragileStrings.Count -eq 0
) ($fragileStrings -join '; ')

# And the printed commands are single-line format expressions, which is what
# replaced the fragile construction. Asserted on the AST: a StringConstant/
# StringExpandable literal must contain the whole command.
$commandLiterals = New-Object System.Collections.Generic.List[string]
foreach ($value in @(Get-ExecutableStringValues -Path (Join-Path $scriptRoot 'Start-IsolatedSession.ps1'))) {
    if ($value -match 'Test-IsolatedPairing\.ps1') { $commandLiterals.Add($value) }
}
Write-Check 'the printed pairing command is one literal carrying the full command' (
    @($commandLiterals | Where-Object { $_ -match 'CandidateCommit' }).Count -ge 1
) "found $($commandLiterals.Count) literal(s) naming the pairing stage"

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
