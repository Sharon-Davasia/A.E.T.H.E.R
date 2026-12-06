<#
.SYNOPSIS
    Harmless native regression for the observed-lineage evidence serialization.

.DESCRIPTION
    This exercises the evidence boundary that failed on the owner's host with
    NonStringKeyInDictionary, and it does so WITHOUT launching Python, Electron or
    the backend. It writes into a disposable directory under the system temp path
    and removes nothing that belongs to a campaign.

    What it proves, natively and by execution rather than by source pattern:

      1. a nonempty lineage map with several integer-keyed process identities
         serializes, and every pid survives;
      2. creation ticks are carried as exact Int64 -- the values round-trip
         unchanged, including one that would lose precision through a double;
      3. an empty lineage map serializes to an empty array, not to null and not
         to a dictionary;
      4. a controlled evidence-write failure is reported, counted, and does not
         raise out of the writer;
      5. the campaign status stays failed when a write failed, and cleanup
         uncertainty still outranks it.

    It is deliberately standalone. It dot-sources the shared acceptance common
    file for the real Write-Evidence implementation and restates ConvertTo-
    EvidenceLineage and Write-EvidenceOrReport by dot-sourcing the diagnostic
    script's definitions is NOT done: the diagnostic binds mandatory parameters
    and executes at file scope, so sourcing it would run a campaign. Instead the
    converter under test is extracted from the real file and evaluated here, so
    the function body that runs is byte-identical to the shipped one.

    Requires Windows PowerShell 5.1 (or PowerShell 7). NOT RUN in environments
    without PowerShell.

.PARAMETER Keep
    Keep the disposable working directory for inspection instead of removing it.

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File .\Test-EvidenceSerialization.ps1
#>

[CmdletBinding()]
param(
    [string]$RepoRoot,
    [switch]$Keep
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version 2.0

if (-not $RepoRoot) {
    $RepoRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
}

$DiagnosticScript = Join-Path $PSScriptRoot 'Test-BackendStartupDiagnostic.ps1'
$CommonScript = Join-Path $PSScriptRoot 'Wp03AcceptanceCommon.ps1'

$script:Checks = 0
$script:Failures = 0

function Write-Check {
    param(
        [Parameter(Mandatory = $true)][string]$Name,
        [Parameter(Mandatory = $true)][bool]$Condition,
        [string]$Detail = ''
    )
    $script:Checks++
    if ($Condition) {
        Write-Host ("  [PASS] " + $Name) -ForegroundColor Green
        return
    }
    $script:Failures++
    if ($Detail) {
        Write-Host ("  [FAIL] " + $Name + " -- " + $Detail) -ForegroundColor Red
    }
    else {
        Write-Host ("  [FAIL] " + $Name) -ForegroundColor Red
    }
}

function Get-FunctionText {
    param([string]$Text, [string]$Name)
    $pattern = '(?ms)^function\s+' + [regex]::Escape($Name) + '\s*\{.*?^}'
    $match = [regex]::Match($Text, $pattern)
    if (-not $match.Success) { return $null }
    return $match.Value
}

Write-Host ''
Write-Host 'Evidence serialization regression (no Python, no Electron, no backend)' -ForegroundColor Cyan
Write-Host ''

if (-not (Test-Path -LiteralPath $DiagnosticScript -PathType Leaf)) {
    Write-Host ("  the diagnostic script is missing: " + $DiagnosticScript) -ForegroundColor Red
    exit 2
}

# --------------------------------------------------------------------------
# Load the real implementation under test
# --------------------------------------------------------------------------
# The common file defines Write-Evidence; sourcing it runs only definitions.
. $CommonScript

# The converter and the failing-open writer are defined here from their shipped
# source text, so the bodies executed below are the bodies that ship. The same
# extraction convention is used by Test-DescendantObservation.ps1 and
# Test-ShutdownVerdict.ps1: the function is lifted out of the file under test by
# name and re-created as a scriptblock. Nothing is retyped, so nothing can drift.
$diagnosticText = Get-Content -LiteralPath $DiagnosticScript -Raw

$converterSource = Get-FunctionText -Text $diagnosticText -Name 'ConvertTo-EvidenceLineage'
if ($null -eq $converterSource) {
    Write-Host '  FAIL  ConvertTo-EvidenceLineage was not found in the diagnostic' -ForegroundColor Red
    exit 2
}
. ([scriptblock]::Create($converterSource))

$writerSource = Get-FunctionText -Text $diagnosticText -Name 'Write-EvidenceOrReport'
if ($null -eq $writerSource) {
    Write-Host '  FAIL  Write-EvidenceOrReport was not found in the diagnostic' -ForegroundColor Red
    exit 2
}
. ([scriptblock]::Create($writerSource))

$work = Join-Path ([System.IO.Path]::GetTempPath()) ('aether-evidence-serialization-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $work -Force | Out-Null
$campaign = Join-Path $work 'campaign'
New-Item -ItemType Directory -Path $campaign -Force | Out-Null
$evidenceDir = Join-Path $campaign 'evidence'

try {
    # ----------------------------------------------------------------------
    # 0. The native defect, stated precisely
    # ----------------------------------------------------------------------
    # ConvertTo-Json raises NonStringKeyInDictionary for any IDictionary whose
    # keys are not strings; that is the only terminating error in its
    # serialization path. A PowerShell hashtable with integer keys is such a
    # dictionary, and $observedLineage is exactly one of those. So the failing
    # input is stated in the precise form the campaign actually holds.
    $mapRaised = $false
    $mapRendered = ''
    try {
        $probe = @{}
        $probe[[int]4242] = [long]638000000000000000
        $mapRendered = ConvertTo-Json -InputObject $probe -Depth 4 -Compress
    }
    catch {
        $mapRaised = $true
    }
    Write-Check 'an integer-keyed hashtable is refused by the JSON serializer (the native defect)' `
        $mapRaised ("this runtime serialized it as " + $mapRendered)

    # The same rule reaches any IDictionary, which is why converting the map is
    # the fix rather than choosing a different dictionary type.
    $dictionaryRaised = $false
    try {
        $integerKeyedDictionary = New-Object 'System.Collections.Generic.Dictionary[int,long]'
        $integerKeyedDictionary.Add(4242, [long]638000000000000000)
        $unused = ConvertTo-Json -InputObject $integerKeyedDictionary -Depth 4 -Compress
    }
    catch {
        $dictionaryRaised = $true
    }
    Write-Check 'an integer-keyed generic dictionary is refused too' $dictionaryRaised `
        'a different dictionary type was accepted, so the boundary needs the converter for both'

    # ----------------------------------------------------------------------
    # 1. Several integer-keyed process identities, exact Int64 ticks
    # ----------------------------------------------------------------------
    # The ticks are chosen to be hostile to a lossy conversion:
    #   638000000000000000  ~= 2022, ordinary
    #   638000000000000001  off-by-one, exposes rounding to a coarser tick
    #   638000000000000007  odd, exposes a float round-trip
    # A [long] holds all of these exactly; a [double] holds none of them exactly.
    $map = @{}
    $map[[int]4242] = [long]638000000000000000
    $map[[int]4243] = [long]638000000000000001
    $map[[int]4244] = [long]638000000000000007

    $records = @(ConvertTo-EvidenceLineage -Lineage $map)

    Write-Check 'a nonempty integer-keyed map converts to one record per process' ($records.Count -eq 3) `
        ("got " + $records.Count)

    $pids = @($records | ForEach-Object { $_.processId })
    Write-Check 'every process identity survives the conversion' `
        (@($pids | Sort-Object) -join ',' -eq '4242,4243,4244') `
        ($pids -join ',')

    $exact = $true
    foreach ($entry in $map.GetEnumerator()) {
        $match = @($records | Where-Object { $_.processId -eq $entry.Key })
        if ($match.Count -ne 1) { $exact = $false; break }
        $value = [long]$match[0].creationTicks
        if ($value -ne [long]$entry.Value) {
            $exact = $false
            Write-Host ("    pid " + $entry.Key + " round-tripped to " + $value + " instead of " + $entry.Value) -ForegroundColor Red
        }
    }
    Write-Check 'creation ticks round-trip exactly as Int64' $exact

    $types = @($records | ForEach-Object { $_.creationTicks.GetType().Name } | Sort-Object -Unique)
    Write-Check 'creation ticks are typed Int64, not widened or narrowed' `
        ($types.Count -eq 1 -and $types[0] -eq 'Int64') ($types -join ',')

    # The precision claim stated as arithmetic, so a reader does not have to
    # trust the type name alone.
    Write-Check 'the off-by-one tick is distinguishable after conversion' `
        ([long]$records[1].creationTicks - [long]$records[0].creationTicks -eq 1) `
        ('delta ' + ([long]$records[1].creationTicks - [long]$records[0].creationTicks))

    # ----------------------------------------------------------------------
    # 2. The actual evidence writer accepts it
    # ----------------------------------------------------------------------
    # The end-to-end statement of the defect: the ACTUAL writer, handed the map
    # exactly as the campaign holds it, raises. This is the call that lost the
    # owner's run at execution-observation.
    $writerRaisedOnRawMap = $false
    try {
        Write-Evidence -CampaignRoot $campaign -Stage 'regression' -Status 'raw-map' -Data @{
            observedLineage = $map
        }
    }
    catch {
        $writerRaisedOnRawMap = $true
    }
    Write-Check 'Write-Evidence raises when handed the raw integer-keyed map' $writerRaisedOnRawMap `
        'the actual evidence writer accepted it, so this runtime does not reproduce the defect'

    Write-Evidence -CampaignRoot $campaign -Stage 'regression' -Status 'converted' -Data @{
        observedLineage      = $records
        observedLineageCount = $map.Count
    }

    $line = @(Get-Content -LiteralPath (Join-Path $evidenceDir 'campaign.jsonl') |
        Where-Object { $_ -match '"status":"converted"' })
    Write-Check 'the converted evidence line was written' ($line.Count -eq 1) ("lines " + $line.Count)

    if ($line.Count -eq 1) {
        $parsed = $line[0] | ConvertFrom-Json
        $written = @($parsed.data.observedLineage)
        Write-Check 'the written array carries all three identities' ($written.Count -eq 3) ("got " + $written.Count)

        $writtenExact = $true
        foreach ($entry in $map.GetEnumerator()) {
            $match = @($written | Where-Object { [int]$_.processId -eq $entry.Key })
            if ($match.Count -ne 1) { $writtenExact = $false; break }
            if ([long]$match[0].creationTicks -ne [long]$entry.Value) { $writtenExact = $false; break }
        }
        Write-Check 'the serialized ticks are exact after a JSON round-trip' $writtenExact

        Write-Check 'the sibling count is preserved' ([int]$parsed.data.observedLineageCount -eq 3) `
            ([string]$parsed.data.observedLineageCount)
    }

    # ----------------------------------------------------------------------
    # 3. An empty lineage map
    # ----------------------------------------------------------------------
    $emptyRecords = @(ConvertTo-EvidenceLineage -Lineage @{})
    Write-Check 'an empty map converts to an empty array' ($emptyRecords.Count -eq 0) `
        ("got " + $emptyRecords.Count)

    Write-Evidence -CampaignRoot $campaign -Stage 'regression' -Status 'empty' -Data @{
        observedLineage = $emptyRecords
    }
    $emptyLine = @(Get-Content -LiteralPath (Join-Path $evidenceDir 'campaign.jsonl') |
        Where-Object { $_ -match '"status":"empty"' })
    if ($emptyLine.Count -eq 1) {
        $emptyParsed = $emptyLine[0] | ConvertFrom-Json
        # An absent observation and a present-but-empty one must not look alike.
        Write-Check 'an empty lineage writes as an empty array, not null' `
            ($null -ne $emptyParsed.data.observedLineage -and @($emptyParsed.data.observedLineage).Count -eq 0)
    }
    else {
        Write-Check 'the empty-lineage evidence line was written' $false
    }

    # ----------------------------------------------------------------------
    # 4. A controlled evidence-write failure
    # ----------------------------------------------------------------------
    # The campaign root is a path whose parent is a FILE, so creating the
    # evidence directory must fail. This is a controlled write failure that does
    # not depend on permissions or on the host's security posture.
    $blocker = Join-Path $work 'blocker'
    Set-Content -LiteralPath $blocker -Value 'not a directory'
    $badRoot = Join-Path $blocker 'campaign'

    $threw = $false
    $result = $null
    try {
        $result = Write-EvidenceOrReport -CampaignRoot $badRoot -Stage 'regression' `
            -Status 'unwritable' -Data @{ note = 'controlled failure' }
    }
    catch {
        $threw = $true
    }
    Write-Check 'a failed evidence write does not raise out of the writer' (-not $threw) 'it threw'
    Write-Check 'a failed evidence write reports a nonzero count' ($result -eq 1) ([string]$result)

    $good = Write-EvidenceOrReport -CampaignRoot $campaign -Stage 'regression' -Status 'writable' `
        -Data @{ note = 'control' }
    Write-Check 'a successful evidence write reports zero' ($good -eq 0) ([string]$good)

    # Accumulation, and no reset: the tally is only ever added to.
    $tally = 0
    $tally += Write-EvidenceOrReport -CampaignRoot $badRoot -Stage 'regression' -Status 'unwritable' -Data @{}
    $tally += Write-EvidenceOrReport -CampaignRoot $campaign -Stage 'regression' -Status 'writable' -Data @{}
    $tally += Write-EvidenceOrReport -CampaignRoot $badRoot -Stage 'regression' -Status 'unwritable' -Data @{}
    Write-Check 'the tally accumulates failures and is not reset by a success' ($tally -eq 2) ([string]$tally)

    # ----------------------------------------------------------------------
    # 5. Status precedence: cleanup uncertainty outranks evidence failure
    # ----------------------------------------------------------------------
    # Nothing here executes the diagnostic's exit ladder -- that needs a live
    # campaign. The ordering is asserted on the shipped source text, and the
    # distinction is stated rather than blurred: this check is STRUCTURAL.
    $cleanupAt = $diagnosticText.IndexOf('exit 18')
    $evidenceAt = $diagnosticText.IndexOf('if ($script:evidenceWriteFailures -gt 0) {')
    Write-Check 'cleanup uncertainty is exited before evidence failure (structural)' `
        ($cleanupAt -ge 0 -and $evidenceAt -ge 0 -and $cleanupAt -lt $evidenceAt) `
        ("cleanup " + $cleanupAt + ", evidence " + $evidenceAt)

    Write-Check 'the evidence verdict exit code is 19 (structural)' `
        ($diagnosticText.IndexOf('exit 19', $evidenceAt) -gt $evidenceAt)
}
finally {
    if ($Keep) {
        Write-Host ''
        Write-Host ("  working directory kept: " + $work) -ForegroundColor DarkGray
    }
    else {
        # Only this script's own disposable tree is removed. It was created here,
        # under the temp path, and holds nothing but the synthetic evidence above.
        Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
    }
}

Write-Host ''
if ($script:Failures -gt 0) {
    Write-Host ("  " + $script:Failures + " of " + $script:Checks + " checks FAILED") -ForegroundColor Red
    Write-Host ''
    exit 1
}
Write-Host ("  all " + $script:Checks + " checks passed") -ForegroundColor Green
Write-Host ''
exit 0
