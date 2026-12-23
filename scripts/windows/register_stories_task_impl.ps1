param(
    [string]$TaskName = "MonitorInstagramStories",
    [string]$WrapperPath = (Join-Path $PSScriptRoot "run_stories_job.ps1"),
    [string[]]$WrapperArgs = @(),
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

if (-not (Get-Command Register-ScheduledTask -ErrorAction SilentlyContinue)) {
    throw "Modulo ScheduledTasks nao disponivel neste sistema."
}

if (-not (Test-Path -Path $WrapperPath)) {
    throw "Wrapper nao encontrado: $WrapperPath"
}

$resolvedWrapperPath = (Resolve-Path -Path $WrapperPath).Path
$wrapperArgText = ""
foreach ($arg in $WrapperArgs) {
    $wrapperArgText += " `"$(([string]$arg).Replace('"', '\"'))`""
}
$resolvedLauncherPath = ""
if (-not [string]::IsNullOrWhiteSpace($LauncherPath) -and (Test-Path -LiteralPath $LauncherPath)) {
    $resolvedLauncherPath = (Resolve-Path -Path $LauncherPath).Path
} else {
    $candidateLaunchers = @(
        (Join-Path (Split-Path -Path $resolvedWrapperPath -Parent) "run_stories_job_silent.vbs"),
        (Join-Path $PSScriptRoot "run_stories_job_silent.vbs")
    )
    foreach ($candidateVbs in $candidateLaunchers) {
        if (Test-Path -LiteralPath $candidateVbs) {
            $resolvedLauncherPath = (Resolve-Path -Path $candidateVbs).Path
            break
        }
    }
}

function New-DailyTriggerFromTimeString {
    param([string]$TimeString)
    if ([string]::IsNullOrWhiteSpace($TimeString)) {
        throw "Horario invalido: vazio."
    }
    if ($TimeString -notmatch "^\d{1,2}:\d{2}$") {
        throw "Horario invalido: '$TimeString' (use HH:mm)."
    }

    $parts = $TimeString.Split(":")
    $hour = [int]$parts[0]
    $minute = [int]$parts[1]
    if ($hour -lt 0 -or $hour -gt 23 -or $minute -lt 0 -or $minute -gt 59) {
        throw "Horario fora de faixa: '$TimeString'."
    }

    $at = (Get-Date).Date.AddHours($hour).AddMinutes($minute)
    return New-ScheduledTaskTrigger -Daily -At $at
}

$action = $null
if ($resolvedLauncherPath) {
    $wscriptExe = "$env:SystemRoot\System32\wscript.exe"
    if (-not (Test-Path -LiteralPath $wscriptExe)) {
        throw "wscript.exe nao encontrado em $wscriptExe"
    }
    $arguments = "//b //nologo `"$resolvedLauncherPath`"$wrapperArgText"
    $action = New-ScheduledTaskAction -Execute $wscriptExe -Argument $arguments
} else {
    $powerShellExe = if (Get-Command pwsh -ErrorAction SilentlyContinue) {
        (Get-Command pwsh).Source
    } else {
        "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
    }
    $arguments = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$resolvedWrapperPath`"$wrapperArgText"
    $action = New-ScheduledTaskAction -Execute $powerShellExe -Argument $arguments
}

$triggers = @()
$triggerSummary = ""
$taskDescription = ""

if ($Schedule -eq "TwiceDaily") {
    $uniqueTimes = @(
        $AtTimes |
            ForEach-Object { $_ -split "," } |
            ForEach-Object { $_.Trim() } |
            Where-Object { $_ } |
            Select-Object -Unique
    )
    if (-not $uniqueTimes -or $uniqueTimes.Count -lt 1) {
        throw "AtTimes precisa ter pelo menos um horario quando Schedule=TwiceDaily."
    }

    foreach ($time in $uniqueTimes) {
        $triggers += New-DailyTriggerFromTimeString -TimeString $time
    }
    $triggerSummary = ($uniqueTimes -join ", ")
    $taskDescription = "Stories downloader diario em $triggerSummary com retry/backoff/alerta."
}
else {
    if ($HourlyIntervalHours -lt 1 -or $HourlyIntervalHours -gt 23) {
        throw "HourlyIntervalHours deve estar entre 1 e 23."
    }

    $hour = 0
    while ($hour -lt 24) {
        $time = "{0:00}:00" -f $hour
        $triggers += New-DailyTriggerFromTimeString -TimeString $time
        $hour += $HourlyIntervalHours
    }

    $triggerSummary = "a cada $HourlyIntervalHours hora(s)"
    $taskDescription = "Stories downloader $triggerSummary com retry/backoff/alerta."
}

$settings = New-ScheduledTaskSettingsSet `
    -MultipleInstances IgnoreNew `
    -StartWhenAvailable `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -WakeToRun:$WakeToRun `
    -Hidden

$userId = if ([string]::IsNullOrWhiteSpace($env:USERDOMAIN)) {
    $env:USERNAME
} else {
    "$($env:USERDOMAIN)\$($env:USERNAME)"
}
$principal = New-ScheduledTaskPrincipal -UserId $userId -LogonType Interactive -RunLevel Limited

if ($AddLogonTrigger) {
    $triggers += New-ScheduledTaskTrigger -AtLogOn -User $userId
    $triggerSummary = "$triggerSummary + at logon"
    $taskDescription = "$taskDescription Dispara tambem no logon."
}

$existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if ($existing) {
    if (-not $Force) {
        throw "Task '$TaskName' ja existe. Rode novamente com -Force para substituir."
    }
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
}

Register-ScheduledTask `
    -TaskName $TaskName `
    -Description $taskDescription `
    -Action $action `
    -Trigger $triggers `
    -Settings $settings `
    -Principal $principal | Out-Null

$task = Get-ScheduledTask -TaskName $TaskName
$taskInfo = Get-ScheduledTaskInfo -TaskName $TaskName

Write-Output "Task registrada com sucesso:"
Write-Output "  Name: $($task.TaskName)"
Write-Output "  Wrapper: $resolvedWrapperPath"
Write-Output "  Schedule: $Schedule"
Write-Output "  Triggers: $triggerSummary"
Write-Output "  LastRunTime: $($taskInfo.LastRunTime)"
Write-Output "  NextRunTime: $($taskInfo.NextRunTime)"
Write-Output "Para remover: Unregister-ScheduledTask -TaskName `"$TaskName`" -Confirm:`$false"
