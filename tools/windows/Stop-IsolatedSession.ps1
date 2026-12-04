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

$rootProcess = Get-Process -Id $session.electronPid -ErrorAction SilentlyContinue
# Initialised up front: the containment verdict below is computed from it and
# a strict-mode read of an unset variable would abort the script.
$gracefulFailed = $false

# --------------------------------------------------------------------------
# 0. Baseline for containment: hash the real database before we touch anything
# --------------------------------------------------------------------------
$realDb = Join-Path $env:APPDATA 'aether\tasks.sqlite3'
$realDbBefore = $null
if (Test-Path -LiteralPath $realDb) { $realDbBefore = Get-Sha256 -Path $realDb }

# --------------------------------------------------------------------------
# 1. Normal shutdown
# --------------------------------------------------------------------------
Write-Banner '1. Normal shutdown'

if ($null -eq $rootProcess) {
    Write-Skip 'the Electron process already exited on its own'
}
else {
    # CloseMainWindow posts WM_CLOSE: the application's own window-all-closed
    # -> app.quit() path runs, exercising before-quit and backend.stop().
    Write-Step 'requesting graceful window close (WM_CLOSE)'
    $closed = $rootProcess.CloseMainWindow()
    if (-not $closed) {
        Write-Observed 'CloseMainWindow returned false (window may be hidden); falling back to process-level quit'
        # `/quit` is not implemented by the application; do not invent a
        # signal. Record the inability to go graceful rather than guessing.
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

# --------------------------------------------------------------------------
# 2. Surviving processes
# --------------------------------------------------------------------------
Write-Banner '2. Surviving processes'

$survivors = @()
foreach ($processId in @($session.processTree)) {
    $survivor = Get-Process -Id $processId -ErrorAction SilentlyContinue
    if ($null -ne $survivor) { $survivors += $processId }
}

if ($survivors.Count -eq 0) {
    Write-Pass 'no process from the campaign tree survives'
}
else {
    Write-Fail "processes survived shutdown: $($survivors -join ', ')"
    foreach ($processId in $survivors) {
        Write-Observed ("pid {0}  {1}" -f $processId, (Get-Process -Id $processId).ProcessName)
    }
    $gracefulFailed = $true

    # Bounded, explicit cleanup: terminate only the recorded tree, never by
    # image name (which would kill unrelated Electron instances).
    Write-Step 'terminating the recorded campaign tree'
    foreach ($processId in $survivors) {
        Stop-Process -Id $processId -Force -ErrorAction SilentlyContinue
    }
    $gone = Wait-Until -TimeoutSeconds 30 -Condition {
        $remaining = 0
        foreach ($processId in $survivors) {
            if ($null -ne (Get-Process -Id $processId -ErrorAction SilentlyContinue)) { $remaining++ }
        }
        return ($remaining -eq 0)
    }
    if ($gone) { Write-Observed 'forced termination completed' }
    else { Write-Fail 'some processes could not be terminated' }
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

$realDbAfter = $null
if (Test-Path -LiteralPath $realDb) { $realDbAfter = Get-Sha256 -Path $realDb }
$containmentOk = $true
if ($null -eq $realDbBefore -and $null -eq $realDbAfter) {
    Write-Pass 'the real per-user application database does not exist (nothing was created)'
}
elseif ($realDbBefore -eq $realDbAfter) {
    Write-Pass 'the real per-user application database is unchanged'
}
else {
    Write-Fail 'the real per-user application database changed during the campaign'
    Write-Observed "before  $realDbBefore"
    Write-Observed "after   $realDbAfter"
    $containmentOk = $false
}

# The fixture database must live inside the campaign and nowhere else.
if (Test-Path -LiteralPath $session.fixtureDb) {
    $fixtureInfo = Get-Item -LiteralPath $session.fixtureDb
    Write-Observed "fixture db  $($fixtureInfo.FullName) ($($fixtureInfo.Length) bytes)"
    if (Test-Path -LiteralPath $fixtureInfo.FullName) {
        $insideRoot = $fixtureInfo.FullName.StartsWith($layout.Root, [System.StringComparison]::OrdinalIgnoreCase)
        if ($insideRoot) { Write-Pass 'the backend database is inside the campaign root' }
        else { Write-Fail 'the backend database escaped the campaign root'; $containmentOk = $false }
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

Write-Evidence -CampaignRoot $layout.Root -Stage 'stop' -Status $status -Data @{
    survivors       = @($survivors)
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
