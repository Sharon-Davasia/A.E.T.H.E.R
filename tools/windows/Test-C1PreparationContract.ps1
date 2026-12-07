<#
.SYNOPSIS
    WP03-C1 behavioral checks using non-operational synthetic fixtures only.

.DESCRIPTION
    Writes fixtures in a unique directory under an explicit scratch parent.
    The fake VS Code files and launch contract have no operational authority.
    Use Test-PreparationIntegration.ps1 for genuine producer-to-preflight evidence.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Parent,
    [switch]$Keep
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'

. "$PSScriptRoot\Wp03AcceptanceCommon.ps1"

function Assert-Check {
    param([bool]$Condition, [string]$Name)
    if (-not $Condition) { throw "FAIL: $Name" }
    Write-Output "PASS: $Name"
}

function Assert-Refusal {
    param([string]$Name, [string]$Reason, [scriptblock]$Action)
    $failure = ''
    try { $null = & $Action }
    catch { $failure = $_.Exception.Message }
    Assert-Check ($failure -match $Reason) "$Name (expected '$Reason'; got '$failure')"
}

$repo = Get-RepoRoot -ScriptRoot $PSScriptRoot
$candidate = (Invoke-Checked -FilePath 'git' -Arguments @('-C', $repo, 'rev-parse', 'HEAD')).Trim()
$dirty = (Invoke-Checked -FilePath 'git' -Arguments @('--no-optional-locks', '-c', 'core.fsmonitor=false', '-C', $repo,
    'status', '--porcelain', '--untracked-files=normal')).Trim()
if ($dirty) { throw 'Run this harness from the clean candidate checkout.' }
Assert-Wp03OutsideUserProfile $Parent
if ((Get-Wp03PathKind $Parent) -ne 'directory' -or (Test-Wp03PathWithin -Parent $repo -Child $Parent)) {
    throw 'Pass an existing scratch parent outside the checkout.'
}
$tmpRoot = Join-Path $Parent ('wp03-c1-' + [guid]::NewGuid().ToString('N'))
$shortCamp = Join-Path $tmpRoot ($script:MetadataOnlyMarker + 'c1 test')
if ($shortCamp.Length -gt 120) { throw 'Pass a shorter scratch parent.' }
New-Item -ItemType Directory -Path $tmpRoot -ErrorAction Stop | Out-Null

try {
    $appDataCode = Join-Path $tmpRoot 'ordinary-appdata-code'
    $userVscode = Join-Path $tmpRoot 'ordinary-user-vscode'
    $userShared = Join-Path $tmpRoot 'ordinary-user-vscode-shared'
    [void][System.IO.Directory]::CreateDirectory((Join-Path $appDataCode 'empty'))
    [void][System.IO.Directory]::CreateDirectory($userVscode)
    $stateFile = Join-Path $appDataCode 'state.vscdb'
    [System.IO.File]::WriteAllText($stateFile, 'baseline-state')
    [System.IO.File]::WriteAllText((Join-Path $userVscode 'Count'), 'literal filename')
    $targets = @(
        @{ Name = 'appdata_code'; Path = $appDataCode },
        @{ Name = 'user_vscode'; Path = $userVscode },
        @{ Name = 'user_vscode_shared'; Path = $userShared }
    )

    $baseline = Get-OrdinaryVSCodeStateFingerprint -Targets $targets
    $baselineJson = ConvertTo-Json -InputObject $baseline -Depth 8
    $outcomes = Assert-OrdinaryVSCodeStatePreserved -Baseline (ConvertFrom-Json $baselineJson) -Targets $targets
    Assert-Check ($outcomes.appdata_code -eq 'unchanged' -and $outcomes.user_vscode -eq 'unchanged' -and
        $outcomes.user_vscode_shared -eq 'absent') 'strict JSON round-trip preserves present and absent targets'

    [System.IO.File]::WriteAllText($stateFile, 'modified-state')
    Assert-Refusal 'same-length edit changes the fingerprint' 'modified' {
        Assert-OrdinaryVSCodeStatePreserved -Baseline $baseline -Targets $targets
    }
    [System.IO.File]::WriteAllText($stateFile, 'baseline-state')
    [System.IO.File]::Delete($stateFile)
    Assert-Refusal 'removed file changes the fingerprint' 'modified' {
        Assert-OrdinaryVSCodeStatePreserved -Baseline $baseline -Targets $targets
    }
    [System.IO.File]::WriteAllText($stateFile, 'baseline-state')
    $hiddenPath = Join-Path $userVscode 'hidden-sidecar'
    [System.IO.File]::WriteAllText($hiddenPath, 'hidden')
    [System.IO.File]::SetAttributes($hiddenPath, [System.IO.FileAttributes]::Hidden)
    Assert-Refusal 'hidden addition changes the fingerprint' 'modified' {
        Assert-OrdinaryVSCodeStatePreserved -Baseline $baseline -Targets $targets
    }
    [System.IO.File]::Delete($hiddenPath)
    [void][System.IO.Directory]::CreateDirectory($userShared)
    Assert-Refusal 'an empty directory differs from absence' 'modified' {
        Assert-OrdinaryVSCodeStatePreserved -Baseline $baseline -Targets $targets
    }
    [System.IO.Directory]::Delete($userShared)
    [System.IO.Directory]::Delete((Join-Path $appDataCode 'empty'))
    Assert-Refusal 'removed empty descendant changes the fingerprint' 'modified' {
        Assert-OrdinaryVSCodeStatePreserved -Baseline $baseline -Targets $targets
    }
    [void][System.IO.Directory]::CreateDirectory((Join-Path $appDataCode 'empty'))

    foreach ($probe in @(
        @{ Label = 'incomplete target set'; Reason = 'missing required field'; Edit = { param($value) $value.PSObject.Properties.Remove('user_vscode_shared') } },
        @{ Label = 'scalar instead of member array'; Reason = 'Invalid status or member array'; Edit = { param($value) $value.user_vscode.members = $value.user_vscode.members[0] } },
        @{ Label = 'string file length'; Reason = 'Invalid member type, length or SHA-256'; Edit = { param($value) $value.user_vscode.members[0].length = '16' } },
        @{ Label = 'rooted member'; Reason = 'Invalid or duplicate relative path'; Edit = { param($value) $value.user_vscode.members[0].relativePath = 'C:\escape' } },
        @{ Label = 'alternate stream member'; Reason = 'Invalid or duplicate relative path'; Edit = { param($value) $value.user_vscode.members[0].relativePath = 'Count:stream' } },
        @{ Label = 'duplicate member'; Reason = 'Invalid or duplicate relative path'; Edit = { param($value) $value.user_vscode.members += $value.user_vscode.members[0] } }
    )) {
        $badBaseline = ConvertFrom-Json $baselineJson
        & $probe.Edit $badBaseline
        Assert-Refusal "rejects $($probe.Label)" $probe.Reason {
            Compare-OrdinaryVSCodeStateFingerprint -Baseline $badBaseline -Current $baseline
        }
    }
    Assert-Refusal 'aggregate file count is bounded across targets' 'file-count budget' {
        Get-OrdinaryVSCodeStateFingerprint -Targets $targets -MaxFiles 1
    }
    Assert-Refusal 'aggregate directory count is bounded' 'directory-count budget' {
        Get-OrdinaryVSCodeStateFingerprint -Targets $targets -MaxDirectories 2
    }
    Assert-Refusal 'nested directories are bounded' 'depth budget' {
        Get-OrdinaryVSCodeStateFingerprint -Targets $targets -MaxDepth 0
    }
    Assert-Refusal 'file bytes are bounded before hashing' 'byte-count budget' {
        Get-OrdinaryVSCodeStateFingerprint -Targets $targets -MaxBytes 1
    }
    Assert-Refusal 'a partial override does not fall back to real profiles' 'Exactly three ordinary VS Code state targets' {
        Get-OrdinaryVSCodeStateFingerprint -Targets @($targets[0])
    }
    $linkedOrdinary = Join-Path $userVscode 'junction'
    $junctionCreated = $false
    try {
        New-Item -ItemType Junction -Path $linkedOrdinary -Target $appDataCode -ErrorAction Stop | Out-Null
        $junctionCreated = $true
    } catch {
        Write-Output 'NOT RUN: the ordinary-state junction case requires a filesystem that supports junctions.'
    }
    if ($junctionCreated) {
        try {
            Assert-Refusal 'ordinary inventory rejects a junction before descent' 'reparse point refused' {
                Get-OrdinaryVSCodeStateFingerprint -Targets $targets
            }
        } finally { [System.IO.Directory]::Delete($linkedOrdinary, $false) }
    }

    foreach ($name in @('project', 'storage', 'evidence')) {
        [void][System.IO.Directory]::CreateDirectory((Join-Path $shortCamp $name))
    }
    $layout = Get-CampaignLayout -CampaignRoot $shortCamp
    $paths = Get-VSCodeCampaignPaths -Layout $layout
    Assert-Check (Test-CampaignPathBudget -CampaignRoot $shortCamp) 'a short campaign path with spaces passes'
    Assert-Refusal 'campaign root path length is bounded' 'Campaign root exceeds path budget' {
        Test-CampaignPathBudget -CampaignRoot (Join-Path $tmpRoot ('x' * 130))
    }
    Assert-Refusal 'planned descendants count against the path budget' 'Generated campaign path exceeds budget' {
        Test-CampaignPathBudget -CampaignRoot $shortCamp -MaxGeneratedPathLength ($shortCamp.Length + 40)
    }
    # Independently enumerated planned descendants:
    # 8 (Get-CampaignLayout excl. root) + 9 (Get-VSCodeCampaignPaths)
    # + 22 (Get-Native04EvidencePaths) + 2 (workspace files)
    # + 1 (artifact identity) + 1 (CLI env dir) + 6 (CLI env subdirs) = 49
    $plannedEntries = 49
    Assert-Check (Test-CampaignPathBudget -CampaignRoot $shortCamp -MaxEntries $plannedEntries) 'existing layout and planned descendants count once'
    $extraDirectory = Join-Path $layout.Project 'empty-directory'
    [void][System.IO.Directory]::CreateDirectory($extraDirectory)
    try {
        Assert-Refusal 'an extra empty directory exhausts the campaign entry budget' 'Campaign traversal entry-count budget exceeded' {
            Test-CampaignPathBudget -CampaignRoot $shortCamp -MaxEntries $plannedEntries
        }
        Assert-Refusal 'nested campaign directories count against the depth budget' 'Campaign traversal depth budget exceeded' {
            Test-CampaignPathBudget -CampaignRoot $shortCamp -MaxDepth 1
        }
    } finally { [System.IO.Directory]::Delete($extraDirectory, $false) }
    foreach ($aliasPath in @('C:relative', '\drive-relative', '\\?\D:\scratch', "$Parent\..\escape", "$Parent\trail.")) {
        Assert-Refusal "noncanonical path '$aliasPath' is rejected" 'canonical, drive-qualified Windows path' {
            Test-CampaignPathBudget -CampaignRoot $aliasPath
        }
    }

    # Inert text files stand in for executable paths. Never run any of them.
    $installRoot = Join-Path $tmpRoot 'inert-vscode'
    $fakeCode = Join-Path $installRoot 'Code.exe'
    $fakeCmd = Join-Path $installRoot 'bin\code.cmd'
    $fakeCli = Join-Path $installRoot 'test-version\resources\app\out\cli.js'
    [void][System.IO.Directory]::CreateDirectory((Split-Path -Parent $fakeCmd))
    [void][System.IO.Directory]::CreateDirectory((Split-Path -Parent $fakeCli))
    [System.IO.File]::WriteAllText($fakeCode, 'NOT AN EXECUTABLE')
    [System.IO.File]::WriteAllText($fakeCmd, 'rem "%~dp0..\test-version\resources\app\out\cli.js"')
    [System.IO.File]::WriteAllText($fakeCli, '// user-data-dir extensions-dir shared-data-dir')
    $cli = Resolve-VSCodeCliEntryPoint -VSCodeExePath $fakeCode
    Assert-Check ($cli.CliJs -eq $fakeCli) 'exact versioned CLI path is resolved without executing the wrapper'
    [System.IO.File]::WriteAllText($fakeCmd, 'rem "%~dp0..\..\resources\app\out\cli.js"')
    Assert-Refusal 'the wrapper cannot redirect cli.js outside the installation' 'Noncanonical cli.js path' {
        Resolve-VSCodeCliEntryPoint -VSCodeExePath $fakeCode
    }
    [System.IO.File]::WriteAllText($fakeCmd, 'rem "%~dp0..\test-version\resources\app\out\cli.js"')
    [System.IO.File]::WriteAllText($fakeCli, '// user-data-dir extensions-dir')
    Assert-Refusal 'a CLI without the shared-data option is rejected' 'does not support required isolation option' {
        Resolve-VSCodeCliEntryPoint -VSCodeExePath $fakeCode
    }
    [System.IO.File]::WriteAllText($fakeCli, '// user-data-dir extensions-dir shared-data-dir')

    foreach ($directory in @($paths.User, $layout.VSCodeExt, $layout.VSCodeSharedData)) {
        [void][System.IO.Directory]::CreateDirectory($directory)
    }
    [System.IO.File]::WriteAllText($paths.Settings, (Get-VSCodeCampaignSettings | ConvertTo-Json -Depth 4))
    [System.IO.File]::WriteAllText($paths.StagedVsix, 'NOT AN APPROVED ARCHIVE')
    Assert-Check (Test-CampaignPathBudget -CampaignRoot $shortCamp -MaxEntries $plannedEntries) 'staged entries fit the same campaign budget'
    $beforeLaunch = Get-VSCodeWorkspaceState -Path $paths.Workspace
    $prep = [ordered]@{
        schema = 'wp03-vscode-prep/2'
        status = 'PREPARED-NOT-AUTHORIZED-NOT-RUN'
        preparedAtUtc = [DateTime]::UtcNow.ToString('o')
        nonOperationalTestFixture = $true
        root = $layout.Root
        preparedRecord = [ordered]@{
            path = $paths.Artifacts; sha256 = ('1' * 64); schema = 'wp03-artifacts/1'; candidateCommit = $candidate
            canonicalSha256 = $script:ApprovedCanonicalSha256; inventoryFileSha256 = ('2' * 64)
            inventoryContentSha256 = $script:ApprovedInventorySha256; entryCount = $script:ApprovedEntryCount
        }
        vscode = [ordered]@{
            executable = $fakeCode; sha256 = $cli.VSCodeExeSha256; reviewedSha256 = $null; hashWasVerified = $false
            userDataDir = $layout.VSCodeData; extensionsDir = $layout.VSCodeExt; sharedDataDir = $layout.VSCodeSharedData; profileIsRegular = $false
        }
        vsix = [ordered]@{ staged = $paths.StagedVsix; sha256 = (Get-Sha256 -Path $paths.StagedVsix); isCanonical = $true }
        workspace = $beforeLaunch
        cliEntryPoint = $cli
        ordinaryStateBaseline = $baseline
        settingsPath = $paths.Settings
        settingsSha256 = Get-Sha256 -Path $paths.Settings
        isolation = [ordered]@{ ownerProfileUntouched = $true }
        launchRequirements = @('always non-operational')
        notProven = @('an operational preparation or launch')
    }
    $prepJson = ConvertTo-Json -InputObject $prep -Depth 8
    [System.IO.File]::WriteAllText($paths.Preparation, $prepJson)
    $consumer = Join-Path $PSScriptRoot 'Start-VSCodeCampaign.ps1'
    $consumerParams = @{
        PreparationRecordPath = $paths.Preparation
        ExpectedPreparationRecordSha256 = Get-Sha256 -Path $paths.Preparation
        ExpectedCandidateCommit = $candidate
    }
    Assert-Refusal 'synthetic record does not pass the genuine artifact boundary' 'Prepared artifact record not found' {
        & $consumer @consumerParams -PreflightOnly -OrdinaryStateTargets $targets
    }
    Assert-Refusal 'synthetic record requires explicit test targets' 'requires them' {
        & $consumer @consumerParams -PreflightOnly
    }
    Assert-Refusal 'install refuses a marked fixture' 'Non-operational test fixture' {
        & $consumer @consumerParams -InstallExtension
    }
    Assert-Refusal 'GUI refuses a marked fixture even with its switch' 'Non-operational test fixture' {
        & $consumer @consumerParams -LaunchGui -AuthorizeGuiLaunch
    }
    Assert-Refusal 'operational mode refuses a target override' 'permitted only with -PreflightOnly' {
        & $consumer @consumerParams -InstallExtension -OrdinaryStateTargets $targets
    }
    Assert-Refusal 'combined modes are refused' 'Specify exactly one' {
        & $consumer @consumerParams -PreflightOnly -InstallExtension
    }

    $prepHash = $consumerParams.ExpectedPreparationRecordSha256
    $consumerParams.ExpectedPreparationRecordSha256 = '0' * 64
    Assert-Refusal 'wrong expected preparation record digest is refused' 'Preparation record SHA-256 mismatch' {
        & $consumer @consumerParams -PreflightOnly -OrdinaryStateTargets $targets
    }
    [System.IO.File]::WriteAllText($paths.Preparation, $prepJson.Insert(1, '"schema":"duplicate",'))
    $consumerParams.ExpectedPreparationRecordSha256 = Get-Sha256 -Path $paths.Preparation
    Assert-Refusal 'a repinned record with duplicate JSON properties is refused' 'duplicate JSON property: schema' {
        & $consumer @consumerParams -PreflightOnly -OrdinaryStateTargets $targets
    }
    foreach ($probe in @(
        @{ Name = 'legacy schema'; Field = 'schema'; Value = 'wp03-vscode-prep/1'; Reason = 'Unsupported preparation record schema' },
        @{ Name = 'string fixture marker'; Field = 'nonOperationalTestFixture'; Value = 'true'; Reason = 'Invalid preparation record status, campaign root or fixture marker' },
        @{ Name = 'missing fixture marker'; Field = 'nonOperationalTestFixture'; Reason = 'missing required field: nonOperationalTestFixture' }
    )) {
        $changed = ConvertFrom-Json $prepJson
        if ($probe.ContainsKey('Value')) { $changed.($probe.Field) = $probe.Value }
        else { $changed.PSObject.Properties.Remove($probe.Field) }
        [System.IO.File]::WriteAllText($paths.Preparation, (ConvertTo-Json -InputObject $changed -Depth 8))
        $consumerParams.ExpectedPreparationRecordSha256 = Get-Sha256 -Path $paths.Preparation
        Assert-Refusal "repinned preparation record with $($probe.Name) is refused" $probe.Reason {
            & $consumer @consumerParams -PreflightOnly -OrdinaryStateTargets $targets
        }
    }
    # Deep-copy using the serialized JSON; OrderedDictionary has no Clone().
    $otherCandidate = ConvertFrom-Json $prepJson
    $otherCandidate.preparedRecord.candidateCommit = '0' * 40
    [System.IO.File]::WriteAllText($paths.Preparation, (ConvertTo-Json -InputObject $otherCandidate -Depth 8))
    $consumerParams.ExpectedPreparationRecordSha256 = Get-Sha256 -Path $paths.Preparation
    Assert-Refusal 'record candidate differs from the expected candidate' 'Candidate commit mismatch' {
        & $consumer @consumerParams -PreflightOnly -OrdinaryStateTargets $targets
    }
    $consumerParams.ExpectedCandidateCommit = $otherCandidate.preparedRecord.candidateCommit
    Assert-Refusal 'record and expected candidate both differ from the checkout' 'does not match ExpectedCandidateCommit' {
        & $consumer @consumerParams -PreflightOnly -OrdinaryStateTargets $targets
    }
    [System.IO.File]::WriteAllText($paths.Preparation, $prepJson)
    $consumerParams.ExpectedPreparationRecordSha256 = $prepHash
    $consumerParams.ExpectedCandidateCommit = $candidate

    # Simulate only the two files that the genuine session producer adds to an
    # absent workspace. This synthetic contract cannot stand in for that record.
    [void][System.IO.Directory]::CreateDirectory($paths.Workspace)
    $workspaceHashes = [ordered]@{}
    foreach ($name in @('metadata.txt', 'notes.md')) {
        $file = Join-Path $paths.Workspace $name
        [System.IO.File]::WriteAllText($file, 'Synthetic fixture only')
        $workspaceHashes[$file] = Get-Sha256 -Path $file
    }
    $workspace = Get-VSCodeWorkspaceState -Path $paths.Workspace
    $fixtureBytes = $workspace.files[0].bytes + $workspace.files[1].bytes
    $boundedWorkspace = Get-VSCodeWorkspaceState -Path $paths.Workspace -MaxEntries 2 -MaxDepth 0 -MaxBytes $fixtureBytes
    Assert-Check ($boundedWorkspace.files.Count -eq 2 -and $boundedWorkspace.directories.Count -eq 0) 'workspace accepts the exact entry and byte limits'
    Assert-Refusal 'workspace files count against the entry budget' 'Synthetic workspace entry-count budget exceeded' {
        Get-VSCodeWorkspaceState -Path $paths.Workspace -MaxEntries 1
    }
    Assert-Refusal 'individually permitted file sizes still count against the aggregate byte budget' 'Synthetic workspace byte-count budget exceeded' {
        Get-VSCodeWorkspaceState -Path $paths.Workspace -MaxBytes $workspace.files[0].bytes
    }
    $extraDirectory = Join-Path $paths.Workspace 'empty-directory'
    [void][System.IO.Directory]::CreateDirectory($extraDirectory)
    try {
        Assert-Refusal 'an empty directory counts against the workspace entry budget' 'Synthetic workspace entry-count budget exceeded' {
            Get-VSCodeWorkspaceState -Path $paths.Workspace -MaxEntries 2
        }
        Assert-Refusal 'workspace descent is bounded by depth' 'Synthetic workspace depth budget exceeded' {
            Get-VSCodeWorkspaceState -Path $paths.Workspace -MaxDepth 0
        }
    } finally { [System.IO.Directory]::Delete($extraDirectory, $false) }
    $contract = [ordered]@{
        schema = 'wp03-launch-contract/1'; campaign = $script:CampaignSchema; candidateCommit = $candidate
        fixtureDb = $layout.Database; metadataOnly = $true; nonOperationalTestFixture = $true
        workspace = $paths.Workspace; workspaceHashes = $workspaceHashes
    }
    $contractJson = ConvertTo-Json -InputObject $contract -Depth 8
    [System.IO.File]::WriteAllText($paths.LaunchContract, $contractJson)
    $contractHash = Get-Sha256 -Path $paths.LaunchContract
    Assert-VSCodeLaunchContract -Layout $layout -Workspace $workspace -CandidateCommit $candidate -ExpectedSha256 $contractHash -NonOperationalTestFixture
    Assert-VSCodeWorkspacePreserved -Baseline $beforeLaunch -Current $workspace -LaunchContractVerified
    Write-Output 'PASS: synthetic launch-contract shape and exact workspace inventory (fixture only)'
    Assert-Refusal 'a synthetic contract is refused in the genuine contract gate' 'Non-operational launch contract' {
        Assert-VSCodeLaunchContract -Layout $layout -Workspace $workspace -CandidateCommit $candidate -ExpectedSha256 $contractHash
    }
    Assert-Refusal 'a present contract is never trusted without its independent pin' 'independently reviewed -ExpectedLaunchContractSha256' {
        & $consumer @consumerParams -PreflightOnly -OrdinaryStateTargets $targets
    }
    Assert-Refusal 'consumer verifies the pinned launch contract before claiming anything' 'Launch contract SHA-256 mismatch' {
        & $consumer @consumerParams -PreflightOnly -OrdinaryStateTargets $targets -ExpectedLaunchContractSha256 ('0' * 64)
    }
    foreach ($probe in @(
        @{ Field = 'schema'; Value = 'wp03-launch-contract/0'; Reason = 'Unsupported launch contract schema' },
        @{ Field = 'candidateCommit'; Value = ('0' * 40); Reason = 'candidate commit mismatch' },
        @{ Field = 'campaign'; Value = 'foreign'; Reason = 'not bound to this metadata-only campaign' },
        @{ Field = 'fixtureDb'; Value = (Join-Path $tmpRoot 'foreign.sqlite3'); Reason = 'not bound to this metadata-only campaign' },
        @{ Field = 'metadataOnly'; Value = 'true'; Reason = 'not bound to this metadata-only campaign' },
        @{ Field = 'workspaceHashes'; Value = [ordered]@{}; Reason = 'workspace inventory is missing required field' }
    )) {
        $changed = ConvertFrom-Json $contractJson
        $changed.($probe.Field) = $probe.Value
        [System.IO.File]::WriteAllText($paths.LaunchContract, (ConvertTo-Json -InputObject $changed -Depth 8))
        $fakePin = Get-Sha256 -Path $paths.LaunchContract
        Assert-Refusal "repinned contract with invalid $($probe.Field) is refused" $probe.Reason {
            Assert-VSCodeLaunchContract -Layout $layout -Workspace $workspace -CandidateCommit $candidate -ExpectedSha256 $fakePin -NonOperationalTestFixture
        }
    }
    $extraEntry = ConvertFrom-Json $contractJson
    $unlistedPath = Join-Path $paths.Workspace 'unlisted.md'
    $extraEntry.workspaceHashes | Add-Member -NotePropertyName $unlistedPath -NotePropertyValue ('0' * 64)
    [System.IO.File]::WriteAllText($paths.LaunchContract, (ConvertTo-Json -InputObject $extraEntry -Depth 8))
    $fakePin = Get-Sha256 -Path $paths.LaunchContract
    Assert-Refusal 'a repinned contract must not describe any extra workspace file' 'workspace inventory contains unexpected files' {
        Assert-VSCodeLaunchContract -Layout $layout -Workspace $workspace -CandidateCommit $candidate -ExpectedSha256 $fakePin -NonOperationalTestFixture
    }
    [System.IO.File]::WriteAllText($paths.LaunchContract, $contractJson)
    [System.IO.File]::WriteAllText((Join-Path $paths.Workspace 'notes.md'), 'Drifted fixture file')
    Assert-Refusal 'original contract rejects workspace byte drift' 'workspace inventory drift' {
        $drifted = Get-VSCodeWorkspaceState -Path $paths.Workspace
        Assert-VSCodeLaunchContract -Layout $layout -Workspace $drifted -CandidateCommit $candidate -ExpectedSha256 $contractHash -NonOperationalTestFixture
    }

    Write-Output 'SYNTHETIC C1 CHECKS PASSED / NON-OPERATIONAL; NO NATIVE READINESS CLAIM'
} finally {
    if ($Keep) {
        Write-Output "Synthetic fixture retained at $tmpRoot"
    } else {
        # .NET recursive delete does not follow reparse points; only this GUID
        # directory, previously created without overwrite, belongs to the test.
        [System.IO.Directory]::Delete($tmpRoot, $true)
    }
}
