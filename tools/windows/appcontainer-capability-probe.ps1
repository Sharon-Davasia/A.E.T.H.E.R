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
$checks = @(
    @{ Dll = 'userenv.dll'; Name = 'CreateAppContainerProfile' },
    @{ Dll = 'userenv.dll'; Name = 'DeriveAppContainerSidFromAppContainerName' },
    @{ Dll = 'userenv.dll'; Name = 'DeleteAppContainerProfile' },
    @{ Dll = 'userenv.dll'; Name = 'GetAppContainerFolderPath' },
    @{ Dll = 'kernelbase.dll'; Name = 'InitializeProcThreadAttributeList' },
    @{ Dll = 'kernelbase.dll'; Name = 'UpdateProcThreadAttribute' },
    @{ Dll = 'kernelbase.dll'; Name = 'CreateProcessW' },
    @{ Dll = 'kernelbase.dll'; Name = 'CreateJobObjectW' },
    @{ Dll = 'kernelbase.dll'; Name = 'SetInformationJobObject' },
    @{ Dll = 'kernelbase.dll'; Name = 'AssignProcessToJobObject' },
    @{ Dll = 'advapi32.dll'; Name = 'SetEntriesInAclW' },
    @{ Dll = 'advapi32.dll'; Name = 'SetNamedSecurityInfoW' },
    @{ Dll = 'advapi32.dll'; Name = 'CreateRestrictedToken' },
    @{ Dll = 'advapi32.dll'; Name = 'GetTokenInformation' }
)

foreach ($check in $checks) {
    $handle = [IntPtr]::Zero
    $proc = [IntPtr]::Zero
    $loaded = [Runtime.InteropServices.NativeLibrary]::TryLoad($check.Dll, [ref]$handle)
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
