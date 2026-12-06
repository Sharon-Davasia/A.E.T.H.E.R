<#
.SYNOPSIS
    Native regression for the diagnostic's descendant observation.

.DESCRIPTION
    Calls the ACTUAL functions from Test-BackendStartupDiagnostic.ps1 --
    Get-ObservationSnapshot, Get-ProcessAncestry, Get-ObservedLineage and
    Get-DescendantObservation -- and asserts on the states they return. Nothing is
    reimplemented and no Python model stands in for the PowerShell.

    Two kinds of check, and they are kept separate on purpose:

      * DETERMINISTIC fixtures. Synthetic process tables passed to the real
        predicate. These are the only checks that can pin the identity arithmetic
        exactly -- a fixture can give a parent and a child deliberately different
        creation times, which no live pair of processes reliably will. Every
        fixture below exists because a live run cannot produce it on demand.

      * A LIVE integration case. Real, harmless, naturally-exiting processes, used
        only to confirm the predicate behaves on a real process table.

    The live topology is a genuine two-generation chain that EXITS ON ITS OWN:

        test script (helper) -> intermediate -> grandchild

    The intermediate starts the grandchild and then returns immediately. Because
    the grandchild is started detached (`-PassThru` on a child process is not
    enough -- it is launched and the intermediate simply returns), the
    intermediate's own process ends while the grandchild keeps running for a
    bounded sleep. The grandchild is then allowed to exit by itself.

    NO PROCESS IS EVER KILLED. There is no Kill call in this file, by design: a
    regression that has to force-terminate its own fixtures reintroduces exactly
    the signalling question the diagnostic is being corrected to avoid, and a
    cleanup that kills its evidence cannot be reviewed. Every process here is
    bounded by a timeout, waits for its own natural exit, and a failure to exit is
    reported as a FAILED check rather than repaired by force.

    Nothing is launched from the application. No backend, no AETHER campaign, no
    model. The evidence directory is a fresh unique temporary path, removed only
    after its contents have been printed.

.NOTES
    Windows PowerShell 5.1. Exit 0 means every check passed AND every owned
    process was observed to exit naturally. Exit 1 means a check failed, an exit
    was not observed, or a descendant is unaccounted for. No kernel containment is
    claimed; this is snapshot-based observation.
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

$commonPath = Join-Path $PSScriptRoot 'Wp03AcceptanceCommon.ps1'
$wrapperPath = Join-Path $PSScriptRoot 'Test-BackendStartupDiagnostic.ps1'
foreach ($required in @($commonPath, $wrapperPath)) {
    if (-not (Test-Path -LiteralPath $required -PathType Leaf)) {
        Write-Host ("  FAIL  a required script is missing: " + $required) -ForegroundColor Red
        exit 1
    }
}

# The accepted identity implementation. Reused, never reimplemented.
. $commonPath

$wrapperText = Get-Content -LiteralPath $wrapperPath -Raw

function Get-FunctionText {
    param([string]$Text, [string]$Name)
    $pattern = '(?ms)^function\s+' + [regex]::Escape($Name) + '\s*\{.*?^}'
    $match = [regex]::Match($Text, $pattern)
    if (-not $match.Success) { return $null }
    return $match.Value
}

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

# A fresh unique evidence directory under the temp path. Removed at the end, but
# only after its contents have been listed, so nothing needed for an
# investigation is destroyed silently.
$evidenceDir = Join-Path ([System.IO.Path]::GetTempPath()) ('wp03-observation-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $evidenceDir -Force | Out-Null

$helperPid = [int]$PID
$runtimePath = [string](Get-Process -Id $PID).Path

Write-Host ''
Write-Host 'Descendant observation (native PS 5.1)' -ForegroundColor Cyan
Write-Host '--------------------------------------' -ForegroundColor Cyan
Write-Host ("  evidence: " + $evidenceDir) -ForegroundColor DarkGray
Write-Host ''

# ==========================================================================
# Deterministic fixtures
# ==========================================================================
# Helper: a synthetic Win32_Process-shaped row.
function New-Row {
    param([int]$Id, [int]$Parent, $CreationTicks, [string]$Command = 'cmd.exe /c nothing')
    $created = $null
    if ($null -ne $CreationTicks) {
        $created = [datetime]::new([long]$CreationTicks, [System.DateTimeKind]::Utc)
    }
    return [pscustomobject]@{
        ProcessId       = $Id
        ParentProcessId = $Parent
        CreationDate    = $created
        ExecutablePath  = $runtimePath
        CommandLine     = $Command
    }
}

function New-Snapshot {
    param($Rows, [bool]$Available = $true, [string]$Detail = $null)
    return [pscustomobject]@{ Available = $Available; Rows = @($Rows); Detail = $Detail }
}

# Deliberately DIFFERENT creation times for parent and child. This is the whole
# point of the fixture: an implementation that compares one against the other
# cannot pass it, and no live pair of processes reliably differs by a known amount.
$T1 = 638000000000000000
$T2 = 638000000000000001
$T3 = 638000000000000002
$HELPER = 4242

Write-Host 'Deterministic fixtures' -ForegroundColor Yellow

# --- zero, one and multiple ancestors ------------------------------------
$zero = @(Get-ProcessAncestry -ProcessId 10 -ParentOf @{})
Write-Check 'zero ancestors is an empty array' ($zero -is [array] -and $zero.Count -eq 0) `
    ('type=' + $zero.GetType().Name)

$one = @(Get-ProcessAncestry -ProcessId 10 -ParentOf @{ 10 = 20 })
Write-Check 'one ancestor is a one-element array, not a scalar' `
    ($one -is [array] -and $one.Count -eq 1 -and $one[0] -eq 20) ('type=' + $one.GetType().Name)

$many = @(Get-ProcessAncestry -ProcessId 10 -ParentOf @{ 10 = 20; 20 = 30; 30 = 40 })
Write-Check 'multiple ancestors are returned nearest first' `
    ($many.Count -eq 3 -and $many[0] -eq 20 -and $many[2] -eq 40) ('chain=' + ($many -join ','))

Write-Check 'membership works on every shape' `
    ((-not ($zero -contains 20)) -and ($one -contains 20) -and ($many -contains 30))

# --- a retained child outliving its parent -------------------------------
# child 500 was recorded when its parent 400 was alive. Now only 500 remains,
# and 400 is gone from the table entirely.
$retainedOnly = @(
    New-Row -Id 500 -Parent 400 -CreationTicks $T2
)
$retained = @{ 500 = $T2 }
$orphan = Get-DescendantObservation -Snapshot (New-Snapshot $retainedOnly) `
    -HelperProcessId $HELPER -BaselineIdentities @{} -RuntimePath $runtimePath `
    -ObservedLineage $retained
Write-Check 'a retained child outlives its parent and stays attributable' `
    ([string]$orphan.State -eq 'ContinuedPresence') ('state=' + $orphan.State)
$orphanReason = @($orphan.Candidates | Where-Object { [int]$_.processId -eq 500 } | ForEach-Object { [string]$_.reason })
Write-Check 'it is attributed by its own retained record' `
    ($orphanReason -contains 'retained-self') ('reasons=' + ($orphanReason -join ','))

# --- the retained child's pid is reused ----------------------------------
# pid 500 is present again, created at a different time, and is NOT the child that
# was recorded. Its parent 400 is unrelated to the helper and is not in the
# retained record, so neither lineage branch can reach it. That matters: if 400
# were parented to the helper, the live-ancestry branch would attribute 500 anyway
# and the assertion below would pass for the wrong reason.
$reusedChild = @(
    New-Row -Id 500 -Parent 400 -CreationTicks $T3
    New-Row -Id 400 -Parent 1 -CreationTicks $T1
)
$reuseResult = Get-DescendantObservation -Snapshot (New-Snapshot $reusedChild) `
    -HelperProcessId $HELPER -BaselineIdentities @{} -RuntimePath $runtimePath `
    -ObservedLineage @{ 500 = $T2 }
$reuseReasons = @($reuseResult.Candidates | ForEach-Object { [string]$_.reason })
Write-Check 'a reused child pid is not attributed from the old record' `
    ((-not ($reuseReasons -contains 'retained-self')) -and
     (-not ($reuseReasons -contains 'live-ancestry'))) ('reasons=' + ($reuseReasons -join ','))

# --- a new child of a retained parent ------------------------------------
# 400 is recorded and still present with the SAME creation time, so a new child
# 600 of it can be attributed through the validated parent relationship. 400's own
# parent is 1 rather than the helper, so 400 is itself reached only through its
# retained record -- which is the point: the record survives the run that made it.
$newChildOfRetained = @(
    New-Row -Id 400 -Parent 1 -CreationTicks $T1
    New-Row -Id 600 -Parent 400 -CreationTicks $T3
)
$viaParent = Get-DescendantObservation -Snapshot (New-Snapshot $newChildOfRetained) `
    -HelperProcessId $HELPER -BaselineIdentities @{} -RuntimePath $runtimePath `
    -ObservedLineage @{ 400 = $T1 }
$viaParentReasons = @($viaParent.Candidates | Where-Object { [int]$_.processId -eq 600 } | ForEach-Object { [string]$_.reason })
Write-Check 'a new child of a live retained parent is attributable' `
    ($viaParentReasons -contains 'retained-parent') ('reasons=' + ($viaParentReasons -join ','))

# --- the parent pid is reused --------------------------------------------
# 400 is recorded with $T1 but is now present with $T3: a different process that
# merely inherited the pid. Its "child" 600 must NOT be attributed, because the
# parent relationship cannot be validated.
$reusedParent = @(
    New-Row -Id 400 -Parent 1 -CreationTicks $T3
    New-Row -Id 600 -Parent 400 -CreationTicks $T2
)
$reusedParentResult = Get-DescendantObservation -Snapshot (New-Snapshot $reusedParent) `
    -HelperProcessId $HELPER -BaselineIdentities @{} -RuntimePath $runtimePath `
    -ObservedLineage @{ 400 = $T1 }
$reusedParentReasons = @($reusedParentResult.Candidates | ForEach-Object { [string]$_.reason })
Write-Check 'a reused parent pid does not produce a proven lineage' `
    (-not ($reusedParentReasons -contains 'retained-parent')) `
    ('reasons=' + ($reusedParentReasons -join ','))

# --- a parent that has exited entirely -----------------------------------
# 400 is recorded but absent from the table. Its recorded child 600 is present.
# Nothing can validate the relationship, so no lineage may be invented.
$parentGone = @(
    New-Row -Id 600 -Parent 400 -CreationTicks $T3
)
$gone = Get-DescendantObservation -Snapshot (New-Snapshot $parentGone) `
    -HelperProcessId $HELPER -BaselineIdentities @{} -RuntimePath $runtimePath `
    -ObservedLineage @{ 400 = $T1 }
$goneReasons = @($gone.Candidates | ForEach-Object { [string]$_.reason })
Write-Check 'an absent parent does not produce an invented lineage' `
    (-not ($goneReasons -contains 'retained-parent')) ('reasons=' + ($goneReasons -join ','))

# --- missing creation metadata -------------------------------------------
# A descendant candidate whose creation time cannot be read is uncertainty.
$noTimes = @(
    New-Row -Id 700 -Parent $HELPER -CreationTicks $null
)
$missing = Get-DescendantObservation -Snapshot (New-Snapshot $noTimes) `
    -HelperProcessId $HELPER -BaselineIdentities @{} -RuntimePath $runtimePath
Write-Check 'missing creation metadata is not reported as absence' `
    ([string]$missing.State -ne 'ConfirmedAbsent') ('state=' + $missing.State)

# The lineage recorder must also refuse to record it, and say so.
$script:unresolvedLineage = $null
$recorded = Get-ObservedLineage -Snapshot (New-Snapshot $noTimes) -HelperProcessId $HELPER
Write-Check 'an unidentifiable descendant is not silently recorded' `
    (-not $recorded.ContainsKey(700)) ('recorded=' + ($recorded.Keys -join ','))
Write-Check 'an unidentifiable descendant is reported as unresolved lineage' `
    ($null -ne $script:unresolvedLineage)

# --- absence is not overwritten by an unrelated baseline -----------------
# A table of processes that are all pre-existing and unrelated, over a baseline
# that records them with their own creation times: absence, and only here.
$unrelated = @(
    New-Row -Id 800 -Parent 1 -CreationTicks $T1
    New-Row -Id 801 -Parent 1 -CreationTicks $T2
)
$base = @{
    800 = [pscustomobject]@{ processId = 800; creationTicks = $T1; executablePath = $runtimePath }
    801 = [pscustomobject]@{ processId = 801; creationTicks = $T2; executablePath = $runtimePath }
}
$absent = Get-DescendantObservation -Snapshot (New-Snapshot $unrelated) `
    -HelperProcessId $HELPER -BaselineIdentities $base -RuntimePath $runtimePath
Write-Check 'a fully-baselined unrelated table reports confirmed absence' `
    ([string]$absent.State -eq 'ConfirmedAbsent') ('state=' + $absent.State)

# The same table with ONE pid reused is no longer absence.
$baseReused = @{
    800 = [pscustomobject]@{ processId = 800; creationTicks = $T3; executablePath = $runtimePath }
    801 = [pscustomobject]@{ processId = 801; creationTicks = $T2; executablePath = $runtimePath }
}
$mismatch = Get-DescendantObservation -Snapshot (New-Snapshot $unrelated) `
    -HelperProcessId $HELPER -BaselineIdentities $baseReused -RuntimePath $runtimePath
Write-Check 'a reused baseline pid prevents confirmed absence' `
    ([string]$mismatch.State -ne 'ConfirmedAbsent') ('state=' + $mismatch.State)

# --- unavailable enumeration ---------------------------------------------
$unavailable = Get-DescendantObservation -Snapshot (New-Snapshot @() -Available $false -Detail 'simulated') `
    -HelperProcessId $HELPER -BaselineIdentities @{} -RuntimePath $runtimePath
Write-Check 'an unavailable enumeration is refused, not read as absence' `
    ([string]$unavailable.State -eq 'Unavailable') ('state=' + $unavailable.State)

# --- the runtime/module fallback must not satisfy a lineage test ---------
# A process matching the runtime path and the backend module, unrelated to the
# helper. It yields presence, but with NO lineage reason -- which is why every
# assertion above checks the reason and not merely that a pid appeared.
$fallback = @(
    New-Row -Id 900 -Parent 1 -CreationTicks $T1 -Command 'python.exe -m aether.channel.service'
)
$fallbackResult = Get-DescendantObservation -Snapshot (New-Snapshot $fallback) `
    -HelperProcessId $HELPER -BaselineIdentities @{} -RuntimePath $runtimePath
$fallbackReasons = @($fallbackResult.Candidates | ForEach-Object { [string]$_.reason })
Write-Check 'the runtime/module fallback yields no lineage reason' `
    (-not ($fallbackReasons -contains 'live-ancestry') -and
     -not ($fallbackReasons -contains 'retained-self') -and
     -not ($fallbackReasons -contains 'retained-parent')) `
    ('reasons=' + ($fallbackReasons -join ',') + ' state=' + $fallbackResult.State)

# ==========================================================================
# Live integration: a real two-generation chain that exits on its own
# ==========================================================================
Write-Host ''
Write-Host 'Live two-generation topology' -ForegroundColor Yellow

# The intermediate starts the grandchild, writes both pids to evidence, and
# RETURNS IMMEDIATELY. It does not wait for the grandchild, so its own process
# ends while the grandchild is still running. Nothing is killed at any point.
#
# The grandchild's sleep must be comfortably longer than the verification path
# that follows -- the pid wait, a snapshot, two identity captures and a lineage
# pass. At 6 s the grandchild could exit before "it survived its intermediate"
# was ever evaluated, which would make that check intermittent rather than
# failing. It is bounded either way; the only cost of a generous value is a
# slightly longer run.
#
# Arguments are passed as a single -Command string with every path single-quoted,
# so a temp path containing spaces survives intact.
$grandchildPidFile = Join-Path $evidenceDir 'grandchild.pid'
$intermediatePidFile = Join-Path $evidenceDir 'intermediate.pid'

function Format-Quoted {
    param([string]$Value)
    return "'" + ($Value -replace "'", "''") + "'"
}

$gcPidLiteral = Format-Quoted $grandchildPidFile
$imPidLiteral = Format-Quoted $intermediatePidFile

$intermediateScript = @"
`$ErrorActionPreference = 'Stop'
`$self = Start-Process -FilePath 'powershell.exe' -ArgumentList '-NoProfile', '-Command', 'Start-Sleep -Seconds 25' -PassThru -WindowStyle Hidden
Set-Content -LiteralPath $gcPidLiteral -Value ([string]`$self.Id)
Set-Content -LiteralPath $imPidLiteral -Value ([string]`$PID)
# Return immediately: the grandchild is NOT waited for, so this process ends
# while the grandchild is still alive.
exit 0
"@

$intermediate = $null
$grandchildPid = 0
$intermediatePid = 0
$topologyOk = $false

try {
    $intermediate = Start-Process -FilePath 'powershell.exe' `
        -ArgumentList '-NoProfile', '-Command', $intermediateScript `
        -PassThru -WindowStyle Hidden
    if ($null -eq $intermediate) { throw 'the intermediate did not start' }

    # Bounded wait for the grandchild pid to be reported.
    $deadline = (Get-Date).AddSeconds(20)
    while ((Get-Date) -lt $deadline) {
        if ((Test-Path -LiteralPath $grandchildPidFile -PathType Leaf) -and
            (Test-Path -LiteralPath $intermediatePidFile -PathType Leaf)) {
            $rawGc = (Get-Content -LiteralPath $grandchildPidFile -Raw).Trim()
            $rawIm = (Get-Content -LiteralPath $intermediatePidFile -Raw).Trim()
            if ($rawGc -match '^\d+$' -and $rawIm -match '^\d+$') {
                $grandchildPid = [int]$rawGc
                $intermediatePid = [int]$rawIm
                break
            }
        }
        Start-Sleep -Milliseconds 100
    }

    Write-Check 'the intermediate reported both pids' `
        ($grandchildPid -gt 0 -and $intermediatePid -gt 0) `
        ('grandchild=' + $grandchildPid + ' intermediate=' + $intermediatePid)

    if ($grandchildPid -gt 0) {
        # Accept the topology only after verifying it from the process table.
        $topology = Get-ObservationSnapshot
        if (-not $topology.Available) {
            Write-Check 'the process table is observable for the topology check' $false ([string]$topology.Detail)
        }
        else {
            $gcRow = $null
            foreach ($row in $topology.Rows) {
                if ([int]$row.ProcessId -eq $grandchildPid) { $gcRow = $row; break }
            }
            $parentMatches = ($null -ne $gcRow -and [int]$gcRow.ParentProcessId -eq $intermediatePid)
            Write-Check 'the grandchild reports the intermediate as its parent' $parentMatches `
                ('grandchild.parent=' + $(if ($null -ne $gcRow) { $gcRow.ParentProcessId } else { 'absent' }) +
                 ' intermediate=' + $intermediatePid)

            # Preserve both original observed identities BEFORE either can exit.
            # These are the records any later claim is compared against.
            $gcIdentity = Get-ProcessIdentity -ProcessId $grandchildPid
            $imIdentity = Get-ProcessIdentity -ProcessId $intermediatePid
            Write-Check 'the grandchild identity was captured while it was live' ($null -ne $gcIdentity)
            Write-Check 'the intermediate identity was captured while it was live' ($null -ne $imIdentity)

            if ($null -ne $gcIdentity -and $null -ne $imIdentity) {
                $gcIdentity | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $evidenceDir 'grandchild.identity.json')
                $imIdentity | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $evidenceDir 'intermediate.identity.json')
            }

            # Record the lineage while BOTH are present, exactly as the wrapper
            # does during execution.
            $liveLineage = Get-ObservedLineage -Snapshot $topology -HelperProcessId $helperPid
            Write-Check 'lineage records the intermediate while it is running' `
                ($liveLineage.ContainsKey($intermediatePid)) ('recorded=' + ($liveLineage.Keys -join ','))
            Write-Check 'lineage records the grandchild while it is running' `
                ($liveLineage.ContainsKey($grandchildPid)) ('recorded=' + ($liveLineage.Keys -join ','))

            # The intermediate is allowed to end on its own. It was written to
            # return immediately, so this is a short bounded wait, not a kill.
            $imExited = $intermediate.WaitForExit(15000)
            Write-Check 'the intermediate exited on its own, without being signalled' `
                ([bool]$imExited) 'it did not exit within the bounded window; it was NOT killed'

            if (-not $imExited) {
                # Do not kill it, and do not pretend the case was exercised.
                Write-Check 'the surviving-grandchild case could not be evaluated' $false `
                    'the intermediate outlived its bound, so the topology was never formed'
            }
            else {
                # The grandchild must still be alive, or there is nothing to test.
                $gcAfter = Get-Process -Id $grandchildPid -ErrorAction SilentlyContinue
                Write-Check 'the grandchild survived its intermediate' ($null -ne $gcAfter) `
                    'the grandchild exited with its parent, so the case did not occur'

                if ($null -ne $gcAfter) {
                    $after = Get-ObservationSnapshot
                    $survived = Get-DescendantObservation -Snapshot $after `
                        -HelperProcessId $helperPid -BaselineIdentities @{} `
                        -RuntimePath $runtimePath -ObservedLineage $liveLineage
                    $survivedReason = @($survived.Candidates |
                        Where-Object { [int]$_.processId -eq $grandchildPid } |
                        ForEach-Object { [string]$_.reason })
                    Write-Check 'the surviving grandchild is attributed by ITS OWN retained record' `
                        ($survivedReason -contains 'retained-self') `
                        ('state=' + $survived.State + ' reasons=' + ($survivedReason -join ','))
                    $topologyOk = $true

                    # Let the grandchild exit naturally within a bounded window.
                    $gcDeadline = (Get-Date).AddSeconds(30)
                    while ((Get-Date) -lt $gcDeadline) {
                        if ($null -eq (Get-Process -Id $grandchildPid -ErrorAction SilentlyContinue)) { break }
                        Start-Sleep -Milliseconds 200
                    }
                }

                # Whether or not it survived, it must be gone now, naturally.
                $gcGone = ($null -eq (Get-Process -Id $grandchildPid -ErrorAction SilentlyContinue))
                Write-Check 'the grandchild exited on its own within its bounded window' $gcGone `
                    'it did not exit; it was NOT killed and the evidence is retained'

                # ------------------------------------------------------------------
                # Confirmed absence, over a real pre-launch-style baseline
                # ------------------------------------------------------------------
                if ($gcGone) {
                    Write-Host ''
                    Write-Host 'Confirmed absence' -ForegroundColor Yellow

                    # Take a REAL baseline of the live table now that the fixtures
                    # are gone. Absence is then asserted against a table where every
                    # unrelated process is recorded, so the result cannot be driven
                    # by pre-existing processes being mistaken for new ones.
                    $baselineNow = @{}
                    $quiet = $null
                    $quietDeadline = (Get-Date).AddSeconds(10)
                    while ((Get-Date) -lt $quietDeadline) {
                        $quiet = Get-ObservationSnapshot
                        if (-not $quiet.Available) { Start-Sleep -Milliseconds 250; continue }
                        $baselineNow = @{}
                        foreach ($row in $quiet.Rows) {
                            $createdTicks = $null
                            if ($null -ne $row.CreationDate) {
                                try { $createdTicks = ([datetime]$row.CreationDate).ToUniversalTime().Ticks } catch { $createdTicks = $null }
                            }
                            $baselineNow[[int]$row.ProcessId] = [pscustomobject]@{
                                processId      = [int]$row.ProcessId
                                creationTicks  = $createdTicks
                                executablePath = [string]$row.ExecutablePath
                            }
                        }
                        $nowResult = Get-DescendantObservation -Snapshot $quiet `
                            -HelperProcessId $helperPid -BaselineIdentities $baselineNow `
                            -RuntimePath $runtimePath -ObservedLineage $liveLineage
                        if ([string]$nowResult.State -eq 'ConfirmedAbsent') { break }
                        Start-Sleep -Milliseconds 250
                    }
                    if (-not $topologyOk) {
                        # Without the surviving-descendant case the retained
                        # lineage was never exercised, so a clean absence here
                        # would be a weaker claim than it looks.
                        Write-Check 'the surviving-descendant case was exercised before absence' $false `
                            'absence is reported, but the retained-lineage path was not exercised'
                    }
                    Write-Check 'confirmed absence is reported once the owned descendants have exited' `
                        ([string]$nowResult.State -eq 'ConfirmedAbsent') `
                        ('state=' + $nowResult.State + ' detail=' + $nowResult.Detail)
                }
            }
        }
    }
}
finally {
    # No process is killed. The two owned processes are waited for within a bound,
    # and a process that does not exit is REPORTED, not terminated.
    $unresolved = @()

    # A bounded window in which each owned process is allowed to finish on its
    # own. Nothing is signalled; this only decides when to stop waiting and report.
    if ($null -ne $intermediate -and -not $intermediate.HasExited) {
        [void]$intermediate.WaitForExit(15000)
    }
    if ($grandchildPid -gt 0) {
        $gcWait = (Get-Date).AddSeconds(45)
        while ((Get-Date) -lt $gcWait) {
            if ($null -eq (Get-Process -Id $grandchildPid -ErrorAction SilentlyContinue)) { break }
            Start-Sleep -Milliseconds 200
        }
    }

    if ($grandchildPid -gt 0) {
        if ($null -ne (Get-Process -Id $grandchildPid -ErrorAction SilentlyContinue)) {
            $unresolved += ('grandchild ' + $grandchildPid)
        }
    }
    if ($null -ne $intermediate -and -not $intermediate.HasExited) {
        $unresolved += ('intermediate ' + $intermediate.Id)
    }
    if ($unresolved.Count -gt 0) {
        Write-Check ('no owned process remains running (' + ($unresolved -join ', ') + ')') $false `
            'left running deliberately: killing it would destroy the evidence'
    }
    else {
        Write-Check 'no owned process remains running' $true
    }

    # Print what is in the evidence directory, then remove it. Nothing is deleted
    # before it has been listed, so a failure investigation has the record.
    Write-Host ('  evidence retained at: ' + $evidenceDir) -ForegroundColor DarkGray
    Get-ChildItem -LiteralPath $evidenceDir -File -ErrorAction SilentlyContinue |
        ForEach-Object { Write-Host ('    ' + $_.Name + '  ' + $_.Length + ' B') -ForegroundColor DarkGray }
    if ($script:Failures -eq 0) {
        Remove-Item -LiteralPath $evidenceDir -Recurse -Force -ErrorAction SilentlyContinue
    }
    else {
        Write-Host '  evidence directory NOT removed: the run failed and the record is needed' -ForegroundColor Yellow
    }
}

Write-Host ''
Write-Host ('  ' + $script:Checks + ' checks, ' + $script:Failures + ' failed') -ForegroundColor Cyan
Write-Host ''
if ($script:Failures -gt 0) { exit 1 }
exit 0
