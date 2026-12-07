<#
.SYNOPSIS
    Native regression for the process identity implementation.

.DESCRIPTION
    Runs the ACTUAL production helpers -- Get-ProcessIdentity and
    Test-ProcessIdentity from Wp03AcceptanceCommon.ps1 -- against one harmless
    process this script creates and owns. Nothing is reimplemented here: if the
    helpers change, this procedure tests the change.

    Background: the native shutdown refused all four campaign processes because
    the recorded creation time came from CIM while the live value came from .NET
    Process.StartTime. In the owner's four samples those differed by +8, +8, +1
    and +3 ticks -- 0.8, 0.8, 0.1 and 0.3 MICROSECONDS. The deltas are
    sub-microsecond, and two of them are one tick. That is why a tolerance was
    not the fix: no tolerance admits a 1-tick agreement while still rejecting a
    recycled pid that started a tick away.

    What this establishes, all through the real helpers:
      * a freshly recorded identity verifies against its own live process,
        including the exact Process object and a JSON round trip matching how
        the session record is persisted;
      * a record missing startTimeTicks is refused (old schema);
      * a wrong pid, a wrong startTimeTicks (including ONE tick), a wrong
        executable path and a wrong digest are each refused;
      * an exited process is refused;
      * missing or null identity fields are refused rather than throwing.

    The CIM-versus-.NET delta is reported as an OBSERVATION. It is not asserted:
    whether the two interfaces differ on a given machine is a property of that
    machine, and requiring a nonzero delta would make the procedure fail on a
    host where the measurement happens to agree.

    What it does NOT prove: kernel-enforced process containment. Identity
    verification is a check-then-act sequence over Windows process APIs. There is
    no Job Object here and none is claimed.

.NOTES
    Windows PowerShell 5.1. Exit 0 means every check passed and the owned child
    was cleaned up. Exit 1 means a check failed. Exit 3 means the child could not
    be cleaned up, or could not be proven ours at cleanup time -- that is a
    failure of this procedure and is reported, never suppressed.
#>
[CmdletBinding()]
param(
    # Seconds the owned child should live. Kept well above the duration of the
    # checks so the process exits on its own rather than needing a kill.
    [int]$ChildLifetimeSeconds = 120
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version 2.0

$script:Failures = 0
$script:Checks = 0
$script:CleanupProblem = $null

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

# The real helpers. Dot-sourcing is the documented use of this file and it is
# definition-only, so nothing executes as a side effect.
$commonPath = Join-Path $PSScriptRoot 'Wp03AcceptanceCommon.ps1'
if (-not (Test-Path -LiteralPath $commonPath -PathType Leaf)) {
    Write-Host ("  FAIL  the production helpers are missing: " + $commonPath) -ForegroundColor Red
    exit 1
}
. $commonPath

foreach ($required in @('Get-ProcessIdentity', 'Test-ProcessIdentity', 'Get-Sha256')) {
    if (-not (Get-Command -Name $required -CommandType Function -ErrorAction SilentlyContinue)) {
        Write-Host ("  FAIL  the production helper " + $required + " is not available") -ForegroundColor Red
        exit 1
    }
}

# A clone of a record, so a test can corrupt one field without touching the
# original. Built through JSON so the clone is the same SHAPE a persisted record
# has after ConvertFrom-Json, which is the shape Test-ProcessIdentity actually
# sees at shutdown.
function Copy-RecordLikePersisted {
    param($Record)
    return (ConvertTo-Json -InputObject $Record -Depth 8 -Compress | ConvertFrom-Json)
}

function Set-RecordField {
    param($Record, [string]$Name, $Value)
    $copy = Copy-RecordLikePersisted -Record $Record
    # Under StrictMode 2.0 a missing member would throw inside the pipeline, so
    # the absence is reported rather than left to surface as an uncontrolled
    # exception that aborts the whole procedure.
    $property = $copy.PSObject.Properties[$Name]
    if ($null -eq $property) { throw ("the record has no field '" + $Name + "' to replace") }
    $property.Value = $Value
    return $copy
}

function Remove-RecordField {
    param($Record, [string]$Name)
    $copy = Copy-RecordLikePersisted -Record $Record
    $copy.PSObject.Properties.Remove($Name)
    return $copy
}

Write-Host ''
Write-Host 'Process identity implementation (native PS 5.1, real helpers)' -ForegroundColor Cyan
Write-Host '------------------------------------------------------------' -ForegroundColor Cyan
Write-Host ''

# --------------------------------------------------------------------------
# One owned, harmless child. It sleeps a fixed time and exits by itself; the
# preferred cleanup is to let it do exactly that.
# --------------------------------------------------------------------------
$psExe = Join-Path $PSHOME 'powershell.exe'
if (-not (Test-Path -LiteralPath $psExe -PathType Leaf)) { $psExe = (Get-Process -Id $PID).Path }

Write-Host '  starting one owned child (powershell -Command Start-Sleep)' -ForegroundColor DarkGray
# Everything the cleanup block reads is initialised here. The capture inside the
# try can fail -- that is one of the conditions this procedure tests -- and a
# StrictMode read of an unset variable in the finally block would replace a
# reported cleanup result with an exception.
$recorded = $null
$probe = $null
$probeRecorded = $null
$probeId = $null

$child = Start-Process -FilePath $psExe `
    -ArgumentList '-NoProfile', '-NonInteractive', '-Command', ("Start-Sleep -Seconds " + $ChildLifetimeSeconds) `
    -PassThru -WindowStyle Hidden
if ($null -eq $child) {
    Write-Host '  FAIL  could not start the owned child' -ForegroundColor Red
    exit 1
}
$childProcessId = [int]$child.Id
Write-Host ("  owned child pid " + $childProcessId) -ForegroundColor DarkGray
Write-Host ''

try {
    # Settle: StartTime is available at once, but CIM can lag a new process.
    $deadline = (Get-Date).AddSeconds(15)
    do {
        Start-Sleep -Milliseconds 200
        $recorded = Get-ProcessIdentity -ProcessId $childProcessId
    } while (($null -eq $recorded -or $null -eq $recorded.startTimeTicks) -and (Get-Date) -lt $deadline)

    if ($null -eq $recorded -or $null -eq $recorded.startTimeTicks) {
        Write-Check 'the owned child has a measurable identity' $false 'no start time was recorded'
        throw 'cannot continue without an identity'
    }

    # ---- 1. valid recorded/live identity, via the real predicate -------
    Write-Check 'a freshly recorded identity verifies against its own process' (
        Test-ProcessIdentity -Identity $recorded -ProcessId $childProcessId
    ) 'Test-ProcessIdentity refused a process it had just recorded'

    # ---- 2. the exact Process object --------------------------------
    Write-Check 'the identity verifies with the exact Process object about to be signalled' (
        Test-ProcessIdentity -Identity $recorded -ProcessId $childProcessId -Process $child
    ) 'the object-bound check refused the process the object refers to'

    # ---- 3. JSON round trip, as persisted and reloaded --------------
    $reloaded = Copy-RecordLikePersisted -Record $recorded
    Write-Check 'an identity survives a JSON round trip and still verifies' (
        Test-ProcessIdentity -Identity $reloaded -ProcessId $childProcessId -Process $child
    ) 'a deserialized record did not verify'
    Write-Check 'the round trip preserves startTimeTicks exactly' (
        [long]$reloaded.startTimeTicks -eq [long]$recorded.startTimeTicks
    ) ("recorded " + $recorded.startTimeTicks + "; reloaded " + $reloaded.startTimeTicks)

    # ---- 4. missing startTimeTicks (old schema) ---------------------
    $noField = Remove-RecordField -Record $reloaded -Name 'startTimeTicks'
    Write-Check 'a record with no startTimeTicks is refused' (
        -not (Test-ProcessIdentity -Identity $noField -ProcessId $childProcessId)
    ) 'a record lacking the field was accepted'

    # ---- 5. null startTimeTicks -------------------------------------
    $nullField = Set-RecordField -Record $reloaded -Name 'startTimeTicks' -Value $null
    Write-Check 'a record with a null startTimeTicks is refused' (
        -not (Test-ProcessIdentity -Identity $nullField -ProcessId $childProcessId)
    ) 'a record with a null start time was accepted'

    # ---- 6. incorrect pid -------------------------------------------
    Write-Check 'an identity recorded for another pid is refused' (
        -not (Test-ProcessIdentity -Identity $reloaded -ProcessId ($childProcessId + 1))
    ) 'a mismatched pid was accepted'

    # ---- 7. incorrect startTimeTicks, including ONE tick ------------
    $oneTick = Set-RecordField -Record $reloaded -Name 'startTimeTicks' -Value ([long]$reloaded.startTimeTicks + 1)
    Write-Check 'a one-tick difference in startTimeTicks is refused' (
        -not (Test-ProcessIdentity -Identity $oneTick -ProcessId $childProcessId -Process $child)
    ) 'a one-tick difference was accepted; a tolerance has been introduced'
    $bigSkew = Set-RecordField -Record $reloaded -Name 'startTimeTicks' -Value ([long]$reloaded.startTimeTicks + 600000000)
    Write-Check 'a large difference in startTimeTicks is refused' (
        -not (Test-ProcessIdentity -Identity $bigSkew -ProcessId $childProcessId -Process $child)
    ) 'a large skew was accepted'

    # ---- 8. incorrect executable path -------------------------------
    $otherPath = Set-RecordField -Record $reloaded -Name 'executablePath' -Value ([string]$reloaded.executablePath + '.not-this-one')
    Write-Check 'a mismatched executable path is refused' (
        -not (Test-ProcessIdentity -Identity $otherPath -ProcessId $childProcessId -Process $child)
    ) 'a different executable path was accepted'

    # ---- 9. incorrect digest ----------------------------------------
    $otherDigest = Set-RecordField -Record $reloaded -Name 'executableSha256' -Value ('0' * 64)
    Write-Check 'a mismatched executable digest is refused' (
        -not (Test-ProcessIdentity -Identity $otherDigest -ProcessId $childProcessId -Process $child)
    ) 'a different digest was accepted'
    $noDigest = Set-RecordField -Record $reloaded -Name 'executableSha256' -Value $null
    Write-Check 'a missing executable digest is refused' (
        -not (Test-ProcessIdentity -Identity $noDigest -ProcessId $childProcessId -Process $child)
    ) 'an absent digest was accepted'

    # ---- 9b. field presence and type --------------------------------
    # Every required field is validated before it is read or converted. A
    # malformed record must be refused, not thrown: this is the gate that
    # decides whether a signal may be sent.
    $malformedCases = @(
        @{ Name = 'processId';        Value = $null },
        @{ Name = 'executablePath';   Value = $null },
        @{ Name = 'executableSha256'; Value = $null }
    )
    foreach ($case in $malformedCases) {
        $removed = Remove-RecordField -Record $reloaded -Name $case.Name
        $refused = $false
        try {
            $refused = -not (Test-ProcessIdentity -Identity $removed -ProcessId $childProcessId)
        }
        catch {
            $refused = $false
        }
        Write-Check ("a record with no '" + $case.Name + "' is refused, not thrown") $refused `
            'an absent required field raised or was accepted'
    }

    # A value of the wrong type must also be refused rather than converted.
    #
    # The last three are the ones a "numeric" check that merely casts to [long]
    # would accept: [long] truncates a fractional double and a decimal, and an
    # 18-digit double is accepted by the cast even though it is not the integer
    # that was recorded -- 638000000000000001 and 638000000000000000 are the same
    # double. A record holding a float is a record whose provenance is unknown.
    $typedCases = @(
        @{ Name = 'processId';        Value = 'not-a-number'; Why = 'a numeric field holding text' }
        @{ Name = 'startTimeTicks';   Value = 'not-a-number'; Why = 'a tick count holding text' }
        @{ Name = 'executablePath';   Value = 12345;           Why = 'a path holding a number' }
        @{ Name = 'executableSha256'; Value = 42;              Why = 'a digest holding a number' }
        @{ Name = 'processId';        Value = 4321.5;          Why = 'a pid holding a fractional double' }
        @{ Name = 'processId';        Value = [decimal]4321.5; Why = 'a pid holding a fractional decimal' }
        @{ Name = 'startTimeTicks';   Value = [double]638000000000000000;
           Why = 'an 18-digit tick count represented as a double' }
        @{ Name = 'startTimeTicks';   Value = 638000000000000000.5;
           Why = 'a tick count holding a fraction' }
        @{ Name = 'startTimeTicks';   Value = [uint64]::MaxValue;
           Why = 'a tick count that overflows Int64' }
        @{ Name = 'processId';        Value = -1;              Why = 'a negative pid' }
    )
    foreach ($case in $typedCases) {
        $typed = Set-RecordField -Record $reloaded -Name $case.Name -Value $case.Value
        $refused = $false
        try {
            $refused = -not (Test-ProcessIdentity -Identity $typed -ProcessId $childProcessId -Process $child)
        }
        catch {
            $refused = $false
        }
        Write-Check ("a record whose " + $case.Name + " is the wrong type is refused") $refused `
            ($case.Why + ' was accepted or raised')
    }

    # An empty digest is not a digest. This was already checked, but it is the
    # case a "present but blank" record produces.
    $blank = Set-RecordField -Record $reloaded -Name 'executableSha256' -Value '   '
    Write-Check 'a blank executable digest is refused' (
        -not (Test-ProcessIdentity -Identity $blank -ProcessId $childProcessId -Process $child)
    ) 'a whitespace digest was accepted'

    # ---- 10. observation, not a prerequisite ------------------------
    # The two interfaces are reported so the operator can see them. Whether they
    # differ is a property of this host; the check above already proves the
    # comparison is same-source, so a zero delta is not a failure.
    # StrictMode 2.0 raises on a missing property, so presence is checked
    # explicitly rather than being read optimistically.
    if ($null -ne $recorded.PSObject.Properties['creationTicks'] -and
        $null -ne $recorded.creationTicks) {
        $delta = [long]$recorded.startTimeTicks - [long]$recorded.creationTicks
        Write-Host ("        observation: CIM " + $recorded.creationTicks +
            " | .NET " + $recorded.startTimeTicks + " | delta " + $delta + " ticks (0.1 us per tick)") -ForegroundColor DarkGray
        Write-Host '        (a nonzero delta is expected but NOT required by this procedure)' -ForegroundColor DarkGray
    }
    else {
        Write-Host '        observation: CIM creation time unavailable on this host' -ForegroundColor DarkGray
    }

    # ---- 11. an exited process is refused ---------------------------
    #
    # The identity must be captured WHILE the process is alive, and must be
    # shown to verify against it first. A capture that failed and then "passed"
    # this test would prove nothing: it would report success for never having
    # had an identity to test with. That is the trap the previous version fell
    # into, treating $null as a passing result.
    $probe = Start-Process -FilePath $psExe `
        -ArgumentList '-NoProfile', '-NonInteractive', '-Command', 'Start-Sleep -Seconds 30' `
        -PassThru -WindowStyle Hidden
    $probeId = [int]$probe.Id

    $probeRecorded = $null
    $probeDeadline = (Get-Date).AddSeconds(15)
    do {
        Start-Sleep -Milliseconds 150
        $probeRecorded = Get-ProcessIdentity -ProcessId $probeId
    } while (($null -eq $probeRecorded -or $null -eq $probeRecorded.startTimeTicks) -and
             (Get-Date) -lt $probeDeadline)

    $capturedWhileAlive = ($null -ne $probeRecorded -and $null -ne $probeRecorded.startTimeTicks)
    Write-Check 'a valid identity was captured for the probe while it was alive' $capturedWhileAlive `
        'no identity could be captured, so the exited-process case cannot be tested'

    if ($capturedWhileAlive) {
        # It must verify BEFORE exit, or "refused after exit" proves nothing
        # about the exit check -- it could simply be an invalid record.
        $verifiedAlive = Test-ProcessIdentity -Identity $probeRecorded -ProcessId $probeId -Process $probe
        Write-Check 'the probe identity verifies while the probe is alive' $verifiedAlive `
            'the captured identity did not verify against a live process'

        [void]$probe.WaitForExit(30000)
        Start-Sleep -Milliseconds 300
        Write-Check 'the probe process has exited' ([bool]$probe.HasExited) `
            'the probe did not exit within the bound'

        Write-Check 'a record for an exited process is refused' (
            -not (Test-ProcessIdentity -Identity $probeRecorded -ProcessId $probeId)
        ) 'an exited process verified'
        Write-Check 'a record for an exited process is refused with its Process object' (
            -not (Test-ProcessIdentity -Identity $probeRecorded -ProcessId $probeId -Process $probe)
        ) 'an exited process verified through its object'
    }
}
catch {
    Write-Check ('the procedure completed without an uncontrolled exception') $false $_.Exception.Message
}
finally {
    # ---------------------------------------------------------------------
    # Cleanup. Both harmless children are expected to exit on their own; the
    # probe's short sleep makes that the normal path. Anything still running is
    # terminated ONLY after re-verifying against the identity captured when it
    # was first measured, and only through the ORIGINAL Process object -- never
    # by re-acquiring a pid, and never by establishing a fresh baseline here.
    #
    # Re-capturing the identity immediately before signalling would verify the
    # process against itself: whatever now holds that pid would compare equal to
    # its own fresh measurement, so the check would pass for a recycled pid.
    # The captured value is the only thing that can detect that.
    # ---------------------------------------------------------------------
    $cleanupOk = $true
    try {
        if ($child.HasExited) {
            Write-Host ("  owned child pid " + $childProcessId + " exited on its own") -ForegroundColor DarkGray
        }
        else {
            Write-Host ("  owned child pid " + $childProcessId + " still running; revalidating before terminating") -ForegroundColor DarkGray
            # The ORIGINAL captured identity, not a fresh one.
            $stillOurs = $false
            try {
                if ($null -ne $recorded) {
                    $stillOurs = Test-ProcessIdentity -Identity $recorded -ProcessId $childProcessId -Process $child
                }
            }
            catch {
                $stillOurs = $false
            }

            if ($stillOurs) {
                $child.Kill()
                if (-not $child.WaitForExit(10000)) {
                    $cleanupOk = $false
                    $script:CleanupProblem = 'the owned child did not exit within 10 s of termination'
                }
            }
            else {
                # Not provably ours. Do not signal it; report that cleanup is
                # unverified rather than pretending it succeeded.
                $cleanupOk = $false
                $script:CleanupProblem = ('the owned child could not be revalidated, so it was ' +
                    'NOT terminated; pid ' + $childProcessId + ' may still be running')
            }
        }
    }
    catch {
        $cleanupOk = $false
        $script:CleanupProblem = 'cleanup raised: ' + $_.Exception.Message
    }
    finally {
        try { $child.Dispose() } catch { }

        # -----------------------------------------------------------------
        # The second harmless child, cleaned up whether or not its capture or
        # testing succeeded. It is started with a 30 s sleep so the exited-test
        # can wait it out naturally; if the run aborted before that wait, it is
        # still running here and must not be left behind.
        # -----------------------------------------------------------------
        if ($null -ne $probe) {
            try {
                if (-not $probe.HasExited) {
                    # Prefer a bounded natural exit: the probe is a
                    # Start-Sleep, so asking it to stop is enough.
                    Write-Host ('  probe pid ' + $probeId + ' still running; waiting for natural exit') -ForegroundColor DarkGray
                    if (-not $probe.WaitForExit(5000)) {
                        # Only now, and only against the ORIGINAL captured
                        # identity, through the ORIGINAL object.
                        $probeStillOurs = $false
                        try {
                            if ($null -ne $probeRecorded) {
                                $probeStillOurs = Test-ProcessIdentity -Identity $probeRecorded -ProcessId $probeId -Process $probe
                            }
                        }
                        catch {
                            $probeStillOurs = $false
                        }
                        if ($probeStillOurs) {
                            $probe.Kill()
                            if (-not $probe.WaitForExit(10000)) {
                                $cleanupOk = $false
                                $script:CleanupProblem = 'the probe did not exit within 10 s of termination'
                            }
                        }
                        else {
                            # Report the uncertainty explicitly rather than
                            # claiming a cleanup that was not performed.
                            $cleanupOk = $false
                            $script:CleanupProblem = ('the probe could not be revalidated against its ' +
                                'original identity, so it was NOT terminated; pid ' + $probeId +
                                ' may still be running')
                        }
                    }
                }
            }
            catch {
                $cleanupOk = $false
                if ($null -eq $script:CleanupProblem) {
                    $script:CleanupProblem = 'probe cleanup raised: ' + $_.Exception.Message
                }
            }
            try { $probe.Dispose() } catch { }
        }
    }

    if (-not $cleanupOk) {
        Write-Host ("  FAIL  cleanup: " + $script:CleanupProblem) -ForegroundColor Red
    }
}

Write-Host ''
Write-Host ("  checks " + $script:Checks + "   failures " + $script:Failures) -ForegroundColor Cyan
Write-Host ''
if ($null -ne $script:CleanupProblem) {
    Write-Host ("  CLEANUP FAILED: " + $script:CleanupProblem) -ForegroundColor Red
    Write-Host '  This procedure did not complete cleanly. Investigate before trusting it.' -ForegroundColor Red
    exit 3
}
if ($script:Failures -gt 0) {
    Write-Host '  CONTRACT NOT ESTABLISHED: do not launch AETHER on this machine yet.' -ForegroundColor Red
    exit 1
}
Write-Host '  CONTRACT ESTABLISHED: the production identity helpers accept this process and' -ForegroundColor Green
Write-Host '  refuse every corrupted field, including a one-tick difference.' -ForegroundColor Green
Write-Host '  This does not establish kernel-enforced process containment.' -ForegroundColor Yellow
exit 0
