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
    [switch]$SkipBuild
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
# Human checkpoint: the owner must read the identities before launch
# --------------------------------------------------------------------------
Write-Banner 'Checkpoint: review the prepared artifacts'
$identityPath = Join-Path (Join-Path $root 'evidence') 'artifacts.json'
$identity = Read-JsonFile $identityPath
Write-Host "  candidate commit  $($identity.candidateCommit)" -ForegroundColor White
foreach ($key in $identity.artifacts.PSObject.Properties.Name) {
    Write-Host ("  {0,-34} {1}" -f $key, $identity.artifacts.$key) -ForegroundColor Gray
}
Write-Host ''
Write-Host '  Verify these against the artifacts you independently reviewed.' -ForegroundColor Yellow
Write-Host "  The canonical VSIX digest is $($identity.artifacts.'extension/vsix/canonical')" -ForegroundColor Yellow
Write-Host ''

# --------------------------------------------------------------------------
# Stage 6-11: isolated launch
# --------------------------------------------------------------------------
& "$PSScriptRoot\Start-IsolatedSession.ps1" -CampaignRoot $root -CandidateCommit $CandidateCommit `
    -AcknowledgeNotAuthorized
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
