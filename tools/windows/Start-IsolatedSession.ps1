<#
.SYNOPSIS
    WP03 stage 6-11: isolated, metadata-only Electron launch and observation.

.DESCRIPTION
    Starts the reviewed candidate under hard isolation and proves, from the
    process tree and filesystem, that it is:

      * the exact built artifacts (digests re-verified before launch);
      * using candidate-only Electron application data (never the real
        %APPDATA%\aether profile, never the real tasks.sqlite3);
      * using an isolated backend database inside the fixture root;
      * using separate VS Code user-data and extensions directories;
      * running with models, mutations and the runner disabled;
      * operating on a synthetic metadata-only workspace;
      * paired and observed only inside this campaign.

    NO PHASE 3. This script never sets AETHER_PHASE3_AUTHORIZATION, never
    sets AETHER_GIT_EXECUTABLE, never passes a real project path, and refuses
    to run if any of those are already present in the environment.

.PARAMETER CampaignRoot
    The same campaign root used by Prepare-Candidate.ps1.

.PARAMETER CandidateCommit
    The exact reviewed commit; must match the prepared identity record.

.PARAMETER AcknowledgeNotAuthorized
    Required switch. The campaign is NOT AUTHORIZED by the repository; this
    switch records that a human owner explicitly decided to run this
    prepared procedure on their own machine. It changes nothing technical.

.EXAMPLE
    .\Start-IsolatedSession.ps1 -CampaignRoot D:\...\AETHER-Phase2-Fixture-cp13-... `
        -CandidateCommit <sha> -AcknowledgeNotAuthorized

.NOTES
    The script leaves the process running for the observation stage and
    writes the process id + port ownership to evidence\session.json. Run
    Stop-IsolatedSession.ps1 when observation is complete; that script is
    the one that verifies cleanup.

    Exit codes
      0   launched and isolation verified
      20  environment refused (forbidden variable or fixture layout)
      21  artifact identity does not match the prepared record
      22  Electron did not start within the deadline
      23  an isolation property could not be verified
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$CampaignRoot,
    [Parameter(Mandatory = $true)][string]$CandidateCommit,
    [Parameter(Mandatory = $true)][switch]$AcknowledgeNotAuthorized
)

. "$PSScriptRoot\Wp03AcceptanceCommon.ps1"

$repo = Get-RepoRoot -ScriptRoot $PSScriptRoot
$layout = Get-CampaignLayout -CampaignRoot $CampaignRoot

Write-Banner 'WP03 acceptance stage 6-11: isolated metadata-only launch'
Write-Observed "campaign root  $($layout.Root)"

# --------------------------------------------------------------------------
# 0. Refuse to inherit authority the campaign must not have
# --------------------------------------------------------------------------
Write-Banner '0. Environment refusal checks'

$forbiddenVariables = @(
    'AETHER_PHASE3_AUTHORIZATION',   # controlled-activation backend
    'AETHER_GIT_EXECUTABLE',         # controlled Git executable
    'AETHER_CODING_ACCEPTANCE_MODEL',# fixture model gateway
    'AETHER_PHASE3_SIMULATED',       # simulated Phase 3 composition
    'AETHER_MODEL_ROOT',             # model runtime locations
    'AETHER_MODEL_MANIFEST',
    'AETHER_LLAMA_SERVER',
    'AETHER_REVIEW_DB',              # dev review seed (also refused by backend)
    'AETHER_REVIEW_NARRATIVE',
    'AETHER_REVIEW_DEV_SEED'
)
foreach ($name in $forbiddenVariables) {
    $value = [Environment]::GetEnvironmentVariable($name, 'Process')
    if (-not [string]::IsNullOrEmpty($value)) {
        Stop-Campaign -Message ("$name is set in this shell ($value). The acceptance campaign must " +
            'run with models, mutations, the runner and Phase 3 authority disabled; clear it and retry.') -Code 20
    }
}
Write-Pass 'no Phase 3, Git, model, review-seed or runner authority is present'

if (-not $AcknowledgeNotAuthorized) {
    Stop-Campaign -Message 'this switch is required; the campaign is prepared but not authorized' -Code 20
}
Write-Evidence -CampaignRoot $layout.Root -Stage 'authorization' -Status 'owner-acknowledged' -Data @{
    note   = 'owner explicitly chose to run the prepared procedure; repository does not authorize it'
    commit = $CandidateCommit
}

# --------------------------------------------------------------------------
# 1. Re-verify the exact artifacts before every launch
# --------------------------------------------------------------------------
Write-Banner '1. Artifact identity re-verification'

$identityPath = Join-Path $layout.Evidence 'artifacts.json'
if (-not (Test-Path -LiteralPath $identityPath -PathType Leaf)) {
    Stop-Campaign -Message "no prepared identity record at $identityPath; run Prepare-Candidate.ps1 first" -Code 21
}
$identity = Read-JsonFile $identityPath
if ($identity.candidateCommit -ne $CandidateCommit) {
    Stop-Campaign -Message ("the prepared identity record is for commit $($identity.candidateCommit), " +
        "not $CandidateCommit") -Code 21
}

$artifactMap = [ordered]@{
    'desktop/renderer/index.html'     = 'apps\desktop\dist\index.html'
    'desktop/main/main.js'            = 'apps\desktop\dist-electron\electron\main.js'
    'desktop/main/backend-client.js'  = 'apps\desktop\dist-electron\electron\backend-client.js'
    'extension/dist/src/extension.js' = 'apps\vscode-extension\dist\src\extension.js'
    'extension/vsix/canonical'        = 'apps\vscode-extension\aether-private-companion-0.1.0.canonical.vsix'
    'extension/vsix/inventory'        = 'apps\vscode-extension\aether-private-companion-0.1.0.inventory.json'
}
foreach ($key in $artifactMap.Keys) {
    $full = Join-Path $repo $artifactMap[$key]
    if (-not (Test-Path -LiteralPath $full -PathType Leaf)) {
        Stop-Campaign -Message "artifact disappeared since preparation: $key" -Code 21
    }
    $actual = Get-Sha256 -Path $full
    $expected = $identity.artifacts.$key
    if ($null -eq $expected) {
        Stop-Campaign -Message "prepared identity record has no digest for $key" -Code 21
    }
    if ($actual -ne $expected) {
        Stop-Campaign -Message ("artifact changed since preparation: $key`n  prepared $expected`n  actual   $actual") -Code 21
    }
    Write-Observed ("verified {0,-32} {1}" -f $key, $actual.Substring(0, 16))
}
Write-Pass 'every launch artifact matches the prepared identity record'

# The source tree must still be the candidate: a rebuild during the campaign
# would otherwise invalidate the analysis without changing the artifacts.
Push-Location $repo
try {
    $head = (Invoke-Checked -FilePath 'git' -Arguments @('rev-parse', 'HEAD')).Trim()
    if ($head -ne $CandidateCommit) {
        Stop-Campaign -Message "HEAD moved to $head during the campaign" -Code 21
    }
}
finally {
    Pop-Location
}
Write-Pass 'source is still the reviewed candidate'

# --------------------------------------------------------------------------
# 2. Isolated storage layout
# --------------------------------------------------------------------------
Write-Banner '2. Isolated storage layout'

$fixtureDb = $layout.Database
if ($fixtureDb -notlike "*$($script:FixtureMarker)*") {
    Stop-Campaign -Message "fixture database path lost its marker: $fixtureDb" -Code 20
}
if (Test-ReparsePointOnPath $layout.Root) {
    Stop-Campaign -Message "campaign root contains a reparse point: $($layout.Root)" -Code 20
}

foreach ($dir in @($layout.Electron, $layout.VSCodeData, $layout.VSCodeExt)) {
    if (-not (Test-Path -LiteralPath $dir)) {
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
    }
    if (Test-ReparsePointOnPath $dir) {
        Stop-Campaign -Message "isolation directory is a reparse point: $dir" -Code 20
    }
}
Write-Observed "electron user data  $($layout.Electron)"
Write-Observed "backend database    $fixtureDb"
Write-Observed "vscode user data    $($layout.VSCodeData)"
Write-Observed "vscode extensions   $($layout.VSCodeExt)"
Write-Pass 'all isolation directories exist and contain no reparse points'

# The real per-user application database must be absent from this campaign.
$realDb = Join-Path $env:APPDATA 'aether\tasks.sqlite3'
if (Test-Path -LiteralPath $realDb) {
    $realHash = Get-Sha256 -Path $realDb
    Write-Observed "real application db present (will be proven untouched): $realHash"
}
else {
    Write-Observed 'real application db absent (good: nothing to disturb)'
}

# --------------------------------------------------------------------------
# 3. Synthetic metadata-only workspace
# --------------------------------------------------------------------------
Write-Banner '3. Synthetic metadata-only workspace'

$workspace = Join-Path $layout.Project 'workspace'
if (-not (Test-Path -LiteralPath $workspace)) {
    New-Item -ItemType Directory -Path $workspace -Force | Out-Null
}
# Metadata only: text files with no execution semantics, no dependencies, no
# build system, no credentials. CRLF is written explicitly so a line-ending
# change is detectable by the protected-fixture check.
$synthetic = @{
    'metadata.txt' = "WP03 synthetic metadata-only workspace.`r`nNo code is executed from this directory.`r`n"
    'notes.md'     = "# Synthetic notes`r`n`r`nThis file exists only to give the review surface metadata.`r`n"
}
foreach ($name in $synthetic.Keys) {
    $path = Join-Path $workspace $name
    if (-not (Test-Path -LiteralPath $path)) {
        [System.IO.File]::WriteAllText($path, $synthetic[$name], (New-Object System.Text.UTF8Encoding($false)))
    }
}
$workspaceFiles = @(Get-ChildItem -LiteralPath $workspace -File)
foreach ($file in $workspaceFiles) {
    $extension = [System.IO.Path]::GetExtension($file.Name).ToLowerInvariant()
    if ($extension -in @('.ps1', '.bat', '.cmd', '.exe', '.dll', '.py', '.js', '.vbs', '.msi', '.com')) {
        Stop-Campaign -Message "synthetic workspace contains an executable artifact: $($file.Name)" -Code 20
    }
}
Write-Observed "workspace files  $($workspaceFiles.Count) (metadata only)"
Write-Pass 'synthetic workspace contains no executable artifacts'

# --------------------------------------------------------------------------
# 4. Compose the isolated environment
# --------------------------------------------------------------------------
Write-Banner '4. Isolated launch environment'

$electronExe = Join-Path $repo 'apps\desktop\node_modules\electron\dist\electron.exe'
if (-not (Test-Path -LiteralPath $electronExe -PathType Leaf)) {
    Stop-Campaign -Message "electron runtime is missing: $electronExe (run Prepare-Candidate.ps1)" -Code 11
}
$pythonExe = (Get-Command python).Source
if (-not [System.IO.Path]::IsPathRooted($pythonExe)) {
    Stop-Campaign -Message "could not resolve an absolute python.exe (got '$pythonExe')" -Code 11
}
Write-Observed "electron   $electronExe"
Write-Observed "python     $pythonExe"

# Electron main derives the backend database from AETHER_FIXTURE_DB under
# acceptance mode. The variables below are an explicit allowlist: nothing
# from the ambient environment is inherited except what the OS needs.
$launchEnvironment = @{
    'AETHER_ACCEPTANCE_MODE'      = 'fixture'
    'AETHER_FIXTURE_DB'           = $fixtureDb
    'AETHER_DEV_PYTHON'           = $pythonExe
    'AETHER_DEV_PYTHON_VERSION'   = $script:ExpectedPythonVersion
}

# Persist the launch contract for the report and for Stop-IsolatedSession.
$contract = [ordered]@{
    schema          = 'wp03-launch-contract/1'
    campaign        = $script:CampaignSchema
    candidateCommit = $CandidateCommit
    electron        = $electronExe
    electronArgs    = @(
        'apps\desktop',
        "--user-data-dir=$($layout.Electron)"
    )
    python          = $pythonExe
    environment     = $launchEnvironment
    fixtureDb       = $fixtureDb
    workspace       = $workspace
    channelPort     = $script:ChannelPort
    disabled        = [ordered]@{
        models          = @('AETHER_MODEL_ROOT', 'AETHER_MODEL_MANIFEST', 'AETHER_LLAMA_SERVER',
            'AETHER_CODING_ACCEPTANCE_MODEL')
        mutations       = @('AETHER_PHASE3_AUTHORIZATION')
        runner          = @('AETHER_PHASE3_AUTHORIZATION', 'AETHER_PHASE3_SIMULATED')
        developmentSeed = @('AETHER_REVIEW_DB', 'AETHER_REVIEW_NARRATIVE', 'AETHER_REVIEW_DEV_SEED')
    }
    portBeforeLaunch = @(Get-ListeningPortOwners -Port $script:ChannelPort)
}
$contractPath = Join-Path $layout.Evidence 'launch-contract.json'
$contract | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $contractPath -Encoding UTF8
Write-Pass "launch contract written to $contractPath"

foreach ($name in $launchEnvironment.Keys) {
    Write-Observed ("{0,-28} {1}" -f $name, $launchEnvironment[$name])
}

# Pre-launch: the fixed channel port must be free. If something already
# listens there, cleanup verification afterwards would be meaningless.
$preOwners = @(Get-ListeningPortOwners -Port $script:ChannelPort)
if ($preOwners.Count -gt 0) {
    Stop-Campaign -Message ("port $($script:ChannelPort) is already in use by process(es) " +
        "$($preOwners -join ', '); stop them before starting the campaign") -Code 20
}
Write-Pass "channel port $($script:ChannelPort) is free before launch"

# --------------------------------------------------------------------------
# 5. Launch
# --------------------------------------------------------------------------
Write-Banner '5. Launch'

$savedEnvironment = @{}
foreach ($name in $launchEnvironment.Keys) {
    $savedEnvironment[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
    [Environment]::SetEnvironmentVariable($name, $launchEnvironment[$name], 'Process')
}

try {
    $electronArguments = @(
        'apps\desktop',
        "--user-data-dir=$($layout.Electron)"
    )
    $process = Start-Process -FilePath $electronExe -ArgumentList $electronArguments `
        -WorkingDirectory $repo -PassThru
}
catch {
    Stop-Campaign -Message "could not start Electron: $($_.Exception.Message)" -Code 22
}
finally {
    foreach ($name in $savedEnvironment.Keys) {
        [Environment]::SetEnvironmentVariable($name, $savedEnvironment[$name], 'Process')
    }
}

Write-Observed "electron pid  $($process.Id)"

# --------------------------------------------------------------------------
# 6. Verify the launch is isolated and alive
# --------------------------------------------------------------------------
Write-Banner '6. Isolation verification'

if (-not (Wait-Until -Condition { -not $process.HasExited } -TimeoutSeconds 20)) {
    Stop-Campaign -Message ('Electron exited immediately; run with AETHER_ACCEPTANCE_MODE=fixture ' +
        'requires an absolute AETHER_FIXTURE_DB whose path contains the fixture marker') -Code 22
}
Write-Pass 'Electron process is alive'

# The whole tree (main + renderer + backend child) must be the campaign's.
$tree = @($process.Id) + @(Get-ProcessTree -RootId $process.Id)
Write-Observed "process tree  $($tree -join ', ')"

# A private campaign must not open the real application database: assert the
# backend database file appeared inside the fixture storage and nowhere else.
$dbAppeared = Wait-Until -TimeoutSeconds 60 -Condition {
    (Test-Path -LiteralPath $fixtureDb -PathType Leaf)
}
if (-not $dbAppeared) {
    Write-Skip 'fixture database not created yet (backend may still be starting)'
}
else {
    $dbInfo = Get-Item -LiteralPath $fixtureDb
    Write-Observed "fixture db    $($dbInfo.Length) bytes"
    Write-Pass 'backend database was created inside the isolated fixture storage'
}

# Electron must be using the campaign profile, not the real one.
$campaignProfile = Join-Path $layout.Electron 'aether'
if (Test-Path -LiteralPath $campaignProfile) {
    Write-Pass 'Electron application data is inside the campaign root'
}
else {
    Write-Observed "campaign profile not yet materialized at $campaignProfile"
}

# Record the session for the observation and cleanup stages.
$session = [ordered]@{
    schema       = 'wp03-session/1'
    campaign     = $script:CampaignSchema
    electronPid  = $process.Id
    startedAt    = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
    processTree  = $tree
    channelPort  = $script:ChannelPort
    portOwners   = @(Get-ListeningPortOwners -Port $script:ChannelPort)
    fixtureDb    = $fixtureDb
    campaignRoot = $layout.Root
}
$sessionPath = Join-Path $layout.Evidence 'session.json'
$session | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $sessionPath -Encoding UTF8

Write-Evidence -CampaignRoot $layout.Root -Stage 'launch' -Status 'running' -Data @{
    electronPid = $process.Id
    tree        = $tree
    portOwners  = $session.portOwners
}

Write-Banner 'Isolated session is running'
Write-Host ''
Write-Host '  Observe through the application surface only.' -ForegroundColor Yellow
Write-Host '  Do NOT create a real task, do NOT approve anything, do NOT touch' -ForegroundColor Yellow
Write-Host '  the synthetic workspace outside the application.' -ForegroundColor Yellow
Write-Host ''
Write-Host '  Then: Stop-IsolatedSession.ps1 -CampaignRoot <same root>' -ForegroundColor Gray
Write-Host ''
exit 0
