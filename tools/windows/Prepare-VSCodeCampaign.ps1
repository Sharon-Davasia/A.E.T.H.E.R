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

# --- 3a. Consume the real prepared artifact record -------------------------
#
# Prepare-Candidate.ps1 writes evidence\artifacts.json with schema
# wp03-artifacts/1 (Prepare-Candidate.ps1:466-502). This stage used to expect
# identity.json in the campaign root, a file preparation never writes, so it
# could not distinguish a prepared root from an unprepared one. Parsing any
# JSON object is also not verification: the record is checked field by field
# against the accepted identity before anything is staged.

$preparedRecordPath = Join-Path $layout.Evidence 'artifacts.json'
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

# The candidate must be named, and it must be a full commit SHA. This stage does
# not know which candidate was intended; it only refuses to stage into a root
# whose record does not identify one.
if ([string]$prepared.candidateCommit -notmatch '^[0-9a-f]{40}$') {
    Write-Fail "the prepared record does not name a full 40-hex candidate: '$($prepared.candidateCommit)'"
    exit $exitBlocked
}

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

# The recorded canonical archive and inventory must be the accepted identity.
# This is what ties "a prepared root" to "the artifact this stage is allowed to
# stage". A record that merely parses proves nothing.
$preparedCanonical = [string]$preparedArtifacts.'extension/vsix/canonical'
$preparedInventory = [string]$preparedArtifacts.'extension/vsix/inventory'
if ($preparedCanonical -ne $script:ApprovedCanonicalSha256) {
    Write-Fail "the prepared record's canonical digest is not the accepted identity"
    Write-Fail "  record   $preparedCanonical"
    Write-Fail "  accepted $script:ApprovedCanonicalSha256"
    exit $exitBlocked
}
if ($preparedInventory -ne $script:ApprovedInventorySha256) {
    Write-Fail "the prepared record's inventory digest is not the accepted identity"
    Write-Fail "  record   $preparedInventory"
    Write-Fail "  accepted $script:ApprovedInventorySha256"
    exit $exitBlocked
}
Write-Pass 'the prepared record carries the accepted canonical and inventory digests'

# The files on disk must still match what preparation recorded. A record is
# evidence of a past state; staging trusts the bytes only if they still agree.
$repoVsix = Join-Path (Get-RepoRoot -ScriptRoot $PSScriptRoot) 'apps\vscode-extension\aether-private-companion-0.1.0.canonical.vsix'
$repoInventory = Join-Path (Get-RepoRoot -ScriptRoot $PSScriptRoot) 'apps\vscode-extension\aether-private-companion-0.1.0.inventory.json'
foreach ($pair in @(
        @{ Path = $repoVsix; Recorded = $preparedCanonical; Label = 'canonical archive' },
        @{ Path = $repoInventory; Recorded = $preparedInventory; Label = 'inventory' })) {
    if (-not (Test-Path -LiteralPath $pair.Path -PathType Leaf)) {
        Write-Fail "the $($pair.Label) named by the prepared record is absent: $($pair.Path)"
        exit $exitBlocked
    }
    $actual = Get-Sha256 -Path $pair.Path
    if ($actual -ne $pair.Recorded) {
        Write-Fail "the $($pair.Label) on disk is not the one preparation recorded"
        Write-Fail "  recorded $($pair.Recorded)"
        Write-Fail "  on disk  $actual"
        exit $exitBlocked
    }
}
Write-Pass 'the archived identity on disk still reproduces the prepared record'

# --- 3b. A launched root is not adoptable ----------------------------------
# A campaign is single-use. Start-IsolatedSession.ps1 writes evidence\session.json
# (L121) and evidence\launch-contract.json (L122), and refuses to relaunch when
# either exists (L123-126). This stage checks the same two real records; the
# earlier version looked for launch.json and *launch*.jsonl, neither of which
# the launch stage creates.

$sessionRecord = Join-Path $layout.Evidence 'session.json'
$contractRecord = Join-Path $layout.Evidence 'launch-contract.json'
$existingLaunchRecords = @(@($sessionRecord, $contractRecord) |
    Where-Object { Test-Path -LiteralPath $_ -PathType Leaf })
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

foreach ($target in @($layout.VSCodeData, $layout.VSCodeExt)) {
    if (Test-ReparsePointOnPath -Path $target) {
        Write-Fail "the extension directory path contains a reparse point: $target"
        exit $exitBlocked
    }
}
if ((Test-Path -LiteralPath $layout.VSCodeExt -PathType Container) -and
    ((Get-Item -LiteralPath $layout.VSCodeExt -Force).Attributes -band
        [System.IO.FileAttributes]::ReparsePoint)) {
    Write-Fail "the extension directory is a reparse point: $($layout.VSCodeExt)"
    exit $exitBlocked
}
$stagedTarget = Join-Path $layout.VSCodeExt (Split-Path -Leaf $VsixPath)
if (Test-Path -LiteralPath $stagedTarget -PathType Leaf) {
    # Replacing an existing archive would silently discard what was staged
    # before, and an existing staged file means this stage already ran here.
    Write-Fail "the extension directory already holds a staged archive: $stagedTarget"
    Write-Fail 'refusing to overwrite it; stage into a freshly prepared root.'
    exit $exitBlocked
}
Write-Pass 'the staging paths are free of reparse points and hold no prior archive'

# --- 3d. Create only the directories that must exist ----------------------

foreach ($dir in @($layout.VSCodeData, $layout.VSCodeExt)) {
    if (-not (Test-Path -LiteralPath $dir -PathType Container)) {
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
    }
}

# --- 4. Do not create workspace content ------------------------------------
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

    $existingFiles = @(Get-ChildItem -LiteralPath $synthetic -File -Recurse -ErrorAction SilentlyContinue)
    $permitted = @('.txt', '.md')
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

# --- 5. Place the exact VSIX in the isolated extension directory -----------

$installedVsix = Join-Path $layout.VSCodeExt (Split-Path -Leaf $VsixPath)
Copy-Item -LiteralPath $VsixPath -Destination $installedVsix -Force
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
        inventorySha256 = $preparedInventory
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

$recordPath = Write-PreparationRecord -Record $record
Write-Step "preparation record: $recordPath"

Write-Banner 'RESULT: PREPARED / NOT AUTHORIZED / NOT RUN'
Write-Observed 'No process was started. No extension was installed into any profile.'
Write-Observed 'A launch requires separate authorisation and re-verification of both hashes.'
exit $exitPrepared
