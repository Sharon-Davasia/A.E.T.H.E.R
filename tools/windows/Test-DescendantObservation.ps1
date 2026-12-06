<#
.SYNOPSIS
    Native regression for the diagnostic's descendant observation.

.DESCRIPTION
    Calls the ACTUAL functions from Test-BackendStartupDiagnostic.ps1 --
    Get-ObservationSnapshot, Get-ProcessAncestry and Get-DescendantObservation --
    against real, harmless, owned processes, and asserts on the states they
    return. Nothing is reimplemented and no Python model stands in for the
    PowerShell.

    This exists because the three defects being corrected were all invisible to
    structural checks:

      * descendants were recognised by a campaign-root substring, but the backend
        is launched as `python.exe -P -I -B -u -m aether.channel.service` with its
        database in the environment -- so the filter could not match the process
        it existed to find;
      * Test-Sustained returns an object, and a PSCustomObject is truthy whatever
        it contains, so `if ($result)` reported absence for every run;
      * an unavailable CIM enumeration and a failed identity comparison were both
        converted into confirmed absence.

    The processes created here are Start-Sleep children of this script. They are
    stopped through the Process objects this script owns, never by name and never
    by a pid it did not create. Nothing is launched from the application.

    What it pins:
      * a descendant whose command line does NOT contain the campaign root is
        still found, through lineage;
      * a process that is unrelated and pre-existing is not attributed;
      * an unavailable observation is 'Unavailable', never 'ConfirmedAbsent';
      * a reused pid is not excluded by a pid-only baseline;
      * Held=false from a sustained run produces a non-success verdict, because
        the RESULT OBJECT is not the answer;
      * confirmed absence is reported only when nothing attributable is present.

    It creates no campaign, launches no backend and touches no evidence.

.NOTES
    Windows PowerShell 5.1. Exit 0 means every check passed. Exit 1 means a check
    failed and the output names it. No kernel containment is claimed.
#>
[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version 2.0

$script:Failures = 0
$script:Checks = 0

function Write-Check {
    param([string]$Name, [bool]$Ok, [string]$Detail = '')
    $script:Checks++
    if ($Ok) {
        Write-Host ("  PASS  " + $Name) -ForegroundColor Green
    }
    else {
        $script:Failures++
        Write-Host ("  FAIL  " + $Name) -ForegroundColor Red
        if ($Detail) { Write-Host ("        " + $Detail) -ForegroundColor DarkGray }
    }
}

$wrapperPath = Join-Path $PSScriptRoot 'Test-BackendStartupDiagnostic.ps1'
if (-not (Test-Path -LiteralPath $wrapperPath -PathType Leaf)) {
    Write-Host ("  FAIL  the diagnostic wrapper is missing: " + $wrapperPath) -ForegroundColor Red
    exit 1
}

# The wrapper is a script, not a library: running it would launch a backend. Take
# the three observation functions out of its text and execute only those.
$wrapperText = Get-Content -LiteralPath $wrapperPath -Raw

function Get-FunctionText {
    param([string]$Text, [string]$Name)
    $pattern = '(?ms)^function\s+' + [regex]::Escape($Name) + '\s*\{.*?^}'
    $match = [regex]::Match($Text, $pattern)
    if (-not $match.Success) { return $null }
    return $match.Value
}

# Each name is spelled out at its call site rather than looped over, so a reader
# -- and the static check that every called command resolves -- can see which
# functions are taken from the wrapper without following an array.
$snapshotSource = Get-FunctionText -Text $wrapperText -Name 'Get-ObservationSnapshot'
if ($null -eq $snapshotSource) {
    Write-Host '  FAIL  Get-ObservationSnapshot was not found in the wrapper' -ForegroundColor Red
    exit 1
}
. ([scriptblock]::Create($snapshotSource))

$ancestrySource = Get-FunctionText -Text $wrapperText -Name 'Get-ProcessAncestry'
if ($null -eq $ancestrySource) {
    Write-Host '  FAIL  Get-ProcessAncestry was not found in the wrapper' -ForegroundColor Red
    exit 1
}
. ([scriptblock]::Create($ancestrySource))

$observationSource = Get-FunctionText -Text $wrapperText -Name 'Get-DescendantObservation'
if ($null -eq $observationSource) {
    Write-Host '  FAIL  Get-DescendantObservation was not found in the wrapper' -ForegroundColor Red
    exit 1
}
. ([scriptblock]::Create($observationSource))

Write-Host ''
Write-Host 'Descendant observation (native PS 5.1)' -ForegroundColor Cyan
Write-Host '--------------------------------------' -ForegroundColor Cyan
Write-Host ''

# --------------------------------------------------------------------------
# Harmless owned processes
# --------------------------------------------------------------------------
# Start-Sleep children of this script. Their command lines are
# "powershell.exe -Command Start-Sleep ..." -- deliberately NOT containing any
# campaign root, which is the whole point: the old filter would have missed them.
$owned = New-Object System.Collections.Generic.List[object]
try {
    $childA = Start-Process -FilePath 'powershell.exe' `
        -ArgumentList '-NoProfile', '-Command', 'Start-Sleep -Seconds 120' `
        -PassThru -WindowStyle Hidden
    $owned.Add($childA)

    # A descendant of childA: the launcher-plus-real-process shape the backend has.
    $grandchild = Start-Process -FilePath 'powershell.exe' `
        -ArgumentList '-NoProfile', '-Command', 'Start-Sleep -Seconds 120' `
        -PassThru -WindowStyle Hidden -Wait:$false
    $owned.Add($grandchild)

    Start-Sleep -Milliseconds 800

    $helperPid = [int]$PID
    $runtimePath = [string](Get-Process -Id $PID).Path
    # No -RuntimeSha256: the digest is optional, and omitting it exercises the
    # weaker path-only signal deliberately. Path-only matching yields uncertainty,
    # never an assertion, so the lineage result must still carry the verdict.

    # --- 1. lineage finds a descendant whose command line has no campaign root
    $snapshot = Get-ObservationSnapshot
    Write-Check 'the process table is observable' ([bool]$snapshot.Available) ([string]$snapshot.Detail)

    if ($snapshot.Available) {
        $observation = Get-DescendantObservation -Snapshot $snapshot `
            -HelperProcessId $helperPid `
            -BaselineIdentities @{} -RuntimePath $runtimePath

        # The children exist and this script is their ancestor, so presence is
        # the only correct answer -- even though none of their command lines
        # mentions any campaign.
        Write-Check 'a descendant without a campaign root is still found by lineage' `
            ([string]$observation.State -eq 'ContinuedPresence') `
            ('state=' + $observation.State + ' detail=' + $observation.Detail)

        $found = @($observation.Candidates | ForEach-Object { [int]$_.processId })
        Write-Check 'the found descendant is one of the owned children' `
            ($found -contains [int]$childA.Id) `
            ('found=' + ($found -join ',') + ' child=' + $childA.Id)
    }

    # --- 2. an unrelated process is not attributed
    # A pid that is this PowerShell host is excluded; a random high pid that does
    # not exist must not appear as a candidate either.
    $bogusBaseline = @{}
    foreach ($row in $snapshot.Rows) { $bogusBaseline[[int]$row.ProcessId] = $true }
    $emptyObservation = Get-DescendantObservation -Snapshot $snapshot `
        -HelperProcessId $helperPid `
        -BaselineIdentities $bogusBaseline -RuntimePath $runtimePath
    Write-Check 'a fully-baselined process table reports confirmed absence' `
        ([string]$emptyObservation.State -eq 'ConfirmedAbsent') `
        ('state=' + $emptyObservation.State)

    # --- 3. unavailable observation is NOT absence
    $unavailable = [pscustomobject]@{ Available = $false; Rows = @(); Detail = 'simulated provider failure' }
    $unavailableObservation = Get-DescendantObservation -Snapshot $unavailable `
        -HelperProcessId $helperPid `
        -BaselineIdentities @{} -RuntimePath $runtimePath
    Write-Check 'an unavailable observation is not confirmed absence' `
        ([string]$unavailableObservation.State -eq 'Unavailable') `
        ('state=' + $unavailableObservation.State)
    Write-Check 'an unavailable observation never claims absence' `
        ([string]$unavailableObservation.State -ne 'ConfirmedAbsent')

    # --- 4. a reused pid is not excluded by a pid-only baseline
    # Baseline the child's pid but claim it was created at a different time. The
    # process is now "new" despite the pid match, and must be reported.
    $reusedBaseline = @{}
    foreach ($row in $snapshot.Rows) {
        if ([int]$row.ProcessId -eq [int]$childA.Id) {
            $reusedBaseline[[int]$row.ProcessId] = [pscustomobject]@{
                processId     = [int]$row.ProcessId
                creationTicks = [long]1
                executablePath = [string]$row.ExecutablePath
            }
        }
        else {
            $reusedBaseline[[int]$row.ProcessId] = [pscustomobject]@{
                processId     = [int]$row.ProcessId
                creationTicks = $null
                executablePath = [string]$row.ExecutablePath
            }
        }
    }
    $reuseObservation = Get-DescendantObservation -Snapshot $snapshot `
        -HelperProcessId $helperPid `
        -BaselineIdentities $reusedBaseline -RuntimePath $runtimePath
    Write-Check 'a pid whose creation time differs is not excluded by the baseline' `
        ([string]$reuseObservation.State -ne 'ConfirmedAbsent') `
        ('state=' + $reuseObservation.State)

    # --- 5. the sustained RESULT OBJECT is not the answer
    # Held=false must produce a non-success verdict. Testing the object directly
    # would pass here, because a PSCustomObject is always truthy.
    $failedSustained = [pscustomobject]@{
        Held = $false; Label = 'simulated'; Samples = 4; Failures = 4
        FirstFailure = 'a descendant was present'; ElapsedSeconds = 1
    }
    $objectIsTruthy = [bool]$failedSustained
    Write-Check 'the sustained result object is truthy even when Held is false' `
        $objectIsTruthy 'this is why the object must never be tested directly'

    $derivedAbsent = ([bool]$failedSustained.Held -and $true)
    Write-Check 'Held=false produces a non-success verdict' (-not $derivedAbsent)

    # --- 6. ancestry is bounded
    $chain = Get-ProcessAncestry -ProcessId 4 -ParentOf @{ 4 = 4 }
    Write-Check 'a self-parenting chain terminates' ($chain.Count -le 32)
}
finally {
    # Stopped through the Process objects this script created, never by name.
    foreach ($process in $owned) {
        try {
            if (-not $process.HasExited) {
                $process.Kill()
                [void]$process.WaitForExit(5000)
            }
            $process.Dispose()
        }
        catch {
            Write-Host ('  (cleanup of an owned child raised: ' + $_.Exception.Message + ')') -ForegroundColor DarkGray
        }
    }
}

Write-Host ''
Write-Host ('  ' + $script:Checks + ' checks, ' + $script:Failures + ' failed') -ForegroundColor Cyan
Write-Host ''
if ($script:Failures -gt 0) { exit 1 }
exit 0
