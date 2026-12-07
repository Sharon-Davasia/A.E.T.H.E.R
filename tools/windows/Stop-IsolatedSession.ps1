<#
.SYNOPSIS
    Native-04 shutdown and legacy cleanup evidence.

.DESCRIPTION
    Closes the isolated session started by Start-IsolatedSession.ps1 and
    proves three separate things, in this order:

      1. NORMAL shutdown      - request a graceful application quit and wait
                                for the whole process tree to exit on its own.
                                A forced kill is a *failure*, not a success.
      2. LISTENER cleanup     - nothing remains listening on the fixed channel
                                port afterwards.
      3. DATA containment     - the real per-user application database was
                                not modified, and no process from the tree
                                survives.

    Native-04 requires -GracefulOnly and the reviewed evidence pins from the
    owner runbook. It only requests normal window closes. A normal result needs
    the authenticated shutdown acknowledgement, matching process exits and
    preservation evidence. The older session path is retained for its original
    schema and has a different verdict contract.

.PARAMETER CampaignRoot
    The campaign root whose session is being closed.

.PARAMETER GracefulTimeoutSeconds
    How long to wait for the application to exit on its own.

.NOTES
    Exit codes
      0   shutdown, listener cleanup and containment all verified
      30  normal graceful shutdown is not established; see the receipt
      31  a listener survived cleanup
      32  the real application database changed
      33  no session record (nothing to stop)
      34  cleanup uncertain: a live process could not be proven campaign-owned
      35  ownership unverified: the recorded process failed identity revalidation
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$CampaignRoot,
    [ValidateRange(1, 120)]
    [int]$GracefulTimeoutSeconds = 60,

    [switch]$GracefulOnly,
    [string]$ExpectedCandidateCommit,
    [string]$ExpectedPreparationRecordSha256,
    [string]$ExpectedLaunchContractSha256,
    [string]$ExpectedDesktopVerificationSha256,
    [string]$ExpectedInstallReceiptSha256,
    [string]$ExpectedGuiReceiptSha256,
    [string]$ExpectedGuiProcessSha256,
    [string]$ExpectedMetadataReceiptSha256,
    [string]$EnvironmentReviewPath,
    [string]$ExpectedEnvironmentReviewSha256,
    [string]$ExpectedDesktopProcessSha256,
    [string]$ExpectedInstallJournalSha256,
    [switch]$IncompleteAttempt
)

. "$PSScriptRoot\Wp03AcceptanceCommon.ps1"

function Get-ShutdownVerdict {
    param(
        [bool]$GracefulRequested,
        [bool]$GracefulSucceeded,
        [bool]$ForcedTermination,
        [bool]$ObservedAbsent = $false,
        [int]$OwnerCount,
        [bool]$ContainmentOk,
        [int]$UnverifiedCount,
        [int]$IdentityRefusalCount,
        [string]$Native04Termination
    )

    # Later evidence can make the verdict more restrictive. The legacy path
    # reports absence independently; Native-04 also needs proof of normal exit.
    $status = 'clean'
    $code = 0
    if ($Native04Termination -and ($Native04Termination -ne 'normal-exit' -or -not ($GracefulRequested -and $GracefulSucceeded))) {
        $status = $Native04Termination
        if ($status -eq 'normal-exit') { $status = 'graceful-incomplete' }
        $code = 30
    } elseif ($GracefulRequested -and -not $GracefulSucceeded -and -not $ForcedTermination) {
        $status = 'graceful-incomplete'
        $code = 30
    }
    if ($ForcedTermination) {
        $status = 'forced-termination'
        $code = 30
    }
    if ($OwnerCount -gt 0) {
        $status = 'listener-survived'
        $code = 31
    }
    if (-not $ContainmentOk) {
        $status = 'containment-breach'
        $code = 32
    }
    if ($UnverifiedCount -gt 0) {
        $status = 'cleanup-uncertain'
        $code = 34
    }
    if ($IdentityRefusalCount -gt 0 -and $status -eq 'clean') {
        $status = 'ownership-unverified'
        $code = 35
    }
    if (-not $ObservedAbsent -and $status -eq 'clean') {
        $status = 'absence-unobserved'
        $code = 36
    }
    return [pscustomobject]@{
        Status = $status; ExitCode = $code
        Graceful = ($GracefulRequested -and $GracefulSucceeded -and (-not $Native04Termination -or $code -eq 0))
    }
}

$layout = Get-CampaignLayout -CampaignRoot $CampaignRoot
$sessionPath = Join-Path $layout.Evidence 'session.json'

if ((Get-Wp03PathKind (Join-Path $layout.Evidence 'desktop-attempt.json')) -ne 'absent' -or
    $ExpectedDesktopVerificationSha256 -or $ExpectedLaunchContractSha256 -or $ExpectedCandidateCommit -or
    $ExpectedPreparationRecordSha256 -or $ExpectedInstallReceiptSha256 -or $ExpectedGuiReceiptSha256 -or
    $ExpectedMetadataReceiptSha256 -or $ExpectedGuiProcessSha256 -or $EnvironmentReviewPath -or $ExpectedEnvironmentReviewSha256 -or
    $ExpectedDesktopProcessSha256 -or $ExpectedInstallJournalSha256 -or $IncompleteAttempt) {
    if (-not $GracefulOnly) { throw 'Native-04 requires explicit -GracefulOnly; forced termination is disabled.' }
    . "$PSScriptRoot\Wp03Native04.ps1"
    . "$PSScriptRoot\Wp03Native04Shutdown.ps1"
    $native04Code = Invoke-Native04Stop -Layout $layout -Repo (Get-RepoRoot -ScriptRoot $PSScriptRoot) `
        -Candidate $ExpectedCandidateCommit -PreparationSha $ExpectedPreparationRecordSha256 -LaunchSha $ExpectedLaunchContractSha256 `
        -DesktopSha $ExpectedDesktopVerificationSha256 -InstallSha $ExpectedInstallReceiptSha256 -GuiSha $ExpectedGuiReceiptSha256 `
        -GuiProcessSha $ExpectedGuiProcessSha256 -MetadataSha $ExpectedMetadataReceiptSha256 `
        -TimeoutSeconds $GracefulTimeoutSeconds -IncompleteAttempt:$IncompleteAttempt -ReviewPath $EnvironmentReviewPath `
        -EnvironmentSha $ExpectedEnvironmentReviewSha256 -DesktopProcessSha $ExpectedDesktopProcessSha256 -InstallJournalSha $ExpectedInstallJournalSha256
    exit $native04Code
}

Write-Banner 'WP03 acceptance stage 12-13: shutdown and verified cleanup'

if (-not (Test-Path -LiteralPath $sessionPath -PathType Leaf)) {
    Stop-Campaign -Message "no session record at $sessionPath; nothing to stop" -Code 33
}
$session = Read-JsonFile $sessionPath
if ($session.PSObject.Properties['launchContractSha256']) { throw 'A Native-04 session cannot use legacy cleanup.' }

# Read every field this script depends on through an explicit presence check.
#
# Under StrictMode 2.0 a bare $session.electronPid on a record that lacks it
# raises PropertyNotFoundException -- an UNCONTROLLED exception, not a refusal.
# The distinction matters: an uncontrolled throw exits with a stack trace and no
# evidence record, while a refusal says which field was missing and still
# produces a verdict. Malformed input is expected input for a shutdown tool that
# may be pointed at a half-written record.
function Get-SessionField {
    param($Session, [string]$Name)
    $property = $Session.PSObject.Properties[$Name]
    if ($null -eq $property) { return $null }
    return $property.Value
}

$sessionElectronPid = Get-SessionField -Session $session -Name 'electronPid'
$sessionStartedAt = Get-SessionField -Session $session -Name 'startedAt'
$sessionIdentity = Get-SessionField -Session $session -Name 'electronIdentity'
$sessionProcessTree = Get-SessionField -Session $session -Name 'processTree'
$sessionProcessIdentities = Get-SessionField -Session $session -Name 'processIdentities'
$sessionSchemaValue = Get-SessionField -Session $session -Name 'schema'

Write-Observed ("electron pid  " + $(if ($null -eq $sessionElectronPid) { '<missing>' } else { $sessionElectronPid }))
Write-Observed ("started at    " + $(if ($null -eq $sessionStartedAt) { '<missing>' } else { $sessionStartedAt }))

# A record without a pid cannot be acted on, and the refusal is stated rather
# than thrown. It is also a schema-level failure, so the gate below refuses all
# signalling for the same reason.
$sessionRecordUsable = ($null -ne $sessionElectronPid)

# --------------------------------------------------------------------------
# What this script does NOT prove
# --------------------------------------------------------------------------
# Identity verification here is a check-then-act sequence over Windows'
# process APIs, not a kernel-enforced binding:
#
#   1. There is no native handle held from launch. .NET's Process object opens
#      by pid at each use, so between a successful identity check and the
#      CloseMainWindow()/Kill() call the number can, in principle, be reused.
#      Holding one Process object across both narrows the window to the object
#      we already opened; it does not remove it, because the object exposes no
#      way to prove the kernel pid has not been recycled underneath it.
#   2. Creation time is a strong correlator (Windows does not reuse a pid while
#      any handle to the old process is open, and this script holds handles), but
#      it is not an ownership proof.
#   3. A process that forks between enumeration and verification can leave a
#      child that never appears in any snapshot.
#
# A genuine fix is a Job Object with KILL_ON_JOB_CLOSE: the kernel then enforces
# membership and termination, and no pid can be substituted. That is not
# implemented here and must not be claimed. The practical consequence is that
# this script may refuse to terminate a process it cannot prove is ours (safe,
# reported as ownership-unverified) and, in a narrow race, could signal a
# recycled pid. The first failure mode is the one that occurs.
# --------------------------------------------------------------------------
# A pid is not an identity. The session records the identity captured at
# launch; everything below must re-verify against it before touching a process.
$rootProcess = $null
$identityKnown = $null -ne $sessionIdentity

# Initialised BEFORE any branch can append to it.
#
# This list used to be created further down the file, after the schema gate had
# already called .Add on it. Under StrictMode 2.0 that is not an empty-list
# append, it is a missing-method failure: every malformed record -- exactly the
# input the refusal path exists for -- aborted with an exception instead of
# producing a refusal and a verdict. The guard test below reads this file and
# fails if the initialization ever moves back below a use.
$identityRefusals = New-Object System.Collections.Generic.List[string]

# Record schema is checked BEFORE any identity decision, because the identity
# contract changed with it. A wp03-session/2 record stores only CIM CreationDate,
# which is not comparable to Process.StartTime; treating it as usable identity
# evidence is what let four processes be refused in the native run, and treating
# it as *authority* would be worse. An unrecognised schema is not evidence of
# ownership: no signal is sent, and the reason is stated rather than inferred.
$sessionSchema = [string]$sessionSchemaValue
$schemaSupported = ($sessionSchema -eq 'wp03-session/3' -and $sessionRecordUsable)
if (-not $sessionRecordUsable) {
    Write-Observed 'the session record has no electronPid; it cannot identify a process, so nothing will be signalled'
    $identityRefusals.Add('the session record has no electronPid')
}
if (-not $schemaSupported) {
    Write-Observed ("session record schema is '$sessionSchema'; only wp03-session/3 " +
        'identity evidence is usable, so no process will be signalled')
    $identityKnown = $false
    $identityRefusals.Add(("session record schema '$sessionSchema' is not wp03-session/3"))
}

# Every signalling decision below consults this, not $identityKnown alone.
# $identityKnown is cleared for an unsupported schema, but that is an indirect
# guarantee: a later branch that tests only $identityKnown, or that reaches a
# Kill through a path added after this block, would silently regain authority
# from an old record. This one predicate is the authority gate, and it is
# checked at each site that can send a signal rather than once at the top.
function Test-MaySignalProcesses {
    # A record we cannot read is not a record we may act on.
    if (-not $schemaSupported) { return $false }
    return $true
}

# Four separate facts, previously collapsed into one boolean.
#
#   gracefulRequested  -- a graceful close was actually asked for
#   gracefulSucceeded  -- the application exited through its own shutdown path
#   forcedTermination  -- the tree had to be killed
#   observedAbsent     -- nothing from the campaign tree was alive afterwards
#
# The old `graceful` field was `-not $gracefulFailed`, which was wrong in the
# failure direction that actually occurred: when identity was refused, no close
# was ever requested, the deadline was never waited on, the failure flag stayed
# false, and the record therefore claimed a graceful shutdown that never
# happened. An absence of failure is not a success here.
$gracefulRequested = $false
$gracefulSucceeded = $false
$forcedTermination = $false
$observedAbsent = $false
# The close chain: attempted is "we called it", accepted is "WM_CLOSE was
# delivered", exitObserved is "the process was gone afterwards". Only the first
# two plus an exit establish a graceful shutdown.
$closeAttempted = $false
$closeAccepted = $false
$exitObserved = $false

if ($identityKnown -and (Test-ProcessIdentity -Identity $sessionIdentity -ProcessId ([int]$sessionElectronPid))) {
    $rootProcess = Get-Process -Id ([int]$sessionElectronPid) -ErrorAction SilentlyContinue
}
elseif ($identityKnown) {
    # The recorded pid is no longer the process we started (or is gone). We
    # refuse rather than act: terminating on a recycled pid would kill an
    # unrelated application.
    Write-Observed 'the recorded root pid no longer matches the recorded identity; refusing to signal it'
    $identityRefusals.Add("root pid $sessionElectronPid failed identity revalidation")
}
else {
    # Older session records predate identity capture. Refuse to terminate
    # anything: we can still report, but "we cannot prove this is ours" must
    # never become "kill it anyway".
    Write-Observed 'session record has no process identity; no termination will be attempted'
    $identityRefusals.Add('session record predates process-identity capture')
    $rootProcess = Get-Process -Id ([int]$sessionElectronPid) -ErrorAction SilentlyContinue
}

# --------------------------------------------------------------------------
# 0. Baseline for containment: the identity record written at LAUNCH
# --------------------------------------------------------------------------
# Defect closed here: this used to hash the real database at shutdown time, so
# the "before" value was taken *after* the campaign. It is now read from the
# launch contract, and a missing baseline is a FAIL rather than a pass.
$realDb = $null
$realDbBefore = $null
$launchContract = $null
$contractPath = Join-Path $layout.Evidence 'launch-contract.json'
if (Test-Path -LiteralPath $contractPath -PathType Leaf) {
    $launchContract = Read-JsonFile $contractPath
    if ($null -ne $launchContract.PSObject.Properties['storageBaseline']) {
        # The fingerprint's own schema: path plus a five-member files[] array.
        # This block used to read applicationDatabase and databaseSha256, which
        # Get-StorageFingerprint has never returned, so $realDb was $null and the
        # containment comparison below reported "UNVERIFIED" without ever looking
        # at a file.
        $shapeError = Test-StorageFingerprintShape -Fingerprint $launchContract.storageBaseline
        if ($shapeError) {
            Write-Fail "the launch contract's storage baseline is invalid: $shapeError"
        }
        else {
            $realDb = [string]$launchContract.storageBaseline.path
            $databaseMember = @($launchContract.storageBaseline.files |
                Where-Object { [string]$_.path -eq $realDb }) | Select-Object -First 1
            if ($null -ne $databaseMember -and [bool]$databaseMember.present) {
                $realDbBefore = [string]$databaseMember.sha256
            }
        }
    }
}
if ([string]::IsNullOrWhiteSpace($realDb)) {
    Write-Fail 'launch contract recorded no storage baseline; containment cannot be evaluated'
}

# --------------------------------------------------------------------------
# 1. Normal shutdown
# --------------------------------------------------------------------------
Write-Banner '1. Normal shutdown'

if ($null -eq $rootProcess) {
    Write-Skip 'the recorded Electron process is already gone'
}
else {
    # Re-verify immediately before signalling: the gap between the check above
    # and this call is exactly the window a recycled pid would exploit.
    #
    # This used to read `$identityKnown -or (...)`, which let a legacy record
    # with no identity reach CloseMainWindow(). `$rootProcess` is only non-null
    # in that case because the else-branch above populated it for reporting, so
    # the bypass contradicted the branch that had just decided not to act.
    # Closing a window is a signal: it terminates a running application. No
    # identity means no proof, and no proof means no signal.
    # Authority is re-asserted here, not inherited from the block above: this is
    # the line that posts WM_CLOSE, which terminates a running application.
    $verified = (Test-MaySignalProcesses) -and $identityKnown -and (
        Test-ProcessIdentity -Identity $sessionIdentity -ProcessId ([int]$sessionElectronPid) -Process $rootProcess
    )
    if (-not $verified) {
        Write-Observed 'identity changed between inspection and shutdown; refusing to signal'
        $identityRefusals.Add('root identity changed immediately before shutdown')
    }
    else {
        # Separate facts, because collapsing them produced a false success.
        #
        #   CloseAttempted  -- the call was made
        #   CloseAccepted   -- CloseMainWindow() returned true (WM_CLOSE posted)
        #   ExitObserved    -- the process was gone after the wait
        #
        # `gracefulRequested` used to be set BEFORE the call, so a request that
        # was never accepted still counted as requested; and `gracefulSucceeded`
        # was set from the wait alone, so a process that vanished for an
        # unrelated reason -- a crash, or the operator closing the window --
        # was recorded as an established graceful shutdown even when
        # CloseMainWindow() had returned false. Both are fixed below.
        #
        # CloseMainWindow posts WM_CLOSE: the application's own window-all-closed
        # -> app.quit() path runs, exercising before-quit and backend.stop().
        Write-Step 'requesting graceful window close (WM_CLOSE)'
        $closeAttempted = $true
        $closeAccepted = $false
        try {
            $closeAccepted = [bool]$rootProcess.CloseMainWindow()
        }
        catch {
            Write-Observed ("CloseMainWindow raised: " + $_.Exception.Message)
            $closeAccepted = $false
        }
        # Requested means ACCEPTED. An attempt that was refused by the API is
        # not a request the application received.
        $gracefulRequested = $closeAccepted
        if (-not $closeAccepted) {
            Write-Observed 'CloseMainWindow returned false; no WM_CLOSE was delivered'
            Write-Evidence -CampaignRoot $layout.Root -Stage 'shutdown' -Status 'close-not-accepted' -Data @{
                pid = $sessionElectronPid
            }
        }

        $exited = Wait-Until -TimeoutSeconds $GracefulTimeoutSeconds -Condition {
            (Get-Process -Id ([int]$sessionElectronPid) -ErrorAction SilentlyContinue) -eq $null
        }
        $exitObserved = [bool]$exited

        # Established requires the whole chain: an accepted request AND an
        # observed exit. Exit without an accepted request is the operator (or a
        # crash), not this script's graceful shutdown.
        if ($closeAccepted -and $exitObserved) {
            $gracefulSucceeded = $true
            Write-Pass 'Electron exited through its own shutdown path after a delivered WM_CLOSE'
            Write-Evidence -CampaignRoot $layout.Root -Stage 'shutdown' -Status 'graceful' -Data @{
                pid           = $sessionElectronPid
                closeAccepted = $true
                exitObserved  = $true
            }
        }
        elseif ($exitObserved) {
            # Gone, but not because we asked. Report the observation; do not
            # claim the shutdown.
            Write-Observed 'the Electron process exited without an accepted close request'
            Write-Evidence -CampaignRoot $layout.Root -Stage 'shutdown' -Status 'exit-without-request' -Data @{
                pid           = $sessionElectronPid
                closeAccepted = $false
                exitObserved  = $true
            }
        }
        else {
            Write-Fail 'graceful shutdown did not complete within the deadline'
            Write-Evidence -CampaignRoot $layout.Root -Stage 'shutdown' -Status 'timeout' -Data @{
                pid           = $sessionElectronPid
                closeAccepted = $closeAccepted
                timeoutSec    = $GracefulTimeoutSeconds
            }
            # No extra flag: $gracefulRequested is true and $gracefulSucceeded is
            # false, which is precisely the "requested, not established" state
            # the verdict reads. $gracefulFailed existed only to be negated into
            # a `graceful` field and is gone.
        }
    }
}

# --------------------------------------------------------------------------
# 2. Surviving processes
# --------------------------------------------------------------------------
Write-Banner '2. Surviving processes'

# Re-enumerate the tree NOW rather than trusting the launch-time list: the
# backend child and any renderer helpers may have been created after the
# snapshot, and a descendant that outlived its parent is precisely the thing a
# launch-time snapshot cannot see. Descendants of an exited parent are not
# discoverable by ParentProcessId, so recorded identities are also re-checked.
$reachable = New-Object System.Collections.Generic.List[int]
if ($null -ne $rootProcess) {
    $reachable.Add([int]$rootProcess.Id)
    foreach ($childId in @(Get-ProcessTree -RootId ([int]$rootProcess.Id))) {
        $reachable.Add([int]$childId)
    }
}
$recorded = @($sessionProcessTree | ForEach-Object { [int]$_ })
$recordedIdentities = @()
if ($null -ne $sessionProcessIdentities) {
    $recordedIdentities = @($sessionProcessIdentities)
}

$survivors = New-Object System.Collections.Generic.List[int]
$unverified = New-Object System.Collections.Generic.List[int]
$candidates = New-Object System.Collections.Generic.List[int]
foreach ($processId in ($reachable + $recorded)) {
    if (-not $candidates.Contains($processId)) { $candidates.Add($processId) }
}

foreach ($processId in $candidates) {
    if ($null -eq (Get-Process -Id $processId -ErrorAction SilentlyContinue)) { continue }

    $identity = $recordedIdentities | Where-Object { $_.processId -eq $processId } | Select-Object -First 1
    if ($null -ne $identity) {
        if (Test-ProcessIdentity -Identity $identity -ProcessId $processId) {
            $survivors.Add($processId)
        }
        else {
            # The id is live but it is NOT the process we recorded. Refuse.
            $unverified.Add($processId)
        }
    }
    else {
        # A descendant discovered now with no captured identity: it is inside
        # our tree, but we cannot prove the tuple. Refuse to kill it and record
        # the uncertainty; do not guess.
        $unverified.Add($processId)
    }
}

if ($survivors.Count -eq 0 -and $unverified.Count -eq 0) {
    Write-Pass 'no process from the campaign tree survives'
}
if ($survivors.Count -gt 0) {
    Write-Fail "processes survived shutdown: $((@($survivors) -join ', '))"
    foreach ($processId in $survivors) {
        Write-Observed (("pid {0}  {1}" -f $processId, (Get-Process -Id $processId).ProcessName))
    }
    # Survivors do not themselves mean force was used; $forcedTermination is set
    # where a Kill is actually issued. Recording intent here as failure would
    # re-introduce the "claimed force that never happened" defect.

    # Bounded, explicit cleanup: terminate only processes whose identity was
    # verified immediately before the request. Never by image name, which would
    # kill unrelated Electron or VS Code instances.
    if ($GracefulOnly) {
        Write-Fail "graceful-only mode: $($survivors.Count) process(es) survived graceful timeout; external forced termination is disabled"
    } else {
        Write-Step 'terminating the verified campaign tree'
        $terminated = New-Object System.Collections.Generic.List[int]
        foreach ($processId in $survivors) {
            $identity = $recordedIdentities | Where-Object { $_.processId -eq $processId } | Select-Object -First 1
            if ($null -eq $identity) { continue }
            # Resolve the object ONCE, verify that object, and signal that object.
            # Checking a pid and then signalling by pid leaves a window in which the
            # number can be reused; holding the object narrows it but does not close
            # it (see the limitations note at the end of this script).
            $target = Get-Process -Id $processId -ErrorAction SilentlyContinue
            if ($null -eq $target) { continue }
            # The authority gate is checked here too. A survivor list could, in
            # principle, be populated on a path that did not consult the schema; the
            # Kill below must not depend on that having been done correctly above.
            if (-not (Test-MaySignalProcesses)) {
                Write-Observed "pid $processId was not signalled: the session record is not usable authority"
                continue
            }
            if (-not (Test-ProcessIdentity -Identity $identity -ProcessId $processId -Process $target)) {
                Write-Observed "pid $processId changed identity before termination; refused"
                $unverified.Add($processId)
                continue
            }
            $target.Kill()
            $terminated.Add($processId)
            $forcedTermination = $true
        }
        $gone = Wait-Until -TimeoutSeconds 30 -Condition {
            $remaining = 0
            foreach ($processId in $terminated) {
                if ($null -ne (Get-Process -Id $processId -ErrorAction SilentlyContinue)) { $remaining++ }
            }
            return ($remaining -eq 0)
        }
        if ($gone -and $terminated.Count -gt 0) { Write-Observed 'verified forced termination completed' }
        elseif (-not $gone) { Write-Fail 'some verified processes could not be terminated' }
    }
}
if ($unverified.Count -gt 0) {
    Write-Fail "processes could not be proven campaign-owned; left untouched: $((@($unverified) -join ', '))"
}

# Observed absence is its own fact, measured after every attempt above and
# independent of them: it says what was true at this moment, not what was asked
# for. In the native run the process tree was in fact gone -- the operator had
# closed the window -- while identity checks had refused every process. Both are
# true and the record must be able to say both.
# An empty candidate set would leave $true vacuously true, which is the same
# "absence of evidence treated as evidence of absence" error in another form, so
# it is handled explicitly: with no candidate there is nothing to be absent, and
# the verdict says so rather than claiming a clean observation.
$observedAbsent = $false
if ($candidates.Count -eq 0) {
    Write-Observed 'no campaign process was recorded or reachable, so absence was not observed'
}
else {
    $observedAbsent = $true
    foreach ($candidateId in $candidates) {
        if ($null -ne (Get-Process -Id $candidateId -ErrorAction SilentlyContinue)) {
            $observedAbsent = $false
            break
        }
    }
    if ($observedAbsent) { Write-Observed 'no recorded campaign process is alive at shutdown' }
}

# --------------------------------------------------------------------------
# 3. Listener cleanup
# --------------------------------------------------------------------------
Write-Banner '3. Listener cleanup'

$portFree = Wait-Until -TimeoutSeconds 30 -Condition {
    (@(Get-ListeningPortOwners -Port $script:ChannelPort).Count -eq 0)
}
$owners = @(Get-ListeningPortOwners -Port $script:ChannelPort)
if ($owners.Count -eq 0) {
    Write-Pass "port $($script:ChannelPort) has no listener"
}
else {
    Write-Fail "port $($script:ChannelPort) is still owned by process(es): $($owners -join ', ')"
}

# Also report the pre-launch comparison recorded at start.
$contractPath = Join-Path $layout.Evidence 'launch-contract.json'
if (Test-Path -LiteralPath $contractPath) {
    $contract = Read-JsonFile $contractPath
    $before = @($contract.portBeforeLaunch)
    Write-Observed "port owners before launch  $(if ($before.Count -eq 0) { 'none' } else { $before -join ', ' })"
    Write-Observed "port owners after shutdown $(if ($owners.Count -eq 0) { 'none' } else { $owners -join ', ' })"
}

# --------------------------------------------------------------------------
# 4. Data containment
# --------------------------------------------------------------------------
Write-Banner '4. Data containment'

$containmentOk = $true
# The post-shutdown digest of the database member, derived from the fingerprint
# actually taken below. This was previously referenced in the final evidence
# record but never assigned, which threw VariableIsUndefined when strict mode
# reached the verdict -- so the run that most needed a verdict could not produce
# one. Each branch assigns it explicitly; "not measured" is $null, and the
# evidence record distinguishes that from "measured and absent".
$realDbAfter = $null
$realDbAfterState = 'not-evaluated'
if ([string]::IsNullOrWhiteSpace($realDb)) {
    # No baseline means no path to fingerprint. Absent, not empty.
    $realDbAfterState = 'no-baseline'
    Write-Fail 'no launch-time storage baseline; containment is UNVERIFIED'
    $containmentOk = $false
}
else {
    # Compare against the baseline captured BEFORE launch, all five members:
    # the database and its -journal, -wal, -shm and -wal-journal sidecars, with
    # presence, exact path, byte count and digest. A shutdown-time baseline would
    # compare the campaign against itself and always pass.
    $after = $null
    try {
        $after = Get-StorageFingerprint -Path $realDb
        $realDbAfterState = 'fingerprinted'
    }
    catch {
        # A fingerprint that cannot be taken is not a containment pass, and the
        # verdict below must still be reachable.
        $realDbAfter = $null
        $realDbAfterState = 'fingerprint-failed'
        Write-Fail "the post-shutdown storage fingerprint could not be taken: $($_.Exception.Message)"
        $containmentOk = $false
    }

    if ($null -ne $after) {
        $storageComparison = Compare-StorageFingerprint -Expected $launchContract.storageBaseline -Actual $after
        if ($storageComparison.Ok) {
            Write-Pass ("the application storage baseline is unchanged " +
                "($(@($launchContract.storageBaseline.files).Count) members)")
        }
        else {
            Write-Fail 'the application storage baseline changed during the campaign'
            foreach ($line in @(Format-StorageDifferences -Comparison $storageComparison)) { Write-Observed $line }
            $containmentOk = $false
        }

        # Derive the after-digest from the fingerprint just taken, and say which
        # state applies. An absent database, an unmeasured one and a measured
        # digest are three different facts; collapsing them into an empty string
        # would make "the database vanished" look like "we did not look".
        $afterMember = @($after.files | Where-Object { [string]$_.path -eq $realDb }) | Select-Object -First 1
        if ($null -eq $afterMember) {
            $realDbAfter = $null
            $realDbAfterState = 'member-absent-from-fingerprint'
        }
        elseif (-not [bool]$afterMember.present) {
            $realDbAfter = $null
            $realDbAfterState = 'database-absent'
        }
        elseif ([string]::IsNullOrWhiteSpace([string]$afterMember.sha256)) {
            $realDbAfter = $null
            $realDbAfterState = 'digest-unavailable'
        }
        else {
            $realDbAfter = [string]$afterMember.sha256
            $realDbAfterState = 'measured'
        }
    }

    Write-Observed "baseline path  $realDb"
    Write-Observed ("after sha256   " +
        $(if ($null -ne $realDbAfter) { $realDbAfter } else { "<$realDbAfterState>" }))
}

# The isolated database must live inside the campaign, decided by canonical
# containment. A case-insensitive string prefix accepted "C:\campaign\x"
# inside "C:\campaign2", and it accepted reparse-point escapes entirely.
$isolatedDb = $null
if ($null -ne $session.PSObject.Properties['fixtureDb']) { $isolatedDb = [string]$session.fixtureDb }
if (-not [string]::IsNullOrWhiteSpace($isolatedDb) -and (Test-Path -LiteralPath $isolatedDb)) {
    $inside = Test-CanonicalContainment -Parent $layout.Root -Child $isolatedDb
    Write-Observed "isolated db  $isolatedDb"
    if ($inside) { Write-Pass 'the backend database is canonically inside the campaign root' }
    else {
        Write-Fail 'the backend database is NOT canonically inside the campaign root'
        $containmentOk = $false
    }
}

# The synthetic workspace baseline was captured before launch and persisted in
# the launch contract, so this is the third and final comparison against the
# ORIGINAL hashes. Nothing is re-baselined along the way: a drift introduced
# after checkpoint 1 would otherwise be invisible here, and shutdown would
# "verify" a workspace it had already accepted as changed.
$workspaceBaseline = $null
if (Test-Path -LiteralPath $contractPath) {
    $workspaceContract = Read-JsonFile $contractPath
    if ($null -ne $workspaceContract.PSObject.Properties['workspaceHashes']) {
        $workspaceBaseline = $workspaceContract.workspaceHashes
    }
}
if ($null -eq $workspaceBaseline) {
    Write-Fail 'no launch-time workspace baseline; workspace integrity is UNVERIFIED'
    $containmentOk = $false
}
else {
    $workspacePath = Join-Path $layout.Project $script:CampaignWorkspaceName
    $workspaceComparison = Compare-WorkspaceInventory -WorkspacePath $workspacePath -Baseline $workspaceBaseline
    if ($workspaceComparison.Error) {
        Write-Fail "the launch contract's workspace baseline is unusable: $($workspaceComparison.Error)"
        $containmentOk = $false
    }
    elseif ($workspaceComparison.Ok) {
        Write-Pass ("the synthetic workspace inventory is unchanged " +
            "($(@($workspaceBaseline.PSObject.Properties).Count) files, none added)")
    }
    else {
        Write-Fail 'the synthetic workspace changed during the campaign'
        foreach ($item in @($workspaceComparison.Added)) { Write-Observed "added:   $item" }
        foreach ($item in @($workspaceComparison.Removed)) { Write-Observed "removed: $item" }
        foreach ($item in @($workspaceComparison.Changed)) { Write-Observed "changed: $item" }
        $containmentOk = $false
    }
}

# --------------------------------------------------------------------------
# 5. Verdict
# --------------------------------------------------------------------------
Write-Banner '5. Verdict'

# A shutdown can be clean only if it actually shut something down. The distinct
# facts collected above now produce distinct verdicts, because one label was
# being made to cover two different situations:
#
#   * nothing requested, nothing alive       -> clean ("already absent")
#   * requested and established              -> clean
#   * requested, not established, no kill    -> graceful-incomplete   (30)
#   * forced termination actually attempted  -> forced-termination    (30)
#
# `forced-termination` used to be emitted for "graceful was requested and did
# not succeed", which is a claim that force was used. When the request was
# accepted, the deadline expired, and no Kill was ever issued, force was NOT
# used and saying so is simply false. The exit code is unchanged at 30 for both
# because both are a failed clean shutdown; the STATUS is what must be honest.
#
# Identity refusal never lands in "clean": it is ownership-unverified, and
# $graceful stays false because no close was ever accepted.
$verdict = Get-ShutdownVerdict -GracefulRequested $gracefulRequested `
    -GracefulSucceeded $gracefulSucceeded `
    -ForcedTermination $forcedTermination `
    -ObservedAbsent $observedAbsent `
    -OwnerCount $owners.Count `
    -ContainmentOk $containmentOk `
    -UnverifiedCount $unverified.Count `
    -IdentityRefusalCount $identityRefusals.Count
$status = [string]$verdict.Status
$exitCode = [int]$verdict.ExitCode

# `graceful` comes from the same function that produced the verdict, so the
# record and the status cannot disagree. Previously it was
# `-not $gracefulFailed`, which reported true whenever nothing had failed.
$gracefulVerdict = [bool]$verdict.Graceful

Write-Evidence -CampaignRoot $layout.Root -Stage 'stop' -Status $status -Data @{
    survivors          = @($survivors)
    unverified         = @($unverified)
    identityRefusals   = @($identityRefusals)
    portOwnersAfter    = @($owners)
    realDbBefore       = [string]$realDbBefore
    realDbAfter        = [string]$realDbAfter
    realDbAfterState   = [string]$realDbAfterState
    # The four facts, kept apart so a reader cannot mistake one for another.
    gracefulRequested  = [bool]$gracefulRequested
    gracefulSucceeded  = [bool]$gracefulSucceeded
    # The close chain, kept explicit so a reader can tell an unaccepted request
    # from an accepted one that did not complete.
    closeAttempted     = [bool]$closeAttempted
    closeAccepted      = [bool]$closeAccepted
    exitObserved       = [bool]$exitObserved
    forcedTermination  = [bool]$forcedTermination
    observedAbsent     = [bool]$observedAbsent
    graceful           = [bool]$gracefulVerdict
    sessionSchema      = [string]$sessionSchema
    schemaSupported    = [bool]$schemaSupported
}

if ($exitCode -eq 0) {
    # Say what was actually established. "Nothing was left running" is not the
    # same claim as "this script shut it down gracefully", and the native run is
    # exactly the case where the difference matters.
    if ($gracefulVerdict) {
        Write-Pass 'graceful shutdown, listener cleanup and data containment verified'
    }
    elseif ($observedAbsent) {
        Write-Pass ('no campaign process was alive at shutdown; nothing needed ' +
            'terminating, listener cleanup and data containment verified')
    }
    else {
        Write-Pass 'listener cleanup and data containment verified'
    }
}
else {
    Write-Fail "cleanup verdict: $status"
}
Write-Host ''
exit $exitCode
