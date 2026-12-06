<#
.SYNOPSIS
    Native startup diagnostic for the authenticated backend channel.

.DESCRIPTION
    Launches the backend exactly as the application's launch resolver would, under
    a fresh disposable metadata-only campaign root, and reports a bounded
    classification of the first frame on stdout.

    ---------------------------------------------------------------------------
    WHAT THIS SCRIPT DOES, AND WHAT IT DELIBERATELY DOES NOT DO
    ---------------------------------------------------------------------------

    It owns the things only a native Windows host can do:

      * verify the interpreter and the campaign layout exist;
      * create a genuinely fresh disposable root, with the same storage layout
        and no reparse point on the path;
      * confirm the environment it will launch under is the sanitized one.

    It does NOT implement the protocol. An earlier revision carried its own
    PowerShell frame reader, canonical JSON encoder, envelope schema and HMAC
    comparison. That is a second implementation of a security-critical wire
    format, written in a language with no test coverage on the host that runs the
    tests, and it was wrong in a way only execution would have found: it built an
    88-byte bootstrap when the backend reads 120, omitting the independent
    gesture key, so the child died inside `read_exact` before reaching any
    startup gate.

    The frame parsing, canonicalisation, envelope validation, HMAC verification
    and hello checks now come from the production Python implementation via
    tools/backend_startup_diagnostic.py, which imports aether.channel.protocol
    rather than restating it. This script invokes that helper and reports what it
    says. The protocol is implemented once, in the module the backend itself
    uses.

    ---------------------------------------------------------------------------
    WHAT THE HELPER HOLDS, AND WHY THAT IS CORRECT
    ---------------------------------------------------------------------------

    It generates the bootstrap -- magic, session id, channel HMAC key, challenge
    and the independent gesture key -- so it holds the session key. A previous
    version of this file claimed it "does not hold the key, so it cannot verify
    the MAC"; that was false, and holding the key is exactly what makes real
    verification possible. The helper verifies the MAC over the canonical
    unsigned envelope, checks the echoed challenge, the protocol version, the
    fixed hello requestId, the sequence and the timestamp, and compares the
    reported Python version against the one supplied here.

    ---------------------------------------------------------------------------
    CLASSIFICATIONS
    ---------------------------------------------------------------------------

        verified           every check passed
        authentication     the HMAC, session, direction, sequence or freshness failed
        challenge          authenticated, but the challenge was not echoed
        runtime-mismatch   authenticated, but the Python version is not the expected one
        malformed          not a conforming frame or envelope
        truncated          the stream ended inside a frame
        refused            a bounded pre-hello refusal with a source-defined code
        unexpected         anything else, including an unknown reason string

    A reason-only object is never accepted as authenticated. It is recognised
    only in its exact one-key shape and only with a code from the finite
    allowlist the backend source can emit before the hello; an unknown reason is
    not reported at all.

    ---------------------------------------------------------------------------
    OUTPUT AND BOUNDS
    ---------------------------------------------------------------------------

    The report is a classification and safe measurements -- byte counts,
    booleans and elapsed milliseconds. No frame body, key, challenge, bootstrap
    byte, stderr text or path outside the disposable root is printed. The
    helper drains stderr on a separate thread while stdout is being read, so a
    chatty child cannot deadlock the pipe, and it terminates the child with a
    bound and reports a termination that did not complete.

    ---------------------------------------------------------------------------
    SCOPE OF THE RESULT
    ---------------------------------------------------------------------------

    A `refused` result reproduces an error-classification defect in the client:
    a bounded pre-hello refusal is not an envelope, and the client reports it as
    a malformed protocol frame. That does NOT establish the cause of the native
    Windows startup failure, which remains unknown. Production frame handling is
    unmodified.

.NOTES
    Windows PowerShell 5.1. Exit 0 only on `verified`. The interpreter and the
    expected Python version must be supplied explicitly; nothing is taken from
    the ambient environment, which is never inherited into the child.

    Native execution on this host: NOT RUN (no PowerShell available). The
    delegated helper and its classification logic are exercised by
    backend/tests/test_backend_startup_diagnostic.py against the real backend.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$PythonExe,
    [Parameter(Mandatory = $true)][string]$ExpectedPythonVersion,
    [Parameter(Mandatory = $true)][string]$CampaignParent,
    [int]$HelloTimeoutSeconds = 20,
    [int]$TerminateTimeoutSeconds = 10
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version 2.0

$script:RepoRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
. (Join-Path $PSScriptRoot 'Wp03AcceptanceCommon.ps1')

$script:DiagnosticHelper = Join-Path $script:RepoRoot 'tools/backend_startup_diagnostic.py'

# --------------------------------------------------------------------------
# 1. Native prerequisites
# --------------------------------------------------------------------------
Write-Banner 'Startup diagnostic: authenticated hello (delegated to the production protocol)'

if (-not (Test-Path -LiteralPath $PythonExe -PathType Leaf)) {
    Write-Fail "the interpreter does not exist: $PythonExe"
    Stop-Campaign -Message 'interpreter missing' -Code 4
}
if (-not (Test-Path -LiteralPath $script:DiagnosticHelper -PathType Leaf)) {
    Stop-Campaign -Message "the diagnostic helper is missing: $($script:DiagnosticHelper)" -Code 4
}
# The expected version is supplied, never inferred. Comparing the backend against
# a default compiled into this script would be a claim, not a measurement.
if ([string]::IsNullOrWhiteSpace($ExpectedPythonVersion)) {
    Stop-Campaign -Message 'an expected Python version must be supplied explicitly' -Code 4
}

# The parent is validated before anything is created under it.
#
# New-CampaignRoot throws for a missing or relative parent, which would surface
# as an unhandled exception rather than a diagnostic refusal -- and a throw
# before the campaign exists leaves no evidence record explaining why. The checks
# below also cover what the factory does not: a reparse point anywhere between the
# parent and the volume root, and a parent that is not genuinely a directory.
if ([string]::IsNullOrWhiteSpace($CampaignParent)) {
    Stop-Campaign -Message 'a campaign parent must be supplied' -Code 4
}
if (-not [System.IO.Path]::IsPathRooted($CampaignParent)) {
    Stop-Campaign -Message "the campaign parent must be an absolute path: $CampaignParent" -Code 4
}
if (-not (Test-Path -LiteralPath $CampaignParent -PathType Container)) {
    Stop-Campaign -Message ("the campaign parent does not exist: " + $CampaignParent +
        ' (create it explicitly; this diagnostic does not create parents)') -Code 4
}

# A reparse point anywhere on the parent's own path could redirect the whole
# campaign -- its storage, its evidence and the database the backend validates --
# somewhere the operator did not choose. Refused before creation, not after.
$parentPath = (Resolve-Path -LiteralPath $CampaignParent).Path
$walk = $parentPath
while ($walk) {
    $item = Get-Item -LiteralPath $walk -Force -ErrorAction SilentlyContinue
    if ($null -ne $item -and ($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint)) {
        Stop-Campaign -Message "a reparse point is on the campaign parent path: $walk" -Code 4
    }
    $up = Split-Path -Parent $walk
    if ($up -eq $walk) { break }
    $walk = $up
}

$campaignRoot = New-CampaignRoot -Parent $parentPath -Label 'startup-diag'
$layout = Get-CampaignLayout -CampaignRoot $campaignRoot
Write-Observed "disposable root  $($layout.Root)"

# A genuinely fresh root, asserted rather than assumed: the factory refuses to
# reuse an existing directory, and the database must not exist yet.
if (Test-Path -LiteralPath $layout.Database) {
    Stop-Campaign -Message "the disposable database already exists: $($layout.Database)" -Code 4
}

# Validate every component of the path before the helper creates anything under
# it. The backend refuses a reparse point itself; refusing here means the
# operator learns which rule was broken rather than receiving a storage refusal
# attributed to the wrong cause.
$current = $layout.Root
while ($current) {
    $item = Get-Item -LiteralPath $current -Force -ErrorAction SilentlyContinue
    if ($null -ne $item -and ($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint)) {
        Stop-Campaign -Message "a reparse point is on the storage path: $current" -Code 4
    }
    $parent = Split-Path -Parent $current
    if ($parent -eq $current) { break }
    $current = $parent
}

# The helper builds the environment from the resolver's rule, but it must know
# which root is the system root; passing it explicitly keeps this script from
# depending on an ambient value the child will not inherit.
$systemRoot = Get-Item -LiteralPath 'Env:SystemRoot' -ErrorAction SilentlyContinue
if ($null -eq $systemRoot) {
    Stop-Campaign -Message 'SystemRoot is not set; the sanitized launch environment cannot be built' -Code 4
}

# --------------------------------------------------------------------------
# 2. Invoke the helper
# --------------------------------------------------------------------------
# The helper is run with the same interpreter the campaign verified, so the
# protocol implementation it uses is the one shipped with this repository.
Write-Step 'launching the backend through the production protocol implementation'

# The helper runs under the same candidate-local interpreter, in isolated mode.
#
#   -I  ignore PYTHONPATH and user site-packages, so the helper imports the
#       protocol from this repository and nothing an operator happens to have
#       installed
#   -B  do not write .pyc files into the checkout
#   -u  unbuffered, so the report is not lost if the process is stopped
#
# Arguments are passed as an array to Start-Process, and every path is a
# separate element: a campaign root containing a space therefore arrives as one
# argument rather than being split. Start-Process joins the array with spaces and
# quotes nothing, so elements that could contain spaces are quoted explicitly.
function Format-Argument {
    param([string]$Value)
    if ($Value -match '[\s"]') {
        # Escape embedded quotes by doubling, then wrap.
        return '"' + ($Value -replace '"', '""') + '"'
    }
    return $Value
}

$argumentValues = @(
    (Format-Argument $script:DiagnosticHelper)
    '--python'
    (Format-Argument $PythonExe)
    '--expect-python'
    (Format-Argument $ExpectedPythonVersion)
    '--campaign-root'
    (Format-Argument $layout.Root)
    '--hello-timeout'
    (Format-Argument ([string]$HelloTimeoutSeconds))
    '--terminate-timeout'
    (Format-Argument ([string]$TerminateTimeoutSeconds))
)
$arguments = @('-I', '-B', '-u') + $argumentValues

$stdoutPath = Join-Path $layout.Evidence 'startup-diagnostic.stdout.txt'
$stderrPath = Join-Path $layout.Evidence 'startup-diagnostic.stderr.txt'

# --------------------------------------------------------------------------
# How a descendant is recognised
# --------------------------------------------------------------------------
# NOT by campaign-root substring. The backend is launched as
#
#     python.exe -P -I -B -u -m aether.channel.service
#
# and its database arrives through the sanitized environment, not argv. An
# earlier version filtered on the campaign root appearing in the command line,
# which is true of the DIAGNOSTIC HELPER but never true of the backend -- so the
# filter could not see the one process it existed to detect. Adding the database
# path to the production arguments to make it match would change the launch
# contract to suit a diagnostic, which is the wrong direction.
#
# Three signals, in decreasing strength:
#
#   1. LINEAGE. A process whose ancestor chain reaches the helper, or a pid that
#      was observed as a child of the helper during execution. This is the only
#      signal that establishes "this run produced it".
#   2. RUNTIME IDENTITY. Same executable path and content digest as the
#      interpreter the campaign verified.
#   3. MODULE ARGUMENTS. `-m aether.channel.service` in the command line.
#
# A process matching only 2 and 3 could still be another campaign's backend, so
# those two together yield UNCERTAINTY rather than an assertion. Nothing is ever
# signalled on any of them.

function Get-ObservationSnapshot {
    <#
    .SYNOPSIS
        One enumeration of the process table, or an explicit "unavailable".

    .DESCRIPTION
        Returns an object with Available, Rows and Detail. Available=$false is a
        first-class answer: CIM enumeration can fail (permissions, WMI service
        stopped, a transient provider error), and treating that as "no processes
        found" would turn an observation failure into proof of absence.
    #>
    $rows = $null
    $detail = $null
    try {
        $rows = Get-CimInstance -ClassName Win32_Process -ErrorAction Stop
    }
    catch {
        $detail = $_.Exception.Message
    }
    return [pscustomobject]@{
        Available = ($null -ne $rows)
        Rows      = @($rows)
        Detail    = $detail
    }
}

function Get-ProcessAncestry {
    <#
    .SYNOPSIS
        The ancestor pids of a process, nearest first, bounded.

    .DESCRIPTION
        Walks ParentProcessId upward through a supplied snapshot. Bounded at 32
        hops: a corrupt or recycled parent chain must not walk forever. Returns an
        empty list when the parent is not in the snapshot, which is indistinguishable
        from "the parent exited" -- the caller treats that as "not attributable by
        lineage", never as absence.
    #>
    param(
        [Parameter(Mandatory = $true)][int]$ProcessId,
        [Parameter(Mandatory = $true)][hashtable]$ParentOf
    )
    $chain = New-Object System.Collections.Generic.List[int]
    $current = $ProcessId
    $hops = 0
    while ($hops -lt 32) {
        $hops++
        if (-not $ParentOf.ContainsKey($current)) { break }
        $parent = [int]$ParentOf[$current]
        if ($parent -le 0) { break }
        if ($chain.Contains($parent)) { break }
        $chain.Add($parent)
        $current = $parent
    }
    return $chain.ToArray()
}

function Get-DescendantObservation {
    <#
    .SYNOPSIS
        Classifies everything that could belong to this run.

    .DESCRIPTION
        Returns State, which is exactly one of:

          ConfirmedAbsent    -- observation worked, and nothing attributable is present
          ContinuedPresence  -- something attributable is present
          IdentityMismatch   -- the expected process exists but is not the same process
                                (pid reused, different start time)
          Unavailable        -- observation could not be performed
          Incomplete         -- observation worked but metadata was missing/unreadable

        Unavailable is NEVER folded into ConfirmedAbsent. Neither is Incomplete.
        Those are the two conversions that make a diagnostic lie.
    #>
    param(
        [Parameter(Mandatory = $true)]$Snapshot,
        [Parameter(Mandatory = $true)][int]$HelperProcessId,
        [Parameter(Mandatory = $true)][hashtable]$BaselineIdentities,
        [Parameter(Mandatory = $true)][string]$RuntimePath,
        # The verified runtime's digest, when one is known. It strengthens the
        # runtime signal; without it that signal is path-only and correspondingly
        # weaker, which is why the two-signal path yields uncertainty regardless.
        [string]$RuntimeSha256
    )

    if (-not $Snapshot.Available) {
        return [pscustomobject]@{
            State      = 'Unavailable'
            Detail     = ('the process table could not be enumerated: ' + $Snapshot.Detail)
            Candidates = @()
        }
    }

    $parentOf = @{}
    foreach ($row in $Snapshot.Rows) { $parentOf[[int]$row.ProcessId] = [int]$row.ParentProcessId }

    $helperPid = $HelperProcessId
    $lineage = @()
    $ambiguous = @()
    $incomplete = @()

    foreach ($row in $Snapshot.Rows) {
        $rowId = [int]$row.ProcessId
        if ($rowId -eq $helperPid) { continue }

        $commandLine = [string]$row.CommandLine
        if ([string]::IsNullOrWhiteSpace($commandLine)) {
            # A process we cannot describe cannot be excluded. If it appeared
            # after the baseline it is an incomplete observation, not a clean bill.
            if (-not $BaselineIdentities.ContainsKey($rowId)) {
                $incomplete += [pscustomobject]@{ processId = $rowId; reason = 'command line unreadable' }
            }
            continue
        }

        # A baseline pid that has been REUSED is a new process: comparing pid
        # alone would exclude it, which is exactly the miss this replaces. Compare
        # creation time when the baseline recorded one.
        $inBaseline = $false
        if ($BaselineIdentities.ContainsKey($rowId)) {
            $recorded = $BaselineIdentities[$rowId]
            $inBaseline = $true
            if ($null -ne $recorded -and $null -ne $recorded.creationTicks) {
                $createdNow = $null
                if ($null -ne $row.CreationDate) {
                    try { $createdNow = ([datetime]$row.CreationDate).ToUniversalTime().Ticks } catch { $createdNow = $null }
                }
                if ($null -eq $createdNow) {
                    # Cannot tell whether the pid was reused. Report it rather
                    # than guessing in either direction.
                    $incomplete += [pscustomobject]@{ processId = $rowId; reason = 'creation time unreadable for a baseline pid' }
                    continue
                }
                if ($createdNow -ne [long]$recorded.creationTicks) {
                    # Same pid, different process: NOT excluded by the baseline.
                    $inBaseline = $false
                }
            }
        }

        $matchesRuntime = $false
        if (-not [string]::IsNullOrWhiteSpace($RuntimePath) -and
            -not [string]::IsNullOrWhiteSpace([string]$row.ExecutablePath) -and
            ([string]$row.ExecutablePath -eq $RuntimePath)) {
            $matchesRuntime = $true
            if (-not [string]::IsNullOrWhiteSpace($RuntimeSha256)) {
                # Path equality alone does not establish the same file. When the
                # verified digest is known, hash the candidate: a replaced or
                # renamed binary at the same path is not the campaign's runtime.
                $rowDigest = $null
                try { $rowDigest = Get-Sha256 -Path ([string]$row.ExecutablePath) } catch { $rowDigest = $null }
                if ($null -eq $rowDigest) {
                    $incomplete += [pscustomobject]@{
                        processId = $rowId
                        reason    = 'the executable digest could not be read'
                    }
                    continue
                }
                if ($rowDigest -ne $RuntimeSha256) { $matchesRuntime = $false }
            }
        }
        $matchesModule = $commandLine -match '-m\s+aether\.channel\.service(\s|$)'

        # 1. Lineage: the chain reaches the helper.
        $ancestry = Get-ProcessAncestry -ProcessId $rowId -ParentOf $parentOf
        $fromHelper = $ancestry.Contains($helperPid)

        $entry = [pscustomobject]@{
            processId       = $rowId
            parentProcessId = [int]$row.ParentProcessId
            executablePath  = [string]$row.ExecutablePath
            commandLine     = $commandLine
            fromHelper      = $fromHelper
            matchesRuntime  = $matchesRuntime
            matchesModule   = $matchesModule
            inBaseline      = $inBaseline
        }

        if ($fromHelper) {
            # Lineage is the strong signal: this run's helper is in its chain.
            $lineage += $entry
            continue
        }
        if ($inBaseline) { continue }
        if ($matchesRuntime -and $matchesModule) {
            # Same interpreter AND the backend module, but not related to our
            # helper. It could be another campaign's backend. Uncertain.
            $ambiguous += $entry
            continue
        }
        if (-not $matchesRuntime -and -not $matchesModule) { continue }
        $ambiguous += $entry
    }

    # State precedence: a definite positive beats uncertainty, uncertainty beats
    # absence, and an incomplete observation beats absence too.
    if ($lineage.Count -gt 0) {
        return [pscustomobject]@{
            State      = 'ContinuedPresence'
            Detail     = ('a process descended from this run is still present: ' +
                (($lineage | ForEach-Object { $_.processId }) -join ', '))
            Candidates = $lineage
        }
    }
    if ($ambiguous.Count -gt 0) {
        return [pscustomobject]@{
            State      = 'ContinuedPresence'
            Detail     = ('a process matching the backend runtime and module is present but is ' +
                'NOT attributable to this helper: ' +
                (($ambiguous | ForEach-Object { $_.processId }) -join ', '))
            Candidates = $ambiguous
        }
    }
    if ($incomplete.Count -gt 0) {
        return [pscustomobject]@{
            State      = 'Incomplete'
            Detail     = ('metadata could not be read for: ' +
                (($incomplete | ForEach-Object { $_.processId }) -join ', '))
            Candidates = $incomplete
        }
    }
    return [pscustomobject]@{
        State      = 'ConfirmedAbsent'
        Detail     = 'no process attributable to this run is present'
        Candidates = @()
    }
}

# --------------------------------------------------------------------------
# 2a. Pre-launch process baseline
# --------------------------------------------------------------------------
# Taken BEFORE anything is started, so a process that was already running is
# never attributed to this diagnostic. Without it, a coincidental python.exe
# would look like a leaked descendant and be reported as a cleanup failure the
# diagnostic did not cause -- or worse, a genuine leak would be excused as
# pre-existing.
# Keyed by pid, valued with the creation time. A pid-only baseline would EXCLUDE
# a process that merely reused a baseline pid -- and pid reuse is ordinary on a
# long-lived Windows host, so that is a miss, not a corner case. Recording the
# creation ticks lets the comparison distinguish "the same process as before" from
# "a new process wearing the same number".
$baselineIdentities = @{}
$baselineSnapshot = Get-ObservationSnapshot
if ($baselineSnapshot.Available) {
    foreach ($row in $baselineSnapshot.Rows) {
        $created = $null
        if ($null -ne $row.CreationDate) {
            try { $created = ([datetime]$row.CreationDate).ToUniversalTime().Ticks } catch { $created = $null }
        }
        $baselineIdentities[[int]$row.ProcessId] = [pscustomobject]@{
            processId       = [int]$row.ProcessId
            creationTicks   = $created
            executablePath  = [string]$row.ExecutablePath
        }
    }
    Write-Observed ("pre-launch process baseline: " + $baselineIdentities.Count + ' processes')
}
else {
    # Without a baseline, every process that is already running becomes either a
    # false candidate or an excuse. Refuse to guess: this is a prerequisite, and
    # a diagnostic that cannot describe the machine before it starts cannot say
    # what it changed.
    Stop-Campaign -Message ('the pre-launch process baseline could not be taken: ' +
        $baselineSnapshot.Detail) -Code 4
}

# --------------------------------------------------------------------------
# 2b. Launch under a wrapper bound
# --------------------------------------------------------------------------
# The helper bounds ITSELF (hello_timeout, terminate_timeout), but that bounds
# the helper's own work. It does not bound THIS script: Start-Process -Wait
# returns when the launched process exits, and on Windows a helper stuck in pipe
# teardown, or one that spawned a descendant holding a pipe handle, can keep the
# handle -- and therefore the wait -- alive indefinitely. So the wrapper waits
# with its own deadline and treats an expired deadline as a failure to return,
# not as a slow success.
$wrapperBoundSeconds = [int]($HelloTimeoutSeconds + $TerminateTimeoutSeconds + 30)

# The helper's own output is a classification and safe measurements; it never
# contains protocol material. Its stderr is captured rather than shown so a
# prerequisite message cannot be mistaken for backend output, and the captured
# files stay inside the campaign.
$process = Start-Process -FilePath $PythonExe -ArgumentList $arguments `
    -WorkingDirectory (Join-Path $script:RepoRoot 'backend') `
    -NoNewWindow -PassThru `
    -RedirectStandardOutput $stdoutPath -RedirectStandardError $stderrPath

if ($null -eq $process) {
    Stop-Campaign -Message 'the diagnostic helper did not start; no result was produced' -Code 4
}

# The helper's identity is captured ONCE, here, while it is known to be the
# process just launched. Every later observation compares against this record;
# nothing is re-measured in order to authorise a signal.
$helperIdentity = Get-ProcessIdentity -ProcessId ([int]$process.Id)
if ($null -eq $helperIdentity) {
    Stop-Campaign -Message ('the helper started but its identity could not be captured; ' +
        'no signal may be sent to a process this script cannot identify') -Code 4
}
Write-Evidence -CampaignRoot $layout.Root -Stage 'startup-diagnostic' -Status 'helper-identity' -Data @{
    helperIdentity = $helperIdentity
}

$helperReturned = $process.WaitForExit($wrapperBoundSeconds * 1000)

# The helper returned from THIS script's point of view. That is a statement about
# a wait, not about a process: verify against the identity captured at launch that
# nothing still matches it before treating the helper as gone. A pid that has been
# recycled is refused by the identity test, which is why the identity -- not the
# pid -- is what gets checked.
# The helper's post-return state is one of five things, and they are not
# interchangeable. In particular "I could not find out" must never become "it is
# gone": the previous form caught an exception, set stillMatches=$false, and then
# derived helperAbsent=$true -- so any failure of the observation read as a clean
# cleanup.
$helperState = 'Unavailable'
$helperDetail = 'the helper was not observed after it returned'
if ($helperReturned) {
    $helperSnapshot = Get-ObservationSnapshot
    if (-not $helperSnapshot.Available) {
        $helperState = 'Unavailable'
        $helperDetail = ('the process table could not be enumerated after the helper returned: ' +
            $helperSnapshot.Detail)
    }
    else {
        $helperRow = $null
        foreach ($row in $helperSnapshot.Rows) {
            if ([int]$row.ProcessId -eq [int]$process.Id) { $helperRow = $row; break }
        }
        if ($null -eq $helperRow) {
            $helperState = 'ConfirmedAbsent'
            $helperDetail = 'no process holds the helper pid'
        }
        else {
            # A pid that exists is not necessarily the same process. Compare
            # against the identity captured at launch.
            try {
                if (Test-ProcessIdentity -Identity $helperIdentity -ProcessId ([int]$process.Id)) {
                    $helperState = 'ContinuedPresence'
                    $helperDetail = 'the helper pid still matches its launch identity'
                }
                else {
                    $helperState = 'IdentityMismatch'
                    $helperDetail = 'the helper pid now belongs to a different process (pid reuse)'
                }
            }
            catch {
                # The comparison itself failed. That is not a mismatch and not an
                # absence -- it is a failed observation.
                $helperState = 'Unavailable'
                $helperDetail = ('the helper identity could not be compared: ' + $_.Exception.Message)
            }
        }
    }
    if ($helperState -ne 'ConfirmedAbsent') {
        Write-Fail ('the helper is not confirmed absent (' + $helperState + '): ' + $helperDetail)
    }
}
$helperAbsent = ($helperState -eq 'ConfirmedAbsent')
if (-not $helperReturned) {
    # The wrapper's own bound expired. Do NOT kill the launcher and call it
    # cleanup: the helper may still be working, and a descendant may hold the
    # pipes. Report it and leave the evidence for the owner.
    Write-Fail ('the diagnostic wrapper did not return within ' + $wrapperBoundSeconds + ' s')
    Write-Evidence -CampaignRoot $layout.Root -Stage 'startup-diagnostic' -Status 'wrapper-timeout' -Data @{
        wrapperBoundSeconds = $wrapperBoundSeconds
        helperIdentity      = $helperIdentity
        note                = 'the wrapper bound expired; the launcher was NOT terminated and cleanup is unproven'
    }
    Stop-Campaign -Message ('the diagnostic wrapper did not return within ' + $wrapperBoundSeconds +
        ' s; the launcher may still be running and nothing was terminated') -Code 17
}

# Absence of a report is NOT a success.
#
# The null-process case is already refused at launch, before any identity is
# captured, so this point only has to convert the code. A zero exit with an empty
# report is refused below.
$exitCode = [int]$process.ExitCode

$report = @()
if (Test-Path -LiteralPath $stdoutPath -PathType Leaf) {
    $report = @(Get-Content -LiteralPath $stdoutPath)
}
# A zero exit accompanied by no output is not a verified result: the helper always
# prints a classification line, so its absence means the report was lost.
if ($exitCode -eq 0 -and $report.Count -eq 0) {
    Stop-Campaign -Message ('the diagnostic reported success but produced no classification; ' +
        'an empty report is not evidence of an authenticated hello') -Code 4
}

Write-Banner 'Classification'
foreach ($line in $report) {
    $trimmed = ([string]$line).Trim()
    if ($trimmed.Length -gt 0) { Write-Observed $trimmed }
}

# The helper's own exit code is the classification. It is echoed rather than
# reinterpreted, so there is one place that decides what a classification means.
if ($exitCode -eq 3) {
    Write-Fail 'a native prerequisite was not satisfied (see the report above)'
    Stop-Campaign -Message 'the diagnostic could not run' -Code 4
}
if ($exitCode -eq 17) {
    # cleanup-failed. This outranks whatever classification was reached: a child
    # that is still running may still hold the campaign's storage.
    Write-Fail 'the backend could not be terminated within the bound; it may still be running'
    Stop-Campaign -Message 'cleanup did not complete' -Code 17
}
if ($exitCode -eq 16) {
    Write-Fail 'the backend child could not be started'
    Stop-Campaign -Message 'the diagnostic could not launch the backend' -Code 16
}

switch ($exitCode) {
    0 {
        Write-Pass 'a correctly authenticated channel.hello was received'
    }
    4 {
        Write-Observed 'a bounded pre-hello refusal was received, not a channel.hello'
        Write-Observed 'this confirms the client misclassifies a refusal as a malformed frame;'
        Write-Observed 'it does not establish the cause of the native startup failure'
    }
    15 { Write-Fail 'reading the backend child stdout failed' }
    12 {
        Write-Fail ('the backend emitted no frame within ' + $HelloTimeoutSeconds + ' s; ' +
            'it started and then said nothing')
    }
    13 {
        Write-Fail ('the backend sent part of a frame header and then stalled within ' +
            $HelloTimeoutSeconds + ' s')
    }
    14 {
        Write-Fail ('the backend sent a header and an incomplete body, then stalled within ' +
            $HelloTimeoutSeconds + ' s')
    }
    5 { Write-Fail 'the frame did not authenticate under this session key' }
    6 { Write-Fail 'the hello did not echo this session challenge' }
    7 { Write-Fail 'the backend Python runtime is not the expected one' }
    8 { Write-Fail 'the first frame was not a conforming protocol frame' }
    9 { Write-Fail 'the first frame was incomplete' }
    10 { Write-Fail 'the first frame was neither an authenticated hello nor a bounded refusal' }
    default { Write-Fail ('an unrecognised exit code was returned: ' + $exitCode) }
}

# --------------------------------------------------------------------------
# 3. Post-run descendant observation
# --------------------------------------------------------------------------
# The helper bounds and cleans up ITS OWN child. What it cannot report is whether
# that child left anything behind: on a Windows virtual environment python.exe is
# frequently a LAUNCHER that starts the real interpreter as a child, and the
# helper's Process object refers to the launcher. A launcher exiting therefore
# says nothing about the backend descendant, and this section is the separate
# observation that the documentation promises.
#
# Three distinct roles, and they are never conflated:
#
#   helper      -- this script's own child (the diagnostic). Already returned;
#                  its identity was captured at launch.
#   launcher    -- $PythonExe, if it is a shim. Also already exited.
#   descendant  -- whatever the launcher started. Nothing has observed it yet.
#
# Absence is established by IDENTITY over a bounded window, never by name, never
# by a single sample, and never by "the thing I watched exited".
Write-Banner 'Process observation'

$runtimePath = [System.IO.Path]::GetFullPath($PythonExe)
$runtimeSha256 = $null
if (Test-Path -LiteralPath $runtimePath -PathType Leaf) {
    try { $runtimeSha256 = Get-Sha256 -Path $runtimePath } catch { $runtimeSha256 = $null }
}

# Sustained observation. The predicate is evaluated repeatedly; the verdict is the
# Held PROPERTY of the returned object, never the object itself. A PSCustomObject
# is truthy in PowerShell regardless of its contents, so `if ($result)` is always
# true -- which would have reported absence for every run, including ones that
# left a process behind.
$absenceWindowSeconds = 10
$sustained = Test-Sustained -DurationSeconds $absenceWindowSeconds `
    -Label 'no descendant attributable to this campaign' -PollMilliseconds 250 -Condition {
    $snapshot = Get-ObservationSnapshot
    $observation = Get-DescendantObservation -Snapshot $snapshot `
        -HelperProcessId ([int]$process.Id) `
        -BaselineIdentities $baselineIdentities `
        -RuntimePath $runtimePath -RuntimeSha256 $runtimeSha256

    # Unavailable and Incomplete are NOT held: the condition is "absence was
    # established", and neither state establishes it. They are retained so the
    # reason survives to the report.
    $state = [string]$observation.State
    $script:lastObservation = $observation
    return ($state -eq 'ConfirmedAbsent')
}

$descendantState = 'Unavailable'
$descendantDetail = 'the sustained observation produced no sample'
if ($null -ne $script:lastObservation) {
    $descendantState = [string]$script:lastObservation.State
    $descendantDetail = [string]$script:lastObservation.Detail
}
$descendantCandidates = @()
if ($null -ne $script:lastObservation) { $descendantCandidates = @($script:lastObservation.Candidates) }

# The Result OBJECT is not the answer; its Held property is.
$descendantAbsent = ([bool]$sustained.Held -and $descendantState -eq 'ConfirmedAbsent')

Write-Observed ('post-run observation: ' + $descendantState +
    ' (samples ' + $sustained.Samples + ', failures ' + $sustained.Failures + ')')
if ($sustained.FirstFailure) { Write-Observed ('first failing sample: ' + $sustained.FirstFailure) }
if ($descendantDetail) { Write-Observed $descendantDetail }

if ($descendantAbsent) {
    Write-Pass ('no descendant attributable to this campaign over ' + $absenceWindowSeconds + ' s')
    Write-Evidence -CampaignRoot $layout.Root -Stage 'startup-diagnostic' -Status 'descendant-absent' -Data @{
        observationWindowSeconds = $absenceWindowSeconds
        samples                  = $sustained.Samples
        failures                 = $sustained.Failures
        state                    = $descendantState
        baselineProcessCount     = $baselineIdentities.Count
        helperIdentity           = $helperIdentity
        runtimePath              = $runtimePath
    }
}
else {
    # NOT terminated. Terminating a process because its name, path or arguments
    # matched would be establishing authority from an observation, and
    # re-measuring a process immediately before signalling it only proves it is
    # itself. Both are defects this campaign already corrected elsewhere.
    Write-Fail ('descendant cleanup is UNVERIFIED (' + $descendantState + '); nothing was terminated')
    Write-Evidence -CampaignRoot $layout.Root -Stage 'startup-diagnostic' -Status 'descendant-unverified' -Data @{
        observationWindowSeconds = $absenceWindowSeconds
        samples                  = $sustained.Samples
        failures                 = $sustained.Failures
        firstFailure             = $sustained.FirstFailure
        state                    = $descendantState
        detail                   = $descendantDetail
        baselineProcessCount     = $baselineIdentities.Count
        helperIdentity           = $helperIdentity
        runtimePath              = $runtimePath
        candidates               = @($descendantCandidates)
        note = ('observed but not terminated: identity was not established from a prior ' +
            'capture, so no signal authority exists. Owner review required.')
    }
}

Write-Host ''
Write-Host ("  campaign evidence: " + $stdoutPath) -ForegroundColor DarkGray
Write-Host ''

# Descendant uncertainty outranks a clean frame classification. A successful
# hello says the protocol worked; it says nothing about whether this run left a
# process behind holding the campaign's storage.
if (-not $helperAbsent) {
    Write-Fail 'the helper itself did not become absent; cleanup is unverified'
    Write-Evidence -CampaignRoot $layout.Root -Stage 'startup-diagnostic' `
        -Status 'helper-unverified' -Data @{
        helperIdentity = $helperIdentity
        note           = 'the launched helper still matched its identity; nothing was terminated'
    }
}

if (-not $descendantAbsent -or -not $helperAbsent) {
    Write-Host '  VERDICT: cleanup unverified -- a descendant may still be running.' -ForegroundColor Red
    Write-Host '  Do not reuse this campaign root. Preserve it for owner review.' -ForegroundColor Red
    Write-Host ''
    exit 18
}

exit $exitCode
