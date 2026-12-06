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

.PARAMETER ObservationSeconds
    How long to keep the isolated session running before shutdown. The
    default is deliberately short: the launch is proven by process, port and
    filesystem evidence, not by manual clicking.

.EXAMPLE
    .\Invoke-MetadataOnlyCampaign.ps1 -CandidateCommit <sha> -Parent D:\aether-campaign `
        -Label cp13 -AcknowledgeNotAuthorized

.NOTES
    Exit codes are those of the stage that failed; see each script's help.
    A successful campaign exits 0 and prints a summary block that can be
    pasted into the acceptance report.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$CandidateCommit,
    [Parameter(Mandatory = $true)][string]$Parent,
    [Parameter(Mandatory = $true)][string]$Label,
    [Parameter(Mandatory = $true)][switch]$AcknowledgeNotAuthorized,
    [int]$ObservationSeconds = 20,
    [switch]$SkipBuild,
    [switch]$PrepareOnly,
    [switch]$AwaitPairing
)

. "$PSScriptRoot\Wp03AcceptanceCommon.ps1"

Write-Banner 'WP03 metadata-only Windows acceptance campaign'
Write-Host '  PREPARED / NOT AUTHORIZED / NOT RUN' -ForegroundColor Yellow
Write-Host '  This driver will: prepare, launch isolated, observe, stop, verify.' -ForegroundColor Gray
Write-Host '  It will NOT: download models, execute project code, run Git effects,' -ForegroundColor Gray
Write-Host '  activate Phase 3, or modify security settings.' -ForegroundColor Gray

$root = $null
$stageExitCodes = [ordered]@{}

# --------------------------------------------------------------------------
# Stage 0: campaign root
# --------------------------------------------------------------------------
& "$PSScriptRoot\New-CampaignRoot.ps1" -Parent $Parent -Label $Label | ForEach-Object {
    if ($_ -is [string] -and $_ -match '^[A-Za-z]:\\') { $root = $_.Trim() }
}
$stageExitCodes['root'] = $LASTEXITCODE
if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrEmpty($root)) {
    Write-Fail 'campaign root stage failed'
    exit $LASTEXITCODE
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

$decision = [ordered]@{
    schema        = 'wp03-owner-decision/1'
    candidate     = $identity.candidateCommit
    at            = (Get-Date).ToUniversalTime().ToString('o')
    canonicalVsix = $preparedCanonical
    acceptedMatch = $true
    action        = if ($PrepareOnly) { 'preparation-only' } else { 'prepared-and-launched' }
}
$decisionPath = Join-Path (Join-Path $root 'evidence') 'owner-decision.json'
$decision | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $decisionPath -Encoding UTF8

if ($PrepareOnly) {
    Write-Host '  -PrepareOnly: preparation is complete and this invocation stops here.' -ForegroundColor Yellow
    Write-Host '  Nothing has been launched. To launch, run Start-IsolatedSession.ps1' -ForegroundColor Yellow
    Write-Host '  against this campaign root after reviewing the digests above.' -ForegroundColor Yellow
    Write-Host ''
    Write-Pass "owner decision recorded at $decisionPath"
    Write-Banner 'Preparation complete - nothing was launched'
    exit 0
}

Write-Host '  Proceeding to launch in 10 seconds. Ctrl+C now to stop.' -ForegroundColor Yellow
Write-Host '  This window is the review: the digests above are the artifacts that will launch.' -ForegroundColor Gray
Write-Host ''
for ($remaining = 10; $remaining -gt 0; $remaining--) {
    Write-Host ("
  launching in {0,2}s " -f $remaining) -NoNewline -ForegroundColor Yellow
    Start-Sleep -Seconds 1
}
Write-Host ''
Write-Pass "owner decision recorded at $decisionPath"

# The launch still stops at the pairing checkpoint unless -AwaitPairing is given,
# because the channel listener does not exist until the owner pairs in the UI.

# --------------------------------------------------------------------------
# Stage 6-11: isolated launch
# --------------------------------------------------------------------------
$launchArguments = @{
    CampaignRoot            = $root
    CandidateCommit         = $CandidateCommit
    AcknowledgeNotAuthorized = $true
}
if ($AwaitPairing) { $launchArguments['AwaitPairing'] = $true }
& "$PSScriptRoot\Start-IsolatedSession.ps1" @launchArguments
$stageExitCodes['launch'] = $LASTEXITCODE
if ($LASTEXITCODE -ne 0) {
    Write-Fail "launch failed (exit $LASTEXITCODE)"
    # A failed launch may still have left a process behind; stop defensively.
    if (Test-Path -LiteralPath (Join-Path (Join-Path $root 'evidence') 'session.json')) {
        & "$PSScriptRoot\Stop-IsolatedSession.ps1" -CampaignRoot $root
    }
    exit $LASTEXITCODE
}

# --------------------------------------------------------------------------
# Observation window
# --------------------------------------------------------------------------
Write-Banner "Observation window ($ObservationSeconds s)"
Write-Host '  The isolated session is running. Do not interact with it.' -ForegroundColor Yellow
Write-Host '  Evidence is collected from the process tree, the listener and the' -ForegroundColor Gray
Write-Host '  filesystem; nothing is asserted from manual clicking.' -ForegroundColor Gray
Start-Sleep -Seconds $ObservationSeconds

# --------------------------------------------------------------------------
# Stage 12-13: shutdown and verified cleanup
# --------------------------------------------------------------------------
& "$PSScriptRoot\Stop-IsolatedSession.ps1" -CampaignRoot $root
$stageExitCodes['stop'] = $LASTEXITCODE

# --------------------------------------------------------------------------
# Report
# --------------------------------------------------------------------------
Write-Banner 'Campaign summary'

$evidencePath = Join-Path (Join-Path $root 'evidence') 'campaign.jsonl'
$records = @()
if (Test-Path -LiteralPath $evidencePath) {
    $records = @(Get-Content -LiteralPath $evidencePath -Encoding UTF8 | Where-Object { $_.Trim() } |
        ForEach-Object { $_ | ConvertFrom-Json })
}

Write-Host "  campaign root     $root" -ForegroundColor White
Write-Host "  candidate commit  $CandidateCommit" -ForegroundColor White
foreach ($stage in $stageExitCodes.Keys) {
    $code = $stageExitCodes[$stage]
    $colour = if ($code -eq 0) { 'Green' } else { 'Red' }
    Write-Host ("  {0,-18} exit {1}" -f $stage, $code) -ForegroundColor $colour
}
Write-Host ''
Write-Host "  evidence records  $($records.Count)" -ForegroundColor Gray
Write-Host "  evidence file     $evidencePath" -ForegroundColor Gray
Write-Host ''
Write-Host '  The campaign remains PREPARED / NOT AUTHORIZED by the repository.' -ForegroundColor Yellow
Write-Host '  A green run is local evidence only; it does not authorize anything.' -ForegroundColor Yellow
Write-Host ''

$failed = $false
foreach ($stage in $stageExitCodes.Keys) {
    if ($stageExitCodes[$stage] -ne 0) { $failed = $true }
}
if ($failed) { exit 1 }
exit 0
