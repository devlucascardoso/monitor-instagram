param(
    [string]$TaskName = "MonitorInstagramStories",
    [string]$WrapperPath = (Join-Path $PSScriptRoot "run_stories_job.ps1"),
    [switch]$WakeToRun,
    [switch]$Force
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

if (-not (Get-Command Register-ScheduledTask -ErrorAction SilentlyContinue)) {
    throw "Modulo ScheduledTasks nao disponivel neste sistema."
}

if (-not (Test-Path -Path $WrapperPath)) {
    throw "Wrapper nao encontrado: $WrapperPath"
}

$resolvedWrapperPath = (Resolve-Path -Path $WrapperPath).Path
$powerShellExe = if (Get-Command pwsh -ErrorAction SilentlyContinue) {
    (Get-Command pwsh).Source
} else {
    "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
}

$arguments = "-NoProfile -ExecutionPolicy Bypass -File `"$resolvedWrapperPath`""
$action = New-ScheduledTaskAction -Execute $powerShellExe -Argument $arguments
$triggers = @(
    (New-ScheduledTaskTrigger -Daily -At "10:00"),
    (New-ScheduledTaskTrigger -Daily -At "22:00")
)
$settings = New-ScheduledTaskSettingsSet `
    -MultipleInstances IgnoreNew `
    -StartWhenAvailable `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -WakeToRun:$WakeToRun

$userId = if ([string]::IsNullOrWhiteSpace($env:USERDOMAIN)) {
    $env:USERNAME
} else {
    "$($env:USERDOMAIN)\$($env:USERNAME)"
}
$principal = New-ScheduledTaskPrincipal -UserId $userId -LogonType Interactive -RunLevel Limited

$existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if ($existing) {
    if (-not $Force) {
        throw "Task '$TaskName' ja existe. Rode novamente com -Force para substituir."
    }
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
}

Register-ScheduledTask `
    -TaskName $TaskName `
    -Description "Stories downloader 2x por dia (10:00 e 22:00) com retry/backoff/alerta." `
    -Action $action `
    -Trigger $triggers `
    -Settings $settings `
    -Principal $principal | Out-Null

$task = Get-ScheduledTask -TaskName $TaskName
$taskInfo = Get-ScheduledTaskInfo -TaskName $TaskName

Write-Output "Task registrada com sucesso:"
Write-Output "  Name: $($task.TaskName)"
Write-Output "  Wrapper: $resolvedWrapperPath"
Write-Output "  Triggers: 10:00 e 22:00 (diario)"
Write-Output "  LastRunTime: $($taskInfo.LastRunTime)"
Write-Output "  NextRunTime: $($taskInfo.NextRunTime)"
Write-Output "Para remover: Unregister-ScheduledTask -TaskName `"$TaskName`" -Confirm:`$false"
