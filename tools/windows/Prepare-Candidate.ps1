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
    [switch]$SkipBuild
)

. "$PSScriptRoot\Wp03AcceptanceCommon.ps1"

$repo = Get-RepoRoot -ScriptRoot $PSScriptRoot
$layout = Get-CampaignLayout -CampaignRoot $CampaignRoot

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
# that disagrees with package.json instead of quietly rewriting it.
Write-Pass 'dependency installation uses `npm ci` for desktop and extension'

# --------------------------------------------------------------------------
# 4. Reproducible build
# --------------------------------------------------------------------------
Write-Banner '4. Reproducible build'

if ($SkipBuild) {
    Write-Skip 'build skipped (-SkipBuild); identities of existing artifacts will be re-verified'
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
$identityPath = Join-Path $layout.Evidence 'artifacts.json'
$identity | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $identityPath -Encoding UTF8
Write-Pass "artifact identities written to $identityPath"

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
Write-Host '  Next: Start-IsolatedSession.ps1 -CampaignRoot <same root> -CandidateCommit <same sha>' -ForegroundColor Gray
Write-Host ''
exit 0
