<#
.SYNOPSIS
    WP03 checkpoint 3: verify the pairing that already happened. Starts nothing.

.DESCRIPTION
    This stage exists because the launch stage could not resume.

    Start-IsolatedSession.ps1 reaches its free-port requirement, its
    Start-Process call and its session-record write BEFORE it evaluates
    -AwaitPairing. So the "second invocation" the procedure documented did not
    resume anything: it re-ran the whole launch, refused at the port precheck
    because the first session already owned port 47652, or -- worse, if the
    first session had been stopped -- started a *second* isolated instance under
    an existing campaign root and overwrote session.json and the launch
    contract. A resume path that relaunches is not a resume path.

    That paramater has therefore been removed from the launch stage, and this
    stage replaces it. It is an OBSERVER:

        * it reads the existing wp03-session/3 and wp03-launch-contract/1
          records and refuses to continue without them;
        * it revalidates the candidate, the artifacts and the recorded process
          identity;
        * it uses the existing Electron process and the existing campaign
          storage, and verifies their containment;
        * it verifies listener ownership and sustained WebSocket readiness;
        * it verifies the workspace and storage baselines recorded at launch.

    It NEVER starts a process, creates storage, rewrites session.json, rewrites
    launch-contract.json, or establishes a new evidence baseline. A missing,
    stale, or unverifiable session is refused rather than repaired -- repairing
    it would destroy the evidence that the first checkpoint produced.

    What a pass proves, and what it does not:

        proves      a listener on the fixed channel port is owned by the
                    campaign's own process tree and answers a WebSocket upgrade,
                    sustained for the observation window
        does NOT    that the client authenticated. This script holds no pairing
                    key and never requests one. Authentication is the
                    application's own handshake, evidenced by the extension.

.PARAMETER CampaignRoot
    The campaign root of the RUNNING session, as printed by
    Start-IsolatedSession.ps1.

.PARAMETER CandidateCommit
    The full 40-hex candidate. Must equal both the session record and the
    launch contract. An abbreviated value is refused.

.PARAMETER ObservationSeconds
    How long the listener, ownership and WebSocket conditions must hold
    continuously. Default 15.

.PARAMETER AcknowledgeNotAuthorized
    Required. Records that a human owner, not the repository, authorized this
    local observation. It changes nothing technical.

.EXAMPLE
    .\Test-IsolatedPairing.ps1 -CampaignRoot D:\campaigns\AETHER-Phase2-Fixture-metadata-only-01 `
        -CandidateCommit 0123456789abcdef0123456789abcdef01234567 -AcknowledgeNotAuthorized

.NOTES
    Exit codes
        0   transport readiness verified against the EXISTING session
        40  no session record, or no launch contract: nothing to resume
        41  the session record or launch contract is not the expected schema
        42  the recorded session is stale or belongs to another candidate
        43  the recorded Electron process no longer exists
        44  the recorded process identity could not be revalidated
            (fails closed: unverifiable is not verified)
        45  the session's storage is missing or is not contained by the campaign
        46  a recorded baseline is missing or does not reproduce
        47  the channel window did not hold
        48  a listener exists that the campaign does not own
        49  -CandidateCommit was not supplied as a full 40-hex SHA
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$CampaignRoot,
    [Parameter(Mandatory = $true)][string]$CandidateCommit,
    [Parameter(Mandatory = $true)][switch]$AcknowledgeNotAuthorized,
    [int]$ObservationSeconds = 15
)

. "$PSScriptRoot\Wp03AcceptanceCommon.ps1"

# --------------------------------------------------------------------------
# 0. Argument and authorization checks
# --------------------------------------------------------------------------
Write-Banner 'WP03 checkpoint 3: pairing verification (existing session only)'

# Full SHA only. An abbreviated commit cannot be compared for equality against a
# 40-hex record without a prefix match, and a prefix match accepts a different
# commit that happens to share a prefix.
if ($CandidateCommit -notmatch '^[0-9a-fA-F]{40}$') {
    Stop-Campaign -Message ("-CandidateCommit must be the full 40-hex commit; got '$CandidateCommit'. " +
        'An abbreviated SHA is refused because a prefix match accepts a different commit.') -Code 49
}
$CandidateCommit = $CandidateCommit.ToLowerInvariant()

# Initialized before the first Write-Evidence call. $repo is used in section 2 to
# revalidate the checkout; it was previously never assigned here, so the resume
# stage hashed and resolved paths against an undefined value. Like the launch
# stage, this script binds what it needs rather than assuming a dot-sourced
# caller left it in scope.
$repo = Get-RepoRoot -ScriptRoot $PSScriptRoot
$layout = Get-CampaignLayout -CampaignRoot $CampaignRoot
if ((Get-Wp03PathKind (Join-Path $layout.Evidence 'desktop-attempt.json')) -ne 'absent') {
    throw 'This historical transport probe is suspended for Native-04. Use Start-VSCodeCampaign.ps1 -VerifyMetadata.'
}
Write-Observed "repository  $repo"
Write-Observed "campaign    $($layout.Root)"

if (-not $AcknowledgeNotAuthorized) {
    Stop-Campaign -Message 'this switch is required; the campaign is prepared but not authorized' -Code 40
}

# The same environment refusals the launch stage applies. A resume stage that
# did not check these could be run from a shell that carries Phase 3 or model
# authority, and would then observe a session in an environment the campaign
# forbids.
$forbiddenVariables = @(
    'AETHER_PHASE3_AUTHORIZATION', 'AETHER_GIT_EXECUTABLE', 'AETHER_CODING_ACCEPTANCE_MODEL',
    'AETHER_PHASE3_SIMULATED', 'AETHER_MODEL_ROOT', 'AETHER_MODEL_MANIFEST',
    'AETHER_LLAMA_SERVER', 'AETHER_REVIEW_DB', 'AETHER_REVIEW_NARRATIVE',
    'AETHER_REVIEW_DEV_SEED'
)
foreach ($name in $forbiddenVariables) {
    $value = [Environment]::GetEnvironmentVariable($name, 'Process')
    if (-not [string]::IsNullOrEmpty($value)) {
        Stop-Campaign -Message ("$name is set in this shell ($value). Pairing verification must " +
            'observe a session started without models, mutations, the runner or Phase 3 authority.') -Code 40
    }
}
Write-Pass 'no Phase 3, Git, model, review-seed or runner authority is present'
Write-Evidence -CampaignRoot (Resolve-Path -LiteralPath $CampaignRoot).Path -Stage 'pairing-verification' `
    -Status 'owner-acknowledged' -Data @{ note = 'owner invoked checkpoint 3 against an existing session'; commit = $CandidateCommit }

# --------------------------------------------------------------------------
# 1. The existing session records
# --------------------------------------------------------------------------
Write-Banner '1. Existing session records'

$sessionPath = Join-Path $layout.Evidence 'session.json'
$contractPath = Join-Path $layout.Evidence 'launch-contract.json'

# Both records are required. session.json proves which process is ours;
# launch-contract.json carries the baselines that later checkpoints must compare
# against. A session without a contract cannot be verified, only believed.
foreach ($record in @(
        @{ Path = $sessionPath; Name = 'session record'; Code = 40 },
        @{ Path = $contractPath; Name = 'launch contract'; Code = 40 })) {
    if (-not (Test-Path -LiteralPath $record.Path -PathType Leaf)) {
        Stop-Campaign -Message ("no $($record.Name) at $($record.Path). This stage resumes an " +
            'existing session; it never starts one. Run Start-IsolatedSession.ps1 first.') -Code $record.Code
    }
}

$session = Read-JsonFile $sessionPath
$contract = Read-JsonFile $contractPath

if ([string]$session.schema -ne 'wp03-session/3') {
    Stop-Campaign -Message "session record schema is '$($session.schema)', expected wp03-session/3" -Code 41
}
if ([string]$contract.schema -ne 'wp03-launch-contract/1') {
    Stop-Campaign -Message "launch contract schema is '$($contract.schema)', expected wp03-launch-contract/1" -Code 41
}
if ([string]$session.campaign -ne [string]$contract.campaign) {
    Stop-Campaign -Message 'session record and launch contract describe different campaigns' -Code 41
}
Write-Pass "records are wp03-session/3 and wp03-launch-contract/1 for campaign $($session.campaign)"

# Staleness: the records must describe THIS campaign root and THIS candidate.
# A record copied from another root would otherwise let this stage "verify" a
# process it does not own.
if ([string]$session.candidateCommit -ne $CandidateCommit) {
    Stop-Campaign -Message ("the session record is for candidate $($session.candidateCommit), " +
        "not $CandidateCommit") -Code 42
}
if ([string]$contract.candidateCommit -ne $CandidateCommit) {
    Stop-Campaign -Message ("the launch contract is for candidate $($contract.candidateCommit), " +
        "not $CandidateCommit") -Code 42
}

# The recorded paths must belong to this campaign root. Without this, a session
# record whose fixtureDb pointed elsewhere would be honoured.
$recordedDb = [string]$session.fixtureDb
$expectedDb = [string]$layout.Database
if ($recordedDb -ne $expectedDb) {
    Stop-Campaign -Message ("the session record's database ($recordedDb) is not this campaign's " +
        "database ($expectedDb); the record is stale or foreign") -Code 42
}
$recordedWorkspace = [string]$session.workspace
$expectedWorkspace = Join-Path $layout.Project $script:CampaignWorkspaceName
if ($recordedWorkspace -ne $expectedWorkspace) {
    Stop-Campaign -Message ("the session record's workspace ($recordedWorkspace) is not this " +
        "campaign's workspace ($expectedWorkspace); the record is stale or foreign") -Code 42
}
if ([int]$session.channelPort -ne [int]$script:ChannelPort) {
    Stop-Campaign -Message ("the session was started on channel port $($session.channelPort), " +
        "but the campaign requires $($script:ChannelPort)") -Code 42
}
Write-Pass 'records belong to this campaign root, candidate and channel port'

$startedAt = [string]$session.startedAt
$startedUtc = $null
try { $startedUtc = ([datetime]::Parse($startedAt, [cultureinfo]::InvariantCulture, [System.Globalization.DateTimeStyles]::RoundtripKind)).ToUniversalTime() }
catch { $startedUtc = $null }
if ($null -eq $startedUtc) {
    Stop-Campaign -Message "the session record's startedAt ('$startedAt') is not a parseable timestamp" -Code 42
}
$ageSeconds = ((Get-Date).ToUniversalTime() - $startedUtc).TotalSeconds
Write-Observed "session started $startedAt (age $([int]$ageSeconds) s)"
if ($ageSeconds -lt 0) {
    Stop-Campaign -Message 'the session record is dated in the future; the evidence cannot be trusted' -Code 42
}

# --------------------------------------------------------------------------
# 2. Candidate and artifact revalidation
# --------------------------------------------------------------------------
Write-Banner '2. Candidate and artifact revalidation'

Push-Location $repo
try {
    $head = (Invoke-Checked -FilePath 'git' -Arguments @('rev-parse', 'HEAD')).Trim()
    if ($head -ne $CandidateCommit) {
        Stop-Campaign -Message "HEAD is $head, not the recorded candidate $CandidateCommit" -Code 42
    }
}
finally {
    Pop-Location
}
$repoStatus = & git -C $repo status --porcelain 2>&1
if ($LASTEXITCODE -ne 0) {
    Stop-Campaign -Message 'git status failed; the checkout state is unknown' -Code 42
}
$dirty = @($repoStatus | Where-Object { -not [string]::IsNullOrWhiteSpace([string]$_) })
if ($dirty.Count -gt 0) {
    Stop-Campaign -Message ('the working tree changed since launch; the running process no longer ' +
        'corresponds to a reviewable candidate') -Code 42
}
Write-Pass "source checkout is clean at the recorded candidate $($head.Substring(0, 12))"

$identityPath = Join-Path $layout.Evidence 'artifacts.json'
if (-not (Test-Path -LiteralPath $identityPath -PathType Leaf)) {
    Stop-Campaign -Message "no prepared identity record at $identityPath; the contract cannot be audited" -Code 40
}
$identity = Read-JsonFile $identityPath
if ([string]$identity.candidateCommit -ne $CandidateCommit) {
    Stop-Campaign -Message "the prepared identity record is for $($identity.candidateCommit)" -Code 42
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
        Stop-Campaign -Message "artifact disappeared since preparation: $key" -Code 42
    }
    $expected = $identity.artifacts.$key
    $actual = Get-Sha256 -Path $full
    if ($null -eq $expected -or $actual -ne $expected) {
        Stop-Campaign -Message ("artifact changed since preparation: $key`n  prepared $expected`n  actual   $actual") -Code 42
    }
}

# The approved identity, re-checked here and not merely inherited from the record.
$approvedCanonical = '0edd3d7dc9f6ef0d2bf33b2f23e20225bcf0a6e1ef07b95ecd4f6a2223d0ff1d'
$approvedInventory = '6c291e1ab084c119a4bab30aab2efca20f51694354346009beefde8c673863d6'
if ([string]$identity.artifacts.'extension/vsix/canonical' -ne $approvedCanonical) {
    Stop-Campaign -Message 'the prepared canonical VSIX is not the approved artifact' -Code 42
}
$inventoryPath = Join-Path $repo 'apps\vscode-extension\aether-private-companion-0.1.0.inventory.json'
$inventoryNow = (Read-JsonFile $inventoryPath).inventorySha256
if ([string]$inventoryNow -ne $approvedInventory) {
    Stop-Campaign -Message ("the inventory is not the approved inventory (approved " +
        "$approvedInventory, actual $inventoryNow)") -Code 42
}
Write-Pass 'the artifact is the approved identity, re-checked at this checkpoint'
Write-Evidence -CampaignRoot $layout.Root -Stage 'pairing-verification' -Status 'artifacts-revalidated' -Data @{
    canonicalVsix = $approvedCanonical
    inventory     = $approvedInventory
    head          = $head
}

# --------------------------------------------------------------------------
# 3. The recorded process is the live process
# --------------------------------------------------------------------------
Write-Banner '3. Recorded process identity'

$electronPid = [int]$session.electronPid
if ($electronPid -le 0) {
    Stop-Campaign -Message "the session record has no usable electronPid ($($session.electronPid))" -Code 44
}
$liveProcess = Get-Process -Id $electronPid -ErrorAction SilentlyContinue
if ($null -eq $liveProcess) {
    Stop-Campaign -Message ("the recorded Electron process $electronPid no longer exists. The session " +
        'ended; checkpoint 3 cannot resume it. Clean up with Stop-IsolatedSession.ps1.') -Code 43
}
if ($liveProcess.HasExited) {
    Stop-Campaign -Message "the recorded Electron process $electronPid has exited" -Code 43
}

# Fails closed. Test-ProcessIdentity returns false when any recorded field is
# missing or the live process cannot supply a comparable value.
if (-not (Test-ProcessIdentity -Identity $session.electronIdentity -ProcessId $electronPid -Process $liveProcess)) {
    Stop-Campaign -Message ("the live process $electronPid does not match the recorded identity " +
        '(creation time or executable digest). Either it is not ours or the pid was reused; ' +
        'refusing to verify a process this campaign cannot prove it started') -Code 44
}
Write-Observed "electron pid  $electronPid  (identity revalidated)"
Write-Pass 'the live process is the one the session record describes'

# The launched executable must still be the prepared one. A digest comparison
# against the launch contract catches a rebuilt Electron between checkpoints.
$contractElectron = [string]$contract.electron
if ($contractElectron -and [string]$session.electronIdentity.executablePath -ne $contractElectron) {
    Stop-Campaign -Message ("the recorded executable path is not the contracted one`n" +
        "  contract $contractElectron`n  recorded $($session.electronIdentity.executablePath)") -Code 44
}
Write-Pass 'the recorded executable is the contracted launch target'

# --------------------------------------------------------------------------
# 4. Storage and containment
# --------------------------------------------------------------------------
Write-Banner '4. Storage and containment'

if (-not (Test-Path -LiteralPath $layout.Database -PathType Leaf)) {
    Stop-Campaign -Message ("the campaign database is gone: $($layout.Database). The session's " +
        'storage did not survive; this stage will not create it.') -Code 45
}
if (-not (Test-CanonicalContainment -Parent $layout.Root -Child $layout.Database)) {
    Stop-Campaign -Message "the campaign database is not canonically inside the campaign root" -Code 45
}
$campaignProfile = $layout.Electron
if (-not (Test-Path -LiteralPath $campaignProfile -PathType Container)) {
    Stop-Campaign -Message "the campaign Electron profile directory is gone: $campaignProfile" -Code 45
}
if (-not (Test-CanonicalContainment -Parent $layout.Root -Child $campaignProfile)) {
    Stop-Campaign -Message 'the campaign profile is not canonically inside the campaign root' -Code 45
}
$ordinaryDb = Join-Path $env:APPDATA 'aether\tasks.sqlite3'
if ($ordinaryDb -and (Test-CanonicalContainment -Parent $layout.Root -Child $ordinaryDb)) {
    Stop-Campaign -Message 'ordinary application storage resolved inside the campaign root' -Code 45
}
Write-Observed "campaign database   $($layout.Database)"
Write-Pass 'campaign storage is present, contained, and separate from ordinary storage'

# The listener must not be reachable through a redirect. Nothing here creates a
# directory: if the campaign profile is a reparse point, that is a finding.
if (Test-ReparsePointOnPath $layout.Root) {
    Stop-Campaign -Message "a reparse point appeared in the campaign root: $($layout.Root)" -Code 45
}
Write-Pass 'the campaign root still contains no reparse points'

# --------------------------------------------------------------------------
# 5. Baselines recorded at launch are reproduced, not replaced
# --------------------------------------------------------------------------
Write-Banner '5. Baseline reproduction'

# The storage baseline was captured BEFORE launch by Start-IsolatedSession.ps1.
# Recomputing it now and comparing is the check; recomputing it and *writing it
# back* would be how a drifting system launders its own drift. Nothing below
# writes to these files.
#
# The comparison uses the one shared helper, against the schema the fingerprint
# actually has: path plus a five-member files[] array. The previous version of
# this block read applicationDatabase, databaseSha256 and sidecarFingerprints -
# none of which Get-StorageFingerprint has ever returned - so it compared $null
# with $null and passed unconditionally.
$baseline = $contract.storageBaseline
$baselineShapeError = Test-StorageFingerprintShape -Fingerprint $baseline
if ($baselineShapeError) {
    Stop-Campaign -Message ("the launch contract's storageBaseline is unusable: " +
        "$baselineShapeError. A baseline that cannot be validated is not a weaker check, " +
        'it is no check at all.') -Code 46
}
$baselineNow = Get-StorageFingerprint -Path ([string]$baseline.path)
$storageComparison = Compare-StorageFingerprint -Expected $baseline -Actual $baselineNow
if (-not $storageComparison.Ok) {
    Write-Fail 'the ordinary application storage baseline did not survive'
    # Differences are now structured {Kind, Path, Detail} objects, so they are
    # rendered through the shared formatter. An invalid baseline carries no
    # differences at all -- only .Error -- so that reason is reported first;
    # without it the operator would see a bare "did not survive" and no cause.
    if ($storageComparison.Error) { Write-Fail "  $($storageComparison.Error)" }
    foreach ($line in (Format-StorageDifferences -Differences $storageComparison.Differences)) {
        Write-Fail "  $line"
    }
    Stop-Campaign -Message ('the campaign is supposed to leave ordinary storage untouched; ' +
        'this is a containment finding, not a transient error') -Code 46
}
$presentCount = @($baseline.files | Where-Object { [bool]$_.present }).Count
Write-Observed ("ordinary db unchanged  {0} ({1}/5 members present)" -f $baseline.path, $presentCount)
Write-Pass 'the ordinary application storage baseline still reproduces, all five members'

# The workspace baseline was hashed before launch. An observation-only campaign
# has no reason to modify it; drift here means either the application wrote when
# it should not have, or something reached in from outside. Compared in both
# directions so an added file is a finding, not an invisible extra.
$workspaceBaseline = $contract.workspaceHashes
$workspaceComparison = Compare-WorkspaceInventory -WorkspacePath $recordedWorkspace -Baseline $workspaceBaseline
if ($workspaceComparison.Error) {
    Stop-Campaign -Message ("the launch contract's workspace baseline is unusable: " +
        "$($workspaceComparison.Error)") -Code 46
}
if (-not $workspaceComparison.Ok) {
    Write-Fail 'the synthetic workspace changed since launch'
    foreach ($item in @($workspaceComparison.Added)) { Write-Fail "  added:   $item" }
    foreach ($item in @($workspaceComparison.Removed)) { Write-Fail "  removed: $item" }
    foreach ($item in @($workspaceComparison.Changed)) { Write-Fail "  changed: $item" }
    Stop-Campaign -Message 'the synthetic workspace inventory drifted during the campaign' -Code 46
}
Write-Observed "workspace files verified  $(@($workspaceBaseline.PSObject.Properties).Count)"
Write-Pass 'the synthetic workspace inventory still reproduces exactly'

# --------------------------------------------------------------------------
# 6. Listener ownership and sustained transport readiness
# --------------------------------------------------------------------------
Write-Banner '6. Listener ownership and sustained WebSocket readiness'

$windowSeconds = $ObservationSeconds
if ($windowSeconds -lt 1) {
    Stop-Campaign -Message "-ObservationSeconds must be at least 1" -Code 49
}
Write-Observed "observation window  $windowSeconds s (must hold continuously)"

$sustained = Test-Sustained -DurationSeconds $windowSeconds -PollMilliseconds 1000 `
    -Label 'post-pairing channel readiness' -Condition {
    param($state)
    $live = Get-Process -Id $electronPid -ErrorAction SilentlyContinue
    if ($null -eq $live -or $live.HasExited) {
        $state.Detail = 'the Electron process exited during the observation window'
        return $false
    }
    if (-not (Test-Path -LiteralPath $layout.Database -PathType Leaf)) {
        $state.Detail = 'the campaign database disappeared during the observation window'
        return $false
    }
    $owners = @(Get-ListeningPortOwners -Port $script:ChannelPort)
    if ($owners.Count -eq 0) {
        $state.Detail = ("no listener on channel port $($script:ChannelPort) -- the owner may not " +
            'have paired yet, or the application did not start the transport')
        return $false
    }
    $treeNow = @($electronPid) + @(Get-ProcessTree -RootId $electronPid)
    $foreignNow = @($owners | Where-Object { $treeNow -notcontains [int]$_ })
    if ($foreignNow.Count -gt 0) {
        $state.Detail = "channel port owned by a process outside the campaign: $($foreignNow -join ', ')"
        return $false
    }
    # This is not authenticated readiness. A completed upgrade proves the
    # server answers; it does not prove the client authenticated. This script
    # holds no pairing key and requests no code, so claiming authentication
    # would be claiming what it cannot see. The handshake is the application's
    # own evidence, not this stage's.
    $channel = Test-ChannelEndpoint -Port $script:ChannelPort -TimeoutMilliseconds 2000
    if (-not $channel.Ok) {
        $state.Detail = "channel endpoint did not answer: $($channel.Detail)"
        return $false
    }
    return $true
}

$listenerOwners = @(Get-ListeningPortOwners -Port $script:ChannelPort)
$ownedTree = @($electronPid) + @(Get-ProcessTree -RootId $electronPid)

if (-not $sustained.Held) {
    # Distinguish "a foreign process owns the port" from "nothing answered".
    # They are different findings with different remedies, and the campaign
    # reports findings rather than a single generic failure.
    $foreign = @($listenerOwners | Where-Object { $ownedTree -notcontains [int]$_ })
    if ($foreign.Count -gt 0) {
        Write-Evidence -CampaignRoot $layout.Root -Stage 'pairing-verification' -Status 'foreign-listener' -Data @{
            electronPid = $electronPid
            owners      = @($listenerOwners)
            foreign     = @($foreign)
        }
        Stop-Campaign -Message ("channel port $($script:ChannelPort) is owned by process(es) outside " +
            "the campaign tree: $($foreign -join ', ')") -Code 48
    }
    Write-Evidence -CampaignRoot $layout.Root -Stage 'pairing-verification' -Status 'channel-not-sustained' -Data @{
        electronPid  = $electronPid
        samples      = $sustained.Samples
        failures     = $sustained.Failures
        firstFailure = $sustained.FirstFailure
        elapsedSec   = $sustained.ElapsedSeconds
        listenerSeen = ($listenerOwners.Count -gt 0)
    }
    Stop-Campaign -Message ("transport readiness did not hold for $($sustained.Samples) samples " +
        "($($sustained.Failures) failed; first: $($sustained.FirstFailure))") -Code 47
}

Write-Evidence -CampaignRoot $layout.Root -Stage 'pairing-verification' -Status 'channel-sustained' -Data @{
    electronPid    = $electronPid
    samples        = $sustained.Samples
    failures       = $sustained.Failures
    elapsedSec     = $sustained.ElapsedSeconds
    listenerOwners = @($listenerOwners)
    tree           = @($ownedTree)
    authenticated  = $false
    scope          = 'a WebSocket upgrade completed; client authentication was not observed by this stage'
}
Write-Observed "listener owners  $($listenerOwners -join ', ')"
Write-Pass "transport readiness held for $($sustained.ElapsedSeconds) s across $($sustained.Samples) samples"

# --------------------------------------------------------------------------
# 7. What this stage did not do
# --------------------------------------------------------------------------
Write-Banner 'Checkpoint 3 complete: transport readiness verified'

Write-Host ''
Write-Host '  Verified against the EXISTING session:' -ForegroundColor Green
Write-Host '    * the recorded process is alive and identity-revalidated' -ForegroundColor Green
Write-Host '    * campaign storage is contained and separate from ordinary storage' -ForegroundColor Green
Write-Host '    * the ordinary storage baseline and workspace baseline still reproduce' -ForegroundColor Green
Write-Host '    * the channel listener is owned by the campaign tree and answers' -ForegroundColor Green
Write-Host ''
Write-Host '  NOT established by this stage:' -ForegroundColor Yellow
Write-Host '    * client authentication. No pairing key is held or requested here.' -ForegroundColor Yellow
Write-Host '    * extension-host integration. That needs the installed VSIX in VS Code.' -ForegroundColor Yellow
Write-Host ''
Write-Host '  No process was started, no storage was created, and no evidence' -ForegroundColor Gray
Write-Host '  baseline was rewritten by this stage.' -ForegroundColor Gray
Write-Host ''
Write-Host '  Next: connect the isolated VS Code, then tear down with' -ForegroundColor Gray
Write-Host "    Stop-IsolatedSession.ps1 -CampaignRoot $($layout.Root)" -ForegroundColor Gray
Write-Host ''

exit 0
