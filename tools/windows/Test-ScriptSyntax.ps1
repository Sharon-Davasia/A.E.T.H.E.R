<#
.SYNOPSIS
    WP03 CP14: PowerShell 5.1 syntax-only validation for the campaign scripts.

.DESCRIPTION
    Parses every campaign script with the Windows PowerShell parser and
    reports syntax errors. It does NOT execute any script, does not build
    anything, does not launch anything and does not touch a campaign root.

    Why this exists: the Arena development host has no PowerShell, so no
    automated gate there parses these files. The `.ps1` scripts are guarded by
    structural tests that read text, which cannot tell whether the text is
    valid PowerShell.

    The OWNER has run this stage on Windows: candidate 4e9cc78, Windows
    PowerShell 5.1.26100.9818, 9 scripts, 0 failed, no campaign executed (see
    docs/engineering/WP03_WINDOWS_SYNTAX_EVIDENCE.md). That result covers those
    bytes only. Any script edited since has an unknown parse status until this
    stage is re-run, which is why the stage must be re-run for each candidate
    rather than cited once.

    This stage proves *syntax*, and nothing else. A clean result does not mean
    the scripts work; it means they can be loaded.

.PARAMETER Path
    Directory containing the campaign scripts. Defaults to this directory.

.EXAMPLE
    powershell -NoProfile -File .\Test-ScriptSyntax.ps1

.NOTES
    Exit codes
      0   every file parsed without error
      10  at least one file failed to parse
      11  the parser is unavailable (wrong host / PS version)

    Must be run with Windows PowerShell 5.1 for a 5.1-fidelity result. Running
    it under PowerShell 7 proves 7 syntax, not 5.1.
#>
[CmdletBinding()]
param(
    [string]$Path = $PSScriptRoot
)

$ErrorActionPreference = 'Stop'

Write-Host 'WP03 CP14: script syntax validation (no execution)' -ForegroundColor Cyan
Write-Host ''

if ($PSVersionTable.PSVersion.Major -ne 5) {
    Write-Host ('WARNING: running under PowerShell {0}.{1}; 5.1 fidelity requires Windows PowerShell 5.1.' -f
        $PSVersionTable.PSVersion.Major, $PSVersionTable.PSVersion.Minor) -ForegroundColor Yellow
}

$parserType = [System.Management.Automation.Language.Parser]
if ($null -eq $parserType) {
    Write-Host 'the PowerShell language parser is unavailable in this host' -ForegroundColor Red
    exit 11
}

$files = @(Get-ChildItem -LiteralPath $Path -Filter '*.ps1' -File | Sort-Object Name)
if ($files.Count -eq 0) {
    Write-Host "no .ps1 files found under $Path" -ForegroundColor Red
    exit 10
}

$failed = 0
foreach ($file in $files) {
    $tokens = $null
    $errors = $null
    try {
        [void]$parserType::ParseFile($file.FullName, [ref]$tokens, [ref]$errors)
    }
    catch {
        Write-Host ("FAIL  {0}  (parser threw: {1})" -f $file.Name, $_.Exception.Message) -ForegroundColor Red
        $failed++
        continue
    }

    if ($null -eq $errors -or $errors.Count -eq 0) {
        Write-Host ("PASS  {0}  ({1} tokens)" -f $file.Name, @($tokens).Count) -ForegroundColor Green
        continue
    }

    $failed++
    Write-Host ("FAIL  {0}  ({1} error(s))" -f $file.Name, $errors.Count) -ForegroundColor Red
    foreach ($error in $errors) {
        Write-Host ("        line {0} col {1}: {2}" -f
            $error.Extent.StartLineNumber, $error.Extent.StartColumnNumber, $error.Message) -ForegroundColor Red
    }
}

Write-Host ''
Write-Host ("{0} file(s), {1} failed" -f $files.Count, $failed) -ForegroundColor Gray
if ($failed -gt 0) {
    Write-Host 'SYNTAX VALIDATION FAILED - do not run a campaign from this checkout' -ForegroundColor Red
    exit 10
}

Write-Host 'Syntax valid. This proves the files parse, NOT that a campaign works.' -ForegroundColor Green
exit 0
