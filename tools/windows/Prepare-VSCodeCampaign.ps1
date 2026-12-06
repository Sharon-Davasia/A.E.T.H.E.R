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

# --- 3. Build the layout ---------------------------------------------------

if (([string]::IsNullOrWhiteSpace($CampaignRoot))) {
    Write-Fail 'a campaign root is required'
    exit $exitUsage
}

# Refuse to build inside the owner's profile. The isolation of this campaign
# rests on every path being inside one root that the owner chose; nesting it in
# %USERPROFILE% makes "isolated" a matter of interpretation.
$profileRoot = $env:USERPROFILE
# Test-CanonicalContainment resolves the child with Get-Item, which fails for a
# path that does not exist yet, so this uses the absolute form. It is a weaker
# check than canonical containment and the comment says so: it catches the
# intended mistake (choosing a path under the profile) but it does not follow
# junctions. Reparse points on the existing part of the path are refused
# separately below, and New-CampaignRoot refuses a non-empty parent.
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

# The parent must exist and the root must not; New-CampaignRoot enforces both
# and names the root with the fixture marker the backend recognises.
$parent = Split-Path -Parent ([System.IO.Path]::GetFullPath($CampaignRoot))
$leaf = Split-Path -Leaf ([System.IO.Path]::GetFullPath($CampaignRoot))
$created = New-CampaignRoot -Parent $parent -Label $leaf
$layout = Get-CampaignLayout -CampaignRoot $created

foreach ($dir in @($layout.VSCodeData, $layout.VSCodeExt)) {
    if (-not (Test-Path -LiteralPath $dir -PathType Container)) {
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
    }
}

# --- 4. Synthetic workspace ------------------------------------------------
# Small, deterministic, and containing no owner content. The campaign observes
# this workspace only.

# Shared with Start-IsolatedSession.ps1 and with the backend constant, so all
# three paths designate the same directory rather than three similar ones.
$synthetic = Join-Path $layout.Project $script:CampaignWorkspaceName
if (-not (Test-Path -LiteralPath $synthetic -PathType Container)) {
    New-Item -ItemType Directory -Path $synthetic -Force | Out-Null
}
$resolvedSynthetic = (Resolve-Path -LiteralPath $synthetic).Path
if ($resolvedSynthetic -ne (Join-Path $layout.Project $script:CampaignWorkspaceName)) {
    throw "synthetic workspace resolved outside the designated campaign path: $resolvedSynthetic"
}
if ((Get-Item -LiteralPath $synthetic -Force).Attributes -band [System.IO.FileAttributes]::ReparsePoint) {
    throw "synthetic workspace is a reparse point, not a real directory: $synthetic"
}
$files = @{
    'README.md' = "# Synthetic acceptance workspace`n`nCreated by WP03 CP14-D. Not owner content.`n"
    'app.py'    = "def main() -> None:`n    print('synthetic')`n`n`nif __name__ == '__main__':`n    main()`n"
    'notes.txt' = "metadata-only observation target`n"
}
foreach ($name in $files.Keys) {
    $target = Join-Path $synthetic $name
    Set-Content -LiteralPath $target -Value $files[$name] -NoNewline -Encoding utf8
}

$workspaceHashes = [ordered]@{}
foreach ($name in ($files.Keys | Sort-Object)) {
    $workspaceHashes[$name] = Get-Sha256 -Path (Join-Path $synthetic $name)
    Write-Observed "workspace $name = $($workspaceHashes[$name])"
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
        path      = $synthetic
        files     = $workspaceHashes
        isSynthetic = $true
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
