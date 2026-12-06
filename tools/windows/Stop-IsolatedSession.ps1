<#
.SYNOPSIS
    WP03 stage 12-13: normal shutdown and verified process/listener cleanup.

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

    Only if graceful shutdown does not complete within the deadline does the
    script fall back to terminating the tree - and it records that as a
    FAILED cleanup, because a hung application is itself the finding.

.PARAMETER CampaignRoot
    The campaign root whose session is being closed.

.PARAMETER GracefulTimeoutSeconds
    How long to wait for the application to exit on its own.

.EXAMPLE
    .\Stop-IsolatedSession.ps1 -CampaignRoot D:\...\AETHER-Phase2-Fixture-cp13-...

.NOTES
    Exit codes
      0   shutdown, listener cleanup and containment all verified
      30  graceful shutdown did not complete; the tree was terminated
      31  a listener survived cleanup
      32  the real application database changed
      33  no session record (nothing to stop)
      34  cleanup uncertain: a live process could not be proven campaign-owned
      35  ownership unverified: the recorded process failed identity revalidation
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$CampaignRoot,
    [int]$GracefulTimeoutSeconds = 60
)

. "$PSScriptRoot\Wp03AcceptanceCommon.ps1"

$layout = Get-CampaignLayout -CampaignRoot $CampaignRoot
$sessionPath = Join-Path $layout.Evidence 'session.json'

Write-Banner 'WP03 acceptance stage 12-13: shutdown and verified cleanup'

if (-not (Test-Path -LiteralPath $sessionPath -PathType Leaf)) {
    Stop-Campaign -Message "no session record at $sessionPath; nothing to stop" -Code 33
}
$session = Read-JsonFile $sessionPath
Write-Observed "electron pid  $($session.electronPid)"
Write-Observed "started at    $($session.startedAt)"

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
$identityKnown = $null -ne $session.PSObject.Properties['electronIdentity'] -and
    $null -ne $session.electronIdentity
# Initialised up front: the containment verdict below is computed from it and
# a strict-mode read of an unset variable would abort the script.
$gracefulFailed = $false
$identityRefusals = New-Object System.Collections.Generic.List[string]

if ($identityKnown -and (Test-ProcessIdentity -Identity $session.electronIdentity -ProcessId ([int]$session.electronPid))) {
    $rootProcess = Get-Process -Id $session.electronPid -ErrorAction SilentlyContinue
}
elseif ($identityKnown) {
    # The recorded pid is no longer the process we started (or is gone). We
    # refuse rather than act: terminating on a recycled pid would kill an
    # unrelated application.
    Write-Observed 'the recorded root pid no longer matches the recorded identity; refusing to signal it'
    $identityRefusals.Add("root pid $($session.electronPid) failed identity revalidation")
}
else {
    # Older session records predate identity capture. Refuse to terminate
    # anything: we can still report, but "we cannot prove this is ours" must
    # never become "kill it anyway".
    Write-Observed 'session record has no process identity; no termination will be attempted'
    $identityRefusals.Add('session record predates process-identity capture')
    $rootProcess = Get-Process -Id $session.electronPid -ErrorAction SilentlyContinue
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
    $verified = $identityKnown -and (
        Test-ProcessIdentity -Identity $session.electronIdentity -ProcessId ([int]$session.electronPid) -Process $rootProcess
    )
    if (-not $verified) {
        Write-Observed 'identity changed between inspection and shutdown; refusing to signal'
        $identityRefusals.Add('root identity changed immediately before shutdown')
    }
    else {
        # CloseMainWindow posts WM_CLOSE: the application's own window-all-closed
        # -> app.quit() path runs, exercising before-quit and backend.stop().
        Write-Step 'requesting graceful window close (WM_CLOSE)'
        $closed = $rootProcess.CloseMainWindow()
        if (-not $closed) {
            Write-Observed 'CloseMainWindow returned false (window may be hidden); falling back to process-level quit'
        }

        $exited = Wait-Until -TimeoutSeconds $GracefulTimeoutSeconds -Condition {
            (Get-Process -Id $session.electronPid -ErrorAction SilentlyContinue) -eq $null
        }
        if ($exited) {
            Write-Pass 'Electron exited through its own shutdown path'
            Write-Evidence -CampaignRoot $layout.Root -Stage 'shutdown' -Status 'graceful' -Data @{
                pid = $session.electronPid
            }
        }
        else {
            Write-Fail 'graceful shutdown did not complete within the deadline'
            Write-Evidence -CampaignRoot $layout.Root -Stage 'shutdown' -Status 'timeout' -Data @{
                pid        = $session.electronPid
                timeoutSec = $GracefulTimeoutSeconds
            }
            $gracefulFailed = $true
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
$recorded = @($session.processTree | ForEach-Object { [int]$_ })
$recordedIdentities = @()
if ($null -ne $session.PSObject.Properties['processIdentities']) {
    $recordedIdentities = @($session.processIdentities)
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
    $gracefulFailed = $true

    # Bounded, explicit cleanup: terminate only processes whose identity was
    # verified immediately before the request. Never by image name, which would
    # kill unrelated Electron or VS Code instances.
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
        if (-not (Test-ProcessIdentity -Identity $identity -ProcessId $processId -Process $target)) {
            Write-Observed "pid $processId changed identity before termination; refused"
            $unverified.Add($processId)
            continue
        }
        $target.Kill()
        $terminated.Add($processId)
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
if ($unverified.Count -gt 0) {
    Write-Fail "processes could not be proven campaign-owned; left untouched: $((@($unverified) -join ', '))"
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
if ([string]::IsNullOrWhiteSpace($realDb)) {
    Write-Fail 'no launch-time storage baseline; containment is UNVERIFIED'
    $containmentOk = $false
}
else {
    # Compare against the baseline captured BEFORE launch, all five members:
    # the database and its -journal, -wal, -shm and -wal-journal sidecars, with
    # presence, exact path, byte count and digest. A shutdown-time baseline would
    # compare the campaign against itself and always pass.
    $after = Get-StorageFingerprint -Path $realDb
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
    Write-Observed "baseline path  $realDb"
    Write-Observed "after sha256   $((@($after.files | Where-Object { $_.path -eq $realDb }))[0].sha256)"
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

$status = 'clean'
$exitCode = 0
if ($gracefulFailed) {
    $status = 'forced-termination'
    $exitCode = 30
}
if ($owners.Count -gt 0) {
    $status = 'listener-survived'
    $exitCode = 31
}
if (-not $containmentOk) {
    $status = 'containment-breach'
    $exitCode = 32
}
if ($unverified.Count -gt 0) {
    $status = 'cleanup-uncertain'
    $exitCode = 34
}
if ($identityRefusals.Count -gt 0 -and $status -eq 'clean') {
    # Nothing needed terminating, but identity could not be asserted.
    $status = 'ownership-unverified'
    $exitCode = 35
}

Write-Evidence -CampaignRoot $layout.Root -Stage 'stop' -Status $status -Data @{
    survivors       = @($survivors)
    unverified      = @($unverified)
    identityRefusals = @($identityRefusals)
    portOwnersAfter = @($owners)
    realDbBefore    = [string]$realDbBefore
    realDbAfter     = [string]$realDbAfter
    graceful        = (-not $gracefulFailed)
}

if ($exitCode -eq 0) {
    Write-Pass 'normal shutdown, listener cleanup and data containment verified'
}
else {
    Write-Fail "cleanup verdict: $status"
}
Write-Host ''
exit $exitCode
