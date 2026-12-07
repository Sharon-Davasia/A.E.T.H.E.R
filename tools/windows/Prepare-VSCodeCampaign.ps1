<#
.SYNOPSIS
    Prepare (never launch) the VS Code metadata-only acceptance campaign.

.DESCRIPTION
    WP03 CP14 part D. This stage is deliberately split from launch, because the
    owner must be able to inspect exactly what would run before anything runs.

    What this script may do:
      - verify the reviewed VS Code executable by hash;
      - create a campaign root with dedicated user-data and extension
        directories;
      - copy the exact reviewed .vsix into the isolated extension directory;
      - create the synthetic workspace and record its hashes;
      - write a preparation record listing every path and digest.

    What this script may NOT do:
      - start VS Code, or the desktop app, or the backend;
      - install anything into the owner's regular profile
        (%USERPROFILE%\.vscode and its extensions directory are never touched,
        and their absence from this script is checked by a test);
      - pair, observe, invalidate or disconnect - those are part of launch.

    Every path is created under a single campaign root, and the record states
    plainly that preparation is not verification.

.PARAMETER VSCodeExe
    Full path to the reviewed Code.exe. Its SHA-256 is recorded and must match
    -RecordedVSCodeSha256 when one is supplied.

.PARAMETER RecordedVSCodeSha256
    The hash the owner reviewed. Omitting it records the observed hash instead,
    which prepares the campaign but does not verify it against anything.

.PARAMETER VsixPath
    The canonical .vsix to place in the isolated extension directory.

.PARAMETER CampaignRoot
    Where to build the campaign. Must be empty or absent.

.NOTES
    Status after a successful run: PREPARED / NOT AUTHORIZED / NOT RUN.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$VSCodeExe,
    [string]$RecordedVSCodeSha256,
    [Parameter(Mandatory = $true)][string]$VsixPath,
    [Parameter(Mandatory = $true)][string]$CampaignRoot
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

. (Join-Path $PSScriptRoot 'Wp03AcceptanceCommon.ps1')

$exitPrepared = 0
$exitUsage = 30
$exitBlocked = 36

function Write-PreparationRecord {
    param([System.Collections.IDictionary]$Record)

    $path = Join-Path $Record.Root 'preparation.json'
    $json = $Record | ConvertTo-Json -Depth 8
    Set-Content -LiteralPath $path -Value $json -Encoding utf8
    return $path
}

Write-Banner 'WP03 CP14-D VS Code metadata-only campaign - PREPARATION ONLY'
Write-Observed 'This stage creates directories and copies one file.'
Write-Observed 'It does not launch VS Code, the desktop app or the backend.'
Write-Observed 'A successful run means PREPARED / NOT AUTHORIZED / NOT RUN.'

# --- 1. The executable is the thing being reviewed -------------------------

if (-not (Test-Path -LiteralPath $VSCodeExe -PathType Leaf)) {
    Write-Fail "the VS Code executable does not exist: $VSCodeExe"
    exit $exitBlocked
}
$VSCodeExe = (Resolve-Path -LiteralPath $VSCodeExe).Path

# Refuse a redirected executable path. A reparse point here means the hash we
# record is not necessarily the hash of what would execute.
if (Test-ReparsePointOnPath -Path $VSCodeExe) {
    Write-Fail "the VS Code executable path contains a reparse point: $VSCodeExe"
    exit $exitBlocked
}

$exeHash = Get-Sha256 -Path $VSCodeExe
Write-Step "VS Code executable: $VSCodeExe"
Write-Observed "sha256: $exeHash"

if ($RecordedVSCodeSha256) {
    if ($exeHash -ne $RecordedVSCodeSha256.ToLowerInvariant()) {
        # A different build is a different subject. Preparing a campaign
        # against an unreviewed executable would let a launch inherit that
        # difference silently.
        Write-Fail "the executable does not match the reviewed hash."
        Write-Observed "reviewed: $($RecordedVSCodeSha256.ToLowerInvariant())"
        Write-Observed "observed: $exeHash"
        exit $exitBlocked
    }
    Write-Pass 'the executable matches the reviewed hash'
}
else {
    Write-Skip 'no reviewed hash was supplied: the observed hash is recorded, not verified'
}

# The executable must not sit inside the owner's regular VS Code installation
# or the campaign root. Copying VS Code into the campaign is out of scope; the
# preparation records where the real binary lives so a reviewer can check it.
if (Test-CanonicalContainment -Parent (Join-Path $env:USERPROFILE '.vscode') -Child $VSCodeExe) {
    Write-Fail 'the executable is inside the owner regular VS Code installation'
    exit $exitBlocked
}

# --- 2. The VSIX is the exact reviewed artifact ----------------------------

if (-not (Test-Path -LiteralPath $VsixPath -PathType Leaf)) {
    Write-Fail "the VSIX does not exist: $VsixPath"
    exit $exitBlocked
}
$VsixPath = (Resolve-Path -LiteralPath $VsixPath).Path
$vsixHash = Get-Sha256 -Path $VsixPath
Write-Step "VSIX: $VsixPath"
Write-Observed "sha256: $vsixHash"
Write-Observed "bytes:  $((Get-Item -LiteralPath $VsixPath).Length)"

# The approved artifact identity (docs/engineering/WP03_VSIX_ARTIFACT_IDENTITY.json).
# Reproduced independently on Windows and Linux from candidate 44dac93 before being
# accepted. The historical canonical a652a5c1... and its inventory 509e5292... are
# retained in that record as superseded evidence, not as the acceptance pin: they
# are not reproducible with the current toolchain, so accepting them would accept
# nothing.
$expectedCanonical = '0edd3d7dc9f6ef0d2bf33b2f23e20225bcf0a6e1ef07b95ecd4f6a2223d0ff1d'
if ($vsixHash -ne $expectedCanonical) {
    # Stop, rather than record and continue. An artifact that is not the approved
    # build must not become eligible for launch: recording 'isCanonical = false'
    # left the campaign prepurable, and nothing downstream re-checked that field.
    Write-Fail "the VSIX is not the approved artifact"
    Write-Fail "  expected $expectedCanonical"
    Write-Fail "  actual   $vsixHash"
    # Stop-Campaign would tear down a layout that may not exist yet, so this exits
    # directly with the same blocked code the caller already understands.
    exit $exitBlocked
}
Write-Pass 'the VSIX is the approved artifact'
$vsixIsCanonical = $true

# The content inventory is checked too. The archive digest alone cannot tell an
# operator *what* differs when it fails; the inventory names the entry.
$inventoryCandidates = @(
    ($VsixPath -replace '\.vsix$', '.inventory.json'),
    (Join-Path (Split-Path -Parent $VsixPath) 'aether-private-companion-0.1.0.inventory.json')
)
$inventoryPath = $null
foreach ($candidate in $inventoryCandidates) {
    if (Test-Path -LiteralPath $candidate -PathType Leaf) { $inventoryPath = $candidate; break }
}
if ($null -eq $inventoryPath) {
    Write-Fail 'the approved artifact has no inventory beside it; the identity cannot be audited'
    exit $exitBlocked
}
$expectedInventory = '6c291e1ab084c119a4bab30aab2efca20f51694354346009beefde8c673863d6'
$recordedInventory = (Read-JsonFile $inventoryPath).inventorySha256
if ($recordedInventory -ne $expectedInventory) {
    Write-Fail "the inventory is not the approved inventory"
    Write-Fail "  expected $expectedInventory"
    Write-Fail "  actual   $recordedInventory"
    exit $exitBlocked
}
Write-Pass 'the inventory matches the approved identity'

# --- 3. Refuse a root inside the operator's profile -----------------------

if (([string]::IsNullOrWhiteSpace($CampaignRoot))) {
    Write-Fail 'a campaign root is required'
    exit $exitUsage
}

# The isolation of this campaign rests on every path being inside one root that
# the owner chose; nesting it in %USERPROFILE% makes "isolated" a matter of
# interpretation. This uses the absolute form because the path may not exist
# yet, so it catches the intended mistake rather than following junctions;
# reparse points on the existing part are refused immediately after.
$profileRoot = $env:USERPROFILE
$campaignFull = [System.IO.Path]::GetFullPath($CampaignRoot)
$profileFull = [System.IO.Path]::GetFullPath($profileRoot).TrimEnd([char[]]@('\', '/'))
$profilePrefix = $profileFull + [System.IO.Path]::DirectorySeparatorChar
if ($campaignFull.StartsWith($profilePrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
    Write-Fail "the campaign root must not be inside the user profile: $CampaignRoot"
    exit $exitBlocked
}
if (Test-ReparsePointOnPath -Path (Split-Path -Parent $campaignFull)) {
    Write-Fail "the campaign root parent path contains a reparse point: $campaignFull"
    exit $exitBlocked
}

# --- 3. Adopt the exact prepared campaign root -----------------------------
#
# This stage used to call New-CampaignRoot again, deriving parent and leaf from
# -CampaignRoot. That is not adoption: New-CampaignRoot stamps a fresh UTC
# timestamp into the name and refuses an existing directory, so the stage could
# only ever create a *second* root -- and passing a relative path turned the
# whole root name into the label, which fails the label pattern outright.
#
# The root is not this stage's to choose. It must already exist, must be the one
# preparation recorded, and must not have been launched. Anything else is
# refused rather than corrected.

$campaignFull = [System.IO.Path]::GetFullPath($CampaignRoot)

if (-not (Test-Path -LiteralPath $campaignFull -PathType Container)) {
    Write-Fail "the campaign root does not exist: $campaignFull"
    Write-Fail 'this stage adopts a prepared root; it does not create one. Run New-CampaignRoot.ps1 '
    Write-Fail 'and Prepare-Candidate.ps1 first.'
    exit $exitBlocked
}

# The marker is what the backend recognises as a metadata-only fixture. A root
# without it is not a campaign root, however plausible the path looks.
$rootLeaf = Split-Path -Leaf $campaignFull
if ($rootLeaf -notlike "$($script:MetadataOnlyMarker)*") {
    Write-Fail "the campaign root is not a metadata-only root: $rootLeaf"
    Write-Fail "  expected a name beginning $($script:MetadataOnlyMarker)"
    exit $exitBlocked
}

# Everything below is inside this root; if any part of it resolves through a
# reparse point, "inside the root" is an assumption rather than a fact.
if (Test-ReparsePointOnPath -Path $campaignFull) {
    Write-Fail "the campaign root path contains a reparse point: $campaignFull"
    exit $exitBlocked
}

$layout = Get-CampaignLayout -CampaignRoot $campaignFull
Write-Observed "campaign root  $($layout.Root)"

# --- 3-pre. The evidence directory, validated before anything is read -----
#
# artifacts.json is read below. Reading it through a junction would mean
# verifying a record from outside the campaign, so the directory and the file
# are both checked before either is opened.

if (-not (Test-Path -LiteralPath $layout.Evidence -PathType Container)) {
    Write-Fail "the campaign root has no evidence directory: $($layout.Evidence)"
    Write-Fail 'this stage adopts a prepared root; run Prepare-Candidate.ps1 first.'
    exit $exitBlocked
}
if ((Get-Item -LiteralPath $layout.Evidence -Force).Attributes -band
    [System.IO.FileAttributes]::ReparsePoint) {
    Write-Fail "the evidence directory is a reparse point: $($layout.Evidence)"
    exit $exitBlocked
}

# Single-use staging. preparation.json is what THIS stage writes; its presence
# means staging already ran here, and overwriting it would discard the record of
# a prior attempt rather than reporting it.
$existingPreparationRecord = Join-Path $layout.Root 'preparation.json'
if (Test-Path -LiteralPath $existingPreparationRecord) {
    $existingKind = if (Test-Path -LiteralPath $existingPreparationRecord -PathType Container) {
        'a directory'
    }
    else {
        'a file'
    }
    Write-Fail "this root has already been staged: $existingPreparationRecord is $existingKind"
    Write-Fail 'staging is single-use; use a freshly prepared root.'
    exit $exitBlocked
}

# --- 3a. Consume the real prepared artifact record -------------------------
#
# Prepare-Candidate.ps1 writes evidence\artifacts.json with schema
# wp03-artifacts/1 (Prepare-Candidate.ps1:466-502). This stage used to expect
# identity.json in the campaign root, a file preparation never writes, so it
# could not distinguish a prepared root from an unprepared one. Parsing any
# JSON object is also not verification: the record is checked field by field
# against the accepted identity before anything is staged.

$preparedRecordPath = Join-Path $layout.Evidence 'artifacts.json'
if (Test-Path -LiteralPath $preparedRecordPath -PathType Container) {
    Write-Fail "the prepared artifact record is a directory, not a file: $preparedRecordPath"
    exit $exitBlocked
}
if ((Test-Path -LiteralPath $preparedRecordPath) -and
    ((Get-Item -LiteralPath $preparedRecordPath -Force).Attributes -band
        [System.IO.FileAttributes]::ReparsePoint)) {
    Write-Fail "the prepared artifact record is a reparse point: $preparedRecordPath"
    exit $exitBlocked
}
if (-not (Test-Path -LiteralPath $preparedRecordPath -PathType Leaf)) {
    Write-Fail "no prepared artifact record: $preparedRecordPath"
    Write-Fail 'run Prepare-Candidate.ps1 against this root first; this stage does not prepare.'
    exit $exitBlocked
}
try {
    $prepared = Get-Content -LiteralPath $preparedRecordPath -Raw | ConvertFrom-Json
}
catch {
    Write-Fail "the prepared artifact record is not valid JSON: $($_.Exception.Message)"
    exit $exitBlocked
}

if ([string]$prepared.schema -ne 'wp03-artifacts/1') {
    Write-Fail "the prepared artifact record has schema '$($prepared.schema)'; wp03-artifacts/1 is required"
    exit $exitBlocked
}
Write-Pass 'the root carries a wp03-artifacts/1 record'

# The candidate must be named, and it must be the commit this stage is running
# from. Checking only that it is 40 hex characters would accept a record from a
# different checkout: the record would describe one tree and the artifacts about
# to be staged would come from another.
$liveCandidate = (Invoke-Checked -FilePath 'git' -Arguments @(
    '-C', (Get-RepoRoot -ScriptRoot $PSScriptRoot), 'rev-parse', 'HEAD')).Trim()
Write-Observed "live candidate $liveCandidate"

if ([string]$prepared.candidateCommit -notmatch '^[0-9a-f]{40}$') {
    Write-Fail "the prepared record does not name a full 40-hex candidate: '$($prepared.candidateCommit)'"
    exit $exitBlocked
}
if ([string]$prepared.candidateCommit -ne $liveCandidate) {
    Write-Fail 'the prepared record names a different candidate than this checkout'
    Write-Fail "  record $($prepared.candidateCommit)"
    Write-Fail "  live   $liveCandidate"
    Write-Fail 'artifacts recorded against another commit are not evidence for this one.'
    exit $exitBlocked
}
Write-Pass "the prepared record names this exact candidate ($liveCandidate)"

$preparedArtifacts = $prepared.artifacts
if ($null -eq $preparedArtifacts) {
    Write-Fail 'the prepared record carries no artifacts map'
    exit $exitBlocked
}

# Every artifact key preparation records must be present (Prepare-Candidate.ps1:481-488).
foreach ($key in @('desktop/renderer/index.html', 'desktop/main/main.js',
                   'desktop/main/backend-client.js', 'extension/dist/src/extension.js',
                   'extension/vsix/raw', 'extension/vsix/canonical',
                   'extension/vsix/inventory')) {
    if ($null -eq $preparedArtifacts.PSObject.Properties[$key]) {
        Write-Fail "the prepared record is missing the artifact '$key'"
        exit $exitBlocked
    }
    if ([string]$preparedArtifacts.$key -notmatch '^[0-9a-f]{64}$') {
        Write-Fail "the prepared record holds a malformed digest for '$key'"
        exit $exitBlocked
    }
}

# The recorded canonical archive must be the accepted identity. This is what
# ties "a prepared root" to "the artifact this stage is allowed to stage". A
# record that merely parses proves nothing.
#
# The inventory is handled differently and deliberately. `artifacts` in a
# wp03-artifacts/1 record holds the SHA-256 of each artifact FILE
# (Prepare-Candidate.ps1:519) -- for 'extension/vsix/inventory' that is the hash
# of the inventory JSON file as written. ApprovedInventorySha256 is something
# else entirely: the digest of JSON.stringify(entries), the archive's semantic
# content list. Comparing the file hash against the content digest compares two
# unrelated quantities and fails every genuine preparation.
#
# So the file hash is verified against the record (below, with the other
# artifacts), and the content digest is verified separately by Test-ArtifactIdentity,
# which reads the inventory and delegates the digest to the canonicalizer. The
# recorded file hash is never rewritten to the content digest to make a
# comparison pass.
$preparedCanonical = [string]$preparedArtifacts.'extension/vsix/canonical'
$preparedInventoryFileHash = [string]$preparedArtifacts.'extension/vsix/inventory'
if ($preparedCanonical -ne $script:ApprovedCanonicalSha256) {
    Write-Fail "the prepared record's canonical digest is not the accepted identity"
    Write-Fail "  record   $preparedCanonical"
    Write-Fail "  accepted $script:ApprovedCanonicalSha256"
    exit $exitBlocked
}
Write-Pass 'the prepared record carries the accepted canonical archive digest'

# The files on disk must still match what preparation recorded. A record is
# evidence of a past state; staging trusts the bytes only if they still agree.
#
# All seven artifact hashes are recomputed, not just the canonical archive. The
# record is a claim about a built tree, and any file in it could have changed
# since -- including the built extension and the desktop renderer.

$artifactPaths = [ordered]@{
    'desktop/renderer/index.html'     = 'apps\desktop\dist\index.html'
    'desktop/main/main.js'            = 'apps\desktop\dist-electron\electron\main.js'
    'desktop/main/backend-client.js'  = 'apps\desktop\dist-electron\electron\backend-client.js'
    'extension/dist/src/extension.js' = 'apps\vscode-extension\dist\src\extension.js'
    'extension/vsix/raw'              = 'apps\vscode-extension\aether-private-companion-0.1.0.vsix'
    'extension/vsix/canonical'        = 'apps\vscode-extension\aether-private-companion-0.1.0.canonical.vsix'
    'extension/vsix/inventory'        = 'apps\vscode-extension\aether-private-companion-0.1.0.inventory.json'
}

$staleArtifacts = @()
foreach ($key in $artifactPaths.Keys) {
    $full = Join-Path (Get-RepoRoot -ScriptRoot $PSScriptRoot) $artifactPaths[$key]
    if (-not (Test-Path -LiteralPath $full -PathType Leaf)) {
        Write-Fail "the artifact '$key' named by the prepared record is absent: $full"
        exit $exitBlocked
    }
    $actual = Get-Sha256 -Path $full
    $recorded = [string]$preparedArtifacts.$key
    if ($actual -ne $recorded) {
        Write-Fail "the artifact '$key' on disk is not the one preparation recorded"
        Write-Fail "  recorded $recorded"
        Write-Fail "  on disk  $actual"
        $staleArtifacts += $key
    }
}
if ($staleArtifacts.Count -gt 0) {
    Write-Fail 'the built tree has changed since preparation; re-run preparation.'
    exit $exitBlocked
}
Write-Pass "all $($artifactPaths.Count) artifact hashes reproduce the prepared record"

# Lockfile identities. All three are required, by name, from a fixed mapping --
# never from a path string the record supplies. A record is data; treating its
# keys as filesystem paths would let it direct a hash comparison anywhere.
#
# An absent or empty lockfiles map is refused rather than tolerated: preparation
# always records three (Prepare-Candidate.ps1:175-179), so its absence means the
# record is not one this stage should trust.

$requiredLockfiles = [ordered]@{
    'apps\desktop\package-lock.json'          = 'desktop (npm)'
    'apps\vscode-extension\package-lock.json' = 'vscode-extension (npm)'
    'backend\uv.lock'                         = 'backend (uv)'
}

if ($null -eq $prepared.PSObject.Properties['lockfiles'] -or $null -eq $prepared.lockfiles) {
    Write-Fail 'the prepared record carries no lockfiles map'
    Write-Fail 'preparation always records three; this record cannot be verified.'
    exit $exitBlocked
}

$recordedLockKeys = @($prepared.lockfiles.PSObject.Properties | ForEach-Object { [string]$_.Name })
if ($recordedLockKeys.Count -ne $requiredLockfiles.Count) {
    Write-Fail ("the prepared record carries $($recordedLockKeys.Count) lockfile identities; " +
        "$($requiredLockfiles.Count) are required")
    Write-Fail "  recorded: $($recordedLockKeys -join ', ')"
    exit $exitBlocked
}

foreach ($lockName in $requiredLockfiles.Keys) {
    if ($null -eq $prepared.lockfiles.PSObject.Properties[$lockName]) {
        Write-Fail "the prepared record is missing the lockfile '$lockName'"
        exit $exitBlocked
    }
    $recordedLockHash = [string]$prepared.lockfiles.$lockName
    if ($recordedLockHash -notmatch '^[0-9a-f]{64}$') {
        Write-Fail "the prepared record holds a malformed digest for the lockfile '$lockName'"
        exit $exitBlocked
    }

    # Resolved from the fixed mapping, never from the record's key as a path.
    $lockFull = Join-Path (Get-RepoRoot -ScriptRoot $PSScriptRoot) $lockName
    if (-not (Test-Path -LiteralPath $lockFull -PathType Leaf)) {
        Write-Fail "the lockfile '$lockName' is absent: $lockFull"
        exit $exitBlocked
    }
    $lockActual = Get-Sha256 -Path $lockFull
    if ($lockActual -ne $recordedLockHash) {
        Write-Fail "the lockfile '$lockName' is not the one preparation recorded"
        Write-Fail "  recorded $recordedLockHash"
        Write-Fail "  on disk  $lockActual"
        exit $exitBlocked
    }
}
Write-Pass "all $($requiredLockfiles.Count) recorded lockfile identities reproduce"

# The reviewed checkout must still be clean and still be the same candidate. A
# tree that changed during this stage would mean the artifacts just verified no
# longer correspond to what is about to be recorded as prepared.
$dirtyNow = (Invoke-Checked -FilePath 'git' -Arguments @(
    '-C', (Get-RepoRoot -ScriptRoot $PSScriptRoot), 'status', '--porcelain')).Trim()
if ($dirtyNow.Length -ne 0) {
    Write-Fail 'the working tree changed during staging:'
    $dirtyNow -split "`n" | Where-Object { $_.Trim() } | ForEach-Object { Write-Fail "  $($_.TrimEnd())" }
    exit $exitBlocked
}
$candidateNow = (Invoke-Checked -FilePath 'git' -Arguments @(
    '-C', (Get-RepoRoot -ScriptRoot $PSScriptRoot), 'rev-parse', 'HEAD')).Trim()
if ($candidateNow -ne $liveCandidate) {
    Write-Fail 'the checkout moved to another commit during staging'
    Write-Fail "  at start $liveCandidate"
    Write-Fail "  now      $candidateNow"
    exit $exitBlocked
}
Write-Pass 'the reviewed checkout is still clean and still this candidate'

# --- 3a-ii. The archive's content digest, a different identity ------------
#
# The inventory FILE hash was verified above with the other artifacts. What has
# not been checked is the archive's semantic content: the digest over its
# 30-entry list, which is what ApprovedInventorySha256 names. That is verified
# here by the shared helper, against both the generated inventory and the
# committed reference, so staging makes the same claim preparation does.

$repoRootForVerify = Get-RepoRoot -ScriptRoot $PSScriptRoot
$canonicalArchivePath = Join-Path $repoRootForVerify $artifactPaths['extension/vsix/canonical']
$generatedInventoryPath = Join-Path $repoRootForVerify $artifactPaths['extension/vsix/inventory']
$referenceInventoryPath = Join-Path $repoRootForVerify 'docs\engineering\WP03_VSIX_REFERENCE_INVENTORY.json'

$contentChecks = @(
    @{ Label = 'generated'; Path = $generatedInventoryPath },
    @{ Label = 'reference'; Path = $referenceInventoryPath }
)
foreach ($contentCheck in $contentChecks) {
    $verification = Test-ArtifactIdentity -ArchivePath $canonicalArchivePath `
        -InventoryPath $contentCheck.Path `
        -ExpectedCanonicalSha256 $script:ApprovedCanonicalSha256 `
        -ExpectedInventorySha256 $script:ApprovedInventorySha256 `
        -ExpectedEntryCount $script:ApprovedEntryCount `
        -RepositoryRoot $repoRootForVerify
    if (-not $verification.Ok) {
        Write-Fail ("the staged archive does not verify against the $($contentCheck.Label) inventory")
        Write-Fail "  $($verification.Failure)"
        exit $exitBlocked
    }
}
Write-Pass 'the archive verifies against both the generated and reference inventories'

# --- 3b. A launched root is not adoptable ----------------------------------
# A campaign is single-use. Start-IsolatedSession.ps1 writes evidence\session.json
# (L121) and evidence\launch-contract.json (L122), and refuses to relaunch when
# either exists (L123-126). This stage checks the same two real records; the
# earlier version looked for launch.json and *launch*.jsonl, neither of which
# the launch stage creates.

$sessionRecord = Join-Path $layout.Evidence 'session.json'
$contractRecord = Join-Path $layout.Evidence 'launch-contract.json'
# Any presence counts, not only a leaf: a directory or a link at these paths is
# still evidence that a launch stage has been here.
$existingLaunchRecords = @(@($sessionRecord, $contractRecord) |
    Where-Object { Test-Path -LiteralPath $_ })
if ($existingLaunchRecords.Count -gt 0) {
    Write-Fail "the campaign root has already been launched: $($layout.Root)"
    foreach ($existing in $existingLaunchRecords) { Write-Fail "  $existing" }
    Write-Fail 'this campaign is single-use; stage into a freshly prepared root.'
    exit $exitBlocked
}
Write-Pass 'the root has not been launched (no session.json, no launch-contract.json)'

# --- 3c. Reparse boundaries, before anything is created or copied ----------
# Checked here rather than after directory creation: a refusal that has already
# created the directories and copied the archive has changed the campaign, and
# the point of a refusal is that it changes nothing.

# Covers every path this stage or the launch stage will write into, so a
# junction anywhere in the chain is refused before the first byte moves.
$reparseTargets = @(
    $layout.Root,
    $layout.Project,
    $layout.Storage,
    $layout.Evidence,
    $layout.VSCodeData,
    $layout.VSCodeExt,
    (Join-Path $layout.Project $script:CampaignWorkspaceName)
)
foreach ($target in $reparseTargets) {
    if (Test-ReparsePointOnPath -Path $target) {
        Write-Fail "a campaign path contains a reparse point: $target"
        exit $exitBlocked
    }
}
if ((Test-Path -LiteralPath $layout.VSCodeExt -PathType Container) -and
    ((Get-Item -LiteralPath $layout.VSCodeExt -Force).Attributes -band
        [System.IO.FileAttributes]::ReparsePoint)) {
    Write-Fail "the extension directory is a reparse point: $($layout.VSCodeExt)"
    exit $exitBlocked
}
foreach ($existingTarget in @(
        (Join-Path $layout.VSCodeExt (Split-Path -Leaf $VsixPath)),
        (Join-Path $layout.VSCodeExt 'extension.vsixmanifest'))) {
    if ((Test-Path -LiteralPath $existingTarget) -and
        ((Get-Item -LiteralPath $existingTarget -Force).Attributes -band
            [System.IO.FileAttributes]::ReparsePoint)) {
        Write-Fail "the staging target is a reparse point: $existingTarget"
        exit $exitBlocked
    }
}
$stagedTarget = Join-Path $layout.VSCodeExt (Split-Path -Leaf $VsixPath)
# Any object here is a refusal, not only a file. Copy-Item would fail on a
# directory at this path anyway, but it would fail *after* the directories have
# been created, and the point of 3c is that a refusal changes nothing. A
# directory occupying the archive destination is also evidence that something
# other than this stage has been writing here.
if (Test-Path -LiteralPath $stagedTarget) {
    $stagedKind = if (Test-Path -LiteralPath $stagedTarget -PathType Container) {
        'a directory'
    }
    elseif (Test-Path -LiteralPath $stagedTarget -PathType Leaf) {
        'a file'
    }
    else {
        'an object this stage does not recognise'
    }
    Write-Fail "the extension directory already holds a staged archive: $stagedTarget is $stagedKind"
    Write-Fail 'refusing to overwrite it; stage into a freshly prepared root.'
    exit $exitBlocked
}

# A file where a directory must go would make the directory creation below fail
# after earlier directory creations had already happened. Checked here, with the
# other preconditions, so the refusal precedes the first write.
foreach ($requiredDirectory in @($layout.VSCodeData, $layout.VSCodeExt)) {
    if ((Test-Path -LiteralPath $requiredDirectory) -and
        -not (Test-Path -LiteralPath $requiredDirectory -PathType Container)) {
        Write-Fail "a file occupies a path this stage must use as a directory: $requiredDirectory"
        exit $exitBlocked
    }
}
Write-Pass 'the staging paths hold no prior archive, no file where a directory must go, and no reparse point'

# --- 3d. Validate the workspace, still before anything is written ----------
#
# This stage used to write README.md, notes.txt and app.py here. app.py is the
# defect that matters: Start-IsolatedSession refuses any .py file in the
# synthetic workspace (exit 20), so preparation guaranteed a launch failure.
#
# Workspace creation is Start-IsolatedSession's job alone. It writes two
# non-executable files, only when they are absent, and then asserts the whole
# directory contains no executable artifact. Duplicating that here would mean two
# writers of one baseline, and a second place for the policy to drift.
#
# This stage records what it found and never modifies it. It also never
# establishes a replacement baseline: the launch stage owns that.
#
# This runs BEFORE directory creation, not after. A refusal that has already
# created directories has changed the campaign, and the point of a refusal
# is that it changes nothing.

$synthetic = Join-Path $layout.Project $script:CampaignWorkspaceName
$workspaceState = [ordered]@{
    path      = $synthetic
    state     = 'absent'
    files     = @()
    untouched = $true
}
if (Test-Path -LiteralPath $synthetic -PathType Container) {
    # Resolve before using it: a junction at this path would mean "the
    # workspace" is somewhere outside the campaign, and the scan below would be
    # inspecting the wrong directory.
    $resolvedSynthetic = (Resolve-Path -LiteralPath $synthetic).Path
    if ($resolvedSynthetic -ne (Join-Path $layout.Project $script:CampaignWorkspaceName)) {
        Write-Fail "the synthetic workspace resolves outside the designated path: $resolvedSynthetic"
        exit $exitBlocked
    }
    if ((Get-Item -LiteralPath $synthetic -Force).Attributes -band
        [System.IO.FileAttributes]::ReparsePoint) {
        Write-Fail "the synthetic workspace is a reparse point, not a real directory: $synthetic"
        exit $exitBlocked
    }

    # Fail-closed enumeration. -ErrorAction SilentlyContinue would turn an
    # unreadable subdirectory into "no files found", which is the one answer that
    # must never be inferred from an error: content we cannot see is content we
    # cannot certify as permitted.
    #
    # Reparse descendants are rejected before descent, not followed and then
    # described. Get-ChildItem -Recurse follows junctions on 5.1, so a junction
    # inside the workspace would make the scan report files from outside the
    # campaign entirely.
    $permitted = @('.txt', '.md')
    $existingFiles = New-Object System.Collections.ArrayList
    $enumerationProblem = $null

    $pendingDirectories = New-Object System.Collections.Stack
    $pendingDirectories.Push($synthetic)
    while ($pendingDirectories.Count -gt 0) {
        $current = [string]$pendingDirectories.Pop()
        try {
            $children = @(Get-ChildItem -LiteralPath $current -Force -ErrorAction Stop)
        }
        catch {
            $enumerationProblem = "cannot enumerate ${current}: $($_.Exception.Message)"
            break
        }
        foreach ($child in $children) {
            if ($child.Attributes -band [System.IO.FileAttributes]::ReparsePoint) {
                $enumerationProblem = "the workspace contains a reparse point: $($child.FullName)"
                break
            }
            if ($child.Attributes -band [System.IO.FileAttributes]::Hidden) {
                $enumerationProblem = "the workspace contains a hidden item: $($child.FullName)"
                break
            }
            if ($child.PSIsContainer) {
                $pendingDirectories.Push($child.FullName)
            }
            else {
                [void]$existingFiles.Add($child)
            }
        }
        if ($enumerationProblem) { break }
    }

    if ($enumerationProblem) {
        Write-Fail $enumerationProblem
        Write-Fail 'the workspace cannot be certified as metadata-only; nothing was modified.'
        exit $exitBlocked
    }

    $unexpected = @($existingFiles | Where-Object { $_.Extension.ToLowerInvariant() -notin $permitted })
    if ($unexpected.Count -gt 0) {
        Write-Fail ("the synthetic workspace contains files that are not permitted: " +
            (($unexpected | ForEach-Object { $_.Name }) -join ', '))
        Write-Fail ("permitted extensions are $($permitted -join ', '); nothing was modified")
        exit $exitBlocked
    }

    $workspaceState.state = 'present'
    $workspaceState.files = @($existingFiles |
        Sort-Object -Property Name |
        ForEach-Object { [ordered]@{ name = $_.Name; bytes = $_.Length; sha256 = (Get-Sha256 -Path $_.FullName) } })
    Write-Observed "workspace files  $($existingFiles.Count) (recorded, not modified)"
    Write-Pass 'the existing workspace holds only permitted files and was not modified'
}
else {
    # Recorded explicitly rather than omitted, so a reader can tell "there was
    # no workspace" from "this record predates that field".
    Write-Observed 'workspace         absent (recorded; the launch stage creates it)'
}

# --- 3e. Create only the directories that must exist, after every refusal -

# -Force is omitted deliberately. It would create the missing parents, but it
# would also overwrite anything that appeared between the checks in 3c and this
# point. A directory that is already there is left alone; one that is not must be
# creatable, and if it is not, that is an I/O failure rather than a precondition
# refusal -- by here the preconditions have all passed.
foreach ($dir in @($layout.VSCodeData, $layout.VSCodeExt)) {
    if (-not (Test-Path -LiteralPath $dir -PathType Container)) {
        try {
            New-Item -ItemType Directory -Path $dir -ErrorAction Stop | Out-Null
        }
        catch {
            Write-Fail "could not create $dir : $($_.Exception.Message)"
            Write-Fail 'the preconditions passed, so this is an execution failure, not a refusal.'
            exit $exitBlocked
        }
    }
}

# --- 5. Place the exact VSIX in the isolated extension directory -----------

$installedVsix = Join-Path $layout.VSCodeExt (Split-Path -Leaf $VsixPath)
# No -Force. 3c refused every existing object at this path, so an archive
# appearing now is a race or an operator action, and either way it is not this
# stage's to overwrite.
Copy-Item -LiteralPath $VsixPath -Destination $installedVsix -ErrorAction Stop
$installedHash = Get-Sha256 -Path $installedVsix
if ($installedHash -ne $vsixHash) {
    Write-Fail 'the copied VSIX does not match the source; preparation is invalid'
    exit $exitBlocked
}
Write-Pass 'the exact VSIX is staged in the isolated extension directory'

# --- 6. Record what was prepared, and what it does not mean ----------------

$record = [ordered]@{
    schema        = 'wp03-vscode-prep/1'
    status        = 'PREPARED-NOT-AUTHORIZED-NOT-RUN'
    preparedAtUtc = (Get-Date).ToUniversalTime().ToString('o')
    root          = $layout.Root
    vscode        = [ordered]@{
        executable       = $VSCodeExe
        sha256           = $exeHash
        reviewedSha256   = if ($RecordedVSCodeSha256) { $RecordedVSCodeSha256.ToLowerInvariant() } else { $null }
        hashWasVerified  = [bool]$RecordedVSCodeSha256
        userDataDir      = $layout.VSCodeData
        extensionsDir    = $layout.VSCodeExt
        profileIsRegular = $false
    }
    vsix          = [ordered]@{
        staged     = $installedVsix
        sha256     = $installedHash
        isCanonical = $vsixIsCanonical
    }
    workspace     = [ordered]@{
        path       = $synthetic
        # 'absent' is recorded rather than omitted, so a reader can tell that
        # there was no workspace from a record that predates this field.
        state      = $workspaceState.state
        files      = $workspaceState.files
        untouched  = $workspaceState.untouched
        isSynthetic = $true
    }
    preparedRecord = [ordered]@{
        path            = $preparedRecordPath
        schema          = [string]$prepared.schema
        candidateCommit = [string]$prepared.candidateCommit
        canonicalSha256 = $preparedCanonical
        # Two different identities, named so neither can be mistaken for the
        # other. inventoryFileSha256 is the SHA-256 of the inventory JSON file as
        # written, which is what a wp03-artifacts/1 record holds for this key.
        # inventoryContentSha256 is the digest of JSON.stringify(entries), which
        # the archive's content is verified against. They are not equal and must
        # never be compared to each other.
        inventoryFileSha256    = $preparedInventoryFileHash
        inventoryContentSha256 = $script:ApprovedInventorySha256
        entryCount             = $script:ApprovedEntryCount
    }
    isolation     = [ordered]@{
        ownerProfileUntouched = $true
        # Stated because it is the thing a reviewer most needs to know.
        note = 'The extension is staged here only. Nothing has been installed into the owner regular VS Code profile, and this stage never launches VS Code.'
    }
    launchRequirements = @(
        'separate explicit authorisation by the owner',
        'the recorded executable hash re-verified at launch',
        'the recorded VSIX hash re-verified at launch',
        'metadata-only launch contract satisfied by the backend',
        'normal shutdown followed by verified campaign-owned cleanup'
    )
    notProven      = @(
        'the extension loads (nothing has been launched)',
        'pairing succeeds',
        'observation receives metadata',
        'the backend accepts this workspace',
        'these hashes prove the binary is unmodified in use'
    )
}


function Resolve-VSCodeCliEntryPoint {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][string]$VSCodeExePath
    )
    if ((Get-Item -LiteralPath $VSCodeExePath -Force).Attributes -band [System.IO.FileAttributes]::ReparsePoint) { throw "Reparse point refused: $VSCodeExePath" }
    $installRoot = Split-Path -Parent $VSCodeExePath
    $codeCmd = Join-Path $installRoot 'bin\code.cmd'
    if (-not (Test-Path -LiteralPath $codeCmd -PathType Leaf)) {
        throw "VS Code CLI wrapper not found: $codeCmd"
    }
    if ((Get-Item -LiteralPath $codeCmd -Force).Attributes -band [System.IO.FileAttributes]::ReparsePoint) { throw "Reparse point refused: $codeCmd" }
    $cmdText = Get-Content -LiteralPath $codeCmd -Raw -ErrorAction Stop
    $m = [regex]::Match($cmdText, '"%~dp0\.\.\\([^"]+\\resources\\app\\out\\cli\.js)"')
    if (-not $m.Success) {
        throw "Could not parse exact cli.js entry point from reviewed code.cmd: $codeCmd"
    }
    $cliJs = [System.IO.Path]::GetFullPath((Join-Path $installRoot $m.Groups[1].Value))
    if (-not (Test-Path -LiteralPath $cliJs -PathType Leaf)) {
        throw "Parsed VS Code CLI entry point does not exist: $cliJs"
    }
    if ((Get-Item -LiteralPath $cliJs -Force).Attributes -band [System.IO.FileAttributes]::ReparsePoint) { throw "Reparse point refused: $cliJs" }
    return [pscustomobject]@{
        VSCodeExe = $VSCodeExePath
        CodeCmd = $codeCmd
        CliJs = $cliJs
        VSCodeExeSha256 = (Get-FileHash -LiteralPath $VSCodeExePath -Algorithm SHA256).Hash
        CodeCmdSha256 = (Get-FileHash -LiteralPath $codeCmd -Algorithm SHA256).Hash
        CliJsSha256 = (Get-FileHash -LiteralPath $cliJs -Algorithm SHA256).Hash
    }
}

function Test-VSCodeIsolationSupport {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][string]$CliJsPath
    )
    # VS Code 1.146.0 defines shared-data-dir without a public help description,
    # so buildHelpMessage omits it from `code.cmd --help`. Verify option support
    # directly in the reviewed cli.js entry point instead.
    $cliText = Get-Content -LiteralPath $CliJsPath -Raw -ErrorAction Stop
    foreach ($opt in @('user-data-dir', 'extensions-dir', 'shared-data-dir')) {
        if ($cliText -notmatch [regex]::Escape($opt)) {
            throw "Reviewed VS Code CLI entry point does not support required isolation option: --$opt"
        }
    }
    return $true
}

function Get-OrdinaryVSCodeStateFingerprint {
    [CmdletBinding()]
    param()
    $targets = @(
        @{ Name = 'appdata_code'; Path = (Join-Path $env:APPDATA 'Code') },
        @{ Name = 'user_vscode'; Path = (Join-Path $env:USERPROFILE '.vscode') },
        @{ Name = 'user_vscode_shared'; Path = (Join-Path $env:USERPROFILE '.vscode-shared') }
    )
    $result = [ordered]@{}
    foreach ($t in $targets) {
        if (-not (Test-Path -LiteralPath $t.Path)) {
            $result[$t.Name] = [ordered]@{ status = 'absent'; members = @() }
            continue
        }
        try {
            if ((Get-Item -LiteralPath $t.Path -Force).Attributes -band [System.IO.FileAttributes]::ReparsePoint) { throw "Reparse point refused: $t.Path" }
            $rootFull = [System.IO.Path]::GetFullPath($t.Path).TrimEnd('\') + '\'
            $files = @(Get-ChildItem -LiteralPath $t.Path -Recurse -Force -File -ErrorAction Stop | Sort-Object FullName)
            $members = @()
            foreach ($f in $files) {
                if ((Get-Item -LiteralPath $f.FullName -Force).Attributes -band [System.IO.FileAttributes]::ReparsePoint) { throw "Reparse point refused: $f.FullName" }
                $rel = $f.FullName.Substring($rootFull.Length)
                $members += [ordered]@{
                    relativePath = $rel
                    length = [int64]$f.Length
                    sha256 = (Get-FileHash -LiteralPath $f.FullName -Algorithm SHA256).Hash
                }
            }
            $result[$t.Name] = [ordered]@{
                status = 'present'
                members = $members
            }
        } catch {
            $result[$t.Name] = [ordered]@{ status = 'unverifiable'; members = @() }
        }
    }
    return $result
}

function Compare-OrdinaryVSCodeStateFingerprint {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)]$Baseline,
        [Parameter(Mandatory)]$Current
    )
    $outcomes = [ordered]@{}
    foreach ($key in $Baseline.Keys) {
        $b = $Baseline[$key]
        $c = $Current[$key]
        if ($b.status -eq 'unverifiable' -or $c.status -eq 'unverifiable') {
            $outcomes[$key] = 'unverifiable'
        } elseif ($b.status -eq 'absent' -and $c.status -eq 'absent') {
            $outcomes[$key] = 'absent'
        } elseif (($b | ConvertTo-Json -Depth 6 -Compress) -eq ($c | ConvertTo-Json -Depth 6 -Compress)) {
            $outcomes[$key] = 'unchanged'
        } else {
            $outcomes[$key] = 'modified'
        }
    }
    return $outcomes
}

function Write-CampaignVSCodeSettings {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][string]$CampaignRoot,
        [Parameter(Mandatory)][string]$UserDataDir
    )
    if ((Get-Item -LiteralPath $CampaignRoot -Force).Attributes -band [System.IO.FileAttributes]::ReparsePoint) { throw "Reparse point refused: $CampaignRoot" }
    $rootFull = [System.IO.Path]::GetFullPath($CampaignRoot).TrimEnd('\') + '\'
    $candFull = [System.IO.Path]::GetFullPath($UserDataDir)
    if (-not $candFull.StartsWith($rootFull, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "Path escapes campaign root: $UserDataDir"
    }
    if ((Get-Item -LiteralPath $UserDataDir -Force).Attributes -band [System.IO.FileAttributes]::ReparsePoint) { throw "Reparse point refused: $UserDataDir" }
    $userDir = Join-Path $UserDataDir 'User'
    if (-not (Test-Path -LiteralPath $userDir)) {
        New-Item -ItemType Directory -Path $userDir -Force | Out-Null
    }
    if ((Get-Item -LiteralPath $userDir -Force).Attributes -band [System.IO.FileAttributes]::ReparsePoint) { throw "Reparse point refused: $userDir" }
    $settingsPath = Join-Path $userDir 'settings.json'
    if (Test-Path -LiteralPath $settingsPath) {
        throw "Refusing to overwrite existing campaign settings.json: $settingsPath"
    }
    $settings = [ordered]@{
        'update.mode' = 'none'
        'extensions.autoUpdate' = $false
        'extensions.autoCheckUpdates' = $false
        'telemetry.telemetryLevel' = 'off'
        'settingsSync.enable' = $false
        'workbench.enableExperiments' = $false
        'security.workspace.trust.enabled' = $true
    }
    $settings | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $settingsPath -Encoding UTF8
    return $settingsPath
}

$cliInfo = Resolve-VSCodeCliEntryPoint -VSCodeExePath $VSCodeExe
$null = Test-VSCodeIsolationSupport -CliJsPath $cliInfo.CliJs
$ordinaryStateBaseline = Get-OrdinaryVSCodeStateFingerprint
$campaignSettingsPath = Write-CampaignVSCodeSettings -CampaignRoot $campaignRoot -UserDataDir $layout.VSCodeData
$campaignSettingsSha256 = (Get-FileHash -LiteralPath $campaignSettingsPath -Algorithm SHA256).Hash
Write-Step "verified VS Code CLI entry point: $($cliInfo.CliJs)"
Write-Step "wrote campaign VS Code settings: $campaignSettingsPath"

$record['cliEntryPoint'] = $cliInfo
$record['ordinaryStateBaseline'] = $ordinaryStateBaseline
$record['settingsPath'] = $campaignSettingsPath
$record['settingsSha256'] = $campaignSettingsSha256
$recordPath = Write-PreparationRecord -Record $record
Write-Step "preparation record: $recordPath"

Write-Banner 'RESULT: PREPARED / NOT AUTHORIZED / NOT RUN'
Write-Observed 'No process was started. No extension was installed into any profile.'
Write-Observed 'A launch requires separate authorisation and re-verification of both hashes.'
exit $exitPrepared
