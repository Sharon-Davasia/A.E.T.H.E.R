# Read-only AppContainer API/host capability probe for Windows PowerShell 7+.
# This script does not create profiles, ACLs, processes, files, jobs, network
# connections, or registry keys. It reports API exports only; it is NOT proof
# that the APIs can be safely composed or that an AppContainer is sufficient.
[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
if ($PSVersionTable.PSEdition -ne 'Core' -or $PSVersionTable.PSVersion.Major -lt 7) {
    throw 'Run this read-only probe with PowerShell 7 or newer; no fallback compiler or Add-Type is used.'
}

$os = Get-CimInstance -ClassName Win32_OperatingSystem
$computer = Get-CimInstance -ClassName Win32_ComputerSystem
$processors = @(Get-CimInstance -ClassName Win32_Processor)
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = [Security.Principal.WindowsPrincipal]::new($identity)

$exports = [ordered]@{}
$systemDirectory = [Environment]::SystemDirectory
if ([string]::IsNullOrWhiteSpace($systemDirectory) -or
    -not [IO.Path]::IsPathRooted($systemDirectory)) {
    throw 'Windows system directory could not be established; probe stopped.'
}
$checks = @(
    @{ Dll = 'userenv.dll'; Name = 'CreateAppContainerProfile' },
    @{ Dll = 'userenv.dll'; Name = 'DeleteAppContainerProfile' },
    @{ Dll = 'advapi32.dll'; Name = 'OpenProcessToken' },
    @{ Dll = 'advapi32.dll'; Name = 'GetTokenInformation' },
    @{ Dll = 'advapi32.dll'; Name = 'ConvertStringSidToSidW' },
    @{ Dll = 'advapi32.dll'; Name = 'ConvertSidToStringSidW' },
    @{ Dll = 'advapi32.dll'; Name = 'SetEntriesInAclW' },
    @{ Dll = 'advapi32.dll'; Name = 'SetNamedSecurityInfoW' },
    @{ Dll = 'advapi32.dll'; Name = 'LocalFree' },
    @{ Dll = 'advapi32.dll'; Name = 'FreeSid' },
    @{ Dll = 'advapi32.dll'; Name = 'EqualSid' },
    @{ Dll = 'advapi32.dll'; Name = 'CheckTokenMembership' },
    @{ Dll = 'kernel32.dll'; Name = 'GetCurrentProcess' },
    @{ Dll = 'kernel32.dll'; Name = 'GetSystemDirectoryW' },
    @{ Dll = 'kernel32.dll'; Name = 'IsProcessInJob' },
    @{ Dll = 'kernel32.dll'; Name = 'CreatePipe' },
    @{ Dll = 'kernel32.dll'; Name = 'SetHandleInformation' },
    @{ Dll = 'kernel32.dll'; Name = 'InitializeProcThreadAttributeList' },
    @{ Dll = 'kernel32.dll'; Name = 'UpdateProcThreadAttribute' },
    @{ Dll = 'kernel32.dll'; Name = 'DeleteProcThreadAttributeList' },
    @{ Dll = 'kernel32.dll'; Name = 'CreateProcessW' },
    @{ Dll = 'kernel32.dll'; Name = 'CreateJobObjectW' },
    @{ Dll = 'kernel32.dll'; Name = 'SetInformationJobObject' },
    @{ Dll = 'kernel32.dll'; Name = 'QueryInformationJobObject' },
    @{ Dll = 'kernel32.dll'; Name = 'ResumeThread' },
    @{ Dll = 'kernel32.dll'; Name = 'WaitForSingleObject' },
    @{ Dll = 'kernel32.dll'; Name = 'TerminateJobObject' },
    @{ Dll = 'kernel32.dll'; Name = 'TerminateProcess' },
    @{ Dll = 'kernel32.dll'; Name = 'GetExitCodeProcess' },
    @{ Dll = 'kernel32.dll'; Name = 'ReadFile' },
    @{ Dll = 'kernel32.dll'; Name = 'CloseHandle' },
    @{ Dll = 'kernel32.dll'; Name = 'GetLastError' }
)

foreach ($check in $checks) {
    $dllPath = Join-Path $systemDirectory $check.Dll
    $handle = [IntPtr]::Zero
    $proc = [IntPtr]::Zero
    $loaded = [Runtime.InteropServices.NativeLibrary]::TryLoad($dllPath, [ref]$handle)
    $found = $false
    if ($loaded) {
        try {
            $found = [Runtime.InteropServices.NativeLibrary]::TryGetExport($handle, $check.Name, [ref]$proc)
        }
        finally {
            [Runtime.InteropServices.NativeLibrary]::Free($handle)
        }
    }
    $exports["$($check.Dll)!$($check.Name)"] = [bool]$found
}

$result = [ordered]@{
    schema = 'aether.appcontainer.probe.v1'
    probedAtUtc = [DateTime]::UtcNow.ToString('o')
    operatingSystem = [ordered]@{
        caption = $os.Caption
        version = $os.Version
        build = $os.BuildNumber
        architecture = $os.OSArchitecture
        productType = $os.ProductType
        hypervisorPresent = [bool]$computer.HypervisorPresent
    }
    processor = @($processors | ForEach-Object {
        [ordered]@{
            name = $_.Name
            virtualizationFirmwareEnabled = $_.VirtualizationFirmwareEnabled
            secondLevelAddressTranslationExtensions = $_.SecondLevelAddressTranslationExtensions
            vmMonitorModeExtensions = $_.VMMonitorModeExtensions
        }
    })
    caller = [ordered]@{
        administrator = $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
        powershell = $PSVersionTable.PSVersion.ToString()
    }
    nativeExports = $exports
    interpretation = @(
        'This probe only loads system DLLs and checks export names; it does not call AppContainer APIs.',
        'Export presence does not establish API contract support, privilege sufficiency, safe ACLs, network isolation, or process containment.',
        'Do not infer firmware virtualization state from processor flags while HypervisorPresent is true.',
        'A successful probe is not activation authority. Keep the runner UNAVAILABLE pending independent native review.'
    )
}
$result | ConvertTo-Json -Depth 8
