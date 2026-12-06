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

$campaignRoot = New-CampaignRoot -Parent $CampaignParent -Label 'startup-diag'
$layout = Get-CampaignLayout -CampaignRoot $campaignRoot
Write-Note "disposable root  $($layout.Root)"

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

$arguments = @(
    $script:DiagnosticHelper
    '--python', $PythonExe
    '--expect-python', $ExpectedPythonVersion
    '--campaign-root', $layout.Root
    '--hello-timeout', [string]$HelloTimeoutSeconds
    '--terminate-timeout', [string]$TerminateTimeoutSeconds
)

$stdoutPath = Join-Path $layout.Evidence 'startup-diagnostic.stdout.txt'
$stderrPath = Join-Path $layout.Evidence 'startup-diagnostic.stderr.txt'
# The helper's own output is a classification and safe measurements; it never
# contains protocol material. Its stderr is captured rather than shown so a
# prerequisite message cannot be mistaken for backend output, and the captured
# files stay inside the campaign.
$process = Start-Process -FilePath $PythonExe -ArgumentList $arguments `
    -WorkingDirectory (Join-Path $script:RepoRoot 'backend') `
    -NoNewWindow -PassThru -Wait `
    -RedirectStandardOutput $stdoutPath -RedirectStandardError $stderrPath

$exitCode = 0
if ($null -ne $process) { $exitCode = [int]$process.ExitCode }

$report = @()
if (Test-Path -LiteralPath $stdoutPath -PathType Leaf) {
    $report = @(Get-Content -LiteralPath $stdoutPath)
}

Write-Banner 'Classification'
foreach ($line in $report) {
    $trimmed = ([string]$line).Trim()
    if ($trimmed.Length -gt 0) { Write-Note $trimmed }
}

# The helper's own exit code is the classification. It is echoed rather than
# reinterpreted, so there is one place that decides what a classification means.
if ($exitCode -eq 3) {
    Write-Fail 'a native prerequisite was not satisfied (see the report above)'
    Stop-Campaign -Message 'the diagnostic could not run' -Code 4
}
if ($exitCode -eq 11) {
    Write-Fail 'the backend could not be terminated within the bound; it may still be running'
    Stop-Campaign -Message 'cleanup did not complete' -Code 11
}

switch ($exitCode) {
    0 {
        Write-Pass 'a correctly authenticated channel.hello was received'
    }
    4 {
        Write-Observed 'a bounded pre-hello refusal was received, not a channel.hello'
        Write-Note 'this confirms the client misclassifies a refusal as a malformed frame;'
        Write-Note 'it does not establish the cause of the native startup failure'
    }
    5 { Write-Fail 'the frame did not authenticate under this session key' }
    6 { Write-Fail 'the hello did not echo this session challenge' }
    7 { Write-Fail 'the backend Python runtime is not the expected one' }
    8 { Write-Fail 'the first frame was not a conforming protocol frame' }
    9 { Write-Fail 'the first frame was incomplete' }
    default { Write-Fail 'the first frame was neither an authenticated hello nor a bounded refusal' }
}

Write-Host ''
Write-Host ("  campaign evidence: " + $stdoutPath) -ForegroundColor DarkGray
Write-Host ''
exit $exitCode
