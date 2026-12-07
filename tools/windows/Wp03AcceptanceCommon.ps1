<#
.SYNOPSIS
    Shared helpers for the WP03 Windows metadata-only acceptance campaign.

.DESCRIPTION
    Windows PowerShell 5.1 only (no PowerShell 7 features, no admin rights,
    no security-setting changes). Dot-source from the campaign scripts:

        . "$PSScriptRoot\Wp03AcceptanceCommon.ps1"

    Everything in this file is deliberately boring: it never downloads,
    never elevates, never installs, and never deletes outside a directory
    it created itself under the operator-supplied campaign root.

.NOTES
    STATUS OF THE CAMPAIGN THAT USES THIS FILE
    The campaign is PREPARED, NOT AUTHORIZED, NOT RUN. Nothing here has been
    executed on Windows. The scripts are guarded so that an operator must
    explicitly authorize each stage and record artifact identities first.
#>

Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'

# --------------------------------------------------------------------------
# Constants that mirror the repository's own authority. Each is asserted
# against the checked-out source by Assert-SourceContract, so a drift in the
# repository fails the campaign instead of silently passing.
# --------------------------------------------------------------------------

# apps/desktop/package.json -> engines.node / packageManager
$script:ExpectedNodeVersion = '22.22.3'
# apps/desktop/package.json -> packageManager "npm@10.9.8"
$script:ExpectedNpmVersion = '10.9.8'
# apps/desktop/package.json -> devDependencies.electron
$script:ExpectedElectronVersion = '44.11.5'
# apps/desktop/electron/backend-client.ts -> default expectedPythonVersion
# (also the pinned interpreter for the acceptance procedure: CPython 3.12.10)
$script:ExpectedPythonVersion = '3.12.10'
# apps/vscode-extension/package.json -> engines.vscode
$script:ExpectedVSCodeEngine = '^1.95.0'
# backend/aether/channel/app_storage.py -> FIXTURE_MARKER
# Retained because the campaign must still *recognise* fixture storage in order
# to refuse it. It is no longer the marker this campaign creates.
$script:FixtureMarker = 'AETHER-Phase2-Fixture-'
# backend/aether/channel/app_storage.py -> METADATA_ONLY_MARKER
# The campaign namespace. Distinct from the fixture marker by design: fixture
# storage carries mutation authority through ActivationScope, and the backend
# refuses a metadata-only launch configured with it. The campaign used to
# create AETHER-Phase2-Fixture-* roots while the backend refused exactly those
# paths - a contradiction that made the campaign unrunnable as written.
$script:MetadataOnlyMarker = 'AETHER-Phase2-MetadataOnly-'
# The one workspace the backend will register under a metadata-only launch.
# backend/aether/channel/app_storage.py -> METADATA_ONLY_WORKSPACE_RELATIVE.
# Every script builds the workspace from this, so a launcher cannot create one
# directory while the backend expects another. Checked by
# test_wp03_windows_acceptance_scripts.py against the Python constant.
$script:CampaignWorkspaceName = 'synthetic-workspace'

# The accepted artifact identity, in one place.
#
# These are the digests recorded in docs/engineering/WP03_VSIX_ARTIFACT_IDENTITY.json
# and reproduced on Windows and Linux by two independent builds each. They are
# duplicated here as constants so a verification helper can take the expected
# identity as an explicit argument rather than reading it from a record it is
# simultaneously trying to trust. test_wp03_windows_acceptance_scripts.py
# asserts these equal the record, so they cannot drift silently.
$script:ApprovedCanonicalSha256 = '0edd3d7dc9f6ef0d2bf33b2f23e20225bcf0a6e1ef07b95ecd4f6a2223d0ff1d'
$script:ApprovedInventorySha256 = '6c291e1ab084c119a4bab30aab2efca20f51694354346009beefde8c673863d6'
$script:ApprovedEntryCount = 30
$script:CanonicalVSixName = 'aether-private-companion-0.1.0.canonical.vsix'
$script:GeneratedVSixInventory = 'apps\vscode-extension\aether-private-companion-0.1.0.inventory.json'
$script:Wp03ArtifactPaths = [ordered]@{
    'desktop/renderer/index.html'     = 'apps\desktop\dist\index.html'
    'desktop/main/main.js'            = 'apps\desktop\dist-electron\electron\main.js'
    'desktop/main/backend-client.js'  = 'apps\desktop\dist-electron\electron\backend-client.js'
    'extension/dist/src/extension.js' = 'apps\vscode-extension\dist\src\extension.js'
    'extension/vsix/raw'              = 'apps\vscode-extension\aether-private-companion-0.1.0.vsix'
    'extension/vsix/canonical'        = "apps\vscode-extension\$script:CanonicalVSixName"
    'extension/vsix/inventory'        = $script:GeneratedVSixInventory
}
$script:Wp03LockfilePaths = @('apps\desktop\package-lock.json', 'apps\vscode-extension\package-lock.json', 'backend\uv.lock')
$script:Wp03SubstitutedDrives = $null
$script:CampaignWorkspaceRelative = 'project\synthetic-workspace'
# backend/aether/coding/transport.py -> DEFAULT_PORT
$script:ChannelPort = 47652
# Leave the fixture database alone for a fixed beat so a crashed previous run
# cannot be mistaken for a live one.
$script:CampaignSchema = 'wp03-campaign/1'

# --------------------------------------------------------------------------
# Output helpers
# --------------------------------------------------------------------------

function Write-Banner {
    param([Parameter(Mandatory = $true)][string]$Text)
    Write-Host ''
    Write-Host ('=' * 78) -ForegroundColor DarkGray
    Write-Host $Text -ForegroundColor Cyan
    Write-Host ('=' * 78) -ForegroundColor DarkGray
}

function Write-Step {
    param([Parameter(Mandatory = $true)][string]$Text)
    Write-Host "  -> $Text" -ForegroundColor Gray
}

function Write-Observed {
    param([Parameter(Mandatory = $true)][string]$Text)
    Write-Host "     $Text" -ForegroundColor DarkGray
}

function Write-Pass {
    param([Parameter(Mandatory = $true)][string]$Text)
    Write-Host "  [PASS] $Text" -ForegroundColor Green
}

function Write-Fail {
    param([Parameter(Mandatory = $true)][string]$Text)
    Write-Host "  [FAIL] $Text" -ForegroundColor Red
}

function Write-Skip {
    param([Parameter(Mandatory = $true)][string]$Text)
    Write-Host "  [SKIP] $Text" -ForegroundColor Yellow
}

<#
.SYNOPSIS
    Fails the current script with a specific exit code and a clear message.

.DESCRIPTION
    The campaign uses distinct exit codes so an operator (or a wrapper) can
    tell a contract violation from an environment problem without reading
    prose. Codes are documented in WP03_WINDOWS_ACCEPTANCE_RUNBOOK.md.
#>
function Stop-Campaign {
    param(
        [Parameter(Mandatory = $true)][string]$Message,
        [Parameter(Mandatory = $true)][int]$Code
    )
    Write-Host ''
    Write-Fail $Message
    Write-Host "  campaign stopped with exit code $Code" -ForegroundColor Red
    exit $Code
}

<#
.SYNOPSIS
    Runs a native command, asserting a zero exit code.

.DESCRIPTION
    Returns the combined stdout/stderr text so callers can parse version
    output. On failure the captured output is included in the exception: a
    silent failure here would let the campaign claim a check it never ran.
#>
function Invoke-Checked {
    param(
        [Parameter(Mandatory = $true)][string]$FilePath,
        [string[]]$Arguments = @(),
        [string]$WorkingDirectory = (Get-Location).Path,
        [switch]$AllowStderr,
        # Text piped to the child's stdin. Needed where the child would
        # otherwise want a temporary file: a 4 KB argument is close enough to
        # the Windows command-line limit to be worth not relying on.
        [string]$StandardInput
    )
    $previous = $ErrorActionPreference
    # Windows PowerShell 5.1 turns redirected native stderr into terminating
    # errors when ErrorActionPreference is 'Stop'. Capture instead of trap.
    $ErrorActionPreference = 'Continue'
    try {
        if ($PSBoundParameters.ContainsKey('StandardInput')) {
            $output = @($StandardInput) | & $FilePath @Arguments 2>&1 |
                ForEach-Object { $_.ToString() }
        }
        else {
            $output = & $FilePath @Arguments 2>&1 | ForEach-Object { $_.ToString() }
        }
        $exit = $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $previous
    }
    $text = ($output -join [Environment]::NewLine)
    if ($exit -ne 0) {
        throw "command failed (exit $exit): $FilePath $($Arguments -join ' ')`n$text"
    }
    if ($AllowStderr -and $text -match '(?im)^\s*(error|warning)\b') {
        Write-Observed "stderr/stdout note from $FilePath"
    }
    return $text
}

function Test-CommandAvailable {
    param([Parameter(Mandatory = $true)][string]$Name)
    return ($null -ne (Get-Command -Name $Name -ErrorAction SilentlyContinue))
}

<#
.SYNOPSIS
    Locates the repository root from this script's location.

.DESCRIPTION
    The tools live in <repo>\tools\windows, so the root is two levels up.
    Asserting the expected files exist prevents running the campaign from an
    unrelated directory (e.g. a partially copied folder).
#>
function Get-RepoRoot {
    param([Parameter(Mandatory = $true)][string]$ScriptRoot)
    $root = Split-Path -Parent (Split-Path -Parent $ScriptRoot)
    foreach ($required in @(
            'apps\desktop\package.json',
            'backend\pyproject.toml',
            'apps\vscode-extension\package.json',
            'docs\engineering\WP03_WINDOWS_ACCEPTANCE.md')) {
        $probe = Join-Path $root $required
        if (-not (Test-Path -LiteralPath $probe -PathType Leaf)) {
            throw "not a A.E.T.H.E.R checkout: missing $required (looked in $root)"
        }
    }
    return (Resolve-Path -LiteralPath $root).Path
}

<#
.SYNOPSIS
    Reads a JSON file with .NET Framework facilities (PS 5.1, no jq).

.DESCRIPTION
    Uses ConvertFrom-Json only; the file is read as UTF-8 text so a BOM or a
    non-ASCII author name cannot corrupt version parsing.
#>
function Read-JsonFile {
    param([Parameter(Mandatory = $true)][string]$Path)
    $text = [System.IO.File]::ReadAllText((Resolve-Path -LiteralPath $Path).Path, [System.Text.Encoding]::UTF8)
    return ($text | ConvertFrom-Json)
}

<#
.SYNOPSIS
    SHA-256 of a file as lower-case hex (PS 5.1: Get-FileHash exists).
#>
function Get-Sha256 {
    param([Parameter(Mandatory = $true)][string]$Path)
    $item = Get-Item -LiteralPath $Path -ErrorAction Stop
    if ($item.PSIsContainer) { throw "Get-Sha256 expects a file: $Path" }
    return (Get-FileHash -LiteralPath $item.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
}

<#
.SYNOPSIS
    Writes an evidence record next to the campaign root and to a durable log.

.DESCRIPTION
    Every stage appends one JSON object per line (JSONL). The format is
    intentionally append-only and machine-readable so the final report can be
    generated without re-running the campaign.
#>
function Write-Evidence {
    param(
        [Parameter(Mandatory = $true)][string]$CampaignRoot,
        [Parameter(Mandatory = $true)][string]$Stage,
        [Parameter(Mandatory = $true)][string]$Status,
        [hashtable]$Data = @{}
    )
    $record = [ordered]@{
        schema    = $script:CampaignSchema
        stage     = $Stage
        status    = $Status
        timestamp = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
        data      = $Data
    }
    $line = ($record | ConvertTo-Json -Depth 8 -Compress)
    $evidenceDir = Join-Path $CampaignRoot 'evidence'
    if (-not (Test-Path -LiteralPath $evidenceDir)) {
        New-Item -ItemType Directory -Path $evidenceDir -Force | Out-Null
    }
    Add-Content -LiteralPath (Join-Path $evidenceDir 'campaign.jsonl') -Value $line -Encoding UTF8
}

<#
.SYNOPSIS
    Asserts that the checked-out source still matches the contract the
    campaign was written against.

.DESCRIPTION
    The acceptance procedure is only meaningful for the exact reviewed
    source. If a version, port, marker or flag changed, the campaign stops
    instead of proceeding against assumptions baked into these scripts.
#>
function Assert-SourceContract {
    param([Parameter(Mandatory = $true)][string]$RepoRoot)

    $problems = New-Object System.Collections.Generic.List[string]

    $desktop = Read-JsonFile (Join-Path $RepoRoot 'apps\desktop\package.json')
    if ($desktop.engines.node -ne $script:ExpectedNodeVersion) {
        $problems.Add("apps/desktop engines.node is '$($desktop.engines.node)', expected '$($script:ExpectedNodeVersion)'")
    }
    if ($desktop.packageManager -ne "npm@$($script:ExpectedNpmVersion)") {
        $problems.Add("apps/desktop packageManager is '$($desktop.packageManager)', expected 'npm@$($script:ExpectedNpmVersion)'")
    }
    if ($desktop.devDependencies.electron -ne $script:ExpectedElectronVersion) {
        $problems.Add("apps/desktop electron is '$($desktop.devDependencies.electron)', expected '$($script:ExpectedElectronVersion)'")
    }

    $extension = Read-JsonFile (Join-Path $RepoRoot 'apps\vscode-extension\package.json')
    if ($extension.engines.vscode -ne $script:ExpectedVSCodeEngine) {
        $problems.Add("extension engines.vscode is '$($extension.engines.vscode)', expected '$($script:ExpectedVSCodeEngine)'")
    }

    $backendClient = Join-Path $RepoRoot 'apps\desktop\electron\backend-client.ts'
    $backendText = [System.IO.File]::ReadAllText($backendClient, [System.Text.Encoding]::UTF8)
    if ($backendText -notmatch "expectedPythonVersion \?\? '([0-9]+\.[0-9]+\.[0-9]+)'") {
        $problems.Add('backend-client.ts no longer declares a default expected Python version')
    }
    elseif ($matches[1] -ne $script:ExpectedPythonVersion) {
        $problems.Add("backend-client.ts default Python is '$($matches[1])', expected '$($script:ExpectedPythonVersion)'")
    }

    $storagePath = Join-Path $RepoRoot 'backend\aether\channel\app_storage.py'
    $storageText = [System.IO.File]::ReadAllText($storagePath, [System.Text.Encoding]::UTF8)
    if ($storageText -notmatch "FIXTURE_MARKER = `"([^`"]+)`"") {
        $problems.Add('app_storage.py no longer declares FIXTURE_MARKER')
    }
    elseif ($matches[1] -ne $script:FixtureMarker) {
        $problems.Add("app_storage.py FIXTURE_MARKER is '$($matches[1])', expected '$($script:FixtureMarker)'")
    }
    if ($storageText -notmatch 'AETHER_ACCEPTANCE_MODE' -or $storageText -notmatch 'AETHER_FIXTURE_DB') {
        $problems.Add('app_storage.py no longer reads the acceptance-mode / fixture-db environment variables')
    }
    # The campaign namespace must agree with the backend, in both directions:
    # the marker we create has to be the marker the backend validates, and it
    # must not be the fixture marker that carries mutation authority.
    if ($storageText -notmatch "METADATA_ONLY_MARKER = `"([^`"]+)`"") {
        $problems.Add('app_storage.py no longer declares METADATA_ONLY_MARKER')
    }
    elseif ($matches[1] -ne $script:MetadataOnlyMarker) {
        $problems.Add("app_storage.py METADATA_ONLY_MARKER is '$($matches[1])', expected '$($script:MetadataOnlyMarker)'")
    }
    if ($script:MetadataOnlyMarker -eq $script:FixtureMarker) {
        $problems.Add('the metadata-only campaign marker must differ from the fixture marker')
    }

    $transportPath = Join-Path $RepoRoot 'backend\aether\coding\transport.py'
    $transportText = [System.IO.File]::ReadAllText($transportPath, [System.Text.Encoding]::UTF8)
    if ($transportText -notmatch "DEFAULT_PORT = (\d+)") {
        $problems.Add('transport.py no longer declares DEFAULT_PORT')
    }
    elseif ([int]$matches[1] -ne $script:ChannelPort) {
        $problems.Add("transport.py DEFAULT_PORT is '$($matches[1])', expected '$($script:ChannelPort)'")
    }

    # The launch contract moved to launch-spec.ts in CP15. Checking main.ts for
    # the flags would pass on a checkout where the resolver is broken, and fail
    # on one where it is correct - the check has to follow the authority, not
    # the file it used to live in.
    $launchSpecPath = Join-Path $RepoRoot 'apps\desktop\electron\launch-spec.ts'
    if (-not (Test-Path -LiteralPath $launchSpecPath -PathType Leaf)) {
        $problems.Add('apps/desktop/electron/launch-spec.ts is missing; the launch resolver has moved or been removed')
    }
    else {
        $launchSpecText = [System.IO.File]::ReadAllText($launchSpecPath, [System.Text.Encoding]::UTF8)
        if ($launchSpecText -notmatch "'-P', '-I', '-B', '-u', '-m'") {
            $problems.Add('launch-spec.ts no longer launches the backend with -P -I -B -u -m')
        }
        if ($launchSpecText -notmatch 'AETHER_ACCEPTANCE_MODE === ''fixture''') {
            $problems.Add("launch-spec.ts no longer gates fixture acceptance on AETHER_ACCEPTANCE_MODE === 'fixture'")
        }
        # The metadata-only branch is the point of CP15: without it the
        # application silently launches against per-user storage.
        if ($launchSpecText -notmatch 'AETHER_METADATA_ONLY_LAUNCH') {
            $problems.Add('launch-spec.ts no longer recognises the metadata-only marker')
        }
        if ($launchSpecText -notmatch [regex]::Escape($script:MetadataOnlyMarker)) {
            $problems.Add("launch-spec.ts does not declare the campaign marker '$($script:MetadataOnlyMarker)'")
        }
        # The launcher's marker and the backend's must be the same string, or
        # the launcher builds a spec the backend refuses.
        if ($storageText -match "METADATA_ONLY_MARKER = `"([^`"]+)`"") {
            if ($matches[1] -ne $script:MetadataOnlyMarker) {
                $problems.Add('app_storage.py METADATA_ONLY_MARKER and the campaign marker disagree')
            }
        }
    }

    # main.ts must delegate to that resolver rather than grow its own copy.
    $mainPath = Join-Path $RepoRoot 'apps\desktop\electron\main.ts'
    $mainText = [System.IO.File]::ReadAllText($mainPath, [System.Text.Encoding]::UTF8)
    if ($mainText -notmatch "from '\./launch-spec'") {
        $problems.Add('main.ts no longer imports the launch resolver from ./launch-spec')
    }
    if ($mainText -match 'env\.AETHER_METADATA_ONLY_LAUNCH' -or $mainText -match 'env\.AETHER_APP_DB') {
        $problems.Add('main.ts makes its own launch decisions instead of delegating to launch-spec.ts')
    }

    if ($problems.Count -gt 0) {
        $detail = ($problems | ForEach-Object { "    - $_" }) -join [Environment]::NewLine
        throw "the checked-out source no longer matches the reviewed contract:`n$detail"
    }
}

<#
.SYNOPSIS
    Creates a fresh campaign root and returns its absolute path.

.DESCRIPTION
    The root is named ``AETHER-Phase2-Fixture-<label>-<utc>`` so the backend's
    own fixture validation accepts the layout, and it is created *only* if it
    does not already exist: an existing directory means an earlier campaign
    may have left state behind and must not be reused.
#>
function New-CampaignRoot {
    param(
        [Parameter(Mandatory = $true)][string]$Parent,
        [Parameter(Mandatory = $true)][string]$Label
    )
    if (-not [System.IO.Path]::IsPathRooted($Parent)) {
        throw "campaign parent must be an absolute path: $Parent"
    }
    if (-not (Test-Path -LiteralPath $Parent -PathType Container)) {
        throw "campaign parent does not exist: $Parent (create it explicitly; the campaign does not create parents)"
    }
    $stamp = (Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssZ')
    $name = "$($script:MetadataOnlyMarker)$Label-$stamp"
    $root = Join-Path $Parent $name
    if (Test-Path -LiteralPath $root) {
        throw "campaign root already exists: $root (refusing to reuse state)"
    }
    New-Item -ItemType Directory -Path $root -Force | Out-Null
    foreach ($child in @('project', 'storage', 'evidence')) {
        New-Item -ItemType Directory -Path (Join-Path $root $child) -Force | Out-Null
    }
    return (Resolve-Path -LiteralPath $root).Path
}

<#
.SYNOPSIS
    Returns the three canonical paths of a campaign root, asserting layout.

.DESCRIPTION
    Mirrors backend/aether/channel/app_storage.py fixture_layout(): the
    database must be ``<root>\storage\tasks.sqlite3`` and the mutable project
    must be ``<root>\project``. Both are asserted to exist so a typo cannot
    produce a layout the backend would refuse for a *different* reason.
#>
function Get-CampaignLayout {
    param([Parameter(Mandatory = $true)][string]$CampaignRoot)
    $root = (Resolve-Path -LiteralPath $CampaignRoot).Path
    if ((Split-Path -Leaf $root) -notlike "$($script:MetadataOnlyMarker)*") {
        throw "campaign root is not named with the metadata-only campaign marker: $root"
    }
    # A fixture root must never be adopted as a metadata-only campaign. The
    # backend refuses that combination too; failing here means the operator
    # learns before anything is created rather than at launch.
    if ((Split-Path -Leaf $root) -like "$($script:FixtureMarker)*") {
        throw "campaign root is a fixture root, which carries mutation authority: $root"
    }
    $project = Join-Path $root 'project'
    $storage = Join-Path $root 'storage'
    foreach ($dir in @($project, $storage)) {
        if (-not (Test-Path -LiteralPath $dir -PathType Container)) {
            throw "campaign layout is incomplete: $dir is missing"
        }
    }
    return [pscustomobject]@{
        Root       = $root
        Project    = (Resolve-Path -LiteralPath $project).Path
        Storage    = (Resolve-Path -LiteralPath $storage).Path
        Database   = Join-Path $storage 'tasks.sqlite3'
        Evidence   = Join-Path $root 'evidence'
        Electron   = Join-Path $root 'electron-user-data'
        VSCodeData       = Join-Path $root 'vscode-user-data'
        VSCodeExt        = Join-Path $root 'vscode-extensions'
        VSCodeSharedData = Join-Path $root 'vscode-shared'
    }
}

<#
.SYNOPSIS
    True when any component of a path is a reparse point (junction/symlink).

.DESCRIPTION
    The acceptance procedure must not follow a redirect into user storage.
    This is a *reporting* check for the operator: the authoritative check is
    the backend's own fixture_layout() validation at startup.
#>
function Test-ReparsePointOnPath {
    param([Parameter(Mandatory = $true)][string]$Path)
    $full = [System.IO.Path]::GetFullPath($Path)
    $current = $full
    while ($true) {
        $item = Get-Item -LiteralPath $current -Force -ErrorAction SilentlyContinue
        if ($null -ne $item -and ($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint)) {
            return $true
        }
        $parent = Split-Path -Parent $current
        if ([string]::IsNullOrEmpty($parent) -or $parent -eq $current) { break }
        $current = $parent
    }
    return $false
}

<#
.SYNOPSIS
    Lists the TCP listeners owned by a process tree, then by port.

.DESCRIPTION
    Cleanup evidence for the campaign: the Electron tree must be gone and the
    single fixed channel port must no longer be listening. Uses
    Get-NetTCPConnection (present on Windows 8+/Server 2012+, no admin
    rights required for a per-user process) with a netstat fallback for
    environments where the cmdlet is unavailable.
#>
function Get-ListeningPortOwners {
    param([Parameter(Mandatory = $true)][int]$Port)
    $owners = @()
    if (Test-CommandAvailable 'Get-NetTCPConnection') {
        $connections = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
        if ($null -ne $connections) {
            foreach ($connection in $connections) { $owners += [int]$connection.OwningProcess }
        }
    }
    else {
        $lines = & netstat.exe -ano -p tcp 2>$null
        foreach ($line in $lines) {
            $fields = ($line -split '\s+') | Where-Object { $_ -ne '' }
            if ($fields.Count -ge 5 -and $fields[1] -match ":$Port$" -and $fields[3] -eq 'LISTENING') {
                $owners += [int]$fields[4]
            }
        }
    }
    return ($owners | Sort-Object -Unique)
}

<#
.SYNOPSIS
    SHA-256 of a UTF-8 string, used to digest a whole manifest in one value.
#>
function Get-StringSha256 {
    param([Parameter(Mandatory = $true)][AllowEmptyString()][string]$Text)

    $sha = [System.Security.Cryptography.SHA256]::Create()
    try {
        $bytes = [System.Text.Encoding]::UTF8.GetBytes($Text)
        return ([System.BitConverter]::ToString($sha.ComputeHash($bytes)) -replace '-', '').ToLowerInvariant()
    }
    finally {
        $sha.Dispose()
    }
}

<#
.SYNOPSIS
    Canonical containment test: is $Child inside $Parent?

.DESCRIPTION
    Compares resolved absolute paths with a separator-aware prefix and an
    ordinal-ignore-case comparison, after resolving both sides. String prefix
    matching is not containment: "C:\campaign\x" is a prefix-match for
    "C:\campaign2", and neither approach follows a reparse point.

    Refuses symlinked/junctioned children outright rather than resolving
    through them, because "the path I was given" and "the file I would touch"
    must not be allowed to differ.
#>
function Test-CanonicalContainment {
    param(
        [Parameter(Mandatory = $true)][string]$Parent,
        [Parameter(Mandatory = $true)][string]$Child
    )

    if ([string]::IsNullOrWhiteSpace($Parent) -or [string]::IsNullOrWhiteSpace($Child)) { return $false }
    if (-not [System.IO.Path]::IsPathRooted($Parent) -or -not [System.IO.Path]::IsPathRooted($Child)) { return $false }

    try {
        $parentFull = [System.IO.Path]::GetFullPath($Parent).TrimEnd([char[]]@('\', '/'))
        $childItem = Get-Item -LiteralPath $Child -Force -ErrorAction Stop
        if (($childItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) { return $false }
        $childFull = [System.IO.Path]::GetFullPath($Child)
    }
    catch {
        return $false
    }

    if ($childFull.Length -le $parentFull.Length) { return $false }
    if (-not $childFull.StartsWith($parentFull, [System.StringComparison]::OrdinalIgnoreCase)) { return $false }
    $boundary = $childFull.Substring($parentFull.Length, 1)
    return ($boundary -eq [System.IO.Path]::DirectorySeparatorChar -or $boundary -eq [System.IO.Path]::AltDirectorySeparatorChar -or $boundary -eq '/')
}

<#
.SYNOPSIS
    Fingerprints a storage location and the SQLite sidecars beside it.

.DESCRIPTION
    A database is not one file. A rollback journal, a WAL and a write-ahead
    shared-memory file can all carry state, and a campaign that "did not change
    the database" while leaving a -wal behind has still touched the location.

    Returns presence and SHA-256 for the database, its journal/WAL/SHM siblings,
    and their -journal companions, so a before/after comparison covers the
    actual on-disk footprint.
#>
function Get-StorageFingerprint {
    param([Parameter(Mandatory = $true)][string]$Path)

    # One consistent structured type, outer record AND nested members.
    #
    # This used to build [ordered]@{} literals, i.e.
    # System.Collections.Specialized.OrderedDictionary. A PowerShell
    # OrderedDictionary exposes its *dictionary infrastructure* through
    # PSObject.Properties -- Count, Keys, Values, IsReadOnly, IsFixedSize,
    # SyncRoot, IsSynchronized -- not its keys. So $fingerprint.PSObject.Properties
    # returned infrastructure members, `Properties['path']` was $null, and the
    # live shape check failed with "the fingerprint has no 'path' property".
    # The same type produced the same defect in Compare-WorkspaceInventory, where
    # the dictionary's own property names were reported as removed files.
    #
    # A deserialized record is a PSCustomObject (ConvertFrom-Json), whose
    # PSObject.Properties DOES expose 'path' and 'files'. The two representations
    # therefore disagreed, and live/live and JSON/live comparisons returned false
    # while JSON/JSON returned true.
    #
    # Emitting [pscustomobject] everywhere makes the live and deserialized shapes
    # the same shape. The serialized form is unchanged: ConvertTo-Json renders
    # both as {"path": ..., "files": [{...}]}.
    $candidates = New-Object System.Collections.Generic.List[string]
    $candidates.Add($Path)
    foreach ($suffix in @('-journal', '-wal', '-shm')) {
        $candidates.Add("$Path$suffix")
    }
    # A WAL-mode database can also have its journal beside the -wal.
    $candidates.Add("$Path-wal-journal")

    $files = New-Object System.Collections.Generic.List[object]
    foreach ($candidate in $candidates) {
        if (Test-Path -LiteralPath $candidate -PathType Leaf) {
            $files.Add([pscustomobject]@{
                path    = $candidate
                present = $true
                sha256  = (Get-Sha256 -Path $candidate)
                bytes   = (Get-Item -LiteralPath $candidate).Length
            })
        }
        else {
            $files.Add([pscustomobject]@{
                path    = $candidate
                present = $false
                sha256  = $null
                bytes   = $null
            })
        }
    }
    return [pscustomobject]@{
        path  = $Path
        files = $files.ToArray()
    }
}

<#
.SYNOPSIS
    Compares a directory's current files against a recorded workspace inventory.

.DESCRIPTION
    The recorded baseline is a map of full path -> sha256 captured before launch.
    Checking only the recorded keys detects modification but not ADDITION: a file
    created in the synthetic workspace during the campaign leaves every recorded
    hash intact, so a hash-only check passes on a directory that is no longer the
    one that was baselined.

    This compares both directions:
      * every recorded file must still exist, unchanged in length and content;
      * every file now present must have been recorded.

    Returns Ok plus Added, Removed, Changed and an Error string for a malformed
    baseline. Never throws.
#>
function Format-StorageDifferences {
    <#
    .SYNOPSIS
        Renders comparison differences as text for logs and evidence.

    .DESCRIPTION
        Differences are objects now (Kind, Path, Detail) so a caller can assert
        exactly what changed. Display sites still want one line each; joining the
        objects directly would print "System.Management.Automation.PSCustomObject".
    #>
    param([AllowNull()]$Comparison)

    if ($null -eq $Comparison) { return @() }
    if (-not [string]::IsNullOrWhiteSpace([string]$Comparison.Error)) {
        return @([string]$Comparison.Error)
    }
    $lines = New-Object System.Collections.Generic.List[string]
    foreach ($difference in @($Comparison.Differences)) {
        $lines.Add([string]$difference.Detail)
    }
    return $lines.ToArray()
}

function Get-WorkspaceEntries {
    <#
    .SYNOPSIS
        Normalises a workspace baseline (path -> sha256 map) to entry objects.

    .DESCRIPTION
        A workspace baseline legitimately has two representations:

          * in memory at launch, Start-IsolatedSession builds [ordered]@{} --
            System.Collections.Specialized.OrderedDictionary;
          * after ConvertFrom-Json, it is a PSCustomObject with one property per
            recorded file.

        Reading either through PSObject.Properties is wrong for the first.
        An OrderedDictionary's PSObject.Properties surface is its dictionary
        infrastructure (Count, Keys, Values, IsReadOnly, IsFixedSize, SyncRoot,
        IsSynchronized), so enumerating it reported those names as removed files
        and the launch baseline failed against itself. This was measured, not
        inferred: an OrderedDictionary baseline returned false while the same
        data as a PSCustomObject returned true.

        This returns an array of { Path, Sha256 }, or an Error string.
    #>
    param([AllowNull()]$Baseline)

    $entries = New-Object System.Collections.Generic.List[object]

    if ($null -eq $Baseline) { return @{ Error = 'the workspace baseline is missing'; Entries = @() } }

    if ($Baseline -is [System.Collections.IDictionary]) {
        foreach ($key in @($Baseline.Keys)) {
            $entries.Add([pscustomobject]@{ Path = [string]$key; Sha256 = [string]$Baseline[$key] })
        }
        return @{ Error = $null; Entries = $entries.ToArray() }
    }

    $typeName = $Baseline.GetType().FullName
    if ($typeName -ne 'System.Management.Automation.PSCustomObject') {
        return @{
            Error   = "the workspace baseline has an unsupported representation ($typeName)"
            Entries = @()
        }
    }

    foreach ($property in @($Baseline.PSObject.Properties)) {
        $entries.Add([pscustomobject]@{
            Path   = [string]$property.Name
            Sha256 = [string]$property.Value
        })
    }
    return @{ Error = $null; Entries = $entries.ToArray() }
}

function Compare-WorkspaceInventory {
    <#
    .SYNOPSIS
        Compares a directory's current files against a recorded workspace inventory.

    .DESCRIPTION
        The recorded baseline is a map of full path -> sha256 captured before
        launch. Checking only the recorded keys detects modification but not
        ADDITION: a file created in the synthetic workspace during the campaign
        leaves every recorded hash intact, so a hash-only check passes on a
        directory that is no longer the one that was baselined.

        This compares both directions:
          * every recorded file must still exist, unchanged in content;
          * every file now present must have been recorded.

        Both baseline representations are accepted through Get-WorkspaceEntries,
        so the in-memory launch baseline and the deserialized contract baseline
        behave identically. Anything else fails closed with an Error.

        Returns Ok, Added, Removed, Changed and an Error string. Never throws.
    #>
    param(
        [Parameter(Mandatory = $true)][string]$WorkspacePath,
        [Parameter(Mandatory = $true)][AllowNull()]$Baseline
    )

    $added = New-Object System.Collections.Generic.List[string]
    $removed = New-Object System.Collections.Generic.List[string]
    $changed = New-Object System.Collections.Generic.List[string]

    $normalised = Get-WorkspaceEntries -Baseline $Baseline
    if ($normalised.Error) {
        return [pscustomobject]@{
            Ok = $false; Added = @(); Removed = @(); Changed = @()
            Error = $normalised.Error
        }
    }
    $recorded = @($normalised.Entries)
    if ($recorded.Count -eq 0) {
        return [pscustomobject]@{
            Ok = $false; Added = @(); Removed = @(); Changed = @()
            Error = 'the recorded workspace baseline contains no files'
        }
    }

    if (-not (Test-Path -LiteralPath $WorkspacePath -PathType Container)) {
        return [pscustomobject]@{
            Ok = $false; Added = @(); Removed = @(); Changed = @()
            Error = "the synthetic workspace is gone: $WorkspacePath"
        }
    }

    # Enumerate exactly as the baseline did: top-level files only, since the
    # synthetic workspace is flat and a recursive walk would report files the
    # baseline was never meant to describe.
    $current = @{}
    foreach ($file in @(Get-ChildItem -LiteralPath $WorkspacePath -File)) {
        $current[$file.FullName] = $file
    }

    $recordedPaths = @{}
    foreach ($entry in $recorded) {
        $path = [string]$entry.Path
        if ([string]::IsNullOrWhiteSpace($path)) {
            return [pscustomobject]@{
                Ok = $false; Added = @(); Removed = @(); Changed = @()
                Error = 'the recorded workspace baseline contains an entry with no path'
            }
        }
        if ([string]::IsNullOrWhiteSpace([string]$entry.Sha256)) {
            return [pscustomobject]@{
                Ok = $false; Added = @(); Removed = @(); Changed = @()
                Error = "the recorded baseline has no hash for $path"
            }
        }
        $recordedPaths[$path] = $entry.Sha256
        if (-not $current.ContainsKey($path)) {
            $removed.Add($path)
            continue
        }
        if ((Get-Sha256 -Path $path) -ne [string]$entry.Sha256) {
            $changed.Add($path)
        }
    }

    foreach ($path in $current.Keys) {
        if (-not $recordedPaths.ContainsKey([string]$path)) {
            $added.Add([string]$path)
        }
    }

    return [pscustomobject]@{
        Ok      = ($added.Count -eq 0 -and $removed.Count -eq 0 -and $changed.Count -eq 0)
        Added   = $added.ToArray()
        Removed = $removed.ToArray()
        Changed = $changed.ToArray()
        Error   = $null
    }
}

<#
.SYNOPSIS
    Validates a recorded storage fingerprint against its own required shape.

.DESCRIPTION
    Get-StorageFingerprint returns one object:

        path   - the database path the fingerprint was taken for
        files  - exactly five members, in order: the database, -journal, -wal,
                 -shm and -wal-journal, each with path, present, sha256, bytes

    Consumers previously read applicationDatabase, databaseSha256 and
    sidecarFingerprints - three properties this function has never returned. In
    PowerShell those reads yield $null, and `$null -ne $null` is false, so every
    storage comparison silently passed. A baseline that cannot be validated is
    not a weaker check, it is no check.

    This returns an error string, or $null when the record is well formed.
#>
function Get-StorageSuffixes {
    # The four sidecars that sit beside the database. Declared once so the
    # producer and the validator cannot disagree about the expected set.
    return @('-journal', '-wal', '-shm', '-wal-journal')
}

function Test-StorageRecordType {
    <#
    .SYNOPSIS
        Returns an error string unless the record is a supported representation.

    .DESCRIPTION
        Two representations are supported, and they must expose the same
        property view: a PSCustomObject (live, and what ConvertFrom-Json
        produces) and an OrderedDictionary wrapped as [pscustomobject].

        What is NOT supported is a bare System.Collections.Specialized.
        OrderedDictionary. Its PSObject.Properties surface is the dictionary's
        infrastructure -- Count, Keys, Values, IsReadOnly, IsFixedSize, SyncRoot,
        IsSynchronized -- not its keys, so a property check reports "no 'path'
        property" for a record that plainly has one. Accepting it silently is
        how the live/live comparison came to return false.
    #>
    param([AllowNull()]$Record, [string]$What = 'the record')

    if ($null -eq $Record) { return "$What is missing" }

    $typeName = $Record.GetType().FullName
    if ($typeName -eq 'System.Collections.Specialized.OrderedDictionary') {
        return ("$What is a bare OrderedDictionary, whose PSObject.Properties surface is the " +
            'dictionary infrastructure rather than its keys; wrap it as [pscustomobject] or pass ' +
            'the deserialized form')
    }
    if ($typeName -eq 'System.Management.Automation.PSCustomObject' -or
        $null -ne $Record.PSObject.Properties['path']) {
        return $null
    }
    return "$What has an unsupported representation ($typeName)"
}

function Test-StorageFingerprintShape {
    <#
    .SYNOPSIS
        Returns an error string, or $null when the fingerprint is well formed.

    .DESCRIPTION
        Validates the fixed five-member shape, the supported representation, and
        - when $ExpectedPath is supplied - that the members are the *expected*
        paths for that database, not merely five unique arbitrary paths. A record
        whose files are five unrelated paths with valid hashes is not a
        fingerprint of anything.
    #>
    param(
        [Parameter(Mandatory = $true)][AllowNull()]$Fingerprint,
        [string]$ExpectedPath,
        # Skip the exact-path set check. Only for fixtures that deliberately
        # record paths other than the canonical five.
        [switch]$AllowUnexpectedPaths
    )

    $typeError = Test-StorageRecordType -Record $Fingerprint -What 'the fingerprint'
    if ($typeError) { return $typeError }

    foreach ($field in @('path', 'files')) {
        if ($null -eq $Fingerprint.PSObject.Properties[$field]) {
            return "the fingerprint has no '$field' property"
        }
    }
    if ([string]::IsNullOrWhiteSpace([string]$Fingerprint.path)) {
        return 'the fingerprint records no database path'
    }
    if ($ExpectedPath -and [string]$Fingerprint.path -ne $ExpectedPath) {
        return ("the fingerprint is for '$($Fingerprint.path)', not '$ExpectedPath'")
    }

    $files = @($Fingerprint.files)
    # Five fixed members. Fewer means the record was written by something else or
    # truncated; more means a second, incompatible schema is in circulation.
    if ($files.Count -ne 5) {
        return "the fingerprint has $($files.Count) members; exactly 5 are required"
    }

    $seen = New-Object System.Collections.Generic.HashSet[string] (([System.StringComparer]::OrdinalIgnoreCase))
    foreach ($member in $files) {
        $memberTypeError = Test-StorageRecordType -Record $member -What 'a fingerprint member'
        if ($memberTypeError) { return $memberTypeError }
        foreach ($field in @('path', 'present', 'sha256', 'bytes')) {
            if ($null -eq $member.PSObject.Properties[$field]) {
                return "a fingerprint member has no '$field' property"
            }
        }
        if ([string]::IsNullOrWhiteSpace([string]$member.path)) {
            return 'a fingerprint member records no path'
        }
        if (-not $seen.Add([string]$member.path)) {
            return "the fingerprint records the path twice: $($member.path)"
        }
        $present = [bool]$member.present
        if ($present) {
            if ([string]::IsNullOrWhiteSpace([string]$member.sha256)) {
                return "a present member has no sha256: $($member.path)"
            }
            if ($member.sha256 -notmatch '^[0-9a-fA-F]{64}$') {
                return "a member sha256 is not 64 hex characters: $($member.path)"
            }
            if ($null -eq $member.bytes -or [long]$member.bytes -lt 0) {
                return "a present member has no byte count: $($member.path)"
            }
        }
        else {
            if ($null -ne $member.sha256) {
                return "an absent member carries a sha256: $($member.path)"
            }
            if ($null -ne $member.bytes) {
                return "an absent member carries a byte count: $($member.path)"
            }
        }
    }

    # The five members must be THIS database and its four sidecars.
    if (-not $AllowUnexpectedPaths) {
        $expected = @([string]$Fingerprint.path)
        foreach ($suffix in @(Get-StorageSuffixes)) { $expected += "$($Fingerprint.path)$suffix" }
        for ($i = 0; $i -lt $expected.Count; $i++) {
            $observed = [string]$files[$i].path
            if ($observed -ne $expected[$i]) {
                return ("member $($i + 1) is '$observed', expected '$($expected[$i])'; the members " +
                    'must be the database and its four sidecars in a fixed order')
            }
        }
    }

    return $null
}

<#
.SYNOPSIS
    Compares two storage fingerprints member by member. Fail-closed.

.DESCRIPTION
    Both records are validated first, so a malformed baseline is reported as
    malformed rather than being compared field-by-field into a vacuous match.
    The comparison covers all five members: presence, exact path, byte count and
    digest. A sidecar appearing, disappearing, growing or changing content is a
    difference.

    Returns an object with Ok and a list of Differences. Never throws.
#>
function Compare-StorageFingerprint {
    <#
    .SYNOPSIS
        Compares two storage fingerprints member by member. Fail-closed.

    .DESCRIPTION
        Both records are validated first, so a malformed baseline is reported as
        malformed rather than being compared field-by-field into a vacuous match.
        The comparison covers all five members: presence, exact path, byte count
        and digest.

        Each difference carries a Kind and a Path so a caller can assert WHAT
        changed with respect to WHICH file. A test that only asserts "the
        comparison returned false" cannot distinguish a detected mutation from an
        invalid baseline, and both database-creation and sidecar-deletion
        regressions passed for exactly that reason.

        Kinds: 'unexpected' (a path in Actual that Expected does not have),
        'missing' (a path in Expected absent from Actual), 'presence',
        'bytes' and 'sha256'.
    #>
    param(
        [Parameter(Mandatory = $true)][AllowNull()]$Expected,
        [Parameter(Mandatory = $true)][AllowNull()]$Actual
    )

    $differences = New-Object System.Collections.Generic.List[object]

    $expectedError = Test-StorageFingerprintShape -Fingerprint $Expected
    if ($expectedError) {
        return [pscustomobject]@{
            Ok          = $false
            Invalid     = 'expected'
            Error       = "the recorded baseline is invalid: $expectedError"
            Differences = @()
        }
    }
    $actualError = Test-StorageFingerprintShape -Fingerprint $Actual -ExpectedPath ([string]$Expected.path)
    if ($actualError) {
        return [pscustomobject]@{
            Ok          = $false
            Invalid     = 'actual'
            Error       = "the current fingerprint is invalid: $actualError"
            Differences = @()
        }
    }

    $actualByPath = @{}
    foreach ($member in @($Actual.files)) {
        $actualByPath[[string]$member.path] = $member
    }

    foreach ($before in @($Expected.files)) {
        $path = [string]$before.path
        if (-not $actualByPath.ContainsKey($path)) {
            $differences.Add([pscustomobject]@{
                Kind = 'missing'; Path = $path; Detail = "$path is no longer part of the fingerprint"
            })
            continue
        }
        $after = $actualByPath[$path]
        if ([bool]$before.present -ne [bool]$after.present) {
            $differences.Add([pscustomobject]@{
                Kind   = 'presence'
                Path   = $path
                Detail = "$path presence changed from $([bool]$before.present) to $([bool]$after.present)"
            })
            continue
        }
        if (-not [bool]$before.present) {
            continue
        }
        if ([long]$before.bytes -ne [long]$after.bytes) {
            $differences.Add([pscustomobject]@{
                Kind   = 'bytes'
                Path   = $path
                Detail = "$path size changed from $($before.bytes) to $($after.bytes) bytes"
            })
        }
        if ([string]$before.sha256 -ne [string]$after.sha256) {
            $differences.Add([pscustomobject]@{
                Kind = 'sha256'; Path = $path; Detail = "$path content changed"
            })
        }
    }

    # A path present in Actual and absent from Expected. Only reachable when the
    # two records describe different databases; the validator pins both to the
    # same five paths, so this is a defence-in-depth branch rather than the
    # normal way a changed database is detected.
    $expectedPaths = @{}
    foreach ($member in @($Expected.files)) { $expectedPaths[[string]$member.path] = $true }
    foreach ($member in @($Actual.files)) {
        if (-not $expectedPaths.ContainsKey([string]$member.path)) {
            $differences.Add([pscustomobject]@{
                Kind = 'unexpected'; Path = [string]$member.path
                Detail = "$($member.path) is not part of the recorded baseline"
            })
        }
    }

    return [pscustomobject]@{
        Ok          = ($differences.Count -eq 0)
        Invalid     = $null
        Error       = $null
        Differences = $differences.ToArray()
    }
}

<#
.SYNOPSIS
    Captures the durable identity of one process, not merely its numeric id.

.DESCRIPTION
    A Windows pid is reusable. Terminating "pid 4321" after recording it is a
    guess that the process still occupying that id is the one we started.
    This was the actual defect in Stop-IsolatedSession: it recorded pids at
    launch and trusted them at shutdown.

    The recorded identity is the tuple Windows itself uses to distinguish
    process instances:

      * ProcessId              - numeric id (volatile)
      * CreationDate           - instance boundary, ticks (seconds resolution)
      * ParentProcessId        - lineage at capture time
      * ExecutablePath         - resolved image path
      * ExecutableSha256       - the image bytes actually on disk

    Verification requires ALL of them to match. A mismatch is not "probably
    still ours": it is a different process and must be refused.

.PARAMETER ProcessId
    The numeric process id to capture.
#>
function Get-ProcessIdentity {
    param([Parameter(Mandatory = $true)][int]$ProcessId)

    $row = Get-CimInstance -ClassName Win32_Process `
        -Filter "ProcessId = $ProcessId" -OperationTimeoutSec 5 -ErrorAction SilentlyContinue
    if ($null -eq $row) { return $null }

    $path = [string]$row.ExecutablePath
    $digest = $null
    if (-not [string]::IsNullOrWhiteSpace($path) -and (Test-Path -LiteralPath $path -PathType Leaf)) {
        $digest = Get-Sha256 -Path $path
    }

    # CreationDate is a DateTime from CIM. Persist it as ticks so the
    # comparison is exact and culture-independent across recordings.
    $created = $row.CreationDate
    $createdTicks = $null
    if ($null -ne $created) {
        try { $createdTicks = ([datetime]$created).ToUniversalTime().Ticks } catch { $createdTicks = $null }
    }

    # Full-resolution creation time from the .NET process interface.
    #
    # This is the value that gets COMPARED, so it must come from the same
    # interface that produces the live value at verification time. CIM's
    # CreationDate and Process.StartTime do not agree: in the owner's four native
    # samples they differed by +8, +8, +1 and +3 ticks -- 0.8, 0.8, 0.1 and 0.3
    # microseconds -- because CIM reports FILETIME through WMI while .NET reads
    # the process object. The two are the same instant through different
    # pipelines, so comparing one against the other refused every process, which
    # is exactly what the native shutdown run reported, four times, before
    # signalling anything.
    #
    # The deltas are TINY. That is the point: they are far below any threshold a
    # tolerance could sensibly use, and two of them are a single tick. A
    # tolerance wide enough to admit +1 would admit a recycled pid that started a
    # tick away, so the fix is to remove the cross-interface comparison, not to
    # widen it.
    #
    # StartTime is read from a pid-opened handle. A pid that has since been
    # reused therefore yields the NEW process's start time, which will not match
    # the record; an exited pid throws and yields $null. Both are refusals.
    $startTicks = $null
    try {
        $live = Get-Process -Id ([int]$row.ProcessId) -ErrorAction Stop
        $startTicks = $live.StartTime.ToUniversalTime().Ticks
    }
    catch { $startTicks = $null }

    # [pscustomobject], not [ordered]@{}, for the same reason spelled out at
    # Get-StorageFingerprint: an OrderedDictionary exposes its *dictionary
    # infrastructure* through PSObject.Properties -- Count, Keys, Values,
    # IsReadOnly -- and not its keys. Test-ProcessIdentity probes
    # PSObject.Properties['startTimeTicks'] to tell "field absent" from "field
    # null", so a live OrderedDictionary would look like a record with no field
    # at all and be refused. A deserialized record is already a PSCustomObject,
    # so emitting PSCustomObject here makes the live and persisted shapes the
    # same shape. The serialized form is unchanged.
    return [pscustomobject]@{
        processId        = [int]$row.ProcessId
        parentProcessId  = [int]$row.ParentProcessId
        # Compared value: .NET, full resolution, same source as the live check.
        startTimeTicks   = $startTicks
        # Independent corroboration only. Retained so a record can be
        # cross-checked against another interface, never used for comparisons.
        creationTicks    = $createdTicks
        executablePath   = $path
        executableSha256 = $digest
    }
}

<#
.SYNOPSIS
    Returns $true only when a live process still matches a recorded identity.

.DESCRIPTION
    Fails closed: if any recorded field is missing, or the live process lacks a
    comparable value, the answer is $false. Treating "could not verify" as
    "verified" is the failure mode this function exists to prevent.
#>
function Test-ProcessIdentity {
    param(
        [Parameter(Mandatory = $true)]$Identity,
        [Parameter(Mandatory = $true)][int]$ProcessId,
        # The exact process object about to be signalled. Optional, but a caller
        # that is about to signal MUST pass it: a check against a pid is a check
        # against a number, while the signal is delivered to an object.
        $Process
    )

    # Every required field is checked for PRESENCE and TYPE before it is read or
    # converted.
    #
    # Reading them directly was a strict-mode hazard, not a nicety: a record
    # missing processId threw PropertyNotFoundException, and a record whose
    # startTimeTicks was a string threw on the cast to [long]. This function is
    # the gate that decides whether a process may be signalled, so a malformed
    # record has to produce a refusal, not an exception -- an exception unwinds
    # the caller and can skip the verdict entirely.
    #
    # Schema compatibility, and it is a refusal rather than a default.
    #
    # Records written before startTimeTicks existed carry only creationTicks
    # (CIM). That value CANNOT be compared against StartTime, so such a record
    # has no usable creation-time evidence at all. It must therefore not acquire
    # termination authority by falling back to a comparison that the previous
    # build got wrong. Absence is "cannot prove", and cannot prove means no
    # signal. Historical evidence is left untouched on disk: this reads it and
    # refuses it, it does not migrate or rewrite it.
    if ($null -eq $Identity) { return $false }

    # Required, and required to be the right kind of thing.
    #
    # An integer field must hold an EXACT integer. [long] silently truncates, so
    # accepting [double] or [decimal] let a value like 1234.5 become 1234 and
    # 8.2e18 wrap negative -- turning a malformed record into a comparison
    # result instead of a refusal. Each field therefore names the integral types
    # it may arrive as, and anything else is refused before any cast.
    $requiredFields = @(
        @{ Name = 'processId'
           Kind = 'integer'
           Min  = 0
           Max  = 4294967295 }                       # a process id on Windows
        @{ Name = 'startTimeTicks'
           Kind = 'integer'
           Min  = 0
           Max  = 3155378975999999999 }              # DateTime.MaxValue.Ticks
        @{ Name = 'executablePath'
           Kind = 'text' }
        @{ Name = 'executableSha256'
           Kind = 'text' }
    )
    $values = @{}
    foreach ($field in $requiredFields) {
        $property = $Identity.PSObject.Properties[$field.Name]
        if ($null -eq $property) { return $false }
        $value = $property.Value
        if ($null -eq $value) { return $false }

        if ($field.Kind -eq 'integer') {
            # Only exact integral types are acceptable.
            #
            #   * [string] is refused even when it parses: that is a serialized
            #     value, not a measurement, and accepting it makes the type check
            #     meaningless.
            #   * [bool] is an integer in .NET and must not be accepted here.
            #   * [double]/[decimal] are refused outright rather than checked for
            #     a zero fractional part: 9007199254740993 cannot be represented
            #     as a double at all, so "it has no fraction" is not the same as
            #     "it is the value that was recorded".
            if ($value -is [string] -or $value -is [bool]) { return $false }
            $isIntegral = ($value -is [int] -or $value -is [long] -or
                           $value -is [int16] -or $value -is [uint16] -or
                           $value -is [uint32] -or $value -is [byte] -or $value -is [sbyte])
            if (-not $isIntegral) { return $false }

            # Range, checked without casting: a [uint64] above [long]::MaxValue
            # would throw on the cast, and a throw is not a refusal.
            $asLong = 0L
            if ($value -is [uint64]) {
                if ([uint64]$value -gt [uint64][long]::MaxValue) { return $false }
                $asLong = [long]$value
            }
            else {
                $asLong = [long]$value
            }
            if ($asLong -lt [long]$field.Min -or $asLong -gt [long]$field.Max) { return $false }
            $values[$field.Name] = $asLong
        }
        else {
            if ($value -isnot [string]) { return $false }
            $values[$field.Name] = $value
        }
    }

    if ([string]::IsNullOrWhiteSpace([string]$values['executablePath'])) { return $false }
    if ([string]::IsNullOrWhiteSpace([string]$values['executableSha256'])) { return $false }
    if ($values['processId'] -ne [long]$ProcessId) { return $false }
    # Already a validated [long], so no cast can throw here.
    $recordedTicks = $values['startTimeTicks']

    $live = Get-ProcessIdentity -ProcessId $ProcessId
    if ($null -eq $live) { return $false }

    # Same interface on both sides: recorded .NET ticks against live .NET ticks.
    # An exact comparison is correct here because these are the same measurement
    # repeated, not two encodings of one instant. No tolerance is used: a
    # tolerance would let a recycled pid whose start time happened to be close
    # through, which is the failure this check exists to stop.
    if ($null -eq $live.startTimeTicks) { return $false }
    if ([long]$recordedTicks -ne [long]$live.startTimeTicks) { return $false }

    if ([string]$values['executablePath'] -ne [string]$live.executablePath) { return $false }
    if ([string]$values['executableSha256'] -ne [string]$live.executableSha256) { return $false }

    if ($null -ne $Process) {
        # The object we hold must still be the process the identity describes.
        # If it exited, StartTime throws; if the pid was reused, the start time
        # differs. Either way this is not ours to signal.
        if ([int]$Process.Id -ne $ProcessId) { return $false }
        try {
            $retrieved = $Process.StartTime.ToUniversalTime().Ticks
        }
        catch {
            return $false
        }
        if ($retrieved -ne [long]$recordedTicks) { return $false }
        if ($Process.HasExited) { return $false }
    }
    return $true
}

<#
.SYNOPSIS
    Captures identities for a process tree rooted at one owned process.

.DESCRIPTION
    Descendants created AFTER launch are not in any snapshot, so this is a
    point-in-time record, not a claim of completeness. Callers must re-enumerate
    before acting (see Get-ProcessTree) rather than trusting this list alone.
#>
function Get-OwnedProcessSet {
    param([Parameter(Mandatory = $true)][int]$RootId)

    $identities = New-Object System.Collections.Generic.List[object]
    $root = Get-ProcessIdentity -ProcessId $RootId
    if ($null -ne $root) { $identities.Add($root) }
    foreach ($childId in @(Get-ProcessTree -RootId $RootId)) {
        $identity = Get-ProcessIdentity -ProcessId $childId
        if ($null -ne $identity) { $identities.Add($identity) }
    }
    return $identities.ToArray()
}

<#
.SYNOPSIS
    Returns descendant process ids of a root process (own children only).
#>
function Get-ProcessTree {
    param([Parameter(Mandatory = $true)][int]$RootId, [switch]$RequireObservation)
    $action = if ($RequireObservation) { 'Stop' } else { 'SilentlyContinue' }
    $all = Get-CimInstance -ClassName Win32_Process -OperationTimeoutSec 5 -ErrorAction $action
    if ($RequireObservation -and $null -eq $all) { throw 'Windows process tree observation was unavailable.' }
    if ($null -eq $all) { return @() }
    $children = @{}
    foreach ($process in $all) {
        $parent = [int]$process.ParentProcessId
        if (-not $children.ContainsKey($parent)) { $children[$parent] = New-Object System.Collections.Generic.List[int] }
        $children[$parent].Add([int]$process.ProcessId)
    }
    $result = New-Object System.Collections.Generic.List[int]
    $queue = New-Object System.Collections.Generic.Queue[int]
    $queue.Enqueue($RootId)
    while ($queue.Count -gt 0) {
        $current = $queue.Dequeue()
        if ($children.ContainsKey($current)) {
            foreach ($child in $children[$current]) {
                if ($child -ne $RootId -and -not $result.Contains($child)) {
                    $result.Add($child)
                    $queue.Enqueue($child)
                }
            }
        }
    }
    return $result.ToArray()
}

<#
.SYNOPSIS
    Waits for a condition with a deadline; returns $true when satisfied.

.DESCRIPTION
    Deterministic waiting (no arbitrary sleeps used as assertions): callers
    assert on the boolean, not on how long they waited.
#>
<#
.SYNOPSIS
    Verifies a condition HOLDS for a whole interval, not that it held once.

.DESCRIPTION
    Wait-Until returns on the first sample where the condition is true. That
    answers "did this ever happen", which is not the question a sustained
    startup check asks. A backend that becomes ready and then dies, or a
    listener that binds and then closes, satisfies Wait-Until and fails this.

    Samples the condition every PollMilliseconds for DurationSeconds and
    requires EVERY sample to be true. Returns an object with the verdict and
    the evidence needed to explain a failure: how many samples were taken, how
    many failed, and the first failure's detail.
#>
<#
.SYNOPSIS
    Proves the campaign's channel listener is a live WebSocket endpoint.

.DESCRIPTION
    A bound TCP port is not a working channel: a process can hold a socket and
    never answer. This performs a real WebSocket upgrade handshake against the
    campaign's own port and requires an HTTP 101 response with the expected
    Sec-WebSocket-Accept value. That proves the listener is the channel server
    speaking the protocol, not an incidental socket.

    What this does NOT prove: authenticated readiness. Authentication needs a
    pairing key, which this script deliberately does not have. An authenticated
    round trip is performed by the application's own handshake (the desktop
    does not report ready without one) and is covered by the launch-spec
    tests; this script must not claim it.

    The connection is closed without authenticating, so nothing is paired and
    no session is created.
#>
function Test-ChannelEndpoint {
    param(
        [Parameter(Mandatory = $true)][int]$Port,
        [int]$TimeoutMilliseconds = 3000
    )

    $client = $null
    try {
        $client = New-Object System.Net.Sockets.TcpClient
        $connect = $client.BeginConnect('127.0.0.1', $Port, $null, $null)
        if (-not $connect.AsyncWaitHandle.WaitOne($TimeoutMilliseconds)) {
            return [pscustomobject]@{ Ok = $false; Detail = 'connect timed out' }
        }
        $client.EndConnect($connect)

        $stream = $client.GetStream()
        $stream.ReadTimeout = $TimeoutMilliseconds
        # A fixed, honest nonce: this is a probe, not a session.
        $nonce = 'dGhlIHNhbXBsZSBub25jZQ=='
        $request = "GET / HTTP/1.1`r`n" +
            "Host: 127.0.0.1:$Port`r`n" +
            "Upgrade: websocket`r`n" +
            "Connection: Upgrade`r`n" +
            "Sec-WebSocket-Key: $nonce`r`n" +
            "Sec-WebSocket-Version: 13`r`n`r`n"
        $bytes = [System.Text.Encoding]::ASCII.GetBytes($request)
        $stream.Write($bytes, 0, $bytes.Length)
        $stream.Flush()

        # Read until the blank line that ends the header block. A single
        # `Read` is not enough: TCP may deliver the status line and the headers
        # in separate segments, so a one-shot read can see "HTTP/1.1 101" and
        # then decide the accept header is missing. The bound is deliberate -
        # this is a probe, not a client - and a response larger than it is a
        # refusal, not a pass.
        $limit = 8192
        $chunks = New-Object System.Collections.Generic.List[byte]
        $buffer = New-Object byte[] 1024
        $complete = $false
        while ($chunks.Count -lt $limit) {
            $read = $stream.Read($buffer, 0, $buffer.Length)
            if ($read -le 0) { break }
            for ($i = 0; $i -lt $read; $i++) { $chunks.Add($buffer[$i]) }
            # Header terminator is CRLF CRLF; tolerate a bare LF terminator too
            # rather than hanging on a server that is merely lenient.
            $text = [System.Text.Encoding]::ASCII.GetString($chunks.ToArray())
            if ($text -match "`r`n`r`n" -or $text -match "(?<!`r)`n`n") {
                $complete = $true
                break
            }
        }
        if ($chunks.Count -eq 0) {
            return [pscustomobject]@{ Ok = $false; Detail = 'no response to upgrade request' }
        }
        if (-not $complete) {
            return [pscustomobject]@{ Ok = $false; Detail = 'response headers never terminated within the probe bound' }
        }
        $response = [System.Text.Encoding]::ASCII.GetString($chunks.ToArray())
        if ($response -notmatch '^HTTP/1\.1 101') {
            $status = ($response -split "`r`n")[0]
            return [pscustomobject]@{ Ok = $false; Detail = "upgrade refused: $status" }
        }
        $acceptMatch = [regex]::Match($response, '(?im)^sec-websocket-accept:\s*(\S+)')
        if (-not $acceptMatch.Success) {
            return [pscustomobject]@{ Ok = $false; Detail = '101 without Sec-WebSocket-Accept' }
        }
        # RFC 6455 4.2.2: the accept value is base64(SHA-1(key + GUID)). A 101
        # with any other value is not evidence that the WebSocket layer
        # answered - it is evidence that something returned 101. Checking the
        # value is what makes this transport evidence rather than a status-code
        # coincidence.
        $guid = '258EAFA5-E914-47DA-95CA-C5AB0DC85B11'
        $sha1 = [System.Security.Cryptography.SHA1]::Create()
        try {
            $expectedBytes = $sha1.ComputeHash(
                [System.Text.Encoding]::ASCII.GetBytes($nonce + $guid)
            )
        }
        finally {
            $sha1.Dispose()
        }
        $expected = [Convert]::ToBase64String($expectedBytes)
        $observed = $acceptMatch.Groups[1].Value.Trim()
        if ($observed -ne $expected) {
            return [pscustomobject]@{ Ok = $false; Detail = "Sec-WebSocket-Accept mismatch (expected $expected, got $observed)" }
        }
        return [pscustomobject]@{ Ok = $true; Detail = 'websocket upgrade accepted with a valid Sec-WebSocket-Accept' }
    }
    catch {
        return [pscustomobject]@{ Ok = $false; Detail = $_.Exception.Message }
    }
    finally {
        if ($null -ne $client) {
            try { $client.Close() } catch { }
            $client.Dispose()
        }
    }
}

function Test-Sustained {
    param(
        [Parameter(Mandatory = $true)][scriptblock]$Condition,
        [Parameter(Mandatory = $true)][int]$DurationSeconds,
        [int]$PollMilliseconds = 500,
        [string]$Label = 'condition'
    )
    $samples = 0
    $failures = 0
    $firstFailure = $null
    $started = Get-Date
    $deadline = $started.AddSeconds($DurationSeconds)
    while ((Get-Date) -lt $deadline) {
        $samples++
        $held = $false
        $detail = $null
        try {
            # The condition reports its reason by returning or assigning a
            # SHARED object, not by writing to a parameter. PowerShell passes
            # `$null` by value, so the previous `& $Condition $detail` form
            # could never carry a reason back: every failing sample reported the
            # generic "failed at sample N" even when the condition knew exactly
            # what was wrong. A hashtable is a reference, so writes are visible.
            $state = @{ Detail = $null }
            $result = & $Condition $state
            if ($result -is [bool]) { $held = $result }
            elseif ($result -is [hashtable] -and $result.ContainsKey('Held')) {
                $held = [bool]$result.Held
                if ($result.ContainsKey('Detail')) { $detail = $result.Detail }
            }
            else { $held = [bool]$result }
            if (-not $detail -and $state.ContainsKey('Detail')) { $detail = $state.Detail }
        }
        catch {
            $held = $false
            $detail = $_.Exception.Message
        }
        if (-not $held) {
            $failures++
            if ($null -eq $firstFailure) {
                # The sample's own reason when it gave one; only fall back to
                # the generic form when the condition genuinely said nothing.
                $firstFailure = if ($detail) { $detail } else { "$Label failed at sample $samples" }
            }
        }
        Start-Sleep -Milliseconds $PollMilliseconds
    }
    return [pscustomobject]@{
        Held           = ($failures -eq 0 -and $samples -gt 0)
        Label          = $Label
        Samples        = $samples
        Failures       = $failures
        FirstFailure   = $firstFailure
        ElapsedSeconds = [int]((Get-Date) - $started).TotalSeconds
    }
}

function Wait-Until {
    param(
        [Parameter(Mandatory = $true)][scriptblock]$Condition,
        [int]$TimeoutSeconds = 30,
        [int]$PollMilliseconds = 250
    )
    $watch = [Diagnostics.Stopwatch]::StartNew()
    while ($watch.ElapsedMilliseconds -lt $TimeoutSeconds * 1000) {
        if (& $Condition) { return ($watch.ElapsedMilliseconds -lt $TimeoutSeconds * 1000) }
        $remaining = $TimeoutSeconds * 1000 - $watch.ElapsedMilliseconds
        if ($remaining -gt 0) { Start-Sleep -Milliseconds ([Math]::Min($remaining, $PollMilliseconds)) }
    }
    return $false
}

<#
.SYNOPSIS
    Verifies the canonical VSIX and its content inventory by delegating to the
    reviewed canonicalizer, rather than reimplementing its serialisation.

.DESCRIPTION
    The approved identity is a pair of digests over bytes the canonicalizer
    produces. The preparation stage used to recompute the inventory digest
    itself, sorting with Sort-Object -Property and serialising with
    ConvertTo-Json. Sorting was the defect: measured on Windows at culture
    en-IN, the original-order digest was 6c291e1a..., which is the accepted
    value, while the PowerShell-sorted digest was 2d8ec5f0... Sort-Object
    compares with the current culture and is case-insensitive; the canonicalizer
    compares ordinal by byte. In this inventory that reverses the position of
    ws/LICENSE, ws/README.md and ws/package.json relative to the other ws/
    entries, because '.' (0x2E) and '/' (0x2F) sort below 'L' (0x4C) and
    'R' (0x52) ordinally but above them case-insensitively.

    So this helper does not sort and does not serialise. It runs the
    canonicalizer in --verify mode, which re-canonicalises the archive and
    refuses one that does not reproduce itself, then compares both digests
    against the expected identity passed in explicitly.

    It is called twice: once against the generated inventory, and once against
    the committed reference inventory. Both must agree with the expected
    identity; agreement between the two is not sufficient on its own.

    The canonicalizer's own inventory comparison is Map-based, and a Map
    silently absorbs a duplicated row. So duplicate, count, completeness and
    content checks are asserted here explicitly before delegating.

.PARAMETER ArchivePath
    The canonical archive to verify.

.PARAMETER InventoryPath
    An inventory file to verify against the archive and the expected identity.

.PARAMETER ExpectedCanonicalSha256
    The accepted canonical digest. Passed explicitly: the helper does not read
    it from a record, so a tampered record cannot vouch for itself.

.PARAMETER ExpectedInventorySha256
    The accepted inventory digest.

.PARAMETER ExpectedEntryCount
    The accepted entry count. A correct digest of the wrong list is still the
    wrong artifact, so this is checked independently.

.PARAMETER RepositoryRoot
    The repository root, used to locate the canonicalizer.

.PARAMETER RequiredPaths
    Entry paths that must be present. Completeness is not implied by a digest
    matching when the digest was computed over the same short list.

.PARAMETER ExpectedInventoryFileSha256
    When bound, require the exact generated inventory schema and check its
    file hash separately from the pinned archive-content inventory digest.

.OUTPUTS
    [pscustomobject] with Ok (a real [bool]), Failure (a non-empty string on
    failure, $null on success), CanonicalSha, InventorySha, EntryCount and
    Checks (an array of {Name, Ok, Detail} for every check performed).
#>
function Test-ArtifactIdentity {
    param(
        [Parameter(Mandatory = $true)][string]$ArchivePath,
        [Parameter(Mandatory = $true)][string]$InventoryPath,
        [Parameter(Mandatory = $true)][string]$ExpectedCanonicalSha256,
        [Parameter(Mandatory = $true)][string]$ExpectedInventorySha256,
        [Parameter(Mandatory = $true)][int]$ExpectedEntryCount,
        [Parameter(Mandatory = $true)][string]$RepositoryRoot,
        [string[]]$RequiredPaths = @(),
        [string]$ExpectedInventoryFileSha256
    )

    $checks = New-Object System.Collections.ArrayList

    # A scriptblock invoked with & runs in a child scope, so it cannot assign
    # this function's locals. Every exit therefore goes through $finish, which
    # takes an explicit [bool] success flag. It does not derive success from a
    # string: param([string]$Failure) coerces $null to '', and $null -eq ''
    # is $false, so a null-derivation reported failure on every success.
    $addCheck = {
        param([string]$Name, [bool]$Ok, [string]$Detail = '')
        [void]$checks.Add([pscustomobject]@{ Name = $Name; Ok = $Ok; Detail = $Detail })
        return $Ok
    }

    $result = [pscustomobject]@{
        Ok           = $false
        Failure      = $null
        CanonicalSha = $null
        InventorySha = $null
        EntryCount   = $null
        Checks       = @()
    }

    $finish = {
        param([bool]$Succeeded, [string]$Reason = '')
        # Reason is only meaningful on failure; on success it is forced to
        # $null so callers can test it without knowing how it was produced.
        if ($Succeeded) {
            $result.Ok = $true
            $result.Failure = $null
        }
        else {
            if ([string]::IsNullOrWhiteSpace($Reason)) {
                $Reason = 'verification failed without a stated reason'
            }
            $result.Ok = $false
            $result.Failure = [string]$Reason
        }
        $result.Checks = $checks.ToArray()
        return $result
    }

    # --- the expected identity must be usable ------------------------------
    $identityOk = ([regex]::IsMatch([string]$ExpectedCanonicalSha256, '^[0-9a-f]{64}$') -and
                   [regex]::IsMatch([string]$ExpectedInventorySha256, '^[0-9a-f]{64}$') -and
                   $ExpectedEntryCount -gt 0)
    $identityDetail = 'canonical={0} inventory={1} entries={2}' -f `
        $ExpectedCanonicalSha256, $ExpectedInventorySha256, $ExpectedEntryCount
    [void](& $addCheck 'the expected identity is usable' $identityOk $identityDetail)
    if (-not $identityOk) {
        return (& $finish $false 'the caller did not supply two 64-hex digests and a positive entry count')
    }

    # --- the inventory must exist and parse --------------------------------
    if (-not (Test-Path -LiteralPath $InventoryPath -PathType Leaf)) {
        [void](& $addCheck 'the inventory exists' $false $InventoryPath)
        return (& $finish $false "the inventory is missing: $InventoryPath")
    }
    [void](& $addCheck 'the inventory exists' $true $InventoryPath)

    try {
        if ($PSBoundParameters.ContainsKey('ExpectedInventoryFileSha256')) {
            $inventoryRecord = Read-Wp03GeneratedInventory -Path $InventoryPath -ExpectedSha256 $ExpectedInventoryFileSha256
        } else {
            $inventoryRecord = [System.IO.File]::ReadAllText(
                (Resolve-Path -LiteralPath $InventoryPath).Path) | ConvertFrom-Json
        }
    }
    catch {
        $jsonError = $_.Exception.Message
        [void](& $addCheck 'the inventory parses as JSON' $false $jsonError)
        return (& $finish $false "the inventory is not valid JSON: $jsonError")
    }
    [void](& $addCheck 'the inventory parses as JSON' $true)

    if ($null -eq $inventoryRecord.PSObject.Properties['entries']) {
        [void](& $addCheck 'the inventory has an entries array' $false 'no entries property')
        return (& $finish $false 'the inventory has no entries array')
    }
    $entries = @($inventoryRecord.entries)
    [void](& $addCheck 'the inventory has an entries array' $true "$($entries.Count) entries")

    # --- every entry has a path --------------------------------------------
    $pathless = @($entries | Where-Object { $null -eq $_.PSObject.Properties['path'] })
    if ($pathless.Count -eq 0) { $pathlessDetail = '' }
    else { $pathlessDetail = "$($pathless.Count) entries have no path" }
    [void](& $addCheck 'every inventory entry has a path' ($pathless.Count -eq 0) $pathlessDetail)
    if ($pathless.Count -gt 0) {
        return (& $finish $false "$($pathless.Count) inventory entries have no path")
    }

    # --- explicit duplicate detection --------------------------------------
    # The canonicalizer's Map-based comparison absorbs a repeated path, and
    # which row a Map keeps is an implementation detail. A repeated row means
    # two rows claim to describe one file, so it is refused here instead.
    $duplicates = @()
    $seenPaths = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::Ordinal)
    foreach ($entry in $entries) {
        if (-not $seenPaths.Add([string]$entry.path)) { $duplicates += [string]$entry.path }
    }
    if ($duplicates.Count -eq 0) { $duplicateDetail = '' }
    else { $duplicateDetail = 'repeated: ' + ($duplicates -join ', ') }
    [void](& $addCheck 'the inventory records no path twice' ($duplicates.Count -eq 0) $duplicateDetail)
    if ($duplicates.Count -gt 0) {
        return (& $finish $false ('the inventory records a path more than once: ' + ($duplicates -join ', ')))
    }

    # --- schema: every entry carries path, bytes and sha256 -----------------
    # Extra properties are tolerated: ConvertFrom-Json yields them and the
    # canonicalizer ignores them when it re-serialises. What is required is the
    # three fields, a non-empty path, a well-formed digest and a sane size.
    # This is a required-fields check, not an exact-shape check.
    $schemaDetail = ''
    foreach ($entry in $entries) {
        foreach ($field in @('path', 'bytes', 'sha256')) {
            if ($null -eq $entry.PSObject.Properties[$field]) {
                $schemaDetail = "an entry is missing '$field'"
                break
            }
        }
        if ($schemaDetail) { break }
        if ([string]$entry.path -eq '') {
            $schemaDetail = 'an entry has an empty path'
        }
        elseif (-not [regex]::IsMatch([string]$entry.sha256, '^[0-9a-f]{64}$')) {
            $schemaDetail = "entry $($entry.path) has a malformed sha256"
        }
        elseif ([int64]$entry.bytes -lt 0) {
            $schemaDetail = "entry $($entry.path) has a negative size"
        }
    }
    [void](& $addCheck 'every entry carries path, bytes and sha256' (-not $schemaDetail) $schemaDetail)
    if ($schemaDetail) {
        return (& $finish $false "the inventory schema is wrong: $schemaDetail")
    }

    # --- entry count, checked independently of the digest ------------------
    $countOk = ($entries.Count -eq $ExpectedEntryCount)
    $countDetail = "$($entries.Count) entries; $ExpectedEntryCount required"
    [void](& $addCheck 'the inventory has the expected entry count' $countOk $countDetail)
    if (-not $countOk) {
        return (& $finish $false $countDetail)
    }

    # --- required paths -----------------------------------------------------
    if ($RequiredPaths.Count -gt 0) {
        $missing = @($RequiredPaths | Where-Object { -not $seenPaths.Contains($_) })
        if ($missing.Count -eq 0) { $missingDetail = '' }
        else { $missingDetail = 'missing: ' + ($missing -join ', ') }
        [void](& $addCheck 'the inventory carries every required path' ($missing.Count -eq 0) $missingDetail)
        if ($missing.Count -gt 0) {
            return (& $finish $false ('the inventory is missing required paths: ' + ($missing -join ', ')))
        }
    }

    # --- the recorded digest must agree with the expected one ---------------
    # Not a substitute for verification: this only rejects a record that
    # disagrees with the accepted identity before a subprocess is spawned. It
    # does not prove the entries are the ones that produced the digest, which is
    # why the canonicalizer runs below.
    if ($null -eq $inventoryRecord.PSObject.Properties['inventorySha256']) {
        [void](& $addCheck 'the inventory carries a recorded digest' $false 'no inventorySha256 field')
        return (& $finish $false 'the inventory carries no inventorySha256 field')
    }
    $recordedDigest = [string]$inventoryRecord.inventorySha256
    $recordedOk = ($recordedDigest -eq $ExpectedInventorySha256)
    [void](& $addCheck 'the recorded digest is the expected digest' $recordedOk $recordedDigest)
    if (-not $recordedOk) {
        return (& $finish $false (
            'the inventory records ' + $recordedDigest +
            '; the expected digest is ' + $ExpectedInventorySha256))
    }

    # --- the archive must exist --------------------------------------------
    if (-not (Test-Path -LiteralPath $ArchivePath -PathType Leaf)) {
        [void](& $addCheck 'the canonical archive exists' $false $ArchivePath)
        return (& $finish $false "the canonical archive is missing: $ArchivePath")
    }
    [void](& $addCheck 'the canonical archive exists' $true $ArchivePath)

    # --- delegate to the reviewed canonicalizer ----------------------------
    # --verify re-canonicalises the archive and refuses one that does not
    # reproduce itself, so a correct digest of a non-canonical archive cannot
    # pass. --expect and --inventory compare against the identity given here.
    $canonicalizer = Join-Path $RepositoryRoot 'apps\vscode-extension\scripts\canonicalize-vsix.mjs'
    if (-not (Test-Path -LiteralPath $canonicalizer -PathType Leaf)) {
        [void](& $addCheck 'the reviewed canonicalizer is present' $false $canonicalizer)
        return (& $finish $false "the canonicalizer is missing: $canonicalizer")
    }
    [void](& $addCheck 'the reviewed canonicalizer is present' $true)

    if (-not (Test-CommandAvailable -Name 'node')) {
        [void](& $addCheck 'node is available for verification' $false 'node not found')
        return (& $finish $false 'node is not available, so the archive cannot be verified')
    }

    $arguments = @(
        $canonicalizer,
        '--verify', (Resolve-Path -LiteralPath $ArchivePath).Path,
        '--expect', $ExpectedCanonicalSha256,
        '--inventory', (Resolve-Path -LiteralPath $InventoryPath).Path
    )
    $nodeExit = 0
    $nodeText = ''
    try {
        $nodeText = Invoke-Checked -FilePath 'node' -Arguments $arguments
    }
    catch {
        $nodeText = $_.Exception.Message
        $nodeExit = 1
    }

    if ($nodeExit -ne 0) {
        $reason = ($nodeText -split "`n" |
            Where-Object { $_ -match 'VERIFY FAILED' } |
            Select-Object -First 1)
        if (-not $reason) { $reason = 'the canonicalizer rejected the archive without a stated reason' }
        $reason = ([string]$reason).Trim()
        [void](& $addCheck 'the canonicalizer accepts the archive and inventory' $false $reason)
        return (& $finish $false $reason)
    }
    [void](& $addCheck 'the canonicalizer accepts the archive and inventory' $true)

    # Record what was measured, not what was expected.
    foreach ($line in ($nodeText -split "`n")) {
        if ($line -match '^\s*canonical\s+([0-9a-f]{64})\s*$') { $result.CanonicalSha = $Matches[1] }
        elseif ($line -match '^\s*inventory\s+([0-9a-f]{64})\s*$') { $result.InventorySha = $Matches[1] }
        elseif ($line -match '^\s*entries\s+(\d+)\s*$') { $result.EntryCount = [int]$Matches[1] }
    }

    # A canonicalizer that accepts without reporting its digests is a contract
    # violation of its own, so the absence is a failure, not a pass.
    $reportedOk = ($result.CanonicalSha -eq $ExpectedCanonicalSha256 -and
                   $result.InventorySha -eq $ExpectedInventorySha256 -and
                   $result.EntryCount -eq $ExpectedEntryCount)
    $reportedDetail = 'canonical={0} inventory={1} entries={2}' -f `
        $result.CanonicalSha, $result.InventorySha, $result.EntryCount
    [void](& $addCheck 'the measured digests equal the expected identity' $reportedOk $reportedDetail)
    if (-not $reportedOk) {
        return (& $finish $false (
            'the canonicalizer measured ' + $reportedDetail + '; the expected identity is ' +
            $identityDetail))
    }

    return (& $finish $true)
}

<#
.SYNOPSIS
    Computes the inventory digest by calling the reviewed canonicalizer's own
    exported primitive, instead of reimplementing its serialisation.

.DESCRIPTION
    The digest is sha256 over JSON.stringify(entries). Reproducing that in
    PowerShell means reproducing JSON.stringify exactly, and ConvertTo-Json is
    not JSON.stringify. That difference is what made the preparation stage
    compute 2d8ec5f0... where the accepted value is 6c291e1a...

    So this does not serialise anything itself. It imports the canonicalizer's
    exported inventorySha256 and returns what that returns. There is exactly one
    implementation of the contract, and it is the reviewed one.

    The entry list is piped to node on stdin. ConvertTo-Json -Compress is
    adequate for the *input* direction because node parses it and re-serialises
    with its own canonical writer, so the input form cannot influence the
    digest. Only the output side has to be exact, and it is the canonicalizer's.

    node is invoked with -e and a positional marker. The marker is required:
    with -e, process.argv[1] is undefined, and the canonicalizer's CLI guard
    calls basename(process.argv[1]) when deciding whether to run main(), so an
    unmarked invocation throws before the import completes.

.OUTPUTS
    The lowercase hex digest, or throws with the canonicalizer's error.
#>
function Get-InventoryDigest {
    param(
        # Entry records with path/bytes/sha256. Only path/bytes/sha256 are read.
        [Parameter(Mandatory = $true)][object[]]$Entries,
        [Parameter(Mandatory = $true)][string]$RepositoryRoot
    )

    $canonicalizer = Join-Path $RepositoryRoot 'apps\vscode-extension\scripts\canonicalize-vsix.mjs'
    if (-not (Test-Path -LiteralPath $canonicalizer -PathType Leaf)) {
        throw "the canonicalizer is missing: $canonicalizer"
    }

    # Normalise to exactly the three fields the contract defines, so a record
    # carrying extra properties cannot change what is hashed.
    $normalised = @($Entries | ForEach-Object {
        [pscustomobject]@{
            path   = [string]$_.path
            bytes  = [int64]$_.bytes
            sha256 = [string]$_.sha256
        }
    })
    $payload = ConvertTo-Json -InputObject $normalised -Depth 4 -Compress
    if ($null -eq $payload) { throw 'the entry list could not be serialised for the digest call' }

    # No temporary file: nothing is written to disk, so nothing has to be
    # cleaned up. Campaign stages do not delete, and a temp file would need a
    # Remove-Item.
    $program = @(
        "import { pathToFileURL } from 'node:url';",
        "import { readFileSync } from 'node:fs';",
        "const m = await import(pathToFileURL(process.argv[2]).href);",
        "process.stdout.write(m.inventorySha256(JSON.parse(readFileSync(0, 'utf8'))));"
    ) -join ' '

    $text = Invoke-Checked -FilePath 'node' -Arguments @(
        '--input-type=module', '-e', $program,
        'wp03-digest-probe', (Resolve-Path -LiteralPath $canonicalizer).Path
    ) -StandardInput $payload
    $digest = ([string]$text).Trim()

    if ($digest -notmatch '^[0-9a-f]{64}$') {
        throw "the canonicalizer returned something that is not a digest: $digest"
    }
    return $digest
}

function Test-Wp03RelativePath {
    param($Path)
    if ($Path -isnot [string] -or $Path.Length -eq 0 -or $Path -match '[\x00-\x1f<>:"/|?*]') {
        return $false
    }
    foreach ($part in $Path.Split('\')) {
        if (-not $part -or $part -match '[ .]$' -or
            $part.ToUpperInvariant() -cmatch '\A(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9\u00b9\u00b2\u00b3]) *(?:\.|\z)') {
            return $false
        }
    }
    return $true
}

function Assert-Wp03CanonicalPath {
    param($Path)
    if ($Path -isnot [string] -or $Path -notmatch '\A[A-Za-z]:\\' -or
        ($Path.Length -gt 3 -and -not (Test-Wp03RelativePath $Path.Substring(3))) -or
        -not [string]::Equals([System.IO.Path]::GetFullPath($Path), $Path, [StringComparison]::OrdinalIgnoreCase)) {
        throw "Expected a canonical, drive-qualified Windows path: $Path"
    }
}

function Test-Wp03PathWithin {
    # Both paths have already passed the lexical canonical check. Includes equality.
    param([string]$Parent, [string]$Child)
    return [string]::Equals($Parent, $Child, [StringComparison]::OrdinalIgnoreCase) -or
        $Child.StartsWith($Parent.TrimEnd('\') + '\', [StringComparison]::OrdinalIgnoreCase)
}

function Get-Wp03PathKind {
    param([string]$Path)
    Assert-Wp03CanonicalPath $Path
    $parent = $Path.Substring(0, 3)
    $drive = [System.IO.DriveInfo]::new($parent)
    if ($drive.DriveType -notin @('Fixed', 'Removable') -or -not $drive.IsReady) {
        throw "Expected a ready local drive: $parent"
    }
    # A SUBST drive can look fixed and have no reparse point along its path.
    # Query the current mappings once per script, before using a drive for containment.
    if ($null -eq $script:Wp03SubstitutedDrives) {
        $subst = Join-Path ([Environment]::SystemDirectory) 'subst.exe'
        $mappings = Invoke-Checked -FilePath $subst
        $script:Wp03SubstitutedDrives = @(
            foreach ($line in ($mappings -split '\r?\n')) {
                if (-not $line) { continue }
                if ($line -notmatch '\A([A-Za-z]:)\\:\s*=>\s*') { throw 'Cannot verify substituted drive mappings.' }
                $Matches[1]
            }
        )
    }
    if ($parent.Substring(0, 2) -in $script:Wp03SubstitutedDrives) {
        throw "Substituted drive refused: $parent"
    }
    $kind = 'directory'
    if ($Path.Length -eq 3) { return $kind }

    # Walk from the volume down. Enumeration sees a dangling link as an item,
    # exposes the long name of a short-name alias, and propagates access errors.
    foreach ($part in $Path.Substring(3).Split('\')) {
        if ($kind -ne 'directory') { throw "Expected a parent directory: $parent" }
        $entries = @([System.IO.Directory]::EnumerateFileSystemEntries($parent, $part))
        if ($entries.Count -eq 0) { return 'absent' }
        $actual = $entries[0]
        if ($entries.Count -ne 1 -or -not [string]::Equals([System.IO.Path]::GetFileName($actual), $part,
                [StringComparison]::OrdinalIgnoreCase)) {
            throw "Noncanonical or ambiguous Windows path component: $parent\$part"
        }
        $attributes = [System.IO.File]::GetAttributes($actual)
        if ($attributes -band [System.IO.FileAttributes]::ReparsePoint) {
            throw "Reparse point refused: $actual"
        }
        $kind = if ($attributes -band [System.IO.FileAttributes]::Directory) { 'directory' } else { 'file' }
        $parent = $actual
    }
    return $kind
}

function Assert-Wp03OutsideUserProfile {
    param([string]$Path)
    Assert-Wp03CanonicalPath $Path
    $profile = $env:USERPROFILE
    if (-not [string]::Equals($profile, [Environment]::GetFolderPath('UserProfile'), [StringComparison]::OrdinalIgnoreCase)) {
        throw 'USERPROFILE does not match the Windows user profile.'
    }
    if ((Get-Wp03PathKind $profile) -ne 'directory' -or
        (Test-Wp03PathWithin -Parent $profile -Child $Path) -or
        (Test-Wp03PathWithin -Parent $Path -Child $profile)) {
        throw "The campaign path must be outside the user profile: $Path"
    }
}

function Get-VSCodeCampaignPaths {
    param([psobject]$Layout)
    $user = Join-Path $Layout.VSCodeData 'User'
    return [pscustomobject]@{
        User = $user
        Settings = Join-Path $user 'settings.json'
        StagedVsix = Join-Path $Layout.VSCodeExt $script:CanonicalVSixName
        Workspace = Join-Path $Layout.Project $script:CampaignWorkspaceName
        Preparation = Join-Path $Layout.Root 'preparation.json'
        Artifacts = Join-Path $Layout.Evidence 'artifacts.json'
        Session = Join-Path $Layout.Evidence 'session.json'
        LaunchContract = Join-Path $Layout.Evidence 'launch-contract.json'
        Retired = Join-Path $Layout.Root 'campaign-retired.json'
    }
}

function Get-Native04EvidencePaths {
    param($Layout)

    $paths = [ordered]@{}
    foreach ($name in @('desktop-attempt', 'desktop-process', 'desktop-failure', 'desktop-outputs', 'desktop-startup', 'desktop-verified', 'backend-exit',
            'vscode-install-attempt', 'vscode-install-process', 'vscode-install-result', 'vscode-list-attempt', 'vscode-list-process', 'vscode-list-result',
            'vscode-install', 'vscode-gui-attempt', 'vscode-gui-process', 'vscode-gui-failure', 'vscode-gui', 'vscode-pairing-authorized',
            'metadata-ack', 'vscode-metadata', 'native04-stop-attempt', 'native04-stop')) {
        $paths[$name] = Join-Path $Layout.Evidence "$name.json"
    }
    return $paths
}

function Test-CampaignPathBudget {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][string]$CampaignRoot,
        [int]$MaxRootLength = 120,
        [int]$MaxGeneratedPathLength = 220,
        [int]$MaxEntries = 4096,
        [int]$MaxDepth = 24,
        [int]$MaxSeconds = 15
    )
    if ($MaxEntries -le 0 -or $MaxDepth -lt 0 -or $MaxSeconds -le 0) { throw 'Invalid campaign traversal budget parameter.' }
    $stopwatch = [System.Diagnostics.Stopwatch]::StartNew()
    if ($CampaignRoot.Length -gt $MaxRootLength) {
        throw "Campaign root exceeds path budget ($($CampaignRoot.Length) > $MaxRootLength): $CampaignRoot"
    }
    if ((Get-Wp03PathKind $CampaignRoot) -ne 'directory') { throw "The campaign root does not exist: $CampaignRoot" }
    foreach ($name in @('project', 'storage')) {
        $directory = Join-Path $CampaignRoot $name
        if ((Get-Wp03PathKind $directory) -ne 'directory') { throw "Campaign layout is incomplete: $directory" }
    }
    $budgetLayout = Get-CampaignLayout -CampaignRoot $CampaignRoot
    $paths = Get-VSCodeCampaignPaths -Layout $budgetLayout
    $cliEnvironment = Join-Path $budgetLayout.VSCodeData 'native04-environment'
    $generated = @($budgetLayout.PSObject.Properties.Value) + @($paths.PSObject.Properties.Value) +
        @((Get-Native04EvidencePaths $budgetLayout).Values) + @(
            (Join-Path $paths.Workspace 'metadata.txt'), (Join-Path $paths.Workspace 'notes.md'),
            (Join-Path $budgetLayout.Evidence 'artifact-identity.json'), $cliEnvironment
        ) + @('APPDATA', 'LOCALAPPDATA', 'USERPROFILE', 'HOME', 'TEMP', 'TMP' | ForEach-Object { Join-Path $cliEnvironment $_ })
    # Count planned descendants even if absent, so staging within budget cannot
    # exceed the entry limit simply by writing its own files and directories.
    $unseenGenerated = [System.Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
    foreach ($path in $generated) {
        Assert-Wp03CanonicalPath $path
        if (-not (Test-Wp03PathWithin -Parent $CampaignRoot -Child $path)) { throw "Path escapes campaign root: $path" }
        if ($path.Length -gt $MaxGeneratedPathLength) {
            throw "Generated campaign path exceeds budget ($($path.Length) > $MaxGeneratedPathLength): $path"
        }
        [void]$unseenGenerated.Add($path)
    }
    [void]$unseenGenerated.Remove($CampaignRoot)
    $entryCount = $unseenGenerated.Count
    if ($entryCount -gt $MaxEntries) { throw "Campaign traversal entry-count budget exceeded ($MaxEntries)." }

    # Check existing descendants too, including hidden entries and empty dirs.
    # Check the item's own attributes before queueing a directory for descent.
    $pending = [System.Collections.Generic.Stack[object]]::new()
    $pending.Push(@{ Path = $CampaignRoot; Depth = 0 })
    while ($pending.Count -gt 0) {
        if ($stopwatch.Elapsed.TotalSeconds -ge $MaxSeconds) { throw "Campaign traversal duration budget exceeded ($MaxSeconds s)." }
        $entry = $pending.Pop()
        $directory = [System.IO.DirectoryInfo]::new($entry.Path)
        $children = $directory.EnumerateFileSystemInfos().GetEnumerator()
        try {
            while ($children.MoveNext()) {
                if ($stopwatch.Elapsed.TotalSeconds -ge $MaxSeconds) { throw "Campaign traversal duration budget exceeded ($MaxSeconds s)." }
                $item = $children.Current
                if (-not $unseenGenerated.Remove($item.FullName)) { $entryCount += 1 }
                if ($entryCount -gt $MaxEntries) { throw "Campaign traversal entry-count budget exceeded ($MaxEntries)." }
                if ($item.FullName.Length -gt $MaxGeneratedPathLength) {
                    throw "Existing campaign descendant exceeds path budget: $($item.FullName)"
                }
                Assert-Wp03CanonicalPath $item.FullName
                if (-not (Test-Wp03PathWithin -Parent $CampaignRoot -Child $item.FullName)) {
                    throw "Existing path escapes campaign root: $($item.FullName)"
                }
                if ($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) {
                    throw "Reparse point refused in campaign: $($item.FullName)"
                }
                if ($item -is [System.IO.DirectoryInfo]) {
                    $depth = $entry.Depth + 1
                    if ($depth -gt $MaxDepth) { throw "Campaign traversal depth budget exceeded ($MaxDepth): $($item.FullName)" }
                    $pending.Push(@{ Path = $item.FullName; Depth = $depth })
                }
            }
        } finally {
            $children.Dispose()
        }
    }
    if ($stopwatch.Elapsed.TotalSeconds -ge $MaxSeconds) { throw "Campaign traversal duration budget exceeded ($MaxSeconds s)." }
    return $true
}

function Assert-Wp03ObjectFields {
    param($Object, [string]$Label, [string[]]$Fields)
    if ($Object -is [System.Collections.IDictionary]) {
        $keys = @($Object.Keys)
    } elseif ($Object -is [System.Management.Automation.PSCustomObject]) {
        $keys = @($Object.PSObject.Properties | ForEach-Object { $_.Name })
    } else {
        throw "$Label must be an object."
    }
    foreach ($field in $Fields) {
        if ([Array]::IndexOf($keys, $field) -lt 0) { throw "$Label is missing required field: $field" }
    }
    if ($keys.Count -ne $Fields.Count) { throw "$Label contains unexpected fields." }
}

function Test-Wp03HexDigest {
    param($Value, [int]$Length = 64)
    return $Value -is [string] -and $Value -match "\A[0-9a-f]{$Length}\z"
}

function Test-Wp03ByteCount {
    param($Value)
    return ($Value -is [int] -or $Value -is [long]) -and $Value -ge 0
}

function Get-OrdinaryVSCodeStateTargets {
    [CmdletBinding()]
    param([hashtable[]]$Targets)

    if (-not $PSBoundParameters.ContainsKey('Targets')) {
        if (-not [string]::Equals($env:APPDATA, [Environment]::GetFolderPath('ApplicationData'), [StringComparison]::OrdinalIgnoreCase)) {
            throw 'APPDATA does not match the Windows roaming application data path.'
        }
        $Targets = @(
            @{ Name = 'appdata_code'; Path = (Join-Path $env:APPDATA 'Code') },
            @{ Name = 'user_vscode'; Path = (Join-Path $env:USERPROFILE '.vscode') },
            @{ Name = 'user_vscode_shared'; Path = (Join-Path $env:USERPROFILE '.vscode-shared') }
        )
    }
    $names = @('appdata_code', 'user_vscode', 'user_vscode_shared')
    $byName = @{}
    if ($null -eq $Targets -or $Targets.Count -ne $names.Count) {
        throw 'Exactly three ordinary VS Code state targets are required.'
    }
    foreach ($target in $Targets) {
        Assert-Wp03ObjectFields $target 'Ordinary VS Code state target' @('Name', 'Path')
        if ($target.Name -isnot [string] -or [Array]::IndexOf($names, $target.Name) -lt 0 -or $byName.ContainsKey($target.Name)) {
            throw 'Invalid or duplicate ordinary VS Code state target name.'
        }
        Assert-Wp03CanonicalPath $target.Path
        if ($target.Path.Length -eq 3) { throw 'An ordinary VS Code state target cannot be a drive root.' }
        foreach ($other in $byName.Values) {
            if ((Test-Wp03PathWithin -Parent $other.Path -Child $target.Path) -or
                (Test-Wp03PathWithin -Parent $target.Path -Child $other.Path)) {
                throw 'Ordinary VS Code state targets must not overlap.'
            }
        }
        $byName[$target.Name] = $target
    }
    foreach ($name in $names) { $byName[$name] }
}

function Assert-Wp03SeparateOrdinaryState {
    param([string]$CampaignRoot, [hashtable[]]$Targets)
    foreach ($target in $Targets) {
        if ((Test-Wp03PathWithin -Parent $target.Path -Child $CampaignRoot) -or
            (Test-Wp03PathWithin -Parent $CampaignRoot -Child $target.Path)) {
            throw "Ordinary VS Code state target overlaps the campaign: $($target.Name)"
        }
    }
}

function Get-OrdinaryVSCodeStateFingerprint {
    [CmdletBinding()]
    param(
        [hashtable[]]$Targets,
        [int]$MaxFiles = 2000,
        [int]$MaxDirectories = 500,
        [int]$MaxDepth = 8,
        [int64]$MaxBytes = 536870912,
        [int]$MaxSeconds = 15
    )
    if ($MaxFiles -le 0 -or $MaxDirectories -le 0 -or $MaxDepth -lt 0 -or $MaxBytes -le 0 -or $MaxSeconds -le 0) {
        throw 'Invalid ordinary-state traversal budget parameter.'
    }
    $targetArgs = @{}
    if ($PSBoundParameters.ContainsKey('Targets')) { $targetArgs.Targets = $Targets }
    $Targets = @(Get-OrdinaryVSCodeStateTargets @targetArgs)
    $stopwatch = [System.Diagnostics.Stopwatch]::StartNew()
    $result = [ordered]@{}
    $fileCount = 0
    $dirCount = 0
    [long]$totalBytes = 0
    foreach ($target in $Targets) {
        try {
            $kind = Get-Wp03PathKind $target.Path
            if ($stopwatch.Elapsed.TotalSeconds -gt $MaxSeconds) { throw "duration budget exceeded ($MaxSeconds s)" }
            if ($kind -eq 'absent') {
                $result[$target.Name] = [ordered]@{ path = $target.Path; status = 'absent'; members = @() }
                continue
            }
            if ($kind -ne 'directory') { throw "target is not a directory: $($target.Path)" }
            $prefixLength = $target.Path.Length + 1
            $stack = [System.Collections.Generic.Stack[object]]::new()
            $stack.Push(@{ Path = $target.Path; Depth = 0 })
            $members = [System.Collections.Generic.List[object]]::new()
            if (++$dirCount -gt $MaxDirectories) { throw "directory-count budget exceeded ($MaxDirectories)" }
            while ($stack.Count -gt 0) {
                $entry = $stack.Pop()
                if ((Get-Wp03PathKind $entry.Path) -ne 'directory') { throw "directory disappeared: $($entry.Path)" }
                $directory = [System.IO.DirectoryInfo]::new($entry.Path)
                $children = $directory.EnumerateFileSystemInfos().GetEnumerator()
                try {
                    while ($children.MoveNext()) {
                        if ($stopwatch.Elapsed.TotalSeconds -gt $MaxSeconds) { throw "duration budget exceeded ($MaxSeconds s)" }
                        $item = $children.Current
                        if ($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) {
                            throw "reparse point refused: $($item.FullName)"
                        }
                        $relative = $item.FullName.Substring($prefixLength)
                        if (-not (Test-Wp03RelativePath $relative)) { throw "noncanonical member path: $relative" }
                        if ($item -is [System.IO.DirectoryInfo]) {
                            if (++$dirCount -gt $MaxDirectories) { throw "directory-count budget exceeded ($MaxDirectories)" }
                            $depth = $entry.Depth + 1
                            if ($depth -gt $MaxDepth) { throw "depth budget exceeded ($MaxDepth)" }
                            $stack.Push(@{ Path = $item.FullName; Depth = $depth })
                            $members.Add([ordered]@{ relativePath = $relative; kind = 'directory'; length = $null; sha256 = $null })
                            continue
                        }
                        if (++$fileCount -gt $MaxFiles) { throw "file-count budget exceeded ($MaxFiles)" }
                        $stream = [System.IO.File]::Open($item.FullName, 'Open', 'Read', 'Read')
                        try {
                            $length = $stream.Length
                            if ($length -gt ($MaxBytes - $totalBytes)) { throw "byte-count budget exceeded ($MaxBytes)" }
                            $totalBytes += $length
                            $hash = (Get-FileHash -InputStream $stream -Algorithm SHA256).Hash
                        } finally {
                            $stream.Dispose()
                        }
                        $members.Add([ordered]@{ relativePath = $relative; kind = 'file'; length = $length; sha256 = $hash })
                    }
                } finally {
                    $children.Dispose()
                }
                if ($stopwatch.Elapsed.TotalSeconds -gt $MaxSeconds) { throw "duration budget exceeded ($MaxSeconds s)" }
            }
            $result[$target.Name] = [ordered]@{
                path = $target.Path
                status = 'present'
                members = @($members | Sort-Object { $_.relativePath })
            }
        } catch {
            throw "Ordinary VS Code state is unverifiable for $($target.Name): $($_.Exception.Message)"
        }
    }
    return $result
}

function ConvertTo-ValidatedOrdinaryState {
    param($Fingerprint, [string]$Label)
    $names = @('appdata_code', 'user_vscode', 'user_vscode_shared')
    Assert-Wp03ObjectFields $Fingerprint $Label $names
    $validated = [ordered]@{}
    foreach ($name in $names) {
        $location = $Fingerprint.$name
        $context = "$Label.$name"
        Assert-Wp03ObjectFields $location $context @('path', 'status', 'members')
        Assert-Wp03CanonicalPath $location.path
        if ($location.status -isnot [string] -or [Array]::IndexOf(@('absent', 'present'), $location.status) -lt 0 -or
            $location.members -isnot [array] -or ($location.status -eq 'absent' -and $location.members.Length -ne 0)) {
            throw "Invalid status or member array in $context."
        }
        $members = [hashtable]::new([StringComparer]::OrdinalIgnoreCase)
        foreach ($member in $location.members) {
            Assert-Wp03ObjectFields $member "$context member" @('relativePath', 'kind', 'length', 'sha256')
            if (-not (Test-Wp03RelativePath $member.relativePath) -or $members.ContainsKey($member.relativePath)) {
                throw "Invalid or duplicate relative path in $context."
            }
            if ($member.kind -isnot [string] -or [Array]::IndexOf(@('file', 'directory'), $member.kind) -lt 0 -or
                ($member.kind -eq 'directory' -and ($null -ne $member.length -or $null -ne $member.sha256)) -or
                ($member.kind -eq 'file' -and (-not (Test-Wp03ByteCount $member.length) -or -not (Test-Wp03HexDigest $member.sha256)))) {
                throw "Invalid member type, length or SHA-256 in $context for $($member.relativePath)."
            }
            $members[$member.relativePath] = $member
        }
        foreach ($relative in $members.psbase.Keys) {
            $separator = $relative.LastIndexOf('\')
            if ($separator -lt 0) { continue }
            $parent = $relative.Substring(0, $separator)
            if (-not $members.ContainsKey($parent) -or $members[$parent].kind -ne 'directory' -or
                -not [string]::Equals($members[$parent].relativePath, $parent, [StringComparison]::Ordinal)) {
                throw "Missing inventory directory in $context for $relative."
            }
        }
        $validated[$name] = @{ path = $location.path; status = $location.status; members = $members }
    }
    return $validated
}

function Compare-OrdinaryVSCodeStateFingerprint {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)]$Baseline,
        [Parameter(Mandatory)]$Current
    )
    $old = ConvertTo-ValidatedOrdinaryState $Baseline 'Ordinary VS Code state baseline'
    $now = ConvertTo-ValidatedOrdinaryState $Current 'Current ordinary VS Code state'
    $outcomes = [ordered]@{}
    foreach ($name in $old.Keys) {
        $before = $old[$name]
        $after = $now[$name]
        $same = [string]::Equals($before.path, $after.path, [StringComparison]::OrdinalIgnoreCase) -and
            $before.status -eq $after.status -and $before.members.psbase.Count -eq $after.members.psbase.Count
        if ($same) {
            foreach ($relative in $before.members.psbase.Keys) {
                $left = $before.members[$relative]
                $right = $after.members[$relative]
                if ($null -eq $right -or -not [string]::Equals($left.relativePath, $right.relativePath, [StringComparison]::Ordinal) -or
                    $left.kind -ne $right.kind -or $left.length -ne $right.length -or $left.sha256 -ne $right.sha256) {
                    $same = $false
                    break
                }
            }
        }
        $outcomes[$name] = if (-not $same) { 'modified' } elseif ($before.status -eq 'absent') { 'absent' } else { 'unchanged' }
    }
    return $outcomes
}

function Read-Wp03HashedText {
    param([string]$Path, [string]$Label, [long]$MaxBytes, [string]$ExpectedSha256)

    if ((Get-Wp03PathKind $Path) -ne 'file') { throw "$Label not found at its canonical path: $Path" }
    $stream = [System.IO.File]::Open($Path, 'Open', 'Read', 'Read')
    try {
        if ($stream.Length -eq 0 -or $stream.Length -gt $MaxBytes) { throw "$Label has an invalid file size." }
        $hash = (Get-FileHash -InputStream $stream -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($PSBoundParameters.ContainsKey('ExpectedSha256') -and $hash -ne $ExpectedSha256) {
            throw "$Label SHA-256 mismatch: expected $ExpectedSha256, got $hash"
        }
        $stream.Position = 0
        $reader = [System.IO.StreamReader]::new($stream, [System.Text.UTF8Encoding]::new($false, $true), $false)
        try {
            $text = $reader.ReadToEnd()
            if ($text.Length -gt 0 -and $text[0] -eq [char]0xfeff) { $text = $text.Substring(1) }
            return [pscustomobject]@{ Text = $text; Sha256 = $hash }
        }
        finally { $reader.Dispose() }
    } finally {
        $stream.Dispose()
    }
}

function Read-Wp03JsonEvidence {
    param([string]$Path, [string]$Label, [string]$ExpectedSha256)

    $evidence = Read-Wp03HashedText -Path $Path -Label $Label -MaxBytes 8MB -ExpectedSha256 $ExpectedSha256
    $json = $evidence.Text
    if ($json -notmatch '\A[ \t\r\n]*\{') { throw "$Label must be a JSON object." }

    # WinPS ConvertFrom-Json discards exact duplicate keys. Inspect the .NET
    # JSON reader's XML projection first, which retains each property occurrence.
    Add-Type -AssemblyName System.Runtime.Serialization
    $quotas = [System.Xml.XmlDictionaryReaderQuotas]::new()
    $quotas.MaxStringContentLength = 8MB
    $quotas.MaxNameTableCharCount = 8MB
    $reader = [System.Runtime.Serialization.Json.JsonReaderWriterFactory]::CreateJsonReader(
        [System.Text.Encoding]::UTF8.GetBytes($json), $quotas)
    $document = [xml]::new()
    try { $document.Load($reader) }
    finally { $reader.Close() }
    foreach ($jsonObject in $document.SelectNodes('//*[@type="object"]')) {
        $keys = [System.Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
        foreach ($property in $jsonObject.psbase.ChildNodes) {
            $name = $property.psbase.LocalName
            if ($property.psbase.NamespaceURI -eq 'item') { $name = $property.psbase.GetAttribute('item') }
            if (-not $keys.Add($name)) { throw "$Label contains a duplicate JSON property: $name" }
        }
    }
    return (ConvertFrom-Json -InputObject $json -ErrorAction Stop)
}

function Read-Wp03PreparedArtifactRecord {
    param([string]$Path, [string]$ExpectedSha256)

    $record = Read-Wp03JsonEvidence -Path $Path -Label 'Prepared artifact record' -ExpectedSha256 $ExpectedSha256
    Assert-Wp03ObjectFields $record 'Prepared artifact record' @('schema', 'campaign', 'candidateCommit', 'branch', 'recordedAt',
        'toolchain', 'artifacts', 'lockfiles')
    if ($record.schema -isnot [string] -or -not $record.schema.Equals('wp03-artifacts/1') -or
        $record.campaign -isnot [string] -or -not $record.campaign.Equals($script:CampaignSchema) -or
        -not (Test-Wp03HexDigest $record.candidateCommit -Length 40) -or
        $record.branch -isnot [string] -or [string]::IsNullOrWhiteSpace($record.branch) -or
        $record.recordedAt -isnot [string]) {
        throw 'Invalid wp03-artifacts/1 metadata-only campaign evidence.'
    }
    $timestamp = [DateTime]::MinValue
    if (-not [DateTime]::TryParseExact($record.recordedAt, "yyyy-MM-dd'T'HH:mm:ss'Z'", [Globalization.CultureInfo]::InvariantCulture,
            [Globalization.DateTimeStyles]::None, [ref]$timestamp)) { throw 'Invalid prepared artifact timestamp.' }
    $toolchain = @{ node = $script:ExpectedNodeVersion; npm = $script:ExpectedNpmVersion; python = $script:ExpectedPythonVersion }
    Assert-Wp03ObjectFields $record.toolchain 'Prepared artifact toolchain' @($toolchain.Keys)
    foreach ($tool in $toolchain.Keys) {
        if ($record.toolchain.$tool -isnot [string] -or -not $record.toolchain.$tool.Equals($toolchain[$tool])) {
            throw "Invalid prepared artifact toolchain version for $tool."
        }
    }
    Assert-Wp03ObjectFields $record.artifacts 'Prepared artifact map' @($script:Wp03ArtifactPaths.Keys)
    Assert-Wp03ObjectFields $record.lockfiles 'Prepared lockfile identities' $script:Wp03LockfilePaths
    foreach ($name in $script:Wp03ArtifactPaths.Keys) {
        if (-not (Test-Wp03HexDigest $record.artifacts.$name)) { throw "Invalid SHA-256 for prepared artifact: $name" }
    }
    foreach ($name in $script:Wp03LockfilePaths) {
        if (-not (Test-Wp03HexDigest $record.lockfiles.$name)) { throw "Invalid SHA-256 for prepared lockfile: $name" }
    }
    return $record
}

function Read-Wp03GeneratedInventory {
    param([string]$Path, [string]$ExpectedSha256)

    $inventory = Read-Wp03JsonEvidence -Path $Path -Label 'VSIX inventory file' -ExpectedSha256 $ExpectedSha256
    Assert-Wp03ObjectFields $inventory 'Generated VSIX inventory' @('entries', 'inventorySha256')
    if ($inventory.entries -isnot [array] -or -not (Test-Wp03HexDigest $inventory.inventorySha256)) {
        throw 'Generated VSIX inventory must contain an entries array and an inventory-content SHA-256.'
    }
    foreach ($entry in $inventory.entries) {
        Assert-Wp03ObjectFields $entry 'Generated VSIX inventory entry' @('path', 'bytes', 'sha256')
        if ($entry.path -isnot [string] -or [string]::IsNullOrWhiteSpace($entry.path) -or
            -not (Test-Wp03ByteCount $entry.bytes) -or -not (Test-Wp03HexDigest $entry.sha256)) {
            throw 'Invalid path, byte count or SHA-256 in generated VSIX inventory entry.'
        }
    }
    return $inventory
}

function Resolve-VSCodeCliEntryPoint {
    param([string]$VSCodeExePath)

    if ((Get-Wp03PathKind $VSCodeExePath) -ne 'file' -or [System.IO.Path]::GetFileName($VSCodeExePath) -ne 'Code.exe') {
        throw "Expected a canonical Code.exe path: $VSCodeExePath"
    }
    $installRoot = Split-Path -Parent $VSCodeExePath
    $codeCmd = Join-Path $installRoot 'bin\code.cmd'
    $wrapper = Read-Wp03HashedText -Path $codeCmd -Label 'VS Code CLI wrapper' -MaxBytes 1MB
    $entries = [regex]::Matches($wrapper.Text, '(?i)"%~dp0\.\.\\((?:[^"\\\r\n]+\\)*resources\\app\\out\\cli\.js)"')
    if ($entries.Count -ne 1) { throw "Could not parse exactly one cli.js entry point from code.cmd: $codeCmd" }
    $relative = $entries[0].Groups[1].Value
    if (-not (Test-Wp03RelativePath $relative)) { throw "Noncanonical cli.js path in code.cmd: $relative" }
    $cliJs = Join-Path $installRoot $relative
    $cli = Read-Wp03HashedText -Path $cliJs -Label 'VS Code CLI entry point' -MaxBytes 32MB

    # Some supported options are intentionally omitted from code.cmd --help.
    # Inspect the entry point without executing the wrapper or Code.exe.
    foreach ($option in @('user-data-dir', 'extensions-dir', 'shared-data-dir')) {
        if (-not $cli.Text.Contains($option)) { throw "VS Code CLI does not support required isolation option: --$option" }
    }
    return [ordered]@{
        VSCodeExe = $VSCodeExePath
        VSCodeExeSha256 = Get-Sha256 -Path $VSCodeExePath
        CodeCmd = $codeCmd
        CodeCmdSha256 = $wrapper.Sha256
        CliJs = $cliJs
        CliJsSha256 = $cli.Sha256
    }
}

function Get-VSCodeCampaignSettings {
    return [ordered]@{
        'update.mode' = 'none'
        # VS Code 1.146.0 migrates the legacy boolean and rewrites settings.json.
        'extensions.autoUpdate' = 'off'
        'extensions.autoCheckUpdates' = $false
        'telemetry.telemetryLevel' = 'off'
        'settingsSync.enable' = $false
        'workbench.enableExperiments' = $false
        'security.workspace.trust.enabled' = $true
    }
}

function Get-VSCodeWorkspaceState {
    [CmdletBinding()]
    param(
        [string]$Path,
        [int]$MaxEntries = 256,
        [int]$MaxDepth = 8,
        [long]$MaxBytes = 16MB,
        [int]$MaxSeconds = 15,
        [switch]$ExtensionInventory
    )
    if ($MaxEntries -le 0 -or $MaxDepth -lt 0 -or $MaxBytes -le 0 -or $MaxSeconds -le 0) {
        throw 'Invalid synthetic workspace traversal budget parameter.'
    }
    $stopwatch = [System.Diagnostics.Stopwatch]::StartNew()
    $kind = Get-Wp03PathKind $Path
    if ($kind -eq 'file') { throw "A file occupies the synthetic workspace directory: $Path" }
    $files = [System.Collections.Generic.List[object]]::new()
    $directories = [System.Collections.Generic.List[string]]::new()
    if ($kind -eq 'directory') {
        $seen = [System.Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
        $entryCount = 0
        [long]$totalBytes = 0
        $pending = [System.Collections.Generic.Stack[object]]::new()
        $pending.Push(@{ Path = $Path; Depth = 0 })
        while ($pending.Count -gt 0) {
            if ($stopwatch.Elapsed.TotalSeconds -ge $MaxSeconds) { throw "Synthetic workspace duration budget exceeded ($MaxSeconds s)." }
            $entry = $pending.Pop()
            $directory = [System.IO.DirectoryInfo]::new($entry.Path)
            $children = $directory.EnumerateFileSystemInfos().GetEnumerator()
            try {
                while ($children.MoveNext()) {
                    if ($stopwatch.Elapsed.TotalSeconds -ge $MaxSeconds) { throw "Synthetic workspace duration budget exceeded ($MaxSeconds s)." }
                    $item = $children.Current
                    if (++$entryCount -gt $MaxEntries) { throw "Synthetic workspace entry-count budget exceeded ($MaxEntries)." }
                    if (($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -or
                        (-not $ExtensionInventory -and ($item.Attributes -band [System.IO.FileAttributes]::Hidden))) {
                        throw "The synthetic workspace contains a hidden item or reparse point: $($item.FullName)"
                    }
                    $relative = $item.FullName.Substring($Path.Length + 1)
                    if (-not (Test-Wp03RelativePath $relative) -or -not $seen.Add($relative)) {
                        throw "Noncanonical or ambiguous synthetic workspace member: $($item.FullName)"
                    }
                    if ($item -is [System.IO.DirectoryInfo]) {
                        $depth = $entry.Depth + 1
                        if ($depth -gt $MaxDepth) { throw "Synthetic workspace depth budget exceeded ($MaxDepth): $($item.FullName)" }
                        $directories.Add($relative)
                        $pending.Push(@{ Path = $item.FullName; Depth = $depth })
                        continue
                    }
                    if (-not $ExtensionInventory -and [Array]::IndexOf(@('.txt', '.md'), $item.Extension.ToLowerInvariant()) -lt 0) {
                        throw "The synthetic workspace contains a file that is not permitted: $($item.FullName)"
                    }
                    $stream = [System.IO.File]::Open($item.FullName, 'Open', 'Read', 'Read')
                    try {
                        $length = $stream.Length
                        if ($length -gt ($MaxBytes - $totalBytes)) { throw "Synthetic workspace byte-count budget exceeded ($MaxBytes)." }
                        $totalBytes += $length
                        $hash = (Get-FileHash -InputStream $stream -Algorithm SHA256).Hash.ToLowerInvariant()
                    } finally {
                        $stream.Dispose()
                    }
                    $files.Add([ordered]@{ name = $relative; bytes = $length; sha256 = $hash })
                }
            } finally {
                $children.Dispose()
            }
        }
    }
    if ($stopwatch.Elapsed.TotalSeconds -ge $MaxSeconds) { throw "Synthetic workspace duration budget exceeded ($MaxSeconds s)." }
    return [ordered]@{
        path = $Path
        state = if ($kind -eq 'absent') { 'absent' } else { 'present' }
        files = @($files | Sort-Object { $_.name })
        directories = @($directories | Sort-Object)
        untouched = $true
        isSynthetic = $true
    }
}

function Assert-VSCodeWorkspacePreserved {
    param($Baseline, $Current, [switch]$LaunchContractVerified)

    Assert-Wp03ObjectFields $Baseline 'Prepared workspace' @('path', 'state', 'files', 'directories', 'untouched', 'isSynthetic')
    if ($Baseline.path -isnot [string] -or -not [string]::Equals($Baseline.path, $Current.path, [StringComparison]::OrdinalIgnoreCase) -or
        $Baseline.state -isnot [string] -or [Array]::IndexOf(@('absent', 'present'), $Baseline.state) -lt 0 -or
        $Baseline.files -isnot [array] -or $Baseline.directories -isnot [array] -or
        $Baseline.untouched -isnot [bool] -or -not $Baseline.untouched -or
        $Baseline.isSynthetic -isnot [bool] -or -not $Baseline.isSynthetic -or
        ($Baseline.state -eq 'absent' -and ($Baseline.files.Length -or $Baseline.directories.Length))) {
        throw 'Invalid prepared synthetic workspace state.'
    }
    if ((-not $LaunchContractVerified -and $Baseline.state -ne $Current.state) -or
        $Baseline.directories.Length -ne $Current.directories.Length) {
        throw 'Synthetic workspace state or directory inventory drift detected.'
    }
    $seen = [hashtable]::new([StringComparer]::OrdinalIgnoreCase)
    foreach ($directory in $Baseline.directories) {
        if (-not (Test-Wp03RelativePath $directory) -or $seen.ContainsKey($directory) -or
            [Array]::IndexOf($Current.directories, $directory) -lt 0) {
            throw 'Invalid or changed prepared workspace directory inventory.'
        }
        $seen[$directory] = $true
    }
    $currentFiles = [hashtable]::new([StringComparer]::OrdinalIgnoreCase)
    foreach ($file in $Current.files) { $currentFiles.Add($file.name, $file) }
    foreach ($file in $Baseline.files) {
        Assert-Wp03ObjectFields $file 'Prepared workspace file' @('name', 'bytes', 'sha256')
        if (-not (Test-Wp03RelativePath $file.name) -or $seen.ContainsKey($file.name) -or
            -not (Test-Wp03ByteCount $file.bytes) -or -not (Test-Wp03HexDigest $file.sha256)) {
            throw 'Invalid or duplicate prepared workspace file entry.'
        }
        $seen[$file.name] = $true
        $now = $currentFiles[$file.name]
        if ($null -eq $now -or -not [string]::Equals($now.name, $file.name, [StringComparison]::Ordinal) -or
            $now.sha256 -ne $file.sha256 -or $now.bytes -ne $file.bytes) {
            throw "Synthetic workspace file drift detected: $($file.name)"
        }
        $currentFiles.Remove($file.name)
    }
    foreach ($added in $currentFiles.psbase.Keys) {
        if (-not $LaunchContractVerified -or [Array]::IndexOf(@('metadata.txt', 'notes.md'), $added) -lt 0) {
            throw "Synthetic workspace file added after preparation: $added"
        }
    }
}

function Assert-VSCodeLaunchContract {
    param([psobject]$Layout, $Workspace, [string]$CandidateCommit, [string]$ExpectedSha256, [switch]$NonOperationalTestFixture)

    if (-not (Test-Wp03HexDigest $ExpectedSha256)) { throw 'An independently reviewed launch-contract.json SHA-256 is required.' }
    $paths = Get-VSCodeCampaignPaths -Layout $Layout
    $contract = Read-Wp03JsonEvidence -Path $paths.LaunchContract -Label 'Launch contract' -ExpectedSha256 $ExpectedSha256
    $bindingFields = @('schema', 'campaign', 'candidateCommit', 'metadataOnly', 'fixtureDb', 'workspace', 'workspaceHashes')
    $fixtureMarker = $contract.PSObject.Properties['nonOperationalTestFixture']
    if ($null -ne $fixtureMarker) {
        if (-not $NonOperationalTestFixture -or $fixtureMarker.Value -isnot [bool] -or -not $fixtureMarker.Value) {
            throw 'Non-operational launch contract is permitted only for a marked test fixture.'
        }
        Assert-Wp03ObjectFields $contract 'Synthetic launch contract' ($bindingFields + 'nonOperationalTestFixture')
    } else {
        # Other launch observations are covered by the pin. C1 consumes the
        # campaign and workspace binding, and makes no claim about those observations.
        $producerFields = @('electron', 'electronArgs', 'python', 'environment', 'channelPort', 'disabled',
            'enforcedBy', 'portBeforeLaunch', 'storageBaseline')
        Assert-Wp03ObjectFields $contract 'Launch contract' ($bindingFields + $producerFields)
    }
    if ($contract.schema -isnot [string] -or -not $contract.schema.Equals('wp03-launch-contract/1')) {
        throw 'Unsupported launch contract schema.'
    }
    if ($contract.candidateCommit -isnot [string] -or $contract.candidateCommit -ne $CandidateCommit) {
        throw 'Launch contract candidate commit mismatch.'
    }
    if ($contract.campaign -isnot [string] -or -not $contract.campaign.Equals($script:CampaignSchema) -or
        $contract.metadataOnly -isnot [bool] -or -not $contract.metadataOnly -or
        $contract.fixtureDb -isnot [string] -or -not [string]::Equals($contract.fixtureDb, $Layout.Database, [StringComparison]::OrdinalIgnoreCase) -or
        $contract.workspace -isnot [string] -or -not [string]::Equals($contract.workspace, $paths.Workspace, [StringComparison]::OrdinalIgnoreCase)) {
        throw 'Launch contract is not bound to this metadata-only campaign and workspace.'
    }
    if (-not [string]::Equals($Workspace.path, $paths.Workspace, [StringComparison]::OrdinalIgnoreCase) -or
        $Workspace.state -ne 'present' -or $Workspace.directories.Length -ne 0) {
        throw 'Launch contract requires the flat synthetic workspace created by Start-IsolatedSession.ps1.'
    }
    $workspaceNames = [System.Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
    $hashes = $contract.workspaceHashes
    if ($hashes -isnot [System.Management.Automation.PSCustomObject]) { throw 'Launch contract workspace inventory must be an object.' }
    foreach ($file in $Workspace.files) {
        [void]$workspaceNames.Add($file.name)
        $filePath = Join-Path $paths.Workspace $file.name
        $property = $hashes.PSObject.Properties[$filePath]
        if ($null -eq $property -or -not [string]::Equals($property.Name, $filePath, [StringComparison]::OrdinalIgnoreCase)) {
            throw "Launch contract workspace inventory is missing required field: $filePath"
        }
        if (-not (Test-Wp03HexDigest $property.Value) -or $property.Value -ne $file.sha256) {
            throw "Launch contract synthetic workspace inventory drift detected: $filePath"
        }
    }
    if (@($hashes.PSObject.Properties).Count -ne $Workspace.files.Length) {
        throw 'Launch contract workspace inventory contains unexpected files.'
    }
    if (-not $workspaceNames.Contains('metadata.txt') -or -not $workspaceNames.Contains('notes.md')) {
        throw 'Launch contract requires metadata.txt and notes.md.'
    }
}

function Assert-OrdinaryVSCodeStatePreserved {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)]$Baseline,
        [hashtable[]]$Targets
    )
    $targetArgs = @{}
    if ($PSBoundParameters.ContainsKey('Targets')) { $targetArgs.Targets = $Targets }
    $current = Get-OrdinaryVSCodeStateFingerprint @targetArgs
    $outcomes = Compare-OrdinaryVSCodeStateFingerprint -Baseline $Baseline -Current $current
    foreach ($k in $outcomes.Keys) {
        if ($outcomes[$k] -eq 'modified') {
            throw "Ordinary VS Code state check failed for $($k): $($outcomes[$k])"
        }
    }
    return $outcomes
}
