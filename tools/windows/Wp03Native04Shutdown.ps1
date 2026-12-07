# Native-04 shutdown uses only the verified session and accepted window closes.
Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'

function Get-Native04ShutdownMethod {
    param($Record, $Startup, [string]$LaunchSha, [DateTimeOffset]$CloseAt,
        [bool]$WasAbsent, [bool]$TimedOut, [bool]$Accepted, $ExitCodes, $ExitTimes, [bool]$ExternalForce = $false,
        [DateTimeOffset]$VSCodeCloseAt = $CloseAt)

    if ($ExternalForce) { return 'externally-forced' }
    if ($null -eq $Record) {
        if ($WasAbsent) { return 'already-absent' }
        if ($TimedOut) { return 'graceful-timeout' }
        foreach ($role in $ExitCodes.Keys) {
            $requestedAt = if ($role -ceq 'vscode') { $VSCodeCloseAt } else { $CloseAt }
            if ($ExitCodes[$role] -ne 0 -or $ExitTimes[$role] -lt $requestedAt) { return 'unexpected-exit' }
        }
        return 'unknown-termination'
    }
    try {
        Assert-Wp03ObjectFields $Record 'Backend exit' @('schema', 'launchContractSha256', 'desktopPid', 'backendPid', 'backendRuntimePid',
            'backendInstance', 'quitAt', 'readyAtQuit', 'stopCompleted', 'shutdownAcknowledged', 'method', 'observedMethod',
            'exitObserved', 'exitCode', 'signal', 'at')
        Assert-Native04SessionBinding $Record $Startup $LaunchSha
        if ($Record.schema -cne 'wp03-backend-exit/1') { return 'stale-session' }
        $quitAt = ConvertFrom-Native04Utc $Record.quitAt
        if ($quitAt -lt (ConvertFrom-Native04Utc $Startup.at) -or $quitAt -gt [DateTimeOffset]::UtcNow) { return 'stale-session' }
    } catch { return 'stale-session' }
    if ($Record.method -ceq 'internal_fallback_kill' -and $Record.observedMethod -ceq 'internal_fallback_kill') { return 'internal-fallback' }
    if ($WasAbsent -or $Record.method -ceq 'already_absent') { return 'already-absent' }
    if ($quitAt.ToUnixTimeMilliseconds() -lt $CloseAt.ToUnixTimeMilliseconds()) { return 'unexpected-exit' }
    if ($TimedOut) { return 'graceful-timeout' }
    if ($Record.exitObserved -is [bool] -and $Record.exitObserved -and ($Record.signal -or ($null -ne $Record.exitCode -and $Record.exitCode -ne 0))) {
        return 'unexpected-exit'
    }
    if (-not $Accepted -or $Record.method -cne 'normal_exit' -or $Record.observedMethod -cne 'normal_exit' -or
        $Record.readyAtQuit -isnot [bool] -or -not $Record.readyAtQuit -or $Record.stopCompleted -isnot [bool] -or -not $Record.stopCompleted -or
        $Record.shutdownAcknowledged -isnot [bool] -or -not $Record.shutdownAcknowledged -or $Record.exitObserved -isnot [bool] -or -not $Record.exitObserved -or
        $Record.exitCode -isnot [int] -or $Record.exitCode -ne 0 -or $null -ne $Record.signal) { return 'unknown-termination' }
    foreach ($role in @('electron', 'backend', 'runtime') + @($ExitCodes.Keys | Where-Object { $_ -eq 'vscode' })) {
        if ($ExitCodes[$role] -isnot [int] -or $ExitCodes[$role] -ne 0) { return 'unexpected-exit' }
        $requestedAt = if ($role -ceq 'vscode') { $VSCodeCloseAt } else { $CloseAt }
        if ($ExitTimes[$role] -isnot [DateTimeOffset] -or $ExitTimes[$role] -lt $requestedAt) { return 'unexpected-exit' }
    }
    try {
        $exitedAt = ConvertFrom-Native04Utc $Record.at
        if ($exitedAt -lt $quitAt -or $exitedAt.ToUnixTimeMilliseconds() -lt $ExitTimes.backend.ToUnixTimeMilliseconds() -or
            $exitedAt -gt $ExitTimes.electron -or $ExitTimes.runtime -gt $ExitTimes.backend) { return 'unexpected-exit' }
    } catch { return 'unknown-termination' }
    return 'normal-exit'
}

function Open-Native04TrackedProcess {
    param($Identity)

    if (-not (Test-Native04Pid $Identity.processId)) { throw 'Missing Native-04 process identity.' }
    $process = Get-Process -Id $Identity.processId -ErrorAction SilentlyContinue
    if ($null -eq $process) { return $null }
    try {
        # Keep the opened handle through wait and ExitCode; a later lookup by
        # numeric PID cannot replace the process used for the proof.
        $null = $process.Handle
        if (-not (Test-ProcessIdentity -Identity $Identity -ProcessId $Identity.processId -Process $process)) {
            throw "Native-04 identity was refused for PID $($Identity.processId)."
        }
        return $process
    } catch { $process.Dispose(); throw }
}

function Get-Native04InstallJournal {
    param($Evidence)

    $journal = [ordered]@{}
    foreach ($name in @('install-attempt', 'install-process', 'install-result', 'list-attempt', 'list-process', 'list-result')) {
        $path = $Evidence["vscode-$name"]
        $kind = Get-Wp03PathKind $path
        if ($kind -eq 'directory') { throw "Unexpected directory at Native-04 CLI evidence path: $path" }
        $journal[$name] = if ($kind -eq 'file') { (Read-Wp03HashedText -Path $path -Label 'CLI evidence' -MaxBytes 1MB).Sha256 } else { $null }
    }
    return $journal
}

function Wait-Native04FailedInstall {
    param($Layout, $Paths, $Evidence, $Binding, $Cli, [string]$JournalSha, [int]$TimeoutSeconds,
        $Watch = [Diagnostics.Stopwatch]::StartNew())

    $journal = Get-Native04InstallJournal $Evidence
    if (-not (Test-Wp03HexDigest $JournalSha) -or (Get-StringSha256 -Text (ConvertTo-Json -InputObject $journal -Compress)) -ne $JournalSha) {
        throw 'Provide the independently reviewed Native-04 CLI journal digest before failed-install cleanup.'
    }
    $history = @(Read-Native04InstallHistory $Evidence $Binding $journal['install-attempt'] $journal['install-process'] `
        $journal['install-result'] $journal['list-attempt'] $journal['list-process'] $journal['list-result'])
    $observed = [ordered]@{}
    foreach ($record in $history) {
        Assert-Native04Offline
        $expected = Get-Native04CodeArguments $Layout $Paths $Cli $record.Phase
        if ((ConvertTo-Native04Arguments $record.Arguments) -cne (ConvertTo-Native04Arguments $expected)) {
            throw 'Incomplete CLI record does not name the exact isolated arguments.'
        }
        $id = $record.Identity.processId
        $target = Open-Native04TrackedProcess $record.Identity
        if ($null -eq $target) {
            $observed[$record.Phase] = [ordered]@{ pid = $id; status = 'absent-at-recovery'; exit = $null }
            if ($null -ne $record.Result) { $observed[$record.Phase].exit = $record.Result.observedExit }
            continue
        }
        try {
            if ($null -ne $record.Result -and $null -ne $record.Result.observedExit) { throw 'Reviewed CLI exit conflicts with a live process.' }
            Assert-Native04ProcessCommand $record.Identity $id $Binding.executable $Binding.executableSha256 $record.Arguments -Process $target
            $descendants = @(Get-ProcessTree $id -RequireObservation)
            do {
                Assert-Native04Offline
                $remaining = $TimeoutSeconds * 1000 - $Watch.ElapsedMilliseconds
                if ($remaining -le 0) {
                    throw 'VS Code CLI is still live after the recovery deadline; no process was signalled.'
                }
            } until ($target.WaitForExit([Math]::Min($remaining, 50)))
            foreach ($child in $descendants) {
                if ($null -ne (Get-Process -Id $child -ErrorAction SilentlyContinue)) { throw 'A previously observed CLI descendant remains or its PID was reused.' }
            }
            $exit = Get-Native04ObservedExit $target
            if ($null -eq $exit) { throw 'The held CLI handle did not establish exit.' }
            $observed[$record.Phase] = [ordered]@{ pid = $id; status = 'exit-observed'; exit = $exit }
        } finally { $target.Dispose() }
    }
    Assert-Native04CodeIdle
    Assert-Native04NoListener
    Assert-Native04Offline
    if ((Get-StringSha256 -Text (ConvertTo-Json -InputObject (Get-Native04InstallJournal $Evidence) -Compress)) -ne $JournalSha) {
        throw 'CLI journal changed during recovery.'
    }
    return $observed
}

function Read-Native04IncompleteDesktop {
    param($Layout, $Paths, $Evidence, [string]$Repo, [string]$Candidate, [string]$PreparationSha,
        [string]$LaunchSha, [string]$EnvironmentSha, [string]$WindowsUserSid, [string]$ProcessSha)

    if (-not (Test-Wp03HexDigest $ProcessSha)) { throw 'Incomplete startup requires an independently reviewed desktop-process.json digest.' }
    foreach ($key in @($Evidence.Keys | Where-Object { $_ -like 'vscode-*' -or $_ -eq 'metadata-ack' })) {
        if ((Get-Wp03PathKind $Evidence[$key]) -ne 'absent') { throw 'Cannot use incomplete-startup recovery after a VS Code stage.' }
    }
    $created = Read-Wp03JsonEvidence -Path $Evidence['desktop-process'] -Label 'Incomplete desktop identity' -ExpectedSha256 $ProcessSha
    if (-not (Test-Wp03HexDigest $created.attemptSha256)) { throw 'Incomplete startup has no reviewed attempt identity.' }
    $attempt = Read-Wp03JsonEvidence -Path $Evidence['desktop-attempt'] -Label 'Desktop attempt' -ExpectedSha256 $created.attemptSha256
    $contract = Read-Wp03JsonEvidence -Path $Paths.LaunchContract -Label 'Launch contract' -ExpectedSha256 $LaunchSha
    $executable = Join-Path $Repo 'apps\desktop\node_modules\electron\dist\electron.exe'
    $arguments = @('apps\desktop', "--user-data-dir=$($Layout.Electron)")
    $identity = $created.process
    if ($attempt.schema -cne 'wp03-desktop-attempt/2' -or $attempt.candidateCommit -ne $Candidate -or
        $attempt.preparationSha256 -ne $PreparationSha -or $attempt.environmentSha256 -ne $EnvironmentSha -or
        $attempt.windowsUserSid -cne $WindowsUserSid -or $created.schema -cne 'wp03-desktop-process/1' -or
        $created.launchContractSha256 -ne $LaunchSha -or $contract.electron -ne $executable -or
        (ConvertTo-Native04Arguments $contract.electronArgs) -cne (ConvertTo-Native04Arguments $arguments) -or
        (ConvertTo-Native04Arguments $created.arguments) -cne (ConvertTo-Native04Arguments $arguments) -or
        -not (Test-Native04Pid $identity.processId) -or -not (Test-Native04Pid $identity.parentProcessId) -or
        $identity.startTimeTicks -isnot [long] -or $identity.startTimeTicks -lt (ConvertFrom-Native04Utc $attempt.at).UtcDateTime.Ticks -or
        $identity.startTimeTicks -gt [DateTime]::UtcNow.Ticks -or
        $identity.executablePath -ne $executable -or $identity.executableSha256 -ne $attempt.electronSha256) {
        throw 'Incomplete desktop identity does not bind the reviewed launch and environment.'
    }
    Assert-Native04Digest $executable $attempt.electronSha256
    return [pscustomobject]@{
        Startup = $null; Session = [pscustomobject]@{ electronIdentity = $identity; processTree = @() }
        Verification = $attempt; Arguments = $arguments; AttemptSha256 = $created.attemptSha256
    }
}

function Invoke-Native04Stop {
    param($Layout, [string]$Repo, [string]$Candidate, [string]$PreparationSha, [string]$LaunchSha, [string]$DesktopSha,
        [string]$InstallSha, [string]$GuiSha, [string]$GuiProcessSha, [string]$MetadataSha, [int]$TimeoutSeconds,
        [string]$ReviewPath, [string]$EnvironmentSha, [string]$DesktopProcessSha, [string]$InstallJournalSha, [switch]$IncompleteAttempt)

    Assert-Wp03OutsideUserProfile $Layout.Root
    $null = Test-CampaignPathBudget $Layout.Root
    $paths = Get-VSCodeCampaignPaths $Layout
    $evidence = Get-Native04EvidencePaths $Layout
    if ((Get-Wp03PathKind $paths.Retired) -ne 'absent') { throw 'Native-04 refuses a retired campaign.' }
    if (-not (Test-Wp03HexDigest $Candidate -Length 40) -or -not (Test-Wp03HexDigest $PreparationSha) -or
        -not (Test-Wp03HexDigest $LaunchSha)) { throw 'Native-04 shutdown requires reviewed candidate, preparation and launch pins.' }
    $mutex = Enter-Native04Operation $Layout.Root
    $processes = [ordered]@{}
    try {
        $windowsUserSid = Assert-Native04Environment $ReviewPath $EnvironmentSha $Layout.Root $Candidate
        if ((Get-Wp03PathKind $paths.Retired) -ne 'absent' -or (Get-Wp03PathKind $evidence['native04-stop-attempt']) -ne 'absent' -or
            (Get-Wp03PathKind $evidence['native04-stop']) -ne 'absent') { throw 'This Native-04 shutdown is retired or already attempted.' }
        $null = Test-CampaignPathBudget $Layout.Root
        if ((Invoke-Checked -FilePath 'git' -Arguments @('-C', $Repo, 'rev-parse', 'HEAD')).Trim() -ne $Candidate -or
            (Invoke-Checked -FilePath 'git' -Arguments @('--no-optional-locks', '-c', 'core.fsmonitor=false', '-C', $Repo, 'status', '--porcelain')).Trim()) {
            throw 'Native-04 shutdown must run from the exact clean candidate.'
        }
        $earlyStartup = (-not $DesktopSha -and $IncompleteAttempt -and (Get-Wp03PathKind $evidence['desktop-verified']) -eq 'absent')
        $desktopUnverified = $false
        if ($earlyStartup) {
            $desktopUnverified = -not $DesktopProcessSha -and (Get-Wp03PathKind $evidence['desktop-process']) -eq 'absent'
            $desktop = $null
            if (-not $desktopUnverified) {
                $desktop = Read-Native04IncompleteDesktop $Layout $paths $evidence $Repo $Candidate $PreparationSha $LaunchSha `
                    $EnvironmentSha $windowsUserSid $DesktopProcessSha
            } else { Assert-Native04Digest $paths.LaunchContract $LaunchSha }
        } else {
            if ($DesktopProcessSha) { throw 'Use the verified desktop receipt when available.' }
            $desktop = Read-Native04Startup $Layout $evidence $Candidate $PreparationSha $LaunchSha $DesktopSha $EnvironmentSha -AllowAbsent
        }
        $prep = Read-Wp03JsonEvidence -Path $paths.Preparation -Label 'Preparation' -ExpectedSha256 $PreparationSha
        if ($prep.schema -cne 'wp03-vscode-prep/2' -or $prep.nonOperationalTestFixture -isnot [bool] -or $prep.nonOperationalTestFixture -or
            $prep.root -ne $Layout.Root -or $prep.preparedRecord.candidateCommit -ne $Candidate) { throw 'Native-04 shutdown refuses this preparation.' }
        $binding = [ordered]@{
            preparationSha256 = $PreparationSha; settingsSha256 = $prep.settingsSha256; vsixSha256 = $prep.vsix.sha256
            artifactsSha256 = $prep.preparedRecord.sha256; candidateCommit = $Candidate; launchContractSha256 = $LaunchSha
        }
        $inventory = $null
        $install = $null
        $journal = $null
        $incompleteInstall = $null
        $partialInventory = $null
        $partialInstall = ($IncompleteAttempt -and (Get-Wp03PathKind $evidence['vscode-install']) -eq 'absent' -and
            @($evidence.Keys | Where-Object { ($_ -like 'vscode-install-*' -or $_ -like 'vscode-list-*') -and
                (Get-Wp03PathKind $evidence[$_]) -ne 'absent' }).Count -gt 0)
        if ($partialInstall) {
            if ($InstallSha -or $GuiSha -or $GuiProcessSha -or $MetadataSha -or
                @($evidence.Keys | Where-Object { ($_ -like 'vscode-gui*' -or $_ -in @('metadata-ack', 'vscode-metadata', 'vscode-pairing-authorized')) -and
                    (Get-Wp03PathKind $evidence[$_]) -ne 'absent' }).Count) {
                throw 'Incomplete install cannot have a later install, GUI or metadata checkpoint.'
            }
            $journal = Get-Native04InstallJournal $evidence
            if (-not (Test-Wp03HexDigest $InstallJournalSha) -or
                (Get-StringSha256 -Text (ConvertTo-Json -InputObject $journal -Compress)) -ne $InstallJournalSha) {
                throw 'Provide the independently reviewed Native-04 CLI journal digest before failed-install cleanup.'
            }
        } elseif ($InstallJournalSha) { throw 'A CLI journal pin is permitted only for an incomplete install.' }
        if ($earlyStartup -and ($partialInstall -or $InstallSha -or $GuiSha -or $GuiProcessSha -or $MetadataSha)) {
            throw 'Incomplete desktop startup cannot be used to recover a later stage.'
        }
        if ($InstallSha -or $GuiSha -or $GuiProcessSha -or -not $IncompleteAttempt -or
            (Get-Wp03PathKind $evidence['vscode-install']) -ne 'absent') {
            if (-not (Test-Wp03HexDigest $InstallSha)) { throw 'Native-04 shutdown requires the reviewed install receipt.' }
            $install = Read-Wp03JsonEvidence -Path $evidence['vscode-install'] -Label 'Install receipt' -ExpectedSha256 $InstallSha
            $cli = Resolve-VSCodeCliEntryPoint $prep.vscode.executable
            $code = Get-Native04CodeIdentity $cli $install.binding.cliProcessSha256 $install.binding.guiSourcesSha256
            $binding = Get-Native04Binding $prep $Candidate $PreparationSha $DesktopSha $desktop.Startup $Layout $paths $code $EnvironmentSha $windowsUserSid
            $inventory = Read-Wp03GeneratedInventory -Path (Join-Path $Repo $script:GeneratedVSixInventory) -ExpectedSha256 $binding.inventoryFileSha256
            $install = Read-Native04InstallReceipt $Layout $paths $evidence $binding $inventory $InstallSha
        }
        $gui = $null
        $guiRecord = $null
        $guiUnverified = $false
        if ($GuiSha -and $GuiProcessSha) { throw 'Review either the complete GUI receipt or the incomplete GUI process record.' }
        if ($GuiSha -or -not $IncompleteAttempt) {
            $gui = Read-Native04GuiReceipt $Layout $paths $evidence $binding $cli $GuiSha $InstallSha -AllowAbsent
            Assert-Native04SessionBinding $gui $desktop.Startup $LaunchSha
            $guiRecord = Read-Wp03JsonEvidence -Path $evidence['vscode-gui-process'] -Label 'Isolated VS Code identity' -ExpectedSha256 $gui.processSha256
        } elseif ($GuiProcessSha) {
            $guiLaunch = Read-Native04GuiProcess $Layout $paths $evidence $binding $cli $GuiProcessSha $InstallSha -AllowAbsent
            $guiRecord = $guiLaunch.ProcessRecord
        } elseif ((Get-Wp03PathKind $evidence['vscode-gui-process']) -ne 'absent' -or (Get-Wp03PathKind $evidence['vscode-gui']) -ne 'absent') {
            throw 'A GUI attempt exists; provide the reviewed GUI receipt or incomplete GUI process pin.'
        } else {
            $guiUnverified = (Get-Wp03PathKind $evidence['vscode-gui-attempt']) -ne 'absent' -or
                (Get-Wp03PathKind $evidence['vscode-gui-failure']) -ne 'absent'
        }
        $metadata = $null
        if ($MetadataSha -or -not $IncompleteAttempt) {
            if (-not (Test-Wp03HexDigest $MetadataSha) -or -not $GuiSha) { throw 'Native-04 shutdown requires the reviewed GUI and metadata receipts.' }
            $metadata = Read-Wp03JsonEvidence -Path $evidence['vscode-metadata'] -Label 'Metadata receipt' -ExpectedSha256 $MetadataSha
            Assert-Native04Binding $metadata.binding $binding
            if ($metadata.schema -cne 'wp03-vscode-metadata/1' -or $metadata.status -cne 'authenticated-metadata' -or
                $metadata.guiReceiptSha256 -ne $GuiSha -or $metadata.listenerPid -ne $desktop.Startup.backendRuntimePid -or
                $metadata.source -isnot [bool] -or $metadata.source -or $metadata.diagnostics -isnot [bool] -or $metadata.diagnostics) {
                throw 'Native-04 shutdown received a different metadata exchange.'
            }
            Assert-Native04Digest $evidence['metadata-ack'] $metadata.acknowledgementSha256
            Assert-Native04Digest $evidence['vscode-pairing-authorized'] $metadata.authorizationSha256
        }

        $snapshot = [ordered]@{}
        $immutable = @($paths.Preparation, $paths.Artifacts, $paths.LaunchContract, $paths.Session, (Join-Path $Layout.Evidence 'artifact-identity.json')) +
            @($evidence.Values | Where-Object { $_ -notin @($evidence['backend-exit'], $evidence['native04-stop-attempt'], $evidence['native04-stop']) })
        foreach ($path in $immutable) {
            $kind = Get-Wp03PathKind $path
            if ($kind -eq 'directory') { throw "Unexpected directory at Native-04 evidence path: $path" }
            $snapshot[$path] = if ($kind -eq 'file') { (Read-Wp03HashedText -Path $path -Label 'Shutdown evidence' -MaxBytes 8MB).Sha256 } else { $null }
        }
        $pins = [ordered]@{}
        $pins[$paths.Preparation] = $PreparationSha
        $pins[$paths.LaunchContract] = $LaunchSha
        $pins[$evidence['desktop-verified']] = $DesktopSha
        $pins[$evidence['vscode-install']] = $InstallSha
        $pins[$evidence['vscode-gui']] = $GuiSha
        $pins[$evidence['vscode-metadata']] = $MetadataSha
        $pins[$evidence['desktop-process']] = $DesktopProcessSha
        $pins[$evidence['vscode-gui-process']] = $GuiProcessSha
        if (-not $earlyStartup) {
            $pins[$paths.Session] = $desktop.Verification.sessionSha256
            $pins[$evidence['desktop-startup']] = $desktop.Verification.startupSha256
            $pins[$evidence['desktop-attempt']] = $desktop.Verification.desktopAttemptSha256
            $pins[$evidence['desktop-process']] = $desktop.Verification.desktopProcessSha256
            $pins[(Join-Path $Layout.Evidence 'artifact-identity.json')] = $desktop.Verification.artifactIdentitySha256
            if ($snapshot[$evidence['desktop-failure']]) { throw 'A desktop failure appeared after verification.' }
        } elseif (-not $desktopUnverified) {
            $pins[$evidence['desktop-attempt']] = $desktop.AttemptSha256
        }
        if ($null -ne $install) {
            $pins[$evidence['vscode-install-attempt']] = $install.attemptSha256
            $pins[$evidence['vscode-install-process']] = $install.installProcessSha256
            $pins[$evidence['vscode-install-result']] = $install.installResultSha256
            $pins[$evidence['vscode-list-attempt']] = $install.listAttemptSha256
            $pins[$evidence['vscode-list-process']] = $install.listProcessSha256
            $pins[$evidence['vscode-list-result']] = $install.listResultSha256
        }
        if ($null -ne $journal) {
            foreach ($name in $journal.Keys) {
                if ($journal[$name] -ne $snapshot[$evidence["vscode-$name"]]) { throw 'CLI journal changed before shutdown.' }
            }
        }
        if ($null -ne $guiRecord) { $pins[$evidence['vscode-gui-attempt']] = $guiRecord.attemptSha256 }
        if ($null -ne $gui) {
            $pins[$evidence['vscode-gui-process']] = $gui.processSha256
            if ($snapshot[$evidence['vscode-gui-failure']]) { throw 'A GUI failure appeared after verification.' }
        }
        if ($null -ne $metadata) {
            $pins[$evidence['metadata-ack']] = $metadata.acknowledgementSha256
            $pins[$evidence['vscode-pairing-authorized']] = $metadata.authorizationSha256
        }
        foreach ($path in $pins.Keys) {
            if ($pins[$path] -and $pins[$path] -ne $snapshot[$path]) { throw "Reviewed evidence changed before shutdown: $path" }
        }
        Write-Native04Record $evidence['native04-stop-attempt'] ([ordered]@{
            schema = 'wp03-native04-stop-attempt/1'; candidateCommit = $Candidate; launchContractSha256 = $LaunchSha
            environmentSha256 = $EnvironmentSha; desktopProcessSha256 = $DesktopProcessSha; installJournalSha256 = $InstallJournalSha
            desktopVerificationSha256 = $DesktopSha; installReceiptSha256 = $InstallSha; guiReceiptSha256 = $GuiSha
            guiProcessSha256 = $GuiProcessSha; metadataReceiptSha256 = $MetadataSha; incomplete = [bool]$IncompleteAttempt
            immutable = $snapshot; at = [DateTime]::UtcNow.ToString('o'); timeoutSeconds = $TimeoutSeconds; gracefulOnly = $true
        })
        $attemptSha = Get-Sha256 $evidence['native04-stop-attempt']

        $identities = [ordered]@{}
        if (-not $desktopUnverified) { $identities.electron = $desktop.Session.electronIdentity }
        if (-not $earlyStartup) {
            $identities.backend = $desktop.Verification.backendIdentity
            $identities.runtime = $desktop.Verification.backendRuntimeIdentity
        }
        if ($null -ne $guiRecord) { $identities.vscode = $guiRecord.process }
        $roots = @()
        if ($identities.Contains('electron')) { $roots += $identities.electron.processId }
        if ($identities.Contains('vscode')) { $roots += $identities.vscode.processId }
        $observed = [System.Collections.Generic.HashSet[int]]::new()
        foreach ($id in @($identities.Values | ForEach-Object { $_.processId })) { [void]$observed.Add($id) }
        if (-not $desktopUnverified) { foreach ($id in @($desktop.Session.processTree)) { [void]$observed.Add($id) } }
        if ($null -ne $metadata) { [void]$observed.Add($metadata.peer.processId) }

        $codes = [ordered]@{}
        $times = [ordered]@{}
        $close = [ordered]@{}
        $closeAt = [ordered]@{ electron = [DateTimeOffset]::MaxValue; vscode = [DateTimeOffset]::MaxValue }
        $absent = $false
        $timedOut = $false
        $failure = $null
        $listenerVerified = $false
        $preexistingExit = $false
        $deadline = [Diagnostics.Stopwatch]::StartNew()
        try {
            if ($desktopUnverified -or $guiUnverified) { throw 'Missing reviewed process identity; no window close was requested.' }
            $null = Assert-Native04Preserved $Layout $paths $prep $binding $Repo $desktop.Verification -AllowMissingDatabase:$earlyStartup
            if ($partialInstall) {
                $attempt = Read-Wp03JsonEvidence -Path $evidence['vscode-install-attempt'] -Label 'Install attempt' -ExpectedSha256 $journal['install-attempt']
                $cli = Resolve-VSCodeCliEntryPoint $prep.vscode.executable
                $code = Get-Native04CodeIdentity $cli $attempt.binding.cliProcessSha256 $attempt.binding.guiSourcesSha256
                $cliBinding = Get-Native04Binding $prep $Candidate $PreparationSha $DesktopSha $desktop.Startup $Layout $paths $code $EnvironmentSha $windowsUserSid
                $incompleteInstall = Wait-Native04FailedInstall $Layout $paths $evidence $cliBinding $cli $InstallJournalSha $TimeoutSeconds $deadline
                $partialInventory = Get-VSCodeWorkspaceState -Path $Layout.VSCodeExt -ExtensionInventory
            }
            $preexistingExit = (Get-Wp03PathKind $evidence['backend-exit']) -ne 'absent'
            $listenersBefore = @(Get-Native04TcpConnections $script:ChannelPort | Where-Object { $_.LocalPort -eq $script:ChannelPort -and $_.State -eq 2 })
            $listenerVerified = (-not $earlyStartup -and $listenersBefore.Count -eq 1 -and $listenersBefore[0].LocalAddress -eq '127.0.0.1' -and
                $listenersBefore[0].OwningProcess -eq $desktop.Startup.backendRuntimePid)
            if ($listenersBefore.Count -and -not $listenerVerified) { throw 'Native-04 listener ownership is unverified; no window close was requested.' }
            foreach ($role in $identities.Keys) {
                $processes[$role] = Open-Native04TrackedProcess $identities[$role]
                if ($null -eq $processes[$role]) { $absent = $true }
            }
            if ($earlyStartup -and $null -ne $processes.electron) {
                $identity = $identities.electron
                Assert-Native04ProcessCommand $identity $identity.processId $identity.executablePath $identity.executableSha256 $desktop.Arguments -Process $processes.electron
            }
            if ($null -ne $guiRecord -and $null -ne $processes.vscode) {
                Assert-Native04ProcessCommand $guiRecord.process $guiRecord.processId $cli.VSCodeExe $binding.executableSha256 `
                    $guiRecord.arguments -Process $processes.vscode
            }
            foreach ($rootId in $roots) {
                foreach ($id in @(Get-ProcessTree -RootId $rootId -RequireObservation)) { [void]$observed.Add($id) }
            }
            Assert-Native04Offline
            foreach ($role in @('electron', 'vscode')) {
                if (-not $processes.Contains($role) -or $null -eq $processes[$role]) { continue }
                $target = $processes[$role]
                if ($target.HasExited) { continue }
                if (-not (Test-ProcessIdentity -Identity $identities[$role] -ProcessId $target.Id -Process $target)) {
                    if ($target.HasExited) { continue }
                    throw "Native-04 $role process identity changed before close."
                }
                Assert-Native04Digest $ReviewPath $EnvironmentSha
                Assert-Native04Offline
                if ($deadline.Elapsed.TotalSeconds -ge $TimeoutSeconds) { $timedOut = $true; break }
                $closeAt[$role] = [DateTimeOffset]::UtcNow
                $close[$role] = [bool]$target.CloseMainWindow()
            }
            do {
                Assert-Native04Offline
                $live = @($processes.Values | Where-Object { $null -ne $_ -and -not $_.HasExited })
                $remaining = $TimeoutSeconds * 1000 - $deadline.ElapsedMilliseconds
                if ($remaining -le 0) { $timedOut = $true; break }
                if ($live.Count) { Start-Sleep -Milliseconds ([Math]::Min($remaining, 100)) }
            } while ($live.Count)
        } catch {
            $failure = $_.Exception.Message
            if ($deadline.Elapsed.TotalSeconds -ge $TimeoutSeconds) { $timedOut = $true }
        }

        $survivors = @()
        $owners = @()
        $observedAbsent = $false
        $containmentOk = $false
        $exitSha = $null
        $exitRecord = $null
        $checks = [ordered]@{ processes = $null; listener = $null; preservation = $null; backend = $null }
        try {
            foreach ($role in $processes.Keys) {
                $exit = Get-Native04ObservedExit $processes[$role]
                if ($null -ne $exit) {
                    $codes[$role] = $exit.code
                    $times[$role] = ConvertFrom-Native04Utc $exit.at
                }
            }
            foreach ($rootId in $roots) {
                foreach ($id in @(Get-ProcessTree -RootId $rootId -RequireObservation)) { [void]$observed.Add($id) }
            }
            $survivors = @($observed | Where-Object { $null -ne (Get-Process -Id $_ -ErrorAction SilentlyContinue) })
            Assert-Native04CodeIdle
            Assert-Native04DesktopIdle
            $observedAbsent = (-not ($desktopUnverified -or $guiUnverified -or ($partialInstall -and $null -eq $incompleteInstall)) -and
                $survivors.Count -eq 0)
        } catch { $checks.processes = $_.Exception.Message }
        try {
            $owners = @(Get-Native04TcpConnections $script:ChannelPort | Where-Object { $_.LocalPort -eq $script:ChannelPort -and $_.State -eq 2 } |
                ForEach-Object { $_.OwningProcess })
        } catch { $checks.listener = $_.Exception.Message }
        try {
            if ((Get-Wp03PathKind $evidence['backend-exit']) -eq 'file') {
                $exitSha = Get-Sha256 $evidence['backend-exit']
                $exitRecord = Read-Wp03JsonEvidence -Path $evidence['backend-exit'] -Label 'Backend exit' -ExpectedSha256 $exitSha
            }
        } catch { $checks.backend = $_.Exception.Message }
        try {
            $null = Test-CampaignPathBudget $Layout.Root
            Assert-Native04Offline
            Assert-Native04Digest $ReviewPath $EnvironmentSha
            if ($desktopUnverified) { throw 'Desktop storage baseline is unverified without the process journal.' }
            if ($partialInstall -and $null -eq $partialInventory) {
                # A timed-out wait still leaves bounded partial-install evidence.
                $partialInventory = Get-VSCodeWorkspaceState -Path $Layout.VSCodeExt -ExtensionInventory
            }
            $null = Assert-Native04Preserved $Layout $paths $prep $binding $Repo $desktop.Verification -AllowMissingDatabase:$earlyStartup
            if ($null -ne $inventory) { $null = Read-Native04InstallReceipt $Layout $paths $evidence $binding $inventory $InstallSha }
            if ($null -ne $partialInventory -and (ConvertTo-Json -InputObject (Get-VSCodeWorkspaceState -Path $Layout.VSCodeExt -ExtensionInventory) -Depth 8 -Compress) -cne
                (ConvertTo-Json -InputObject $partialInventory -Depth 8 -Compress)) { throw 'Incomplete extension inventory changed during cleanup.' }
            foreach ($path in $snapshot.Keys) {
                if ($snapshot[$path]) { Assert-Native04Digest $path $snapshot[$path] }
                elseif ((Get-Wp03PathKind $path) -ne 'absent') { throw "Evidence appeared during shutdown: $path" }
            }
            Assert-Native04Digest $evidence['native04-stop-attempt'] $attemptSha
            if ($exitSha) { Assert-Native04Digest $evidence['backend-exit'] $exitSha }
            $containmentOk = $true
        } catch { $checks.preservation = $_.Exception.Message }
        $accepted = ($close.Count -eq $roots.Count -and $close.Values -notcontains $false)
        $method = if ($earlyStartup) { 'startup-incomplete' } else {
            Get-Native04ShutdownMethod $exitRecord $desktop.Startup $LaunchSha $closeAt.electron $absent $timedOut $accepted $codes $times `
                -VSCodeCloseAt $closeAt.vscode
        }
        if ($checks.backend -or ($method -eq 'normal-exit' -and ($preexistingExit -or ($null -ne $metadata -and -not $listenerVerified)))) {
            $method = 'unknown-termination'
        }
        if ($failure -and $close.Count -eq 0 -and $containmentOk -and -not $earlyStartup) { $method = 'stale-session' }
        $decision = $method
        if ($IncompleteAttempt -and $method -eq 'normal-exit') { $decision = 'incomplete-attempt' }
        $verdict = Get-ShutdownVerdict -GracefulRequested $accepted -GracefulSucceeded ($decision -ceq 'normal-exit') -ForcedTermination $false `
            -ObservedAbsent $observedAbsent -OwnerCount $owners.Count -ContainmentOk $containmentOk `
            -UnverifiedCount (@($checks.processes, $checks.listener | Where-Object { $_ }).Count) `
            -IdentityRefusalCount ([int][bool]$failure) -Native04Termination $decision
        $requests = [ordered]@{}
        foreach ($role in $close.Keys) { $requests[$role] = $closeAt[$role].UtcDateTime.ToString('o') }
        Write-Native04Record $evidence['native04-stop'] ([ordered]@{
            schema = 'wp03-native04-stop/1'; status = $verdict.Status; exitCode = $verdict.ExitCode; graceful = $verdict.Graceful
            attemptSha256 = $attemptSha; launchContractSha256 = $LaunchSha; backendExitSha256 = $exitSha
            backendInstance = if (-not $earlyStartup) { $desktop.Startup.backendInstance } else { $null }
            incompleteInstall = $incompleteInstall; partialExtensionInventory = $partialInventory
            termination = $method; timedOut = $timedOut; scriptUsedForcedTermination = $false; closeRequestedAt = $requests
            closeAccepted = $close; processExitCodes = $codes
            processExitTimes = $times; observedAbsent = $observedAbsent; survivors = $survivors
            listenerVerifiedBefore = $listenerVerified; listenerOwnersAfter = $owners
            containmentOk = $containmentOk; checks = $checks; refusal = $failure; at = [DateTime]::UtcNow.ToString('o')
        })
        Write-Host "Native-04 shutdown: $($verdict.Status) ($method); WP03-STOP-RECEIPT-SHA256=$(Get-Sha256 $evidence['native04-stop'])"
        return $verdict.ExitCode
    } finally {
        foreach ($target in $processes.Values) { if ($null -ne $target) { $target.Dispose() } }
        $mutex.ReleaseMutex()
        $mutex.Dispose()
    }
}
