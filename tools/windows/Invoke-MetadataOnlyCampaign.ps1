<#
.SYNOPSIS
    WP03 end-to-end driver for the metadata-only Windows acceptance campaign.

.DESCRIPTION
    Orchestrates the guarded stages, stopping at every human decision point.
    Nothing runs until the owner passes -CandidateCommit *and* the explicit
    -AcknowledgeNotAuthorized switch, and the campaign stops again after
    preparation so the owner can read the artifact identities before
    authorizing the launch.

    Campaign state, as of this repository revision:

        PREPARED  - scripts exist and are exercised by repository tests
        NOT AUTHORIZED - the project has not authorized a Windows run
        NOT RUN   - no stage has been executed on Windows

    Running this script does not change that description; it only executes
    the procedure the owner chose to follow.

.PARAMETER CandidateCommit
    The exact 40-hex commit the owner built and reviewed.

.PARAMETER Parent
    Existing absolute directory in which to create the campaign root.

.PARAMETER Label
    Label for the campaign root name.

.PARAMETER AcknowledgeNotAuthorized
    Required. Records that a human owner, not the repository, authorized
    this particular local run.

.PARAMETER PrepareOnly
    Retained for compatibility. This script stops after preparation and before
    any launch, unconditionally, so the switch no longer changes behaviour.

.EXAMPLE
    .\Invoke-MetadataOnlyCampaign.ps1 `
        -CandidateCommit 0123456789abcdef0123456789abcdef01234567 `
        -Parent D:\aether-campaign -Label metadata-only-01 -AcknowledgeNotAuthorized

    Prepares the campaign and stops. Nothing is launched.

.NOTES
    This script PREPARES AND STOPS. It does not launch, does not observe and does
    not shut down. Those are three separate owner invocations:

        Start-IsolatedSession.ps1   launches and stops at checkpoint 1
        Test-IsolatedPairing.ps1    observes the running session
        Stop-IsolatedSession.ps1    shuts down and verifies cleanup

    An earlier revision kept the session alive for a fixed ObservationSeconds and
    then shut it down, and offered a countdown into an automatic launch. Both were
    removed: a countdown is not a decision, and an automatic shutdown cannot
    coexist with a human pairing step.

    Exit codes are those of the stage that failed; see each script's help.
      41  the campaign root stage did not produce exactly one valid root line
          (absent, ambiguous, empty, relative, or naming a directory that does
          not exist). A preparation must not proceed without a root it can name.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$CandidateCommit,
    [Parameter(Mandatory = $true)][string]$Parent,
    [Parameter(Mandatory = $true)][string]$Label,
    [Parameter(Mandatory = $true)][switch]$AcknowledgeNotAuthorized,
    [switch]$SkipBuild,
    # Propagated to Prepare-Candidate so a driver run can verify previously
    # approved artifacts without installing dependencies, rebuilding or
    # repackaging. The staging regression tests use this path so that exercising
    # the driver does not mutate node_modules or the extension package.
    [switch]$VerifyExistingArtifacts,
    # End the invocation after preparation. Retained rather than removed: this
    # script now ALWAYS stops before launch, so the switch no longer changes
    # behaviour, but an operator or script that passes it must keep working.
    [switch]$PrepareOnly
)

. "$PSScriptRoot\Wp03AcceptanceCommon.ps1"

Write-Banner 'WP03 metadata-only Windows acceptance campaign'
Write-Host '  PREPARED / NOT AUTHORIZED / NOT RUN' -ForegroundColor Yellow
Write-Host '  This driver will: prepare a campaign root and STOP.' -ForegroundColor Gray
Write-Host '  It will NOT launch, observe, shut down, download models, execute' -ForegroundColor Gray
Write-Host '  project code, run Git effects, activate Phase 3, or change settings.' -ForegroundColor Gray

# Full 40-hex only. The driver prints commands for the owner to copy, so an
# abbreviated value here becomes an abbreviated value in the procedure, and a
# prefix match accepts a different commit that shares the prefix.
if ($CandidateCommit -notmatch '^[0-9a-fA-F]{40}$') {
    Write-Fail ("-CandidateCommit must be the full 40-hex commit; got '" + $CandidateCommit + "'.")
    Write-Fail 'An abbreviated SHA is refused: it cannot be compared for equality.'
    exit 36
}
$CandidateCommit = $CandidateCommit.ToLowerInvariant()

$root = $null
$stageExitCodes = [ordered]@{}

# --------------------------------------------------------------------------
# Stage 0: campaign root
# --------------------------------------------------------------------------
# Capture the tagged success-stream line, not "any string that looks like a
# path". The stage prints its own observations too, and a bare pattern match can
# accept a path it merely mentions. The prefix is the contract; anything else is
# not a root.
$rootStageOutput = & "$PSScriptRoot\New-CampaignRoot.ps1" -Parent $Parent -Label $Label
$stageExitCodes['root'] = $LASTEXITCODE
if ($LASTEXITCODE -ne 0) {
    Write-Fail "campaign root stage failed (exit $LASTEXITCODE)"
    exit $LASTEXITCODE
}

$rootLines = @($rootStageOutput | Where-Object { $_ -is [string] -and $_ -match '^WP03-CAMPAIGN-ROOT=' })
if ($rootLines.Count -ne 1) {
    # Zero means the stage did not honour its contract; more than one means the
    # driver cannot tell which root was created. Both are fatal, and neither may
    # fall through to a preparation that would create its own root instead.
    Write-Fail ("the campaign root stage produced $($rootLines.Count) root lines; exactly one " +
        'WP03-CAMPAIGN-ROOT= line is required')
    exit 41
}
$root = ([string]$rootLines[0]).Substring('WP03-CAMPAIGN-ROOT='.Length).Trim()
if ([string]::IsNullOrWhiteSpace($root)) {
    Write-Fail 'the campaign root stage reported an empty root'
    exit 41
}
if (-not [System.IO.Path]::IsPathRooted($root)) {
    Write-Fail "the campaign root stage reported a non-absolute root: $root"
    exit 41
}
if (-not (Test-Path -LiteralPath $root -PathType Container)) {
    Write-Fail "the campaign root stage reported a root that does not exist: $root"
    exit 41
}
Write-Observed "campaign root  $root"

# --------------------------------------------------------------------------
# Stage 1-5: preparation
# --------------------------------------------------------------------------
$prepareArguments = @{
    CandidateCommit = $CandidateCommit
    CampaignRoot    = $root
}
if ($SkipBuild) { $prepareArguments['SkipBuild'] = $true }
if ($VerifyExistingArtifacts) { $prepareArguments['VerifyExistingArtifacts'] = $true }
& "$PSScriptRoot\Prepare-Candidate.ps1" @prepareArguments
$stageExitCodes['prepare'] = $LASTEXITCODE
if ($LASTEXITCODE -ne 0) {
    Write-Fail "preparation failed (exit $LASTEXITCODE); no launch was attempted"
    exit $LASTEXITCODE
}

# --------------------------------------------------------------------------
# Human checkpoint: a real stop, not a printed pause
# --------------------------------------------------------------------------
# This block used to print the identities and fall straight through into the
# launch. A checkpoint that cannot refuse is not a checkpoint: an operator who
# was not watching saw the same run as one who was, and the "review" left no
# trace. The decision is now explicit and recorded, and -PrepareOnly ends the
# invocation so preparation and launch are genuinely separate acts.
Write-Banner 'Checkpoint: review the prepared artifacts'
$identityPath = Join-Path (Join-Path $root 'evidence') 'artifacts.json'
$identity = Read-JsonFile $identityPath

# Re-assert the accepted identity here too: this driver is the entry point an
# operator actually runs, and it must not depend on a downstream stage to be the
# only thing standing between a wrong artifact and a launch.
$repoRoot = Get-RepoRoot -ScriptRoot $PSScriptRoot
$acceptedRecord = Read-JsonFile (Join-Path $repoRoot 'docs\engineering\WP03_VSIX_ARTIFACT_IDENTITY.json')
$preparedCanonical = $identity.artifacts.'extension/vsix/canonical'
$acceptedCanonical = $acceptedRecord.artifact.canonicalSha256
if ($preparedCanonical -ne $acceptedCanonical) {
    Write-Fail 'the prepared artifact is not the accepted artifact'
    Write-Fail "  accepted $acceptedCanonical"
    Write-Fail "  prepared $preparedCanonical"
    # 36 is the shared "blocked" code the preparation stage already returns.
    exit 36
}

Write-Host "  candidate commit  $($identity.candidateCommit)" -ForegroundColor White
foreach ($key in $identity.artifacts.PSObject.Properties.Name) {
    Write-Host ("  {0,-34} {1}" -f $key, $identity.artifacts.$key) -ForegroundColor Gray
}
Write-Host ''
Write-Host '  Verify these against the artifacts you independently reviewed.' -ForegroundColor Yellow
Write-Host "  The canonical VSIX digest is $preparedCanonical" -ForegroundColor Yellow
Write-Host ''

# The action is always preparation-only now. The schema is kept at /1 and the
# value is kept stable so an existing reader does not silently misread a new
# record; 'prepared-and-launched' can no longer be produced by this script.
$decision = [ordered]@{
    schema        = 'wp03-owner-decision/1'
    candidate     = $identity.candidateCommit
    at            = (Get-Date).ToUniversalTime().ToString('o')
    canonicalVsix = $preparedCanonical
    acceptedMatch = $true
    action        = 'preparation-only'
    note          = 'this driver stops before launch; launching is a separate owner invocation'
}
$decisionPath = Join-Path (Join-Path $root 'evidence') 'owner-decision.json'
$decision | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $decisionPath -Encoding UTF8

# --------------------------------------------------------------------------
# Stop. Unconditionally.
# --------------------------------------------------------------------------
# There used to be a ten-second countdown here that fell through into the
# launch. A countdown is not a decision: it converts "the operator reviewed the
# artifacts" into "the operator did not press Ctrl+C in time", and it made the
# review unobservable in the evidence. The launch is now a separate invocation
# the owner runs after reviewing, and this script cannot reach it at all.
Write-Host ''
Write-Host '  Nothing has been launched, and this invocation cannot launch.' -ForegroundColor Yellow
Write-Host '  Review the digests above, then run the launch stage yourself:' -ForegroundColor Yellow
Write-Host ''
# One formatted line per command. Building a copyable command out of backtick
# continuation strings is fragile: inside a double-quoted string a backtick is an
# escape character, so `" emits a literal quote instead of continuing the line.
# The operator copied a command that could not run.
Write-Host ("    Start-IsolatedSession.ps1 -CampaignRoot {0} -CandidateCommit {1} -AcknowledgeNotAuthorized" -f $root, $CandidateCommit) -ForegroundColor White
Write-Host ''
Write-Host '  That stage launches the isolated session and stops at checkpoint 1,' -ForegroundColor Gray
Write-Host '  waiting for you to pair. It does not resume, so do not run it twice.' -ForegroundColor Gray
Write-Host ''

Write-Pass "owner decision recorded at $decisionPath"

Write-Banner 'Campaign summary'
# The machine-readable output contract, on the success stream and on one line.
#
# The driver captured the root stage's tagged line internally and then printed it
# only as human prose, so a caller of THIS script could not obtain the root at
# all -- it could see that a campaign had been prepared but not which one. The
# tag is forwarded deliberately, once, and only after every stage has succeeded,
# so an observer that finds no such line knows the invocation did not complete.
Write-Output "WP03-CAMPAIGN-ROOT=$root"

Write-Host ''
Write-Host "  campaign root     $root" -ForegroundColor White
Write-Host "  candidate commit  $CandidateCommit" -ForegroundColor White
Write-Host '  prepare           exit 0' -ForegroundColor Green
Write-Host '  launch            NOT RUN (separate owner invocation)' -ForegroundColor Yellow
Write-Host '  observation       NOT RUN (separate owner invocation)' -ForegroundColor Yellow
Write-Host '  shutdown          NOT RUN (separate owner invocation)' -ForegroundColor Yellow
Write-Host ''
Write-Host '  The campaign remains PREPARED / NOT AUTHORIZED by the repository.' -ForegroundColor Yellow
Write-Host '  A green preparation is local evidence only; it does not authorize anything.' -ForegroundColor Yellow
Write-Host ''

Write-Banner 'Preparation complete - nothing was launched'
exit 0
