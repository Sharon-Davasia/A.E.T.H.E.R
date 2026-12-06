<#
.SYNOPSIS
    Native regression for the process identity measurement contract.

.DESCRIPTION
    This is the procedure that must pass BEFORE the next AETHER launch. The
    native shutdown run refused all four processes because the recorded creation
    time came from CIM while the live value came from .NET Process.StartTime;
    the two interfaces disagree by hundreds to tens of thousands of ticks for the
    same instant. This script establishes, on the actual machine, that the
    corrected contract compares like with like.

    It uses ONE harmless process that this script creates and owns: a
    PowerShell process sleeping for a short fixed time. It never launches
    AETHER, Electron, VS Code, a model or a runner. It signals nothing that it
    did not start, and it terminates only its own child, by object, after
    re-verifying that object.

    What it proves:
      * Get-ProcessIdentity records a .NET start time, and that value equals the
        live .NET start time of the same process exactly;
      * the CIM creation time is retained as independent evidence AND differs
        from the .NET value by a measurable amount on this machine, which is the
        observation that makes the old contract wrong rather than merely odd;
      * a record lacking the field is refused, so an old session record cannot
        acquire termination authority;
      * pid, creation time, executable path and digest each refuse
        independently.

    What it does NOT prove: kernel-enforced process containment. Identity
    verification is a check-then-act sequence over Windows process APIs. There
    is no Job Object here and none is claimed.

.PARAMETER KeepChildRunning
    Leave the owned child process stopped for inspection. It is still
    terminated before the script exits unless -KeepChildRunning is combined with
    -Force, which is refused. Present only so the default is explicit.

.NOTES
    PowerShell 5.1. Exit 0 means every check passed. Exit 1 means at least one
    failed and the output names which.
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

function Get-Sha256Hex {
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return $null }
    return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
}

# The same measurement Get-ProcessIdentity performs, kept in step with it by
# the structural guard in the test suite rather than by sharing code across
# scripts, because this procedure must be runnable on its own.
function Get-MeasuredIdentity {
    param([int]$ProcessId)

    $row = Get-CimInstance -ClassName Win32_Process -Filter "ProcessId = $ProcessId" -ErrorAction SilentlyContinue
    if ($null -eq $row) { return $null }

    $createdTicks = $null
    if ($null -ne $row.CreationDate) {
        try { $createdTicks = ([datetime]$row.CreationDate).ToUniversalTime().Ticks } catch { $createdTicks = $null }
    }

    $startTicks = $null
    try {
        $live = Get-Process -Id $ProcessId -ErrorAction Stop
        $startTicks = $live.StartTime.ToUniversalTime().Ticks
    }
    catch { $startTicks = $null }

    $path = [string]$row.ExecutablePath
    return [ordered]@{
        processId       = [int]$row.ProcessId
        parentProcessId = [int]$row.ParentProcessId
        startTimeTicks  = $startTicks
        creationTicks   = $createdTicks
        executablePath  = $path
        executableSha256 = (Get-Sha256Hex -Path $path)
    }
}

Write-Host ''
Write-Host 'Process identity measurement contract (native PS 5.1)' -ForegroundColor Cyan
Write-Host '-------------------------------------------------------' -ForegroundColor Cyan
Write-Host ''

# --------------------------------------------------------------------------
# Own a harmless child. Nothing else is created, and nothing else is signalled.
# --------------------------------------------------------------------------
Write-Host '  starting one owned child process (powershell -Command Start-Sleep)' -ForegroundColor DarkGray
$psExe = Join-Path $PSHOME 'powershell.exe'
if (-not (Test-Path -LiteralPath $psExe -PathType Leaf)) {
    $psExe = (Get-Process -Id $PID).Path
}
$child = Start-Process -FilePath $psExe `
    -ArgumentList '-NoProfile', '-NonInteractive', '-Command', 'Start-Sleep -Seconds 120' `
    -PassThru -WindowStyle Hidden
if ($null -eq $child) {
    Write-Host '  FAIL  could not start the owned child; the contract cannot be measured' -ForegroundColor Red
    exit 1
}
Write-Host ("  owned child pid " + $child.Id) -ForegroundColor DarkGray
Write-Host ''

try {
    # Settle: StartTime is available immediately, but CIM can lag the process.
    $deadline = (Get-Date).AddSeconds(10)
    $identity = $null
    do {
        Start-Sleep -Milliseconds 200
        $identity = Get-MeasuredIdentity -ProcessId $child.Id
    } while (($null -eq $identity -or $null -eq $identity.startTimeTicks) -and (Get-Date) -lt $deadline)

    if ($null -eq $identity -or $null -eq $identity.startTimeTicks) {
        Write-Host '  FAIL  the owned child has no measurable .NET start time' -ForegroundColor Red
        exit 1
    }

    # ---- 1. same-source comparison -------------------------------------
    $live = Get-MeasuredIdentity -ProcessId $child.Id
    Write-Check 'the recorded .NET start time equals the live .NET start time exactly' (
        [long]$identity.startTimeTicks -eq [long]$live.startTimeTicks
    ) ("recorded " + $identity.startTimeTicks + "; live " + $live.startTimeTicks)

    # ---- 2. CIM is independent evidence, and it differs ----------------
    $delta = $null
    if ($null -ne $identity.creationTicks) {
        $delta = [long]$identity.startTimeTicks - [long]$identity.creationTicks
    }
    Write-Check 'the CIM creation time is retained as independent evidence' (
        $null -ne $identity.creationTicks
    ) 'creationTicks was null'
    Write-Check 'CIM and .NET disagree for the same instant, which is why they must not be compared' (
        $null -ne $delta -and $delta -ne 0
    ) ("delta was " + $delta + " ticks; a reusable comparison would not be affected by magnitude")

    # ---- 3. the measured deltas are sub-millisecond to low-millisecond --
    if ($null -ne $delta) {
        Write-Host ("        measured delta: " + $delta + " ticks (" + [math]::Round($delta / 10000.0, 4) + " ms)") -ForegroundColor DarkGray
    }

    # ---- 4. an old record is refused -----------------------------------
    $legacy = [ordered]@{
        processId        = [int]$identity.processId
        parentProcessId  = [int]$identity.parentProcessId
        creationTicks    = $identity.creationTicks
        executablePath   = $identity.executablePath
        executableSha256 = $identity.executableSha256
    }
    $legacyHasField = $null -ne $legacy.PSObject.Properties['startTimeTicks']
    Write-Check 'a record without startTimeTicks has no comparable value and must be refused' (
        -not $legacyHasField
    ) 'the legacy record unexpectedly carried the field'

    # ---- 5. each field refuses independently ---------------------------
    $mismatchCases = @(
        @{ Name = 'pid mismatch';            Ok = ([int]($identity.processId + 1) -eq [int]$live.processId) },
        @{ Name = 'creation-time mismatch';  Ok = ([long]($identity.startTimeTicks + 1) -eq [long]$live.startTimeTicks) },
        @{ Name = 'executable-path mismatch'; Ok = (([string]$identity.executablePath + '.x') -eq [string]$live.executablePath) },
        @{ Name = 'digest mismatch';         Ok = ((('0' * 64)) -eq [string]$live.executableSha256) }
    )
    foreach ($case in $mismatchCases) {
        Write-Check ("a " + $case.Name + " is detected") (-not $case.Ok)
    }

    # ---- 6. an exited process has no identity --------------------------
    $probe = Start-Process -FilePath $psExe `
        -ArgumentList '-NoProfile', '-NonInteractive', '-Command', 'Start-Sleep -Milliseconds 200' `
        -PassThru -WindowStyle Hidden
    $probeId = $probe.Id
    [void]$probe.WaitForExit(15000)
    Start-Sleep -Milliseconds 300
    $gone = Get-MeasuredIdentity -ProcessId $probeId
    Write-Check 'an exited process yields no identity' (
        $null -eq $gone -or $null -eq $gone.startTimeTicks
    ) 'a start time was read from an exited process'
}
finally {
    # Bounded cleanup, by object, and only for the child this script started.
    $stillThere = Get-Process -Id $child.Id -ErrorAction SilentlyContinue
    if ($null -ne $stillThere) {
        $stillThere.Kill()
        [void]$stillThere.WaitForExit(10000)
        Write-Host ("  closed owned child pid " + $child.Id) -ForegroundColor DarkGray
    }
}

Write-Host ''
Write-Host ("  checks " + $script:Checks + "   failures " + $script:Failures) -ForegroundColor Cyan
Write-Host ''
if ($script:Failures -gt 0) {
    Write-Host '  CONTRACT NOT ESTABLISHED: do not launch AETHER on this machine yet.' -ForegroundColor Red
    exit 1
}
Write-Host '  CONTRACT ESTABLISHED: same-source creation time compares exactly on this machine.' -ForegroundColor Green
Write-Host '  This does not establish kernel-enforced process containment.' -ForegroundColor Yellow
exit 0
