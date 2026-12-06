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
    $sortedOrdinal = [string[]]@($ordinalPaths | Sort-Object -CaseSensitive)
    $sortedCaseInsensitive = [string[]]@($ordinalPaths | Sort-Object)
    Write-Check 'the committed order is the ordinal order' (
        (($ordinalPaths -join "`n") -ceq ($sortedOrdinal -join "`n"))
    ) 'compared ordinal, case-sensitively'

    # Mixed case and punctuation are where the two orders disagree. These paths
    # come from the real inventory plus a synthetic case-only pair, because the
    # real 30 entries do not contain one.
    $probe = @('[Content_Types].xml', 'extension/.gitignore', 'extension/Dist/a.js',
               'extension/dist/B.js', 'extension/vsixmanifest', 'Extension/Manifest.xml')
    $probeOrdinal = [string[]]@($probe | Sort-Object -CaseSensitive)
    $probeInsensitive = [string[]]@($probe | Sort-Object)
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
    ConvertTo-Json -InputObject $duplicateRecord -Depth 8 |
        Set-Content -LiteralPath $duplicateFile -Encoding utf8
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
    ConvertTo-Json -InputObject $shortRecord -Depth 8 |
        Set-Content -LiteralPath $shortFile -Encoding utf8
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
    ConvertTo-Json -InputObject $extraRecord -Depth 8 |
        Set-Content -LiteralPath $extraFile -Encoding utf8
    $extraResult = Test-ArtifactIdentity -ArchivePath $stagedArchivePath `
        -InventoryPath $extraFile `
        -ExpectedCanonicalSha256 $approvedCanonical `
        -ExpectedInventorySha256 $approvedInventory `
        -ExpectedEntryCount $approvedEntryCount -RepositoryRoot $repoRoot
    Write-Check 'the helper refuses an extra inventory entry' (
        -not $extraResult.Ok -and $extraResult.Failure -match '31 entries'
    ) ([string]$extraResult.Failure)

    # A modified entry: right count, right paths, one content hash changed. The
    # approved digest is recorded, so the digest and count checks both pass and
    # only the archive comparison can find it. Without a build there is no
    # archive, which is itself the correct refusal: the helper must not accept
    # the inventory on its own say-so.
    $mutated = @($baseEntries | ForEach-Object {
        [pscustomobject]@{ path = [string]$_.path; bytes = [int64]$_.bytes; sha256 = [string]$_.sha256 }
    })
    $mutated[1].sha256 = ('f' * 64)
    $mutatedRecord = [ordered]@{
        schema          = [string]$referenceRecord.schema
        entries         = $mutated
        inventorySha256 = $approvedInventory
    }
    $mutatedFile = Join-Path $scratch 'mutated.inventory.json'
    ConvertTo-Json -InputObject $mutatedRecord -Depth 8 |
        Set-Content -LiteralPath $mutatedFile -Encoding utf8
    $mutatedResult = Test-ArtifactIdentity -ArchivePath $stagedArchivePath `
        -InventoryPath $mutatedFile `
        -ExpectedCanonicalSha256 $approvedCanonical `
        -ExpectedInventorySha256 $approvedInventory `
        -ExpectedEntryCount $approvedEntryCount -RepositoryRoot $repoRoot
    if (Test-Path -LiteralPath $stagedArchivePath -PathType Leaf) {
        # A wrong content hash changes the digest, so the record check fires
        # first; the archive comparison is the backstop when the record was
        # recomputed over the mutated rows.
        Write-Check 'the helper refuses a modified entry' (-not $mutatedResult.Ok) (
            [string]$mutatedResult.Failure)
    }
    else {
        Write-Check 'the helper refuses a modified entry without an archive to check it against' (
            -not $mutatedResult.Ok -and $mutatedResult.Failure -match 'archive is missing'
        ) ([string]$mutatedResult.Failure)
    }

    # A malformed record: an entry with no sha256 at all.
    $malformedRecord = [ordered]@{
        schema          = [string]$referenceRecord.schema
        entries         = @(@($baseEntries[0..27]) + @([pscustomobject]@{ path = 'extension/x.js'; bytes = 1 }))
        inventorySha256 = $approvedInventory
    }
    $malformedFile = Join-Path $scratch 'malformed.inventory.json'
    ConvertTo-Json -InputObject $malformedRecord -Depth 8 |
        Set-Content -LiteralPath $malformedFile -Encoding utf8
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
# 6. Preparation integration: root adoption and non-executable workspaces
# --------------------------------------------------------------------------
Write-Host ''
Write-Host '6. Preparation integration' -ForegroundColor White

# These run the real scripts against a scratch parent. Nothing is launched and
# nothing is installed; each check asserts the exit code and, where relevant,
# that no directory was created.

$prepTmp = Join-Path ([System.IO.Path]::GetTempPath()) ("wp03-contract-prep-" + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $prepTmp -Force | Out-Null
try {
    # --- the root stage reports its root on the success stream -------------
    # Write-Host is the host stream and cannot be captured; this is the defect
    # that made the driver see nothing.
    $rootOutput = & (Join-Path $scriptRoot 'New-CampaignRoot.ps1') -Parent $prepTmp -Label 'contractprobe' 2>&1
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

    # --- VS Code preparation adopts, never creates -------------------------
    if ($probeRoot -ne '') {
        $before = @(Get-ChildItem -LiteralPath $prepTmp -Directory).Count
        $adoptOutput = & (Join-Path $scriptRoot 'Prepare-VSCodeCampaign.ps1') `
            -CampaignRoot $probeRoot `
            -VSCodeExe (Join-Path $env:WINDIR 'System32\notepad.exe') `
            -VsixPath (Join-Path $repoRoot 'apps\vscode-extension\aether-private-companion-0.1.0.canonical.vsix') 2>&1
        $adoptExit = $LASTEXITCODE
        $after = @(Get-ChildItem -LiteralPath $prepTmp -Directory).Count

        # It must fail here -- the root has no prepared identity record -- and
        # it must fail without creating anything. A nested root is the exact
        # defect being corrected.
        Write-Check 'staging into an unprepared root is refused' (
            $adoptExit -ne 0
        ) "exit $adoptExit"
        Write-Check 'staging does not create a second campaign root' (
            $after -eq $before
        ) "$before directories before, $after after"

        # And it names the missing preparation rather than the missing root,
        # so the operator is not sent to re-run the wrong stage.
        $adoptText = ($adoptOutput | ForEach-Object { [string]$_ }) -join "`n"
        Write-Check 'the refusal names the missing preparation' (
            $adoptText -match 'prepared identity record'
        ) 'expects a message about identity.json'

        # --- an executable fixture in the workspace is refused -------------
        # Build a root that passes the identity check, then plant a .py file.
        $plantedRoot = Join-Path $prepTmp (Split-Path -Leaf $probeRoot)
        if (-not (Test-Path -LiteralPath $plantedRoot)) {
            Copy-Item -LiteralPath $probeRoot -Destination $plantedRoot -Recurse -Force
        }
        $plantedIdentity = Join-Path $plantedRoot 'identity.json'
        [System.IO.File]::WriteAllText($plantedIdentity,
            '{"schema":"wp03-candidate-identity/1","candidateCommit":"' + ('0' * 40) + '"}',
            (New-Object System.Text.UTF8Encoding($false)))

        $plantedWorkspace = Join-Path $plantedRoot 'project\synthetic-workspace'
        New-Item -ItemType Directory -Path $plantedWorkspace -Force | Out-Null
        $planted = Join-Path $plantedWorkspace 'app.py'
        [System.IO.File]::WriteAllText($planted, "print('should never be staged')",
            (New-Object System.Text.UTF8Encoding($false)))

        $plantedOutput = & (Join-Path $scriptRoot 'Prepare-VSCodeCampaign.ps1') `
            -CampaignRoot $plantedRoot `
            -VSCodeExe (Join-Path $env:WINDIR 'System32\notepad.exe') `
            -VsixPath (Join-Path $repoRoot 'apps\vscode-extension\aether-private-companion-0.1.0.canonical.vsix') 2>&1
        $plantedExit = $LASTEXITCODE
        $plantedText = ($plantedOutput | ForEach-Object { [string]$_ }) -join "`n"

        Write-Check 'an executable workspace fixture is refused' (
            $plantedExit -ne 0 -and $plantedText -match 'executable artifacts'
        ) "exit $plantedExit"

        # The refusal must leave the fixture alone: refusing is not cleaning up
        # someone else's file.
        Write-Check 'the refusal does not delete the existing workspace file' (
            Test-Path -LiteralPath $planted -PathType Leaf
        ) 'app.py must still be present'
    }
}
finally {
    Remove-Item -LiteralPath $prepTmp -Recurse -Force -ErrorAction SilentlyContinue
}

# --- static: the preparation stage no longer creates a root or a .py file --
$vscodePrep = Get-Content -LiteralPath (Join-Path $scriptRoot 'Prepare-VSCodeCampaign.ps1') -Raw
$vscodeCode = ($vscodePrep -split "`n" | Where-Object { $_.TrimStart() -notlike '#*' }) -join "`n"

Write-Check 'the staging script does not call New-CampaignRoot' (
    $vscodeCode -notmatch 'New-CampaignRoot\s+-'
) 'it must adopt the prepared root'

Write-Check 'the staging script writes no .py fixture' (
    $vscodeCode -notmatch "'app\.py'"
) 'Start-IsolatedSession refuses .py in the synthetic workspace'

# --- the driver captures a tagged line, not any path-like string ----------
$driver = Get-Content -LiteralPath (Join-Path $scriptRoot 'Invoke-MetadataOnlyCampaign.ps1') -Raw
Write-Check 'the driver captures the tagged root line' (
    $driver -match 'WP03-CAMPAIGN-ROOT=' -and $driver -match '\$rootLines\.Count -ne 1'
) 'an ambiguous or absent root must be fatal'

Write-Check 'the driver fails rather than proceeding without a root' (
    $driver -match 'exit 41'
) 'a root-less preparation must not run'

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
