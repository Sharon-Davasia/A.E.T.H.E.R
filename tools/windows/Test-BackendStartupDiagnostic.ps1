<#
.SYNOPSIS
    Bounded native diagnostic for the desktop/backend startup refusal.

.DESCRIPTION
    The native run showed a live desktop window, a 135168-byte isolated database,
    a consumption ledger, journal, receipt store, vault and vault-key directory,
    and NO backend readiness. The desktop reported
    "malformed backend protocol frame" and the review surface showed
    backend_unavailable.

    That message is a statement about framing. What the backend actually emits
    when a metadata-only gate refuses is a length-prefixed frame whose body is
    {"reason": "<token>"} -- well-formed framing, non-envelope content. So the
    reported message cannot by itself distinguish:

        * a bounded, reasoned refusal from the backend (pre-hello gate)
        * a genuine framing fault (bytes that are not a frame at all)
        * an authentication failure (envelope present, MAC or challenge wrong)
        * a version/runtime mismatch (envelope present and authentic, wrong values)

    This procedure attaches to a FRESH, DISPOSABLE metadata-only campaign root,
    writes a fresh ephemeral bootstrap to the real binary's stdin, and classifies
    the first thing that comes back. It changes no production behaviour.

    What it reports: an allowlisted classification token, the byte counts, the
    frame-bound verdict, and -- only for a refusal -- the reason token when that
    token matches ^[a-z][a-z0-9_.-]{0,63}$. Never raw protocol bytes, never keys,
    never bootstrap material, never vault contents, never arbitrary stderr, never
    host paths beyond the disposable root it created.

    What it does NOT do: it does not launch a model, activate Phase 3, pair
    VS Code, touch a real project, reuse the failed campaign, or modify
    application code.

.PARAMETER PythonExecutable
    Absolute path to the candidate-local interpreter. Must exist.

.PARAMETER DiagnosticRoot
    Parent directory for the disposable campaign root. Created fresh; the root
    itself is named AETHER-Phase2-MetadataOnly-DIAG-<timestamp>.

.PARAMETER TimeoutSeconds
    How long to wait for the first frame. Default 25.

.OUTPUTS
    One JSON object on stdout, plus human-readable lines. Exit 0 only when a
    classification was reached and it is one of the known kinds.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$PythonExecutable,
    [string]$DiagnosticRoot = (Join-Path $env:TEMP 'aether-diag'),
    [int]$TimeoutSeconds = 25
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version 2.0

# --------------------------------------------------------------------------
# Refusals that stop the diagnostic before it does anything
# --------------------------------------------------------------------------
if (-not (Test-Path -LiteralPath $PythonExecutable -PathType Leaf)) {
    Write-Host "  REFUSED: interpreter not found: $PythonExecutable" -ForegroundColor Red
    exit 2
}

# A metadata-only campaign must carry no mutation authority. This list is the
# same one the launch contract refuses; inheriting any of them would make the
# diagnostic a different experiment than the one it claims to run.
$conflicting = @('AETHER_ACCEPTANCE_MODE', 'AETHER_FIXTURE_DB', '_CONTROLLED_ENTRY')
foreach ($name in $conflicting) {
    if ([string]::IsNullOrWhiteSpace([string](Get-Item -LiteralPath "env:$name" -ErrorAction SilentlyContinue).Value)) { continue }
    Write-Host "  REFUSED: authority-bearing variable present: $name" -ForegroundColor Red
    exit 2
}

# --------------------------------------------------------------------------
# A fresh root. Never the failed campaign, never an existing one.
# --------------------------------------------------------------------------
if (-not (Test-Path -LiteralPath $DiagnosticRoot)) {
    [void](New-Item -ItemType Directory -Path $DiagnosticRoot -Force)
}
$stamp = (Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssZ')
$root = Join-Path $DiagnosticRoot ("AETHER-Phase2-MetadataOnly-DIAG-" + $stamp + "-" + $PID)
$storage = Join-Path $root 'storage'
[void](New-Item -ItemType Directory -Path $storage -Force)
if (@(Get-ChildItem -LiteralPath $storage -Force).Count -ne 0) {
    Write-Host '  REFUSED: the disposable storage directory is not empty' -ForegroundColor Red
    exit 2
}

$dbPath = Join-Path $storage 'app.sqlite3'

# --------------------------------------------------------------------------
# Fresh ephemeral bootstrap: MAGIC | 16B session | 32B key | 32B challenge |
# 32B gesture key. Generated here, used once, and never written to disk.
# --------------------------------------------------------------------------
$magic = [byte[]](0x41, 0x45, 0x54, 0x48, 0x52, 0x31, 0x00, 0x01)
$sessionBytes = New-Object 'byte[]' 16
$keyBytes = New-Object 'byte[]' 32
$challengeBytes = New-Object 'byte[]' 32
$gestureBytes = New-Object 'byte[]' 32
$rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
$rng.GetBytes($sessionBytes)
$rng.GetBytes($keyBytes)
$rng.GetBytes($challengeBytes)
$rng.GetBytes($gestureBytes)
$rng.Dispose()

$bootstrap = New-Object 'byte[]' ($magic.Length + 16 + 32 + 32 + 32)
[Array]::Copy($magic, 0, $bootstrap, 0, $magic.Length)
[Array]::Copy($sessionBytes, 0, $bootstrap, $magic.Length, 16)
[Array]::Copy($keyBytes, 0, $bootstrap, $magic.Length + 16, 32)
[Array]::Copy($challengeBytes, 0, $bootstrap, $magic.Length + 48, 32)
[Array]::Copy($gestureBytes, 0, $bootstrap, $magic.Length + 80, 32)

$metaOnlyEnv = 'AETHER_METADATA_ONLY_LAUNCH'
$appDbEnv = 'AETHER_APP_DB'

$startInfo = New-Object System.Diagnostics.ProcessStartInfo
$startInfo.FileName = $PythonExecutable
$startInfo.Arguments = '-P -I -B -u -m aether.channel.service'
$startInfo.WorkingDirectory = Split-Path -Parent (Split-Path -Parent $PythonExecutable)
$startInfo.UseShellExecute = $false
$startInfo.RedirectStandardInput = $true
$startInfo.RedirectStandardOutput = $true
$startInfo.RedirectStandardError = $true
$startInfo.CreateNoWindow = $true
$startInfo.EnvironmentVariables['PATH'] = $env:PATH
$startInfo.EnvironmentVariables[$metaOnlyEnv] = 'campaign'
$startInfo.EnvironmentVariables[$appDbEnv] = $dbPath

$classification = 'no-classification'
$frameBytes = 0
$withinBounds = $null
$reasonToken = $null
$stderrBytes = 0
$exitCode = $null

$process = $null
try {
    $process = [System.Diagnostics.Process]::Start($startInfo)

    # Write the bootstrap once, then close stdin so the child cannot block on it.
    $process.StandardInput.BaseStream.Write($bootstrap, 0, $bootstrap.Length)
    $process.StandardInput.BaseStream.Flush()
    $process.StandardInput.Close()

    # Read the first four bytes: the frame length. Nothing else is consumed from
    # stdout, so no protocol body is ever held longer than classification needs.
    $header = New-Object 'byte[]' 4
    $readTask = $process.StandardOutput.BaseStream.ReadAsync($header, 0, 4)
    if (-not $readTask.Wait([TimeSpan]::FromSeconds($TimeoutSeconds))) {
        $classification = 'no-frame-within-timeout'
    }
    elseif ($readTask.Result -lt 4) {
        $classification = 'stream-closed-before-header'
        $frameBytes = $readTask.Result
    }
    else {
        $frameBytes = 4
        # Big-endian length, matching the channel's framing.
        $declared = ([int]$header[0] -shl 24) -bor ([int]$header[1] -shl 16) -bor ([int]$header[2] -shl 8) -bor [int]$header[3]
        $withinBounds = ($declared -ge 2 -and $declared -le 65536)
        if (-not $withinBounds) {
            # The frame bound is a framing property, so this is a real framing fault.
            $classification = 'framing-fault-length-out-of-bounds'
        }
        else {
            $frameBytes = 4 + $declared
            $body = New-Object 'byte[]' $declared
            $offset = 0
            while ($offset -lt $declared) {
                $chunk = $process.StandardOutput.BaseStream.Read($body, $offset, $declared - $offset)
                if ($chunk -le 0) { break }
                $offset += $chunk
            }
            if ($offset -lt $declared) {
                $classification = 'truncated-frame'
            }
            else {
                $text = [System.Text.Encoding]::UTF8.GetString($body)
                $parsed = $null
                try { $parsed = $text | ConvertFrom-Json } catch { $parsed = $null }
                if ($null -eq $parsed) {
                    # Well-framed, but not JSON: the child wrote something to
                    # stdout that is not a protocol message.
                    $classification = 'framing-fault-not-json'
                }
                elseif ($null -eq $parsed.PSObject.Properties['kind']) {
                    # A JSON object with no envelope fields. This is the
                    # pre-hello refusal path, and it is NOT a framing fault.
                    $classification = 'bounded-refusal-pre-hello'
                    if ($null -ne $parsed.PSObject.Properties['reason']) {
                        $candidateReason = [string]$parsed.reason
                        if ($candidateReason -match '^[a-z][a-z0-9_.-]{0,63}$') {
                            $reasonToken = $candidateReason
                        }
                        else {
                            $reasonToken = 'reason-token-not-allowlisted'
                        }
                    }
                }
                elseif ([string]$parsed.kind -eq 'channel.hello') {
                    # An envelope arrived. Whether it authenticates is decided by
                    # the MAC; this diagnostic does not hold the key, so it
                    # reports presence only and does not claim verification.
                    $classification = 'authenticated-shaped-hello-present-unverified'
                }
                else {
                    $classification = 'envelope-of-unexpected-kind'
                }
            }
        }
    }

    # Drain stderr as a byte count only. Its content may carry host context and
    # is deliberately never surfaced.
    $stderrBytes = 0
    if (-not $process.HasExited -or $process.StandardError.Peek() -ge 0) {
        $stderrTask = $process.StandardError.BaseStream.ReadAsync((New-Object 'byte[]' 4096), 0, 4096)
        if ($stderrTask.Wait([TimeSpan]::FromSeconds(2))) { $stderrBytes = $stderrTask.Result }
    }

    if ($process.WaitForExit(5000)) { $exitCode = $process.ExitCode }
}
catch {
    $classification = 'diagnostic-error'
}
finally {
    # Bounded child cleanup: the process this script started, by object.
    if ($null -ne $process) {
        try {
            if (-not $process.HasExited) {
                $process.Kill()
                [void]$process.WaitForExit(10000)
            }
        }
        catch { }
        $process.Dispose()
    }
    # Zero the bootstrap material: it was never written anywhere.
    [Array]::Clear($bootstrap, 0, $bootstrap.Length)
    [Array]::Clear($keyBytes, 0, $keyBytes.Length)
    [Array]::Clear($challengeBytes, 0, $challengeBytes.Length)
    [Array]::Clear($gestureBytes, 0, $gestureBytes.Length)
}

# --------------------------------------------------------------------------
# Report. Allowlisted classification only; no raw protocol data.
# --------------------------------------------------------------------------
$report = [ordered]@{
    schema          = 'wp03-backend-startup-diagnostic/1'
    classification  = $classification
    frameBytes      = $frameBytes
    withinBounds    = $withinBounds
    reasonToken     = $reasonToken
    stderrBytes     = $stderrBytes
    childExitCode   = $exitCode
    disposableRoot  = $root
}
$report | ConvertTo-Json -Compress | Write-Output

Write-Host ''
Write-Host ("  classification : " + $classification) -ForegroundColor Cyan
if ($null -ne $reasonToken) {
    Write-Host ("  reason token   : " + $reasonToken) -ForegroundColor Cyan
}
Write-Host ("  framing bounds : " + $(if ($null -eq $withinBounds) { 'not reached' } else { [string]$withinBounds })) -ForegroundColor DarkGray
Write-Host ("  disposable root: " + $root) -ForegroundColor DarkGray
Write-Host ''
Write-Host '  A bounded-refusal-pre-hello result means the backend said WHY it refused' -ForegroundColor Yellow
Write-Host '  and the desktop reported it as a malformed frame. That is the defect.' -ForegroundColor Yellow

switch ($classification) {
    'bounded-refusal-pre-hello' { exit 0 }
    'authenticated-shaped-hello-present-unverified' { exit 0 }
    'framing-fault-length-out-of-bounds' { exit 3 }
    'framing-fault-not-json' { exit 3 }
    'truncated-frame' { exit 3 }
    'no-frame-within-timeout' { exit 4 }
    'stream-closed-before-header' { exit 4 }
    default { exit 5 }
}
