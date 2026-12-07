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

# --- a retained descendant whose command line is unreadable --------------
# Identity is evaluated BEFORE the optional command-line classification. A process
# whose pid and creation time match a previously observed descendant is
# attributable on its own record; whether its command line can be read has no
# bearing on that. Gating on the command line first discarded a process there was
# positive evidence about.
$noCommandLine = @(
    [pscustomobject]@{
        ProcessId       = 500
        ParentProcessId = 1
        CreationDate    = [datetime]::new([long]$T2, [System.DateTimeKind]::Utc)
        ExecutablePath  = $runtimePath
        CommandLine     = $null
    }
)
$blind = Get-DescendantObservation -Snapshot (New-Snapshot $noCommandLine) `
    -HelperProcessId $HELPER -BaselineIdentities @{} -RuntimePath $runtimePath `
    -ObservedLineage @{ 500 = $T2 }
$blindReason = @($blind.Candidates | Where-Object { [int]$_.processId -eq 500 } |
    ForEach-Object { [string]$_.reason })
Write-Check 'a retained descendant with an unreadable command line is still attributable' `
    ($blindReason -contains 'retained-self') `
    ('state=' + $blind.State + ' reasons=' + ($blindReason -join ','))

# The same row WITHOUT a record is not attributable, and is reported as
# incomplete rather than silently dropped.
$blindUnknown = Get-DescendantObservation -Snapshot (New-Snapshot $noCommandLine) `
    -HelperProcessId $HELPER -BaselineIdentities @{} -RuntimePath $runtimePath
Write-Check 'an unrecorded process with an unreadable command line is incomplete, not absent' `
    ([string]$blindUnknown.State -eq 'Incomplete') ('state=' + $blindUnknown.State)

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
# Live integration: a real two-generation chain, synchronized by handshake
# ==========================================================================
Write-Host ''
Write-Host 'Live two-generation topology' -ForegroundColor Yellow

# The previous version told the intermediate to start its grandchild, publish the
# pids and exit immediately, and then required the intermediate to be ALIVE while
# the test enumerated the table, captured identities and recorded lineage. Those
# requirements contradict each other: whether the intermediate happened to still
# be running was a race, and "it survived its launcher" was intermittently
# evaluating a topology that had already dissolved. Longer sleeps do not fix a
# race; they only make it rarer.
#
# A handshake replaces it. Both sides wait on a file in the unique evidence
# directory, with a finite deadline on each:
#
#   1. intermediate starts the grandchild and publishes both pids;
#   2. intermediate waits for a RELEASE marker, up to its own deadline;
#   3. test verifies both instances, captures their ORIGINAL identities and
#      records the actual lineage -- while the intermediate is provably alive;
#   4. test publishes the release marker;
#   5. intermediate exits on its own;
#   6. test confirms the ORIGINAL grandchild instance still matches its captured
#      identity, and is attributed specifically through retained-self;
#   7. grandchild exits on its own within its own bound.
#
# Every wait is finite, so a failure at any step ends in a reported check rather
# than a hang. No path anywhere kills a process.
$grandchildPidFile = Join-Path $evidenceDir 'grandchild.pid'
$intermediatePidFile = Join-Path $evidenceDir 'intermediate.pid'
$releaseFile = Join-Path $evidenceDir 'release.marker'

function Format-Quoted {
    param([string]$Value)
    return "'" + ($Value -replace "'", "''") + "'"
}

$gcPidLiteral = Format-Quoted $grandchildPidFile
$imPidLiteral = Format-Quoted $intermediatePidFile
$releaseLiteral = Format-Quoted $releaseFile

# Both bounds are finite so neither process can outlive the test: the grandchild
# sleeps for its own bound, and the intermediate's release wait has a deadline so
# a test that dies before releasing still leaves nothing running.
$intermediateScript = @"
`$ErrorActionPreference = 'Stop'
`$self = Start-Process -FilePath 'powershell.exe' -ArgumentList '-NoProfile', '-Command', 'Start-Sleep -Seconds 40' -PassThru -WindowStyle Hidden
Set-Content -LiteralPath $gcPidLiteral -Value ([string]`$self.Id)
Set-Content -LiteralPath $imPidLiteral -Value ([string]`$PID)
# Hold the topology open until the test has captured what it needs.
`$deadline = (Get-Date).AddSeconds(30)
while ((Get-Date) -lt `$deadline) {
    if (Test-Path -LiteralPath $releaseLiteral) { break }
    Start-Sleep -Milliseconds 100
}
exit 0
"@

$intermediate = $null
$intermediatePid = 0
$grandchildPid = 0
$gcIdentity = $null
$imIdentity = $null
# The verified grandchild handle. Its absence is an incomplete observation, never
# evidence that the process exited.
$gcProcess = $null
$gcHandleVerified = $false
$topologyOk = $false
$liveLineage = @{}
$releasePublished = $false

try {
    # --- B: ONE genuine pre-launch baseline, taken before anything starts ----
    # The earlier version rebuilt a baseline from the post-execution snapshot it
    # was evaluating. That is rebaselining: it can only show that nothing changed
    # since the last look. This baseline is taken once, here, and reused for every
    # later observation in the live case.
    $preLaunchBaseline = @{}
    $preLaunchSnapshot = Get-ObservationSnapshot
    if (-not $preLaunchSnapshot.Available) {
        Write-Check 'a pre-launch baseline could be taken' $false ([string]$preLaunchSnapshot.Detail)
    }
    else {
        foreach ($row in $preLaunchSnapshot.Rows) {
            $createdTicks = $null
            if ($null -ne $row.CreationDate) {
                try { $createdTicks = ([datetime]$row.CreationDate).ToUniversalTime().Ticks } catch { $createdTicks = $null }
            }
            $preLaunchBaseline[[int]$row.ProcessId] = [pscustomobject]@{
                processId      = [int]$row.ProcessId
                creationTicks  = $createdTicks
                executablePath = [string]$row.ExecutablePath
            }
        }
        Write-Check 'a pre-launch baseline was taken before anything started' `
            ($preLaunchBaseline.Count -gt 0) ('baseline=' + $preLaunchBaseline.Count + ' processes')
    }

    # --- 1: start the intermediate ------------------------------------------
    $intermediate = Start-Process -FilePath 'powershell.exe' `
        -ArgumentList '-NoProfile', '-Command', $intermediateScript `
        -PassThru -WindowStyle Hidden
    Write-Check 'the intermediate process was launched' ($null -ne $intermediate)

    if ($null -eq $intermediate) {
        Write-Check 'the live topology could not be formed' $false 'no intermediate process'
    }
    else {
        $launchedPid = [int]$intermediate.Id

        # --- 1/2: wait for both pids to be published ------------------------
        $deadline = (Get-Date).AddSeconds(20)
        $filesReadable = $false
        while ((Get-Date) -lt $deadline) {
            if ((Test-Path -LiteralPath $grandchildPidFile -PathType Leaf) -and
                (Test-Path -LiteralPath $intermediatePidFile -PathType Leaf)) {
                $rawGc = (Get-Content -LiteralPath $grandchildPidFile -Raw).Trim()
                $rawIm = (Get-Content -LiteralPath $intermediatePidFile -Raw).Trim()
                if ($rawGc -match '^\d+$' -and $rawIm -match '^\d+$') {
                    $grandchildPid = [int]$rawGc
                    $intermediatePid = [int]$rawIm
                    $filesReadable = $true
                    break
                }
            }
            Start-Sleep -Milliseconds 100
        }

        Write-Check 'the intermediate published both pids' $filesReadable `
            ('grandchild=' + $grandchildPid + ' intermediate=' + $intermediatePid)

        if (-not $filesReadable) {
            Write-Check 'the live topology could not be formed' $false `
                'the pid files were never published; nothing was killed and the evidence is retained'
        }
        else {
            Write-Check 'the reported intermediate pid is the launched process object' `
                ($intermediatePid -eq $launchedPid) `
                ('reported=' + $intermediatePid + ' launched=' + $launchedPid)

            # --- 3: verify both instances while the intermediate is held -----
            $heldSnapshot = Get-ObservationSnapshot
            $heldUsable = $false
            if (-not $heldSnapshot.Available) {
                Write-Check 'the process table is observable while the topology is held' $false `
                    ([string]$heldSnapshot.Detail)
            }
            else {
                $gcRow = $null
                $imRow = $null
                foreach ($row in $heldSnapshot.Rows) {
                    if ([int]$row.ProcessId -eq $grandchildPid) { $gcRow = $row }
                    if ([int]$row.ProcessId -eq $intermediatePid) { $imRow = $row }
                }
                Write-Check 'the intermediate is alive while the topology is held' ($null -ne $imRow)
                Write-Check 'the grandchild is alive while the topology is held' ($null -ne $gcRow)
                Write-Check 'the grandchild reports the intermediate as its parent' `
                    ($null -ne $gcRow -and $null -ne $imRow -and
                     [int]$gcRow.ParentProcessId -eq [int]$imRow.ProcessId) `
                    ('grandchild.parent=' + $(if ($null -ne $gcRow) { $gcRow.ParentProcessId } else { 'absent' }))

                # ORIGINAL identities, captured while both are provably alive.
                $gcIdentity = Get-ProcessIdentity -ProcessId $grandchildPid
                $imIdentity = Get-ProcessIdentity -ProcessId $intermediatePid
                $heldUsable = ($null -ne $gcIdentity -and $null -ne $imIdentity)
                Write-Check 'both original identities were captured while alive' $heldUsable

                # A HANDLE to the grandchild, verified against that identity while
                # the topology is held. Exit is later observed through this object.
                #
                # Test-ProcessIdentity is a fail-closed IDENTITY predicate: it
                # returns false for an exited process, for a recycled pid, for a
                # malformed record and for a handle it cannot read. Negating it
                # therefore does not mean "the process is gone" -- it means "this
                # is not provably our process", which is a different statement and
                # a weaker one. Only a Process object can report an actual exit.
                $gcProcess = $null
                $gcHandleVerified = $false
                if ($heldUsable) {
                    $gcProcess = Get-Process -Id $grandchildPid -ErrorAction SilentlyContinue
                    if ($null -ne $gcProcess) {
                        try {
                            # -Process makes the comparison include the object we
                            # will later wait on, so the handle is proven to be the
                            # process the identity describes.
                            $gcHandleVerified = Test-ProcessIdentity -Identity $gcIdentity `
                                -ProcessId $grandchildPid -Process $gcProcess
                        }
                        catch {
                            $gcHandleVerified = $false
                        }
                    }
                }
                Write-Check 'the grandchild handle was verified against the original identity' `
                    $gcHandleVerified 'without a verified handle, no exit can be observed'

                if ($heldUsable) {
                    $gcIdentity | ConvertTo-Json -Depth 4 |
                        Set-Content -LiteralPath (Join-Path $evidenceDir 'grandchild.identity.json')
                    $imIdentity | ConvertTo-Json -Depth 4 |
                        Set-Content -LiteralPath (Join-Path $evidenceDir 'intermediate.identity.json')

                    $liveLineage = Get-ObservedLineage -Snapshot $heldSnapshot -HelperProcessId $helperPid
                    Write-Check 'lineage records both processes while held' `
                        ($liveLineage.ContainsKey($intermediatePid) -and
                         $liveLineage.ContainsKey($grandchildPid)) `
                        ('recorded=' + ($liveLineage.Keys -join ','))
                }
                else {
                    Write-Check 'the held topology was captured before release' $false `
                        'identity capture failed; release is still published so the intermediate exits on its own'
                }
            }

            # --- 4: release. Published on EVERY path below, including failure,
            #        so the intermediate always gets its chance to exit naturally.
            Set-Content -LiteralPath $releaseFile -Value 'release'
            $releasePublished = $true
            Write-Check 'the release marker was published' $releasePublished

            # --- 5: the intermediate exits naturally -------------------------
            $imExited = $intermediate.WaitForExit(30000)
            Write-Check 'the intermediate exited on its own after release' ([bool]$imExited) `
                'it did not exit within its bound; it was NOT killed'

            if ($imExited -and $heldUsable) {
                # --- 6: the ORIGINAL grandchild instance must survive --------
                # A matching pid is not proof -- the pid could have been
                # recycled. The captured record decides.
                $gcStillOriginal = $false
                try {
                    $gcStillOriginal = Test-ProcessIdentity -Identity $gcIdentity -ProcessId $grandchildPid
                }
                catch {
                    $gcStillOriginal = $false
                }
                Write-Check 'the original grandchild instance survived its launcher' $gcStillOriginal `
                    'the captured identity did not match, so no claim is made'

                if ($gcStillOriginal) {
                    $after = Get-ObservationSnapshot
                    $survived = Get-DescendantObservation -Snapshot $after `
                        -HelperProcessId $helperPid -BaselineIdentities $preLaunchBaseline `
                        -RuntimePath $runtimePath -ObservedLineage $liveLineage
                    $survivedReason = @($survived.Candidates |
                        Where-Object { [int]$_.processId -eq $grandchildPid } |
                        ForEach-Object { [string]$_.reason })
                    Write-Check 'the surviving grandchild is attributed specifically by retained-self' `
                        ($survivedReason -contains 'retained-self') `
                        ('state=' + $survived.State + ' reasons=' + ($survivedReason -join ','))
                    $topologyOk = $true
                }

                # --- 7: the grandchild exits naturally in its own bound ------
                # Exit is observed from the VERIFIED HANDLE, not inferred from a
                # failed identity test. WaitForExit returns true only when the
                # process has actually terminated; a timeout returns false and is
                # reported as an exit that was not observed.
                $gcGone = $false
                $gcExitObserved = $false
                if ($gcHandleVerified -and $null -ne $gcProcess) {
                    try {
                        $gcExitObserved = [bool]$gcProcess.WaitForExit(60000)
                    }
                    catch {
                        # The wait itself failed. That is an observation failure,
                        # not an exit, and it must not become one.
                        Write-Check 'the grandchild exit could be observed' $false `
                            ('WaitForExit raised: ' + $_.Exception.Message)
                        $gcExitObserved = $false
                    }
                    if ($gcExitObserved) {
                        try { $gcGone = [bool]$gcProcess.HasExited } catch { $gcGone = $false }
                    }
                }
                else {
                    Write-Check 'the grandchild exit could be observed' $false `
                        'no verified handle was available, so the exit was never observed'
                }
                Write-Check 'the grandchild exited on its own within its bound' `
                    ($gcExitObserved -and $gcGone) `
                    'it did not exit, or its exit was not observed; it was NOT killed and the evidence is retained'

                # The handle is deliberately NOT disposed here. This is not the end
                # of its life: the finally block still observes the exit through it,
                # and disposing now made that observation run against a released
                # object -- which throws, so the last check would have reported an
                # exception instead of an exit. It is disposed exactly once, at the
                # very end of finally, after every observation is complete.

                # --- confirmed absence, from the SAME pre-launch baseline ----
                if ($gcGone -and $topologyOk) {
                    Write-Host ''
                    Write-Host 'Confirmed absence' -ForegroundColor Yellow

                    # Initialized BEFORE the loop. An enumeration that never
                    # succeeds must produce an explicit failed check, not an
                    # undefined-variable exception.
                    $nowResult = [pscustomobject]@{
                        State  = 'Unavailable'
                        Detail = 'no observation completed within the window'
                    }
                    $nowDeadline = (Get-Date).AddSeconds(10)
                    while ((Get-Date) -lt $nowDeadline) {
                        $nowSnapshot = Get-ObservationSnapshot
                        if (-not $nowSnapshot.Available) { Start-Sleep -Milliseconds 250; continue }
                        $nowResult = Get-DescendantObservation -Snapshot $nowSnapshot `
                            -HelperProcessId $helperPid -BaselineIdentities $preLaunchBaseline `
                            -RuntimePath $runtimePath -ObservedLineage $liveLineage
                        if ([string]$nowResult.State -eq 'ConfirmedAbsent') { break }
                        Start-Sleep -Milliseconds 250
                    }

                    # Scoped claim: the OWNED processes are gone from the
                    # pre-launch baseline view. Whether every unrelated process on
                    # the host is observable is a separate question, and is not
                    # asserted here -- this is not a containment claim.
                    Write-Check 'the owned topology is absent from the pre-launch baseline view' `
                        ([string]$nowResult.State -eq 'ConfirmedAbsent') `
                        ('state=' + $nowResult.State + ' detail=' + $nowResult.Detail)
                    if ([string]$nowResult.State -eq 'Unavailable') {
                        Write-Check 'the absence window was measurable' $false `
                            'every enumeration in the window was unavailable'
                    }
                }
            }
        }
    }
}
finally {
    # No process is killed. The two owned processes are waited for within a bound,
    # and a process that does not exit is REPORTED, not terminated.
    $unresolved = @()

    # If the handshake never got as far as releasing, publish it now. The
    # intermediate also has its own deadline, so this is not required for it to
    # end -- it only makes the ending deterministic instead of waiting one out.
    if (-not $releasePublished -and (Test-Path -LiteralPath $evidenceDir -PathType Container)) {
        try { Set-Content -LiteralPath $releaseFile -Value 'release-final' } catch { }
    }

    # A bounded window in which each owned process is allowed to finish on its
    # own. Nothing is signalled; this only decides when to stop waiting and report.
    # The result is CAPTURED, not discarded.
    $imWaitExited = $true
    if ($null -ne $intermediate -and -not $intermediate.HasExited) {
        $imWaitExited = [bool]$intermediate.WaitForExit(20000)
    }
    # The grandchild's state is decided by EXIT, not by a failed identity test.
    #
    # Test-ProcessIdentity is fail-closed: it is false for an exited process, for a
    # recycled pid, for a malformed record, and for an observation it cannot make.
    # Treating `-not Test-ProcessIdentity` as "it exited" therefore reports a clean
    # cleanup for a process that is still running but no longer identifiable, and
    # a `catch { $false }` around it turns a failed observation into success.
    # Only a verified handle can report an actual exit.
    $gcUnverified = $false
    if ($grandchildPid -gt 0) {
        if ($gcHandleVerified -and $null -ne $gcProcess) {
            $gcExit = $false
            try {
                $gcExit = [bool]$gcProcess.WaitForExit(60000)
                if (-not $gcExit) { $gcExit = [bool]$gcProcess.HasExited }
            }
            catch {
                # A failed wait is not an exit.
                $gcUnverified = $true
                Write-Host ('  (the grandchild exit could not be observed: ' +
                    $_.Exception.Message + ')') -ForegroundColor Yellow
            }
            if ($gcExit) {
                # It exited; if the pid is now in use, it is a different process.
                Write-Host ('  (the grandchild exited; handle disposed)') -ForegroundColor DarkGray
            }
            elseif (-not $gcUnverified) {
                $unresolved += ('grandchild ' + $grandchildPid)
            }
        }
        else {
            # No verified handle was ever obtained, so this test cannot say the
            # process exited. That is an incomplete observation, and it is reported
            # as one rather than assumed away.
            $gcUnverified = $true
        }
    }
    if ($null -ne $intermediate -and -not $intermediate.HasExited) {
        $unresolved += ('intermediate ' + $intermediate.Id)
    }
    elseif ($null -ne $intermediate -and -not $imWaitExited) {
        # It was still running when the window opened and gone by the time it
        # closed. That is an exit we did not observe, which is not the same claim.
        Write-Host ('  (the intermediate exited after its wait window closed)') -ForegroundColor DarkGray
    }
    if ($gcUnverified) {
        Write-Check 'the grandchild exit was observed' $false `
            'no verified handle, or the wait failed: this is an incomplete observation, not a cleanup'
    }

    # The success claim needs BOTH conditions. With only the unresolved collection
    # tested, a run that failed to observe the grandchild's exit -- and therefore
    # added nothing to $unresolved -- printed a failure and then "no owned process
    # remains running", which is the one sentence the run must never get wrong.
    if ($gcUnverified) {
        Write-Check 'no owned process remains running' $false `
            'the grandchild exit was not observed, so its absence is not established'
    }
    elseif ($unresolved.Count -gt 0) {
        Write-Check ('no owned process remains running (' + ($unresolved -join ', ') + ')') $false `
            'left running deliberately: killing it would destroy the evidence'
    }
    else {
        Write-Check 'no owned process remains running' $true
    }

    # Disposed exactly once, here, after EVERY observation and every verdict is
    # complete. Disposing earlier released a handle the finally block still had to
    # wait on.
    try { if ($null -ne $gcProcess) { $gcProcess.Dispose() } } catch { }

    # The evidence directory is NEVER removed, on any path.
    #
    # It holds the pid files, the release marker and the original identity records
    # for both processes. Deleting it on success destroys the only record of what
    # was observed, and a regression whose purpose is to prove an observation
    # happened cannot also be the thing that erases the proof. It is printed here
    # so the location survives in the run output either way.
    Write-Host ''
    Write-Host ('  EVIDENCE PRESERVED: ' + $evidenceDir) -ForegroundColor Cyan
    Get-ChildItem -LiteralPath $evidenceDir -Force -ErrorAction SilentlyContinue |
        ForEach-Object { Write-Host ('    ' + $_.Name + '  ' + $_.Length + ' B') -ForegroundColor DarkGray }
}

Write-Host ''
Write-Host ('  ' + $script:Checks + ' checks, ' + $script:Failures + ' failed') -ForegroundColor Cyan
Write-Host ('  evidence: ' + $evidenceDir) -ForegroundColor Cyan
Write-Host ''
if ($script:Failures -gt 0) { exit 1 }
exit 0
