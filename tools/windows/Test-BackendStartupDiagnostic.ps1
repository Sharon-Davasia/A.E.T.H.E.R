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

# Evidence writes that failed. Nonzero means the campaign status is 'failed' even
# if every measurement succeeded: an unrecorded run is not a clean run.
#
# Initialised HERE, before the first evidence write, and never reset afterwards.
# The previous version read it at the first write and initialised it several
# hundred lines later; under Set-StrictMode 2.0 that is a fatal error, so the
# counter would have aborted the campaign it existed to protect. It is declared
# once, at the last point that is still earlier than every use, and the
# accumulator is only ever incremented.
$script:evidenceWriteFailures = 0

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
# Two signals establish a descendant:
#
#   1. LINEAGE, now.  A process whose ancestor chain reaches the helper in the
#      snapshot being examined.
#   2. LINEAGE, remembered.  A process whose RECORDED parent was an observed
#      descendant. This is what keeps a grandchild attributable after the
#      intermediate launcher has exited: once the parent is gone the ancestor
#      chain no longer reaches the helper, but the relationship was observed
#      while both were present, and a retained observation is evidence.
#
# Runtime path/digest and `-m aether.channel.service` corroborate, but they are
# properties a DIFFERENT campaign's backend shares, so on their own they yield
# uncertainty, never an assertion.
#
# Nothing here is ever signalled on. A match is evidence, not authority, and
# authority only ever comes from a VALIDATED RECORD OF A PRIOR CAPTURE -- never
# from a fresh measurement taken just before a signal, never from a name, a
# command line or a pid.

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
        hops: a corrupt or recycled parent chain must not walk forever.

        The caller MUST wrap the result: PowerShell unrolls a returned array, so
        zero ancestors come back as $null and exactly one comes back as a bare
        int. As a bare int it has no .Contains(), and on $null the method call
        throws outright -- which is how a helper with no observable parent turned
        into an exception rather than an answer. Callers therefore use
        `@(Get-ProcessAncestry ...)` and test with -contains.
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

          ConfirmedAbsent    -- observation worked, nothing attributable is present
          ContinuedPresence  -- something attributable is present
          IdentityMismatch   -- the expected process exists but is not the same one
                                (pid reused: a different creation time)
          Unavailable        -- observation could not be performed
          Incomplete         -- observation worked but metadata was missing or
                                unreadable, or a lineage could not be traced

        Unavailable is NEVER folded into ConfirmedAbsent. Neither is Incomplete.
        Those are the two conversions that make a diagnostic lie: a failed
        enumeration returns no rows, and reading that as "nothing found" proves a
        cleanliness nobody checked. The same rule covers a descendant whose
        ancestry cannot be traced because an intermediate parent was never seen:
        that is uncertainty, not absence.

        IdentityMismatch exists because the baseline is creation-BOUND. A pid that
        is present both before and after may be a different process wearing the
        same number, and that is a definite observation rather than a failed one.
    #>
    param(
        [Parameter(Mandatory = $true)]$Snapshot,
        [Parameter(Mandatory = $true)][int]$HelperProcessId,
        [Parameter(Mandatory = $true)][hashtable]$BaselineIdentities,
        [Parameter(Mandatory = $true)][string]$RuntimePath,
        # The verified runtime's digest, when one is known. It strengthens the
        # runtime signal; without it that signal is path-only and correspondingly
        # weaker, which is why the two-signal path yields uncertainty regardless.
        [string]$RuntimeSha256,
        # Lineage observed DURING execution, as pid -> creation ticks. Passing it
        # lets a process remain attributable after its intermediate parent exits,
        # which is the whole point of observing during execution instead of after.
        [hashtable]$ObservedLineage = $null
    )

    if (-not $Snapshot.Available) {
        return [pscustomobject]@{
            State      = 'Unavailable'
            Detail     = ('the process table could not be enumerated: ' + $Snapshot.Detail)
            Candidates = @()
            Lineage    = @{}
        }
    }
    if ($null -eq $ObservedLineage) { $ObservedLineage = @{} }

    $parentOf = @{}
    $createTicksOf = @{}
    foreach ($row in $Snapshot.Rows) {
        $parentOf[[int]$row.ProcessId] = [int]$row.ParentProcessId
        $created = $null
        if ($null -ne $row.CreationDate) {
            try { $created = ([datetime]$row.CreationDate).ToUniversalTime().Ticks } catch { $created = $null }
        }
        $createTicksOf[[int]$row.ProcessId] = $created
    }

    $helperPid = $HelperProcessId
    $lineage = @()
    $ambiguous = @()
    $incomplete = @()
    $mismatched = @()

    foreach ($row in $Snapshot.Rows) {
        $rowId = [int]$row.ProcessId
        if ($rowId -eq $helperPid) { continue }

        $commandLine = [string]$row.CommandLine
        $rowTicks = $createTicksOf[$rowId]

        # Is this the same process the baseline recorded? A pid match alone is not
        # enough: the same number may belong to a process created later.
        $inBaseline = $false
        $pidReused = $false
        if ($BaselineIdentities.ContainsKey($rowId)) {
            $recorded = $BaselineIdentities[$rowId]
            $recordedTicks = $null
            if ($null -ne $recorded) { $recordedTicks = $recorded.creationTicks }
            if ($null -eq $recordedTicks) {
                # A baseline record with no creation time can only be compared by
                # pid, which is exactly the comparison that misses a reused pid.
                # Report it instead of guessing.
                $incomplete += [pscustomobject]@{
                    processId = $rowId
                    reason    = 'the baseline recorded no creation time for this pid'
                }
                continue
            }
            if ($null -eq $rowTicks) {
                $incomplete += [pscustomobject]@{
                    processId = $rowId
                    reason    = 'the creation time of a baseline pid could not be read'
                }
                continue
            }
            if ($rowTicks -eq [long]$recordedTicks) {
                $inBaseline = $true
            }
            else {
                # Same pid, different process. This is a definite observation.
                $pidReused = $true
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
        $matchesModule = $false
        if (-not [string]::IsNullOrWhiteSpace($commandLine)) {
            $matchesModule = $commandLine -match '-m\s+aether\.channel\.service(\s|$)'
        }
        # $commandLine is used HERE and nowhere else. It is deliberately not stored
        # on $entry: a candidate list is written to evidence, and a command line
        # belonging to an unrelated process is not this campaign's to record. What
        # is recorded is the classification the match produced.

        # 1. Lineage, now. @() is load-bearing: without it a single ancestor is a
        # bare int with no .Contains(), and no ancestor is $null and throws.
        $ancestry = @(Get-ProcessAncestry -ProcessId $rowId -ParentOf $parentOf)
        $fromHelper = $ancestry -contains $helperPid

        $entry = [pscustomobject]@{
            processId       = $rowId
            parentProcessId = [int]$row.ParentProcessId
            creationTicks   = $rowTicks
            executablePath  = [string]$row.ExecutablePath
            fromHelper      = $fromHelper
            matchesRuntime  = $matchesRuntime
            matchesModule   = $matchesModule
            inBaseline      = $inBaseline
            pidReused       = $pidReused
            # Why this process was attributed, or $null when it was not. Reported
            # so a caller can require lineage SPECIFICALLY: the weaker
            # runtime/module fallback also yields ContinuedPresence, and a test
            # that only looked at a pid could be satisfied by that instead.
            reason          = $null
        }

        # Identity is evaluated BEFORE any command-line inspection. An already
        # observed descendant with a matching pid and creation time is
        # attributable on its own record; whether its command line can be read is
        # irrelevant to that, and gating on it first discarded a process we had
        # positive evidence about. Every branch below that needs the command line
        # checks for it explicitly.
        if ($fromHelper) {
            $entry.reason = 'live-ancestry'
            $lineage += $entry
            continue
        }

        # 2. Lineage, retained. Two SEPARATE comparisons; conflating them was a
        #    real defect. An earlier version compared THIS ROW's creation ticks
        #    against the RECORDED PARENT's creation ticks. Those are different
        #    processes, so their creation times differ and the comparison could
        #    essentially never hold -- the retained path was dead code that looked
        #    plausible, and only a fixture with different timestamps shows it.
        if ($ObservedLineage.Count -gt 0) {
            # (a) Is this row ITSELF a previously observed descendant? Compare its
            #     own recorded identity against its own live identity. This is what
            #     keeps a child attributable after its parent has exited: the
            #     record is about the child, not about who started it.
            if ($ObservedLineage.ContainsKey($rowId)) {
                $recordedSelfTicks = $ObservedLineage[$rowId]
                if ($null -ne $recordedSelfTicks -and $null -ne $rowTicks -and
                    [long]$rowTicks -eq [long]$recordedSelfTicks) {
                    $entry.reason = 'retained-self'
                    $lineage += $entry
                    continue
                }
                # Same pid, different creation time: the recorded child is gone and
                # the pid has been reused. It is NOT the old child.
            }

            # (b) Is this row a NEW child of a retained parent? The relationship is
            #     usable only if the parent CURRENTLY VISIBLE is the same process
            #     that was recorded, so the parent's live identity is what gets
            #     validated -- never the child's. A parent that has exited cannot be
            #     validated at all, and inventing a lineage for it would be exactly
            #     the mistake this check exists to prevent.
            $parentId = [int]$row.ParentProcessId
            if ($ObservedLineage.ContainsKey($parentId)) {
                $recordedParentTicks = $ObservedLineage[$parentId]
                $liveParentTicks = $null
                if ($createTicksOf.ContainsKey($parentId)) { $liveParentTicks = $createTicksOf[$parentId] }
                if ($null -ne $recordedParentTicks -and $null -ne $liveParentTicks -and
                    [long]$liveParentTicks -eq [long]$recordedParentTicks -and
                    $null -ne $rowTicks) {
                    $entry.reason = 'retained-parent'
                    $lineage += $entry
                    continue
                }
            }
        }

        if ($inBaseline) { continue }

        if ($pidReused) {
            # The pid was in the baseline but this is a different process. It is
            # new to us, so it is a candidate; report the reuse rather than
            # silently excluding it.
            $mismatched += $entry
            continue
        }

        # The runtime/module fallback is OPTIONAL classification, and it needs a
        # readable command line. Reaching here without one means identity did not
        # attribute the process (or there was no record to check against), so it
        # cannot be described and cannot be excluded either.
        if ([string]::IsNullOrWhiteSpace($commandLine)) {
            $incomplete += [pscustomobject]@{
                processId = $rowId
                reason    = 'the command line is unreadable, so this process cannot be classified'
            }
            continue
        }

        if ($matchesRuntime -and $matchesModule) {
            # Same interpreter AND the backend module, but not related to our
            # helper. It could be another campaign's backend. Uncertain.
            $entry.reason = 'fallback'
            $ambiguous += $entry
            continue
        }
        if (-not $matchesRuntime -and -not $matchesModule) { continue }
        $entry.reason = 'fallback'
        $ambiguous += $entry
    }

    # State precedence: a definite positive beats a pid ambiguity, an ambiguity
    # that could be another campaign beats incomplete evidence, and any of them
    # beats absence. Absence requires a clean, complete observation.
    if ($lineage.Count -gt 0) {
        return [pscustomobject]@{
            State      = 'ContinuedPresence'
            Detail     = ('a process descended from this run is still present: ' +
                ((@($lineage | ForEach-Object { $_.processId })) -join ', '))
            Candidates = $lineage
            Lineage    = $ObservedLineage
        }
    }
    if ($mismatched.Count -gt 0) {
        return [pscustomobject]@{
            State      = 'IdentityMismatch'
            Detail     = ('a pid present in the baseline now belongs to a different process: ' +
                ((@($mismatched | ForEach-Object { $_.processId })) -join ', '))
            Candidates = $mismatched
            Lineage    = $ObservedLineage
        }
    }
    if ($ambiguous.Count -gt 0) {
        return [pscustomobject]@{
            State      = 'ContinuedPresence'
            Detail     = ('a process matching the backend runtime and module is present but is ' +
                'NOT attributable to this helper: ' +
                ((@($ambiguous | ForEach-Object { $_.processId })) -join ', '))
            Candidates = $ambiguous
            Lineage    = $ObservedLineage
        }
    }
    if ($incomplete.Count -gt 0) {
        return [pscustomobject]@{
            State      = 'Incomplete'
            Detail     = ('metadata could not be read for: ' +
                ((@($incomplete | ForEach-Object { $_.processId })) -join ', ') +
                '; absence cannot be claimed over an incomplete observation')
            Candidates = $incomplete
            Lineage    = $ObservedLineage
        }
    }
    return [pscustomobject]@{
        State      = 'ConfirmedAbsent'
        Detail     = 'no process attributable to this run is present'
        Candidates = @()
        Lineage    = $ObservedLineage
    }
}

<#
.SYNOPSIS
    Writes one evidence line, reporting rather than throwing when the write fails.

.DESCRIPTION
    Evidence is a record of what happened; it must not be able to destroy the
    things it is recording. On the native run, the execution-observation line
    threw NonStringKeyInDictionary, and because that write sits BEFORE the
    helper's exit code is classified, the campaign died with a serialization
    exception instead of reporting the classification it had already earned. The
    authenticated hello was measured and then never printed.

    So: a failed write is reported, counted, and reflected in the exit status --
    never suppressed, never turned into a success, and never allowed to cost the
    classification. The campaign fails; it does not go silent.

    The failure count is returned rather than accumulated here, because a
    function that mutates script state implicitly is the kind of hidden channel
    this campaign keeps removing.
#>
function Write-EvidenceOrReport {
    param(
        [Parameter(Mandatory = $true)][string]$CampaignRoot,
        [Parameter(Mandatory = $true)][string]$Stage,
        [Parameter(Mandatory = $true)][string]$Status,
        [hashtable]$Data = @{}
    )
    try {
        Write-Evidence -CampaignRoot $CampaignRoot -Stage $Stage -Status $Status -Data $Data
        return 0
    }
    catch {
        # The status still reaches the operator. What is lost is the evidence
        # line, and that loss is stated in the words that outlive it.
        Write-Fail ('the ' + $Status + ' evidence line could not be written: ' + $_.Exception.Message)
        return 1
    }
}

function ConvertTo-EvidenceLineage {
    <#
    .SYNOPSIS
        The observed lineage, as a JSON-compatible record array.

    .DESCRIPTION
        $observedLineage is keyed by process id. Windows PowerShell 5.1 refuses
        to serialize a dictionary whose keys are integers -- the JSON serializer
        raises NonStringKeyInDictionary -- so passing the map itself to
        Write-Evidence destroys the evidence line that was trying to record it.
        That is exactly what happened on the native run: two execution samples
        and three descendants were observed, and the write that should have
        recorded them threw instead.

        The map is deliberately NOT changed: it stays keyed by integer pid so
        every identity comparison downstream reads it exactly as before. Only
        the representation handed to the evidence writer is converted, and only
        at that boundary.

        Each record carries the pid and its exact creation ticks. The ticks stay
        a [long]: they are what later proves a pid has not been recycled, and a
        value that lost precision here would be a weaker claim than the one the
        observation actually made. Reading them through [string] keys would be
        fragile -- a hashtable's key order is not guaranteeable -- so the entries
        are read with GetEnumerator() and simply do not depend on it.

        The result is sorted by process id so two runs that observed the same
        processes produce the same array, and so a diff of two evidence files is
        readable.
    #>
    param(
        [Parameter(Mandatory = $true)][hashtable]$Lineage
    )
    $records = @()
    foreach ($entry in $Lineage.GetEnumerator()) {
        $records += [ordered]@{
            processId     = [int]$entry.Key
            creationTicks = $(if ($null -eq $entry.Value) { $null } else { [long]$entry.Value })
        }
    }
    # Sort-Object is stable for a single integer key, and the pid is unique by
    # construction (it is a hashtable key), so this is a total order.
    return @($records | Sort-Object -Property processId)
}

function Get-ObservedLineage {
    <#
    .SYNOPSIS
        The lineage seen in one snapshot: every descendant of the helper, and of
        anything already known to be one, with its creation ticks.

    .DESCRIPTION
        Returns a hashtable of pid -> creation ticks. Entries are merged INTO a
        running record and never removed: a process that exits is not forgotten,
        because a grandchild that outlives its parent is still this run's
        grandchild. The recorded creation time is what later proves a pid has not
        been recycled in the meantime.

        A process whose creation time cannot be read is not recorded, since the
        record could not later be trusted to identify it.
    #>
    param(
        [Parameter(Mandatory = $true)]$Snapshot,
        [Parameter(Mandatory = $true)][int]$HelperProcessId,
        [hashtable]$Known = $null
    )
    if ($null -eq $Known) { $Known = @{} }
    if (-not $Snapshot.Available) { return $Known }

    $parentOf = @{}
    $ticksOf = @{}
    foreach ($row in $Snapshot.Rows) {
        $parentOf[[int]$row.ProcessId] = [int]$row.ParentProcessId
        $created = $null
        if ($null -ne $row.CreationDate) {
            try { $created = ([datetime]$row.CreationDate).ToUniversalTime().Ticks } catch { $created = $null }
        }
        $ticksOf[[int]$row.ProcessId] = $created
    }

    # Iterate to a fixed point: a grandchild found in this pass can make a
    # great-grandchild attributable in the next. Bounded, because the process
    # table is finite and each pass can only add.
    $changed = $true
    $passes = 0
    while ($changed -and $passes -lt 32) {
        $changed = $false
        $passes++
        foreach ($row in $Snapshot.Rows) {
            $rowId = [int]$row.ProcessId
            if ($rowId -eq $HelperProcessId) { continue }
            if ($Known.ContainsKey($rowId)) { continue }

            $ticks = $ticksOf[$rowId]
            if ($null -eq $ticks) {
                # This process may be a descendant, but without its creation time
                # it cannot be re-identified later. Skipping it silently would let
                # an unidentifiable descendant pass as "nothing observed".
                if (@(Get-ProcessAncestry -ProcessId $rowId -ParentOf $parentOf) -contains $HelperProcessId) {
                    $unresolved = [pscustomobject]@{
                        processId = $rowId
                        reason    = 'a descendant was observed but its creation time is unreadable'
                    }
                    if ($null -eq $script:unresolvedLineage) {
                        $script:unresolvedLineage = $unresolved
                    }
                }
                continue
            }

            $isDescendant = $false
            $ancestry = @(Get-ProcessAncestry -ProcessId $rowId -ParentOf $parentOf)
            if ($ancestry -contains $HelperProcessId) {
                $isDescendant = $true
            }
            else {
                # The parent must be a KNOWN descendant that is PRESENT IN THIS
                # SNAPSHOT with the creation time it was recorded under. Comparing
                # the child's ticks against the parent's -- the previous form --
                # compares two different processes and never matched.
                $parentId = [int]$row.ParentProcessId
                if ($Known.ContainsKey($parentId) -and
                    $null -ne $Known[$parentId] -and
                    $ticksOf.ContainsKey($parentId) -and
                    $null -ne $ticksOf[$parentId] -and
                    [long]$ticksOf[$parentId] -eq [long]$Known[$parentId]) {
                    $isDescendant = $true
                }
            }
            if ($isDescendant) {
                $Known[$rowId] = $ticks
                $changed = $true
            }
        }
    }
    return $Known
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
$script:evidenceWriteFailures += Write-EvidenceOrReport -CampaignRoot $layout.Root -Stage 'startup-diagnostic' -Status 'helper-identity' -Data @{
    helperIdentity = $helperIdentity
}

# Bounded polling, not one blocking wait.
#
# WaitForExit(milliseconds) blocks this script for the helper's whole lifetime.
# By the time it returns, an intermediate launcher may have exited and been
# reaped, so the process table no longer connects the backend to the helper and
# the descendant becomes unattributable. Observing DURING execution is the only
# way to retain the relationship.
#
# The overall bound is unchanged: the loop ends at the same deadline the single
# wait used, and an expired deadline is still reported as a failure to return.
$executionStarted = Get-Date
$executionDeadline = $executionStarted.AddSeconds($wrapperBoundSeconds)
$observedLineage = @{}
$executionSamples = 0
$executionUnavailableSamples = 0
# Set when the retained lineage contains an entry whose creation time could not be
# read, which means a descendant may have been observed but cannot be re-identified.
$script:unresolvedLineage = $null
$helperReturned = $false

while ((Get-Date) -lt $executionDeadline) {
    # HasExited raises InvalidOperationException if the handle has been released.
    # That is not "still running": the helper is this script's own child and its
    # handle is only disposed at the end, so a throw here is a defect to surface,
    # not a state to guess at.
    try { $exitedNow = $process.HasExited }
    catch { $exitedNow = $false }
    if ($exitedNow) { $helperReturned = $true; break }

    $sample = Get-ObservationSnapshot
    $executionSamples++
    if ($sample.Available) {
        # Merged, never replaced: a process that exits between two samples keeps
        # its entry, which is what lets a grandchild outlive its launcher and
        # still be recognised as this run's.
        $observedLineage = Get-ObservedLineage -Snapshot $sample `
            -HelperProcessId ([int]$process.Id) -Known $observedLineage
    }
    else {
        $executionUnavailableSamples++
    }

    # A short poll, because the point is to see the intermediate launcher while it
    # exists. The remaining time is taken into account so the last poll cannot
    # overrun the bound.
    $remaining = [int](($executionDeadline - (Get-Date)).TotalMilliseconds)
    if ($remaining -le 0) { break }
    # Never sleep past the deadline, and never sleep a negative interval.
    Start-Sleep -Milliseconds ([Math]::Max(0, [Math]::Min(250, $remaining)))
}

if (-not $helperReturned) {
    # The deadline expired, or the loop ended exactly at it. One last check so a
    # helper that finished during the final poll is not misreported as hung.
    try { $helperReturned = $process.HasExited }
    catch { $helperReturned = $false }
}

Write-Observed ('execution observed over ' + $executionSamples + ' samples; ' +
    $observedLineage.Count + ' descendant(s) recorded while the helper ran')
if ($executionUnavailableSamples -gt 0) {
    Write-Observed ($executionUnavailableSamples + ' of ' + $executionSamples +
        ' execution samples could not enumerate the process table')
}
$script:evidenceWriteFailures += Write-EvidenceOrReport -CampaignRoot $layout.Root -Stage 'startup-diagnostic' -Status 'execution-observation' -Data @{
    wrapperBoundSeconds  = $wrapperBoundSeconds
    executionSamples     = $executionSamples
    unavailableSamples   = $executionUnavailableSamples
    observedLineage      = @(ConvertTo-EvidenceLineage -Lineage $observedLineage)
    observedLineageCount = $observedLineage.Count
    note                 = ('descendants recorded by pid and creation time while the ' +
        'helper was running, retained so a process that outlives its parent stays ' +
        'attributable. No signal authority is derived from this record.')
}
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
    $script:evidenceWriteFailures += Write-EvidenceOrReport -CampaignRoot $layout.Root -Stage 'startup-diagnostic' -Status 'wrapper-timeout' -Data @{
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
#   descendant  -- whatever the launcher started. Observed DURING execution, by
#                  pid and creation time, in $observedLineage. That record is what
#                  keeps a descendant attributable now that its parent is gone.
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
# EVERY piece of observation state is initialized before the first sample. A
# condition that throws on its very first call -- an unreadable process table, a
# malformed row -- otherwise leaves $script:lastObservation undefined, and under
# StrictMode the reporting path then throws on an unset variable. That converts a
# controlled "observation failed" into an unhandled exception, and buries the
# original cause behind a second, unrelated one. The initialized value is
# uncertainty, which is the honest answer for "no sample completed".
$script:lastObservation = [pscustomobject]@{
    State      = 'Unavailable'
    Detail     = 'the sustained observation produced no sample'
    Candidates = @()
}
$script:observationErrors = 0

$absenceWindowSeconds = 10
$sustained = Test-Sustained -DurationSeconds $absenceWindowSeconds `
    -Label 'no descendant attributable to this campaign' -PollMilliseconds 250 -Condition {
    try {
        $snapshot = Get-ObservationSnapshot
        $observation = Get-DescendantObservation -Snapshot $snapshot `
            -HelperProcessId ([int]$process.Id) `
            -BaselineIdentities $baselineIdentities `
            -RuntimePath $runtimePath -RuntimeSha256 $runtimeSha256 `
            -ObservedLineage $observedLineage

        # Unavailable and Incomplete are NOT held: the condition is "absence was
        # established", and neither state establishes it. They are retained so the
        # reason survives to the report.
        $state = [string]$observation.State
        $script:lastObservation = $observation
        return ($state -eq 'ConfirmedAbsent')
    }
    catch {
        # A predicate that throws is an observation that failed. It is recorded as
        # such and reported as not-held; it must never be read as absence, and it
        # must not escape as an exception either.
        $script:observationErrors++
        $script:lastObservation = [pscustomobject]@{
            State      = 'Unavailable'
            Detail     = ('the observation predicate threw: ' + $_.Exception.Message)
            Candidates = @()
        }
        return $false
    }
}

$descendantState = [string]$script:lastObservation.State
$descendantDetail = [string]$script:lastObservation.Detail
$descendantCandidates = @($script:lastObservation.Candidates)

# The Result OBJECT is not the answer; its Held property is.
# The verdict has THREE conditions, not one. The earlier form asked only "did
# the post-run window see nothing", which silently discarded  the execution-side
# coverage: a run whose live observation never once enumerated the process table,
# or never recorded a single descendant while the helper was demonstrably running,
# had no basis for calling the descendant cleanup verified -- and still reported
# success because the post-run window happened to be empty.
#
#   established  -- at least one live sample actually enumerated the table
#   complete     -- nothing attributed to this run is present now
#   resolved     -- no lineage was left unresolved
#
# "Zero usable samples" is the important one: a helper that exits between two
# polls leaves no live observation at all, and that is missing coverage rather
# than a clean result.
$executionEstablished = ($executionSamples -gt 0 -and
    ($executionSamples - $executionUnavailableSamples) -gt 0)
$executionComplete = ($executionUnavailableSamples -eq 0)
$lineageResolved = ($null -eq $script:unresolvedLineage)

# Having usable samples is NOT the same as having observed any descendant. A
# helper that never produced a launcher, or that finished before the backend could
# appear, yields success on every sample while capturing no lineage at all -- and
# "we sampled successfully" must not be reported as "we covered the descendants".
# This is a stated LIMITATION of the observation, not a verdict input: the run can
# still be clean, but only with the narrower claim that nothing was attributable.
$lineageCaptured = ($observedLineage.Count -gt 0)

$descendantAbsent = ([bool]$sustained.Held -and
    $descendantState -eq 'ConfirmedAbsent' -and
    $executionEstablished -and
    $executionComplete -and
    $lineageResolved)

Write-Observed ('execution coverage: ' + $executionSamples + ' sample(s), ' +
    $executionUnavailableSamples + ' unavailable')
if (-not $executionEstablished) {
    Write-Observed 'no usable live sample: descendant absence is UNVERIFIED, not established'
}
elseif (-not $executionComplete) {
    Write-Observed 'some live samples could not enumerate the process table: coverage is incomplete'
}
if (-not $lineageResolved) {
    Write-Observed ('the retained lineage has an unresolved entry: ' + $script:unresolvedLineage)
}
if (-not $lineageCaptured) {
    Write-Observed ('LIMITATION: no backend lineage was captured during execution; ' +
        'snapshot-based observation establishes only that no process was attributable ' +
        'to this helper, not that no descendant existed at any instant')
}
Write-Observed ('post-run observation: ' + $descendantState +
    ' (samples ' + $sustained.Samples + ', failures ' + $sustained.Failures + ')')
if ($sustained.FirstFailure) { Write-Observed ('first failing sample: ' + $sustained.FirstFailure) }
if ($descendantDetail) { Write-Observed $descendantDetail }

if ($descendantAbsent) {
    Write-Pass ('no descendant attributable to this campaign over ' + $absenceWindowSeconds + ' s')
    $script:evidenceWriteFailures += Write-EvidenceOrReport -CampaignRoot $layout.Root -Stage 'startup-diagnostic' -Status 'descendant-absent' -Data @{
        observationWindowSeconds = $absenceWindowSeconds
        samples                  = $sustained.Samples
        failures                 = $sustained.Failures
        state                    = $descendantState
        baselineProcessCount     = $baselineIdentities.Count
        helperIdentity           = $helperIdentity
        runtimePath              = $runtimePath
        observedLineage          = @(ConvertTo-EvidenceLineage -Lineage $observedLineage)
        observedLineageCount     = $observedLineage.Count
        observationErrors        = $script:observationErrors
        executionSamples         = $executionSamples
        executionUnavailable     = $executionUnavailableSamples
        executionEstablished     = $executionEstablished
        executionComplete        = $executionComplete
        lineageResolved          = $lineageResolved
        lineageCaptured          = $lineageCaptured
        observationLimitation    = $(if ($lineageCaptured) { $null } else {
            'no backend lineage was captured; absence means nothing was attributable from a snapshot, not that no descendant existed'
        })
    }
}
else {
    # NOT terminated. Terminating a process because its name, path or arguments
    # matched would be establishing authority from an observation, and
    # re-measuring a process immediately before signalling it only proves it is
    # itself. Both are defects this campaign already corrected elsewhere.
    Write-Fail ('descendant cleanup is UNVERIFIED (' + $descendantState + '); nothing was terminated')
    $script:evidenceWriteFailures += Write-EvidenceOrReport -CampaignRoot $layout.Root -Stage 'startup-diagnostic' -Status 'descendant-unverified' -Data @{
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
        observedLineage          = @(ConvertTo-EvidenceLineage -Lineage $observedLineage)
        observedLineageCount     = $observedLineage.Count
        observationErrors        = $script:observationErrors
        executionSamples         = $executionSamples
        executionUnavailable     = $executionUnavailableSamples
        executionEstablished     = $executionEstablished
        executionComplete        = $executionComplete
        lineageResolved          = $lineageResolved
        lineageCaptured          = $lineageCaptured
        observationLimitation    = $(if ($lineageCaptured) { $null } else {
            'no backend lineage was captured; absence means nothing was attributable from a snapshot, not that no descendant existed'
        })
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
    $script:evidenceWriteFailures += Write-EvidenceOrReport -CampaignRoot $layout.Root -Stage 'startup-diagnostic' `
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

# A campaign whose evidence could not be recorded did not pass, whatever it
# measured. The measurements above are still printed -- that is the whole point
# of writing evidence defensively -- but the exit status must not join a run that
# lost its record to a run that kept one.
if ($script:evidenceWriteFailures -gt 0) {
    Write-Host ''
    Write-Host ('  VERDICT: ' + $script:evidenceWriteFailures + ' evidence line(s) could not be written; ' +
        'the measurements above were taken but are not recorded.') -ForegroundColor Red
    Write-Host '  This campaign status is FAILED and must not be treated as evidence.' -ForegroundColor Red
    Write-Host ''
    exit 19
}

exit $exitCode
