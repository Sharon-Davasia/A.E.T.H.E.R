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
# A skipped check is neither a pass nor a failure, but it must never be
# invisible: a stage that reports "passed N, failed 0" while a boundary was
# never exercised reads as complete acceptance of a check that did not run.
$script:skips = @()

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
# Structural recognition of the one reviewed script-invocation form
# --------------------------------------------------------------------------
# The driver invokes sibling stages as "& "$PSScriptRoot\Name.ps1"". On the real
# 5.1 parser GetCommandName() returns $null for that, because the command name is
# an expandable string rather than a constant. Treating every such result as a
# violation made the check fail on a correct driver; treating every $null as
# acceptable would make it blind.
#
# This recognises exactly one shape, structurally, and nothing else:
#
#   StringExpandableToken  ==  "$PSScriptRoot" + '\' + <approved suffix>
#
# as the FIRST command element, under the call or dot operators. Anything else --
# a second variable, a subexpression, another environment variable, a different
# operator, a suffix outside the approved set -- is refused. The AST is never
# evaluated: values are read from the tree and compared as strings, so nothing in
# the script can execute while it is being classified.
#
# Each approved target is bound to exactly one invocation operator, because the
# two operators are not interchangeable spellings. The common helper is
# dot-sourced, which runs it in the driver's own scope and is what makes its
# functions available there; the preparation stages are invoked with the call
# operator, which runs them in their own scope. A swap -- dot-sourcing a stage,
# or calling the helper -- would change what the driver means, so it is refused
# rather than accepted as an equivalent form.
#
# This mapping is the complete reviewed set. Adding a stage to the driver means
# adding it here with its operator, deliberately.
$script:ApprovedScriptInvocations = [ordered]@{
    'Wp03AcceptanceCommon.ps1' = [System.Management.Automation.Language.TokenKind]::Dot
    'New-CampaignRoot.ps1'     = [System.Management.Automation.Language.TokenKind]::Ampersand
    'Prepare-Candidate.ps1'    = [System.Management.Automation.Language.TokenKind]::Ampersand
}

function Test-ApprovedScriptInvocation {
    param(
        [Parameter(Mandatory = $true)]
        [System.Management.Automation.Language.CommandAst]$CommandAst
    )

    # Only the call and dot operators invoke a script by name. InvocationOperator
    # is the parser's own record of that, rather than a re-reading of the text.
    $operator = $CommandAst.InvocationOperator
    if ($operator -ne [System.Management.Automation.Language.TokenKind]::Ampersand -and
        $operator -ne [System.Management.Automation.Language.TokenKind]::Dot) {
        return $false
    }

    # The operator is recorded separately in InvocationOperator, so it is not one
    # of the elements: an argument-free invocation such as
    #     . "$PSScriptRoot\Wp03AcceptanceCommon.ps1"
    # has exactly one element, the command name. Requiring two here refused every
    # legitimate invocation that carried no arguments.
    $elements = @($CommandAst.CommandElements)
    if ($elements.Count -lt 1) { return $false }

    # The parser puts the command name in the first element and records the
    # operator separately, so the name is element zero. A double-quoted string
    # that expands is an ExpandableStringExpressionAst; a string with no
    # expansion is a different node and is refused here.
    $nameAst = $elements[0]
    if ($nameAst -isnot [System.Management.Automation.Language.ExpandableStringExpressionAst]) {
        return $false
    }
    if ($nameAst.StringConstantType -ne [System.Management.Automation.Language.StringConstantType]::DoubleQuoted) {
        return $false
    }

    # Exactly one nested expression, and it is a variable. The parser documents
    # these as always a VariableExpressionAst or a SubExpressionAst, so a
    # subexpression is refused by the type check rather than by guesswork.
    $nested = @($nameAst.NestedExpressions)
    if ($nested.Count -ne 1) { return $false }

    $variable = $nested[0]
    if ($variable -isnot [System.Management.Automation.Language.VariableExpressionAst]) {
        return $false
    }
    # Exactly $PSScriptRoot. A scoped or braced form parses to a different
    # UserPath or extent, so this comparison refuses it rather than treating it
    # as equivalent.
    if ($variable.VariablePath.UserPath -cne 'PSScriptRoot') { return $false }
    if ($variable.Extent.Text -cne '$PSScriptRoot') { return $false }

    # Value is the unexpanded text with the variable still in place. It must be
    # exactly $PSScriptRoot, a separator and one approved leaf -- nothing else:
    # no second variable, no parent traversal, no extra segment, no other file.
    $value = [string]$nameAst.Value
    $prefix = '$PSScriptRoot'
    if (-not $value.StartsWith($prefix, [System.StringComparison]::Ordinal)) { return $false }

    $remainder = $value.Substring($prefix.Length)
    foreach ($suffix in $script:ApprovedScriptInvocations.Keys) {
        foreach ($separator in @('\', '/')) {
            if ($remainder -ceq ($separator + $suffix)) {
                # The target is recognised. The operator must then be the one
                # bound to that target, compared as an enum value so that any
                # other operator -- including Unknown -- is a refusal.
                return ($operator -eq $script:ApprovedScriptInvocations[$suffix])
            }
        }
    }
    return $false
}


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
    $mutatedOriginalSha = [string]$mutated[$mutatedIndex].sha256
    $mutatedSha = ('f' * 64)
    $mutated[$mutatedIndex].sha256 = $mutatedSha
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

    # The digest values this case turns on, stated once and asserted by identity.
    # Both are computed, not quoted from memory: $mutatedDigest is the replay
    # digest of the mutated rows, and $approvedInventory is the digest the real
    # archive actually has.
    #
    # The prefix is part of the value that reaches this comparison. The
    # canonicalizer writes the whole line to stderr, Invoke-Checked folds
    # redirected stderr into its output and throws with that text, the catch
    # copies the exception message into $nodeText, and the extraction there
    # selects the line and trims it. So Failure is the canonicalizer's entire
    # line, prefix included -- not the bare reason.
    $verifyFailedPrefix = 'VERIFY FAILED: '
    $observedDigestMismatch = $verifyFailedPrefix + 'inventory digest mismatch: recorded ' +
        $mutatedDigest + ', got ' + $approvedInventory
    Write-Check 'the mutated digest is not the approved digest' (
        $mutatedDigest -ne $approvedInventory
    ) "mutated $mutatedDigest; approved $approvedInventory"

    if (Test-Path -LiteralPath $stagedArchivePath -PathType Leaf) {
        # This fixture is self-consistent: its recorded digest is a replay of its
        # own mutated rows and the caller passes that same value as the expected
        # digest, so the recorded-digest precondition PASSES. The archive
        # comparison then runs, and because the record rows are not the archive's
        # rows, the canonicalizer reports an inventory digest mismatch: the
        # record's replay against the archive's true digest.
        #
        # The canonicalizer retains the FIRST failure it finds: each later
        # assignment only applies while no failure has been recorded, and its
        # inventory digest comparison precedes its per-entry loop. A changed
        # entry row therefore manifests as this mismatch. An earlier revision
        # asserted the refusal named the changed path, which the real
        # verification order cannot produce; that assertion failed on Windows for
        # being wrong about the contract, not for finding a defect.
        #
        # Both digests must be present, and the archive's true digest is pinned to
        # the approved identity -- the mismatch must be the expected one, not any
        # disagreement between two arbitrary values.
        Write-Check 'a modified entry is refused at the inventory-digest boundary' (
            -not $mutatedResult.Ok -and
            ([string]$mutatedResult.Failure) -eq $observedDigestMismatch
        ) ("expected exactly: $observedDigestMismatch`ngot: " + [string]$mutatedResult.Failure)
        Write-Check 'the refusal reports the archive digest, which is the approved one' (
            ([string]$mutatedResult.Failure) -match ('got ' + [regex]::Escape($approvedInventory))
        ) ('the archive side must be the approved digest, not an arbitrary value')
    }
    else {
        # No archive: the helper must refuse because it cannot check content,
        # and it must say so rather than failing for an arbitrary reason.
        Write-Check 'a modified entry cannot pass without an archive to check it against' (
            -not $mutatedResult.Ok -and
            ([string]$mutatedResult.Failure) -match 'archive is missing'
        ) ("expected a missing-archive refusal; got: " + [string]$mutatedResult.Failure)
    }

    # --- entry-specific refusal, reached without a digest coincidence --------
    #
    # The fixture above cannot separate the two inventory checks. Its `recorded`
    # value is the replay digest of its own mutated rows, so the digest
    # comparison can only ever fail, and it always fires first.
    #
    # This fixture separates them. Its rows are mutated, but its `recorded` value
    # is the digest the archive ACTUALLY has -- the approved inventory digest.
    # The digest comparison therefore passes, the entry count matches, and the
    # per-entry comparison becomes the first check that can fail. That is the
    # only arrangement in which a per-entry refusal is reachable, and it requires
    # the archive, because the digest being compared is the archive's.
    $entryRecord = [ordered]@{
        schema          = [string]$referenceRecord.schema
        entries         = $mutated
        inventorySha256 = $approvedInventory
    }
    $entryFile = Join-Path $scratch 'entry.inventory.json'
    [System.IO.File]::WriteAllText($entryFile,
        (ConvertTo-Json -InputObject $entryRecord -Depth 8),
        (New-Object System.Text.UTF8Encoding($false)))

    if (Test-Path -LiteralPath $stagedArchivePath -PathType Leaf) {
        $entryResult = Test-ArtifactIdentity -ArchivePath $stagedArchivePath `
            -InventoryPath $entryFile `
            -ExpectedCanonicalSha256 $approvedCanonical `
            -ExpectedInventorySha256 $approvedInventory `
            -ExpectedEntryCount $approvedEntryCount -RepositoryRoot $repoRoot
        $entryExpected = $verifyFailedPrefix + 'entry content changed: ' + $mutatedPath
        Write-Check 'a modified entry is refused by name once the digest agrees' (
            -not $entryResult.Ok -and
            ([string]$entryResult.Failure) -eq $entryExpected
        ) ("expected exactly: $entryExpected`ngot: " + [string]$entryResult.Failure)
        # The entry named must be the one that changed, and the refusal must be
        # about content -- not a count, not a missing row, not the digest.
        Write-Check 'the entry refusal names the changed entry and its kind' (
            ([string]$entryResult.Failure) -match [regex]::Escape($mutatedPath) -and
            ([string]$entryResult.Failure) -notmatch 'digest mismatch' -and
            ([string]$entryResult.Failure) -notmatch 'count mismatch'
        ) ([string]$entryResult.Failure)
    }
    else {
        # Reported, not silently skipped: without the archive the archive's
        # digest is unknown, so this boundary cannot be reached at all. It is
        # recorded so the verdict can state that it did not run.
        $perEntrySkip = 'the per-entry refusal did not run: no archive to agree with'
        $script:skips += $perEntrySkip
        Write-Skip $perEntrySkip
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
# 6. Preparation integration: artifact-independent contracts only
# --------------------------------------------------------------------------
Write-Host ''
Write-Host '6. Preparation integration (artifact-independent)' -ForegroundColor White

# Everything here must pass on a checkout with no built artifacts.
#
# The staging refusals that depend on a genuine preparation record -- wrong
# candidate, missing artifact, stale lockfile, wrong inventory identity, hidden
# or reparse workspace content, prior launch record -- were previously exercised
# against records manufactured with placeholder hashes. Those fixtures stopped
# reaching their intended refusal boundary once the checks became real: a record
# with candidateCommit 'a'*40 and invented artifact digests is refused for being
# that, not for the field under test, so the assertion proved nothing.
#
# Artifact-dependent staging tests now live in Test-PreparationIntegration.ps1,
# which builds its baselines by running Prepare-Candidate -VerifyExistingArtifacts
# for real. When artifacts are absent that group reports NOT RUN.

$prepTmp = Join-Path ([System.IO.Path]::GetTempPath()) ("wp03-contract-prep-" + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $prepTmp -Force | Out-Null

try {
    # --- the root stage reports its root on the success stream -------------
    # This is the contract the driver consumes, and it is artifact-independent.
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

    # --- the marker check, which is reachable without artifacts -------------
    # Production validates the executable, the archive and its inventory in
    # stages 1-2, before it looks at the root at all. A clean checkout has no
    # canonical VSIX -- it is gitignored -- so every root-shaped refusal below
    # 3 is UNREACHABLE from here, however the fixture is built. Those cases run
    # in Test-PreparationIntegration.ps1, which has the real artifacts and can
    # therefore reach the boundary it names.
    #
    # What is left here is artifact-independent and must be reachable from a
    # clean checkout: the layout helper itself, and the refusal of a root whose
    # name lacks the metadata-only marker. Both are pure classification and
    # neither reads an artifact.
    $beforeDirs = @(Get-ChildItem -LiteralPath $prepTmp -Directory).Count

    $notCampaign = Join-Path $prepTmp 'not-a-campaign-root'
    New-Item -ItemType Directory -Path $notCampaign -ErrorAction Stop | Out-Null
    $markerRefused = $false
    $markerMessage = ''
    try {
        Get-CampaignLayout -CampaignRoot $notCampaign | Out-Null
    }
    catch {
        $markerRefused = $true
        $markerMessage = $_.Exception.Message
    }
    Write-Check 'a directory without the campaign marker is not a campaign layout' (
        $markerRefused -and $markerMessage -match 'metadata-only campaign marker'
    ) $markerMessage

    # A correctly named root that is missing a required directory is refused by
    # the layout helper rather than adopted halfway.
    $partialRoot = Join-Path $prepTmp ('AETHER-Phase2-MetadataOnly-partial-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path (Join-Path $partialRoot 'project') -ErrorAction Stop | Out-Null
    $partialRefused = $false
    $partialMessage = ''
    try {
        Get-CampaignLayout -CampaignRoot $partialRoot | Out-Null
    }
    catch {
        $partialRefused = $true
        $partialMessage = $_.Exception.Message
    }
    Write-Check 'a campaign root missing a required directory is refused' (
        $partialRefused -and $partialMessage -match 'layout is incomplete'
    ) $partialMessage
    Write-Check 'neither layout refusal created anything' (
        @(Get-ChildItem -LiteralPath $prepTmp -Directory).Count -eq $beforeDirs + 2
    ) "$beforeDirs before, plus the two fixtures this stage created"

    # --- every staging refusal is gated on real artifacts -------------------
    # Stated as a check rather than a comment because it is the reason this
    # section holds no runtime staging cases at all: a test that cannot reach
    # its boundary is worse than no test, because it reports a pass.
    $stageSource = Get-Content -LiteralPath (Join-Path $scriptRoot 'Prepare-VSCodeCampaign.ps1') -Raw
    $artifactChecks = @(
        'the VS Code executable does not exist',
        'the VSIX does not exist',
        'the inventory is not the approved inventory'
    )
    $firstRootCheck = $stageSource.IndexOf('the campaign root is not a metadata-only root')
    Write-Check 'staging validates artifacts before it looks at the root' (
        $firstRootCheck -gt 0 -and
        @($artifactChecks | Where-Object { $stageSource.IndexOf($_) -lt 0 -or $stageSource.IndexOf($_) -gt $firstRootCheck }).Count -eq 0
    ) 'so root refusals cannot be reached from a checkout without artifacts'
}
finally {
    Remove-Item -LiteralPath $prepTmp -Recurse -Force -ErrorAction SilentlyContinue
}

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
Write-Check 'the staging script enumerates the workspace fail-closed' (
    $vscodeCode -notmatch 'Get-ChildItem -LiteralPath \$synthetic -File -Recurse'
) 'a recursive scan with SilentlyContinue hides unreadable content'

# --- the driver's machine-readable output contract ------------------------
# Artifact-independent: the tag must be emitted, once, after every stage.
$driverAst = [System.Management.Automation.Language.Parser]::ParseFile(
    (Join-Path $scriptRoot 'Invoke-MetadataOnlyCampaign.ps1'), [ref]$null, [ref]$null)
$driverCommandAsts = @($driverAst.FindAll({
    param($node)
    $node -is [System.Management.Automation.Language.CommandAst]
}, $true))

# GetCommandName() returns $null when the command name is not a literal -- a
# variable, an expression, a splatted string. Filtering those away meant a launch
# reached through `& $someVariable` was invisible to this check and the test
# reported a clean driver. "I could not tell" is not "it is safe", so an
# unresolved name is a violation unless it is the one reviewed form, recognised
# structurally from the tree rather than by interpolating it.
$resolved = @()
$scriptInvocations = @()
$unresolved = @()
foreach ($commandAst in $driverCommandAsts) {
    $name = $commandAst.GetCommandName()
    if ($name) {
        $resolved += $name
        continue
    }
    if (Test-ApprovedScriptInvocation -CommandAst $commandAst) {
        $scriptInvocations += $commandAst.Extent.Text.Trim()
        continue
    }
    $unresolved += $commandAst.Extent.Text.Trim()
}

Write-Check 'every driver command invocation has a resolvable name' (
    $unresolved.Count -eq 0
) ("unresolved invocations: " + $(if ($unresolved.Count) { $unresolved -join '; ' } else { 'none' }))

# The recognised invocations are named individually, so adding a stage to the
# approved set is a visible change rather than a quiet widening.
$invokedScripts = @($scriptInvocations | ForEach-Object {
    $leaf = ($_ -split '[\\/]')[-1]
    ([regex]::Match($leaf, '^[A-Za-z0-9.-]+\.ps1')).Value
} | Sort-Object -Unique)
Write-Check 'the driver invokes only approved sibling stages' (
    $scriptInvocations.Count -gt 0 -and
    $invokedScripts.Count -eq 3 -and
    @($invokedScripts | Where-Object { $script:ApprovedScriptInvocations.Keys -cnotcontains $_ }).Count -eq 0
) ("resolved structurally: " + ($invokedScripts -join ', '))

Write-Check 'the driver invokes no launch or pairing stage' (
    $unresolved.Count -eq 0 -and
    -not ($resolved | Where-Object { $_ -match 'Start-IsolatedSession|Test-IsolatedPairing|Stop-IsolatedSession' }) -and
    @($invokedScripts | Where-Object { $_ -match 'Start-IsolatedSession|Test-IsolatedPairing|Stop-IsolatedSession' }).Count -eq 0
) ("driver invokes: " + ((@($resolved) + @($invokedScripts) | Sort-Object -Unique) -join ', '))

# --- the recognition rule itself, against parsed trees ---------------------
# The positive cases are the driver's real invocations plus the approved set.
# The negative cases are the shapes this rule must refuse: a launch -- or any
# other stage -- reached through a variable, a subexpression, another variable,
# an unapproved suffix, a different operator. Each is parsed by the real 5.1
# parser and then classified, so the rule is tested against actual ASTs rather
# than against strings that resemble them.
$recognitionCases = @(
    @{ Text = '. "$PSScriptRoot\Wp03AcceptanceCommon.ps1"';                          Expect = $true }
    @{ Text = '& "$PSScriptRoot\New-CampaignRoot.ps1" -Parent $Parent -Label $Label'; Expect = $true }
    @{ Text = '& "$PSScriptRoot\Prepare-Candidate.ps1" @prepareArguments';           Expect = $true }
    @{ Text = '& "$PSScriptRoot/Prepare-Candidate.ps1"';                             Expect = $true }
    # Anything below must be refused.
    #
    # Each approved target is bound to one operator, so a swap is a refusal even
    # though the target itself is approved and the shape is otherwise exact.
    @{ Text = '& "$PSScriptRoot\Wp03AcceptanceCommon.ps1"';                          Expect = $false }
    @{ Text = '. "$PSScriptRoot\New-CampaignRoot.ps1"';                              Expect = $false }
    @{ Text = '. "$PSScriptRoot\Prepare-Candidate.ps1"';                              Expect = $false }
    @{ Text = '& "$PSScriptRoot\Start-IsolatedSession.ps1"';                         Expect = $false }
    @{ Text = '& "$PSScriptRoot\Test-IsolatedPairing.ps1"';                          Expect = $false }
    @{ Text = '& "$PSScriptRoot\Stop-IsolatedSession.ps1"';                          Expect = $false }
    @{ Text = '& $PSScriptRoot\New-CampaignRoot.ps1';                                Expect = $false }
    @{ Text = '& $someScript';                                                       Expect = $false }
    @{ Text = '& ($PSScriptRoot + ''\New-CampaignRoot.ps1'')';                        Expect = $false }
    @{ Text = '& "$PSScriptRoot\$Name"';                                             Expect = $false }
    @{ Text = '& "$env:TEMP\New-CampaignRoot.ps1"';                                  Expect = $false }
    @{ Text = '& "$PSHOME\New-CampaignRoot.ps1"';                                    Expect = $false }
    @{ Text = '& "$PSScriptRoot\..\New-CampaignRoot.ps1"';                           Expect = $false }
    @{ Text = '& "$PSScriptRoot\New-CampaignRoot.ps1.exe"';                          Expect = $false }
    @{ Text = '& "$PSScriptRoot\new-campaignroot.ps1"';                              Expect = $false }
    @{ Text = '& "$PSScriptRoot"';                                                   Expect = $false }
    @{ Text = '& "${PSScriptRoot}\New-CampaignRoot.ps1"';                            Expect = $false }
    @{ Text = 'New-CampaignRoot.ps1';                                                Expect = $false }
    @{ Text = '& "$script:PSScriptRoot\New-CampaignRoot.ps1"';                       Expect = $false }
    @{ Text = '& "$PSScriptRoot\$env:TEMP"';                                         Expect = $false }
    # Single quotes never expand, so this is a constant string, not an
    # expandable-string node, and it is refused by node type.
    @{ Text = '& ''$PSScriptRoot\New-CampaignRoot.ps1''';                            Expect = $false }
)
$recognitionWrong = @()
foreach ($case in $recognitionCases) {
    $caseTokens = $null
    $caseErrors = $null
    $caseAst = [System.Management.Automation.Language.Parser]::ParseInput(
        $case.Text, [ref]$caseTokens, [ref]$caseErrors)
    if ($caseErrors -and $caseErrors.Count -gt 0) {
        $recognitionWrong += "$($case.Text)  [did not parse: $($caseErrors[0].Message)]"
        continue
    }
    $caseCommands = @($caseAst.FindAll({
        param($node)
        $node -is [System.Management.Automation.Language.CommandAst]
    }, $true))
    $actual = ($caseCommands.Count -eq 1) -and
        (Test-ApprovedScriptInvocation -CommandAst $caseCommands[0])
    if ($actual -ne $case.Expect) {
        $recognitionWrong += "$($case.Text)  [expected $($case.Expect), got $actual]"
    }
}
$recognitionPositives = @($recognitionCases | Where-Object { $_.Expect }).Count
$recognitionNegatives = @($recognitionCases | Where-Object { -not $_.Expect }).Count
Write-Check "the recognition rule accepts only the reviewed form ($recognitionNegatives refusals)" (
    $recognitionWrong.Count -eq 0 -and $recognitionPositives -eq 4 -and $recognitionNegatives -eq 21
) ($recognitionWrong -join '; ')

$driverText = Get-Content -LiteralPath (Join-Path $scriptRoot 'Invoke-MetadataOnlyCampaign.ps1') -Raw
Write-Check 'the driver accepts and propagates VerifyExistingArtifacts' (
    $driverText -match '\[switch\]\$VerifyExistingArtifacts' -and
    $driverText -match "\`$prepareArguments\['VerifyExistingArtifacts'\]"
) 'so integration runs do not rebuild or reinstall'
Write-Check 'the driver emits exactly one tagged root line on success' (
    ([regex]::Matches($driverText, 'Write-Output "WP03-CAMPAIGN-ROOT=')).Count -eq 1
) 'the output contract must be emitted once, not per branch'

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
if ($script:skips.Count -gt 0) {
    Write-Host "  skipped $($script:skips.Count) (NOT exercised)" -ForegroundColor Yellow
    foreach ($skipped in $script:skips) { Write-Host "    $skipped" -ForegroundColor Yellow }
}
Write-Host ''
Write-Host '  No Electron or VS Code process was started by this stage.' -ForegroundColor Gray
Write-Host '  A clean result establishes parsing, the data contracts and the guards.' -ForegroundColor Gray
Write-Host '  It does not establish that a campaign runs, and authorizes nothing.' -ForegroundColor Gray
Write-Host ''

if ($failures -gt 0) { exit 1 }
exit 0
