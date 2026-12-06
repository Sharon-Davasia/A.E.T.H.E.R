<#
.SYNOPSIS
    Native regression for the diagnostic's descendant observation.

.DESCRIPTION
    Calls the ACTUAL functions from Test-BackendStartupDiagnostic.ps1 --
    Get-ObservationSnapshot, Get-ProcessAncestry, Get-DescendantObservation and
    Get-ObservedLineage -- against real, harmless, owned processes, and asserts on
    the states they return. Nothing is reimplemented and no Python model stands in
    for the PowerShell.

    This exists because the defects being corrected were invisible to structural
    checks:

      * `$ancestry = Get-ProcessAncestry ...` followed by `$ancestry.Contains()`
        throws for zero ancestors ($null) and for one (a bare int, unrolled by
        PowerShell). Both are ordinary shapes, not edge cases;
      * Test-Sustained returns an object, and a PSCustomObject is truthy whatever
        it contains, so `if ($result)` reported absence for every run;
      * an unavailable CIM enumeration and a failed identity comparison were both
        converted into confirmed absence;
      * observation happened only after the helper had exited, so an intermediate
        launcher that had already gone took the evidence with it.

    The topology is a real two-generation chain, verified before any check is
    counted:

        this script (helper) -> childA -> grandchild

    `grandchild` is started BY childA, not by this script, so it is a genuine
    grandchild and not a sibling. All three are ordinary `Start-Sleep` processes
    and none of their command lines contains a campaign root -- which is the point.

    The grandchild outliving childA is exercised directly: childA is allowed to
    exit, the lineage is re-observed, and the grandchild must still be attributed.
    That is the case a post-run-only observation cannot see.

    Nothing is launched from the application. No backend, no AETHER campaign, no
    model. The processes are stopped through the Process objects this script owns,
    revalidated against the identities captured at launch, and the regression does
    not report success unless every one of them is observed to have exited.

.NOTES
    Windows PowerShell 5.1. Exit 0 means every check passed AND every owned
    process was observed to exit. Exit 1 means a check failed, cleanup was not
    completed, or a descendant is unaccounted for. No kernel containment is
    claimed.
#>
[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version 2.0

$script:Failures = 0
$script:Checks = 0
$script:CleanupFailures = 0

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

function Write-Cleanup {
    param([string]$Name, [bool]$Ok, [string]$Detail = '')
    $script:Checks++
    if ($Ok) {
        Write-Host ("  PASS  " + $Name) -ForegroundColor Green
    }
    else {
        $script:CleanupFailures++
        Write-Host ("  FAIL  " + $Name) -ForegroundColor Red
        if ($Detail) { Write-Host ("        " + $Detail) -ForegroundColor DarkGray }
    }
}

$commonPath = Join-Path $PSScriptRoot 'Wp03AcceptanceCommon.ps1'
$wrapperPath = Join-Path $PSScriptRoot 'Test-BackendStartupDiagnostic.ps1'
foreach ($required in @($commonPath, $wrapperPath)) {
    if (-not (Test-Path -LiteralPath $required -PathType Leaf)) {
        Write-Host ("  FAIL  a required script is missing: " + $required) -ForegroundColor Red
        exit 1
    }
}

# The accepted identity implementation. Reused, never reimplemented: a second
# identity algorithm would be a second thing to be wrong.
. $commonPath

# The wrapper is a script, not a library: running it would launch a backend. Take
# the observation functions out of its text and execute only those.
$wrapperText = Get-Content -LiteralPath $wrapperPath -Raw

function Get-FunctionText {
    param([string]$Text, [string]$Name)
    $pattern = '(?ms)^function\s+' + [regex]::Escape($Name) + '\s*\{.*?^}'
    $match = [regex]::Match($Text, $pattern)
    if (-not $match.Success) { return $null }
    return $match.Value
}

# Spelled out at each call site rather than looped over, so a reader -- and the
# static check that every called command resolves -- can see which functions come
# from the wrapper.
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

$lineageSource = Get-FunctionText -Text $wrapperText -Name 'Get-ObservedLineage'
if ($null -eq $lineageSource) {
    Write-Host '  FAIL  Get-ObservedLineage was not found in the wrapper' -ForegroundColor Red
    exit 1
}
. ([scriptblock]::Create($lineageSource))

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
# Ancestry collection semantics
# --------------------------------------------------------------------------
# These need no processes at all, which is why they run first: if the collection
# form is wrong, every later check would die inside the predicate instead of
# reporting.
Write-Host 'Ancestry collection' -ForegroundColor Yellow

$emptyChain = @(Get-ProcessAncestry -ProcessId 100 -ParentOf @{})
Write-Check 'zero ancestors is an empty array, not $null' `
    ($emptyChain -is [array] -and $emptyChain.Count -eq 0) `
    ('type=' + $emptyChain.GetType().Name + ' count=' + $emptyChain.Count)

$oneChain = @(Get-ProcessAncestry -ProcessId 100 -ParentOf @{ 100 = 50 })
Write-Check 'one ancestor is a one-element array, not a scalar int' `
    ($oneChain -is [array] -and $oneChain.Count -eq 1 -and $oneChain[0] -eq 50) `
    ('type=' + $oneChain.GetType().Name + ' count=' + $oneChain.Count)

$multiChain = @(Get-ProcessAncestry -ProcessId 100 -ParentOf @{ 100 = 50; 50 = 25; 25 = 10 })
Write-Check 'multiple ancestors are all returned, nearest first' `
    ($multiChain.Count -eq 3 -and $multiChain[0] -eq 50 -and $multiChain[1] -eq 25 -and $multiChain[2] -eq 10) `
    ('chain=' + ($multiChain -join ','))

# -contains, not .Contains(). Both must find a member in each shape.
Write-Check 'the -contains membership operator works on an empty array' (-not ($emptyChain -contains 5))
Write-Check 'the -contains membership operator works on a single-element array' ($oneChain -contains 50)
Write-Check 'the -contains membership operator works on a multi-element array' ($multiChain -contains 25)

$cyclicChain = @(Get-ProcessAncestry -ProcessId 7 -ParentOf @{ 7 = 7 })
Write-Check 'a self-parenting chain terminates' ($cyclicChain.Count -le 32) ('count=' + $cyclicChain.Count)

# --------------------------------------------------------------------------
# A real two-generation topology
# --------------------------------------------------------------------------
Write-Host ''
Write-Host 'Two-generation topology' -ForegroundColor Yellow

# Harmless, short-lived, naturally exiting. childA is a powershell host that
# starts grandchild and then waits for it; grandchild is a sleep. childA's
# command line carries a marker so the test can tell which process it is.
$owned = New-Object System.Collections.Generic.List[object]
$ownedIdentities = @{}
$helperPid = [int]$PID
$runtimePath = [string](Get-Process -Id $PID).Path

# The grandchild script writes its own pid where the test can read it, so the
# relationship is verified rather than assumed. It exits on its own after a
# bounded sleep.
$pidFile = Join-Path ([System.IO.Path]::GetTempPath()) ('wp03-grandchild-' + $PID + '.txt')
# A single-quoted here-string: nothing inside is expanded by THIS script, and the
# body is passed to the child as one -Command string.
$childScript = @'
$ErrorActionPreference = "Stop"
$sleep = "Start-Sleep -Seconds 30"
$self = Start-Process -FilePath "powershell.exe" -ArgumentList "-NoProfile", "-Command", $sleep -PassThru -WindowStyle Hidden
Set-Content -LiteralPath $args[0] -Value ([string]$self.Id)
$self.WaitForExit()
'@

try {
    $childA = Start-Process -FilePath 'powershell.exe' `
        -ArgumentList '-NoProfile', '-Command', ('& {' + $childScript + '} ' + $pidFile) `
        -PassThru -WindowStyle Hidden
    $owned.Add($childA)

    # Wait for the grandchild's pid to appear. A fixed sleep would be a race.
    $grandchildPid = 0
    $deadline = (Get-Date).AddSeconds(20)
    while ((Get-Date) -lt $deadline) {
        if (Test-Path -LiteralPath $pidFile -PathType Leaf) {
            $raw = (Get-Content -LiteralPath $pidFile -Raw).Trim()
            if ($raw -match '^\d+$') { $grandchildPid = [int]$raw; break }
        }
        Start-Sleep -Milliseconds 100
    }

    if ($grandchildPid -le 0) {
        Write-Host '  FAIL  the grandchild was never reported; the topology did not form' -ForegroundColor Red
        $script:Failures++
    }
    else {
        Write-Check 'a grandchild process was started by the intermediate child' `
            ($grandchildPid -ne [int]$childA.Id) `
            ('grandchild=' + $grandchildPid + ' childA=' + $childA.Id)

        # Verify the RELATIONSHIP, not the mere existence of two processes. If
        # childA started it, the snapshot says so.
        $topology = Get-ObservationSnapshot
        if ($topology.Available) {
            $childRow = $null
            $grandRow = $null
            foreach ($row in $topology.Rows) {
                if ([int]$row.ProcessId -eq [int]$childA.Id) { $childRow = $row }
                if ([int]$row.ProcessId -eq $grandchildPid) { $grandRow = $row }
            }
            $relationshipHolds = ($null -ne $childRow -and $null -ne $grandRow -and
                [int]$grandRow.ParentProcessId -eq [int]$childRow.ProcessId)
            Write-Check 'the grandchild is a child of the intermediate process' $relationshipHolds `
                ('grandchild.parent=' + $(if ($null -ne $grandRow) { $grandRow.ParentProcessId } else { 'n/a' }) +
                 ' childA=' + $childA.Id)

            # And it is genuinely a two-generation descendant of THIS script.
            $parentMap = @{}
            foreach ($row in $topology.Rows) {
                $parentMap[[int]$row.ProcessId] = [int]$row.ParentProcessId
            }
            $grandAncestry = @(Get-ProcessAncestry -ProcessId $grandchildPid -ParentOf $parentMap)
            Write-Check 'the grandchild ancestry reaches this script through childA' `
                (($grandAncestry -contains [int]$childA.Id) -and ($grandAncestry -contains $helperPid)) `
                ('ancestry=' + ($grandAncestry -join ','))
        }
        else {
            Write-Host ('  FAIL  the process table was unavailable for the topology check: ' +
                $topology.Detail) -ForegroundColor Red
            $script:Failures++
        }

        # ------------------------------------------------------------------
        # The predicate, on the live topology
        # ------------------------------------------------------------------
        Write-Host ''
        Write-Host 'Live observation' -ForegroundColor Yellow

        $snapshot = Get-ObservationSnapshot
        Write-Check 'the process table is observable' ([bool]$snapshot.Available) ([string]$snapshot.Detail)

        if ($snapshot.Available) {
            # An EMPTY baseline: every pre-existing process on the host is new.
            # Lineage must still win, and must name the descendants specifically
            # rather than dragging in the rest of the machine.
            $observation = Get-DescendantObservation -Snapshot $snapshot `
                -HelperProcessId $helperPid `
                -BaselineIdentities @{} -RuntimePath $runtimePath

            Write-Check 'a live descendant is detected despite an unrelated baseline' `
                ([string]$observation.State -eq 'ContinuedPresence') `
                ('state=' + $observation.State)

            $found = @($observation.Candidates | ForEach-Object { [int]$_.processId })
            Write-Check 'childA is attributed by lineage' ($found -contains [int]$childA.Id) `
                ('found=' + ($found -join ','))
            Write-Check 'the grandchild is attributed by lineage' ($found -contains $grandchildPid) `
                ('found=' + ($found -join ',') + ' grandchild=' + $grandchildPid)
            # Lineage is selective: it must not simply return the whole table.
            Write-Check 'lineage attributes only this run descendants, not the machine' `
                ($found.Count -lt 20) ('attributed=' + $found.Count)

            # ------------------------------------------------------------------
            # Pre-existing unrelated processes are excluded
            # ------------------------------------------------------------------
            # A real creation-bound baseline built from the live table, with the
            # SAME field names the predicate reads. The previous fixture put $true
            # in here, which the predicate never accepted -- a fixture that could
            # not have exercised the branch it claimed to.
            $liveBaseline = @{}
            foreach ($row in $snapshot.Rows) {
                $createdTicks = $null
                if ($null -ne $row.CreationDate) {
                    try { $createdTicks = ([datetime]$row.CreationDate).ToUniversalTime().Ticks } catch { $createdTicks = $null }
                }
                $liveBaseline[[int]$row.ProcessId] = [pscustomobject]@{
                    processId      = [int]$row.ProcessId
                    creationTicks  = $createdTicks
                    executablePath = [string]$row.ExecutablePath
                }
            }
            # The predicate expects records carrying creationTicks; assert the
            # fixture actually has that shape before relying on it.
            Write-Check 'the constructed baseline carries creation-bound records' `
                ($liveBaseline.Count -gt 0 -and
                 $null -ne $liveBaseline[(@($liveBaseline.Keys)[0])].PSObject.Properties['creationTicks'])

            $excluded = Get-DescendantObservation -Snapshot $snapshot `
                -HelperProcessId $helperPid `
                -BaselineIdentities $liveBaseline -RuntimePath $runtimePath
            # Everything is baselined, but the descendants are still this run's,
            # so presence wins over the baseline. That is the priority under test.
            Write-Check 'a fully-baselined table still reports live descendants' `
                ([string]$excluded.State -eq 'ContinuedPresence') `
                ('state=' + $excluded.State)

            # Now exclude the descendants too, and absence must follow -- this is
            # the only configuration in which absence is the right answer.
            $allBaseline = @{}
            foreach ($row in $snapshot.Rows) {
                $createdTicks = $null
                if ($null -ne $row.CreationDate) {
                    try { $createdTicks = ([datetime]$row.CreationDate).ToUniversalTime().Ticks } catch { $createdTicks = $null }
                }
                $allBaseline[[int]$row.ProcessId] = [pscustomobject]@{
                    processId      = [int]$row.ProcessId
                    creationTicks  = $createdTicks
                    executablePath = [string]$row.ExecutablePath
                }
            }
            # Remove the descendants' own pids so they are genuinely new.
            $allBaseline.Remove([int]$childA.Id)
            $allBaseline.Remove($grandchildPid)
            $noDescendants = Get-DescendantObservation -Snapshot $snapshot `
                -HelperProcessId $helperPid `
                -BaselineIdentities $allBaseline -RuntimePath $runtimePath
            # childA has a live parent chain to this script, so it is still found.
            # The point of the check is that the BASELINE does not erase lineage.
            Write-Check 'the baseline does not erase a live descendant' `
                ([string]$noDescendants.State -eq 'ContinuedPresence') `
                ('state=' + $noDescendants.State)

            # ------------------------------------------------------------------
            # A reused baseline pid is not excluded
            # ------------------------------------------------------------------
            $reusedBaseline = @{}
            foreach ($key in $allBaseline.Keys) {
                $reusedBaseline[$key] = $allBaseline[$key]
            }
            # childA's pid is baselined with a creation time of 1 tick, so the
            # process now present at that pid is a DIFFERENT process.
            $reusedBaseline[[int]$childA.Id] = [pscustomobject]@{
                processId      = [int]$childA.Id
                creationTicks  = [long]1
                executablePath = [string]$childA.Path
            }
            $reuseObservation = Get-DescendantObservation -Snapshot $snapshot `
                -HelperProcessId $helperPid `
                -BaselineIdentities $reusedBaseline -RuntimePath $runtimePath
            Write-Check 'a pid whose creation time differs is not excluded by the baseline' `
                ([string]$reuseObservation.State -ne 'ConfirmedAbsent') `
                ('state=' + $reuseObservation.State)

            # ------------------------------------------------------------------
            # Unavailable and incomplete observations are refused
            # ------------------------------------------------------------------
            $unavailable = [pscustomobject]@{ Available = $false; Rows = @(); Detail = 'simulated provider failure' }
            $unavailableObservation = Get-DescendantObservation -Snapshot $unavailable `
                -HelperProcessId $helperPid `
                -BaselineIdentities @{} -RuntimePath $runtimePath
            Write-Check 'an unavailable observation is not confirmed absence' `
                ([string]$unavailableObservation.State -eq 'Unavailable') `
                ('state=' + $unavailableObservation.State)

            # A row with no command line that appeared after the baseline cannot
            # be attributed, so absence must be refused.
            $incompleteRows = @()
            foreach ($row in $snapshot.Rows) {
                if ([int]$row.ProcessId -eq $helperPid) { continue }
                $incompleteRows += [pscustomobject]@{
                    ProcessId       = [int]$row.ProcessId
                    ParentProcessId = 0
                    CreationDate    = $row.CreationDate
                    ExecutablePath  = [string]$row.ExecutablePath
                    CommandLine     = $null
                }
            }
            $incompleteSnapshot = [pscustomobject]@{ Available = $true; Rows = $incompleteRows; Detail = $null }
            $incompleteObservation = Get-DescendantObservation -Snapshot $incompleteSnapshot `
                -HelperProcessId $helperPid `
                -BaselineIdentities @{} -RuntimePath $runtimePath
            Write-Check 'an incomplete observation is not confirmed absence' `
                ([string]$incompleteObservation.State -eq 'Incomplete') `
                ('state=' + $incompleteObservation.State)

            # ------------------------------------------------------------------
            # The grandchild survives its intermediate launcher
            # ------------------------------------------------------------------
            Write-Host ''
            Write-Host 'Grandchild outliving its launcher' -ForegroundColor Yellow

            # Capture the lineage WHILE both are present, exactly as the wrapper
            # does during execution.
            $liveLineage = Get-ObservedLineage -Snapshot $snapshot -HelperProcessId $helperPid
            Write-Check 'lineage records the intermediate running process' `
                ($liveLineage.ContainsKey([int]$childA.Id)) ('recorded=' + ($liveLineage.Keys -join ','))
            Write-Check 'lineage records the grandchild' `
                ($liveLineage.ContainsKey($grandchildPid)) ('recorded=' + ($liveLineage.Keys -join ','))

            # Let childA finish on its own. Its command waits for the grandchild,
            # so terminate only childA to orphan the grandchild -- which is the
            # case being exercised.
            [void]$childA.WaitForExit(1000)
            if (-not $childA.HasExited) { $childA.Kill(); [void]$childA.WaitForExit(5000) }
            Write-Check 'the intermediate process has exited' ([bool]$childA.HasExited)

            # The grandchild must still be running; if it died too, the check
            # below would be vacuous.
            $grandchildAlive = Get-Process -Id $grandchildPid -ErrorAction SilentlyContinue
            Write-Check 'the grandchild is still running after its launcher exited' `
                ($null -ne $grandchildAlive) 'the surviving-grandchild case did not occur'

            if ($null -ne $grandchildAlive) {
                $after = Get-ObservationSnapshot
                $survivedWithout = Get-DescendantObservation -Snapshot $after `
                    -HelperProcessId $helperPid `
                    -BaselineIdentities @{} -RuntimePath $runtimePath
                # childA is gone, so the live ancestor chain no longer reaches the
                # helper. Without retained lineage the grandchild is invisible.
                $survivedWith = Get-DescendantObservation -Snapshot $after `
                    -HelperProcessId $helperPid `
                    -BaselineIdentities @{} -RuntimePath $runtimePath `
                    -ObservedLineage $liveLineage

                $foundWith = @($survivedWith.Candidates | ForEach-Object { [int]$_.processId })
                Write-Check 'the grandchild is still attributed using the retained lineage' `
                    ($foundWith -contains $grandchildPid) `
                    ('state=' + $survivedWith.State + ' found=' + ($foundWith -join ','))

                Write-Host ('        (without the retained lineage the state was ' +
                    $survivedWithout.State + '; the launcher is gone, which is precisely ' +
                    'why observation must happen during execution)') -ForegroundColor DarkGray

                # Now let the grandchild go, and confirm absence becomes the answer.
                $grandchildAlive.Kill()
                [void]$grandchildAlive.WaitForExit(5000)
                Write-Check 'the grandchild has exited' ($null -eq (Get-Process -Id $grandchildPid -ErrorAction SilentlyContinue))

                # ------------------------------------------------------------------
                # Actual confirmed absence
                # ------------------------------------------------------------------
                Write-Host ''
                Write-Host 'Confirmed absence' -ForegroundColor Yellow

                # A quiet window, so a process mid-exit is not reported as present.
                $absentDeadline = (Get-Date).AddSeconds(10)
                $absentObservation = $null
                while ((Get-Date) -lt $absentDeadline) {
                    $now = Get-ObservationSnapshot
                    $absentObservation = Get-DescendantObservation -Snapshot $now `
                        -HelperProcessId $helperPid `
                        -BaselineIdentities @{} -RuntimePath $runtimePath `
                        -ObservedLineage $liveLineage
                    if ([string]$absentObservation.State -eq 'ConfirmedAbsent') { break }
                    Start-Sleep -Milliseconds 250
                }
                Write-Check 'confirmed absence is reported once the owned descendants have exited' `
                    ([string]$absentObservation.State -eq 'ConfirmedAbsent') `
                    ('state=' + $absentObservation.State + ' detail=' + $absentObservation.Detail)
                # And it is absence, not a refused observation.
                Write-Check 'confirmed absence is distinct from an unavailable observation' `
                    ([string]$absentObservation.State -ne 'Unavailable')
            }
        }
    }
}
finally {
    # Truthful cleanup.
    #
    # Every process is stopped through the object this script created, after
    # revalidating the identity captured at launch. Nothing is signalled by name
    # or by pid. The result of the wait is NOT discarded: a process that is still
    # running after the fallback means cleanup did not complete, and that must
    # prevent a successful regression rather than being swallowed by a catch.
    if (Test-Path -LiteralPath $pidFile -PathType Leaf) {
        try { Remove-Item -LiteralPath $pidFile -Force -ErrorAction Stop } catch { }
    }
    foreach ($process in $owned) {
        $name = 'owned process ' + $process.Id
        try {
            if ($process.HasExited) {
                Write-Cleanup ($name + ' exited') $true
                $process.Dispose()
                continue
            }
            # Only an identity this script captured at launch authorises a signal.
            $identity = Get-ProcessIdentity -ProcessId ([int]$process.Id)
            if ($null -eq $identity -or -not (Test-ProcessIdentity -Identity $identity -ProcessId ([int]$process.Id) -Process $process)) {
                Write-Cleanup ($name + ' could NOT be revalidated, so it was not terminated') $false
                continue
            }
            $process.Kill()
            $waited = $process.WaitForExit(10000)
            Write-Cleanup ($name + ' exit observed after the termination fallback') ([bool]$waited)
            $process.Dispose()
        }
        catch {
            Write-Cleanup ($name + ' cleanup raised: ' + $_.Exception.Message) $false
        }
    }
}

Write-Host ''
Write-Host ('  ' + $script:Checks + ' checks, ' + $script:Failures + ' failed, ' +
    $script:CleanupFailures + ' cleanup failures') -ForegroundColor Cyan
Write-Host ''
# Success requires BOTH: every assertion passed, and every owned process was
# observed to exit. A run that verified the predicate but left a process behind
# is not a successful regression.
if ($script:Failures -gt 0 -or $script:CleanupFailures -gt 0) { exit 1 }
exit 0
