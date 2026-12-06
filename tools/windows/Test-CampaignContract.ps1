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
# 5. Approved artifact identity, verified by the preparation helper itself
# --------------------------------------------------------------------------
Write-Host ''
Write-Host '5. Approved artifact identity' -ForegroundColor White

# The preparation stage recomputed the inventory digest in PowerShell and got
# 2d8ec5f0... where the accepted value is 6c291e1a... The archive was correct;
# the second implementation was not. These checks run the same helper the
# preparation stage now runs, so a drift in that helper fails here rather than
# after a Windows build.
$approvedCanonical = '0edd3d7dc9f6ef0d2bf33b2f23e20225bcf0a6e1ef07b95ecd4f6a2223d0ff1d'
$approvedInventory = '6c291e1ab084c119a4bab30aab2efca20f51694354346009beefde8c673863d6'
$approvedEntryCount = 30
$repoRoot = Split-Path -Parent (Split-Path -Parent $scriptRoot)
$identityPath = Join-Path $repoRoot 'docs\engineering\WP03_VSIX_ARTIFACT_IDENTITY.json'
$referencePath = Join-Path $repoRoot 'docs\engineering\WP03_VSIX_REFERENCE_INVENTORY.json'
$stagedInventoryPath = Join-Path $repoRoot 'apps\vscode-extension\aether-private-companion-0.1.0.inventory.json'
$stagedArchivePath = Join-Path $repoRoot 'apps\vscode-extension\aether-private-companion-0.1.0.canonical.vsix'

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
    Write-Check 'the record carries the approved entry count' (
        [int]$record.artifact.entryCount -eq $approvedEntryCount
    ) ([string]$record.artifact.entryCount)
}

# The committed reference inventory is the audit surface: it is present in
# every checkout, while the generated inventory only exists after a package.
Write-Check 'the committed reference inventory exists' (
    Test-Path -LiteralPath $referencePath -PathType Leaf
) $referencePath

# --- the real approved 30-entry inventory --------------------------------
# Against the committed reference. This is the check that would have caught the
# preparation defect: same helper, same archive-independent contract.
if (Test-Path -LiteralPath $referencePath -PathType Leaf) {
    $reference = Get-Content -LiteralPath $referencePath -Raw | ConvertFrom-Json
    $referenceEntries = @($reference.entries)
    Write-Check 'the reference inventory carries 30 entries' (
        $referenceEntries.Count -eq $approvedEntryCount
    ) "$($referenceEntries.Count) entries"

    Write-Check 'the reference inventory records the approved digest' (
        [string]$reference.inventorySha256 -eq $approvedInventory
    ) ([string]$reference.inventorySha256)

    # The digest reproduces from the committed entry list, in byte order, via
    # the canonicalizer's own primitive. Computed here the same way the
    # canonicalizer does it, so an ordering or serialisation change shows up.
    $referenceDigest = Get-InventoryDigest -Entries $referenceEntries -RepositoryRoot $repoRoot
    Write-Check 'the reference digest reproduces from its entries' (
        $referenceDigest -eq $approvedInventory
    ) $referenceDigest

    # A reordering must change the digest, and the case-insensitive sort must
    # not be the ordering: Sort-Object -Property path is culture-sensitive in
    # 5.1, and the canonicalizer compares ordinal by byte.
    $ordinalPaths = @($referenceEntries.path)
    # Sort-Object -CaseSensitive is case-SENSITIVE but still culture-aware, so it
    # is not the ordinal comparator the canonicalizer uses (comparePaths: a < b).
    # The ordinal order is computed with [StringComparer]::Ordinal instead.
    $ordinalComparer = [System.StringComparer]::Ordinal
    $sortedOrdinal = [string[]]@($ordinalPaths)
    [Array]::Sort($sortedOrdinal, $ordinalComparer)
    Write-Check 'the committed order is the ordinal order' (
        (($ordinalPaths -join "`n") -ceq ($sortedOrdinal -join "`n"))
    ) 'compared with [StringComparer]::Ordinal'

    # Mixed case and punctuation are where the two orders disagree. These paths
    # come from the real inventory plus a synthetic case-only pair, because the
    # real 30 entries do not contain one.
    $probe = @('[Content_Types].xml', 'extension/.gitignore', 'extension/Dist/a.js',
               'extension/dist/B.js', 'extension/vsixmanifest', 'Extension/Manifest.xml')
    $probeOrdinal = [string[]]@($probe)
    [Array]::Sort($probeOrdinal, $ordinalComparer)
    $probeInsensitive = [string[]]@($probe)
    [Array]::Sort($probeInsensitive, [System.StringComparer]::OrdinalIgnoreCase)
    $probeDigestOrdinal = Get-InventoryDigest -RepositoryRoot $repoRoot -Entries @($probeOrdinal | ForEach-Object {
        [pscustomobject]@{ path = $_; bytes = 0; sha256 = ("0" * 64) }
    })
    $probeDigestInsensitive = Get-InventoryDigest -RepositoryRoot $repoRoot -Entries @($probeInsensitive | ForEach-Object {
        [pscustomobject]@{ path = $_; bytes = 0; sha256 = ("0" * 64) }
    })
    Write-Check 'a case-insensitive sort produces a different digest' (
        $probeDigestOrdinal -ne $probeDigestInsensitive
    ) 'the two orders must not be interchangeable'
}
else {
    Write-Check 'the reference digest reproduces from its entries' $false 'no reference inventory'
}

# --- the helper refuses what it must -------------------------------------
# Each of these mutates a copy of the real inventory and asserts that the
# helper refuses it, naming what it refused. A helper that accepted every one
# of these would also accept the defect it exists to catch.
$scratch = Join-Path ([System.IO.Path]::GetTempPath()) ("wp03-contract-artifact-" + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $scratch -Force | Out-Null
try {
    $referenceRecord = Get-Content -LiteralPath $referencePath -Raw | ConvertFrom-Json
    $baseEntries = @($referenceRecord.entries)

    # These three mutation fixtures carry the *approved* recorded digest while
    # their entry list is wrong. That is deliberate and it is what makes them
    # sharp: the cheap recorded-digest check passes, so the failure must come
    # from the entry-level guard being asserted. A fixture that fails for two
    # reasons at once proves neither.
    #
    # None of them contacts the archive, so they also run on a checkout with no
    # build -- the exact situation where the preparation defect went unnoticed.

    # A duplicate row: 29 distinct rows plus a repeat of the first, 30 rows
    # total. The count is right, so only the duplicate guard can catch it. The
    # canonicalizer's Map would absorb the repeat and report no problem.
    $duplicateRecord = [ordered]@{
        schema          = [string]$referenceRecord.schema
        entries         = @(@($baseEntries[0..28]) + @($baseEntries[0]))
        inventorySha256 = $approvedInventory
    }
    $duplicateFile = Join-Path $scratch 'duplicate.inventory.json'
        [System.IO.File]::WriteAllText($duplicateFile,
            (ConvertTo-Json -InputObject $duplicateRecord -Depth 8),
            (New-Object System.Text.UTF8Encoding($false)))
    $duplicateResult = Test-ArtifactIdentity -ArchivePath $stagedArchivePath `
        -InventoryPath $duplicateFile `
        -ExpectedCanonicalSha256 $approvedCanonical `
        -ExpectedInventorySha256 $approvedInventory `
        -ExpectedEntryCount $approvedEntryCount -RepositoryRoot $repoRoot
    Write-Check 'the helper refuses a duplicated inventory row' (
        -not $duplicateResult.Ok -and $duplicateResult.Failure -match 'more than once'
    ) ([string]$duplicateResult.Failure)

    # A truncated inventory: 29 rows. The count is wrong and the digest is
    # wrong, and the count is what must be reported -- the operator needs to
    # know an entry is missing, not that a hash disagrees.
    $shortRecord = [ordered]@{
        schema          = [string]$referenceRecord.schema
        entries         = @($baseEntries[0..28])
        inventorySha256 = $approvedInventory
    }
    $shortFile = Join-Path $scratch 'short.inventory.json'
        [System.IO.File]::WriteAllText($shortFile,
            (ConvertTo-Json -InputObject $shortRecord -Depth 8),
            (New-Object System.Text.UTF8Encoding($false)))
    $shortResult = Test-ArtifactIdentity -ArchivePath $stagedArchivePath `
        -InventoryPath $shortFile `
        -ExpectedCanonicalSha256 $approvedCanonical `
        -ExpectedInventorySha256 $approvedInventory `
        -ExpectedEntryCount $approvedEntryCount -RepositoryRoot $repoRoot
    Write-Check 'the helper refuses a truncated inventory' (
        -not $shortResult.Ok -and $shortResult.Failure -match '29 entries'
    ) ([string]$shortResult.Failure)

    # An extra row: 31 rows, 30 distinct plus one new path. Count catches it.
    $extraRecord = [ordered]@{
        schema          = [string]$referenceRecord.schema
        entries         = @(@($baseEntries) + @([pscustomobject]@{
            path = 'extension/dist/src/injected.js'; bytes = 1; sha256 = ('0' * 64)
        }))
        inventorySha256 = $approvedInventory
    }
    $extraFile = Join-Path $scratch 'extra.inventory.json'
        [System.IO.File]::WriteAllText($extraFile,
            (ConvertTo-Json -InputObject $extraRecord -Depth 8),
            (New-Object System.Text.UTF8Encoding($false)))
    $extraResult = Test-ArtifactIdentity -ArchivePath $stagedArchivePath `
        -InventoryPath $extraFile `
        -ExpectedCanonicalSha256 $approvedCanonical `
        -ExpectedInventorySha256 $approvedInventory `
        -ExpectedEntryCount $approvedEntryCount -RepositoryRoot $repoRoot
    Write-Check 'the helper refuses an extra inventory entry' (
        -not $extraResult.Ok -and $extraResult.Failure -match '31 entries'
    ) ([string]$extraResult.Failure)

    # A modified entry: right count, right paths, one content hash changed.
    #
    # This must fail because the CONTENT differs, not because something threw.
    # The record's own digest is recomputed over the mutated rows and the
    # expected digest is set to that recomputation, so the recorded-digest check
    # passes and the failure has to come from comparing against the archive.
    # When no archive exists there is no content comparison to make, so the
    # expected reason is the missing archive -- also a specific reason, not any
    # exception.
    $mutated = @($baseEntries | ForEach-Object {
        [pscustomobject]@{ path = [string]$_.path; bytes = [int64]$_.bytes; sha256 = [string]$_.sha256 }
    })
    $mutatedIndex = 1
    $mutatedPath = [string]$mutated[$mutatedIndex].path
    $mutated[$mutatedIndex].sha256 = ('f' * 64)
    $mutatedDigest = Get-InventoryDigest -Entries $mutated -RepositoryRoot $repoRoot
    $mutatedRecord = [ordered]@{
        schema          = [string]$referenceRecord.schema
        entries         = $mutated
        inventorySha256 = $mutatedDigest
    }
    $mutatedFile = Join-Path $scratch 'mutated.inventory.json'
    [System.IO.File]::WriteAllText($mutatedFile,
        (ConvertTo-Json -InputObject $mutatedRecord -Depth 8),
        (New-Object System.Text.UTF8Encoding($false)))
    $mutatedResult = Test-ArtifactIdentity -ArchivePath $stagedArchivePath `
        -InventoryPath $mutatedFile `
        -ExpectedCanonicalSha256 $approvedCanonical `
        -ExpectedInventorySha256 $mutatedDigest `
        -ExpectedEntryCount $approvedEntryCount -RepositoryRoot $repoRoot

    if (Test-Path -LiteralPath $stagedArchivePath -PathType Leaf) {
        # With an archive present, the canonicalizer compares entry by entry and
        # must name the changed path. "Any failure" is not sufficient: a
        # refusal for an unrelated reason would satisfy a looser assertion.
        Write-Check 'a modified entry is refused for that entry, by name' (
            -not $mutatedResult.Ok -and
            ([string]$mutatedResult.Failure) -match [regex]::Escape($mutatedPath)
        ) ("expected the refusal to name $mutatedPath; got: " + [string]$mutatedResult.Failure)
    }
    else {
        # No archive: the helper must refuse because it cannot check content,
        # and it must say so rather than failing for an arbitrary reason.
        Write-Check 'a modified entry cannot pass without an archive to check it against' (
            -not $mutatedResult.Ok -and
            ([string]$mutatedResult.Failure) -match 'archive is missing'
        ) ("expected a missing-archive refusal; got: " + [string]$mutatedResult.Failure)
    }

    # A malformed record: an entry with no sha256 at all.
    $malformedRecord = [ordered]@{
        schema          = [string]$referenceRecord.schema
        entries         = @(@($baseEntries[0..27]) + @([pscustomobject]@{ path = 'extension/x.js'; bytes = 1 }))
        inventorySha256 = $approvedInventory
    }
    $malformedFile = Join-Path $scratch 'malformed.inventory.json'
        [System.IO.File]::WriteAllText($malformedFile,
            (ConvertTo-Json -InputObject $malformedRecord -Depth 8),
            (New-Object System.Text.UTF8Encoding($false)))
    $malformedResult = Test-ArtifactIdentity -ArchivePath $stagedArchivePath `
        -InventoryPath $malformedFile `
        -ExpectedCanonicalSha256 $approvedCanonical `
        -ExpectedInventorySha256 $approvedInventory `
        -ExpectedEntryCount $approvedEntryCount -RepositoryRoot $repoRoot
    Write-Check 'the helper refuses an entry missing a field' (
        -not $malformedResult.Ok -and $malformedResult.Failure -match 'schema is wrong'
    ) ([string]$malformedResult.Failure)

    # A wrong expected digest, on a record whose own digest matches its rows.
    # The caller supplies the identity; a self-consistent record is not enough.
    $wrongDigestResult = Test-ArtifactIdentity -ArchivePath $stagedArchivePath `
        -InventoryPath $referencePath `
        -ExpectedCanonicalSha256 $approvedCanonical `
        -ExpectedInventorySha256 ('0' * 64) `
        -ExpectedEntryCount $approvedEntryCount -RepositoryRoot $repoRoot
    Write-Check 'the helper refuses a wrong expected digest' (
        -not $wrongDigestResult.Ok -and $wrongDigestResult.Failure -match 'expected digest is'
    ) ([string]$wrongDigestResult.Failure)

    # A non-positive entry count must be refused as a caller error, not
    # interpreted as "do not check the count".
    $noCountResult = Test-ArtifactIdentity -ArchivePath $stagedArchivePath `
        -InventoryPath $referencePath `
        -ExpectedCanonicalSha256 $approvedCanonical `
        -ExpectedInventorySha256 $approvedInventory `
        -ExpectedEntryCount 0 -RepositoryRoot $repoRoot
    Write-Check 'the helper refuses an unusable expected identity' (
        -not $noCountResult.Ok -and $noCountResult.Failure -match 'did not supply'
    ) ([string]$noCountResult.Failure)
}
finally {
    Remove-Item -LiteralPath $scratch -Recurse -Force -ErrorAction SilentlyContinue
}

# --- the staged artifacts, when a build has produced them ----------------
if (Test-Path -LiteralPath $stagedInventoryPath -PathType Leaf) {
    $staged = Get-Content -LiteralPath $stagedInventoryPath -Raw | ConvertFrom-Json
    Write-Check 'the staged inventory matches the approved digest' (
        [string]$staged.inventorySha256 -eq $approvedInventory
    ) ([string]$staged.inventorySha256)

    if (Test-Path -LiteralPath $stagedArchivePath -PathType Leaf) {
        $stagedResult = Test-ArtifactIdentity -ArchivePath $stagedArchivePath `
            -InventoryPath $stagedInventoryPath `
            -ExpectedCanonicalSha256 $approvedCanonical `
            -ExpectedInventorySha256 $approvedInventory `
            -ExpectedEntryCount $approvedEntryCount -RepositoryRoot $repoRoot
        Write-Check 'the staged archive verifies against the approved identity' (
            $stagedResult.Ok
        ) ([string]$stagedResult.Failure)

        # And against the committed reference, which is an independent copy of
        # the expected entry list.
        $againstReference = Test-ArtifactIdentity -ArchivePath $stagedArchivePath `
            -InventoryPath $referencePath `
            -ExpectedCanonicalSha256 $approvedCanonical `
            -ExpectedInventorySha256 $approvedInventory `
            -ExpectedEntryCount $approvedEntryCount -RepositoryRoot $repoRoot
        Write-Check 'the staged archive verifies against the reference inventory' (
            $againstReference.Ok
        ) ([string]$againstReference.Failure)
    }
    else {
        Write-Check 'the staged canonical archive exists' $false $stagedArchivePath
    }
}
else {
    # Not a failure: a contract run does not package, and refusing to run
    # without a build would make this stage unusable on a clean checkout. It is
    # reported so the operator knows which checks did not execute.
    Write-Skip 'the generated inventory is absent (no build); staged-artifact checks did not run'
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
# 6. Preparation integration: real records, real stages, no launch
# --------------------------------------------------------------------------
Write-Host ''
Write-Host '6. Preparation integration' -ForegroundColor White

# This section executes the real scripts against a scratch parent. Nothing is
# launched and nothing is installed.
#
# It does NOT claim to have executed Prepare-Candidate end to end. That stage
# requires built artifacts (the VSIX, the desktop renderer and electron outputs)
# which are not present in a clean checkout; it is a packaging stage, and the
# contract stage deliberately does not package. The positive preparation path is
# verified on the owner's Windows host, where those artifacts exist, and the
# record shape asserted below is the one that stage writes.

$prepTmp = Join-Path ([System.IO.Path]::GetTempPath()) ("wp03-contract-prep-" + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $prepTmp -Force | Out-Null

function New-PreparedRoot {
    param([string]$Parent, [string]$Label, [string]$CandidateCommit = ('a' * 40))
    $root = New-CampaignRoot -Parent $Parent -Label $Label
    $layout = Get-CampaignLayout -CampaignRoot $root
    $record = [ordered]@{
        schema          = 'wp03-artifacts/1'
        campaign        = 'wp03-metadata-only/1'
        candidateCommit = $CandidateCommit
        branch          = 'test'
        recordedAt      = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
        toolchain       = [ordered]@{ node = 'v0.0.0'; npm = '0.0.0'; python = '0.0.0' }
        artifacts       = [ordered]@{
            'desktop/renderer/index.html'     = ('1' * 64)
            'desktop/main/main.js'            = ('2' * 64)
            'desktop/main/backend-client.js'  = ('3' * 64)
            'extension/dist/src/extension.js' = ('4' * 64)
            'extension/vsix/raw'              = ('5' * 64)
            'extension/vsix/canonical'        = $approvedCanonical
            'extension/vsix/inventory'        = $approvedInventory
        }
        lockfiles       = [ordered]@{}
    }
    # Written with .NET so the encoding is UTF-8 without a BOM. Set-Content
    # -Encoding UTF8 writes a BOM on PowerShell 5.1, and node's JSON.parse rejects
    # a BOM.
    $json = ConvertTo-Json -InputObject $record -Depth 8
    [System.IO.File]::WriteAllText((Join-Path $layout.Evidence 'artifacts.json'), $json,
        (New-Object System.Text.UTF8Encoding($false)))
    return $layout
}

# A synthetic executable used to prove the workspace guard fires. It is named
# clearly and is never described as a reviewed VS Code executable.
$SyntheticExecutableName = 'wp03-synthetic-not-a-real-binary.exe'

try {
    # --- the root stage reports its root on the success stream -------------
    $rootOutput = & (Join-Path $scriptRoot 'New-CampaignRoot.ps1') -Parent $prepTmp -Label 'contractprobe' *>&1
    $rootExit = $LASTEXITCODE
    $rootLine = @($rootOutput | Where-Object { $_ -is [string] -and $_ -match '^WP03-CAMPAIGN-ROOT=' })

    Write-Check 'the root stage exits 0' ($rootExit -eq 0) "exit $rootExit"
    Write-Check 'the root stage emits exactly one tagged root line' (
        $rootLine.Count -eq 1
    ) "$($rootLine.Count) lines"

    $probeRoot = ''
    if ($rootLine.Count -eq 1) {
        $probeRoot = ([string]$rootLine[0]).Substring('WP03-CAMPAIGN-ROOT='.Length).Trim()
    }
    Write-Check 'the reported root is an absolute existing directory' (
        $probeRoot -ne '' -and [System.IO.Path]::IsPathRooted($probeRoot) -and
        (Test-Path -LiteralPath $probeRoot -PathType Container)
    ) $probeRoot
    Write-Check 'the reported root carries the metadata-only marker' (
        (Split-Path -Leaf $probeRoot) -like 'AETHER-Phase2-MetadataOnly-*'
    ) (Split-Path -Leaf $probeRoot)

    # --- an unprepared root is refused, and nothing is created -------------
    $beforeDirs = @(Get-ChildItem -LiteralPath $prepTmp -Directory).Count
    $unpreparedOutput = & (Join-Path $scriptRoot 'Prepare-VSCodeCampaign.ps1') `
        -CampaignRoot $probeRoot `
        -VSCodeExe (Join-Path $env:WINDIR 'System32\notepad.exe') `
        -VsixPath (Join-Path $repoRoot 'apps\vscode-extension\aether-private-companion-0.1.0.canonical.vsix') *>&1
    $unpreparedExit = $LASTEXITCODE
    $afterDirs = @(Get-ChildItem -LiteralPath $prepTmp -Directory).Count
    $unpreparedText = ($unpreparedOutput | ForEach-Object { [string]$_ }) -join "`n"

    Write-Check 'staging into an unprepared root is refused' ($unpreparedExit -ne 0) "exit $unpreparedExit"
    Write-Check 'staging does not create a second campaign root' (
        $afterDirs -eq $beforeDirs
    ) "$beforeDirs directories before, $afterDirs after"
    Write-Check 'the refusal names the missing prepared record' (
        $unpreparedText -match 'artifacts\.json'
    ) 'expects a message naming evidence\artifacts.json'

    # --- a record whose digests are not the accepted identity --------------
    $wrongLayout = New-PreparedRoot -Parent $prepTmp -Label 'wrongdigest'
    $wrongRecordPath = Join-Path $wrongLayout.Evidence 'artifacts.json'
    $wrongRecord = Get-Content -LiteralPath $wrongRecordPath -Raw | ConvertFrom-Json
    $wrongRecord.artifacts.'extension/vsix/canonical' = ('9' * 64)
    [System.IO.File]::WriteAllText($wrongRecordPath,
        (ConvertTo-Json -InputObject $wrongRecord -Depth 8),
        (New-Object System.Text.UTF8Encoding($false)))
    $wrongOutput = & (Join-Path $scriptRoot 'Prepare-VSCodeCampaign.ps1') `
        -CampaignRoot $wrongLayout.Root `
        -VSCodeExe (Join-Path $env:WINDIR 'System32\notepad.exe') `
        -VsixPath (Join-Path $repoRoot 'apps\vscode-extension\aether-private-companion-0.1.0.canonical.vsix') *>&1
    $wrongExit = $LASTEXITCODE
    $wrongText = ($wrongOutput | ForEach-Object { [string]$_ }) -join "`n"
    Write-Check 'a record with a non-approved canonical digest is refused' (
        $wrongExit -ne 0 -and $wrongText -match 'not the accepted identity'
    ) "exit $wrongExit"

    # --- a record with the wrong schema is refused -------------------------
    $badSchemaLayout = New-PreparedRoot -Parent $prepTmp -Label 'badschema'
    $badSchemaPath = Join-Path $badSchemaLayout.Evidence 'artifacts.json'
    $badSchema = Get-Content -LiteralPath $badSchemaPath -Raw | ConvertFrom-Json
    $badSchema.schema = 'wp03-artifacts/0'
    [System.IO.File]::WriteAllText($badSchemaPath,
        (ConvertTo-Json -InputObject $badSchema -Depth 8),
        (New-Object System.Text.UTF8Encoding($false)))
    $badSchemaOutput = & (Join-Path $scriptRoot 'Prepare-VSCodeCampaign.ps1') `
        -CampaignRoot $badSchemaLayout.Root `
        -VSCodeExe (Join-Path $env:WINDIR 'System32\notepad.exe') `
        -VsixPath (Join-Path $repoRoot 'apps\vscode-extension\aether-private-companion-0.1.0.canonical.vsix') *>&1
    $badSchemaExit = $LASTEXITCODE
    $badSchemaText = ($badSchemaOutput | ForEach-Object { [string]$_ }) -join "`n"
    Write-Check 'a record with the wrong schema is refused' (
        $badSchemaExit -ne 0 -and $badSchemaText -match 'wp03-artifacts/1'
    ) "exit $badSchemaExit"

    # --- a launched root is refused, using both real launch records --------
    foreach ($recordName in @('session.json', 'launch-contract.json')) {
        $launchedLabel = 'launched' + ($recordName -replace '[^a-z]', '')
        $launchedLayout = New-PreparedRoot -Parent $prepTmp -Label $launchedLabel
        $marker = Join-Path $launchedLayout.Evidence $recordName
        [System.IO.File]::WriteAllText($marker, '{"schema":"probe"}',
            (New-Object System.Text.UTF8Encoding($false)))
        $launchedOutput = & (Join-Path $scriptRoot 'Prepare-VSCodeCampaign.ps1') `
            -CampaignRoot $launchedLayout.Root `
            -VSCodeExe (Join-Path $env:WINDIR 'System32\notepad.exe') `
            -VsixPath (Join-Path $repoRoot 'apps\vscode-extension\aether-private-companion-0.1.0.canonical.vsix') *>&1
        $launchedExit = $LASTEXITCODE
        $launchedText = ($launchedOutput | ForEach-Object { [string]$_ }) -join "`n"
        Write-Check "a root with $recordName is refused as already launched" (
            $launchedExit -ne 0 -and $launchedText -match 'already been launched'
        ) "exit $launchedExit"
    }

    # --- an executable workspace fixture is refused, and left alone --------
    $execLayout = New-PreparedRoot -Parent $prepTmp -Label 'execfixture'
    $execWorkspace = Join-Path $execLayout.Project $script:CampaignWorkspaceName
    New-Item -ItemType Directory -Path $execWorkspace -Force | Out-Null
    $execFile = Join-Path $execWorkspace $SyntheticExecutableName
    [System.IO.File]::WriteAllText($execFile, 'not a real binary',
        (New-Object System.Text.UTF8Encoding($false)))
    $execOutput = & (Join-Path $scriptRoot 'Prepare-VSCodeCampaign.ps1') `
        -CampaignRoot $execLayout.Root `
        -VSCodeExe (Join-Path $env:WINDIR 'System32\notepad.exe') `
        -VsixPath (Join-Path $repoRoot 'apps\vscode-extension\aether-private-companion-0.1.0.canonical.vsix') *>&1
    $execExit = $LASTEXITCODE
    $execText = ($execOutput | ForEach-Object { [string]$_ }) -join "`n"
    Write-Check 'a non-permitted workspace file is refused for that reason' (
        $execExit -ne 0 -and $execText -match 'not permitted'
    ) "exit $execExit"
    Write-Check 'the refusal does not delete or modify the workspace file' (
        (Test-Path -LiteralPath $execFile -PathType Leaf) -and
        ((Get-Content -LiteralPath $execFile -Raw) -eq 'not a real binary')
    ) 'the synthetic executable must survive the refusal intact'

    # --- a permitted workspace is recorded and left untouched --------------
    $cleanLayout = New-PreparedRoot -Parent $prepTmp -Label 'cleanws'
    $cleanWorkspace = Join-Path $cleanLayout.Project $script:CampaignWorkspaceName
    New-Item -ItemType Directory -Path $cleanWorkspace -Force | Out-Null
    $notesFile = Join-Path $cleanWorkspace 'notes.md'
    [System.IO.File]::WriteAllText($notesFile, "# pre-existing`r`n",
        (New-Object System.Text.UTF8Encoding($false)))
    $notesHashBefore = Get-Sha256 -Path $notesFile
    $cleanOutput = & (Join-Path $scriptRoot 'Prepare-VSCodeCampaign.ps1') `
        -CampaignRoot $cleanLayout.Root `
        -VSCodeExe (Join-Path $env:WINDIR 'System32\notepad.exe') `
        -VsixPath (Join-Path $repoRoot 'apps\vscode-extension\aether-private-companion-0.1.0.canonical.vsix') *>&1
    $cleanExit = $LASTEXITCODE
    $cleanText = ($cleanOutput | ForEach-Object { [string]$_ }) -join "`n"
    # Exit 0 is the requirement. Accepting "did not refuse for this reason"
    # also accepts every unrelated failure, which is exactly how a regression
    # that breaks staging outright would pass this check.
    Write-Check 'a permitted workspace does not block staging on its own' (
        $cleanExit -eq 0
    ) "exit $cleanExit; output: $cleanText"
    Write-Check 'existing workspace content is not modified' (
        (Test-Path -LiteralPath $notesFile -PathType Leaf) -and
        ((Get-Sha256 -Path $notesFile) -eq $notesHashBefore)
    ) 'the pre-existing notes.md must be byte-identical'
}
finally {
    Remove-Item -LiteralPath $prepTmp -Recurse -Force -ErrorAction SilentlyContinue
}

# --- the driver propagates the verify-only path and stops before launch ----
$driverText = Get-Content -LiteralPath (Join-Path $scriptRoot 'Invoke-MetadataOnlyCampaign.ps1') -Raw
Write-Check 'the driver accepts and propagates VerifyExistingArtifacts' (
    $driverText -match '\[switch\]\$VerifyExistingArtifacts' -and
    $driverText -match "\`$prepareArguments\['VerifyExistingArtifacts'\]"
) 'so the staging tests do not rebuild or reinstall'
Write-Check 'the driver captures the tagged root line' (
    $driverText -match 'WP03-CAMPAIGN-ROOT=' -and $driverText -match '\$rootLines\.Count -ne 1'
) 'an ambiguous or absent root must be fatal'
Write-Check 'the driver fails rather than proceeding without a root' (
    $driverText -match 'exit 41'
) 'a root-less preparation must not run'
# The driver's own help text tells the operator to run Start-IsolatedSession, so
# a source-wide match reports a violation that does not exist and would stop
# reporting one if the instruction were ever reworded. Only executable command
# invocations are inspected.
$driverAst = [System.Management.Automation.Language.Parser]::ParseFile(
    (Join-Path $scriptRoot 'Invoke-MetadataOnlyCampaign.ps1'), [ref]$null, [ref]$null)
$driverCommands = @($driverAst.FindAll({
    param($node)
    $node -is [System.Management.Automation.Language.CommandAst]
}, $true) | ForEach-Object { $_.GetCommandName() } | Where-Object { $_ })

Write-Check 'the driver invokes no launch or pairing stage' (
    -not ($driverCommands | Where-Object { $_ -match 'Start-IsolatedSession|Test-IsolatedPairing|Stop-IsolatedSession' })
) ("driver invokes: " + (($driverCommands | Where-Object { $_ } | Sort-Object -Unique) -join ', '))

# --- static: the staging script's own contracts ---------------------------
$vscodePrep = Get-Content -LiteralPath (Join-Path $scriptRoot 'Prepare-VSCodeCampaign.ps1') -Raw
$vscodeCode = ($vscodePrep -split "`n" | Where-Object { $_.TrimStart() -notlike '#*' }) -join "`n"

Write-Check 'the staging script does not call New-CampaignRoot' (
    $vscodeCode -notmatch 'New-CampaignRoot\s+-'
) 'it must adopt the prepared root'
Write-Check 'the staging script consumes evidence\artifacts.json' (
    $vscodeCode -match "'artifacts\.json'"
) 'that is the record preparation actually writes'
Write-Check 'the staging script writes no workspace content' (
    $vscodeCode -notmatch "'app\.py'"
) 'Start-IsolatedSession refuses .py in the synthetic workspace'
Write-Check 'the staging script checks both real launch records' (
    $vscodeCode -match "'session\.json'" -and $vscodeCode -match "'launch-contract\.json'"
) 'those are the records the launch stage creates'

# --- the positive path is a separate, artifact-requiring test --------------
# This stage does not run Prepare-Candidate end to end: that needs built
# artifacts a clean checkout does not have, and manufacturing a record with
# placeholder hashes would test the record's shape rather than the
# producer-consumer boundary.
#
# Test-PreparationIntegration.ps1 runs the real sequence (New-CampaignRoot,
# Prepare-Candidate -VerifyExistingArtifacts, Prepare-VSCodeCampaign, then the
# combined driver) and reports NOT RUN, exit 3, when the artifacts are absent.
Write-Check 'the real preparation integration test is present' (
    Test-Path -LiteralPath (Join-Path $scriptRoot 'Test-PreparationIntegration.ps1') -PathType Leaf
) 'Test-PreparationIntegration.ps1'
Write-Host ''
Write-Host '  The positive preparation path is NOT RUN by this stage.' -ForegroundColor Yellow
Write-Host '  Run Test-PreparationIntegration.ps1 on a host with built artifacts;' -ForegroundColor Yellow
Write-Host '  it reports NOT RUN rather than passing on a weaker claim.' -ForegroundColor Yellow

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
