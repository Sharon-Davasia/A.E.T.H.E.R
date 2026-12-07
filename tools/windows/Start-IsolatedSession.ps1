<#
.SYNOPSIS
    Native-04: start the separately authorized isolated desktop and authenticate its backend.

.DESCRIPTION
    Requires a fresh prepared root, the exact clean candidate, reviewed build
    outputs and runtime pins, and explicit -AcknowledgeNotAuthorized. Creates
    the two synthetic files, writes the original launch contract and records
    process/storage checks and the authenticated synthetic ping. On success
    the desktop remains running at the separate VS Code install checkpoint.
    See WP03_NATIVE04_OWNER_RUNBOOK.md for the operational command and pins.
.NOTES
    Exit codes
      0   authenticated desktop startup verified; isolated session left running
      20  environment refused (forbidden variable or fixture layout)
      21  artifact identity does not match the prepared record
      22  Electron did not start within the deadline
      23  an isolation property could not be verified
      24  the startup window did not hold (process, storage or port)
      25  the synthetic workspace changed during launch
      32  ordinary application storage changed during launch
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$CampaignRoot,
    [Parameter(Mandatory = $true)][string]$CandidateCommit,
    [Parameter(Mandatory = $true)][switch]$AcknowledgeNotAuthorized,
    [string]$ExpectedPreparationRecordSha256,
    [string]$ExpectedArtifactsSha256,
    [string]$ExpectedDesktopOutputsSha256,
    [string]$ExpectedElectronSha256,
    [string]$ExpectedPythonSha256,
    [string]$ExpectedPythonLauncherSha256,
    [string]$EnvironmentReviewPath,
    [string]$ExpectedEnvironmentReviewSha256
)

. "$PSScriptRoot\Wp03AcceptanceCommon.ps1"
. "$PSScriptRoot\Wp03Native04.ps1"

# --------------------------------------------------------------------------
# 0a. Initialization -- before anything is written, logged or hashed
# --------------------------------------------------------------------------
# $repo and $layout are used throughout this script. They were initialized here
# and the lines were lost in an editing pass, so every later use read an
# undefined variable: $repo would be $null in `Join-Path $repo ...` and $layout
# in `$layout.Root`. Under strict mode that is a runtime failure after evidence
# had already been written; without it, it silently produced paths relative to
# the process working directory. Neither is acceptable before a launch.
#
# They are also NOT inherited from a dot-sourced caller: Wp03AcceptanceCommon
# defines functions only, so anything this script needs it must bind itself.
Write-Banner '0a. Initialization'

# Full 40-hex only. An abbreviated value cannot be compared for equality against
# a 40-hex record, and a prefix match would accept a different commit.
if ($CandidateCommit -notmatch '^[0-9a-fA-F]{40}$') {
    Stop-Campaign -Message ("-CandidateCommit must be the full 40-hex commit; got " +
        "'$CandidateCommit'. An abbreviated SHA is refused because a prefix match accepts " +
        'a different commit.') -Code 21
}
$CandidateCommit = $CandidateCommit.ToLowerInvariant()

$repo = Get-RepoRoot -ScriptRoot $PSScriptRoot
Assert-Wp03OutsideUserProfile $CampaignRoot
$null = Test-CampaignPathBudget -CampaignRoot $CampaignRoot
$layout = Get-CampaignLayout -CampaignRoot $CampaignRoot
$paths = Get-VSCodeCampaignPaths $layout
$nativeEvidence = Get-Native04EvidencePaths $layout
$mutex = Enter-Native04Operation $layout.Root
$process = $null
$attemptSha = $null
$launchSha = $null
$desktopProcessSha = $null
$desktopVerified = $false
$startupPhase = 'prelaunch'
$pythonImage = $null
$runtimeImage = $null
try {
$windowsUserSid = Assert-Native04Environment $EnvironmentReviewPath $ExpectedEnvironmentReviewSha256 $layout.Root $CandidateCommit
foreach ($pin in @($ExpectedPreparationRecordSha256, $ExpectedArtifactsSha256, $ExpectedDesktopOutputsSha256,
        $ExpectedElectronSha256, $ExpectedPythonSha256, $ExpectedPythonLauncherSha256)) {
    if (-not (Test-Wp03HexDigest $pin)) { Stop-Campaign -Message 'Native-04 desktop startup requires reviewed preparation, artifact, output and executable SHA-256 pins.' -Code 20 }
}

# A campaign root that has already been launched must not be relaunched into.
# This is checked HERE, before baselines are captured, before launch evidence is
# written and before any process starts, because every one of those would
# destroy the first attempt's evidence. See section 0b for the rationale.
$sessionRecordPath = Join-Path $layout.Evidence 'session.json'
$contractRecordPath = Join-Path $layout.Evidence 'launch-contract.json'
foreach ($existing in @($sessionRecordPath, $contractRecordPath, $paths.Retired, (Join-Path $layout.Evidence 'backend-readiness.json'),
        (Join-Path $layout.Evidence 'artifact-identity.json')) +
        @($nativeEvidence.Values | Where-Object { $_ -ne $nativeEvidence['desktop-outputs'] })) {
    if ((Get-Wp03PathKind $existing) -ne 'absent') {
        Stop-Campaign -Message ("this campaign root has already been launched: " +
            "$existing exists. A campaign is single-use. Relaunching would overwrite the " +
            'session record and the launch baselines, which are the evidence the first attempt ' +
            'produced. Use a fresh campaign root for a new attempt.') -Code 27
    }
}
Write-Pass 'campaign root has not been launched before'

Write-Observed "repository  $repo"
Write-Observed "campaign    $($layout.Root)"
Write-Pass 'candidate and campaign layout validated before any evidence is written'

# --------------------------------------------------------------------------
Write-Banner '0b. Environment refusal checks'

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
    'AETHER_REVIEW_DEV_SEED', 'AETHER_ACCEPTANCE_MODE', 'AETHER_FIXTURE_DB', '_CONTROLLED_ENTRY',
    'AETHER_WP03_LAUNCH_SHA256', 'AETHER_APP_DB', 'AETHER_METADATA_ONLY_LAUNCH',
    'ELECTRON_RUN_AS_NODE', 'NODE_OPTIONS', 'NODE_PATH'
)
foreach ($name in $forbiddenVariables) {
    $value = [Environment]::GetEnvironmentVariable($name, 'Process')
    if (-not [string]::IsNullOrEmpty($value)) {
        Stop-Campaign -Message ("$name is set in this shell. The acceptance campaign must " +
            'run with models, mutations, the runner and Phase 3 authority disabled; clear it and retry.') -Code 20
    }
}
Write-Pass 'no Phase 3, Git, model, review-seed or runner authority is present'

if (-not $AcknowledgeNotAuthorized) {
    Stop-Campaign -Message 'this switch is required; the campaign is prepared but not authorized' -Code 20
}
$null = & (Join-Path $PSScriptRoot 'Start-VSCodeCampaign.ps1') -PreflightOnly -PreparationRecordPath $paths.Preparation `
    -ExpectedPreparationRecordSha256 $ExpectedPreparationRecordSha256 -ExpectedCandidateCommit $CandidateCommit
$preparation = Read-Wp03JsonEvidence -Path $paths.Preparation -Label 'Native-04 preparation' -ExpectedSha256 $ExpectedPreparationRecordSha256
if ($preparation.nonOperationalTestFixture -or -not $preparation.vscode.hashWasVerified -or $preparation.preparedRecord.sha256 -ne $ExpectedArtifactsSha256 -or
    $preparation.workspace.state -cne 'absent') {
    Stop-Campaign -Message 'Native-04 desktop startup requires verified VS Code preparation and an absent synthetic workspace.' -Code 20
}
$identityPath = $paths.Artifacts
$identity = Read-Wp03PreparedArtifactRecord -Path $identityPath -ExpectedSha256 $ExpectedArtifactsSha256
Assert-Native04Artifacts $repo $identity
Assert-Native04DesktopOutputs $repo $CandidateCommit $nativeEvidence['desktop-outputs'] $ExpectedDesktopOutputsSha256
Assert-Native04Offline
Assert-Native04NoListener
Assert-Native04CodeIdle
Assert-Native04DesktopIdle
$electronExe = Join-Path $repo 'apps\desktop\node_modules\electron\dist\electron.exe'
$pythonRuntime = (Get-Command python -CommandType Application).Source | Select-Object -First 1
$pythonExe = Join-Path $repo 'backend\.venv\Scripts\python.exe'
Assert-Native04Digest $electronExe $ExpectedElectronSha256
Assert-Native04Digest $pythonRuntime $ExpectedPythonSha256
Assert-Native04Digest $pythonExe $ExpectedPythonLauncherSha256
$pythonImage = Open-Native04Executable $pythonExe $ExpectedPythonLauncherSha256
$runtimeImage = Open-Native04Executable $pythonRuntime $ExpectedPythonSha256
Assert-Native04Offline
$runtimeReport = & $pythonExe -I -B -c "import importlib.util,json,platform,sys; print(json.dumps([sys._base_executable,sys.prefix,platform.python_version(),platform.machine(),importlib.util.find_spec('aether').origin,importlib.util.find_spec('websockets').origin]))"
if ($LASTEXITCODE -ne 0) { Stop-Campaign -Message 'The locked checkout-local Python environment could not be inspected.' -Code 20 }
$runtime = ConvertFrom-Json -InputObject $runtimeReport
if ($runtime.Count -ne 6 -or $runtime[0] -ne $pythonRuntime -or $runtime[1] -ne (Join-Path $repo 'backend\.venv') -or
    $runtime[2] -ne $script:ExpectedPythonVersion -or $runtime[3] -ne 'AMD64' -or $runtime[4] -ne (Join-Path $repo 'backend\aether\__init__.py') -or
    $runtime[5] -ne (Join-Path $repo 'backend\.venv\Lib\site-packages\websockets\__init__.py')) {
    Stop-Campaign -Message 'Python environment does not resolve the pinned runtime and exact candidate source.' -Code 20
}
Write-Native04Record $nativeEvidence['desktop-attempt'] ([ordered]@{
    schema = 'wp03-desktop-attempt/2'; candidateCommit = $CandidateCommit
    environmentSha256 = $ExpectedEnvironmentReviewSha256; windowsUserSid = $windowsUserSid
    preparationSha256 = $ExpectedPreparationRecordSha256; artifactsSha256 = $ExpectedArtifactsSha256
    desktopOutputsSha256 = $ExpectedDesktopOutputsSha256; electronSha256 = $ExpectedElectronSha256
    pythonSha256 = $ExpectedPythonSha256; pythonLauncherSha256 = $ExpectedPythonLauncherSha256; at = [DateTime]::UtcNow.ToString('o')
})
$attemptSha = Get-Sha256 $nativeEvidence['desktop-attempt']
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
$identity = Read-Wp03PreparedArtifactRecord -Path $identityPath -ExpectedSha256 $ExpectedArtifactsSha256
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

# The prepared record proves the artifacts have not changed since preparation. It
# does not prove the artifacts were ever the approved ones: a record prepared by an
# older script, or edited by hand, would verify against itself. So the approved
# identity is re-checked here, at the launch boundary, independently of that record.
$approvedCanonical = '0edd3d7dc9f6ef0d2bf33b2f23e20225bcf0a6e1ef07b95ecd4f6a2223d0ff1d'
$approvedInventory = '6c291e1ab084c119a4bab30aab2efca20f51694354346009beefde8c673863d6'
$canonicalNow = $identity.artifacts.'extension/vsix/canonical'
if ($canonicalNow -ne $approvedCanonical) {
    Stop-Campaign -Message ("the prepared canonical VSIX is not the approved artifact " +
        "(approved $approvedCanonical, prepared $canonicalNow); refusing to launch") -Code 21
}
$inventoryPath = Join-Path $repo 'apps\vscode-extension\aether-private-companion-0.1.0.inventory.json'
if (-not (Test-Path -LiteralPath $inventoryPath -PathType Leaf)) {
    Stop-Campaign -Message "the approved inventory is missing; the artifact identity cannot be audited" -Code 21
}
$inventoryNow = (Read-JsonFile $inventoryPath).inventorySha256
if ($inventoryNow -ne $approvedInventory) {
    Stop-Campaign -Message ("the inventory is not the approved inventory " +
        "(approved $approvedInventory, actual $inventoryNow); refusing to launch") -Code 21
}
Write-Pass 'the launch artifact is the approved identity, re-checked at the launch boundary'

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
# The campaign database must carry the metadata-only marker, and must NOT carry
# the fixture marker. The second check is not redundant: a path can contain both
# markers, and fixture storage is what the backend refuses in this mode.
if ($fixtureDb -notlike "*$($script:MetadataOnlyMarker)*") {
    Stop-Campaign -Message "campaign database path lost its metadata-only marker: $fixtureDb" -Code 20
}
if ($fixtureDb -like "*$($script:FixtureMarker)*") {
    Stop-Campaign -Message "campaign database path is fixture storage, which carries mutation authority: $fixtureDb" -Code 20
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

# The backend accepts exactly one workspace path: <root>\project\synthetic-workspace
# (METADATA_ONLY_WORKSPACE_RELATIVE in app_storage.py). This script must build
# that path and not a sibling: `project\workspace` would register nowhere and
# fail only at launch time, on the owner's host. The name is checked against the
# constant by test_wp03_windows_acceptance_scripts.py so the two cannot drift.
$workspace = Join-Path $layout.Project $script:CampaignWorkspaceName
if (-not (Test-Path -LiteralPath $workspace)) {
    New-Item -ItemType Directory -Path $workspace -Force | Out-Null
}
# A directory is not enough: the resolved path must be the designated one, and
# it must be a real directory rather than a reparse point aimed elsewhere.
$resolvedWorkspace = (Resolve-Path -LiteralPath $workspace).Path
if ($resolvedWorkspace -ne (Join-Path $layout.Project $script:CampaignWorkspaceName)) {
    Stop-Campaign -Message "synthetic workspace resolved outside the designated campaign path: $resolvedWorkspace" -Code 25
}
$workspaceItem = Get-Item -LiteralPath $workspace -Force
if ($workspaceItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint) {
    Stop-Campaign -Message "synthetic workspace is a reparse point, not a real directory: $workspace" -Code 25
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
        $bytes = [Text.Encoding]::UTF8.GetBytes($synthetic[$name])
        $file = [IO.File]::Open($path, 'CreateNew', 'Write', 'None')
        try { $file.Write($bytes, 0, $bytes.Length) } finally { $file.Dispose() }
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

# Hash the synthetic workspace so drift can be detected after launch. An
# observation-only campaign has no reason to modify it; if it does, either the
# application wrote when it should not have, or something else reached in.
$workspaceHashes = [ordered]@{}
foreach ($file in $workspaceFiles) {
    $workspaceHashes[$file.FullName] = Get-Sha256 -Path $file.FullName
}

# --------------------------------------------------------------------------
# 4. Compose the isolated environment
# --------------------------------------------------------------------------
Write-Banner '4. Isolated launch environment'

$electronExe = Join-Path $repo 'apps\desktop\node_modules\electron\dist\electron.exe'
if (-not (Test-Path -LiteralPath $electronExe -PathType Leaf)) {
    Stop-Campaign -Message "electron runtime is missing: $electronExe (see WP03_NATIVE04_OWNER_RUNBOOK.md)" -Code 11
}
if (-not [System.IO.Path]::IsPathRooted($pythonExe)) {
    Stop-Campaign -Message "could not resolve an absolute python.exe (got '$pythonExe')" -Code 11
}
Write-Observed "electron   $electronExe"
Write-Observed "python     $pythonExe"

# Revalidate the source checkout IMMEDIATELY before launch, not only at prepare
# time. Preparation can be hours old: a file edited between prepare and launch
# would make every hash in the identity record describe something that is no
# longer what runs.
$repoStatus = & git --no-optional-locks -c core.fsmonitor=false -C $repo status --porcelain 2>&1
if ($LASTEXITCODE -ne 0) {
    Stop-Campaign -Message 'git status failed; the checkout state is unknown' -Code 26
}
$dirty = @($repoStatus | Where-Object { -not [string]::IsNullOrWhiteSpace([string]$_) })
if ($dirty.Count -gt 0) {
    Write-Fail 'the working tree changed since preparation:'
    foreach ($line in $dirty) { Write-Observed ([string]$line) }
    Stop-Campaign -Message 'launch refused: the candidate source is no longer the reviewed candidate' -Code 26
}
$headCommit = (& git -C $repo rev-parse HEAD 2>&1).Trim()
if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($headCommit)) {
    Stop-Campaign -Message 'could not resolve the checkout HEAD' -Code 26
}
if ($headCommit -ne $CandidateCommit) {
    Stop-Campaign -Message "checkout HEAD $headCommit is not the recorded candidate $CandidateCommit" -Code 26
}
Write-Pass "source checkout is clean at the recorded candidate $($headCommit.Substring(0, 12))"

# A metadata-only campaign must carry NO mutation authority.
#
# This previously set AETHER_ACCEPTANCE_MODE=fixture, which the backend reads
# as *fixture activation*: acceptance storage plus an ActivationScope, i.e.
# mutation_enabled=True with fixture grant issuance and edit execution
# available. Phase 3 being disabled does not disable Phase 2 mutation, so a
# campaign documented as observation-only ran with authorizing capability.
#
# The corrected launch uses the ordinary non-fixture path with an explicit
# isolated database, and additionally marks itself metadata-only so the backend
# refuses every non-observational request by construction and refuses to start
# at all if fixture configuration is present.
$launchEnvironment = @{
    'AETHER_METADATA_ONLY_LAUNCH' = '1'
    'AETHER_APP_DB'               = $fixtureDb
    'AETHER_DEV_PYTHON'           = $pythonExe
    'AETHER_DEV_PYTHON_VERSION'   = $script:ExpectedPythonVersion
}

# Capture the ORDINARY application storage baseline BEFORE launch and persist
# it. Defect closed here: Stop-IsolatedSession used to hash the real database at
# shutdown time, so the comparison was campaign-against-itself and could not
# fail. The location is derived from source (main.ts resolves it under APPDATA),
# not guessed, and the sidecars are included.
$ordinaryAppDb = Join-Path $env:APPDATA 'aether\tasks.sqlite3'
$storageBaseline = Get-StorageFingerprint -Path $ordinaryAppDb
Write-Observed "storage baseline $ordinaryAppDb"
foreach ($member in @($storageBaseline.files)) {
    Write-Observed ("  {0,-12} present={1}" -f (Split-Path -Leaf $member.path), $member.present)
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
        # Model acquisition and inference: absent, and the backend's coding
        # transport is never given a gateway on this path.
        models          = @('AETHER_MODEL_ROOT', 'AETHER_MODEL_MANIFEST', 'AETHER_LLAMA_SERVER',
            'AETHER_CODING_ACCEPTANCE_MODEL')
        # Phase 2 mutation: the fixture activation mode is what used to grant
        # it, so its absence is asserted explicitly rather than assumed.
        mutations       = @('AETHER_ACCEPTANCE_MODE', 'AETHER_FIXTURE_DB',
            'AETHER_CODING_ACCEPTANCE_MODEL')
        # Phase 3 and the restricted runner stay off.
        runner          = @('AETHER_PHASE3_AUTHORIZATION', 'AETHER_PHASE3_SIMULATED',
            '_CONTROLLED_ENTRY')
        developmentSeed = @('AETHER_REVIEW_DB', 'AETHER_REVIEW_NARRATIVE', 'AETHER_REVIEW_DEV_SEED')
    }
    metadataOnly    = $true
    enforcedBy      = 'backend request gate: non-observational kinds answer live.error reason=metadata_only_launch_refused'
    portBeforeLaunch = @(Get-ListeningPortOwners -Port $script:ChannelPort)
    # Both baselines are captured BEFORE launch and are read-only evidence from
    # here on. Test-IsolatedPairing.ps1 and Stop-IsolatedSession.ps1 compare
    # against them; neither recomputes and rewrites them, because a baseline
    # refreshed after pairing would let a drifting system grade itself.
    storageBaseline  = $storageBaseline
    workspaceHashes  = $workspaceHashes
}
$contractPath = Join-Path $layout.Evidence 'launch-contract.json'
Write-Native04Record $contractPath $contract
$launchSha = Get-Sha256 $contractPath
Write-Output "WP03-LAUNCH-CONTRACT-SHA256=$launchSha"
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
# 4b. Complete artifact identity
# --------------------------------------------------------------------------
# Defect closed here: the identity record previously carried abbreviated
# example digests, and hashing a few JavaScript files was described as
# establishing "the identity of the application". Neither is true. What is
# recorded below is what can actually be hashed, scoped to exactly what it
# proves - plus an explicit statement of what it does NOT prove.
Write-Banner '4b. Artifact identity'

function Get-FileIdentity {
    param([Parameter(Mandatory = $true)][string]$Path)
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        return [ordered]@{ path = $Path; present = $false; sha256 = $null; bytes = $null }
    }
    $item = Get-Item -LiteralPath $Path
    return [ordered]@{
        path   = $item.FullName
        present = $true
        sha256 = Get-Sha256 -Path $item.FullName
        bytes  = $item.Length
    }
}

# Electron: the executable that is actually started, plus its package metadata.
$electronIdentity = Get-FileIdentity -Path $electronExe
$electronPackageJson = Join-Path (Split-Path -Parent (Split-Path -Parent $electronExe)) 'package.json'

# Backend: the interpreter, and every module file under aether/. A hash of the
# interpreter is not a hash of the program it runs, so the package tree is
# hashed too - all of it, not a selected sample.
$backendRoot = Join-Path $repo 'backend\aether'
if (-not (Test-Path -LiteralPath $backendRoot -PathType Container)) {
    Stop-Campaign -Message "backend package directory is missing: $backendRoot" -Code 11
}
$backendModules = @(Get-ChildItem -LiteralPath $backendRoot -Recurse -File -Filter '*.py' | Sort-Object FullName)
if ($backendModules.Count -eq 0) {
    Stop-Campaign -Message 'no backend modules were found to hash' -Code 11
}
$backendHashes = [ordered]@{}
foreach ($module in $backendModules) {
    $relative = $module.FullName.Substring($backendRoot.Length).TrimStart('\')
    $backendHashes[$relative] = Get-Sha256 -Path $module.FullName
}
# One digest over the whole set, order-independent, so the record has a single
# comparable value without hiding the per-file detail.
$backendManifest = ($backendHashes.GetEnumerator() | Sort-Object Key |
    ForEach-Object { "$($_.Key) $($_.Value)" }) -join "`n"
$backendTreeSha256 = Get-StringSha256 -Text $backendManifest

# Desktop application code (main + preload + renderer sources) - the files that
# would have to change for the launched application to behave differently.
$desktopSources = @()
foreach ($pattern in @('apps\desktop\electron\*.ts', 'apps\desktop\electron\*.js',
        'apps\desktop\src\*.ts', 'apps\desktop\src\*.tsx', 'apps\desktop\src\**\*.ts',
        'apps\desktop\src\**\*.tsx')) {
    $desktopSources += @(Get-ChildItem -Path (Join-Path $repo $pattern) -File -ErrorAction SilentlyContinue)
}
$desktopHashes = [ordered]@{}
foreach ($file in ($desktopSources | Sort-Object FullName -Unique)) {
    $desktopHashes[$file.FullName.Substring($repo.Length).TrimStart('\')] = Get-Sha256 -Path $file.FullName
}

# Required dependencies: the lockfiles that pin the installed tree.
$lockfiles = [ordered]@{}
foreach ($spec in @(
        @{ Name = 'desktop'; Path = 'apps\desktop\package-lock.json' },
        @{ Name = 'extension'; Path = 'apps\vscode-extension\package-lock.json' },
        @{ Name = 'backend'; Path = 'backend\uv.lock' })) {
    $lockfiles[$spec.Name] = Get-FileIdentity -Path (Join-Path $repo $spec.Path)
}

# VS Code extension: the canonical VSIX and its inventory, when prepared.
$vsixDir = Join-Path $repo 'apps\vscode-extension'
$vsixCanonical = Get-FileIdentity -Path (Join-Path $vsixDir 'aether-private-companion-0.1.0.canonical.vsix')
$vsixInventoryPath = Join-Path $vsixDir 'aether-private-companion-0.1.0.inventory.json'
$vsixInventory = Get-FileIdentity -Path $vsixInventoryPath
if (-not $vsixCanonical.present -or -not $vsixInventory.present) {
    Stop-Campaign -Message ('the canonical VSIX or its inventory is missing; run Prepare-Candidate.ps1 ' +
        'and do not substitute a differently built package') -Code 11
}

$artifactIdentity = [ordered]@{
    schema          = 'wp03-artifact-identity/2'
    capturedAt      = (Get-Date).ToUniversalTime().ToString('o')
    candidateCommit = $CandidateCommit
    checkoutHead    = $headCommit
    electron        = $electronIdentity
    electronPackage = Get-FileIdentity -Path $electronPackageJson
    python          = Get-FileIdentity -Path $pythonExe
    backendTree     = [ordered]@{
        root       = $backendRoot
        fileCount  = $backendModules.Count
        treeSha256 = $backendTreeSha256
        files      = $backendHashes
    }
    desktopSources  = [ordered]@{
        fileCount = $desktopHashes.Count
        files     = $desktopHashes
    }
    lockfiles       = $lockfiles
    vsix            = [ordered]@{
        canonical = $vsixCanonical
        inventory = $vsixInventory
    }
    scope           = @(
        'Hashes describe the files listed above, byte-for-byte, at capture time.'
        'The Electron executable hash is the launcher image only: Electron loads '
        'its own compiled resources and the OS resolves DLLs at run time, so the '
        'hash does not establish the identity of the running process image set.'
        'Hashing JavaScript/TypeScript sources does NOT establish the identity of '
        'the built application: dist/ output and bundled assets are separate '
        'artifacts. Rebuild reproducibility is established by the artifact '
        'identity test, not by these hashes.'
        'The backend tree hash covers Python sources only; the interpreter hash '
        'is recorded separately and neither implies the other.'
    )
}
$artifactPath = Join-Path $layout.Evidence 'artifact-identity.json'
Write-Native04Record $artifactPath $artifactIdentity
$artifactIdentitySha = Get-Sha256 $artifactPath
Write-Observed "electron sha256    $($electronIdentity.sha256)"
Write-Observed "backend tree       $backendTreeSha256 ($($backendModules.Count) files)"
Write-Observed "desktop sources    $($desktopHashes.Count) files"
Write-Observed "canonical vsix     $($vsixCanonical.sha256)"
Write-Pass "artifact identity written to $artifactPath"

# --------------------------------------------------------------------------
# 5. Launch
# --------------------------------------------------------------------------
Write-Banner '5. Launch'

$electronImage = $null
try {
    $startupPhase = 'creation'
    $electronArguments = $contract.electronArgs
    $startInfo = [Diagnostics.ProcessStartInfo]::new($electronExe, (ConvertTo-Native04Arguments $electronArguments))
    $startInfo.WorkingDirectory = $repo
    $startInfo.UseShellExecute = $false
    foreach ($name in $launchEnvironment.Keys) { $startInfo.EnvironmentVariables[$name] = $launchEnvironment[$name] }
    $startInfo.EnvironmentVariables['AETHER_WP03_LAUNCH_SHA256'] = $launchSha
    $electronImage = Open-Native04Executable $electronExe $ExpectedElectronSha256
    Assert-Native04DesktopIdle
    Assert-Native04CodeIdle
    Assert-Native04NoListener
    Assert-Native04Offline
    $process = [Diagnostics.Process]::Start($startInfo)
    $created = Get-Native04CreatedProcessIdentity $process $electronExe $ExpectedElectronSha256
    Write-Native04Record $nativeEvidence['desktop-process'] ([ordered]@{
        schema = 'wp03-desktop-process/1'; attemptSha256 = $attemptSha; launchContractSha256 = $launchSha
        process = $created; arguments = $electronArguments
    })
    $desktopProcessSha = Get-Sha256 $nativeEvidence['desktop-process']
    Write-Output "WP03-DESKTOP-PROCESS-SHA256=$desktopProcessSha"
    $startupPhase = 'process-storage'
}
catch {
    Stop-Campaign -Message "could not start or record Electron ownership: $($_.Exception.Message)" -Code 22
}
finally {
    if ($null -ne $electronImage) { $electronImage.Dispose() }
}

Write-Observed "electron pid  $($process.Id)"

# Ownership evidence is recorded IMMEDIATELY, before any later startup check can
# fail. A failure after launch used to leave a running process with no session
# record, so nothing could ever identify or clean it up.
$electronIdentity = $created
Assert-Native04ProcessCommand $electronIdentity $process.Id $electronExe $ExpectedElectronSha256 $electronArguments -Process $process

# Descendants created after this snapshot are handled at shutdown by
# re-enumeration plus identity revalidation, never by trusting this list.
$processIdentities = @(Get-OwnedProcessSet -RootId $process.Id)
$initialTree = @($processIdentities | ForEach-Object { [int]$_.processId })

$sessionRecord = [ordered]@{
    # Bumped to /3: the identity block gained startTimeTicks, the .NET
    # full-resolution creation time that is now the value compared. A /2 record
    # carries only CIM CreationDate, which is not comparable to Process.StartTime
    # and must never acquire termination authority. Readers refuse /2 by name
    # rather than silently accepting a record with unusable identity evidence.
    schema             = 'wp03-session/3'
    campaign           = $script:CampaignSchema
    candidateCommit    = $CandidateCommit
    startedAt          = (Get-Date).ToUniversalTime().ToString('o')
    electronPid        = [int]$process.Id
    electronIdentity   = $electronIdentity
    processIdentities  = $processIdentities
    processTree        = $initialTree
    fixtureDb          = $fixtureDb
    workspace          = $workspace
    channelPort        = $script:ChannelPort
    launchContractSha256 = $launchSha
}
$sessionPath = Join-Path $layout.Evidence 'session.json'
Write-Native04Record $sessionPath $sessionRecord
$sessionSha = Get-Sha256 $sessionPath
Write-Pass "session ownership recorded for $($initialTree.Count) process(es)"

# --------------------------------------------------------------------------
# 6. Verify the launch is isolated and alive
# --------------------------------------------------------------------------
Write-Banner '6. Isolation verification'

if ($process.HasExited) {
    Stop-Campaign -Message ('Electron exited immediately; the metadata-only launch requires an ' +
        'absolute isolated AETHER_APP_DB inside the campaign fixture root, and refuses to start ' +
        'if any fixture-activation variable (AETHER_ACCEPTANCE_MODE/AETHER_FIXTURE_DB) is present') -Code 22
}
Write-Pass 'Electron process is alive'

# The whole tree (main + renderer + backend child) must be the campaign's.
$tree = @($process.Id) + @(Get-ProcessTree -RootId $process.Id)
Write-Observed "process tree  $($tree -join ', ')"

# A missing candidate database is FAIL, not SKIP.
#
# This used to emit a SKIP and continue to a success exit when the database had
# not appeared, so an integration that never started could be reported as a
# passing launch. "Not observed yet" and "did not happen" are different claims.
$dbDeadline = 90
$dbAppeared = Wait-Until -TimeoutSeconds $dbDeadline -Condition {
    Assert-Native04Offline
    if ($process.HasExited) { throw 'Electron exited while starting the backend.' }
    (Test-Path -LiteralPath $fixtureDb -PathType Leaf)
}
if (-not $dbAppeared) {
    Write-Fail "the backend database did not appear at $fixtureDb within $dbDeadline s"
    Write-Evidence -CampaignRoot $layout.Root -Stage 'launch' -Status 'backend-not-ready' -Data @{
        electronPid = $process.Id
        isolatedDb  = $fixtureDb
    }
    Stop-Campaign -Message 'backend readiness was never established; the launch is BLOCKED' -Code 24
}
$dbInfo = Get-Item -LiteralPath $fixtureDb
Write-Observed "isolated db  $($dbInfo.Length) bytes"
Write-Pass 'backend database was created inside the isolated storage'

# Canonical containment: decided by resolved paths, not string prefixes.
if (-not (Test-CanonicalContainment -Parent $layout.Root -Child $fixtureDb)) {
    Stop-Campaign -Message "the isolated database is not canonically inside the campaign root: $fixtureDb" -Code 24
}
Write-Pass 'the isolated database is canonically inside the campaign root'

# Sustained startup: the condition must HOLD for the whole window.
#
# This previously called Wait-Until, which returns on the first sample where
# the condition is true - so it answered "did the backend become ready", not
# "did it stay ready". A backend that became ready and then died passed.
#
# It also inferred readiness from the database file plus the process being
# alive. NEITHER IS READINESS. The database exists from the first migration
# write, and a process can be alive while its channel is dead -- which is
# precisely what the native run showed: a live Electron window, a 135168-byte
# database, five sustained samples, and no authenticated desktop/backend
# readiness at all.
#
# An earlier version of this comment claimed the condition below "requires the
# channel endpoint to answer the WebSocket upgrade, so readiness is observed
# rather than assumed". That was false: the condition below is process alive
# plus database present, and the WebSocket does not exist until the owner pairs.
# The claim has been removed rather than left standing, because a comment that
# overstates what was checked is how the gap survived review.
# The condition reports its reason through the shared $state hashtable. Writing
# to a parameter would be lost: PowerShell binds by value, so the caller would
# only ever see the generic "failed at sample N".
# --------------------------------------------------------------------------
# The campaign previously required a bound channel listener here, and could
# therefore never pass. The listener does not exist until the owner presses
# "Pair private VS Code companion" in the running desktop: service.py creates the
# CodingTransport lazily inside create_pairing_code(). Demanding it before any
# interaction asked the campaign to observe the consequence of the step it had
# not yet reached.
#
# Readiness is therefore split into what is actually true at this point:
#
#   A. Process and storage     -- observable now, and required now.
#   B. Pairing                  -- an owner action, not an automated one.
#   C. Listener and WebSocket   -- only meaningful after B.
#
# This stage reports checkpoint 1 only. It verifies that the isolated session
# STARTS and that its isolation holds, then stops with the session running so
# the owner can pair. Transport readiness after pairing is a separate stage
# (Test-IsolatedPairing.ps1) against this same session: it cannot live here,
# because everything above this point launches a process, and a second
# invocation of this script would launch a SECOND instance rather than resume
# the first.
# --------------------------------------------------------------------------

# --- Startup prerequisites: process alive, storage created --------------------
# Named for what it measures. These are PREREQUISITES, not readiness: they are
# necessary and demonstrably not sufficient, and the authenticated readiness gate
# below is what actually stands between this stage and the pairing checkpoint.
$startup = Test-Sustained -DurationSeconds 5 -PollMilliseconds 1000 -Label 'startup prerequisites (process alive, storage present)' -Condition {
    param($state)
    Assert-Native04Offline
    if ($process.HasExited) {
        $state.Detail = 'the Electron process exited during the startup window'
        return $false
    }
    if (-not (Test-Path -LiteralPath $fixtureDb -PathType Leaf)) {
        $state.Detail = 'the isolated database disappeared during the startup window'
        return $false
    }
    return $true
}
if (-not $startup.Held) {
    Write-Evidence -CampaignRoot $layout.Root -Stage 'launch' -Status 'startup-not-sustained' -Data @{
        electronPid  = $process.Id
        samples      = $startup.Samples
        failures     = $startup.Failures
        firstFailure = $startup.FirstFailure
        elapsedSec   = $startup.ElapsedSeconds
    }
    Stop-Campaign -Message ("isolated startup did not hold for $($startup.Samples) samples " +
        "($($startup.Failures) failed; first: $($startup.FirstFailure))") -Code 24
}
Write-Evidence -CampaignRoot $layout.Root -Stage 'launch' -Status 'startup-sustained' -Data @{
    samples    = $startup.Samples
    failures   = $startup.Failures
    elapsedSec = $startup.ElapsedSeconds
}
Write-Pass "isolated startup held for $($startup.ElapsedSeconds) s across $($startup.Samples) samples"

# --------------------------------------------------------------------------
# 6b. Complete isolation verification -- BEFORE reporting awaiting-pairing
# --------------------------------------------------------------------------
# These checks used to sit after the channel-readiness gate, so a session that
# stopped at "awaiting-pairing" was reported before its profile containment,
# storage separation and workspace integrity had been examined at all. The
# owner was told the launch was isolated when only process-and-storage startup
# had been checked. They are now part of checkpoint 1, because they describe
# the launch, not the transport.
Write-Banner '6b. Isolation and workspace verification'

# Electron must be using the campaign profile, not the real one.
#
# This used to require `<electron-user-data>\aether` to exist. With a
# metadata-only launch the resolver redirects backend storage to the campaign
# database, so Electron may never materialize that subdirectory - the check
# demanded an incidental artifact of ordinary storage and would fail a correct
# launch. The isolation property is about WHERE the profile is, not whether one
# particular child directory appeared.
#
# What is asserted instead:
#   1. Electron was launched with --user-data-dir pointing at the campaign root
#      (checked at launch and recorded in the session record);
#   2. the campaign user-data directory exists and is canonically inside the
#      campaign root;
#   3. the ORDINARY profile location is not the campaign's storage - the
#      campaign database is inside the campaign root, and the real application
#      database is outside it.
$campaignProfile = $layout.Electron
if (-not (Test-Path -LiteralPath $campaignProfile -PathType Container)) {
    Write-Fail "the campaign Electron profile directory was never created: $campaignProfile"
    Stop-Campaign -Message 'the application did not use the isolated profile; launch is BLOCKED' -Code 24
}
if (-not (Test-CanonicalContainment -Parent $layout.Root -Child $campaignProfile)) {
    Write-Fail "the campaign profile is not canonically inside the campaign root: $campaignProfile"
    Stop-Campaign -Message 'the Electron profile escaped the campaign root; launch is BLOCKED' -Code 24
}
if (-not (Test-CanonicalContainment -Parent $layout.Root -Child $fixtureDb)) {
    Write-Fail "the campaign database is not canonically inside the campaign root: $fixtureDb"
    Stop-Campaign -Message 'the backend storage escaped the campaign root; launch is BLOCKED' -Code 24
}
# The real application database must be OUTSIDE the campaign, and must not have
# been created by this launch.
$ordinaryDb = Join-Path $env:APPDATA 'aether\tasks.sqlite3'
if ($ordinaryDb -and (Test-CanonicalContainment -Parent $layout.Root -Child $ordinaryDb)) {
    Write-Fail 'the ordinary application database resolved inside the campaign root'
    Stop-Campaign -Message 'ordinary storage and campaign storage are not separated' -Code 24
}
Write-Evidence -CampaignRoot $layout.Root -Stage 'launch' -Status 'isolation' -Data @{
    campaignProfile = $campaignProfile
    campaignDb      = $fixtureDb
    ordinaryDb      = if (Test-Path -LiteralPath $ordinaryDb) { $ordinaryDb } else { $null }
}
Write-Pass 'Electron profile and backend storage are both canonically inside the campaign root'

# The ordinary storage baseline captured before launch must already reproduce.
# It is compared, never rewritten: a baseline refreshed here would be the
# campaign grading itself, and the later checkpoints have nothing to compare to.
$ordinaryNow = Get-StorageFingerprint -Path $ordinaryAppDb
$storageComparison = Compare-StorageFingerprint -Expected $storageBaseline -Actual $ordinaryNow
if (-not $storageComparison.Ok) {
    Write-Fail 'the ordinary application storage baseline did not survive startup'
    foreach ($line in @(Format-StorageDifferences -Comparison $storageComparison)) { Write-Fail "  $line" }
    Stop-Campaign -Message ('ordinary application storage was modified during startup, or the ' +
        'recorded baseline is malformed; either way containment is unproven') -Code 32
}
Write-Pass "ordinary application storage is untouched by the launch ($(@($storageBaseline.files).Count) members)"

# Synthetic workspace must be untouched: the campaign observes, it does not edit.
#
# A hash-only check over the recorded keys detects modification but not
# addition: a file created during launch leaves every recorded hash intact. The
# comparison is therefore two-directional -- recorded files must survive
# unchanged AND nothing new may appear.
$workspaceComparison = Compare-WorkspaceInventory -WorkspacePath $workspace -Baseline $workspaceHashes
if ($workspaceComparison.Error) {
    Stop-Campaign -Message "the workspace baseline is unusable: $($workspaceComparison.Error)" -Code 25
}
if (-not $workspaceComparison.Ok) {
    Write-Fail 'the synthetic workspace changed during launch'
    foreach ($item in @($workspaceComparison.Added)) { Write-Fail "  added:   $item" }
    foreach ($item in @($workspaceComparison.Removed)) { Write-Fail "  removed: $item" }
    foreach ($item in @($workspaceComparison.Changed)) { Write-Fail "  changed: $item" }
    Stop-Campaign -Message 'synthetic workspace inventory drifted; the campaign is not observation-only' -Code 25
}
Write-Evidence -CampaignRoot $layout.Root -Stage 'launch' -Status 'workspace-integrity' -Data @{
    files  = @($workspaceHashes.Count)
    hashes = $workspaceHashes
}
Write-Pass "synthetic workspace hashes are unchanged ($($workspaceHashes.Count) files)"

# --------------------------------------------------------------------------
# 6c. Authenticated backend readiness -- REQUIRED before the pairing checkpoint
# --------------------------------------------------------------------------
<# Historical readiness and pairing instructions (retired).
# This gate exists because the native run reached "checkpoint 1 complete,
# awaiting owner pairing" with the desktop reporting backend_unavailable and a
# disconnected review surface. Everything above that point had passed: a live
# process, a 135168-byte database, five sustained samples, and passing isolation
# checks. None of those is authenticated communication, so checkpoint 1 could be
# reported complete while the desktop had never spoken to its backend.
#
# A database file is not evidence. A running process is not evidence. A bound
# TCP port is not evidence, and neither is a mock response. The only acceptable
# evidence is an independent observation made through the same authenticated
# protocol the application uses: a framed, MAC-verified, challenge-bound hello
# carrying the fresh bootstrap secret this launch generated.
#
# The campaign root holds no session credentials: the bootstrap lives only in
# Electron's memory and the child's stdin, is zeroed after use, and is never
# persisted. Re-deriving it here would require exactly the production change
# this stage must not make -- an interface exposing whether the authenticated
# handshake completed. So this gate does not fabricate an observation. It
# requires one, from a sanctioned source, and blocks the pairing checkpoint
# until it has one.
#
# Sanctioned source, and there is none yet: the intended answer is the isolated
# Electron application's own IPC reply to 'desktop:backend-status', produced by
# the BackendClient that owns the session. NOTHING WRITES THAT ANSWER TO DISK.
# Until something does, the file below has no legitimate producer, and a file
# with no legitimate producer cannot be evidence no matter what it contains --
# which is why a readiness file found here is reported as a finding rather than
# accepted. Readiness stays unproven, and the owner observation at the next
# checkpoint remains the only authenticated account.
$readinessPath = Join-Path $layout.Evidence 'backend-readiness.json'

# --------------------------------------------------------------------------
# Two different claims, reported separately.
#
#   process/storage readiness -- this script can establish it, and does.
#   authenticated readiness   -- this script CANNOT establish it, because the
#                                bootstrap lives only in Electron's memory and
#                                the child's stdin.
#
# They were previously collapsed into one gate that required
# backend-readiness.json to exist. No producer in this repository writes that
# file, so the gate was unsatisfiable: a healthy application, with a verified
# hello, would still have been stopped here. A gate a correct system cannot
# pass is not strictness, it is a defect.
#
# The correction keeps the claim honest instead of weakening it:
#
#   * the process/storage checkpoint is required, and is what checkpoint 1
#     certifies -- the scope line below already said it was not transport
#     readiness, and now the code agrees with the words;
#   * authenticated readiness is reported as its own fact, with two values that
#     this stage can actually reach: 'unproven' (no sanctioned observation was
#     recorded) and 'invalid' (a readiness file exists that cannot be
#     authenticated). There is deliberately no 'ready': no producer exists, so a
#     file claiming readiness is a finding, never evidence;
#   * 'unproven' does NOT stop the campaign, because the application is healthy
#     and the next checkpoint is where the owner can observe the truth;
#   * 'invalid' DOES stop it, because a readiness file that cannot be
#     authenticated is a fault to be understood, not an absence of evidence.
#
# Nothing here writes a readiness record. An absence is reported as an absence.
# --------------------------------------------------------------------------
$authenticatedReadiness = 'unproven'
$authenticatedDetail = 'no authenticated readiness observation was recorded for this campaign'

if (Test-Path -LiteralPath $readinessPath -PathType Leaf) {
    try {
        $readiness = Read-JsonFile $readinessPath
        $state = [string]$readiness.state
        $pidMatches = $false
        if ($null -ne $readiness.PSObject.Properties['electronPid']) {
            $pidMatches = ([int]$readiness.electronPid -eq [int]$process.Id)
        }
        # A file is NOT authenticated evidence, however it is shaped.
        #
        # This previously accepted `state: ready` bound to this pid as proof that
        # the hello verified. It is not: nothing in the application writes this
        # file, so the only way it can exist is that a human or a script created
        # it, and a hand-written record that says "ready" is an assertion rather
        # than an observation. Accepting it would make the gate satisfiable by
        # writing one line of JSON -- which is precisely the fabrication this
        # gate exists to prevent.
        #
        # So the file is read for DIAGNOSTIC value only: it is reported, and its
        # presence is recorded as a finding about the campaign rather than as
        # readiness. It never yields 'ready'.
        $authenticatedReadiness = 'invalid'
        $authenticatedDetail = ("an unproduced readiness file exists " +
            "(state '$state', pid matches: $pidMatches). No producer writes this file, so its " +
            'content cannot be authenticated evidence; it is reported as a finding, not accepted')
        Write-Fail $authenticatedDetail
    }
    catch {
        $authenticatedReadiness = 'invalid'
        $authenticatedDetail = "the readiness observation could not be read: $($_.Exception.Message)"
        Write-Fail $authenticatedDetail
    }
}
else {
    # Recorded, not remedied. This is the expected state given that no producer
    # exists, and it is exactly why the pairing checkpoint, not this one,
    # requires authenticated evidence.
    Write-Observed $authenticatedDetail
}

# A record that exists and disagrees with its own session is a fault. Absence is
# not. Only the former stops the campaign.
if ($authenticatedReadiness -eq 'invalid') {
    Write-Evidence -CampaignRoot $layout.Root -Stage 'launch' -Status 'backend-readiness-invalid' -Data @{
        electronPid     = $process.Id
        observationPath = $readinessPath
        detail          = $authenticatedDetail
    }
    Stop-Campaign -Message ('a backend readiness observation exists for this campaign but does ' +
        "not validate ($authenticatedDetail). Absence would be reported as absence; a record " +
        'that contradicts its own session is a fault that must be understood, not ignored.') -Code 25
}

# The process/storage checkpoint: what this stage can actually certify.
$processStorageReady = (
    ($null -ne $process) -and (-not $process.HasExited) -and
    (Test-Path -LiteralPath $layout.Database -PathType Leaf)
)
if (-not $processStorageReady) {
    Write-Evidence -CampaignRoot $layout.Root -Stage 'launch' -Status 'process-storage-unproven' -Data @{
        electronPid = $process.Id
        exited      = [bool]$process.HasExited
        database    = $layout.Database
    }
    Stop-Campaign -Code 26 -Message ('process/storage readiness could not be ' +
        'established: no live process or no database')
}
Write-Pass 'process/storage readiness established (live process, database present)'

Write-Evidence -CampaignRoot $layout.Root -Stage 'launch' -Status 'process-storage-readiness' -Data @{
    electronPid = $process.Id
    database    = $layout.Database
    established = $true
    scope       = 'a live isolated process and its created database; NOT authenticated transport'
}
Write-Evidence -CampaignRoot $layout.Root -Stage 'launch' -Status 'authenticated-readiness' -Data @{
    electronPid    = $process.Id
    readiness      = $authenticatedReadiness
    detail         = $authenticatedDetail
    observationPath = $readinessPath
    # Named so the operator is not left to guess what would satisfy it. No step
    # of this procedure asks anyone to create the record by hand.
    requires       = ('an authenticated channel.hello, MAC-verified and bound to this ' +
        "launch's bootstrap challenge, observed through the application's own status surface")
    producer       = ('none in this repository; see the producer/consumer contract in ' +
        'docs/engineering/WP03_NATIVE_METADATA_ONLY_PROCEDURE.md')
}

# No unconditional 'backend-readiness' record is written here.
#
# There used to be one, emitting state = 'ready' on every run -- including when
# the separately recorded authenticated state was 'unproven'. A record that says
# ready while the only other record says unproven is not evidence of readiness;
# it is a false success that a reader would reasonably rely on. The
# 'authenticated-readiness' record above is the honest one, and it is the only
# one this stage emits.

# Absence of a listener is the expected state before pairing, and it is recorded
# as an observation rather than merely assumed. If something IS listening before
# the owner has paired, that is either a stale process or a transport started by
# something other than the operator's action -- both worth stopping for.
$prePairingListeners = @(Get-ListeningPortOwners -Port $script:ChannelPort)
if ($prePairingListeners.Count -gt 0) {
    $treePre = @($process.Id) + @(Get-ProcessTree -RootId $process.Id)
    $foreignPre = @($prePairingListeners | Where-Object { $treePre -notcontains [int]$_ })
    if ($foreignPre.Count -gt 0) {
        Stop-Campaign -Message ("port $($script:ChannelPort) is owned by a process outside the campaign " +
            "before pairing: $($foreignPre -join ', ')") -Code 24
    }
    Write-Observed "channel listener already present before pairing: $($prePairingListeners -join ', ')"
    Write-Pass 'a listener exists and is owned by the campaign tree'
}
else {
    Write-Observed "no listener on $($script:ChannelPort) -- expected before the owner pairs"
}

# Everything checkpoint 1 can establish, recorded once, before the stop.
Write-Evidence -CampaignRoot $layout.Root -Stage 'launch' -Status 'awaiting-pairing' -Data @{
    electronPid     = $process.Id
    channelPort     = $script:ChannelPort
    listenerPresent = ($prePairingListeners.Count -gt 0)
    authenticatedReadiness = $authenticatedReadiness
    # Pairing is NOT the next action. The next action is the owner observing the
    # running application's own backend status; pairing requires separate owner
    # authorization after readiness evidence exists.
    ownerAction     = ('observe the backend status in the running desktop window and report it; ' +
        'do NOT pair yet')
    nextStage       = ('owner observation of authenticated readiness, then separate owner ' +
        'authorization before Test-IsolatedPairing.ps1')
    scope           = 'process/storage startup, isolation and workspace integrity; NOT transport readiness'
}

Write-Banner 'Checkpoint 1 complete: process/storage startup verified'
Write-Host ''
Write-Host '  Verified: artifacts, source, isolated startup, profile and storage' -ForegroundColor Green
Write-Host '  containment, ordinary-storage baseline, workspace hashes.' -ForegroundColor Green
Write-Host ''
Write-Host ('  Authenticated desktop/backend readiness: ' + $authenticatedReadiness.ToUpperInvariant()) -ForegroundColor Yellow
if ($authenticatedReadiness -eq 'unproven') {
    Write-Host '  No authenticated-readiness observation exists for this campaign. That is' -ForegroundColor Yellow
    Write-Host '  reported as an absence, not as a failure, and not as a success. A live' -ForegroundColor Yellow
    Write-Host '  process, a database file and a bound port are not authenticated readiness.' -ForegroundColor Yellow
}
Write-Host ''
Write-Host '  PAIRING IS NOT THE NEXT STEP.' -ForegroundColor Yellow
Write-Host '  Do not pair yet. Readiness evidence must exist and be reviewed first,' -ForegroundColor Yellow
Write-Host '  and pairing requires separate owner authorization after that review.' -ForegroundColor Yellow
Write-Host ''
Write-Host '  OWNER ACTION REQUIRED (this stage does not do it for you):' -ForegroundColor Yellow
Write-Host '    1. Bring the isolated desktop window to the foreground.' -ForegroundColor Yellow
Write-Host '    2. Observe the application''s own backend status in that window, and' -ForegroundColor Yellow
Write-Host '       report what it shows. Do NOT pair, and do not create or edit any' -ForegroundColor Yellow
Write-Host '       readiness file: a hand-written record is not evidence.' -ForegroundColor Yellow
Write-Host '    3. Stop and wait for review. This procedure does not tell you to pair.' -ForegroundColor Yellow
Write-Host ''
Write-Host '  WHEN pairing is authorized, it produces a one-time code. Type it only into' -ForegroundColor Yellow
Write-Host '  the isolated VS Code when it prompts. Do NOT copy it into a terminal, a' -ForegroundColor Yellow
Write-Host '  chat, a log or this repository: it is a session credential.' -ForegroundColor Yellow
Write-Host ''
Write-Host '  No pairing command is printed here on purpose. Pairing is a separate,' -ForegroundColor Gray
Write-Host '  authorized step after readiness evidence has been reviewed:' -ForegroundColor Gray
Write-Host '    Test-IsolatedPairing.ps1 -CampaignRoot <this campaign> -CandidateCommit <candidate>' -ForegroundColor Gray
Write-Host '  Do not run it from this output.' -ForegroundColor Gray
Write-Host ''
Write-Host '  Shutdown is separate and stays under your control:' -ForegroundColor Gray
Write-Host "    Stop-IsolatedSession.ps1 -CampaignRoot $($layout.Root)" -ForegroundColor Gray
Write-Host ''
#>

# Evidence comes from the launched main process only after a verified hello and ping.
$startupPhase = 'authenticated-startup'
if (-not (Wait-Until -TimeoutSeconds 30 -Condition {
    Assert-Native04Offline
    if ($process.HasExited) { throw 'Electron exited before authenticated startup.' }
    (Get-Wp03PathKind $nativeEvidence['desktop-startup']) -eq 'file'
})) {
    Stop-Campaign -Message 'No session-bound authenticated desktop startup evidence was produced.' -Code 24
}
$startupPath = $nativeEvidence['desktop-startup']
$startupSha = Get-Sha256 $startupPath
$authenticated = Read-Wp03JsonEvidence -Path $startupPath -Label 'Authenticated desktop startup' -ExpectedSha256 $startupSha
Assert-Native04SessionBinding $authenticated $authenticated $launchSha
$startupAt = ConvertFrom-Native04Utc $authenticated.at
if ($authenticated.schema -cne 'wp03-desktop-startup/1' -or $authenticated.authenticated -isnot [bool] -or
    -not $authenticated.authenticated -or $authenticated.syntheticPing -isnot [bool] -or -not $authenticated.syntheticPing -or
    $authenticated.profile -ne $layout.Electron -or $authenticated.desktopPid -ne $process.Id -or $startupAt -lt $process.StartTime.ToUniversalTime() -or
    $startupAt -gt [DateTimeOffset]::UtcNow -or -not (Test-ProcessIdentity $electronIdentity $process.Id -Process $process)) {
    Stop-Campaign -Message 'Authenticated desktop startup does not match this Electron process.' -Code 24
}
$backendIdentity = Get-ProcessIdentity $authenticated.backendPid
$runtimeIdentity = Get-ProcessIdentity $authenticated.backendRuntimePid
if ($null -eq $backendIdentity -or $backendIdentity.parentProcessId -ne $process.Id -or
    $backendIdentity.executablePath -ne $pythonExe -or $backendIdentity.executableSha256 -ne $ExpectedPythonLauncherSha256 -or
    $null -eq $runtimeIdentity -or $runtimeIdentity.parentProcessId -ne $authenticated.backendPid -or
    $runtimeIdentity.executablePath -ne $pythonRuntime -or $runtimeIdentity.executableSha256 -ne $ExpectedPythonSha256 -or
    $backendIdentity.startTimeTicks -lt $created.startTimeTicks -or $runtimeIdentity.startTimeTicks -lt $backendIdentity.startTimeTicks -or
    $runtimeIdentity.startTimeTicks -gt $startupAt.UtcDateTime.Ticks -or
    -not (Test-ProcessIdentity $backendIdentity $authenticated.backendPid) -or
    -not (Test-ProcessIdentity $runtimeIdentity $authenticated.backendRuntimePid)) {
    Stop-Campaign -Message 'Authenticated backend is not the pinned child of this Electron process.' -Code 24
}
Assert-Native04NoListener
Assert-Native04Offline
$null = Test-CampaignPathBudget $layout.Root
$currentWorkspace = Get-VSCodeWorkspaceState $paths.Workspace
Assert-VSCodeLaunchContract $layout $currentWorkspace $CandidateCommit $launchSha
Assert-Native04Digest $paths.Preparation $ExpectedPreparationRecordSha256
Assert-Native04Artifacts $repo $identity
Assert-Native04DesktopOutputs $repo $CandidateCommit $nativeEvidence['desktop-outputs'] $ExpectedDesktopOutputsSha256
$null = Assert-OrdinaryVSCodeStatePreserved -Baseline $preparation.ordinaryStateBaseline
Assert-Native04Digest $nativeEvidence['desktop-attempt'] $attemptSha
Assert-Native04Digest $nativeEvidence['desktop-process'] $desktopProcessSha
Assert-Native04Digest $artifactPath $artifactIdentitySha
Assert-Native04Digest $sessionPath $sessionSha
Assert-Native04Digest $startupPath $startupSha
Assert-Native04Digest $EnvironmentReviewPath $ExpectedEnvironmentReviewSha256
Assert-Native04Offline
Write-Native04Record $nativeEvidence['desktop-verified'] ([ordered]@{
    schema = 'wp03-desktop-verified/2'; candidateCommit = $CandidateCommit
    environmentSha256 = $ExpectedEnvironmentReviewSha256; desktopProcessSha256 = $desktopProcessSha
    preparationSha256 = $ExpectedPreparationRecordSha256; launchContractSha256 = $launchSha
    sessionSha256 = $sessionSha; startupSha256 = $startupSha; desktopAttemptSha256 = $attemptSha
    desktopOutputsSha256 = $ExpectedDesktopOutputsSha256; artifactIdentitySha256 = $artifactIdentitySha
    backendIdentity = $backendIdentity; backendRuntimeIdentity = $runtimeIdentity
})
$desktopVerified = $true
Write-Pass 'Verified isolated process/storage startup and authenticated synthetic ping.'
Write-Output "WP03-DESKTOP-VERIFICATION-SHA256=$(Get-Sha256 $nativeEvidence['desktop-verified'])"
Write-Host 'Stop for review. VS Code installation, GUI launch, and pairing each require their own owner checkpoint.' -ForegroundColor Yellow

exit 0
} finally {
    try {
        if ($attemptSha -and -not $desktopVerified) {
            Write-Native04Record $nativeEvidence['desktop-failure'] ([ordered]@{
                schema = 'wp03-desktop-failure/1'; attemptSha256 = $attemptSha; launchContractSha256 = $launchSha
                processSha256 = $desktopProcessSha; phase = $startupPhase; observedExit = Get-Native04ObservedExit $process
                at = [DateTime]::UtcNow.ToString('o')
            })
            Write-Host "WP03-DESKTOP-FAILURE-SHA256=$(Get-Sha256 $nativeEvidence['desktop-failure'])"
        }
    } finally {
        if ($null -ne $process) { $process.Dispose() }
        if ($null -ne $runtimeImage) { $runtimeImage.Dispose() }
        if ($null -ne $pythonImage) { $pythonImage.Dispose() }
        $mutex.ReleaseMutex()
        $mutex.Dispose()
    }
}
