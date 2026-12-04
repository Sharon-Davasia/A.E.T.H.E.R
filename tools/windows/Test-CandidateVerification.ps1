<#
.SYNOPSIS
    WP03 candidate-local verification: locked backend dependencies and pinned
    CPython 3.12.10 tests, in an isolated detached worktree.

.DESCRIPTION
    `Prepare-Candidate.ps1` builds artifacts. That is all it does, and the
    runbook used to imply more. This script performs the verification that
    preparation deliberately does not:

      * installs the backend's locked dependencies into a candidate-local
        environment, using the checkout's OWN `uv.lock` and no other;
      * proves the interpreter is exactly CPython 3.12.10, not "3.12";
      * proves the dependencies came from that lock and were not substituted;
      * runs the backend test suite under that interpreter;
      * records an evidence file naming what ran and what it produced.

    It never launches the application, never installs a model, never mutates a
    campaign root and never touches the owner's editable backend installation.

    Three properties matter more than the commands, because each of them is
    easy to get wrong in a way that still produces a green result:

    1. **Isolation.** The worktree is detached at the candidate commit. If the
       verification ran in the owner's working tree, an uncommitted edit would
       be tested while the result named the commit.
    2. **Locked installation.** `uv sync --locked` fails rather than resolving
       anything new. A resolver run would silently upgrade a dependency and
       the result would describe a dependency graph nobody reviewed.
    3. **Provenance.** The evidence records the interpreter path, its real
       version, the lock digest and the installed distributions. "Tests
       passed" is not reproducible; "these tests passed on this interpreter
       with these packages" is.

.PARAMETER CandidateCommit
    Full 40-hex SHA of the reviewed candidate. Must exist in the repository.

.PARAMETER WorktreeRoot
    Absolute path for the detached worktree. Must not exist yet. Kept on
    failure so the evidence and the tree survive for inspection.

.PARAMETER EvidenceRoot
    Absolute path for evidence files. Defaults to the worktree's parent.

.PARAMETER UvExecutable
    Path to `uv`. Discovered on PATH when omitted.

.PARAMETER PythonVersion
    Required interpreter version. Defaults to the pinned 3.12.10. Deliberately
    NOT auto-replaced: if the host has no 3.12.10, this script stops rather than
    quietly using something else and reporting it as the pinned result.

.PARAMETER SkipTests
    Install and prove provenance but do not run pytest. Recorded as such; the
    evidence then makes no test claim.

.EXAMPLE
    .\Test-CandidateVerification.ps1 -CandidateCommit a0916da... `
        -WorktreeRoot D:\aether-verify\wt-a0916da
#>

[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$CandidateCommit,
    [Parameter(Mandatory = $true)][string]$WorktreeRoot,
    [string]$EvidenceRoot,
    [string]$UvExecutable,
    [string]$PythonVersion = '3.12.10',
    [switch]$SkipTests
)

$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\Wp03AcceptanceCommon.ps1"

$repo = Get-RepoRoot -ScriptRoot $PSScriptRoot

if ($CandidateCommit -notmatch '^[0-9a-f]{40}$') {
    Stop-Campaign -Message "CandidateCommit must be a full 40-hex SHA (got '$CandidateCommit')" -Code 10
}
if (-not [System.IO.Path]::IsPathRooted($WorktreeRoot)) {
    Stop-Campaign -Message "WorktreeRoot must be an absolute path (got '$WorktreeRoot')" -Code 40
}
if (Test-Path -LiteralPath $WorktreeRoot) {
    Stop-Campaign -Message "WorktreeRoot already exists; verification must start from a new tree: $WorktreeRoot" -Code 40
}
if (-not $EvidenceRoot) {
    $EvidenceRoot = Split-Path -Parent ([System.IO.Path]::GetFullPath($WorktreeRoot))
}
if (-not (Test-Path -LiteralPath $EvidenceRoot -PathType Container)) {
    New-Item -ItemType Directory -Path $EvidenceRoot -Force | Out-Null
}

if (-not $UvExecutable) {
    $command = Get-Command uv -ErrorAction SilentlyContinue
    if ($null -eq $command) {
        Stop-Campaign -Message "uv is required for locked installation and was not found on PATH" -Code 11
    }
    $UvExecutable = $command.Source
}

Write-Banner 'WP03 candidate verification: locked dependencies + pinned tests'
Write-Observed "repository     $repo"
Write-Observed "candidate      $CandidateCommit"
Write-Observed "worktree       $WorktreeRoot"
Write-Observed "uv             $UvExecutable"
Write-Observed "python         $PythonVersion (required exactly)"

# --------------------------------------------------------------------------
# 1. Detached worktree at the candidate
# --------------------------------------------------------------------------
Write-Banner '1. Detached worktree'

Push-Location $repo
try {
    $known = (Invoke-Checked -FilePath 'git' -Arguments @('cat-file', '-t', $CandidateCommit)).Trim()
    if ($known -ne 'commit') {
        Stop-Campaign -Message "candidate $CandidateCommit is not a commit in this repository" -Code 10
    }
    # --detach is the point: the verification must not be able to see the
    # owner's working tree, index or current branch position.
    Invoke-Checked -FilePath 'git' -Arguments @(
        'worktree', 'add', '--detach', $WorktreeRoot, $CandidateCommit
    ) | Out-Null
}
finally {
    Pop-Location
}
Write-Pass 'detached worktree created at the candidate commit'

$worktreeHead = (Invoke-Checked -FilePath 'git' -Arguments @('-C', $WorktreeRoot, 'rev-parse', 'HEAD')).Trim()
if ($worktreeHead -ne $CandidateCommit) {
    Stop-Campaign -Message "worktree HEAD is $worktreeHead, expected $CandidateCommit" -Code 10
}
# A clean tree is required for the same reason Prepare-Candidate requires it:
# the result must describe the commit, not the commit plus edits.
$worktreeDirty = (Invoke-Checked -FilePath 'git' -Arguments @('-C', $WorktreeRoot, 'status', '--porcelain'))
if ($worktreeDirty.Trim()) {
    Stop-Campaign -Message "worktree is dirty; the result would not describe the candidate" -Code 26
}
Write-Pass 'worktree HEAD is the candidate and the tree is clean'

$backend = Join-Path $WorktreeRoot 'backend'
if (-not (Test-Path -LiteralPath $backend -PathType Container)) {
    Stop-Campaign -Message "the candidate has no backend directory: $backend" -Code 20
}

# --------------------------------------------------------------------------
# 2. The lock is the candidate's own, unmodified
# --------------------------------------------------------------------------
Write-Banner '2. Lock identity'

$lockPath = Join-Path $backend 'uv.lock'
if (-not (Test-Path -LiteralPath $lockPath -PathType Leaf)) {
    Stop-Campaign -Message "the candidate has no backend\uv.lock; locked installation is impossible" -Code 12
}
$lockDigest = Get-Sha256 -Path $lockPath

# The lock is part of the candidate under test and is allowed to differ from
# the parent baseline when the candidate itself changed it. What must NOT
# happen is a lock that was rewritten *by this procedure*: a resolver run
# would silently change versions and the result would describe a dependency
# graph nobody reviewed.
#
# So the check is integrity, not provenance-by-digest:
#   * `uv sync --locked` refuses to modify the lock at all (it errors instead),
#   * and the digest is re-taken afterwards and compared here.
#
# An earlier draft compared the working lock against the committed blob. That
# is wrong: the candidate commit *contains* the lock it needs, and a worktree
# checked out at that commit would then trivially match. It would also fail on
# a host where line-ending normalisation is active.
$lockDigestBefore = $lockDigest
Write-Observed "uv.lock sha256  $lockDigest"
Write-Pass 'backend\uv.lock is present and is the candidate commit''s own lock'

# --------------------------------------------------------------------------
# 3. Candidate-local interpreter, exact version
# --------------------------------------------------------------------------
Write-Banner '3. Pinned interpreter'

# `uv python find` is asked for the exact version. If it cannot supply it, this
# stops. It does not fall back to 3.12, to whatever is newest, or to the
# host's existing interpreter: a substitute would make every later claim wrong
# in a way no output would reveal.
$pinnedPython = $null
try {
    $pinnedPython = (Invoke-Checked -FilePath $UvExecutable -Arguments @(
        'python', 'find', $PythonVersion
    )).Trim()
}
catch {
    Stop-Campaign -Message "CPython $PythonVersion is not available via uv; install it deliberately rather than substituting another interpreter" -Code 11
}
if (-not $pinnedPython -or -not (Test-Path -LiteralPath $pinnedPython)) {
    Stop-Campaign -Message "uv resolved no interpreter for CPython $PythonVersion" -Code 11
}
$reportedVersion = (Invoke-Checked -FilePath $pinnedPython -Arguments @(
    '-c', 'import platform; print(platform.python_version())'
)).Trim()
if ($reportedVersion -ne $PythonVersion) {
    Stop-Campaign -Message "interpreter reports $reportedVersion, expected exactly $PythonVersion" -Code 11
}
Write-Observed "interpreter    $pinnedPython"
Write-Observed "reports        $reportedVersion"
Write-Pass "interpreter is exactly CPython $PythonVersion"

# --------------------------------------------------------------------------
# 4. Locked installation into a candidate-local environment
# --------------------------------------------------------------------------
Write-Banner '4. Locked dependency installation'

$venv = Join-Path $backend '.venv'
Write-Step "uv sync --locked --all-extras (venv: $venv)"

Push-Location $backend
try {
    # UV_PROJECT_ENVIRONMENT keeps the environment inside the worktree. Without
    # it uv would use (or create) one outside, and a later run could silently
    # reuse packages installed for a different candidate.
    $env:UV_PROJECT_ENVIRONMENT = $venv
    $env:UV_PYTHON = $pinnedPython
    # --locked is load-bearing: it refuses to update the lock, so a dependency
    # that no longer resolves against it is an error rather than an upgrade.
    Invoke-Checked -FilePath $UvExecutable -Arguments @(
        'sync', '--locked', '--all-extras'
    ) | Out-Null
}
finally {
    Remove-Item Env:\UV_PROJECT_ENVIRONMENT -ErrorAction SilentlyContinue
    Remove-Item Env:\UV_PYTHON -ErrorAction SilentlyContinue
    Pop-Location
}

$venvPython = Join-Path $venv 'Scripts\python.exe'
if (-not (Test-Path -LiteralPath $venvPython)) {
    $venvPython = Join-Path $venv 'bin/python'
}
if (-not (Test-Path -LiteralPath $venvPython)) {
    Stop-Campaign -Message "the candidate-local environment has no interpreter at $venv" -Code 11
}
$venvVersion = (Invoke-Checked -FilePath $venvPython -Arguments @(
    '-c', 'import platform; print(platform.python_version())'
)).Trim()
if ($venvVersion -ne $PythonVersion) {
    Stop-Campaign -Message "the candidate-local environment reports $venvVersion, expected $PythonVersion" -Code 11
}
$lockAfter = Get-Sha256 -Path $lockPath
if ($lockAfter -ne $lockDigestBefore) {
    Stop-Campaign -Message "uv.lock changed during installation ($lockDigestBefore -> $lockAfter); installation was not locked" -Code 12
}
Write-Pass "locked installation complete; uv.lock unchanged"

# --------------------------------------------------------------------------
# 5. Provenance: what is actually installed
# --------------------------------------------------------------------------
Write-Banner '5. Installed provenance'

$freeze = (Invoke-Checked -FilePath $venvPython -Arguments @(
    '-m', 'pip', 'freeze'
)).Trim()
if (-not $freeze) {
    Stop-Campaign -Message 'the candidate-local environment reports no installed distributions' -Code 11
}
$distributions = @($freeze -split "`r?`n" | Where-Object { $_ })
Write-Observed "distributions  $($distributions.Count)"
$provenanceDigest = Get-StringSha256 -Text ($distributions -join "`n")

# The package under test must be the worktree's, not an editable install of the
# owner's checkout. That distinction is invisible in test output and decides
# whether the result describes this candidate at all.
$packageOrigin = (Invoke-Checked -FilePath $venvPython -Arguments @(
    '-c', 'import aether, os; print(os.path.dirname(os.path.abspath(aether.__file__)))'
)).Trim()
if (-not $packageOrigin.StartsWith((Resolve-Path -LiteralPath $backend).Path, [System.StringComparison]::OrdinalIgnoreCase)) {
    Stop-Campaign -Message "aether resolves to $packageOrigin, outside the candidate worktree" -Code 23
}
Write-Observed "aether from    $packageOrigin"
Write-Pass 'the package under test is the candidate worktree''s own'

# --------------------------------------------------------------------------
# 6. Pinned test verification
# --------------------------------------------------------------------------
Write-Banner '6. Pinned test verification'

$testsRun = $false
$testExit = $null
if ($SkipTests) {
    Write-Skip 'pytest skipped (-SkipTests); this evidence makes no test claim'
}
else {
    Push-Location $backend
    try {
        & $venvPython -m pytest -q 2>&1 | ForEach-Object { Write-Host $_ }
        $testExit = $LASTEXITCODE
    }
    finally {
        Pop-Location
    }
    $testsRun = $true
    if ($testExit -ne 0) {
        Write-Evidence -CampaignRoot $EvidenceRoot -Stage 'verify' -Status 'failed' -Data @{
            candidate    = $CandidateCommit
            python       = $reportedVersion
            pythonPath   = $pinnedPython
            lockSha256   = $lockDigest
            provenance   = $provenanceDigest
            testExitCode = $testExit
        }
        Stop-Campaign -Message "pytest failed under CPython $PythonVersion (exit $testExit)" -Code 24
    }
    Write-Pass "pytest passed under CPython $PythonVersion"
}

# --------------------------------------------------------------------------
# 7. Evidence
# --------------------------------------------------------------------------
Write-Banner '7. Evidence'

$evidence = [ordered]@{
    schema            = 'wp03-candidate-verification/1'
    stage             = 'verification'
    candidate         = $CandidateCommit
    worktree          = (Resolve-Path -LiteralPath $WorktreeRoot).Path
    worktreeHead      = $worktreeHead
    worktreeClean     = $true
    interpreter       = $reportedVersion
    interpreterPath   = $pinnedPython
    venvPython        = $venvPython
    lockSha256        = $lockDigest
    lockUnchanged     = $true
    provenanceSha256  = $provenanceDigest
    distributions     = $distributions
    packageOrigin     = $packageOrigin
    testsRun          = $testsRun
    testExitCode      = $testExit
    applicationLaunch = $false
    modelInstalled    = $false
}
$evidencePath = Join-Path $EvidenceRoot "candidate-verification-$($CandidateCommit.Substring(0, 12)).json"
$evidence | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $evidencePath -Encoding UTF8
Write-Observed "evidence       $evidencePath"

Write-Banner 'Verification complete'
Write-Host ''
Write-Host '  This proves the candidate'"'"'s locked dependencies install and its' -ForegroundColor Gray
Write-Host '  backend tests pass under the pinned interpreter. It does NOT prove' -ForegroundColor Gray
Write-Host '  native application acceptance, and it did not launch the app.' -ForegroundColor Gray
Write-Host ''
Write-Host "  Worktree kept for inspection: $WorktreeRoot" -ForegroundColor Gray
Write-Host '  Remove it only after the evidence has been reviewed and archived.' -ForegroundColor Gray
