# Dot-source Wp03AcceptanceCommon.ps1 first. These helpers do not run stages.
Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'

$script:Native04ExtensionId = 'aether-private.aether-private-companion'
$script:Native04ExtensionVersion = '0.1.0'

function Write-Native04Record {
    param([string]$Path, $Record)

    $null = Get-Wp03PathKind $Path
    $bytes = [System.Text.UTF8Encoding]::new($false, $true).GetBytes(($Record | ConvertTo-Json -Depth 16))
    if ($bytes.Length -gt 1MB) { throw 'Native-04 evidence exceeds the record size budget.' }
    $file = [System.IO.File]::Open($Path, 'CreateNew', 'Write', 'None')
    try { $file.Write($bytes, 0, $bytes.Length); $file.Flush($true) }
    finally { $file.Dispose() }
}

function Assert-Native04Digest {
    param([string]$Path, [string]$Sha256)

    if (-not (Test-Wp03HexDigest $Sha256) -or (Get-Wp03PathKind $Path) -ne 'file' -or (Get-Sha256 $Path) -ne $Sha256) {
        throw "Missing or changed Native-04 file identity: $Path"
    }
}

function Assert-Native04Artifacts {
    param([string]$Repo, $Artifacts)

    foreach ($key in $script:Wp03ArtifactPaths.Keys) {
        Assert-Native04Digest (Join-Path $Repo $script:Wp03ArtifactPaths[$key]) $Artifacts.artifacts.$key
    }
    foreach ($name in $script:Wp03LockfilePaths) {
        Assert-Native04Digest (Join-Path $Repo $name) $Artifacts.lockfiles.$name
    }
}

function Get-Native04DesktopOutputs {
    param([string]$Repo, [string]$CandidateCommit)

    $files = [ordered]@{}
    foreach ($relative in @('apps\desktop\dist', 'apps\desktop\dist-electron')) {
        $directory = Join-Path $Repo $relative
        if ((Get-Wp03PathKind $directory) -ne 'directory') { throw "Desktop output directory missing: $directory" }
        $pending = [System.Collections.Generic.Stack[string]]::new()
        $pending.Push($directory)
        $entries = 0
        while ($pending.Count -gt 0) {
            foreach ($path in [System.IO.Directory]::EnumerateFileSystemEntries($pending.Pop())) {
                if (++$entries -gt 512) { throw 'Desktop build output exceeds entry budget.' }
                if ((Get-Wp03PathKind $path) -eq 'directory') { $pending.Push($path); continue }
                $files.Add($path.Substring($Repo.Length + 1), (Get-Sha256 $path))
            }
        }
    }
    $sorted = [ordered]@{}
    $names = [string[]]@($files.Keys)
    [Array]::Sort($names, [StringComparer]::Ordinal)
    foreach ($name in $names) { $sorted.Add($name, $files[$name]) }
    return [ordered]@{ schema = 'wp03-desktop-outputs/1'; candidateCommit = $CandidateCommit; files = $sorted }
}

function Assert-Native04DesktopOutputs {
    param([string]$Repo, [string]$CandidateCommit, [string]$Path, [string]$Sha256)

    $saved = Read-Wp03HashedText -Path $Path -Label 'Desktop build output record' -MaxBytes 1MB -ExpectedSha256 $Sha256
    $live = Get-Native04DesktopOutputs $Repo $CandidateCommit | ConvertTo-Json -Depth 16
    if ($saved.Text -cne $live) { throw 'The reviewed desktop build output inventory changed.' }
}

function ConvertTo-Native04Arguments {
    param([string[]]$Arguments)

    # Windows CRT/Node parsing: double backslashes before a literal quote and
    # before the final delimiter. No cmd.exe, shell expansion or PS 5.1 array flattening.
    $quoted = foreach ($argument in $Arguments) {
        if ($argument -match '[\x00\r\n]') { throw 'Invalid control character in native argument.' }
        $escaped = [regex]::Replace($argument, '(\\*)"', '$1$1\"')
        $escaped = [regex]::Replace($escaped, '(\\+)$', '$1$1')
        '"' + $escaped + '"'
    }
    return ($quoted -join ' ')
}

function Get-Native04CodeIdentity {
    param($Cli, [string]$ExpectedCliProcessSha256, [string]$ExpectedGuiSourcesSha256)

    $out = Split-Path -Parent $Cli.CliJs
    $cliProcess = Join-Path $out 'vs\code\node\cliProcessMain.js'
    Assert-Native04Digest $cliProcess $ExpectedCliProcessSha256
    $installRoot = Split-Path -Parent $Cli.VSCodeExe
    if ((Get-Wp03PathKind (Join-Path $installRoot 'data')) -ne 'absent') {
        throw 'VS Code portable data overrides isolated directory flags; refusing this installation.'
    }
    $sources = [ordered]@{}
    foreach ($relative in @('out\main.js', 'out\mainImpl.js', 'package.json', 'product.json',
            'out\vs\code\electron-utility\sharedProcess\sharedProcessMain.js', 'out\vs\code\electron-browser\workbench\workbench.js',
            'out\vs\workbench\workbench.desktop.main.js')) {
        $file = Join-Path (Split-Path -Parent $out) $relative
        if ((Get-Wp03PathKind $file) -ne 'file') { throw "Missing VS Code release component: $relative" }
        $sources.Add($relative, (Get-Sha256 $file))
    }
    $manifest = ($sources.GetEnumerator() | ForEach-Object { "$($_.Key)`t$($_.Value)" }) -join "`n"
    $guiSha = Get-StringSha256 -Text $manifest
    if (-not (Test-Wp03HexDigest $ExpectedGuiSourcesSha256) -or $guiSha -ne $ExpectedGuiSourcesSha256) {
        throw 'VS Code release source manifest does not match the reviewed SHA-256.'
    }
    return [ordered]@{
        executableSha256 = $Cli.VSCodeExeSha256; codeCmdSha256 = $Cli.CodeCmdSha256; cliJsSha256 = $Cli.CliJsSha256
        cliProcessSha256 = $ExpectedCliProcessSha256; guiSourcesSha256 = $guiSha
    }
}

function Get-Native04CodeArguments {
    param($Layout, $Paths, $Cli, [ValidateSet('Install', 'List', 'Gui')][string]$Mode)

    $flags = @('--user-data-dir', $Layout.VSCodeData, '--extensions-dir', $Layout.VSCodeExt,
        '--shared-data-dir', $Layout.VSCodeSharedData, '--disable-updates', '--disable-telemetry',
        '--disable-crash-reporter', '--use-inmemory-secretstorage')
    switch ($Mode) {
        Install { return @($Cli.CliJs) + $flags + @('--install-extension', $Paths.StagedVsix, '--do-not-sync', '--do-not-include-pack-dependencies') }
        List { return @($Cli.CliJs) + $flags + @('--list-extensions', '--show-versions') }
        Gui { return $flags + @('--new-window', '--sync', 'off', '--skip-welcome', '--skip-release-notes', '--skip-add-to-recently-opened',
                '--disable-extension', 'vscode.git', '--disable-extension', 'vscode.git-base',
                '--disable-extension', 'vscode.github', '--disable-extension', 'github.copilot',
                '--disable-extension', 'github.copilot-chat', $Paths.Workspace) }
    }
}

function Assert-Native04CodeIdle {
    $found = @(Get-CimInstance -ClassName Win32_Process -Filter "Name = 'Code.exe' OR Name LIKE 'CodeSetup%.exe'" -OperationTimeoutSec 5)
    if ($found.Count) { throw 'An existing VS Code or installer process prevents a single isolated instance; no process was signalled.' }
}

function Assert-Native04Offline {
    param($Interfaces = [Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces())

    if (@($Interfaces | Where-Object { $_.NetworkInterfaceType -ne 'Loopback' -and $_.OperationalStatus -eq 'Up' }).Count) {
        throw 'Native-04 requires a disconnected Windows environment; a non-loopback network interface is up.'
    }
}

function Assert-Native04GuiUser {
    param([string]$ExpectedSid)

    # The pinned non-portable release updates the Shell Jump List under its
    # regular AppUserModelID even if the folders and recent entries are isolated.
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    try {
        if ($ExpectedSid -cnotmatch '\AS-1-\d+(?:-\d+)+\z' -or $identity.User.Value -cne $ExpectedSid) {
            throw 'GUI launch requires the independently reviewed SID of the disposable Windows user.'
        }
    } finally { $identity.Dispose() }
}

function Start-Native04CodeProcess {
    param($Layout, $Cli, [string[]]$Arguments, [switch]$CommandLine)

    $info = [System.Diagnostics.ProcessStartInfo]::new()
    $info.FileName = $Cli.VSCodeExe
    $info.Arguments = ConvertTo-Native04Arguments $Arguments
    $info.WorkingDirectory = $Layout.Root
    $info.UseShellExecute = $false
    $info.CreateNoWindow = [bool]$CommandLine
    $info.RedirectStandardOutput = [bool]$CommandLine
    $info.RedirectStandardError = [bool]$CommandLine
    $info.RedirectStandardInput = [bool]$CommandLine
    $info.EnvironmentVariables.Clear()
    foreach ($name in @('SystemRoot', 'windir', 'SystemDrive', 'OS', 'PROCESSOR_ARCHITECTURE', 'COMPUTERNAME', 'USERNAME', 'USERDOMAIN')) {
        $value = [Environment]::GetEnvironmentVariable($name, 'Process')
        if ($value) { $info.EnvironmentVariables[$name] = $value }
    }
    $info.EnvironmentVariables['PATH'] = "$([Environment]::SystemDirectory);$env:SystemRoot"
    $profile = Join-Path $Layout.VSCodeData 'native04-environment'
    foreach ($name in @('APPDATA', 'LOCALAPPDATA', 'USERPROFILE', 'HOME', 'TEMP', 'TMP')) {
        $directory = Join-Path $profile $name
        if ((Get-Wp03PathKind $directory) -eq 'file') { throw "Invalid isolated process environment directory: $directory" }
        [void][System.IO.Directory]::CreateDirectory($directory)
        $info.EnvironmentVariables[$name] = $directory
    }
    # Exact reviewed code.cmd semantics, without evaluating a batch command.
    if ($CommandLine) { $info.EnvironmentVariables['ELECTRON_RUN_AS_NODE'] = '1' }
    return [System.Diagnostics.Process]::Start($info)
}

function Invoke-Native04CodeCli {
    param($Layout, $Cli, [string[]]$Arguments, [int]$TimeoutSeconds)

    $watch = [System.Diagnostics.Stopwatch]::StartNew()
    $process = Start-Native04CodeProcess $Layout $Cli $Arguments -CommandLine
    try {
        $process.StandardInput.Close()
        $pipes = foreach ($reader in @($process.StandardOutput, $process.StandardError)) {
            $buffer = [char[]]::new(4096)
            @{ Reader = $reader; Buffer = $buffer; Text = [Text.StringBuilder]::new(); Task = $reader.ReadAsync($buffer, 0, $buffer.Length) }
        }
        while ($null -ne $pipes[0].Task -or $null -ne $pipes[1].Task) {
            if ($watch.ElapsedMilliseconds -ge $TimeoutSeconds * 1000) {
                throw "VS Code CLI PID $($process.Id) exceeded the output deadline; root is single-use."
            }
            foreach ($pipe in $pipes) {
                if ($null -eq $pipe.Task -or -not $pipe.Task.IsCompleted) { continue }
                $count = $pipe.Task.GetAwaiter().GetResult()
                if ($count -eq 0) { $pipe.Task = $null; continue }
                if ($pipe.Text.Length + $count -gt 65536) { throw "VS Code CLI PID $($process.Id) exceeded the output budget." }
                [void]$pipe.Text.Append($pipe.Buffer, 0, $count)
                $pipe.Task = $pipe.Reader.ReadAsync($pipe.Buffer, 0, $pipe.Buffer.Length)
            }
            Start-Sleep -Milliseconds 10
        }
        $remaining = [Math]::Max(0, $TimeoutSeconds * 1000 - [int]$watch.ElapsedMilliseconds)
        if (-not $process.WaitForExit($remaining)) {
            throw "VS Code CLI PID $($process.Id) exceeded the exit deadline; root is single-use."
        }
        if ($process.ExitCode -ne 0) { throw "VS Code CLI PID $($process.Id) exited $($process.ExitCode)." }
        return [pscustomobject]@{ processId = $process.Id; exitCode = $process.ExitCode; elapsedMs = $watch.ElapsedMilliseconds; stdout = $pipes[0].Text.ToString() }
    } finally { $process.Dispose() }
}

function Assert-Native04ListedExtension {
    param([string]$Output)

    $expected = "$($script:Native04ExtensionId)@$($script:Native04ExtensionVersion)"
    if ($Output -cnotmatch ('\A' + [regex]::Escape($expected) + '(?:\r?\n)?\z')) {
        throw 'VS Code CLI did not list exactly the pinned extension ID and version.'
    }
    return $expected
}

function Assert-Native04InstalledManifest {
    param([string]$Path, [string]$Vsix, [string]$ApprovedSha256, [long]$ExpectedPayloadBytes)

    # VS Code 1.146.0 extracts extension/ and rewrites only package.json:
    # updateManifestMetadata appends installation metadata and reserializes JSON.
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $archive = [IO.Compression.ZipFile]::OpenRead($Vsix)
    try {
        $entry = $archive.GetEntry('extension/package.json')
        if ($null -eq $entry -or $entry.Length -gt 64KB) { throw 'Approved VSIX manifest is missing or too large.' }
        $stream = $entry.Open()
        try {
            if ((Get-FileHash -InputStream $stream -Algorithm SHA256).Hash -ne $ApprovedSha256) { throw 'Approved VSIX manifest SHA-256 mismatch.' }
        } finally { $stream.Dispose() }
        $reader = [IO.StreamReader]::new($entry.Open(), [Text.UTF8Encoding]::new($false, $true))
        try { $approved = ConvertFrom-Json -InputObject $reader.ReadToEnd() }
        finally { $reader.Dispose() }
    } finally { $archive.Dispose() }
    $sha = Get-Sha256 $Path
    $actual = Read-Wp03JsonEvidence -Path $Path -Label 'Installed extension manifest' -ExpectedSha256 $sha
    if ($approved.PSObject.Properties['__metadata'] -or -not $actual.PSObject.Properties['__metadata']) {
        throw 'Installed manifest lacks the reviewed installation metadata transformation.'
    }
    $metadata = $actual.__metadata
    Assert-Wp03ObjectFields $metadata 'VS Code installation metadata' @('installedTimestamp', 'targetPlatform', 'size')
    if (-not (Test-Wp03ByteCount $metadata.installedTimestamp) -or $metadata.installedTimestamp -le 0 -or
        $metadata.targetPlatform -cne 'undefined' -or -not (Test-Wp03ByteCount $metadata.size) -or
        $metadata.size -ne $ExpectedPayloadBytes) { throw 'Invalid VS Code installation metadata.' }
    $actual.PSObject.Properties.Remove('__metadata')
    if (($actual | ConvertTo-Json -Depth 32 -Compress) -cne ($approved | ConvertTo-Json -Depth 32 -Compress)) {
        throw 'Installed extension manifest differs from the approved manifest.'
    }
    return $sha
}

function Assert-Native04InstalledInventory {
    param($Layout, $Paths, $Inventory)

    $name = "$($script:Native04ExtensionId)-$($script:Native04ExtensionVersion)"
    $installed = Join-Path $Layout.VSCodeExt $name
    $index = Join-Path $Layout.VSCodeExt 'extensions.json'
    if ((Get-Wp03PathKind $installed) -ne 'directory') { throw 'The pinned extension installation directory is missing.' }
    foreach ($entry in [System.IO.Directory]::EnumerateFileSystemEntries($Layout.VSCodeExt)) {
        if ($entry -cnotin @($installed, $index, $Paths.StagedVsix)) { throw "Unexpected entry in isolated extensions directory: $entry" }
    }
    $json = Read-Wp03HashedText -Path $index -Label 'Isolated extensions.json' -MaxBytes 1MB
    if (-not $json.Text.TrimStart().StartsWith('[')) { throw 'Isolated extensions index is not an array.' }
    $indexed = ConvertFrom-Json -InputObject $json.Text
    if (@($indexed).Count -ne 1 -or $indexed[0].identifier.id -cne $script:Native04ExtensionId -or
        $indexed[0].version -cne $script:Native04ExtensionVersion -or $indexed[0].relativeLocation -cne $name -or
        $indexed[0].location.scheme -cne 'file' -or $indexed[0].metadata.source -cne 'vsix' -or
        $indexed[0].metadata.pinned -isnot [bool] -or -not $indexed[0].metadata.pinned -or
        $indexed[0].metadata.isMachineScoped -isnot [bool] -or -not $indexed[0].metadata.isMachineScoped) {
        throw 'Isolated extensions index does not name exactly the pinned, locally installed extension.'
    }
    $indexedPath = ([string]$indexed[0].location.path).TrimStart('/').Replace('/', '\')
    if ($indexedPath -ne $installed -or ($indexed[0].location.PSObject.Properties['authority'] -and $indexed[0].location.authority)) {
        throw 'Isolated extensions index resolved outside the pinned extension directory.'
    }

    $files = [System.Collections.Generic.Dictionary[string,object]]::new([StringComparer]::Ordinal)
    $directories = [System.Collections.Generic.HashSet[string]]::new([StringComparer]::Ordinal)
    $payloadBytes = 0L
    foreach ($entry in $Inventory.entries) {
        if (-not $entry.path.StartsWith('extension/', [StringComparison]::Ordinal)) { continue }
        $relative = $entry.path.Substring('extension/'.Length).Replace('/', '\')
        if (-not (Test-Wp03RelativePath $relative)) { throw 'Invalid VSIX inventory member path.' }
        $file = Join-Path $installed $relative
        $files.Add($file, $entry)
        $payloadBytes += $entry.bytes
        $parent = Split-Path -Parent $file
        while ($parent -cne $installed) { [void]$directories.Add($parent); $parent = Split-Path -Parent $parent }
    }
    if ($files.Count -ne ($script:ApprovedEntryCount - 2)) { throw 'Unexpected VSIX payload inventory count.' }
    $expectedCount = $files.Count
    $manifestSha = $null
    $pending = [System.Collections.Generic.Stack[string]]::new()
    $pending.Push($installed)
    while ($pending.Count -gt 0) {
        foreach ($entry in [System.IO.Directory]::EnumerateFileSystemEntries($pending.Pop())) {
            $kind = Get-Wp03PathKind $entry
            if ($kind -eq 'directory' -and $directories.Remove($entry)) { $pending.Push($entry); continue }
            if ($kind -ne 'file' -or -not $files.ContainsKey($entry)) { throw "Unexpected installed extension member: $entry" }
            $expected = $files[$entry]
            if ($expected.path -ceq 'extension/package.json') {
                if ([IO.FileInfo]::new($entry).Length -gt 64KB) { throw 'Installed extension manifest exceeds the size budget.' }
                $manifestSha = Assert-Native04InstalledManifest $entry $Paths.StagedVsix $expected.sha256 $payloadBytes
            } elseif ([System.IO.FileInfo]::new($entry).Length -ne $expected.bytes -or (Get-Sha256 $entry) -ne $expected.sha256) {
                throw "Installed extension member differs from approved payload: $entry"
            }
            [void]$files.Remove($entry)
        }
    }
    if ($files.Count -or $directories.Count -or -not $manifestSha) { throw 'Installed extension inventory is incomplete.' }
    return [ordered]@{ path = $installed; payloadFiles = $expectedCount; extensionsIndexSha256 = $json.Sha256; manifestSha256 = $manifestSha }
}

function Get-Native04EvidencePaths {
    param($Layout)

    $paths = [ordered]@{}
    foreach ($name in @('desktop-attempt', 'desktop-outputs', 'desktop-startup', 'desktop-verified', 'backend-exit',
            'vscode-install-attempt', 'vscode-install', 'vscode-gui-attempt', 'vscode-gui-process', 'vscode-gui', 'vscode-pairing-authorized',
            'metadata-ack', 'vscode-metadata', 'native04-stop-attempt', 'native04-stop')) {
        $paths[$name] = Join-Path $Layout.Evidence "$name.json"
    }
    return $paths
}

function Enter-Native04Operation {
    param([string]$Root)

    $digest = Get-StringSha256 -Text $Root.ToUpperInvariant()
    $mutex = [System.Threading.Mutex]::new($false, "Local\AETHER-WP03-$digest")
    try {
        if (-not $mutex.WaitOne(0)) { throw 'Another Native-04 operation is in progress for this root.' }
        return $mutex
    } catch { $mutex.Dispose(); throw }
}

function Test-Native04Pid {
    param($Value)
    return (($Value -is [int] -or $Value -is [long]) -and $Value -gt 0 -and $Value -le [int]::MaxValue)
}

function ConvertFrom-Native04Utc {
    param($Value)
    if ($Value -isnot [string] -or $Value -cnotmatch '^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3,7}Z$') {
        throw 'Invalid Native-04 UTC timestamp.'
    }
    return [DateTimeOffset]::Parse($Value, [Globalization.CultureInfo]::InvariantCulture)
}

function Assert-Native04SessionBinding {
    param($Record, $Startup, [string]$LaunchSha256)

    if ($Record.launchContractSha256 -ne $LaunchSha256 -or $Record.desktopPid -ne $Startup.desktopPid -or
        $Record.backendPid -ne $Startup.backendPid -or $Record.backendRuntimePid -ne $Startup.backendRuntimePid -or
        $Record.backendInstance -cne $Startup.backendInstance -or -not (Test-Native04Pid $Record.backendRuntimePid) -or
        -not (Test-Native04Pid $Record.desktopPid) -or -not (Test-Native04Pid $Record.backendPid) -or
        $Record.backendPid -eq $Record.desktopPid -or $Record.backendRuntimePid -eq $Record.desktopPid -or $Record.backendInstance -isnot [string] -or
        $Record.backendInstance -cnotmatch '^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$') {
        throw 'Native-04 evidence names a different desktop/backend session.'
    }
}

function Read-Native04Startup {
    param($Layout, $Evidence, [string]$CandidateCommit, [string]$PreparationSha256, [string]$LaunchSha256,
        [string]$VerificationSha256, [switch]$AllowAbsent)

    if (-not (Test-Wp03HexDigest $VerificationSha256)) { throw 'An independently reviewed -ExpectedDesktopVerificationSha256 is required.' }
    $paths = Get-VSCodeCampaignPaths $Layout
    $verified = Read-Wp03JsonEvidence -Path $Evidence['desktop-verified'] -Label 'Verified desktop startup' -ExpectedSha256 $VerificationSha256
    Assert-Wp03ObjectFields $verified 'Verified desktop startup' @('schema', 'candidateCommit', 'preparationSha256',
        'launchContractSha256', 'sessionSha256', 'startupSha256', 'desktopOutputsSha256', 'desktopAttemptSha256', 'artifactIdentitySha256',
        'backendIdentity', 'backendRuntimeIdentity')
    if ($verified.schema -cne 'wp03-desktop-verified/1' -or $verified.candidateCommit -ne $CandidateCommit -or
        $verified.preparationSha256 -ne $PreparationSha256 -or $verified.launchContractSha256 -ne $LaunchSha256) {
        throw 'Verified desktop startup belongs to a different candidate, preparation or launch.'
    }
    foreach ($name in @('sessionSha256', 'startupSha256', 'desktopAttemptSha256', 'artifactIdentitySha256', 'desktopOutputsSha256')) {
        if (-not (Test-Wp03HexDigest $verified.$name)) { throw "Invalid verified startup digest: $name" }
    }
    $session = Read-Wp03JsonEvidence -Path $paths.Session -Label 'Desktop session' -ExpectedSha256 $verified.sessionSha256
    $startup = Read-Wp03JsonEvidence -Path $Evidence['desktop-startup'] -Label 'Authenticated desktop startup' -ExpectedSha256 $verified.startupSha256
    $attempt = Read-Wp03JsonEvidence -Path $Evidence['desktop-attempt'] -Label 'Desktop attempt' -ExpectedSha256 $verified.desktopAttemptSha256
    Assert-Native04Digest (Join-Path $Layout.Evidence 'artifact-identity.json') $verified.artifactIdentitySha256
    Assert-Wp03ObjectFields $startup 'Authenticated desktop startup' @('schema', 'launchContractSha256', 'desktopPid',
        'backendPid', 'backendRuntimePid', 'backendInstance', 'authenticated', 'syntheticPing', 'profile', 'at')
    Assert-Native04SessionBinding $startup $startup $LaunchSha256
    if ($attempt.schema -cne 'wp03-desktop-attempt/1' -or $attempt.candidateCommit -ne $CandidateCommit -or
        $attempt.preparationSha256 -ne $PreparationSha256 -or $attempt.desktopOutputsSha256 -ne $verified.desktopOutputsSha256 -or
        $attempt.electronSha256 -ne $session.electronIdentity.executableSha256 -or
        $attempt.pythonLauncherSha256 -ne $verified.backendIdentity.executableSha256 -or
        $attempt.pythonSha256 -ne $verified.backendRuntimeIdentity.executableSha256 -or
        $startup.schema -cne 'wp03-desktop-startup/1' -or $startup.authenticated -isnot [bool] -or -not $startup.authenticated -or
        $startup.syntheticPing -isnot [bool] -or -not $startup.syntheticPing -or $startup.profile -ne $Layout.Electron -or
        $session.schema -cne 'wp03-session/3' -or
        $session.campaign -cne $script:CampaignSchema -or $session.candidateCommit -ne $CandidateCommit -or
        $session.electronPid -ne $startup.desktopPid -or $session.electronIdentity.processId -ne $startup.desktopPid -or
        $session.launchContractSha256 -ne $LaunchSha256 -or $session.workspace -ne $paths.Workspace -or
        $session.fixtureDb -ne $Layout.Database -or $session.channelPort -ne $script:ChannelPort -or
        $verified.backendIdentity.processId -ne $startup.backendPid -or $verified.backendIdentity.parentProcessId -ne $startup.desktopPid -or
        $verified.backendRuntimeIdentity.processId -ne $startup.backendRuntimePid -or
        $startup.backendRuntimePid -eq $startup.backendPid -or $verified.backendRuntimeIdentity.parentProcessId -ne $startup.backendPid) {
        throw 'Native-04 authenticated startup is not bound to the isolated process and workspace.'
    }
    $null = ConvertFrom-Native04Utc $startup.at
    if (-not $AllowAbsent -and (-not (Test-ProcessIdentity $session.electronIdentity $startup.desktopPid) -or
        -not (Test-ProcessIdentity $verified.backendIdentity $startup.backendPid) -or
        -not (Test-ProcessIdentity $verified.backendRuntimeIdentity $startup.backendRuntimePid))) {
        throw 'Native-04 desktop or backend process identity no longer matches.'
    }
    return [pscustomobject]@{ Startup = $startup; Session = $session; Verification = $verified }
}

function Get-Native04Binding {
    param($Record, [string]$CandidateCommit, [string]$PreparationSha256, [string]$VerificationSha256,
        $Startup, $Layout, $Paths, $CodeIdentity)

    return [ordered]@{
        root = $Layout.Root; workspace = $Paths.Workspace; candidateCommit = $CandidateCommit
        preparationSha256 = $PreparationSha256; artifactsSha256 = $Record.preparedRecord.sha256
        desktopVerificationSha256 = $VerificationSha256; launchContractSha256 = $Startup.launchContractSha256
        desktopPid = $Startup.desktopPid; backendPid = $Startup.backendPid; backendRuntimePid = $Startup.backendRuntimePid
        backendInstance = $Startup.backendInstance
        executable = $Record.vscode.executable; executableSha256 = $CodeIdentity.executableSha256
        codeCmdSha256 = $CodeIdentity.codeCmdSha256; cliJsSha256 = $CodeIdentity.cliJsSha256
        cliProcessSha256 = $CodeIdentity.cliProcessSha256; guiSourcesSha256 = $CodeIdentity.guiSourcesSha256
        settingsSha256 = $Record.settingsSha256; vsixSha256 = $Record.vsix.sha256
        inventoryFileSha256 = $Record.preparedRecord.inventoryFileSha256; inventoryContentSha256 = $Record.preparedRecord.inventoryContentSha256
        userDataDir = $Layout.VSCodeData; extensionsDir = $Layout.VSCodeExt; sharedDataDir = $Layout.VSCodeSharedData
    }
}

function Assert-Native04Binding {
    param($Record, $Binding)

    foreach ($name in $Binding.Keys) {
        if ($null -eq $Record.PSObject.Properties[$name] -or $Record.$name -cne $Binding[$name] -or
            ($Binding[$name] -is [string] -and $Record.$name -isnot [string]) -or
            ($Binding[$name] -isnot [string] -and -not (Test-Native04Pid $Record.$name))) {
            throw "Native-04 evidence is not bound to this attempt: $name"
        }
    }
}

function Assert-Native04Preserved {
    param($Layout, $Paths, $Record, $Binding, [string]$Repo, $Verification)

    Assert-Native04Digest $Paths.Preparation $Binding.preparationSha256
    Assert-Native04Digest $Paths.Settings $Binding.settingsSha256
    Assert-Native04Digest $Paths.StagedVsix $Binding.vsixSha256
    $artifacts = Read-Wp03PreparedArtifactRecord -Path $Paths.Artifacts -ExpectedSha256 $Binding.artifactsSha256
    Assert-Native04Artifacts $Repo $artifacts
    Assert-Native04DesktopOutputs $Repo $Binding.candidateCommit (Join-Path $Layout.Evidence 'desktop-outputs.json') $Verification.desktopOutputsSha256
    $workspace = Get-VSCodeWorkspaceState $Paths.Workspace
    Assert-VSCodeLaunchContract $Layout $workspace $Binding.candidateCommit $Binding.launchContractSha256
    Assert-VSCodeWorkspacePreserved -Baseline $Record.workspace -Current $workspace -LaunchContractVerified
    $contract = Read-Wp03JsonEvidence -Path $Paths.LaunchContract -Label 'Launch contract' -ExpectedSha256 $Binding.launchContractSha256
    $ordinaryDb = Join-Path $env:APPDATA 'aether\tasks.sqlite3'
    if ($contract.storageBaseline.path -ne $ordinaryDb -or (Get-Wp03PathKind $Layout.Database) -ne 'file' -or
        -not (Compare-StorageFingerprint -Expected $contract.storageBaseline -Actual (Get-StorageFingerprint $ordinaryDb)).Ok) {
        throw 'Native-04 application storage containment or preservation is unverified.'
    }
    return (Assert-OrdinaryVSCodeStatePreserved -Baseline $Record.ordinaryStateBaseline)
}

function Invoke-Native04Install {
    param($Layout, $Paths, $Evidence, $Record, $Binding, $Cli, $Inventory, [string]$Repo, [int]$TimeoutSeconds, $Verification)

    if (@([System.IO.Directory]::EnumerateFileSystemEntries($Layout.VSCodeExt)).Count -ne 1 -or
        @([System.IO.Directory]::EnumerateFileSystemEntries($Layout.VSCodeData)).Count -ne 1 -or
        @([System.IO.Directory]::EnumerateFileSystemEntries($Paths.User)).Count -ne 1 -or
        @([System.IO.Directory]::EnumerateFileSystemEntries($Layout.VSCodeSharedData)).Count -ne 0) {
        throw 'Install requires fresh isolated VS Code directories containing only the staged archive and settings.'
    }
    Assert-Native04CodeIdle
    Assert-Native04NoListener
    Assert-Native04Offline
    $installArgs = @(Get-Native04CodeArguments $Layout $Paths $Cli Install)
    $listArgs = @(Get-Native04CodeArguments $Layout $Paths $Cli List)
    Write-Native04Record $Evidence['vscode-install-attempt'] ([ordered]@{
        schema = 'wp03-vscode-install-attempt/1'; binding = $Binding; installArguments = $installArgs
        listArguments = $listArgs; authorizedAtUtc = [DateTime]::UtcNow.ToString('o')
    })
    $attemptSha = Get-Sha256 $Evidence['vscode-install-attempt']
    try {
        $installed = Invoke-Native04CodeCli $Layout $Cli $installArgs $TimeoutSeconds
        Assert-Native04CodeIdle
        Assert-Native04Offline
        $listed = Invoke-Native04CodeCli $Layout $Cli $listArgs $TimeoutSeconds
        Assert-Native04CodeIdle
        Assert-Native04Offline
        $label = Assert-Native04ListedExtension $listed.stdout
        $payload = Assert-Native04InstalledInventory $Layout $Paths $Inventory
        Assert-Native04NoListener
        $null = Test-CampaignPathBudget -CampaignRoot $Layout.Root
    } finally { $ordinary = Assert-Native04Preserved $Layout $Paths $Record $Binding $Repo $Verification }
    $null = Read-Native04Startup $Layout $Evidence $Binding.candidateCommit $Binding.preparationSha256 `
        $Binding.launchContractSha256 $Binding.desktopVerificationSha256
    Assert-Native04Digest $Evidence['vscode-install-attempt'] $attemptSha
    $receipt = [ordered]@{
        schema = 'wp03-vscode-install/1'; status = 'installed'; binding = $Binding
        attemptSha256 = $attemptSha; extension = $label; payload = $payload
        installPid = $installed.processId; installExitCode = $installed.exitCode; installElapsedMs = $installed.elapsedMs
        listPid = $listed.processId; listExitCode = $listed.exitCode; listElapsedMs = $listed.elapsedMs
        ordinaryState = $ordinary; at = [DateTime]::UtcNow.ToString('o')
    }
    Write-Native04Record $Evidence['vscode-install'] $receipt
}

function Read-Native04InstallReceipt {
    param($Layout, $Paths, $Evidence, $Binding, $Inventory, [string]$ExpectedSha256)

    if (-not (Test-Wp03HexDigest $ExpectedSha256)) { throw 'An independently reviewed -ExpectedInstallReceiptSha256 is required.' }
    $receipt = Read-Wp03JsonEvidence -Path $Evidence['vscode-install'] -Label 'Install receipt' -ExpectedSha256 $ExpectedSha256
    Assert-Native04Binding $receipt.binding $Binding
    Assert-Native04Digest $Evidence['vscode-install-attempt'] $receipt.attemptSha256
    $attempt = Read-Wp03JsonEvidence -Path $Evidence['vscode-install-attempt'] -Label 'Install attempt' -ExpectedSha256 $receipt.attemptSha256
    Assert-Native04Binding $attempt.binding $Binding
    $payload = Assert-Native04InstalledInventory $Layout $Paths $Inventory
    if ($attempt.schema -cne 'wp03-vscode-install-attempt/1' -or $receipt.schema -cne 'wp03-vscode-install/1' -or $receipt.status -cne 'installed' -or
        (ConvertFrom-Native04Utc $receipt.at) -lt (ConvertFrom-Native04Utc $attempt.authorizedAtUtc) -or
        $receipt.extension -cne "$($script:Native04ExtensionId)@$($script:Native04ExtensionVersion)" -or
        -not (Test-Native04Pid $receipt.installPid) -or -not (Test-Native04Pid $receipt.listPid) -or
        $receipt.installExitCode -isnot [int] -or $receipt.installExitCode -ne 0 -or
        $receipt.listExitCode -isnot [int] -or $receipt.listExitCode -ne 0 -or
        $receipt.payload.path -ne $payload.path -or $receipt.payload.payloadFiles -ne $payload.payloadFiles -or
        $receipt.payload.extensionsIndexSha256 -ne $payload.extensionsIndexSha256 -or $receipt.payload.manifestSha256 -ne $payload.manifestSha256) {
        throw 'Install receipt does not certify the current isolated install and inventory.'
    }
    return $receipt
}

function Assert-Native04CodeProcess {
    param($Identity, [int]$ProcessId, [string]$Executable, [string]$Sha256, [string[]]$Arguments)

    if ($null -eq $Identity -or $Identity.executablePath -ne $Executable -or $Identity.executableSha256 -ne $Sha256 -or
        -not (Test-ProcessIdentity $Identity $ProcessId)) { throw 'Isolated VS Code process identity does not match.' }
    $row = Get-CimInstance -ClassName Win32_Process -Filter "ProcessId = $ProcessId" -OperationTimeoutSec 5
    $expected = ConvertTo-Native04Arguments (@($Executable) + $Arguments)
    if ($null -eq $row -or $row.CommandLine -cne $expected) { throw 'VS Code process does not have the exact isolated GUI command line.' }
}

function Start-Native04Gui {
    param($Layout, $Paths, $Evidence, $Record, $Binding, $Cli, [string]$Repo, [string]$ExpectedInstallReceiptSha256,
        $Inventory, $Verification, [string]$ExpectedDisposableWindowsUserSid)

    Assert-Native04GuiUser $ExpectedDisposableWindowsUserSid
    Assert-Native04CodeIdle
    Assert-Native04NoListener
    Assert-Native04Offline
    $arguments = @(Get-Native04CodeArguments $Layout $Paths $Cli Gui)
    Write-Native04Record $Evidence['vscode-gui-attempt'] ([ordered]@{
        schema = 'wp03-vscode-gui-attempt/1'; binding = $Binding; installReceiptSha256 = $ExpectedInstallReceiptSha256
        arguments = $arguments; windowsUserSid = $ExpectedDisposableWindowsUserSid; authorizedAtUtc = [DateTime]::UtcNow.ToString('o')
    })
    $attemptSha = Get-Sha256 $Evidence['vscode-gui-attempt']
    $process = $null
    try {
        $process = Start-Native04CodeProcess $Layout $Cli $arguments
        $identity = Get-ProcessIdentity $process.Id
        $processRecord = [ordered]@{
            schema = 'wp03-vscode-gui-process/1'; binding = $Binding; process = $identity; processId = $process.Id
            attemptSha256 = $attemptSha; arguments = $arguments
        }
        Write-Native04Record $Evidence['vscode-gui-process'] $processRecord
        $processSha = Get-Sha256 $Evidence['vscode-gui-process']
        Assert-Native04CodeProcess $identity $process.Id $Cli.VSCodeExe $Binding.executableSha256 $arguments
        if (-not (Wait-Until -TimeoutSeconds 30 -Condition {
            $process.Refresh()
            if ($process.HasExited) { throw "VS Code exited during isolated GUI startup ($($process.ExitCode))." }
            return ($process.MainWindowHandle -ne [IntPtr]::Zero)
        })) { throw 'Isolated VS Code did not show its own window within the startup deadline.' }
        Assert-Native04CodeProcess $identity $process.Id $Cli.VSCodeExe $Binding.executableSha256 $arguments
        $allowed = @($process.Id) + @(Get-ProcessTree $process.Id -RequireObservation)
        $unexpected = @(Get-CimInstance -ClassName Win32_Process -Filter "Name = 'Code.exe' OR Name LIKE 'CodeSetup%.exe'" -OperationTimeoutSec 5 |
            Where-Object { $_.Name -ne 'Code.exe' -or $allowed -notcontains [int]$_.ProcessId -or $_.ExecutablePath -ne $Cli.VSCodeExe })
        if ($unexpected.Count) { throw 'Unexpected VS Code or updater process during isolated GUI startup.' }
        Assert-Native04NoListener
        Assert-Native04Offline
        $null = Test-CampaignPathBudget -CampaignRoot $Layout.Root
    } finally {
        if ($null -ne $process) { $process.Dispose() }
        $ordinary = Assert-Native04Preserved $Layout $Paths $Record $Binding $Repo $Verification
    }
    $null = Read-Native04Startup $Layout $Evidence $Binding.candidateCommit $Binding.preparationSha256 `
        $Binding.launchContractSha256 $Binding.desktopVerificationSha256
    $null = Read-Native04InstallReceipt $Layout $Paths $Evidence $Binding $Inventory $ExpectedInstallReceiptSha256
    Assert-Native04Digest $Evidence['vscode-gui-attempt'] $attemptSha
    Assert-Native04Digest $Evidence['vscode-gui-process'] $processSha
    Assert-Native04CodeProcess $identity $identity.processId $Cli.VSCodeExe $Binding.executableSha256 $arguments
    Write-Native04Record $Evidence['vscode-gui'] ([ordered]@{
        schema = 'wp03-vscode-gui/1'; status = 'ready'; binding = $Binding; processId = $identity.processId
        processSha256 = $processSha; installReceiptSha256 = $ExpectedInstallReceiptSha256
        launchContractSha256 = $Binding.launchContractSha256; desktopPid = $Binding.desktopPid; backendPid = $Binding.backendPid
        backendRuntimePid = $Binding.backendRuntimePid; backendInstance = $Binding.backendInstance
        workspace = $Paths.Workspace; windowsUserSid = $ExpectedDisposableWindowsUserSid; ordinaryState = $ordinary; at = [DateTime]::UtcNow.ToString('o')
    })
}

function Read-Native04GuiReceipt {
    param($Layout, $Paths, $Evidence, $Binding, $Cli, [string]$ExpectedSha256, [string]$InstallSha256, [switch]$AllowAbsent)

    if (-not (Test-Wp03HexDigest $ExpectedSha256)) { throw 'An independently reviewed -ExpectedGuiReceiptSha256 is required.' }
    $gui = Read-Wp03JsonEvidence -Path $Evidence['vscode-gui'] -Label 'Isolated GUI receipt' -ExpectedSha256 $ExpectedSha256
    Assert-Native04Binding $gui.binding $Binding
    if ($gui.schema -cne 'wp03-vscode-gui/1' -or $gui.status -cne 'ready' -or $gui.workspace -cne $Paths.Workspace -or
        $gui.installReceiptSha256 -ne $InstallSha256 -or -not (Test-Native04Pid $gui.processId)) { throw 'Invalid isolated VS Code GUI receipt.' }
    $launch = Read-Native04GuiProcess $Layout $Paths $Evidence $Binding $Cli $gui.processSha256 $InstallSha256 -AllowAbsent:$AllowAbsent
    if ($launch.Attempt.windowsUserSid -cne $gui.windowsUserSid -or $launch.ProcessRecord.processId -ne $gui.processId -or
        (ConvertFrom-Native04Utc $gui.at) -lt (ConvertFrom-Native04Utc $launch.Attempt.authorizedAtUtc)) {
        throw 'Isolated VS Code GUI receipt is not bound to the recorded process.'
    }
    return $gui
}

function Read-Native04GuiProcess {
    param($Layout, $Paths, $Evidence, $Binding, $Cli, [string]$ExpectedSha256, [string]$InstallSha256, [switch]$AllowAbsent)

    if (-not (Test-Wp03HexDigest $ExpectedSha256)) { throw 'A reviewed VS Code process record digest is required.' }
    $identity = Read-Wp03JsonEvidence -Path $Evidence['vscode-gui-process'] -Label 'Isolated VS Code identity' -ExpectedSha256 $ExpectedSha256
    Assert-Native04Binding $identity.binding $Binding
    Assert-Native04Digest $Evidence['vscode-gui-attempt'] $identity.attemptSha256
    $attempt = Read-Wp03JsonEvidence -Path $Evidence['vscode-gui-attempt'] -Label 'GUI launch attempt' -ExpectedSha256 $identity.attemptSha256
    Assert-Native04Binding $attempt.binding $Binding
    if ($attempt.schema -cne 'wp03-vscode-gui-attempt/1' -or $attempt.installReceiptSha256 -ne $InstallSha256 -or
        $identity.schema -cne 'wp03-vscode-gui-process/1' -or -not (Test-Native04Pid $identity.processId) -or
        $identity.process.processId -ne $identity.processId -or $identity.process.executablePath -ne $Cli.VSCodeExe -or
        $identity.process.executableSha256 -ne $Binding.executableSha256) {
        throw 'Isolated VS Code launch attempt does not identify the reviewed process and install receipt.'
    }
    Assert-Native04GuiUser $attempt.windowsUserSid
    $arguments = @(Get-Native04CodeArguments $Layout $Paths $Cli Gui)
    $expected = ConvertTo-Native04Arguments $arguments
    foreach ($record in @($attempt, $identity)) {
        if ($record.arguments -isnot [array] -or (ConvertTo-Native04Arguments $record.arguments) -cne $expected) {
            throw 'Isolated VS Code launch evidence does not bind the exact reviewed GUI arguments.'
        }
    }
    if (-not $AllowAbsent -or $null -ne (Get-Process -Id $identity.processId -ErrorAction SilentlyContinue)) {
        Assert-Native04CodeProcess $identity.process $identity.processId $Cli.VSCodeExe $Binding.executableSha256 $arguments
    }
    return [pscustomobject]@{ Attempt = $attempt; ProcessRecord = $identity }
}

function Assert-Native04NoListener {
    if (@(Get-Native04TcpConnections $script:ChannelPort | Where-Object { $_.LocalPort -eq $script:ChannelPort -and $_.State -eq 2 }).Count) {
        throw 'The channel already has a listener before fresh pairing.'
    }
}

function Get-Native04TcpConnections {
    param([int]$Port)
    return @(Get-CimInstance -Namespace 'Root/StandardCimv2' -ClassName MSFT_NetTCPConnection `
        -Filter "LocalPort = $Port OR RemotePort = $Port" -OperationTimeoutSec 5 -ErrorAction Stop)
}

function Get-Native04EditorPath {
    param([string]$EditorUri)

    # VS Code Uri.toString() encodes the Windows drive colon. .NET 4.x only
    # treats the file URI as a drive path when that delimiter is literal.
    if ($EditorUri -cnotmatch '\Afile:///[A-Za-z](?::|%3[aA])/') { throw 'Expected a local editor file URI.' }
    $normalized = $EditorUri -creplace '\A(file:///[A-Za-z])%3[aA]/', '$1:/'
    $editor = [Uri]::new($normalized, [UriKind]::Absolute)
    if (-not $editor.IsFile -or $editor.IsUnc -or $editor.Query -or $editor.Fragment) { throw 'Expected a local editor file URI.' }
    Assert-Wp03CanonicalPath $editor.LocalPath
    return $editor.LocalPath
}

function Assert-Native04MetadataPeer {
    param($Connections, [int]$ClientPort, [int]$BackendPid, [int[]]$CodeDescendants)

    $listeners = @($Connections | Where-Object { $_.LocalPort -eq $script:ChannelPort -and $_.State -eq 2 })
    $server = @($Connections | Where-Object { $_.LocalPort -eq $script:ChannelPort -and $_.RemotePort -eq $ClientPort -and $_.State -eq 5 })
    $client = @($Connections | Where-Object { $_.LocalPort -eq $ClientPort -and $_.RemotePort -eq $script:ChannelPort -and $_.State -eq 5 })
    if ($listeners.Count -ne 1 -or $listeners[0].LocalAddress -ne '127.0.0.1' -or $listeners[0].OwningProcess -ne $BackendPid -or
        $server.Count -ne 1 -or $client.Count -ne 1 -or $server[0].OwningProcess -ne $BackendPid -or
        $server[0].LocalAddress -ne '127.0.0.1' -or $server[0].RemoteAddress -ne '127.0.0.1' -or
        $client[0].LocalAddress -ne '127.0.0.1' -or $client[0].RemoteAddress -ne '127.0.0.1' -or
        $CodeDescendants -notcontains ([int]$client[0].OwningProcess)) {
        throw 'Authenticated metadata socket is not owned by the exact isolated VS Code tree and backend.'
    }
    return [int]$client[0].OwningProcess
}
