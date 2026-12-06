<#
.SYNOPSIS
    Native regression for the shutdown verdict and the signalling authority gate.

.DESCRIPTION
    Calls the ACTUAL functions from the acceptance scripts -- Get-ShutdownVerdict
    and Test-MaySignalProcesses from Stop-IsolatedSession.ps1 -- with constructed
    facts, and asserts on the values they return. Nothing is reimplemented.

    This exists because the Python model in the test suite is supplementary: it
    restates the rules and can agree with a bug in both places. Only executing
    the PowerShell proves the PowerShell.

    What it pins:
      * a request that did not complete is 'graceful-incomplete', NOT
        'forced-termination', when no force was used;
      * 'forced-termination' appears only when force was actually used;
      * graceful is true only when a request was accepted AND an exit observed;
      * identity refusal is 'ownership-unverified', never a clean or graceful
        result;
      * the containment breach outranks everything;
      * an unsupported session schema refuses signalling at the gate.

    It creates no process, launches nothing, and touches no campaign.

.NOTES
    Windows PowerShell 5.1. Exit 0 means every check passed. Exit 1 means a check
    failed and the output names it. No kernel containment is claimed.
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

$stopPath = Join-Path $PSScriptRoot 'Stop-IsolatedSession.ps1'
if (-not (Test-Path -LiteralPath $stopPath -PathType Leaf)) {
    Write-Host ("  FAIL  the shutdown script is missing: " + $stopPath) -ForegroundColor Red
    exit 1
}

# Stop-IsolatedSession.ps1 is a script, not a library: it runs its whole body.
# Load its text, take the two function definitions out of it, and execute only
# those. Nothing else in the file runs.
$stopText = Get-Content -LiteralPath $stopPath -Raw

function Get-FunctionText {
    param([string]$Text, [string]$Name)
    # Match "function Name {" to the matching closing brace at column 0.
    $pattern = '(?ms)^function\s+' + [regex]::Escape($Name) + '\s*\{.*?^}'
    $match = [regex]::Match($Text, $pattern)
    if (-not $match.Success) { return $null }
    return $match.Value
}

$verdictSource = Get-FunctionText -Text $stopText -Name 'Get-ShutdownVerdict'
if ($null -eq $verdictSource) {
    Write-Host '  FAIL  Get-ShutdownVerdict was not found in the shutdown script' -ForegroundColor Red
    exit 1
}
# The authority predicate lives beside the schema gate and refers to it, so it is
# exercised with the gate state supplied explicitly below.
$gateSource = Get-FunctionText -Text $stopText -Name 'Test-MaySignalProcesses'

. ([scriptblock]::Create($verdictSource))

Write-Host ''
Write-Host 'Shutdown verdict and signalling authority (native PS 5.1)' -ForegroundColor Cyan
Write-Host '--------------------------------------------------------' -ForegroundColor Cyan
Write-Host ''

# --------------------------------------------------------------------------
# 1. each fact combination produces the documented verdict
# --------------------------------------------------------------------------
$cases = @(
    @{
        Name = 'nothing requested, nothing killed, but absence not observed'
        Args = @{ GracefulRequested = $false; GracefulSucceeded = $false; ForcedTermination = $false
                  ObservedAbsent = $false; OwnerCount = 0; ContainmentOk = $true
                  UnverifiedCount = 0; IdentityRefusalCount = 0 }
        Status = 'absence-unobserved'; Code = 36; Graceful = $false
    },
    @{
        Name = 'nothing requested, nothing alive is clean'
        Args = @{ GracefulRequested = $false; GracefulSucceeded = $false; ForcedTermination = $false
                  ObservedAbsent = $true; OwnerCount = 0; ContainmentOk = $true
                  UnverifiedCount = 0; IdentityRefusalCount = 0 }
        Status = 'clean'; Code = 0; Graceful = $false
    },
    @{
        Name = 'requested and established is clean and graceful'
        Args = @{ GracefulRequested = $true; GracefulSucceeded = $true; ForcedTermination = $false
                  ObservedAbsent = $true; OwnerCount = 0; ContainmentOk = $true
                  UnverifiedCount = 0; IdentityRefusalCount = 0 }
        Status = 'clean'; Code = 0; Graceful = $true
    },
    @{
        Name = 'requested but not established, no force, is graceful-incomplete'
        Args = @{ GracefulRequested = $true; GracefulSucceeded = $false; ForcedTermination = $false
                  ObservedAbsent = $false; OwnerCount = 0; ContainmentOk = $true
                  UnverifiedCount = 0; IdentityRefusalCount = 0 }
        Status = 'graceful-incomplete'; Code = 30; Graceful = $false
    },
    @{
        Name = 'force actually used is forced-termination'
        Args = @{ GracefulRequested = $false; GracefulSucceeded = $false; ForcedTermination = $true
                  ObservedAbsent = $false; OwnerCount = 0; ContainmentOk = $true
                  UnverifiedCount = 0; IdentityRefusalCount = 0 }
        Status = 'forced-termination'; Code = 30; Graceful = $false
    },
    @{
        Name = 'identity refusal is ownership-unverified, never clean'
        Args = @{ GracefulRequested = $false; GracefulSucceeded = $false; ForcedTermination = $false
                  ObservedAbsent = $true; OwnerCount = 0; ContainmentOk = $true
                  UnverifiedCount = 0; IdentityRefusalCount = 4 }
        Status = 'ownership-unverified'; Code = 35; Graceful = $false
    },
    @{
        Name = 'a containment breach outranks an identity refusal'
        Args = @{ GracefulRequested = $false; GracefulSucceeded = $false; ForcedTermination = $false
                  ObservedAbsent = $true; OwnerCount = 0; ContainmentOk = $false
                  UnverifiedCount = 0; IdentityRefusalCount = 4 }
        Status = 'containment-breach'; Code = 32; Graceful = $false
    },
    @{
        Name = 'a surviving listener outranks an incomplete graceful close'
        Args = @{ GracefulRequested = $true; GracefulSucceeded = $false; ForcedTermination = $false
                  ObservedAbsent = $false; OwnerCount = 1; ContainmentOk = $true
                  UnverifiedCount = 0; IdentityRefusalCount = 0 }
        Status = 'listener-survived'; Code = 31; Graceful = $false
    },
    @{
        Name = 'unverified processes outrank an identity refusal'
        Args = @{ GracefulRequested = $false; GracefulSucceeded = $false; ForcedTermination = $false
                  ObservedAbsent = $true; OwnerCount = 0; ContainmentOk = $true
                  UnverifiedCount = 2; IdentityRefusalCount = 4 }
        Status = 'cleanup-uncertain'; Code = 34; Graceful = $false
    }
)

foreach ($case in $cases) {
    try {
        # Splatting needs a variable, not an expression: @($case.Args) would pass
        # the hashtable itself as a single positional argument.
        $splat = $case.Args
        $result = Get-ShutdownVerdict @splat
        $ok = ([string]$result.Status -eq $case.Status) -and
              ([int]$result.ExitCode -eq $case.Code) -and
              ([bool]$result.Graceful -eq $case.Graceful)
        Write-Check $case.Name $ok (
            "expected " + $case.Status + "/" + $case.Code + "/graceful=" + $case.Graceful +
            "; got " + $result.Status + "/" + $result.ExitCode + "/graceful=" + $result.Graceful)
    }
    catch {
        Write-Check $case.Name $false $_.Exception.Message
    }
}

# --------------------------------------------------------------------------
# 2. the specific regressions this correction exists for
# --------------------------------------------------------------------------
# Nothing was requested and nothing needed doing. The pre-correction rule
# `graceful = -not gracefulFailed` returned TRUE here.
try {
    $r = Get-ShutdownVerdict -GracefulRequested $false -GracefulSucceeded $false `
        -ForcedTermination $false -ObservedAbsent $true -OwnerCount 0 `
        -ContainmentOk $true -UnverifiedCount 0 -IdentityRefusalCount 4
    Write-Check 'a refusal without a request does not report graceful' (-not [bool]$r.Graceful) `
        'the verdict claimed a graceful shutdown that was never requested'
}
catch { Write-Check 'a refusal without a request does not report graceful' $false $_.Exception.Message }

# "No failure detected" is not "nothing survived". With no observation of
# absence, and nothing else wrong, the verdict must not be clean.
try {
    $r = Get-ShutdownVerdict -GracefulRequested $false -GracefulSucceeded $false `
        -ForcedTermination $false -ObservedAbsent $false -OwnerCount 0 `
        -ContainmentOk $true -UnverifiedCount 0 -IdentityRefusalCount 0
    Write-Check 'a clean verdict requires observed process absence' (
        ([string]$r.Status -ne 'clean') -and ([int]$r.ExitCode -ne 0)
    ) ("status was " + $r.Status + "/" + $r.ExitCode)
}
catch { Write-Check 'a clean verdict requires observed process absence' $false $_.Exception.Message }

# And an observed absence still yields clean, so the gate is not unsatisfiable.
try {
    $r = Get-ShutdownVerdict -GracefulRequested $false -GracefulSucceeded $false `
        -ForcedTermination $false -ObservedAbsent $true -OwnerCount 0 `
        -ContainmentOk $true -UnverifiedCount 0 -IdentityRefusalCount 0
    Write-Check 'an observed absence with no other finding is clean' (
        ([string]$r.Status -eq 'clean') -and ([int]$r.ExitCode -eq 0)
    ) ("status was " + $r.Status + "/" + $r.ExitCode)
}
catch { Write-Check 'an observed absence with no other finding is clean' $false $_.Exception.Message }

# A request that was never accepted must not be described as forced.
try {
    $r = Get-ShutdownVerdict -GracefulRequested $false -GracefulSucceeded $false `
        -ForcedTermination $false -ObservedAbsent $true -OwnerCount 0 `
        -ContainmentOk $true -UnverifiedCount 0 -IdentityRefusalCount 0
    Write-Check 'no force used is never reported as forced-termination' (
        [string]$r.Status -ne 'forced-termination'
    ) ("status was " + $r.Status)
}
catch { Write-Check 'no force used is never reported as forced-termination' $false $_.Exception.Message }

# --------------------------------------------------------------------------
# 3. the signalling authority gate
# --------------------------------------------------------------------------
if ($null -eq $gateSource) {
    Write-Check 'the signalling authority predicate is present' $false 'Test-MaySignalProcesses not found'
}
else {
    Write-Check 'the signalling authority predicate is present' $true

    # The predicate reads $schemaSupported from its enclosing scope. Evaluate it
    # twice with the gate state forced inside the same scope that defines it, so
    # the check is of the predicate and not of a file-level variable.
    $refused = & {
        $schemaSupported = $false
        . ([scriptblock]::Create($gateSource))
        Test-MaySignalProcesses
    }
    Write-Check 'an unsupported schema refuses signalling' (-not [bool]$refused) (
        "the predicate returned " + $refused + " with an unsupported schema")

    $allowed = & {
        $schemaSupported = $true
        . ([scriptblock]::Create($gateSource))
        Test-MaySignalProcesses
    }
    Write-Check 'a supported schema permits signalling' ([bool]$allowed) (
        "the predicate returned " + $allowed + " with a supported schema")
}

Write-Host ''
Write-Host ("  checks " + $script:Checks + "   failures " + $script:Failures) -ForegroundColor Cyan
Write-Host ''
if ($script:Failures -gt 0) {
    Write-Host '  VERDICT LOGIC NOT ESTABLISHED.' -ForegroundColor Red
    exit 1
}
Write-Host '  VERDICT LOGIC ESTABLISHED: the real functions produce the documented verdicts.' -ForegroundColor Green
exit 0
