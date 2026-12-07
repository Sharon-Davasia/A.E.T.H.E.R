<#
.SYNOPSIS
    Exercise Native-04 helpers with a scratch archive fixture, console probes,
    and constructed shutdown and TCP facts. Never invokes a campaign stage.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Parent,
    [Parameter(Mandatory)][string]$PythonExe
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\Wp03AcceptanceCommon.ps1"
. "$PSScriptRoot\Wp03Native04.ps1"
. "$PSScriptRoot\Wp03Native04Shutdown.ps1"

Assert-Wp03OutsideUserProfile $Parent
Assert-Native04Digest $PythonExe '4d6f5f81a4bca11191c4c7c6b43632694d0a4ce74e068619d8fdc161d469859a'
$root = Join-Path $Parent ('native04-contract-' + [Guid]::NewGuid().ToString('N').Substring(0, 12))
[void][IO.Directory]::CreateDirectory($root)
$repo = Get-RepoRoot -ScriptRoot $PSScriptRoot
$results = [System.Collections.Generic.List[object]]::new()

# Import the verdict function without running any shutdown entry point.
$parseTokens = $null; $parseErrors = $null
$stopAst = [System.Management.Automation.Language.Parser]::ParseFile((Join-Path $PSScriptRoot 'Stop-IsolatedSession.ps1'), [ref]$parseTokens, [ref]$parseErrors)
$verdictFunction = $stopAst.Find({ param($node) $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Get-ShutdownVerdict' }, $false)
. ([scriptblock]::Create($verdictFunction.Extent.Text))

function Test-Case {
    param([string]$Name, [scriptblock]$Check, [string]$Refusal)
    $failure = $null
    try {
        & $Check
        if ($Refusal) { $failure = "Expected refusal: $Refusal" }
    } catch {
        if (-not $Refusal -or $_.Exception.Message -notlike "*$Refusal*") {
            $failure = "$($_.Exception.Message) [$($_.InvocationInfo.ScriptLineNumber)]"
        }
    }
    $results.Add([ordered]@{ test = $Name; passed = ($null -eq $failure); failure = $failure })
    if ($failure) { Write-Host "FAIL $Name - $failure" } else { Write-Host "PASS $Name" }
}

$layout = [pscustomobject]@{
    Root = $root; VSCodeData = Join-Path $root 'user data'; VSCodeExt = Join-Path $root 'extensions & test'
    VSCodeSharedData = Join-Path $root 'shared data'; Evidence = Join-Path $root 'evidence'
}
foreach ($dir in @($layout.VSCodeData, $layout.VSCodeExt, $layout.VSCodeSharedData, $layout.Evidence)) {
    [void][IO.Directory]::CreateDirectory($dir)
}
$cli = @{ VSCodeExe = $PythonExe; VSCodeExeSha256 = Get-Sha256 $PythonExe; CliJs = Join-Path $root 'cli fixture.js' }
$paths = @{ Workspace = Join-Path $root 'synthetic-workspace'; StagedVsix = Join-Path $layout.VSCodeExt 'staged fixture.vsix' }
$probe = Join-Path $root 'read args.py'
[IO.File]::WriteAllText($probe, @'
import json, os, sys
print(json.dumps([sys.argv[1:], os.environ.get('ELECTRON_RUN_AS_NODE'),
                  'VSCODE_DEV' in os.environ, os.environ['APPDATA'],
                  os.environ['USERPROFILE'], os.environ['TEMP']]))
'@)
Test-Case 'Windows CRT argv round trip with spaces, quotes, backslashes, empty and shell characters' {
    $sample = @('', 'two words', 'C:\path with spaces\', 'before\"after', '&|<>^%!', 'plain')
    $result = Invoke-Native04CodeCli $layout $cli (@('-I', '-B', '-S', $probe) + $sample) 5
    $actual = ConvertFrom-Json -InputObject $result.stdout
    if ((ConvertTo-Json -InputObject $actual[0] -Compress) -cne (ConvertTo-Json -InputObject $sample -Compress) -or
        $actual[1] -cne '1' -or $actual[2] -or $actual[3] -ne (Join-Path $layout.VSCodeData 'native04-environment\APPDATA') -or
        $actual[4] -ne (Join-Path $layout.VSCodeData 'native04-environment\USERPROFILE') -or
        $actual[5] -ne (Join-Path $layout.VSCodeData 'native04-environment\TEMP')) { throw 'Native argv or environment differed.' }
}
Test-Case 'newline in native argument is refused' { ConvertTo-Native04Arguments @("a`nb") } 'Invalid control character'
Test-Case 'CLI errors are non-passes' {
    $null = Invoke-Native04CodeCli $layout $cli @('-I', '-B', '-S', '-c', 'raise SystemExit(7)') 5
} 'exited 7'
Test-Case 'CLI output is bounded' {
    $null = Invoke-Native04CodeCli $layout $cli @('-I', '-B', '-S', '-c', "print('x' * 70000)") 5
} 'output budget'
Test-Case 'CLI has a deadline even when the child holds output open' {
    $null = Invoke-Native04CodeCli $layout $cli @('-I', '-B', '-S', '-c', 'import time; time.sleep(1.8)') 1
} 'output deadline'
foreach ($case in @(
    @{ name = 'output-timeout'; code = 'import time; time.sleep(3)'; refusal = 'output deadline'; seconds = 1 },
    @{ name = 'output-budget'; code = 'import time; print("x" * 70000, flush=True); time.sleep(3)'; refusal = 'output budget'; seconds = 5 }
)) {
    Test-Case "CLI $($case.name) preserves a creation handle identity and does not assert an unobserved exit" {
        function Assert-Native04Offline { }  # The only child here is the pinned console probe.
        $createdPath = Join-Path $root "$($case.name)-process.json"
        $resultPath = Join-Path $root "$($case.name)-result.json"
        $journal = @{ 'vscode-install-process' = $createdPath; 'vscode-install-result' = $resultPath }
        try {
            $null = Invoke-Native04CodeCli $layout $cli @('-I', '-B', '-S', '-c', $case.code) $case.seconds $journal install ('a' * 64)
            throw 'The console probe unexpectedly passed.'
        } catch { if ($_.Exception.Message -notlike "*$($case.refusal)*") { throw } }
        $created = Read-JsonFile $createdPath
        $outcome = Read-JsonFile $resultPath
        if ($outcome.status -cne $case.name -or $outcome.processSha256 -ne (Get-Sha256 $createdPath) -or
            $outcome.processId -ne $created.process.processId -or $null -ne $outcome.observedExit -or
            $created.process.parentProcessId -ne $PID -or $created.process.executableSha256 -ne $cli.VSCodeExeSha256) {
            throw 'Incomplete CLI receipt failed to distinguish handle disposal from exit.'
        }
        $child = Open-Native04TrackedProcess $created.process
        if ($null -eq $child) { throw 'The test child exited before the observation.' }
        try { if (-not $child.WaitForExit(5000) -or $child.ExitCode -ne 0) { throw 'Console probe failed to exit naturally.' } }
        finally { $child.Dispose() }
    }
}
foreach ($mode in @('Install', 'List', 'Gui')) {
    Test-Case "$mode uses all three isolated directories and disables updates and telemetry" {
        $actual = @(Get-Native04CodeArguments $layout $paths $cli $mode)
        foreach ($pair in @(@('--user-data-dir', $layout.VSCodeData), @('--extensions-dir', $layout.VSCodeExt),
                @('--shared-data-dir', $layout.VSCodeSharedData))) {
            $index = [Array]::IndexOf($actual, $pair[0])
            if ($index -lt 0 -or $actual[$index + 1] -cne $pair[1]) { throw "Missing isolation argument: $($pair[0])" }
        }
        foreach ($flag in @('--disable-updates', '--disable-telemetry', '--disable-crash-reporter', '--use-inmemory-secretstorage')) {
            if ($actual -cnotcontains $flag) { throw "Missing protection: $flag" }
        }
        if ($mode -eq 'Install' -and ($actual[-1] -cne '--do-not-include-pack-dependencies' -or
                $actual -cnotcontains '--do-not-sync' -or $actual -cnotcontains $paths.StagedVsix)) { throw 'Wrong local install scope.' }
        if ($mode -eq 'List' -and ($actual -cnotcontains '--show-versions' -or $actual -cnotcontains '--list-extensions')) { throw 'Missing list semantics.' }
        if ($mode -eq 'Gui' -and ($actual[-1] -cne $paths.Workspace -or $actual -cnotcontains 'vscode.git' -or
                $actual -cnotcontains '--sync' -or $actual -cnotcontains 'off' -or $actual -ccontains $cli.CliJs -or
                $actual -cnotcontains '--skip-add-to-recently-opened')) { throw 'Wrong GUI scope.' }
    }
}
Test-Case 'staged settings use the pinned release update mode without a legacy boolean migration' {
    $settings = Get-VSCodeCampaignSettings
    if ($settings['extensions.autoUpdate'] -cne 'off' -or $settings['update.mode'] -cne 'none' -or
        $settings['telemetry.telemetryLevel'] -cne 'off' -or $settings['settingsSync.enable'] -ne $false) {
        throw 'Staged settings do not match the reviewed VS Code protections.'
    }
}
Test-Case 'offline check permits loopback and disabled interfaces' {
    Assert-Native04Offline @(@{ NetworkInterfaceType = 'Loopback'; OperationalStatus = 'Up' },
        @{ NetworkInterfaceType = 'Ethernet'; OperationalStatus = 'Down' })
}
Test-Case 'offline check refuses an up non-loopback interface' {
    Assert-Native04Offline @(@{ NetworkInterfaceType = 'Tunnel'; OperationalStatus = 'Up' })
} 'non-loopback network interface is up'
$sid = 'S-1-5-21-10-20-30-1001'
$environmentReview = [ordered]@{
    schema = 'wp03-native04-environment/1'; root = $root; candidateCommit = 'a' * 40
    windowsUserSid = $sid; profile = Join-Path $root 'reviewed fixture profile'; machineSha256 = 'b' * 64
    isolation = 'guest-with-no-network-adapter'; disposableProfileReviewed = $true; boundaryReviewed = $true
    reviewReference = 'synthetic-review-only'; reviewedAtUtc = [DateTime]::UtcNow.ToString('o')
}
$windowsFacts = @{ sid = $sid; profile = $environmentReview.profile; machineSha256 = $environmentReview.machineSha256; standardToken = $true }
Test-Case 'environment review binds independent profile approval, machine, SID and standard token' {
    Assert-Native04EnvironmentFacts $environmentReview $windowsFacts $root ('a' * 40)
}
foreach ($reviewField in @('disposableProfileReviewed', 'boundaryReviewed', 'windowsUserSid', 'machineSha256', 'profile')) {
    Test-Case "environment refuses substituted $reviewField even with the other facts unchanged" {
        $review = [ordered]@{}
        foreach ($key in $environmentReview.Keys) { $review[$key] = $environmentReview[$key] }
        $review[$reviewField] = 'different'
        Assert-Native04EnvironmentFacts $review $windowsFacts $root ('a' * 40)
    } 'independently reviewed disposable Windows environment'
}
Test-Case 'reviewed SID does not allow an elevated or administrator account token' {
    $facts = $windowsFacts.Clone()
    $facts.standardToken = $false
    Assert-Native04EnvironmentFacts $environmentReview $facts $root ('a' * 40)
} 'non-administrator medium-integrity token'
Test-Case 'an operation on a different root still contends for the machine-wide lock' {
    $held = Enter-Native04Operation $root
    $probeShell = [PowerShell]::Create()
    $runspace = [RunspaceFactory]::CreateRunspace()
    try {
        $runspace.ThreadOptions = 'ReuseThread'
        $runspace.Open()
        $probeShell.Runspace = $runspace
        $helper = Join-Path $PSScriptRoot 'Wp03Native04.ps1'
        $null = $probeShell.AddScript(@'
            param($helper, $otherRoot, $ownerThread)
            . $helper
            if ([Threading.Thread]::CurrentThread.ManagedThreadId -eq $ownerThread) { throw 'The probe shares the owner thread.' }
            try {
                $mutex = Enter-Native04Operation $otherRoot
                $mutex.ReleaseMutex()
                $mutex.Dispose()
                'Acquired'
            } catch { $_.Exception.Message }
'@).AddArgument($helper).AddArgument("$root-other").AddArgument([Threading.Thread]::CurrentThread.ManagedThreadId)
        $messages = @($probeShell.Invoke())
        if ($messages.Count -ne 1 -or [string]$messages[0] -notlike '*Another Native-04 operation is in progress*') {
            throw "The second runspace did not refuse the other root: $($messages -join '; ') $($probeShell.Streams.Error)"
        }
    } finally { $probeShell.Dispose(); $runspace.Dispose(); $held.ReleaseMutex(); $held.Dispose() }
}
$label = 'aether-private.aether-private-companion@0.1.0'
Test-Case 'list output requires the exact ID and version' { $null = Assert-Native04ListedExtension "$label`r`n" }
foreach ($wrong in @('', $label.ToUpperInvariant(), "$label`n$label", "$label`n`n", 'aether-private.aether-private-companion@0.2.0')) {
    Test-Case 'reject wrong, extra or malformed extension list output' { $null = Assert-Native04ListedExtension $wrong } 'did not list exactly'
}

$inventoryPath = Join-Path $repo $script:GeneratedVSixInventory
$inventory = Read-Wp03GeneratedInventory -Path $inventoryPath -ExpectedSha256 (Get-Sha256 $inventoryPath)
$archivePath = Join-Path $repo $script:Wp03ArtifactPaths['extension/vsix/canonical']
Assert-Native04Digest $archivePath $script:ApprovedCanonicalSha256
[IO.File]::Copy($archivePath, $paths.StagedVsix)
$extensionName = $label.Replace('@', '-')
$installed = Join-Path $layout.VSCodeExt $extensionName
$indexPath = Join-Path $layout.VSCodeExt 'extensions.json'
$indexRow = [ordered]@{ identifier = @{ id = $label.Split('@')[0] }; version = '0.1.0'; relativeLocation = $extensionName
    location = @{ scheme = 'file'; path = '/' + $installed.Replace('\', '/') }
    metadata = @{ source = 'vsix'; pinned = $true; isMachineScoped = $true } }
[IO.File]::WriteAllText($indexPath, (ConvertTo-Json -InputObject @($indexRow) -Depth 5))
Add-Type -AssemblyName System.IO.Compression.FileSystem
$archive = [IO.Compression.ZipFile]::OpenRead($paths.StagedVsix)
$payloadBytes = 0L
try {
    foreach ($entry in $archive.Entries) {
        if (-not $entry.FullName.StartsWith('extension/')) { continue }
        $path = Join-Path $installed ($entry.FullName.Substring(10).Replace('/', '\'))
        [void][IO.Directory]::CreateDirectory((Split-Path -Parent $path))
        [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $path, $false)
        $payloadBytes += $entry.Length
    }
} finally { $archive.Dispose() }
$manifestPath = Join-Path $installed 'package.json'
$manifest = Get-Content -LiteralPath $manifestPath -Raw | ConvertFrom-Json
$metadata = [ordered]@{ installedTimestamp = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds(); targetPlatform = 'undefined'; size = $payloadBytes }
$manifest | Add-Member -NotePropertyName '__metadata' -NotePropertyValue $metadata
$manifestJson = ConvertTo-Json -InputObject $manifest -Depth 20
[IO.File]::WriteAllText($manifestPath, $manifestJson)

$evidence = Get-Native04EvidencePaths $layout
$now = [DateTimeOffset]::UtcNow
$binding = [ordered]@{ root = $root; candidateCommit = 'a' * 40; backendRuntimePid = 42
    executable = $PythonExe; executableSha256 = $cli.VSCodeExeSha256; windowsUserSid = $sid }
$attempt = [ordered]@{ schema = 'wp03-vscode-install-attempt/2'; binding = $binding; authorizedAtUtc = $now.AddSeconds(-5).UtcDateTime.ToString('o')
    installArguments = @(Get-Native04CodeArguments $layout $paths $cli Install); listArguments = @(Get-Native04CodeArguments $layout $paths $cli List) }
Write-Native04Record $evidence['vscode-install-attempt'] $attempt
$receipt = [ordered]@{ schema = 'wp03-vscode-install/2'; status = 'installed'; binding = $binding; extension = $label
    attemptSha256 = Get-Sha256 $evidence['vscode-install-attempt']
    payload = $null; at = [DateTime]::UtcNow.ToString('o') }
foreach ($phase in @('install', 'list')) {
    if ($phase -ceq 'list') {
        Write-Native04Record $evidence['vscode-list-attempt'] ([ordered]@{
            schema = 'wp03-vscode-list-attempt/1'; installAttemptSha256 = $receipt.attemptSha256
            installResultSha256 = $receipt.installResultSha256; at = $now.AddSeconds(-2).UtcDateTime.ToString('o')
        })
        $receipt.listAttemptSha256 = Get-Sha256 $evidence['vscode-list-attempt']
    }
    $attemptPin = if ($phase -ceq 'list') { $receipt.listAttemptSha256 } else { $receipt.attemptSha256 }
    $createdAt = if ($phase -ceq 'list') { $now.AddSeconds(-1) } else { $now.AddSeconds(-4) }
    $syntheticPid = if ($phase -ceq 'list') { [int]::MaxValue - 1 } else { [int]::MaxValue - 2 }
    $created = @{ processId = $syntheticPid; parentProcessId = $PID; startTimeTicks = $createdAt.UtcDateTime.Ticks
        executablePath = $PythonExe; executableSha256 = $binding.executableSha256 }
    Write-Native04Record $evidence["vscode-$phase-process"] ([ordered]@{
        schema = 'wp03-vscode-cli-process/1'; phase = $phase; attemptSha256 = $attemptPin
        process = $created; arguments = $attempt["${phase}Arguments"]
    })
    $receipt["${phase}ProcessSha256"] = Get-Sha256 $evidence["vscode-$phase-process"]
    Write-Native04Record $evidence["vscode-$phase-result"] ([ordered]@{
        schema = 'wp03-vscode-cli-result/1'; phase = $phase; attemptSha256 = $attemptPin; processId = $syntheticPid
        processSha256 = $receipt["${phase}ProcessSha256"]; status = 'exited-zero'; observedExit = @{ code = 0; at = $createdAt.AddMilliseconds(10).UtcDateTime.ToString('o') }
    })
    $receipt["${phase}ResultSha256"] = Get-Sha256 $evidence["vscode-$phase-result"]
}
Test-Case 'installed index and the 28 payload files match the reviewed transformation' {
    $payload = Assert-Native04InstalledInventory $layout $paths $inventory
    if ($payload.payloadFiles -ne 28 -or $payload.manifestSha256 -ne (Get-Sha256 $manifestPath)) { throw 'Unexpected receipt payload.' }
    $receipt.payload = $payload
}
Write-Native04Record $evidence['vscode-install'] $receipt
$receiptSha = Get-Sha256 $evidence['vscode-install']
Test-Case 'bound receipt revalidates install attempt and installed bytes' {
    $null = Read-Native04InstallReceipt $layout $paths $evidence $binding $inventory $receiptSha
}
Test-Case 'failed-install recovery refuses a substituted process journal before looking up a PID' {
    function Open-Native04TrackedProcess { throw 'Unexpected process access.' }
    $null = Wait-Native04FailedInstall $layout $paths $evidence $binding $cli ('0' * 64) 1
} 'independently reviewed Native-04 CLI journal'
Test-Case 'failed-install recovery is no-launch and separates absence from retained exit facts' {
    function Assert-Native04Offline { }
    function Assert-Native04NoListener { }
    function Assert-Native04CodeIdle { }
    $pin = Get-StringSha256 -Text (ConvertTo-Json -InputObject (Get-Native04InstallJournal $evidence) -Compress)
    $report = Wait-Native04FailedInstall $layout $paths $evidence $binding $cli $pin 1
    if ($report.install.status -cne 'absent-at-recovery' -or $report.list.exit.code -ne 0) { throw 'The recorded CLI phases were not checked.' }
}
Test-Case 'a list process identity from another phase cannot complete an install' {
    $null = Read-Native04InstallHistory $evidence $binding $receipt.attemptSha256 $receipt.installProcessSha256 `
        $receipt.installResultSha256 $receipt.listAttemptSha256 $receipt.installProcessSha256 $receipt.listResultSha256 -RequireSuccess
} 'SHA-256 mismatch'
Test-Case 'recovery stops waiting for a live CLI and does not signal it' {
    function Assert-Native04Offline { }
    function Assert-Native04ProcessCommand { }
    function Get-ProcessTree { param([int]$RootId, [switch]$RequireObservation) }
    function Open-Native04TrackedProcess {
        $probe = [pscustomobject]@{}
        $probe | Add-Member ScriptMethod WaitForExit { Start-Sleep -Milliseconds $args[0]; return $false }
        $probe | Add-Member ScriptMethod Dispose { }
        return $probe
    }
    # Use an attempt with no result because a recorded exit conflicts with a live child.
    $pendingEvidence = @{
        'vscode-install-attempt' = $evidence['vscode-install-attempt']; 'vscode-install-process' = $evidence['vscode-install-process']
    }
    foreach ($stage in @('install-result', 'list-attempt', 'list-process', 'list-result')) {
        $pendingEvidence["vscode-$stage"] = Join-Path $root "pending-$stage.json"
    }
    $pendingPin = Get-StringSha256 -Text (ConvertTo-Json -InputObject (Get-Native04InstallJournal $pendingEvidence) -Compress)
    $null = Wait-Native04FailedInstall $layout $paths $pendingEvidence $binding $cli $pendingPin 1
} 'still live after the recovery deadline; no process was signalled'
Test-Case 'recovery refuses a reviewed journal with no install process before opening any PID' {
    function Open-Native04TrackedProcess { throw 'Unexpected process access.' }
    $missing = @{ 'vscode-install-attempt' = $evidence['vscode-install-attempt'] }
    foreach ($stage in @('install-process', 'install-result', 'list-attempt', 'list-process', 'list-result')) {
        $missing["vscode-$stage"] = Join-Path $root "missing-$stage.json"
    }
    $pin = Get-StringSha256 -Text (ConvertTo-Json -InputObject (Get-Native04InstallJournal $missing) -Compress)
    $null = Wait-Native04FailedInstall $layout $paths $missing $binding $cli $pin 1
} 'No reviewed VS Code install process identity'
Test-Case 'partial extension inventory retains the staged VSIX and extracted files' {
    $partial = Get-VSCodeWorkspaceState $layout.VSCodeExt -ExtensionInventory
    if ($partial.files.name -notcontains (Split-Path -Leaf $paths.StagedVsix) -or
        $partial.files.name -notcontains "$extensionName\package.json") { throw 'Partial inventory omitted reviewed input or generated files.' }
}
Test-Case 'another receipt pin is refused' {
    $null = Read-Native04InstallReceipt $layout $paths $evidence $binding $inventory ('0' * 64)
} 'SHA-256 mismatch'
Test-Case 'receipt from another session is refused' {
    $null = Read-Native04InstallReceipt $layout $paths $evidence @{ root = $root; backendRuntimePid = 43 } $inventory $receiptSha
} 'backendRuntimePid'
Test-Case 'exclusive receipt cannot be overwritten' {
    Write-Native04Record $evidence['vscode-install'] $receipt
} 'already exists'
Test-Case 'exclusive refusal preserves receipt bytes' { Assert-Native04Digest $evidence['vscode-install'] $receiptSha }
Test-Case 'changed install metadata size is refused' {
    $metadata.size++
    [IO.File]::WriteAllText($manifestPath, (ConvertTo-Json -InputObject $manifest -Depth 20))
    try { $null = Assert-Native04InstalledInventory $layout $paths $inventory }
    finally { [IO.File]::WriteAllText($manifestPath, $manifestJson); $metadata.size-- }
} 'Invalid VS Code installation metadata'
Test-Case 'change outside the reviewed manifest rewrite is refused' {
    $manifest.version = '0.2.0'
    [IO.File]::WriteAllText($manifestPath, (ConvertTo-Json -InputObject $manifest -Depth 20))
    try { $null = Assert-Native04InstalledInventory $layout $paths $inventory }
    finally { [IO.File]::WriteAllText($manifestPath, $manifestJson) }
} 'differs from the approved manifest'
Test-Case 'duplicate index entries are refused even if identical' {
    [IO.File]::WriteAllText($indexPath, (ConvertTo-Json -InputObject @($indexRow, $indexRow) -Depth 5))
    try { $null = Assert-Native04InstalledInventory $layout $paths $inventory }
    finally { [IO.File]::WriteAllText($indexPath, (ConvertTo-Json -InputObject @($indexRow) -Depth 5)) }
} 'does not name exactly'
Test-Case 'extra payload file defeats the install receipt' {
    [IO.File]::WriteAllText((Join-Path $installed 'unexpected.txt'), 'synthetic unexpected file')
    $null = Read-Native04InstallReceipt $layout $paths $evidence $binding $inventory $receiptSha
} 'Unexpected installed extension member'

# Built records exercise the incomplete cleanup read path without opening a window.
$guiArguments = @(Get-Native04CodeArguments $layout $paths $cli Gui)
$guiAttempt = [ordered]@{ schema = 'wp03-vscode-gui-attempt/1'; binding = $binding; arguments = $guiArguments
    installReceiptSha256 = $receiptSha; windowsUserSid = $sid; authorizedAtUtc = $now.UtcDateTime.ToString('o') }
Write-Native04Record $evidence['vscode-gui-attempt'] $guiAttempt
$unassignedPid = [int]::MaxValue
$guiProcess = [ordered]@{ schema = 'wp03-vscode-gui-process/1'; binding = $binding; processId = $unassignedPid; arguments = $guiArguments
    process = @{ processId = $unassignedPid; parentProcessId = $PID; startTimeTicks = $now.UtcDateTime.Ticks; executablePath = $PythonExe; executableSha256 = $binding.executableSha256 }
    attemptSha256 = Get-Sha256 $evidence['vscode-gui-attempt'] }
Write-Native04Record $evidence['vscode-gui-process'] $guiProcess
$guiProcessSha = Get-Sha256 $evidence['vscode-gui-process']
Test-Case 'incomplete GUI cleanup requires the pinned isolated process and its exact launch attempt' {
    $reviewed = Read-Native04GuiProcess $layout $paths $evidence $binding $cli $guiProcessSha $receiptSha -AllowAbsent
    if ($reviewed.ProcessRecord.processId -ne $unassignedPid) { throw 'Wrong recorded GUI process.' }
}
Test-Case 'incomplete GUI cleanup refuses a different install receipt' {
    $null = Read-Native04GuiProcess $layout $paths $evidence $binding $cli $guiProcessSha ('f' * 64) -AllowAbsent
} 'does not identify the reviewed process and install receipt'
Test-Case 'incomplete GUI cleanup refuses argv for a different workspace' {
    $otherPaths = @{ Workspace = Join-Path $root 'unapproved-workspace' }
    $null = Read-Native04GuiProcess $layout $otherPaths $evidence $binding $cli $guiProcessSha $receiptSha -AllowAbsent
} 'does not bind the exact reviewed GUI arguments'

# These files are identity fixtures only; the synthetic Electron file is never executed.
$earlyRoot = [IO.Directory]::CreateDirectory((Join-Path $root 'early')).FullName
$earlyRepo = Join-Path $earlyRoot 'checkout'
$earlyExecutable = Join-Path $earlyRepo 'apps\desktop\node_modules\electron\dist\electron.exe'
[void][IO.Directory]::CreateDirectory((Split-Path -Parent $earlyExecutable))
[IO.File]::WriteAllText($earlyExecutable, 'identity only')
$earlyLayout = @{ Root = $earlyRoot; Electron = Join-Path $earlyRoot 'electron'; Evidence = $earlyRoot }
$earlyPaths = @{ LaunchContract = Join-Path $earlyRoot 'launch-contract.json' }
$early = Get-Native04EvidencePaths $earlyLayout
$earlyArgs = @('apps\desktop', "--user-data-dir=$($earlyLayout.Electron)")
Write-Native04Record $earlyPaths.LaunchContract @{ electron = $earlyExecutable; electronArgs = $earlyArgs }
$earlyLaunchSha = Get-Sha256 $earlyPaths.LaunchContract
$earlyAttempt = @{ schema = 'wp03-desktop-attempt/2'; candidateCommit = 'a' * 40; preparationSha256 = 'c' * 64
    windowsUserSid = $sid; environmentSha256 = 'd' * 64; electronSha256 = Get-Sha256 $earlyExecutable
    at = $now.AddSeconds(-2).UtcDateTime.ToString('o') }
Write-Native04Record $early['desktop-attempt'] $earlyAttempt
Write-Native04Record $early['desktop-process'] @{
    schema = 'wp03-desktop-process/1'; launchContractSha256 = $earlyLaunchSha; attemptSha256 = Get-Sha256 $early['desktop-attempt']
    arguments = $earlyArgs; process = @{ processId = $unassignedPid; parentProcessId = $PID; startTimeTicks = $now.UtcDateTime.Ticks
        executablePath = $earlyExecutable; executableSha256 = $earlyAttempt.electronSha256 }
}
$earlyPin = Get-Sha256 $early['desktop-process']
Test-Case 'startup failure is recoverable from a creation record with no authenticated receipt' {
    $desktop = Read-Native04IncompleteDesktop $earlyLayout $earlyPaths $early $earlyRepo ('a' * 40) ('c' * 64) $earlyLaunchSha ('d' * 64) $sid $earlyPin
    if ($null -ne $desktop.Startup -or $desktop.Session.electronIdentity.processId -ne $unassignedPid) { throw 'Startup failure gained readiness authority.' }
}
Test-Case 'incomplete startup cannot be used with a substituted environment pin' {
    $null = Read-Native04IncompleteDesktop $earlyLayout $earlyPaths $early $earlyRepo ('a' * 40) ('c' * 64) $earlyLaunchSha ('e' * 64) $sid $earlyPin
} 'does not bind the reviewed launch and environment'

$port = $script:ChannelPort
$tcp = @(
    @{ LocalPort = $port; RemotePort = 0; State = 2; LocalAddress = '127.0.0.1'; OwningProcess = 42 },
    @{ LocalPort = $port; RemotePort = 50001; State = 5; LocalAddress = '127.0.0.1'; RemoteAddress = '127.0.0.1'; OwningProcess = 42 },
    @{ LocalPort = 50001; RemotePort = $port; State = 5; LocalAddress = '127.0.0.1'; RemoteAddress = '127.0.0.1'; OwningProcess = 75 }
)
Test-Case 'attested TCP tuple connects the runtime to the isolated extension host' {
    if ((Assert-Native04MetadataPeer $tcp 50001 42 @(75, 76)) -ne 75) { throw 'Wrong TCP client PID.' }
}
Test-Case 'Python launcher cannot stand in for authenticated interpreter PID' {
    $null = Assert-Native04MetadataPeer $tcp 50001 41 @(75, 76)
} 'not owned by the exact'
Test-Case 'wrong TCP peer is refused' { $null = Assert-Native04MetadataPeer $tcp 50002 42 @(75) } 'not owned by the exact'
Test-Case 'foreign client PID is refused' { $null = Assert-Native04MetadataPeer $tcp 50001 42 @(76) } 'not owned by the exact'
Test-Case 'Windows VS Code editor URI maps its escaped drive and filename to the exact local path' {
    $expected = Join-Path $root 'synthetic editor #1.txt'
    $uri = ([Uri]::new($expected)).AbsoluteUri -creplace '\A(file:///[A-Za-z]):/', '$1%3A/'
    if ((Get-Native04EditorPath $uri) -cne $expected) { throw 'Encoded editor URI did not resolve to the fixture path.' }
}
Test-Case 'non-local editor URI is refused' { $null = Get-Native04EditorPath 'file://remote/d%3A/editor.txt' } 'Expected a local editor file URI'

$launch = 'b' * 64
$startup = [pscustomobject]@{ desktopPid = 40; backendPid = 41; backendRuntimePid = 42; at = $now.AddSeconds(-30).UtcDateTime.ToString('o')
    backendInstance = 'ec6c9495-3331-4c3d-9659-aaea23b0bca9' }
$backendExit = [ordered]@{ schema = 'wp03-backend-exit/1'; launchContractSha256 = $launch
    desktopPid = 40; backendPid = 41; backendRuntimePid = 42; backendInstance = $startup.backendInstance
    quitAt = $now.AddSeconds(-8).UtcDateTime.ToString('o'); readyAtQuit = $true; stopCompleted = $true; shutdownAcknowledged = $true
    method = 'normal_exit'; observedMethod = 'normal_exit'; exitObserved = $true; exitCode = 0; signal = $null
    at = $now.AddSeconds(-4).UtcDateTime.ToString('o') }
$codes = @{ electron = 0; backend = 0; runtime = 0; vscode = 0 }
$times = @{ electron = $now.AddSeconds(-3); backend = $now.AddSeconds(-5); runtime = $now.AddSeconds(-6); vscode = $now.AddSeconds(-2) }
foreach ($case in @(
    @{ name = 'normal-exit'; updates = @{} },
    @{ name = 'unexpected-exit'; updates = @{ exitCode = 7 } },
    @{ name = 'internal-fallback'; updates = @{ method = 'internal_fallback_kill'; observedMethod = 'internal_fallback_kill' } },
    @{ name = 'already-absent'; updates = @{ method = 'already_absent' } },
    @{ name = 'unknown-termination'; updates = @{ shutdownAcknowledged = $false } },
    @{ name = 'stale-session'; updates = @{ backendInstance = '276a0c0d-a38f-4414-86a6-8c7d21b89d18' } }
)) {
    Test-Case "shutdown: $($case.name)" {
        $record = [ordered]@{}
        foreach ($key in $backendExit.Keys) { $record[$key] = $backendExit[$key] }
        foreach ($key in $case.updates.Keys) { $record[$key] = $case.updates[$key] }
        $actual = Get-Native04ShutdownMethod ([pscustomobject]$record) $startup $launch $now.AddSeconds(-9) $false $false $true $codes $times
        if ($actual -cne $case.name) { throw "Expected $($case.name); got $actual" }
    }
}
Test-Case 'shutdown deadline is a non-pass without a backend exit observation' {
    if ((Get-Native04ShutdownMethod $null $startup $launch $now $false $true $true $codes $times) -cne 'graceful-timeout') { throw 'Incorrect timeout.' }
}
Test-Case 'external force is distinct from internal fallback' {
    if ((Get-Native04ShutdownMethod $null $startup $launch $now $false $false $true $codes $times $true) -cne 'externally-forced') { throw 'Incorrect external-force attribution.' }
}
Test-Case 'a missing accepted window request cannot prove normal exit' {
    if ((Get-Native04ShutdownMethod ([pscustomobject]$backendExit) $startup $launch $now.AddSeconds(-9) $false $false $false $codes $times) -ceq 'normal-exit') {
        throw 'Window close was not accepted.'
    }
}
Test-Case 'Windows exit codes must agree with the backend record' {
    $failedCodes = $codes.Clone()
    $failedCodes.runtime = 1
    if ((Get-Native04ShutdownMethod ([pscustomobject]$backendExit) $startup $launch $now.AddSeconds(-9) $false $false $true $failedCodes $times) -cne 'unexpected-exit') {
        throw 'Runtime did not exit successfully.'
    }
}
Test-Case 'shutdown cannot count a process whose exit preceded the accepted close' {
    $beforeClose = $times.Clone()
    $beforeClose.vscode = $now.AddSeconds(-4)
    if ((Get-Native04ShutdownMethod ([pscustomobject]$backendExit) $startup $launch $now.AddSeconds(-9) $false $false $true $codes $beforeClose `
            -VSCodeCloseAt $now.AddSeconds(-3)) -cne 'unexpected-exit') {
        throw 'Pre-close exit was counted as normal.'
    }
}
Test-Case 'a held abnormal exit is unexpected even without a backend exit record' {
    $failedCodes = $codes.Clone()
    $failedCodes.vscode = 1
    if ((Get-Native04ShutdownMethod $null $startup $launch $now.AddSeconds(-9) $false $false $true $failedCodes $times) -cne 'unexpected-exit') {
        throw 'A held nonzero exit was missed.'
    }
}

foreach ($hasIdentity in @($true, $false)) {
    Test-Case "incomplete startup shutdown retains a non-pass receipt (creation identity present: $hasIdentity)" {
        $stopRoot = [IO.Directory]::CreateDirectory((Join-Path $root "$($script:MetadataOnlyMarker)stop-$hasIdentity")).FullName
        foreach ($folder in @('project', 'storage', 'evidence')) { [void][IO.Directory]::CreateDirectory((Join-Path $stopRoot $folder)) }
        $stopLayout = Get-CampaignLayout $stopRoot
        $stopPaths = Get-VSCodeCampaignPaths $stopLayout
        $stopEvidence = Get-Native04EvidencePaths $stopLayout
        Write-Native04Record $stopPaths.Preparation @{ schema = 'wp03-vscode-prep/2'; nonOperationalTestFixture = $false; root = $stopRoot
            settingsSha256 = 'a' * 64; vsix = @{ sha256 = 'a' * 64 }; preparedRecord = @{ candidateCommit = 'a' * 40; sha256 = 'a' * 64 } }
        $prepPin = Get-Sha256 $stopPaths.Preparation
        $stopArgs = @('apps\desktop', "--user-data-dir=$($stopLayout.Electron)")
        Write-Native04Record $stopPaths.LaunchContract @{ electron = $earlyExecutable; electronArgs = $stopArgs }
        $launchPin = Get-Sha256 $stopPaths.LaunchContract
        $reviewPath = Join-Path $stopRoot 'review.json'
        Write-Native04Record $reviewPath @{ synthetic = $true }
        $reviewPin = Get-Sha256 $reviewPath
        $identityPin = ''
        if ($hasIdentity) {
            $attempt = $earlyAttempt.Clone()
            $attempt.environmentSha256 = $reviewPin
            $attempt.preparationSha256 = $prepPin
            Write-Native04Record $stopEvidence['desktop-attempt'] $attempt
            Write-Native04Record $stopEvidence['desktop-process'] @{
                schema = 'wp03-desktop-process/1'; launchContractSha256 = $launchPin; attemptSha256 = Get-Sha256 $stopEvidence['desktop-attempt']
                arguments = $stopArgs; process = @{ processId = $unassignedPid; parentProcessId = $PID; startTimeTicks = $now.UtcDateTime.Ticks
                    executablePath = $earlyExecutable; executableSha256 = $earlyAttempt.electronSha256 }
            }
            $identityPin = Get-Sha256 $stopEvidence['desktop-process']
        }
        $signals = [System.Collections.Generic.List[int]]::new()
        function Assert-Native04Environment { return $sid }
        function Assert-Native04Offline { }
        function Assert-Native04Preserved { param($Layout, $Paths, $Record, $Binding, $Repo, $Verification, [switch]$AllowMissingDatabase) }
        function Assert-Native04CodeIdle { }
        function Assert-Native04DesktopIdle { }
        function Assert-Native04ProcessCommand { }
        function Test-ProcessIdentity { return $true }
        function Get-Process { param($Id, $ErrorAction) }
        function Get-ProcessTree { param($RootId, [switch]$RequireObservation) }
        function Get-Native04TcpConnections { }
        function Invoke-Checked { param($FilePath, $Arguments) if ($Arguments -contains 'rev-parse') { return ('a' * 40) }; return '' }
        function Open-Native04TrackedProcess {
            if (-not $hasIdentity) { throw 'Attempted to open an unreviewed process.' }
            $mock = [pscustomobject]@{ Id = $unassignedPid; HasExited = $false; ExitCode = 0; ExitTime = [DateTime]::MinValue; Signals = $signals }
            $mock | Add-Member ScriptMethod CloseMainWindow { $this.Signals.Add($this.Id); $this.ExitTime = [DateTime]::UtcNow; $this.HasExited = $true; return $true }
            $mock | Add-Member ScriptMethod WaitForExit { param([int]$Milliseconds) return $this.HasExited }
            $mock | Add-Member ScriptMethod Dispose { }
            return $mock
        }
        $stopCode = Invoke-Native04Stop -Layout $stopLayout -Repo $earlyRepo -Candidate ('a' * 40) -PreparationSha $prepPin `
            -LaunchSha $launchPin -TimeoutSeconds 5 -ReviewPath $reviewPath -EnvironmentSha $reviewPin -DesktopProcessSha $identityPin -IncompleteAttempt
        $report = Read-JsonFile $stopEvidence['native04-stop']
        Assert-Native04Digest $stopEvidence['native04-stop-attempt'] $report.attemptSha256
        if ($stopCode -eq 0 -or $report.termination -cne 'startup-incomplete' -or $report.scriptUsedForcedTermination -or
            $report.observedAbsent -ne $hasIdentity -or $signals.Count -ne [int]$hasIdentity) { throw 'Incomplete shutdown facts disagree with the held handle or the verdict.' }
        if ($hasIdentity -and $report.processExitCodes.electron -ne 0) { throw 'The exit observed on the held handle was not retained.' }
    }
}

$passed = @($results.ToArray() | Where-Object { $_.passed }).Count
Write-Native04Record (Join-Path $root 'run.json') ([ordered]@{ schema = 'wp03-native04-contract-test/1'; root = $root
    powershell = $PSVersionTable.PSVersion.ToString(); passed = $passed; total = $results.Count; tests = $results.ToArray() })
Write-Host "$passed/$($results.Count) checks passed; evidence: $root\run.json"
if ($passed -ne $results.Count) { exit 1 }
exit 0
