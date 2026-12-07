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

function Invoke-Native04Stop {
    param($Layout, [string]$Repo, [string]$Candidate, [string]$PreparationSha, [string]$LaunchSha, [string]$DesktopSha,
        [string]$InstallSha, [string]$GuiSha, [string]$GuiProcessSha, [string]$MetadataSha, [int]$TimeoutSeconds, [switch]$IncompleteAttempt)

    Assert-Wp03OutsideUserProfile $Layout.Root
    $null = Test-CampaignPathBudget $Layout.Root
    $paths = Get-VSCodeCampaignPaths $Layout
    $evidence = Get-Native04EvidencePaths $Layout
    if ((Get-Wp03PathKind $paths.Retired) -ne 'absent') { throw 'Native-04 refuses a retired campaign.' }
    if (-not (Test-Wp03HexDigest $Candidate -Length 40) -or -not (Test-Wp03HexDigest $PreparationSha) -or
        -not (Test-Wp03HexDigest $LaunchSha) -or -not (Test-Wp03HexDigest $DesktopSha)) { throw 'Native-04 shutdown requires reviewed candidate, preparation, launch and desktop verification pins.' }
    if ((Invoke-Checked -FilePath 'git' -Arguments @('-C', $Repo, 'rev-parse', 'HEAD')).Trim() -ne $Candidate -or
        (Invoke-Checked -FilePath 'git' -Arguments @('--no-optional-locks', '-c', 'core.fsmonitor=false', '-C', $Repo, 'status', '--porcelain')).Trim()) {
        throw 'Native-04 shutdown must run from the exact clean candidate.'
    }

    $mutex = Enter-Native04Operation $Layout.Root
    $processes = [ordered]@{}
    try {
        $desktop = Read-Native04Startup $Layout $evidence $Candidate $PreparationSha $LaunchSha $DesktopSha -AllowAbsent
        $prep = Read-Wp03JsonEvidence -Path $paths.Preparation -Label 'Preparation' -ExpectedSha256 $PreparationSha
        if ($prep.schema -cne 'wp03-vscode-prep/2' -or $prep.nonOperationalTestFixture -isnot [bool] -or $prep.nonOperationalTestFixture -or
            $prep.root -ne $Layout.Root -or $prep.preparedRecord.candidateCommit -ne $Candidate) { throw 'Native-04 shutdown refuses this preparation.' }
        $binding = [ordered]@{
            preparationSha256 = $PreparationSha; settingsSha256 = $prep.settingsSha256; vsixSha256 = $prep.vsix.sha256
            artifactsSha256 = $prep.preparedRecord.sha256; candidateCommit = $Candidate; launchContractSha256 = $LaunchSha
        }
        $inventory = $null
        if ($InstallSha -or $GuiSha -or $GuiProcessSha -or -not $IncompleteAttempt -or
            (Get-Wp03PathKind $evidence['vscode-install']) -ne 'absent') {
            if (-not (Test-Wp03HexDigest $InstallSha)) { throw 'Native-04 shutdown requires the reviewed install receipt.' }
            $install = Read-Wp03JsonEvidence -Path $evidence['vscode-install'] -Label 'Install receipt' -ExpectedSha256 $InstallSha
            $cli = Resolve-VSCodeCliEntryPoint $prep.vscode.executable
            $code = Get-Native04CodeIdentity $cli $install.binding.cliProcessSha256 $install.binding.guiSourcesSha256
            $binding = Get-Native04Binding $prep $Candidate $PreparationSha $DesktopSha $desktop.Startup $Layout $paths $code
            $inventory = Read-Wp03GeneratedInventory -Path (Join-Path $Repo $script:GeneratedVSixInventory) -ExpectedSha256 $binding.inventoryFileSha256
            $null = Read-Native04InstallReceipt $Layout $paths $evidence $binding $inventory $InstallSha
        }
        $guiRecord = $null
        if ($GuiSha -and $GuiProcessSha) { throw 'Review either the complete GUI receipt or the incomplete GUI process record.' }
        if ($GuiSha -or -not $IncompleteAttempt) {
            $gui = Read-Native04GuiReceipt $Layout $paths $evidence $binding $cli $GuiSha $InstallSha -AllowAbsent
            Assert-Native04SessionBinding $gui $desktop.Startup $LaunchSha
            $guiRecord = Read-Wp03JsonEvidence -Path $evidence['vscode-gui-process'] -Label 'Isolated VS Code identity' -ExpectedSha256 $gui.processSha256
        } elseif ($GuiProcessSha) {
            $guiLaunch = Read-Native04GuiProcess $Layout $paths $evidence $binding $cli $GuiProcessSha $InstallSha -AllowAbsent
            $guiRecord = $guiLaunch.ProcessRecord
        } elseif ((Get-Wp03PathKind $evidence['vscode-gui-attempt']) -ne 'absent' -or
            (Get-Wp03PathKind $evidence['vscode-gui-process']) -ne 'absent' -or
            (Get-Wp03PathKind $evidence['vscode-gui']) -ne 'absent') {
            throw 'A GUI attempt exists; provide the reviewed GUI receipt or incomplete GUI process pin.'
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
            $snapshot[$path] = if ($kind -eq 'file') { Get-Sha256 $path } else { $null }
        }
        Write-Native04Record $evidence['native04-stop-attempt'] ([ordered]@{
            schema = 'wp03-native04-stop-attempt/1'; candidateCommit = $Candidate; launchContractSha256 = $LaunchSha
            desktopVerificationSha256 = $DesktopSha; installReceiptSha256 = $InstallSha; guiReceiptSha256 = $GuiSha
            guiProcessSha256 = $GuiProcessSha; metadataReceiptSha256 = $MetadataSha; incomplete = [bool]$IncompleteAttempt
            immutable = $snapshot; at = [DateTime]::UtcNow.ToString('o'); timeoutSeconds = $TimeoutSeconds; gracefulOnly = $true
        })
        $attemptSha = Get-Sha256 $evidence['native04-stop-attempt']

        $identities = [ordered]@{ electron = $desktop.Session.electronIdentity; backend = $desktop.Verification.backendIdentity
            runtime = $desktop.Verification.backendRuntimeIdentity }
        if ($null -ne $guiRecord) { $identities.vscode = $guiRecord.process }
        $roots = @($identities.electron.processId)
        if ($identities.Contains('vscode')) { $roots += $identities.vscode.processId }
        $observed = [System.Collections.Generic.HashSet[int]]::new()
        foreach ($id in @($identities.Values | ForEach-Object { $_.processId }) + @($desktop.Session.processTree)) { [void]$observed.Add($id) }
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
        try {
            $null = Assert-Native04Preserved $Layout $paths $prep $binding $Repo $desktop.Verification
            $preexistingExit = (Get-Wp03PathKind $evidence['backend-exit']) -ne 'absent'
            $listenersBefore = @(Get-Native04TcpConnections $script:ChannelPort | Where-Object { $_.LocalPort -eq $script:ChannelPort -and $_.State -eq 2 })
            $listenerVerified = ($listenersBefore.Count -eq 1 -and $listenersBefore[0].LocalAddress -eq '127.0.0.1' -and
                $listenersBefore[0].OwningProcess -eq $desktop.Startup.backendRuntimePid)
            foreach ($role in $identities.Keys) {
                $processes[$role] = Open-Native04TrackedProcess $identities[$role]
                if ($null -eq $processes[$role]) { $absent = $true }
            }
            foreach ($rootId in $roots) {
                foreach ($id in @(Get-ProcessTree -RootId $rootId -RequireObservation)) { [void]$observed.Add($id) }
            }
            $deadline = [Diagnostics.Stopwatch]::StartNew()
            foreach ($role in @('electron', 'vscode')) {
                if (-not $processes.Contains($role) -or $null -eq $processes[$role]) { continue }
                $target = $processes[$role]
                if ($target.HasExited) { continue }
                if (-not (Test-ProcessIdentity -Identity $identities[$role] -ProcessId $target.Id -Process $target)) {
                    if ($target.HasExited) { continue }
                    throw "Native-04 $role process identity changed before close."
                }
                $closeAt[$role] = [DateTimeOffset]::UtcNow
                $close[$role] = [bool]$target.CloseMainWindow()
            }
            while (@($processes.Values | Where-Object { $null -ne $_ -and -not $_.HasExited }).Count) {
                if ($deadline.Elapsed.TotalSeconds -ge $TimeoutSeconds) { $timedOut = $true; break }
                Start-Sleep -Milliseconds 100
            }
        } catch { $failure = $_.Exception.Message }

        foreach ($role in $processes.Keys) {
            $target = $processes[$role]
            if ($null -ne $target -and $target.HasExited) {
                $codes[$role] = $target.ExitCode
                $times[$role] = [DateTimeOffset]($target.ExitTime.ToUniversalTime())
            }
        }
        $survivors = @()
        $owners = @()
        $observedAbsent = $false
        $containmentOk = $false
        $exitSha = $null
        $exitRecord = $null
        $checks = [ordered]@{ processes = $null; listener = $null; preservation = $null; backend = $null }
        try {
            foreach ($rootId in $roots) {
                foreach ($id in @(Get-ProcessTree -RootId $rootId -RequireObservation)) { [void]$observed.Add($id) }
            }
            $survivors = @($observed | Where-Object { $null -ne (Get-Process -Id $_ -ErrorAction SilentlyContinue) })
            Assert-Native04CodeIdle
            $observedAbsent = ($survivors.Count -eq 0)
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
            $null = Assert-Native04Preserved $Layout $paths $prep $binding $Repo $desktop.Verification
            if ($null -ne $inventory) { $null = Read-Native04InstallReceipt $Layout $paths $evidence $binding $inventory $InstallSha }
            foreach ($path in $snapshot.Keys) {
                if ($snapshot[$path]) { Assert-Native04Digest $path $snapshot[$path] }
                elseif ((Get-Wp03PathKind $path) -ne 'absent') { throw "Evidence appeared during shutdown: $path" }
            }
            Assert-Native04Digest $evidence['native04-stop-attempt'] $attemptSha
            if ($exitSha) { Assert-Native04Digest $evidence['backend-exit'] $exitSha }
            $containmentOk = $true
        } catch { $checks.preservation = $_.Exception.Message }
        $accepted = ($close.Count -eq $roots.Count -and $close.Values -notcontains $false)
        $method = Get-Native04ShutdownMethod $exitRecord $desktop.Startup $LaunchSha $closeAt.electron $absent $timedOut $accepted $codes $times `
            -VSCodeCloseAt $closeAt.vscode
        if ($checks.backend -or ($method -eq 'normal-exit' -and ($preexistingExit -or ($null -ne $metadata -and -not $listenerVerified)))) {
            $method = 'unknown-termination'
        }
        if ($failure -and $close.Count -eq 0 -and $containmentOk) { $method = 'stale-session' }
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
            attemptSha256 = $attemptSha; launchContractSha256 = $LaunchSha; backendExitSha256 = $exitSha; backendInstance = $desktop.Startup.backendInstance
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
