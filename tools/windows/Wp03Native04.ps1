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

function Assert-Native04DesktopIdle {
    if (@(Get-CimInstance -ClassName Win32_Process -Filter "Name = 'electron.exe'" -OperationTimeoutSec 5).Count) {
        throw 'An existing Electron process prevents a new Native-04 desktop; no process was signalled.'
    }
}

function Assert-Native04Offline {
    param($Interfaces = [Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces())

    if (@($Interfaces | Where-Object { $_.NetworkInterfaceType -ne 'Loopback' -and $_.OperationalStatus -eq 'Up' }).Count) {
        throw 'Native-04 requires a disconnected Windows environment; a non-loopback network interface is up.'
    }
}

function Get-Native04WindowsFacts {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    try {
        $sid = $identity.User.Value
        $principal = [Security.Principal.WindowsPrincipal]::new($identity)
        # /groups includes deny-only administrators in a UAC-filtered token.
        $groups = @(& (Join-Path ([Environment]::SystemDirectory) 'whoami.exe') /groups /fo csv /nh)
        if ($LASTEXITCODE -ne 0) { throw 'Cannot verify the Native-04 Windows token.' }
        $profile = (Get-ItemProperty -LiteralPath "HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\ProfileList\$sid" -Name ProfileImagePath).ProfileImagePath
        $machine = (Get-ItemProperty -LiteralPath 'HKLM:\SOFTWARE\Microsoft\Cryptography' -Name MachineGuid).MachineGuid
        if ($machine -notmatch '\A[0-9a-f-]{36}\z') { throw 'Cannot identify the reviewed Windows installation.' }
        return [pscustomobject]@{
            sid = $sid; profile = [Environment]::ExpandEnvironmentVariables($profile)
            machineSha256 = Get-StringSha256 -Text $machine.ToLowerInvariant()
            standardToken = (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator) -and
                ($groups -match '"S-1-16-8192"').Count -eq 1 -and
                ($groups -match '"S-1-5-32-544"').Count -eq 0)
        }
    } finally { $identity.Dispose() }
}

function Assert-Native04EnvironmentFacts {
    param($Review, $Facts, [string]$Root, [string]$Candidate)

    Assert-Wp03ObjectFields $Review 'Native-04 environment review' @('schema', 'root', 'candidateCommit', 'windowsUserSid',
        'profile', 'machineSha256', 'isolation', 'disposableProfileReviewed', 'boundaryReviewed', 'reviewReference', 'reviewedAtUtc')
    if ($Review.schema -cne 'wp03-native04-environment/1' -or $Review.root -cne $Root -or $Review.candidateCommit -cne $Candidate -or
        $Review.isolation -cnotin @('guest-with-no-network-adapter', 'dedicated-disconnected-windows-host') -or
        $Review.disposableProfileReviewed -isnot [bool] -or -not $Review.disposableProfileReviewed -or
        $Review.boundaryReviewed -isnot [bool] -or -not $Review.boundaryReviewed -or
        $Review.reviewReference -isnot [string] -or [string]::IsNullOrWhiteSpace($Review.reviewReference) -or
        $Review.reviewReference.Length -gt 256 -or (ConvertFrom-Native04Utc $Review.reviewedAtUtc) -gt [DateTimeOffset]::UtcNow -or
        $Review.windowsUserSid -cnotmatch '\AS-1-5-21-\d+-\d+-\d+-\d+\z' -or $Review.windowsUserSid -cne $Facts.sid -or
        -not (Test-Wp03HexDigest $Review.machineSha256) -or $Review.machineSha256 -ne $Facts.machineSha256 -or
        $Review.profile -isnot [string] -or $Review.profile -ne $Facts.profile -or -not $Facts.standardToken) {
        throw 'Native-04 requires the independently reviewed disposable Windows environment and a non-administrator medium-integrity token.'
    }
}

function Assert-Native04Environment {
    param([string]$ReviewPath, [string]$ReviewSha256, [string]$Root, [string]$Candidate)

    if (-not (Test-Wp03HexDigest $ReviewSha256)) { throw 'Native-04 requires an independently reviewed Windows environment record SHA-256.' }
    $review = Read-Wp03JsonEvidence -Path $ReviewPath -Label 'Native-04 environment review' -ExpectedSha256 $ReviewSha256
    $facts = Get-Native04WindowsFacts
    Assert-Native04EnvironmentFacts $review $facts $Root $Candidate
    if ((Get-Wp03PathKind $facts.profile) -ne 'directory' -or $env:USERPROFILE -ne $facts.profile -or
        $env:APPDATA -ne [Environment]::GetFolderPath('ApplicationData') -or
        $env:LOCALAPPDATA -ne [Environment]::GetFolderPath('LocalApplicationData')) {
        throw 'The effective Windows profile and known folders do not match this shell.'
    }
    foreach ($folder in @($env:APPDATA, $env:LOCALAPPDATA)) {
        if (-not (Test-Wp03PathWithin -Parent $facts.profile -Child $folder) -or (Get-Wp03PathKind $folder) -ne 'directory') {
            throw 'Native-04 refuses a redirected or noncanonical user profile.'
        }
    }
    Assert-Native04Offline
    return $facts.sid
}

function Open-Native04Executable {
    param([string]$Path, [string]$Sha256)

    if (-not (Test-Wp03HexDigest $Sha256) -or (Get-Wp03PathKind $Path) -ne 'file') { throw 'Missing reviewed executable identity.' }
    $file = [IO.File]::Open($Path, 'Open', 'Read', 'Read')
    try {
        if ($file.Length -gt 512MB -or (Get-FileHash -InputStream $file -Algorithm SHA256).Hash -ne $Sha256) {
            throw "Executable differs from the reviewed image: $Path"
        }
        return $file
    } catch { $file.Dispose(); throw }
}

function Get-Native04CreatedProcessIdentity {
    param($Process, [string]$Executable, [string]$Sha256)

    # Process.Start holds the creation handle; reading StartTime on that object
    # does not perform a new PID lookup. The pinned image is held through Start.
    $null = $Process.Handle
    return [pscustomobject]@{
        processId = $Process.Id; parentProcessId = $PID
        startTimeTicks = $Process.StartTime.ToUniversalTime().Ticks
        executablePath = $Executable; executableSha256 = $Sha256
    }
}

function Get-Native04ObservedExit {
    param($Process)

    if ($null -ne $Process -and $Process.WaitForExit(0)) {
        return [ordered]@{ code = $Process.ExitCode; at = $Process.ExitTime.ToUniversalTime().ToString('o') }
    }
    return $null
}

function Start-Native04CodeProcess {
    param($Layout, $Cli, [string[]]$Arguments, [switch]$CommandLine, [switch]$Operational)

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
    $image = Open-Native04Executable $Cli.VSCodeExe $Cli.VSCodeExeSha256
    try {
        if ($Operational) { Assert-Native04Offline }
        return [System.Diagnostics.Process]::Start($info)
    } finally { $image.Dispose() }
}

function Invoke-Native04CodeCli {
    param($Layout, $Cli, [string[]]$Arguments, [int]$TimeoutSeconds, $Evidence,
        [ValidateSet('install', 'list')][string]$Phase, [string]$AttemptSha256)

    $watch = [System.Diagnostics.Stopwatch]::StartNew()
    $process = $null
    $identity = $null
    $processSha = $null
    $status = 'creation-unverified'
    $pipes = @()
    $characters = 0
    try {
        $process = Start-Native04CodeProcess $Layout $Cli $Arguments -CommandLine -Operational:($null -ne $Evidence)
        $identity = Get-Native04CreatedProcessIdentity $process $Cli.VSCodeExe $Cli.VSCodeExeSha256
        if ($null -ne $Evidence) {
            $processPath = $Evidence["vscode-$Phase-process"]
            Write-Native04Record $processPath ([ordered]@{
                schema = 'wp03-vscode-cli-process/1'; phase = $Phase; attemptSha256 = $AttemptSha256
                process = $identity; arguments = $Arguments
            })
            $processSha = Get-Sha256 $processPath
            Write-Host "WP03-$($Phase.ToUpperInvariant())-PROCESS-SHA256=$processSha"
        }
        $status = 'io-unverified'
        $process.StandardInput.Close()
        $pipes = foreach ($reader in @($process.StandardOutput, $process.StandardError)) {
            $buffer = [char[]]::new(4096)
            @{ Reader = $reader; Buffer = $buffer; Text = [Text.StringBuilder]::new(); Task = $reader.ReadAsync($buffer, 0, $buffer.Length) }
        }
        while ($null -ne $pipes[0].Task -or $null -ne $pipes[1].Task) {
            if ($null -ne $Evidence) { Assert-Native04Offline }
            if ($watch.ElapsedMilliseconds -ge $TimeoutSeconds * 1000) {
                $status = 'output-timeout'
                throw "VS Code CLI PID $($process.Id) exceeded the output deadline; root is single-use."
            }
            foreach ($pipe in $pipes) {
                if ($null -eq $pipe.Task -or -not $pipe.Task.IsCompleted) { continue }
                $count = $pipe.Task.GetAwaiter().GetResult()
                if ($count -eq 0) { $pipe.Task = $null; continue }
                if ($characters + $count -gt 65536) {
                    $status = 'output-budget'
                    throw "VS Code CLI PID $($process.Id) exceeded the output budget."
                }
                $characters += $count
                [void]$pipe.Text.Append($pipe.Buffer, 0, $count)
                $pipe.Task = $pipe.Reader.ReadAsync($pipe.Buffer, 0, $pipe.Buffer.Length)
            }
            Start-Sleep -Milliseconds 10
        }
        do {
            if ($null -ne $Evidence) { Assert-Native04Offline }
            $remaining = $TimeoutSeconds * 1000 - [int]$watch.ElapsedMilliseconds
            if ($remaining -le 0) {
                $status = 'exit-timeout'
                throw "VS Code CLI PID $($process.Id) exceeded the exit deadline; root is single-use."
            }
        } until ($process.WaitForExit([Math]::Min($remaining, 50)))
        if ($process.ExitCode -ne 0) {
            $status = 'nonzero-exit'
            throw "VS Code CLI PID $($process.Id) exited $($process.ExitCode)."
        }
        $status = 'exited-zero'
        return [pscustomobject]@{ processId = $process.Id; processSha256 = $processSha; stdout = $pipes[0].Text.ToString() }
    } finally {
        try {
            if ($null -ne $Evidence) {
                $ended = Get-Native04ObservedExit $process
                Write-Native04Record $Evidence["vscode-$Phase-result"] ([ordered]@{
                    schema = 'wp03-vscode-cli-result/1'; phase = $Phase; attemptSha256 = $AttemptSha256; processSha256 = $processSha
                    processId = if ($null -ne $process) { $process.Id } else { $null }
                    status = $status; observedExit = $ended; elapsedMs = $watch.ElapsedMilliseconds; outputCharacters = $characters
                })
            }
        } finally {
            if ($null -ne $process) {
                # Release our pipe ends even on a timeout. Only the held process
                # handle can attest exit; disposing these streams does not.
                $process.StandardOutput.BaseStream.Dispose()
                $process.StandardError.BaseStream.Dispose()
                $process.Dispose()
            }
        }
    }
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

function Enter-Native04Operation {
    param([string]$Root)

    # The application installation, Windows identity and loopback port are
    # machine-wide resources. A root-local or terminal-local lock is insufficient.
    $mutex = [System.Threading.Mutex]::new($false, 'Global\AETHER-WP03-Native04')
    try {
        if (-not $mutex.WaitOne(0)) { throw "Another Native-04 operation is in progress; refusing $Root." }
        return $mutex
    } catch [System.Threading.AbandonedMutexException] {
        $mutex.ReleaseMutex()
        $mutex.Dispose()
        throw 'A Native-04 operator exited during a stage. Review the retained attempt out of band before recovery.'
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
        [string]$VerificationSha256, [string]$EnvironmentSha256, [switch]$AllowAbsent)

    if (-not (Test-Wp03HexDigest $VerificationSha256)) { throw 'An independently reviewed -ExpectedDesktopVerificationSha256 is required.' }
    $paths = Get-VSCodeCampaignPaths $Layout
    $verified = Read-Wp03JsonEvidence -Path $Evidence['desktop-verified'] -Label 'Verified desktop startup' -ExpectedSha256 $VerificationSha256
    Assert-Wp03ObjectFields $verified 'Verified desktop startup' @('schema', 'candidateCommit', 'preparationSha256', 'environmentSha256',
        'launchContractSha256', 'sessionSha256', 'startupSha256', 'desktopOutputsSha256', 'desktopAttemptSha256', 'desktopProcessSha256', 'artifactIdentitySha256',
        'backendIdentity', 'backendRuntimeIdentity')
    if ($verified.schema -cne 'wp03-desktop-verified/2' -or $verified.candidateCommit -ne $CandidateCommit -or
        $verified.environmentSha256 -ne $EnvironmentSha256 -or
        $verified.preparationSha256 -ne $PreparationSha256 -or $verified.launchContractSha256 -ne $LaunchSha256) {
        throw 'Verified desktop startup belongs to a different candidate, preparation or launch.'
    }
    foreach ($name in @('sessionSha256', 'startupSha256', 'desktopAttemptSha256', 'desktopProcessSha256', 'artifactIdentitySha256', 'desktopOutputsSha256')) {
        if (-not (Test-Wp03HexDigest $verified.$name)) { throw "Invalid verified startup digest: $name" }
    }
    $session = Read-Wp03JsonEvidence -Path $paths.Session -Label 'Desktop session' -ExpectedSha256 $verified.sessionSha256
    $startup = Read-Wp03JsonEvidence -Path $Evidence['desktop-startup'] -Label 'Authenticated desktop startup' -ExpectedSha256 $verified.startupSha256
    $attempt = Read-Wp03JsonEvidence -Path $Evidence['desktop-attempt'] -Label 'Desktop attempt' -ExpectedSha256 $verified.desktopAttemptSha256
    $created = Read-Wp03JsonEvidence -Path $Evidence['desktop-process'] -Label 'Desktop creation' -ExpectedSha256 $verified.desktopProcessSha256
    if ((Get-Wp03PathKind $Evidence['desktop-failure']) -ne 'absent') { throw 'Desktop verification conflicts with retained startup failure.' }
    Assert-Native04Digest (Join-Path $Layout.Evidence 'artifact-identity.json') $verified.artifactIdentitySha256
    Assert-Wp03ObjectFields $startup 'Authenticated desktop startup' @('schema', 'launchContractSha256', 'desktopPid',
        'backendPid', 'backendRuntimePid', 'backendInstance', 'authenticated', 'syntheticPing', 'profile', 'at')
    Assert-Native04SessionBinding $startup $startup $LaunchSha256
    if ($attempt.schema -cne 'wp03-desktop-attempt/2' -or $attempt.candidateCommit -ne $CandidateCommit -or
        $attempt.environmentSha256 -ne $EnvironmentSha256 -or $created.schema -cne 'wp03-desktop-process/1' -or
        $created.launchContractSha256 -ne $LaunchSha256 -or $created.attemptSha256 -ne $verified.desktopAttemptSha256 -or
        $created.process.processId -ne $session.electronIdentity.processId -or $created.process.startTimeTicks -ne $session.electronIdentity.startTimeTicks -or
        $created.process.executablePath -ne $session.electronIdentity.executablePath -or $created.process.executableSha256 -ne $attempt.electronSha256 -or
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
        $Startup, $Layout, $Paths, $CodeIdentity, [string]$EnvironmentSha256, [string]$WindowsUserSid)

    return [ordered]@{
        root = $Layout.Root; workspace = $Paths.Workspace; candidateCommit = $CandidateCommit
        preparationSha256 = $PreparationSha256; artifactsSha256 = $Record.preparedRecord.sha256
        environmentSha256 = $EnvironmentSha256; windowsUserSid = $WindowsUserSid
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
    param($Layout, $Paths, $Record, $Binding, [string]$Repo, $Verification, [switch]$AllowMissingDatabase)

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
    $databaseKind = Get-Wp03PathKind $Layout.Database
    if ($contract.storageBaseline.path -ne $ordinaryDb -or ($databaseKind -ne 'file' -and -not ($AllowMissingDatabase -and $databaseKind -eq 'absent')) -or
        -not (Compare-StorageFingerprint -Expected $contract.storageBaseline -Actual (Get-StorageFingerprint $ordinaryDb)).Ok) {
        throw 'Native-04 application storage containment or preservation is unverified.'
    }
    return (Assert-OrdinaryVSCodeStatePreserved -Baseline $Record.ordinaryStateBaseline)
}

function Invoke-Native04Install {
    param($Layout, $Paths, $Evidence, $Record, $Binding, $Cli, $Inventory, [string]$Repo, [int]$TimeoutSeconds, $Verification)

    foreach ($name in @('vscode-install-attempt', 'vscode-install-process', 'vscode-install-result', 'vscode-list-attempt',
            'vscode-list-process', 'vscode-list-result', 'vscode-install')) {
        if ((Get-Wp03PathKind $Evidence[$name]) -ne 'absent') { throw 'VS Code installation is single-use; preserve the earlier attempt.' }
    }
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
        schema = 'wp03-vscode-install-attempt/2'; binding = $Binding; installArguments = $installArgs
        listArguments = $listArgs; authorizedAtUtc = [DateTime]::UtcNow.ToString('o')
    })
    $attemptSha = Get-Sha256 $Evidence['vscode-install-attempt']
    try {
        $installed = Invoke-Native04CodeCli $Layout $Cli $installArgs $TimeoutSeconds $Evidence install $attemptSha
        Assert-Native04CodeIdle
        Assert-Native04Offline
        $installResultSha = Get-Sha256 $Evidence['vscode-install-result']
        Write-Native04Record $Evidence['vscode-list-attempt'] ([ordered]@{
            schema = 'wp03-vscode-list-attempt/1'; installAttemptSha256 = $attemptSha; installResultSha256 = $installResultSha
            at = [DateTime]::UtcNow.ToString('o')
        })
        $listAttemptSha = Get-Sha256 $Evidence['vscode-list-attempt']
        $listed = Invoke-Native04CodeCli $Layout $Cli $listArgs $TimeoutSeconds $Evidence list $listAttemptSha
        Assert-Native04CodeIdle
        Assert-Native04Offline
        $label = Assert-Native04ListedExtension $listed.stdout
        $payload = Assert-Native04InstalledInventory $Layout $Paths $Inventory
        Assert-Native04NoListener
        $null = Test-CampaignPathBudget -CampaignRoot $Layout.Root
    } finally { $ordinary = Assert-Native04Preserved $Layout $Paths $Record $Binding $Repo $Verification }
    $null = Read-Native04Startup $Layout $Evidence $Binding.candidateCommit $Binding.preparationSha256 `
        $Binding.launchContractSha256 $Binding.desktopVerificationSha256 $Binding.environmentSha256
    Assert-Native04Digest $Evidence['vscode-install-attempt'] $attemptSha
    Assert-Native04Offline
    $receipt = [ordered]@{
        schema = 'wp03-vscode-install/2'; status = 'installed'; binding = $Binding
        attemptSha256 = $attemptSha; extension = $label; payload = $payload
        installProcessSha256 = $installed.processSha256; installResultSha256 = $installResultSha
        listAttemptSha256 = $listAttemptSha; listProcessSha256 = $listed.processSha256; listResultSha256 = Get-Sha256 $Evidence['vscode-list-result']
        ordinaryState = $ordinary; at = [DateTime]::UtcNow.ToString('o')
    }
    $null = Read-Native04InstallHistory $Evidence $Binding $receipt.attemptSha256 $receipt.installProcessSha256 `
        $receipt.installResultSha256 $receipt.listAttemptSha256 $receipt.listProcessSha256 $receipt.listResultSha256 -RequireSuccess
    Write-Native04Record $Evidence['vscode-install'] $receipt
}

function Read-Native04CliEvidence {
    param($Evidence, $Binding, [string]$Phase, [string]$AttemptSha, $Arguments, [DateTimeOffset]$StartedAt,
        [string]$ProcessSha, [string]$ResultSha)

    if (-not (Test-Wp03HexDigest $ProcessSha)) { throw "No reviewed VS Code $Phase process identity; cleanup is unverified." }
    $created = Read-Wp03JsonEvidence -Path $Evidence["vscode-$Phase-process"] -Label 'VS Code CLI creation' -ExpectedSha256 $ProcessSha
    if ($created.schema -cne 'wp03-vscode-cli-process/1' -or $created.phase -cne $Phase -or $created.attemptSha256 -ne $AttemptSha -or
        $created.arguments -isnot [array] -or (ConvertTo-Native04Arguments $created.arguments) -cne (ConvertTo-Native04Arguments $Arguments)) {
        throw 'VS Code CLI creation is not bound to the reviewed attempt and arguments.'
    }
    $identity = $created.process
    if (-not (Test-Native04Pid $identity.processId) -or -not (Test-Native04Pid $identity.parentProcessId) -or
        $identity.startTimeTicks -isnot [long] -or $identity.startTimeTicks -lt $StartedAt.UtcDateTime.Ticks -or
        $identity.startTimeTicks -gt [DateTime]::UtcNow.Ticks -or $identity.executablePath -ne $Binding.executable -or
        $identity.executableSha256 -ne $Binding.executableSha256) { throw 'VS Code CLI process identity differs from the reviewed launch.' }

    $result = $null
    if ($ResultSha) {
        $result = Read-Wp03JsonEvidence -Path $Evidence["vscode-$Phase-result"] -Label 'VS Code CLI result' -ExpectedSha256 $ResultSha
        if ($result.schema -cne 'wp03-vscode-cli-result/1' -or $result.phase -cne $Phase -or $result.attemptSha256 -ne $AttemptSha -or
            $result.processSha256 -ne $ProcessSha -or $result.processId -ne $identity.processId -or
            $result.status -cnotin @('io-unverified', 'output-timeout', 'output-budget', 'exit-timeout', 'nonzero-exit', 'exited-zero')) {
            throw 'VS Code CLI result does not bind the reviewed process.'
        }
        if ($null -ne $result.observedExit -and ($result.observedExit.code -isnot [int] -or
            (ConvertFrom-Native04Utc $result.observedExit.at).UtcDateTime.Ticks -lt $identity.startTimeTicks)) {
            throw 'VS Code CLI result has invalid exit evidence.'
        }
    }
    return [pscustomobject]@{ Phase = $Phase; Identity = $identity; Arguments = $created.arguments; Result = $result }
}

function Read-Native04InstallHistory {
    param($Evidence, $Binding, [string]$AttemptSha, [string]$InstallProcessSha, [string]$InstallResultSha,
        [string]$ListAttemptSha, [string]$ListProcessSha, [string]$ListResultSha, [switch]$RequireSuccess)

    if (-not (Test-Wp03HexDigest $AttemptSha)) { throw 'A reviewed install attempt digest is required.' }
    $attempt = Read-Wp03JsonEvidence -Path $Evidence['vscode-install-attempt'] -Label 'Install attempt' -ExpectedSha256 $AttemptSha
    Assert-Native04Binding $attempt.binding $Binding
    if ($attempt.schema -cne 'wp03-vscode-install-attempt/2' -or $attempt.installArguments -isnot [array] -or
        $attempt.listArguments -isnot [array]) { throw 'Invalid Native-04 install attempt.' }
    $authorized = ConvertFrom-Native04Utc $attempt.authorizedAtUtc
    if ($authorized -gt [DateTimeOffset]::UtcNow) { throw 'Invalid Native-04 install attempt time.' }
    $install = Read-Native04CliEvidence $Evidence $Binding install $AttemptSha $attempt.installArguments $authorized $InstallProcessSha $InstallResultSha
    $records = @($install)
    if ($ListAttemptSha) {
        $listAttempt = Read-Wp03JsonEvidence -Path $Evidence['vscode-list-attempt'] -Label 'List attempt' -ExpectedSha256 $ListAttemptSha
        $listAt = ConvertFrom-Native04Utc $listAttempt.at
        if ($listAttempt.schema -cne 'wp03-vscode-list-attempt/1' -or $listAttempt.installAttemptSha256 -ne $AttemptSha -or
            $listAttempt.installResultSha256 -ne $InstallResultSha -or $null -eq $install.Result -or $install.Result.status -cne 'exited-zero' -or
            $null -eq $install.Result.observedExit -or $install.Result.observedExit.code -ne 0 -or
            $listAt -lt (ConvertFrom-Native04Utc $install.Result.observedExit.at)) { throw 'VS Code listing does not follow the verified install child exit.' }
        $records += Read-Native04CliEvidence $Evidence $Binding list $ListAttemptSha $attempt.listArguments $listAt $ListProcessSha $ListResultSha
    } elseif ($ListProcessSha -or $ListResultSha -or $RequireSuccess) { throw 'Missing reviewed VS Code list attempt.' }
    if ($RequireSuccess -and @($records | Where-Object { $null -eq $_.Result -or $_.Result.status -cne 'exited-zero' -or
            $null -eq $_.Result.observedExit -or $_.Result.observedExit.code -ne 0 }).Count) { throw 'Install receipt requires two observed successful CLI exits.' }
    return $records
}

function Read-Native04InstallReceipt {
    param($Layout, $Paths, $Evidence, $Binding, $Inventory, [string]$ExpectedSha256)

    if (-not (Test-Wp03HexDigest $ExpectedSha256)) { throw 'An independently reviewed -ExpectedInstallReceiptSha256 is required.' }
    $receipt = Read-Wp03JsonEvidence -Path $Evidence['vscode-install'] -Label 'Install receipt' -ExpectedSha256 $ExpectedSha256
    Assert-Native04Binding $receipt.binding $Binding
    $history = @(Read-Native04InstallHistory $Evidence $Binding $receipt.attemptSha256 $receipt.installProcessSha256 `
        $receipt.installResultSha256 $receipt.listAttemptSha256 $receipt.listProcessSha256 $receipt.listResultSha256 -RequireSuccess)
    $payload = Assert-Native04InstalledInventory $Layout $Paths $Inventory
    if ($receipt.schema -cne 'wp03-vscode-install/2' -or $receipt.status -cne 'installed' -or
        (ConvertFrom-Native04Utc $receipt.at) -lt (ConvertFrom-Native04Utc $history[1].Result.observedExit.at) -or
        $receipt.extension -cne "$($script:Native04ExtensionId)@$($script:Native04ExtensionVersion)" -or
        $receipt.payload.path -ne $payload.path -or $receipt.payload.payloadFiles -ne $payload.payloadFiles -or
        $receipt.payload.extensionsIndexSha256 -ne $payload.extensionsIndexSha256 -or $receipt.payload.manifestSha256 -ne $payload.manifestSha256) {
        throw 'Install receipt does not certify the current isolated install and inventory.'
    }
    return $receipt
}

function Assert-Native04ProcessCommand {
    param($Identity, [int]$ProcessId, [string]$Executable, [string]$Sha256, [string[]]$Arguments, $Process)

    if ($null -eq $Identity -or $Identity.executablePath -ne $Executable -or $Identity.executableSha256 -ne $Sha256 -or
        -not (Test-ProcessIdentity $Identity $ProcessId -Process $Process)) { throw 'Isolated process identity does not match.' }
    $row = Get-CimInstance -ClassName Win32_Process -Filter "ProcessId = $ProcessId" -OperationTimeoutSec 5 -ErrorAction Stop
    $suffix = ' ' + (ConvertTo-Native04Arguments $Arguments)
    if ($null -eq $row -or $row.ParentProcessId -ne $Identity.parentProcessId -or
        $row.CommandLine -cnotin @(('"' + $Executable + '"' + $suffix), ($Executable + $suffix))) {
        throw 'Process does not have the exact isolated launch command line and parent.'
    }
}

function Start-Native04Gui {
    param($Layout, $Paths, $Evidence, $Record, $Binding, $Cli, [string]$Repo, [string]$ExpectedInstallReceiptSha256,
        $Inventory, $Verification)

    foreach ($name in @('vscode-gui-attempt', 'vscode-gui-process', 'vscode-gui-failure', 'vscode-gui')) {
        if ((Get-Wp03PathKind $Evidence[$name]) -ne 'absent') { throw 'VS Code GUI launch is single-use; preserve the earlier attempt.' }
    }
    Assert-Native04CodeIdle
    Assert-Native04NoListener
    Assert-Native04Offline
    $arguments = @(Get-Native04CodeArguments $Layout $Paths $Cli Gui)
    Write-Native04Record $Evidence['vscode-gui-attempt'] ([ordered]@{
        schema = 'wp03-vscode-gui-attempt/1'; binding = $Binding; installReceiptSha256 = $ExpectedInstallReceiptSha256
        arguments = $arguments; windowsUserSid = $Binding.windowsUserSid; authorizedAtUtc = [DateTime]::UtcNow.ToString('o')
    })
    $attemptSha = Get-Sha256 $Evidence['vscode-gui-attempt']
    $process = $null
    $processSha = $null
    $verified = $false
    try {
        $process = Start-Native04CodeProcess $Layout $Cli $arguments -Operational
        $identity = Get-Native04CreatedProcessIdentity $process $Cli.VSCodeExe $Binding.executableSha256
        $processRecord = [ordered]@{
            schema = 'wp03-vscode-gui-process/1'; binding = $Binding; process = $identity; processId = $process.Id
            attemptSha256 = $attemptSha; arguments = $arguments
        }
        Write-Native04Record $Evidence['vscode-gui-process'] $processRecord
        $processSha = Get-Sha256 $Evidence['vscode-gui-process']
        Write-Host "WP03-GUI-PROCESS-SHA256=$processSha"
        Assert-Native04ProcessCommand $identity $process.Id $Cli.VSCodeExe $Binding.executableSha256 $arguments -Process $process
        if (-not (Wait-Until -TimeoutSeconds 30 -Condition {
            Assert-Native04Offline
            $process.Refresh()
            if ($process.HasExited) { throw "VS Code exited during isolated GUI startup ($($process.ExitCode))." }
            return ($process.MainWindowHandle -ne [IntPtr]::Zero)
        })) { throw 'Isolated VS Code did not show its own window within the startup deadline.' }
        $allowed = @($process.Id) + @(Get-ProcessTree $process.Id -RequireObservation)
        $unexpected = @(Get-CimInstance -ClassName Win32_Process -Filter "Name = 'Code.exe' OR Name LIKE 'CodeSetup%.exe'" -OperationTimeoutSec 5 |
            Where-Object { $_.Name -ne 'Code.exe' -or $allowed -notcontains [int]$_.ProcessId -or $_.ExecutablePath -ne $Cli.VSCodeExe })
        if ($unexpected.Count) { throw 'Unexpected VS Code or updater process during isolated GUI startup.' }
        Assert-Native04NoListener
        $null = Test-CampaignPathBudget -CampaignRoot $Layout.Root
        $ordinary = Assert-Native04Preserved $Layout $Paths $Record $Binding $Repo $Verification
        $null = Read-Native04Startup $Layout $Evidence $Binding.candidateCommit $Binding.preparationSha256 `
            $Binding.launchContractSha256 $Binding.desktopVerificationSha256 $Binding.environmentSha256
        $null = Read-Native04InstallReceipt $Layout $Paths $Evidence $Binding $Inventory $ExpectedInstallReceiptSha256
        Assert-Native04Digest $Evidence['vscode-gui-attempt'] $attemptSha
        Assert-Native04Digest $Evidence['vscode-gui-process'] $processSha
        Assert-Native04ProcessCommand $identity $process.Id $Cli.VSCodeExe $Binding.executableSha256 $arguments -Process $process
        Assert-Native04Offline
        Write-Native04Record $Evidence['vscode-gui'] ([ordered]@{
            schema = 'wp03-vscode-gui/1'; status = 'ready'; binding = $Binding; processId = $identity.processId
            processSha256 = $processSha; installReceiptSha256 = $ExpectedInstallReceiptSha256
            launchContractSha256 = $Binding.launchContractSha256; desktopPid = $Binding.desktopPid; backendPid = $Binding.backendPid
            backendRuntimePid = $Binding.backendRuntimePid; backendInstance = $Binding.backendInstance
            workspace = $Paths.Workspace; windowsUserSid = $Binding.windowsUserSid; ordinaryState = $ordinary; at = [DateTime]::UtcNow.ToString('o')
        })
        $verified = $true
    } finally {
        try {
            if (-not $verified) {
                Write-Native04Record $Evidence['vscode-gui-failure'] ([ordered]@{
                    schema = 'wp03-vscode-gui-failure/1'; attemptSha256 = $attemptSha; processSha256 = $processSha
                    observedExit = Get-Native04ObservedExit $process; at = [DateTime]::UtcNow.ToString('o')
                })
            }
        } finally { if ($null -ne $process) { $process.Dispose() } }
    }
}

function Read-Native04GuiReceipt {
    param($Layout, $Paths, $Evidence, $Binding, $Cli, [string]$ExpectedSha256, [string]$InstallSha256, [switch]$AllowAbsent)

    if (-not (Test-Wp03HexDigest $ExpectedSha256)) { throw 'An independently reviewed -ExpectedGuiReceiptSha256 is required.' }
    $gui = Read-Wp03JsonEvidence -Path $Evidence['vscode-gui'] -Label 'Isolated GUI receipt' -ExpectedSha256 $ExpectedSha256
    if ((Get-Wp03PathKind $Evidence['vscode-gui-failure']) -ne 'absent') { throw 'GUI verification conflicts with retained startup failure.' }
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
        $attempt.windowsUserSid -cne $Binding.windowsUserSid -or
        $identity.schema -cne 'wp03-vscode-gui-process/1' -or -not (Test-Native04Pid $identity.processId) -or
        -not (Test-Native04Pid $identity.process.parentProcessId) -or $identity.process.startTimeTicks -isnot [long] -or
        $identity.process.startTimeTicks -lt (ConvertFrom-Native04Utc $attempt.authorizedAtUtc).UtcDateTime.Ticks -or
        $identity.process.startTimeTicks -gt [DateTime]::UtcNow.Ticks -or
        $identity.process.processId -ne $identity.processId -or $identity.process.executablePath -ne $Cli.VSCodeExe -or
        $identity.process.executableSha256 -ne $Binding.executableSha256) {
        throw 'Isolated VS Code launch attempt does not identify the reviewed process and install receipt.'
    }
    $arguments = @(Get-Native04CodeArguments $Layout $Paths $Cli Gui)
    $expected = ConvertTo-Native04Arguments $arguments
    foreach ($record in @($attempt, $identity)) {
        if ($record.arguments -isnot [array] -or (ConvertTo-Native04Arguments $record.arguments) -cne $expected) {
            throw 'Isolated VS Code launch evidence does not bind the exact reviewed GUI arguments.'
        }
    }
    if (-not $AllowAbsent) {
        Assert-Native04ProcessCommand $identity.process $identity.processId $Cli.VSCodeExe $Binding.executableSha256 $arguments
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
