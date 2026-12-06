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

  .PARAMETER AwaitPairing
      Adds the post-pairing checkpoint. Without it the script verifies isolated
      startup and STOPS with exit 0, leaving the session running so the owner can
      pair from the isolated desktop window. With it the script additionally
      requires, sustained for PairingTimeoutSeconds, a listener on the channel
      port owned by this campaign's process tree AND a WebSocket upgrade.

      The listener is created lazily by production code inside
      create_pairing_code(), which runs only when the owner clicks the pairing
      button. It cannot exist at startup. This script never pairs on the owner's
      behalf: it holds no pairing key and requests no code.

  .EXAMPLE
      .\Start-IsolatedSession.ps1 -CampaignRoot D:\...\AETHER-Phase2-Fixture-cp13-... `
          -CandidateCommit <sha> -AcknowledgeNotAuthorized

      Checkpoint 1. Verifies startup and stops at the owner pairing boundary.

  .EXAMPLE
      .\Start-IsolatedSession.ps1 -CampaignRoot D:\... -CandidateCommit <sha> `
          -AcknowledgeNotAuthorized -AwaitPairing

      Run AFTER the owner has paired in the isolated window. Adds listener
      ownership and sustained WebSocket readiness.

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
      24  the startup window did not hold (process, storage or port)
      25  -AwaitPairing was supplied and the channel window did not hold
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$CampaignRoot,
    [Parameter(Mandatory = $true)][string]$CandidateCommit,
    [Parameter(Mandatory = $true)][switch]$AcknowledgeNotAuthorized,
    # Resume listener verification rather than stopping at the pairing checkpoint.
    # Production creates the channel listener lazily when the owner clicks "Pair
    # private VS Code companion", so it cannot exist before that action. Without
    # this switch the script verifies isolated startup, reports the exact owner
    # action and exits, leaving the session running. It never pairs on the owner's
    # behalf: no pairing code is requested and no context is authorized.
    [switch]$AwaitPairing,
    [int]$PairingTimeoutSeconds = 120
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
    Stop-Campaign -Message "electron runtime is missing: $electronExe (run Prepare-Candidate.ps1)" -Code 11
}
$pythonExe = (Get-Command python).Source
if (-not [System.IO.Path]::IsPathRooted($pythonExe)) {
    Stop-Campaign -Message "could not resolve an absolute python.exe (got '$pythonExe')" -Code 11
}
Write-Observed "electron   $electronExe"
Write-Observed "python     $pythonExe"

# Revalidate the source checkout IMMEDIATELY before launch, not only at prepare
# time. Preparation can be hours old: a file edited between prepare and launch
# would make every hash in the identity record describe something that is no
# longer what runs.
$repoStatus = & git -C $repo status --porcelain 2>&1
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
    storageBaseline = $storageBaseline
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
$artifactIdentity | ConvertTo-Json -Depth 10 | Set-Content -LiteralPath $artifactPath -Encoding UTF8
Write-Observed "electron sha256    $($electronIdentity.sha256)"
Write-Observed "backend tree       $backendTreeSha256 ($($backendModules.Count) files)"
Write-Observed "desktop sources    $($desktopHashes.Count) files"
Write-Observed "canonical vsix     $($vsixCanonical.sha256)"
Write-Pass "artifact identity written to $artifactPath"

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

# Ownership evidence is recorded IMMEDIATELY, before any later startup check can
# fail. A failure after launch used to leave a running process with no session
# record, so nothing could ever identify or clean it up.
$electronIdentity = Get-ProcessIdentity -ProcessId $process.Id
if ($null -eq $electronIdentity) {
    Stop-Campaign -Message 'the launched Electron process has no durable identity; refusing to continue' -Code 23
}
if ([string]::IsNullOrWhiteSpace([string]$electronIdentity.executableSha256)) {
    Stop-Campaign -Message 'the launched Electron executable could not be hashed; ownership cannot be proven' -Code 23
}

# Descendants created after this snapshot are handled at shutdown by
# re-enumeration plus identity revalidation, never by trusting this list.
$processIdentities = @(Get-OwnedProcessSet -RootId $process.Id)
$initialTree = @($processIdentities | ForEach-Object { [int]$_.processId })

$sessionRecord = [ordered]@{
    schema             = 'wp03-session/2'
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
}
$sessionPath = Join-Path $layout.Evidence 'session.json'
$sessionRecord | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $sessionPath -Encoding UTF8
Write-Pass "session ownership recorded for $($initialTree.Count) process(es)"

# --------------------------------------------------------------------------
# 6. Verify the launch is isolated and alive
# --------------------------------------------------------------------------
Write-Banner '6. Isolation verification'

if (-not (Wait-Until -Condition { -not $process.HasExited } -TimeoutSeconds 20)) {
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
# alive. Neither is readiness: the database exists from the first migration
# write, and a process can be alive while its channel is dead. The condition
# below requires the channel endpoint to answer the WebSocket upgrade, so readiness
# is observed rather than assumed.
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
# In STRICT mode (default) the campaign stops here with status 'awaiting-pairing'
# and reports the exact owner instruction. Everything already verified stays
# verified; nothing is claimed that has not happened.
# --------------------------------------------------------------------------

# --- A. Startup readiness: process alive, storage created, no listener ---------
$startup = Test-Sustained -DurationSeconds 5 -PollMilliseconds 1000 -Label 'isolated startup readiness' -Condition {
    param($state)
    $live = Get-Process -Id $process.Id -ErrorAction SilentlyContinue
    if ($null -eq $live -or $live.HasExited) {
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

if (-not $AwaitPairing) {
    Write-Evidence -CampaignRoot $layout.Root -Stage 'launch' -Status 'awaiting-pairing' -Data @{
        electronPid     = $process.Id
        channelPort     = $script:ChannelPort
        listenerPresent = ($prePairingListeners.Count -gt 0)
        ownerAction     = 'click "Pair private VS Code companion" in the running desktop window'
        nextStage       = 'Start-IsolatedSession.ps1 -AwaitPairing -PairingTimeoutSeconds <n>'
    }
    Write-Banner 'Checkpoint 2 reached: owner-authorized pairing'
    Write-Host ''
    Write-Host '  Isolated startup is verified. The channel listener does not exist yet,' -ForegroundColor White
    Write-Host '  because production starts it lazily when the owner pairs:' -ForegroundColor White
    Write-Host ''
    Write-Host '    backend/aether/channel/service.py  create_pairing_code()' -ForegroundColor Gray
    Write-Host ''
    Write-Host '  OWNER ACTION REQUIRED (this stage does not do it for you):' -ForegroundColor Yellow
    Write-Host '    1. Bring the isolated desktop window to the foreground.' -ForegroundColor Yellow
    Write-Host '    2. Click "Pair private VS Code companion".' -ForegroundColor Yellow
    Write-Host '    3. Record the one-time code shown, then press Cancel or Copy.' -ForegroundColor Yellow
    Write-Host ''
    Write-Host '  Then resume listener verification with:' -ForegroundColor Yellow
    Write-Host "    Start-IsolatedSession.ps1 -CampaignRoot $($layout.Root) -CandidateCommit $($CandidateCommit.Substring(0,12)) -AwaitPairing" -ForegroundColor White
    Write-Host ''
    Write-Host '  The session is left running so the owner can act. Stop it with' -ForegroundColor Gray
    Write-Host '  Stop-IsolatedSession.ps1 -CampaignRoot <same root>.' -ForegroundColor Gray
    exit 0
}

# --- C. Listener and sustained WebSocket readiness, after the owner paired -----
Write-Banner 'Checkpoint 3: listener ownership and sustained WebSocket readiness'
$sustained = Test-Sustained -DurationSeconds 15 -PollMilliseconds 1000 -Label 'sustained channel readiness' -Condition {
    param($state)
    $live = Get-Process -Id $process.Id -ErrorAction SilentlyContinue
    if ($null -eq $live -or $live.HasExited) {
        $state.Detail = 'the Electron process exited during the sustained window'
        return $false
    }
    if (-not (Test-Path -LiteralPath $fixtureDb -PathType Leaf)) {
        $state.Detail = 'the isolated database disappeared during the sustained window'
        return $false
    }
    $owner = @(Get-ListeningPortOwners -Port $script:ChannelPort)
    if ($owner.Count -eq 0) {
        $state.Detail = "no listener on channel port $($script:ChannelPort) -- has the owner paired yet?"
        return $false
    }
    $treeNow = @($process.Id) + @(Get-ProcessTree -RootId $process.Id)
    $foreignNow = @($owner | Where-Object { $treeNow -notcontains [int]$_ })
    if ($foreignNow.Count -gt 0) {
        $state.Detail = "channel port owned by a process outside the campaign: $($foreignNow -join ', ')"
        return $false
    }
    # A completed WebSocket upgrade proves the server answers; it does not prove
    # authentication. This is not authenticated readiness: that needs a pairing key
    # this script does not hold, and is proven by the application's own handshake.
    # Claiming it here would be claiming something this script cannot see.
    $channel = Test-ChannelEndpoint -Port $script:ChannelPort -TimeoutMilliseconds 2000
    if (-not $channel.Ok) {
        $state.Detail = "channel endpoint did not answer: $($channel.Detail)"
        return $false
    }
    return $true
}
if (-not $sustained.Held) {
    Write-Evidence -CampaignRoot $layout.Root -Stage 'launch' -Status 'channel-not-sustained' -Data @{
        electronPid  = $process.Id
        samples      = $sustained.Samples
        failures     = $sustained.Failures
        firstFailure = $sustained.FirstFailure
        elapsedSec   = $sustained.ElapsedSeconds
    }
    Stop-Campaign -Message ("channel readiness did not hold for $($sustained.Samples) samples " +
        "($($sustained.Failures) failed; first: $($sustained.FirstFailure))") -Code 24
}
Write-Evidence -CampaignRoot $layout.Root -Stage 'launch' -Status 'channel-sustained' -Data @{
    samples    = $sustained.Samples
    failures   = $sustained.Failures
    elapsedSec = $sustained.ElapsedSeconds
}
Write-Pass "channel readiness held for $($sustained.ElapsedSeconds) s across $($sustained.Samples) samples"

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

# Listener ownership: the port must be held by a process we started.
#
# A free-port precheck is not enough: if the campaign never binds, "a listener
# exists" and "our listener exists" would be the same observation. This asserts
# the owner is inside our own tree.
$listenerOwners = @(Get-ListeningPortOwners -Port $script:ChannelPort)
$ownedPids = @($process.Id) + @(Get-ProcessTree -RootId $process.Id)
$foreign = @($listenerOwners | Where-Object { $ownedPids -notcontains [int]$_ })
if ($listenerOwners.Count -eq 0) {
    Write-Fail "no listener on channel port $($script:ChannelPort); backend readiness is unproven"
    Stop-Campaign -Message 'listener ownership could not be established' -Code 24
}
if ($foreign.Count -gt 0) {
    Write-Fail "channel port $($script:ChannelPort) is owned by process(es) outside the campaign: $($foreign -join ', ')"
    Stop-Campaign -Message 'a foreign process owns the channel port; isolation is not established' -Code 24
}
Write-Pass "channel port $($script:ChannelPort) is owned by the campaign tree"

# Synthetic workspace must be untouched: the campaign observes, it does not edit.
$workspaceDrift = @()
foreach ($expected in @($workspaceHashes.GetEnumerator())) {
    if (-not (Test-Path -LiteralPath $expected.Key -PathType Leaf)) {
        $workspaceDrift += "missing:$($expected.Key)"
        continue
    }
    if ((Get-Sha256 -Path $expected.Key) -ne $expected.Value) { $workspaceDrift += $expected.Key }
}
if ($workspaceDrift.Count -gt 0) {
    Write-Fail "the synthetic workspace changed during launch: $($workspaceDrift -join ', ')"
    Stop-Campaign -Message 'synthetic workspace hashes drifted; the campaign is not observation-only' -Code 25
}
Write-Pass 'synthetic workspace hashes are unchanged'

Write-Evidence -CampaignRoot $layout.Root -Stage 'launch' -Status 'running' -Data @{
    electronPid    = $process.Id
    tree           = $ownedPids
    listenerOwners = $listenerOwners
    isolatedDb     = $fixtureDb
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
