<#
.SYNOPSIS
    WP03 stage 0: create a fresh, isolated campaign root.

.DESCRIPTION
    Creates ``<Parent>\AETHER-Phase2-Fixture-<label>-<utc>`` with the exact
    layout the backend's own ``fixture_layout()`` validates:

        <root>\project\    mutable synthetic project material
        <root>\storage\    private application persistence
        <root>\evidence\   campaign evidence (JSONL + records)

    The directory is created only if it does not already exist, and the
    parent is never created implicitly: the operator must choose an explicit
    absolute location (for example on a scratch drive) and create it first.

.PARAMETER Parent
    Absolute path to an existing directory that will hold the campaign root.

.PARAMETER Label
    Short label, [A-Za-z0-9-] only, used in the root directory name.

.EXAMPLE
    .\New-CampaignRoot.ps1 -Parent D:\aether-campaign -Label cp13

.NOTES
    Exit codes
      0   campaign root created (path printed on the last line)
      40  invalid parent / label / existing root
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Parent,
    [Parameter(Mandatory = $true)][string]$Label
)

. "$PSScriptRoot\Wp03AcceptanceCommon.ps1"

if ($Label -notmatch '^[A-Za-z0-9-]{1,40}$') {
    Stop-Campaign -Message "Label must match [A-Za-z0-9-]{1,40} (got '$Label')" -Code 40
}
if (-not [System.IO.Path]::IsPathRooted($Parent)) {
    Stop-Campaign -Message "Parent must be an absolute path (got '$Parent')" -Code 40
}

Write-Banner 'WP03 acceptance stage 0: campaign root'

try {
    $root = New-CampaignRoot -Parent $Parent -Label $Label
}
catch {
    Stop-Campaign -Message $_.Exception.Message -Code 40
}

$layout = Get-CampaignLayout -CampaignRoot $root
Write-Pass "created $($layout.Root)"
Write-Observed "project   $($layout.Project)"
Write-Observed "storage   $($layout.Storage)"
Write-Observed "evidence  $($layout.Evidence)"

if (Test-ReparsePointOnPath $layout.Root) {
    Stop-Campaign -Message 'the created campaign root contains a reparse point' -Code 40
}
Write-Pass 'no reparse point in the campaign root'

Write-Evidence -CampaignRoot $layout.Root -Stage 'root' -Status 'created' -Data @{
    root = $layout.Root
}

Write-Host ''
Write-Host "campaign root: $($layout.Root)" -ForegroundColor Gray

# The machine-readable contract, on the success stream and on one line.
#
# The path used to be emitted with Write-Host, which is the host stream, not the
# success stream. A caller that captured this script's output therefore saw
# nothing usable, while a human saw the path perfectly well -- the failure was
# invisible from the console and fatal to the pipeline.
#
# The prefix makes the line unambiguous: an embedded transcript, a warning or a
# banner cannot be mistaken for it, and a caller that finds no such line has an
# error it can state rather than a $null it can pass downstream.
Write-Output "WP03-CAMPAIGN-ROOT=$($layout.Root)"
exit 0
