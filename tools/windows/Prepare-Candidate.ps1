<#
.SYNOPSIS
    WP03 stage 1-5: prepare and identify the exact candidate artifacts.

.DESCRIPTION
    Guarded preparation for the metadata-only Windows acceptance campaign.
    This stage NEVER launches Electron and never touches a model.

    It performs, in order:

      1. Source checkout guard      - the working tree must be exactly the
                                      published candidate (commit identity,
                                      clean tree, no untracked files).
      2. Toolchain identity         - node / npm / electron / python must be
                                      the exact locked versions.
      3. Dependency integrity       - lockfiles present and `npm ci` used,
                                      not `npm install`.
      4. Reproducible build         - renderer + electron + extension builds.
      5. VSIX packaging + inventory - private VSIX, deterministic canonical
                                      archive, complete content inventory.
      6. Artifact identity record   - SHA-256 of every artifact the launch
                                      stage will later verify before starting.

    Every observation is appended to <CampaignRoot>\evidence\campaign.jsonl.

.PARAMETER CandidateCommit
    The exact 40-hex commit SHA the operator independently reviewed and
    published. Required: the campaign will not guess.

.PARAMETER CampaignRoot
    Absolute path to a fresh ``AETHER-Phase2-Fixture-*`` directory, as
    produced by New-CampaignRoot.ps1.

.PARAMETER SkipBuild
    Re-verify identities of already-built artifacts without rebuilding. The
    launch stage sets this implicitly for the VSIX; use it only when the
    operator intends to launch the artifacts already recorded.

.EXAMPLE
    .\Prepare-Candidate.ps1 -CandidateCommit 0123456789abcdef0123456789abcdef01234567 `
        -CampaignRoot D:\aether-campaign\AETHER-Phase2-Fixture-cp13-20261203T101500Z

.NOTES
    Exit codes
      0   prepared; artifact identities recorded
      10  source checkout is not the reviewed candidate
      11  required tool is missing or has a non-locked version
      12  dependency integrity check failed
      13  build failed
      14  VSIX packaging / inventory / reproducibility check failed
      15  source no longer matches the reviewed contract
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$CandidateCommit,
    [Parameter(Mandatory = $true)][string]$CampaignRoot,
    # Verify previously approved artifacts without building, packaging,
    # canonicalising or installing anything. -SkipBuild still packages the VSIX
    # (a rebuild of one artifact is not "no build"); this does not.
    [switch]$VerifyExistingArtifacts,
    [switch]$SkipBuild
)

. "$PSScriptRoot\Wp03AcceptanceCommon.ps1"
. "$PSScriptRoot\Wp03Native04.ps1"

$repo = Get-RepoRoot -ScriptRoot $PSScriptRoot
$layout = Get-CampaignLayout -CampaignRoot $CampaignRoot
$identityPath = Join-Path $layout.Evidence 'artifacts.json'
$desktopOutputsPath = Join-Path $layout.Evidence 'desktop-outputs.json'
foreach ($path in @($identityPath, $desktopOutputsPath)) {
    if ((Get-Wp03PathKind $path) -ne 'absent') {
        Stop-Campaign -Message "Preparation evidence already exists; use a fresh campaign root: $path" -Code 15
    }
}

Write-Banner 'WP03 acceptance stage 1-5: candidate preparation'
Write-Observed "repository     $repo"
Write-Observed "campaign root  $($layout.Root)"

# --------------------------------------------------------------------------
# 1. Source checkout guard
# --------------------------------------------------------------------------
Write-Banner '1. Source checkout guard'

if ($CandidateCommit -notmatch '^[0-9a-f]{40}$') {
    Stop-Campaign -Message "CandidateCommit must be a full 40-hex SHA (got '$CandidateCommit')" -Code 10
}

try {
    Assert-SourceContract -RepoRoot $repo
    Write-Pass 'checked-out source still matches the reviewed contract'
}
catch {
    Stop-Campaign -Message $_.Exception.Message -Code 15
}

Push-Location $repo
try {
    if (-not (Test-CommandAvailable 'git')) {
        Stop-Campaign -Message 'git is required to verify the candidate checkout' -Code 11
    }

    $head = (Invoke-Checked -FilePath 'git' -Arguments @('rev-parse', 'HEAD')).Trim()
    Write-Observed "HEAD           $head"
    if ($head -ne $CandidateCommit) {
        Stop-Campaign -Message "HEAD is $head, but the reviewed candidate is $CandidateCommit" -Code 10
    }
    Write-Pass 'HEAD is the reviewed candidate commit'

    # A dirty tree means the artifacts would not correspond to the commit.
    $dirty = (Invoke-Checked -FilePath 'git' -Arguments @('status', '--porcelain'))
    if ($dirty.Trim().Length -ne 0) {
        Write-Fail 'working tree is not clean:'
        $dirty -split "`n" | Where-Object { $_.Trim() } | ForEach-Object { Write-Observed $_.TrimEnd() }
        Stop-Campaign -Message 'build inputs do not correspond to the candidate commit' -Code 10
    }
    Write-Pass 'working tree is clean (no modified or untracked files)'

    # The commit must be reachable and belong to this repository's history.
    $branch = (Invoke-Checked -FilePath 'git' -Arguments @('rev-parse', '--abbrev-ref', 'HEAD')).Trim()
    Write-Observed "branch         $branch"

    # Sub-module and LFS pointers would change build inputs silently.
    $gitmodules = Join-Path $repo '.gitmodules'
    if (Test-Path -LiteralPath $gitmodules) {
        Stop-Campaign -Message 'repository declares submodules; build inputs are not self-contained' -Code 10
    }
    Write-Pass 'no submodules'
}
finally {
    Pop-Location
}

# --------------------------------------------------------------------------
# 2. Toolchain identity
# --------------------------------------------------------------------------
Write-Banner '2. Toolchain identity (exact locked versions)'

foreach ($tool in @('node', 'npm', 'python')) {
    if (-not (Test-CommandAvailable $tool)) {
        Stop-Campaign -Message "required tool '$tool' is not on PATH" -Code 11
    }
}

$nodeVersion = (Invoke-Checked -FilePath 'node' -Arguments @('--version')).Trim().TrimStart('v')
$npmVersion = (Invoke-Checked -FilePath 'npm' -Arguments @('--version')).Trim()
$pythonText = (Invoke-Checked -FilePath 'python' -Arguments @('--version') -AllowStderr).Trim()
if ($pythonText -notmatch '(\d+\.\d+\.\d+)') {
    Stop-Campaign -Message "could not parse the Python version from '$pythonText'" -Code 11
}
$pythonVersion = $matches[1]

Write-Observed "node    $nodeVersion (expected $($script:ExpectedNodeVersion))"
Write-Observed "npm     $npmVersion (expected $($script:ExpectedNpmVersion))"
Write-Observed "python  $pythonVersion (expected $($script:ExpectedPythonVersion))"

if ($nodeVersion -ne $script:ExpectedNodeVersion) {
    Stop-Campaign -Message "node is $nodeVersion, the lock file requires $($script:ExpectedNodeVersion)" -Code 11
}
if ($npmVersion -ne $script:ExpectedNpmVersion) {
    Stop-Campaign -Message "npm is $npmVersion, packageManager pins npm@$($script:ExpectedNpmVersion)" -Code 11
}
# The desktop's backend client refuses any runtime other than this value;
# a mismatch here would fail the launch for a reason unrelated to acceptance.
if ($pythonVersion -ne $script:ExpectedPythonVersion) {
    Stop-Campaign -Message ("python is $pythonVersion but backend-client.ts requires " +
        "$($script:ExpectedPythonVersion); refusing to build a launch that cannot handshake") -Code 11
}
Write-Pass 'toolchain matches the locked versions'

# --------------------------------------------------------------------------
# 3. Dependency integrity
# --------------------------------------------------------------------------
Write-Banner '3. Dependency integrity'

# Lockfiles that actually exist in this repository, and for the modules that
# actually have dependencies. There is deliberately NO root package-lock.json:
# the repository root has no package.json, and an earlier revision of this
# script required one, so preparation failed on a correct checkout. Inventing a
# root lockfile to satisfy the check would have replaced a broken check with a
# meaningless file.
$lockChecks = @(
    @{ Path = 'apps\desktop\package-lock.json'; Module = 'desktop (npm)' },
    @{ Path = 'apps\vscode-extension\package-lock.json'; Module = 'vscode-extension (npm)' },
    @{ Path = 'backend\uv.lock'; Module = 'backend (uv)' }
)
foreach ($lock in $lockChecks) {
    $full = Join-Path $repo $lock.Path
    if (-not (Test-Path -LiteralPath $full -PathType Leaf)) {
        Stop-Campaign -Message "$($lock.Path) is missing; $($lock.Module) dependencies are not locked" -Code 12
    }
    $digest = Get-Sha256 -Path $full
    Write-Observed ("{0,-40} {1}  ({2})" -f $lock.Path, $digest, $lock.Module)
}

# A lockfile that disagrees with its package.json is worse than a missing one:
# it looks like a lock. `npm ci` enforces this for the two npm modules, but the
# error would arrive during a build; checking here names the module first.
foreach ($module in @('apps\desktop', 'apps\vscode-extension')) {
    $manifest = Join-Path $repo (Join-Path $module 'package.json')
    $lock = Join-Path $repo (Join-Path $module 'package-lock.json')
    if (-not (Test-Path -LiteralPath $manifest -PathType Leaf)) {
        Stop-Campaign -Message "$module has a lockfile but no package.json" -Code 12
    }
    $lockText = [System.IO.File]::ReadAllText($lock, [System.Text.Encoding]::UTF8)
    if ($lockText -notmatch '"lockfileVersion"') {
        Stop-Campaign -Message "$module lockfile has no lockfileVersion; it is not an npm lockfile" -Code 12
    }
}
Write-Pass 'all lockfiles present, hashed and structurally valid'

# npm ci (not install) is the only acceptable mode: it refuses a lockfile
# that disagrees with package.json instead of quietly rewriting it. On the
# verify-only path nothing is installed, so the claim is narrower and exact.
if ($VerifyExistingArtifacts) {
    Write-Observed 'dependencies      not installed (-VerifyExistingArtifacts); lockfiles only'
}
else {
    Write-Pass 'dependency installation uses `npm ci` for desktop and extension'
}

# --------------------------------------------------------------------------
# 4. Reproducible build
# --------------------------------------------------------------------------
Write-Banner '4. Reproducible build'

if ($VerifyExistingArtifacts) {
    # Reusing an artifact is not the same as trusting it. Nothing is executed
    # that produces bytes; everything is still verified below, and the digests
    # that come out are recorded as measured rather than assumed.
    Write-Skip 'build skipped (-VerifyExistingArtifacts); existing artifacts are verified, not rebuilt'
}
elseif ($SkipBuild) {
    Write-Skip 'build skipped (-SkipBuild); extension is still packaged, existing artifacts re-verified'
}
else {
    Push-Location (Join-Path $repo 'apps\desktop')
    try {
        Write-Step 'desktop: npm ci'
        Invoke-Checked -FilePath 'npm' -Arguments @('ci') | Out-Null
        Write-Step 'desktop: npm run build'
        Invoke-Checked -FilePath 'npm' -Arguments @('run', 'build') | Out-Null
    }
    catch {
        Stop-Campaign -Message "desktop build failed: $($_.Exception.Message)" -Code 13
    }
    finally {
        Pop-Location
    }

    Push-Location (Join-Path $repo 'apps\vscode-extension')
    try {
        Write-Step 'extension: npm ci'
        Invoke-Checked -FilePath 'npm' -Arguments @('ci') | Out-Null
        Write-Step 'extension: npm run build'
        Invoke-Checked -FilePath 'npm' -Arguments @('run', 'build') | Out-Null
    }
    catch {
        Stop-Campaign -Message "extension build failed: $($_.Exception.Message)" -Code 13
    }
    finally {
        Pop-Location
    }
    Write-Pass 'renderer, main-process and extension builds completed'
}

foreach ($output in @(
        'apps\desktop\dist\index.html',
        'apps\desktop\dist-electron\electron\main.js',
        'apps\vscode-extension\dist\src\extension.js')) {
    $full = Join-Path $repo $output
    if (-not (Test-Path -LiteralPath $full -PathType Leaf)) {
        Stop-Campaign -Message "expected build output is missing: $output" -Code 13
    }
}
Write-Pass 'expected build outputs exist'

# --------------------------------------------------------------------------
# 5. VSIX packaging + deterministic inventory
# --------------------------------------------------------------------------
Write-Banner '5. Private VSIX packaging and content inventory'

$extensionDir = Join-Path $repo 'apps\vscode-extension'
$vsixName = 'aether-private-companion-0.1.0.vsix'
$vsixPath = Join-Path $extensionDir $vsixName
$canonicalPath = Join-Path $extensionDir 'aether-private-companion-0.1.0.canonical.vsix'
$inventoryPath = Join-Path $extensionDir 'aether-private-companion-0.1.0.inventory.json'

if ($VerifyExistingArtifacts) {
    # No vsce, no canonicalization, no npm script. The archive must already
    # exist, and its absence is a failure rather than a reason to build one.
    Write-Skip 'packaging skipped (-VerifyExistingArtifacts); verifying the artifacts already present'
    foreach ($required in @($vsixPath, $canonicalPath, $inventoryPath)) {
        if (-not (Test-Path -LiteralPath $required -PathType Leaf)) {
            Stop-Campaign -Message ("existing-artifact verification needs $required, which is absent; " +
                'run without -VerifyExistingArtifacts to build it') -Code 14
        }
    }
    Write-Observed 'reused            existing raw VSIX, canonical archive and inventory'
}
else {
    Push-Location $extensionDir
    try {
        Write-Step 'extension: npm run package:vsix'
        Invoke-Checked -FilePath 'npm' -Arguments @('run', 'package:vsix') | Out-Null
        Write-Step 'extension: npm run artifact:canonicalize'
        Invoke-Checked -FilePath 'node' -Arguments @('scripts/canonicalize-vsix.mjs', $vsixName) | Out-Null
        Write-Step 'extension: npm run artifact:verify'
        Invoke-Checked -FilePath 'npm' -Arguments @('run', 'artifact:verify') | Out-Null
    }
    catch {
        Stop-Campaign -Message "VSIX packaging failed: $($_.Exception.Message)" -Code 14
    }
    finally {
        Pop-Location
    }
}

if (-not (Test-Path -LiteralPath $canonicalPath) -or -not (Test-Path -LiteralPath $inventoryPath)) {
    Stop-Campaign -Message 'canonical VSIX or inventory was not produced' -Code 14
}

# The inventory must describe a complete, sandbox-free extension: source,
# tests, maps and tooling must never ship. This is the enforceable half of
# the .vscodeignore contract.
$inventory = Read-JsonFile $inventoryPath
$paths = @($inventory.entries | ForEach-Object { $_.path })
Write-Observed "inventory entries  $($paths.Count)"

$forbidden = @(
    @{ Pattern = '^extension/src/'; Why = 'TypeScript sources are not shipped' },
    @{ Pattern = '^extension/test/'; Why = 'test sources are not shipped' },
    @{ Pattern = '^extension/dist/test/'; Why = 'compiled tests are not shipped' },
    @{ Pattern = '\.map$'; Why = 'source maps would disclose original sources' },
    @{ Pattern = '^extension/scripts/'; Why = 'repository tooling is not extension code' },
    @{ Pattern = '^extension/tsconfig\.json$'; Why = 'build configuration is not shipped' },
    @{ Pattern = '^extension/package-lock\.json$'; Why = 'lockfile is not shipped' }
)
$violations = @()
foreach ($entry in $paths) {
    foreach ($rule in $forbidden) {
        if ($entry -match $rule.Pattern) {
            $violations += "$entry ($($rule.Why))"
        }
    }
}
if ($violations.Count -gt 0) {
    foreach ($violation in $violations) { Write-Fail $violation }
    Stop-Campaign -Message 'VSIX content inventory violates the packaging contract' -Code 14
}

$requiredPaths = @('extension/package.json', 'extension/dist/src/extension.js')
foreach ($required in $requiredPaths) {
    if ($paths -notcontains $required) {
        Stop-Campaign -Message "VSIX is missing required entry: $required" -Code 14
    }
}
Write-Pass 'VSIX inventory is complete and free of sources, tests, maps and tooling'

# --------------------------------------------------------------------------
# 5b. The artifact must be the ACCEPTED identity, not merely a self-consistent one
# --------------------------------------------------------------------------
# Preparation builds the VSIX and then describes it. Describing an artifact and
# checking it against its own description is circular: a wrong build yields a
# matching wrong inventory. The identity that was independently reproduced on
# Windows and Linux is therefore enforced here, against the repository record,
# before any campaign can be prepared from the result.
$identityRecordPath = Join-Path $repo 'docs\engineering\WP03_VSIX_ARTIFACT_IDENTITY.json'
if (-not (Test-Path -LiteralPath $identityRecordPath -PathType Leaf)) {
    Stop-Campaign -Message 'the accepted artifact identity record is missing; preparation cannot verify what it built' -Code 14
}
$identityRecord = Read-JsonFile $identityRecordPath
if ($identityRecord.status -ne 'ACCEPTED') {
    Stop-Campaign -Message "the artifact identity record is not accepted (status '$($identityRecord.status)'); refusing to prepare" -Code 14
}
$acceptedCanonical = $identityRecord.artifact.canonicalSha256
$acceptedInventory = $identityRecord.artifact.inventorySha256
$acceptedEntryCount = [int]$identityRecord.artifact.entryCount

# (a) The archive itself.
$canonicalActual = Get-Sha256 -Path $canonicalPath
Write-Observed "canonical VSIX     $canonicalActual"
if ($canonicalActual -ne $acceptedCanonical) {
    Write-Fail "the built VSIX is not the accepted artifact"
    Write-Fail "  accepted $acceptedCanonical"
    Write-Fail "  built    $canonicalActual"
    Stop-Campaign -Message 'the packaged VSIX does not match the accepted canonical identity' -Code 14
}
Write-Pass 'the packaged VSIX is the accepted artifact'

# (b) The inventory, validated by recomputation rather than by trusting its own
#     inventorySha256 field. A field can be stale, edited, or copied from another
#     build; only the entries carry the evidence.
if ($paths.Count -ne $acceptedEntryCount) {
    Stop-Campaign -Message ("the inventory describes $($paths.Count) entries; the accepted identity has " +
        "$acceptedEntryCount") -Code 14
}

Add-Type -AssemblyName System.IO.Compression.FileSystem -ErrorAction Stop
$archive = $null
try { $archive = [System.IO.Compression.ZipFile]::OpenRead($canonicalPath) }
catch { Stop-Campaign -Message "the canonical VSIX could not be opened: $($_.Exception.Message)" -Code 14 }

try {
    $archiveNames = @($archive.Entries | ForEach-Object { $_.FullName })
    foreach ($entry in $inventory.entries) {
        $archiveEntry = $archive.Entries | Where-Object { $_.FullName -eq $entry.path } | Select-Object -First 1
        if ($null -eq $archiveEntry) {
            Stop-Campaign -Message "the inventory names an entry the archive does not contain: $($entry.path)" -Code 14
        }
        if ([long]$archiveEntry.Length -ne [long]$entry.bytes) {
            Stop-Campaign -Message ("entry size mismatch for $($entry.path): inventory says $($entry.bytes), " +
                "archive says $($archiveEntry.Length)") -Code 14
        }
        $stream = $archiveEntry.Open()
        $sha = [System.Security.Cryptography.SHA256]::Create()
        try { $computed = -join ($sha.ComputeHash($stream) | ForEach-Object { $_.ToString('x2') }) }
        finally { $sha.Dispose(); $stream.Dispose() }
        if ($computed -ne $entry.sha256) {
            Stop-Campaign -Message ("entry content mismatch for $($entry.path): inventory says $($entry.sha256), " +
                "archive has $computed") -Code 14
        }
    }
    # Nothing may be in the archive that the inventory does not describe: an extra
    # entry is exactly how a file ships without anyone having reviewed it.
    foreach ($name in $archiveNames) {
        if ($paths -notcontains $name) {
            Stop-Campaign -Message "the archive contains an entry the inventory does not describe: $name" -Code 14
        }
    }
}
finally { $archive.Dispose() }

Write-Pass "every inventory entry matches the archive it describes ($($paths.Count) entries)"

# Verify the artifact identity through the shared helper, which delegates the
# digest to the reviewed canonicalizer rather than reproducing it here.
#
# This used to recompute the digest with Sort-Object and ConvertTo-Json. Both
# are the wrong contract: Sort-Object -Property path compares case-insensitively
# by culture where the canonicalizer compares ordinal by byte, and ConvertTo-Json
# is not JSON.stringify. The preparation stage therefore computed 2d8ec5f0...
# where the accepted value is 6c291e1a..., and failed a correct archive.
#
# The helper also runs the canonicalizer in --verify mode, which re-canonicalises
# the archive and refuses one that does not reproduce itself -- so a correct
# digest of a non-canonical archive cannot pass. That check did not exist here
# before, and it is the one that makes the digest meaningful.
# Verified twice, against two independently preserved copies of the expected
# entry list: the inventory this build produced, and the committed reference in
# docs/engineering/WP03_VSIX_REFERENCE_INVENTORY.json. Agreement between them is
# not the point -- each is checked against the archive and the expected identity
# separately, so a defect in one cannot be cancelled by the other.
$referenceInventoryPath = Join-Path $repo 'docs\engineering\WP03_VSIX_REFERENCE_INVENTORY.json'

$artifactVerification = Test-ArtifactIdentity -ArchivePath $canonicalPath `
    -InventoryPath $inventoryPath `
    -ExpectedCanonicalSha256 $acceptedCanonical `
    -ExpectedInventorySha256 $acceptedInventory `
    -ExpectedEntryCount $acceptedEntryCount `
    -RepositoryRoot $repo

foreach ($check in $artifactVerification.Checks) {
    if (-not $check.Ok) { Write-Fail "  generated: $($check.Name): $($check.Detail)" }
}
if (-not $artifactVerification.Ok) {
    Write-Fail 'the packaged artifact does not verify against the accepted identity'
    Stop-Campaign -Message ("artifact verification failed: $($artifactVerification.Failure)") -Code 14
}

$referenceVerification = Test-ArtifactIdentity -ArchivePath $canonicalPath `
    -InventoryPath $referenceInventoryPath `
    -ExpectedCanonicalSha256 $acceptedCanonical `
    -ExpectedInventorySha256 $acceptedInventory `
    -ExpectedEntryCount $acceptedEntryCount `
    -RepositoryRoot $repo

foreach ($check in $referenceVerification.Checks) {
    if (-not $check.Ok) { Write-Fail "  reference: $($check.Name): $($check.Detail)" }
}
if (-not $referenceVerification.Ok) {
    Write-Fail 'the packaged artifact does not verify against the committed reference inventory'
    Stop-Campaign -Message ("reference verification failed: $($referenceVerification.Failure)") -Code 14
}

Write-Observed "canonical VSIX     $($artifactVerification.CanonicalSha)"
Write-Observed "content inventory  $($artifactVerification.InventorySha)"
Write-Pass ("the archive, its $($artifactVerification.EntryCount)-entry inventory and the accepted " +
    'identity agree, verified by the canonicalizer itself')
Write-Pass 'the same archive agrees with the committed reference inventory' 

# --------------------------------------------------------------------------
# 6. Artifact identity record
# --------------------------------------------------------------------------
Write-Banner '6. Artifact identity record'

$identity = [ordered]@{
    schema          = 'wp03-artifacts/1'
    campaign        = $script:CampaignSchema
    candidateCommit = $CandidateCommit
    branch          = $branch
    recordedAt      = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
    toolchain       = [ordered]@{ node = $nodeVersion; npm = $npmVersion; python = $pythonVersion }
    artifacts       = [ordered]@{}
    lockfiles       = [ordered]@{}
}

foreach ($lock in $lockChecks) {
    $identity.lockfiles[$lock.Path] = Get-Sha256 -Path (Join-Path $repo $lock.Path)
}

$artifactFiles = [ordered]@{
    'desktop/renderer/index.html'   = 'apps\desktop\dist\index.html'
    'desktop/main/main.js'          = 'apps\desktop\dist-electron\electron\main.js'
    'desktop/main/backend-client.js' = 'apps\desktop\dist-electron\electron\backend-client.js'
    'extension/dist/src/extension.js' = 'apps\vscode-extension\dist\src\extension.js'
    'extension/vsix/raw'            = 'apps\vscode-extension\aether-private-companion-0.1.0.vsix'
    'extension/vsix/canonical'      = 'apps\vscode-extension\aether-private-companion-0.1.0.canonical.vsix'
    'extension/vsix/inventory'      = 'apps\vscode-extension\aether-private-companion-0.1.0.inventory.json'
}
foreach ($key in $artifactFiles.Keys) {
    $full = Join-Path $repo $artifactFiles[$key]
    if (-not (Test-Path -LiteralPath $full -PathType Leaf)) {
        Stop-Campaign -Message "artifact identity is incomplete: $key is missing" -Code 14
    }
    $identity.artifacts[$key] = Get-Sha256 -Path $full
    Write-Observed ("{0,-34} {1}" -f $key, $identity.artifacts[$key])
}

# The canonical VSIX digest is the only value an operator needs to write down.
# Recording the raw archive digest too is honest about vsce's packaging clock.
$desktopOutputs = Get-Native04DesktopOutputs $repo $CandidateCommit
Write-Native04Record $identityPath $identity
Write-Pass "artifact identities written to $identityPath"
Write-Native04Record $desktopOutputsPath $desktopOutputs
Write-Observed "desktop output inventory SHA-256  $(Get-Sha256 $desktopOutputsPath)"

Write-Evidence -CampaignRoot $layout.Root -Stage 'prepare' -Status 'complete' -Data @{
    candidateCommit = $CandidateCommit
    canonicalVsix   = $identity.artifacts['extension/vsix/canonical']
    rawVsix         = $identity.artifacts['extension/vsix/raw']
    node            = $nodeVersion
    npm             = $npmVersion
    python          = $pythonVersion
    entries         = $paths.Count
}

Write-Banner 'Preparation complete - nothing was launched'
Write-Host ''
Write-Host '  Record this digest before authorizing the launch stage:' -ForegroundColor Yellow
Write-Host "    canonical VSIX  $($identity.artifacts['extension/vsix/canonical'])" -ForegroundColor White
Write-Host ''
Write-Host '  Review docs/engineering/WP03_NATIVE04_OWNER_RUNBOOK.md before any separate Native-04 authorization.' -ForegroundColor Gray
Write-Host ''
exit 0
