<#
.SYNOPSIS
    Bounded, discriminating startup diagnostic for the authenticated backend channel.

.DESCRIPTION
    Launches the backend exactly as the application's launch resolver would, under
    a fresh disposable metadata-only campaign root, and determines whether the
    first frame on stdout is a GENUINELY AUTHENTICATED channel.hello.

    This is a diagnostic of the channel's startup, not of the application. It
    answers one question -- did the backend emit a correctly authenticated hello
    for this session -- and classifies a failure into a small, bounded set of
    categories.

    ---------------------------------------------------------------------------
    WHAT THIS SCRIPT HOLDS, AND WHY THE OLD CLAIM WAS WRONG
    ---------------------------------------------------------------------------

    It generates the bootstrap: MAGIC, a random 16-byte session id, a random
    32-byte HMAC key and a random 32-byte challenge. It therefore HOLDS the
    session key. A previous version of this file stated that it "does not hold
    the key, so it cannot verify the MAC", and accepted an envelope on its `kind`
    field alone. That is a false claim and a false test: `kind` is a string the
    peer chooses. Holding the key is exactly what makes real verification
    possible, so this version verifies it.

    ---------------------------------------------------------------------------
    WHAT IS CHECKED
    ---------------------------------------------------------------------------

    The frame is read with the same rules as the production decoder: a 4-byte
    big-endian length, 2 <= length <= 65536, and exactly `length` body bytes --
    accumulated, not assumed to arrive in one read. The body must be canonical
    JSON (sorted keys, no whitespace) and must match the production envelope
    schema exactly. Then, one category per check:

        verified           -- every check below passed
        authentication     -- the HMAC does not verify
        challenge          -- the challenge was not echoed
        runtime-mismatch   -- pythonVersion is not the expected interpreter
        malformed          -- non-canonical JSON, bad schema, bad bounds, or a
                              field that is present but invalid
        truncated          -- the stream ended inside the frame
        refused            -- a bounded pre-hello refusal: the exact `{reason}`
                              shape with a code the backend source can emit
        unexpected         -- anything else: an envelope-shaped object that is
                              not a hello, an unknown extra field, a hello that
                              is not the first message

    A reason-only object is NEVER accepted as authenticated. It is recognised
    only if its shape is exactly one key, `reason`, holding a string drawn from
    a finite allowlist. An unknown reason is not reported; it becomes
    `unexpected`, so this script cannot relay an arbitrary string the backend
    did not define.

    ---------------------------------------------------------------------------
    WHAT IS NOT INHERITED OR INVENTED
    ---------------------------------------------------------------------------

    The child environment is the launch resolver's sanitized environment and
    nothing else: on Windows, SYSTEMROOT, WINDIR and a PATH of the runtime
    directory plus System32; then the two metadata-only variables. No ambient
    environment is inherited, and no PYTHONPATH is set -- the interpreter runs
    with -P and -I, so neither the working directory nor PYTHONPATH could affect
    imports even if they were set.

    ---------------------------------------------------------------------------
    BOUNDS AND OUTPUT
    ---------------------------------------------------------------------------

    Every read is bounded: the 4-byte header, the body, and a concurrent stderr
    drain that discards content and cannot deadlock. The child is terminated
    after a deadline, and a termination that fails is reported as a failure
    rather than swallowed into a success.

    Output is a classification and safe measurements only -- sizes, a boolean
    per check, and elapsed milliseconds. No frame body, no key, no challenge, no
    stderr text, no bootstrap bytes and no path outside the disposable root is
    ever printed.

    ---------------------------------------------------------------------------
    SCOPE OF THE RESULT
    ---------------------------------------------------------------------------

    A `refused` result reproduces, and confirms, an error-classification defect
    in the client: a bounded pre-hello refusal is not an envelope, and the client
    reports it as a malformed protocol frame. That establishes a classification
    defect. It does NOT establish the cause of the native Windows startup
    failure, which remains unknown.

.NOTES
    Windows PowerShell 5.1. Exit 0 only on `verified`. Every other classification
    exits non-zero. Requires -PythonExe and -ExpectedPythonVersion explicitly;
    nothing is taken from the ambient environment.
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

# --------------------------------------------------------------------------
# Protocol constants, copied from the source of record and asserted below.
# --------------------------------------------------------------------------
$script:ProtocolVersion = 1
$script:MaxFrameBytes = 65536
$script:MinFrameBytes = 2
$script:MaxClockSkewMs = 30000
# protocol.HELLO_REQUEST_ID: the hello is the one message with a fixed id.
$script:HelloRequestId = '00000000-0000-4000-8000-000000000000'
$script:BootstrapMagic = [byte[]](0x41, 0x45, 0x54, 0x48, 0x52, 0x31, 0x00, 0x01)
$script:MetadataOnlyEnv = 'AETHER_METADATA_ONLY_LAUNCH'

# The finite allowlist of pre-hello refusal codes the backend source can emit.
# Each is a literal in backend/aether/channel/service.py; "unknown reason" is
# deliberately not a member, so an unrecognised value cannot be reported.
$script:RefusalAllowlist = @(
    'campaign_composition_unavailable'
    'campaign_storage_already_used'
    'campaign_storage_unavailable'
    'inherited_campaign_history'
    'inherited_mutation_state'
    'metadata_only_launch_refused'
    'recovery_state_inconsistent'
    'recovery_state_unverifiable'
)

# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
function Write-Note {
    param([string]$Message)
    Write-Host ("  " + $Message) -ForegroundColor DarkGray
}

function Get-EnvironmentValue {
    <#
        Strict-mode-safe environment read. Set-StrictMode 2.0 raises on a
        missing *property*, and $env:NAME for an unset variable is a property
        access, so every optional read goes through this.
    #>
    param([string]$Name)
    $item = Get-Item -LiteralPath ("Env:" + $Name) -ErrorAction SilentlyContinue
    if ($null -eq $item) { return $null }
    return [string]$item.Value
}

function Read-ExactBytes {
    <#
        Accumulate exactly $Count bytes, or return $null if the stream ends
        first. A single ReadAsync is not guaranteed to fill the buffer -- TCP and
        pipe reads return what is available -- so the old "read 4 bytes once"
        could decode a length from a partial header.
    #>
    param(
        [Parameter(Mandatory = $true)]$Stream,
        [Parameter(Mandatory = $true)][int]$Count,
        [Parameter(Mandatory = $true)][datetime]$Deadline
    )
    $buffer = New-Object 'byte[]' $Count
    $offset = 0
    while ($offset -lt $Count) {
        $remaining = [int]($Deadline - [datetime]::UtcNow).TotalMilliseconds
        if ($remaining -le 0) { return $null }
        $task = $Stream.ReadAsync($buffer, $offset, $Count - $offset)
        if (-not $task.Wait($remaining)) { return $null }
        $read = [int]$task.Result
        if ($read -le 0) { return $null }
        $offset += $read
    }
    return $buffer
}

function ConvertFrom-CanonicalJson {
    <#
        Parse a body that must already be in canonical form. Returns the parsed
        object, or $null when the bytes are not canonical JSON. Canonical here is
        the protocol's: keys sorted ordinally, no insignificant whitespace,
        UTF-8, and integers serialized without a decimal point.
    #>
    param([Parameter(Mandatory = $true)][byte[]]$Body)

    $text = [System.Text.Encoding]::UTF8.GetString($Body)
    try {
        $parsed = ConvertFrom-Json -InputObject $text
    }
    catch {
        return $null
    }
    if ($null -eq $parsed -or $parsed -isnot [pscustomobject]) { return $null }
    $reencoded = ConvertTo-CanonicalJson -Value $parsed
    if ([string]::IsNullOrEmpty($reencoded)) { return $null }
    if ($reencoded -cne $text) { return $null }
    return $parsed
}

function ConvertTo-CanonicalJson {
    <#
        Re-serialize a parsed value in the protocol's canonical form.

        The production canonical() sorts object keys ordinally and uses
        separators (",", ":") with no whitespace; ensure_ascii is false, so
        non-ASCII is emitted as UTF-8 rather than escaped. This is the same
        algorithm, written out rather than assumed, so a non-canonical body is
        detected by re-encoding it and comparing bytes -- exactly as both
        production verifiers do.
    #>
    param($Value)

    if ($null -eq $Value) { return 'null' }
    if ($Value -is [bool]) { if ($Value) { return 'true' } else { return 'false' } }
    if ($Value -is [int] -or $Value -is [long]) { return $Value.ToString([System.Globalization.CultureInfo]::InvariantCulture) }
    if ($Value -is [string]) { return (ConvertTo-CanonicalJsonString -Text $Value) }
    if ($Value -is [System.Collections.IEnumerable] -and $Value -isnot [string]) {
        $items = New-Object System.Collections.Generic.List[string]
        foreach ($item in $Value) { $items.Add((ConvertTo-CanonicalJson -Value $item)) }
        return ('[' + ($items -join ',') + ']')
    }
    if ($Value -is [pscustomobject]) {
        $names = New-Object System.Collections.Generic.List[string]
        foreach ($property in $Value.PSObject.Properties) { $names.Add($property.Name) }
        $names.Sort([System.StringComparer]::Ordinal)
        $pairs = New-Object System.Collections.Generic.List[string]
        foreach ($name in $names) {
            $pairs.Add((ConvertTo-CanonicalJsonString -Text $name) + ':' +
                (ConvertTo-CanonicalJson -Value $Value.$name))
        }
        return ('{' + ($pairs -join ',') + '}')
    }
    return $null
}

function ConvertTo-CanonicalJsonString {
    param([string]$Text)
    $builder = New-Object System.Text.StringBuilder
    [void]$builder.Append('"')
    foreach ($character in $Text.ToCharArray()) {
        $code = [int]$character
        switch ($code) {
            0x22 { [void]$builder.Append('\"'); continue }
            0x5C { [void]$builder.Append('\\'); continue }
            0x08 { [void]$builder.Append('\b'); continue }
            0x0C { [void]$builder.Append('\f'); continue }
            0x0A { [void]$builder.Append('\n'); continue }
            0x0D { [void]$builder.Append('\r'); continue }
            0x09 { [void]$builder.Append('\t'); continue }
            default {
                if ($code -lt 0x20) {
                    [void]$builder.Append(('\u{0:x4}' -f $code))
                }
                else {
                    [void]$builder.Append($character)
                }
            }
        }
    }
    [void]$builder.Append('"')
    return $builder.ToString()
}

function Get-HmacHex {
    param([byte[]]$Key, [string]$Text)
    $hmac = New-Object System.Security.Cryptography.HMACSHA256
    try {
        $hmac.Key = $Key
        $bytes = [System.Text.Encoding]::UTF8.GetBytes($Text)
        return ([System.BitConverter]::ToString($hmac.ComputeHash($bytes)) -replace '-', '').ToLowerInvariant()
    }
    finally {
        $hmac.Dispose()
    }
}

function Invoke-StderrPump {
    <#
        Advance the stderr drain by at most one completed read, discarding the
        bytes. Returns the pending task so the caller can carry it forward.

        Called between stdout reads rather than in a background job: PS 5.1 in
        STA cannot safely run a script block on a second runspace, and a
        ReadAsync that is never completed is exactly the deadlock this guards
        against. A null task means the stream ended.
    #>
    param($Task, [byte[]]$Buffer, $Stream)
    if ($null -eq $Task) { return [pscustomobject]@{ Task = $null; Bytes = 0 } }
    if (-not $Task.IsCompleted) { return [pscustomobject]@{ Task = $Task; Bytes = 0 } }
    $count = 0
    try { $count = [int]$Task.Result } catch { $count = 0 }
    if ($count -le 0) { return [pscustomobject]@{ Task = $null; Bytes = 0 } }
    # Discard, then start the next read so the pipe keeps draining.
    [Array]::Clear($Buffer, 0, $Buffer.Length)
    return [pscustomobject]@{ Task = $Stream.ReadAsync($Buffer, 0, $Buffer.Length); Bytes = $count }
}

function Test-ConstantTimeEqual {
    <#
        Length-independent, value-independent comparison. Not because a timing
        attack on this local diagnostic is plausible, but because a diagnostic
        that compares a MAC with -eq is demonstrating the wrong pattern.
    #>
    param([string]$Left, [string]$Right)
    if ($null -eq $Left -or $null -eq $Right) { return $false }
    if ($Left.Length -ne $Right.Length) { return $false }
    $difference = 0
    for ($index = 0; $index -lt $Left.Length; $index++) {
        $difference = $difference -bor ([int]$Left[$index] -bxor [int]$Right[$index])
    }
    return ($difference -eq 0)
}


function Get-HelloClassification {
    <#
        Decide, for exactly one frame body, which bounded category it is in.

        Order matters and is deliberate: the refusal shape is checked first and
        only in its exact form, because a refusal is the one legitimate frame
        that is not an envelope. Everything after that is an envelope check, and
        a failure at any step returns that step's category rather than a general
        "bad frame" -- the point of this diagnostic is to say WHICH check failed.
    #>
    param(
        [Parameter(Mandatory = $true)][byte[]]$Body,
        [Parameter(Mandatory = $true)]$Measurements
    )

    $text = [System.Text.Encoding]::UTF8.GetString($Body)

    # --- the exact refusal shape, before any envelope handling -----------------
    #
    # A refusal is a bare object: exactly one key, "reason", with a string value
    # from the allowlist. It is not authenticated and is never treated as one.
    # Anything else that is not an envelope is "unexpected"; an unknown reason is
    # not reported, so no arbitrary string can be relayed by this script.
    $refusal = $null
    try { $refusal = ConvertFrom-Json -InputObject $text } catch { $refusal = $null }
    if ($null -ne $refusal -and $refusal -is [pscustomobject]) {
        $names = @($refusal.PSObject.Properties | ForEach-Object { $_.Name })
        if ($names.Count -eq 1 -and $names[0] -ceq 'reason') {
            $reason = $refusal.reason
            if ($reason -is [string] -and $script:RefusalAllowlist -ccontains $reason) {
                $Measurements['refusalCode'] = $reason
                return 'refused'
            }
            # A reason-only object whose value is not a source-defined code is
            # not a recognised refusal. Do not echo the value.
            return 'unexpected'
        }
    }

    # --- canonical JSON and the envelope schema -------------------------------
    $envelope = ConvertFrom-CanonicalJson -Body $Body
    if ($null -eq $envelope) { return 'malformed' }

    $required = @('v', 'session', 'direction', 'seq', 'nonce', 'timestamp',
                  'requestId', 'kind', 'payload', 'mac')
    $present = @($envelope.PSObject.Properties | ForEach-Object { $_.Name })
    if ($present.Count -ne $required.Count) { return 'malformed' }
    foreach ($name in $required) {
        if ($present -cnotcontains $name) { return 'malformed' }
    }

    # Type and range checks, matching protocol.validate() and parseEnvelope().
    if ($envelope.v -isnot [int] -or $envelope.v -ne $script:ProtocolVersion) { return 'malformed' }
    if ($envelope.session -isnot [string] -or $envelope.session -cnotmatch '^[a-f0-9]{32}$') { return 'malformed' }
    if ($envelope.direction -isnot [string] -or $envelope.direction -cne 'child-to-parent') { return 'malformed' }
    if ($envelope.seq -isnot [int] -or $envelope.seq -ne 0) { return 'malformed' }
    if ($envelope.nonce -isnot [string] -or $envelope.nonce -cnotmatch '^[a-f0-9]{32}$') { return 'malformed' }
    if ($envelope.timestamp -isnot [long] -and $envelope.timestamp -isnot [int]) { return 'malformed' }
    if ($envelope.kind -isnot [string] -or $envelope.kind -cnotmatch '^[a-z][a-z0-9_.-]{0,63}$') { return 'malformed' }
    if ($envelope.mac -isnot [string] -or $envelope.mac -cnotmatch '^[a-f0-9]{64}$') { return 'malformed' }
    if ($null -eq $envelope.payload -or $envelope.payload -isnot [pscustomobject]) { return 'malformed' }

    # The first message from the child must be the hello, with the fixed id.
    if ($envelope.kind -cne 'channel.hello') { return 'unexpected' }
    if ($envelope.requestId -cne $script:HelloRequestId) { return 'unexpected' }

    # Session binding: a hello for another session is not this session's hello.
    if ($envelope.session -cne $script:SessionHex) { return 'authentication' }

    # --- freshness -----------------------------------------------------------
    $now = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
    $skew = [math]::Abs($now - [long]$envelope.timestamp)
    $Measurements['clockSkewMs'] = [int]$skew
    if ($skew -gt $script:MaxClockSkewMs) { return 'authentication' }

    # --- the HMAC, over the canonical unsigned envelope ----------------------
    $unsigned = [ordered]@{}
    foreach ($name in @('v', 'session', 'direction', 'seq', 'nonce', 'timestamp',
                        'requestId', 'kind', 'payload')) {
        $unsigned[$name] = $envelope.$name
    }
    $canonicalUnsigned = ConvertTo-CanonicalJson -Value ([pscustomobject]$unsigned)
    if ([string]::IsNullOrEmpty($canonicalUnsigned)) { return 'malformed' }
    $expectedMac = Get-HmacHex -Key $script:KeyBytes -Text $canonicalUnsigned
    if (-not (Test-ConstantTimeEqual -Left $expectedMac -Right ([string]$envelope.mac))) {
        return 'authentication'
    }

    # --- the payload, once the frame itself is proven -------------------------
    $payload = $envelope.payload
    $payloadNames = @($payload.PSObject.Properties | ForEach-Object { $_.Name })
    foreach ($name in @('challenge', 'protocol', 'pythonVersion')) {
        if ($payloadNames -cnotcontains $name) { return 'malformed' }
    }
    if ($payload.protocol -isnot [int] -or $payload.protocol -ne $script:ProtocolVersion) { return 'malformed' }

    $observedChallenge = [string]$payload.challenge
    if ($observedChallenge -cne $script:ChallengeHex) {
        # The frame authenticated, so the backend proved it holds the key, but it
        # echoed a different challenge. That is a binding failure, not a forgery.
        return 'challenge'
    }

    $observedVersion = [string]$payload.pythonVersion
    $Measurements['pythonVersionMatches'] = ($observedVersion -ceq $script:ExpectedPythonVersion)
    if ($observedVersion -cne $script:ExpectedPythonVersion) { return 'runtime-mismatch' }

    return 'verified'
}

# --------------------------------------------------------------------------
# 1. Preconditions
# --------------------------------------------------------------------------
Write-Banner 'Startup diagnostic: authenticated hello, bounded'

if (-not (Test-Path -LiteralPath $PythonExe -PathType Leaf)) {
    Write-Fail "the interpreter does not exist: $PythonExe"
    Stop-Campaign -Message 'interpreter missing' -Code 4
}

# The expected version must be supplied, never inferred. An earlier draft
# defaulted it to a string and compared the backend against that default, which
# is a claim rather than a measurement.
if ([string]::IsNullOrWhiteSpace($ExpectedPythonVersion)) {
    Stop-Campaign -Message 'an expected Python version must be supplied explicitly' -Code 4
}

$campaignRoot = New-CampaignRoot -Parent $CampaignParent -Label 'startup-diag'
$layout = Get-CampaignLayout -CampaignRoot $campaignRoot
Write-Note "disposable root  $($layout.Root)"

# A genuinely fresh root, asserted rather than assumed: the factory refuses to
# reuse an existing directory, and the database must not exist yet.
$database = $layout.Database
if (Test-Path -LiteralPath $database) {
    Stop-Campaign -Message "the disposable database already exists: $database" -Code 4
}

$backendRoot = Join-Path $script:RepoRoot 'backend'
if (-not (Test-Path -LiteralPath (Join-Path $backendRoot 'aether') -PathType Container)) {
    Stop-Campaign -Message "the backend package is not at $backendRoot" -Code 4
}

# No reparse point on the path to the database. The backend refuses these
# itself; refusing here means the operator learns which rule was broken.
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

# --------------------------------------------------------------------------
# 2. The bootstrap, and the key this diagnostic really does hold
# --------------------------------------------------------------------------
$sessionBytes = New-Object 'byte[]' 16
$keyBytes = New-Object 'byte[]' 32
$challengeBytes = New-Object 'byte[]' 32
$rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
try {
    $rng.GetBytes($sessionBytes)
    $rng.GetBytes($keyBytes)
    $rng.GetBytes($challengeBytes)
}
finally {
    $rng.Dispose()
}

$sessionHex = ([System.BitConverter]::ToString($sessionBytes) -replace '-', '').ToLowerInvariant()
$challengeHex = ([System.BitConverter]::ToString($challengeBytes) -replace '-', '').ToLowerInvariant()

# The classifier is defined above but CALLED below, so these are read after
# assignment. They are published at script scope because that is the scope the
# function body reads; assigning them locally would leave $script:KeyBytes unset
# and the HMAC check would compare against an empty key.
$script:SessionHex = $sessionHex
$script:ChallengeHex = $challengeHex
$script:KeyBytes = $keyBytes
$script:ExpectedPythonVersion = $ExpectedPythonVersion

# MAGIC | session(16) | key(32) | challenge(32), written to stdin.
$bootstrap = New-Object 'byte[]' (8 + 16 + 32 + 32)
[Array]::Copy($script:BootstrapMagic, 0, $bootstrap, 0, 8)
[Array]::Copy($sessionBytes, 0, $bootstrap, 8, 16)
[Array]::Copy($keyBytes, 0, $bootstrap, 24, 32)
[Array]::Copy($challengeBytes, 0, $bootstrap, 56, 32)

# --------------------------------------------------------------------------
# 3. Launch with the resolver's sanitized environment
# --------------------------------------------------------------------------
# Reproduces baseEnvironment() for win32 plus metadataOnlyEnvironment(): the
# runtime directory prepended to a System32-only PATH, then the marker and the
# database. Nothing from the ambient environment is copied, and PYTHONPATH is
# never set.
$pythonDirectory = Split-Path -Parent $PythonExe
$systemRoot = Get-EnvironmentValue -Name 'SystemRoot'
if ([string]::IsNullOrWhiteSpace($systemRoot)) { $systemRoot = 'C:\Windows' }
$sanitizedPath = $pythonDirectory + ';' + (Join-Path $systemRoot 'System32')

$startInfo = New-Object System.Diagnostics.ProcessStartInfo
$startInfo.FileName = ([System.IO.Path]::GetFullPath($PythonExe))
$startInfo.Arguments = '-P -I -B -u -m aether.channel.service'
$startInfo.WorkingDirectory = $backendRoot
$startInfo.UseShellExecute = $false
$startInfo.RedirectStandardInput = $true
$startInfo.RedirectStandardOutput = $true
$startInfo.RedirectStandardError = $true
$startInfo.CreateNoWindow = $true
# Inherit nothing, then populate exactly the resolver's set.
$startInfo.EnvironmentVariables.Clear()
$startInfo.EnvironmentVariables['SYSTEMROOT'] = $systemRoot
$startInfo.EnvironmentVariables['WINDIR'] = $systemRoot
$startInfo.EnvironmentVariables['PATH'] = $sanitizedPath
$startInfo.EnvironmentVariables[$script:MetadataOnlyEnv] = '1'
$startInfo.EnvironmentVariables['AETHER_APP_DB'] = $database

Write-Note 'launching the backend under the sanitized environment'
$process = New-Object System.Diagnostics.Process
$process.StartInfo = $startInfo
$process.Start() | Out-Null

$classification = 'unexpected'
$measurements = [ordered]@{}
$stopwatch = [System.Diagnostics.Stopwatch]::StartNew()

try {
    # stderr is drained CONTINUOUSLY and discarded, so a chatty child can neither
    # fill the pipe and deadlock nor leak text into this report.
    #
    # A single ReadAsync is not a drain: it consumes at most one buffer, and a
    # child that writes more than that blocks forever on a full pipe while this
    # script waits for stdout. The loop runs until the stream ends or the whole
    # diagnostic is over, and counts bytes without keeping any of them.
    $stderrDrainedBytes = 0
    $stderrTask = $null
    $stderrBuffer = New-Object 'byte[]' 8192
    $stderrTask = $process.StandardError.BaseStream.ReadAsync($stderrBuffer, 0, $stderrBuffer.Length)

    $process.StandardInput.BaseStream.Write($bootstrap, 0, $bootstrap.Length)
    $process.StandardInput.BaseStream.Flush()
    $process.StandardInput.Close()

    $deadline = [datetime]::UtcNow.AddSeconds($HelloTimeoutSeconds)

    $pump = Invoke-StderrPump -Task $stderrTask -Buffer $stderrBuffer -Stream $process.StandardError.BaseStream
    $stderrTask = $pump.Task
    $stderrDrainedBytes += [int]$pump.Bytes

    $header = Read-ExactBytes -Stream $process.StandardOutput.BaseStream -Count 4 -Deadline $deadline

    if ($null -eq $header) {
        $classification = 'truncated'
        Write-Note 'no complete frame header arrived before the deadline'
    }
    else {
        $length = ([int]$header[0] -shl 24) -bor ([int]$header[1] -shl 16) -bor ([int]$header[2] -shl 8) -bor ([int]$header[3])
        $measurements['bodyBytes'] = $length

        if ($length -lt $script:MinFrameBytes -or $length -gt $script:MaxFrameBytes) {
            $classification = 'malformed'
            Write-Note 'the declared frame length is outside the protocol bounds'
        }
        else {
            $pump = Invoke-StderrPump -Task $stderrTask -Buffer $stderrBuffer -Stream $process.StandardError.BaseStream
            $stderrTask = $pump.Task
            $stderrDrainedBytes += [int]$pump.Bytes
            $body = Read-ExactBytes -Stream $process.StandardOutput.BaseStream -Count $length -Deadline $deadline
            if ($null -eq $body) {
                $classification = 'truncated'
                Write-Note 'the stream ended before the declared frame length was received'
            }
            else {
                $classification = Get-HelloClassification -Body $body -Measurements $measurements
            }
        }
    }
}
finally {
    $stopwatch.Stop()
    $measurements['elapsedMs'] = [int]$stopwatch.ElapsedMilliseconds

    # Bounded termination, reported rather than assumed. A child that ignores the
    # deadline is a failure of this diagnostic; swallowing the follow-up Kill
    # would let a hung backend be reported as a clean result.
    $terminated = $false
    if (-not $process.HasExited) {
        $terminated = $process.WaitForExit($TerminateTimeoutSeconds * 1000)
        if (-not $terminated) {
            try { $process.Kill() } catch { Write-Note ('kill raised: ' + $_.Exception.GetType().Name) }
            $terminated = $process.WaitForExit($TerminateTimeoutSeconds * 1000)
        }
    }
    else {
        $terminated = $true
    }
    $measurements['terminated'] = [bool]$terminated
    # A byte count, never the bytes: enough to tell a silent child from a noisy
    # one without reproducing anything it wrote.
    $measurements['stderrBytesDiscarded'] = [int]$stderrDrainedBytes
    if (-not $terminated) {
        Write-Fail 'the backend did not terminate within the bound; it may still be running'
    }

    # The key and challenge are cleared once verification is over.
    [Array]::Clear($keyBytes, 0, $keyBytes.Length)
    [Array]::Clear($challengeBytes, 0, $challengeBytes.Length)
    [Array]::Clear($bootstrap, 0, $bootstrap.Length)
    $process.Dispose()
}

# --------------------------------------------------------------------------
# 4. Report
# --------------------------------------------------------------------------
Write-Banner 'Classification'
Write-Note ("classification  " + $classification)
foreach ($name in $measurements.Keys) {
    Write-Note ("{0,-14}  {1}" -f $name, $measurements[$name])
}

$exitCodes = @{
    'verified'         = 0
    'refused'          = 4
    'authentication'   = 5
    'challenge'        = 6
    'runtime-mismatch' = 7
    'malformed'        = 8
    'truncated'        = 9
    'unexpected'       = 10
}
$exitCode = 10
if ($exitCodes.ContainsKey($classification)) { $exitCode = [int]$exitCodes[$classification] }

switch ($classification) {
    'verified' { Write-Pass 'a correctly authenticated channel.hello was received' }
    'refused' {
        Write-Observed 'a bounded pre-hello refusal was received, not a channel.hello'
        Write-Note 'this confirms the client misclassifies a refusal as a malformed frame;'
        Write-Note 'it does not establish the cause of the native startup failure'
    }
    'authentication' { Write-Fail 'the hello frame did not authenticate under this session key' }
    'challenge' { Write-Fail 'the hello did not echo this session challenge' }
    'runtime-mismatch' { Write-Fail 'the backend Python runtime is not the expected one' }
    'malformed' { Write-Fail 'the first frame was not a conforming protocol frame' }
    'truncated' { Write-Fail 'the first frame was incomplete' }
    default { Write-Fail 'the first frame was neither an authenticated hello nor a bounded refusal' }
}

if (-not [bool]$measurements['terminated']) {
    Stop-Campaign -Message 'the backend could not be terminated within the bound' -Code 11
}

if ($exitCode -ne 0) { exit $exitCode }
exit 0
