# Backward-compatibility shim.
# Implementation lives in scripts/windows/register_stories_task.ps1.
param(
    [string]$TaskName = "MonitorInstagramStories",
    [string]$WrapperPath = (Join-Path $PSScriptRoot "run_stories_job.ps1"),
    [string]$LauncherPath = "",
    [ValidateSet("TwiceDaily", "Hourly")]
    [string]$Schedule = "TwiceDaily",
    [string[]]$AtTimes = @("10:00", "22:00"),
    [int]$HourlyIntervalHours = 1,
    [bool]$AddLogonTrigger = $true,
    [switch]$WakeToRun,
    [switch]$Force
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$targetScript = Join-Path $PSScriptRoot "scripts\\windows\\register_stories_task.ps1"
if (-not (Test-Path -LiteralPath $targetScript)) {
    throw "Script alvo nao encontrado: '$targetScript'"
}

& $targetScript `
    -TaskName $TaskName `
    -WrapperPath $WrapperPath `
    -LauncherPath $LauncherPath `
    -Schedule $Schedule `
    -AtTimes $AtTimes `
    -HourlyIntervalHours $HourlyIntervalHours `
    -AddLogonTrigger $AddLogonTrigger `
    -WakeToRun:$WakeToRun `
    -Force:$Force

exit $LASTEXITCODE

