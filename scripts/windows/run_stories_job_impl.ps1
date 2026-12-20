param(
    [string]$ProjectRoot = $PSScriptRoot,
    [string]$ConfigPath = "config.json",
    [string]$PythonExe = "python",
    [string]$EnvFile = ".env",
    [int]$MaxAttempts = 3,
    [int[]]$BackoffSeconds = @(30, 90),
    [int]$ZeroExtractedConsecutiveAlertThreshold = 3,
    [int]$CircuitBreakerFailureThreshold = 3,
    [int]$CircuitBreakerCooldownHours = 12,
    [long]$MinFreeBytes = 2GB,
    [switch]$DryRun
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

# Load shared helpers (type conversions, JSON I/O, normalization).
. (Join-Path $PSScriptRoot "common.ps1")

$resolvedProjectRoot = (Resolve-Path -Path $ProjectRoot).Path
$configPath = if ([System.IO.Path]::IsPathRooted($ConfigPath)) {
    $ConfigPath
} else {
    Join-Path $resolvedProjectRoot $ConfigPath
}
$jobLogDir = Join-Path $resolvedProjectRoot "runs\job_logs"
$runLogDir = Join-Path $resolvedProjectRoot "runs\logs"
$jobLogPath = Join-Path $jobLogDir ("stories_job_{0}.log" -f (Get-Date -Format "yyyyMMdd"))

$configObj = $null
if (Test-Path -Path $configPath) {
    try {
        $configObj = Get-Content -Path $configPath -Raw -Encoding UTF8 | ConvertFrom-Json
    } catch {
        $configObj = $null
    }
}

$configuredStateDir = "state"
if (
    $configObj -and
    $configObj.PSObject.Properties.Name -contains "state_dir" -and
    -not [string]::IsNullOrWhiteSpace([string]$configObj.state_dir)
) {
    $configuredStateDir = [string]$configObj.state_dir
}
$stateDir = if ([System.IO.Path]::IsPathRooted($configuredStateDir)) {
    $configuredStateDir
} else {
    Join-Path $resolvedProjectRoot $configuredStateDir
}

$configuredOutputDir = "downloads"
if (
    $configObj -and
    $configObj.PSObject.Properties.Name -contains "output_dir" -and
    -not [string]::IsNullOrWhiteSpace([string]$configObj.output_dir)
) {
    $configuredOutputDir = [string]$configObj.output_dir
}
$downloadsDir = if ([System.IO.Path]::IsPathRooted($configuredOutputDir)) {
    $configuredOutputDir
} else {
    Join-Path $resolvedProjectRoot $configuredOutputDir
}

$lockFileName = ".stories_downloader.lock"
if (
    $configObj -and
    $configObj.PSObject.Properties.Name -contains "operational" -and
    $configObj.operational -and
    $configObj.operational.PSObject.Properties.Name -contains "lock_file" -and
    -not [string]::IsNullOrWhiteSpace([string]$configObj.operational.lock_file)
) {
    $lockFileName = [string]$configObj.operational.lock_file
}

$jobStatePath = Join-Path $stateDir "stories_job_state.json"
$mainLockPath = if ([System.IO.Path]::IsPathRooted($lockFileName)) {
    $lockFileName
} else {
    Join-Path $stateDir $lockFileName
}

$observabilityCfg = Get-ObjectPropertyValue -Object $configObj -Name "observability"
$dailySummaryCfg = Get-ObjectPropertyValue -Object $observabilityCfg -Name "daily_summary"
$dailySummaryEnabled = ConvertTo-BoolSafe -Value (Get-ObjectPropertyValue -Object $dailySummaryCfg -Name "enabled") -Default $true
$dailySummaryOutputDirSetting = [string](Get-ObjectPropertyValue -Object $dailySummaryCfg -Name "output_dir" -Default "runs/daily")
if ([string]::IsNullOrWhiteSpace($dailySummaryOutputDirSetting)) {
    $dailySummaryOutputDirSetting = "runs/daily"
}
$dailySummaryOutputDir = if ([System.IO.Path]::IsPathRooted($dailySummaryOutputDirSetting)) {
    $dailySummaryOutputDirSetting
} else {
    Join-Path $resolvedProjectRoot $dailySummaryOutputDirSetting
}
$dailySummaryFormats = Normalize-StringArray -Value (Get-ObjectPropertyValue -Object $dailySummaryCfg -Name "formats") -Default @("json", "csv")
$dailySummaryFormats = @($dailySummaryFormats | Where-Object { $_ -in @("json", "csv") })
if ($dailySummaryFormats.Count -eq 0) {
    $dailySummaryFormats = @("json", "csv")
}
$dailySummaryBackfillOnStart = ConvertTo-BoolSafe -Value (Get-ObjectPropertyValue -Object $dailySummaryCfg -Name "backfill_on_start") -Default $true
$dailySummaryBackfillDays = [Math]::Min(365, [Math]::Max(1, (ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $dailySummaryCfg -Name "backfill_days") -Default 14)))
$dailySummaryOnlyIfRunsExist = ConvertTo-BoolSafe -Value (Get-ObjectPropertyValue -Object $dailySummaryCfg -Name "only_if_runs_exist") -Default $true

$dailyDigestCfg = Get-ObjectPropertyValue -Object $observabilityCfg -Name "daily_digest"
$dailyDigestEnabled = ConvertTo-BoolSafe -Value (Get-ObjectPropertyValue -Object $dailyDigestCfg -Name "enabled") -Default $false
$dailyDigestSendHour = [Math]::Min(23, [Math]::Max(0, (ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $dailyDigestCfg -Name "send_at_hour") -Default 22)))
$dailyDigestCatchupDays = [Math]::Min(7, [Math]::Max(1, (ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $dailyDigestCfg -Name "catchup_days") -Default 2)))
$dailyDigestChannels = Normalize-StringArray -Value (Get-ObjectPropertyValue -Object $dailyDigestCfg -Name "send_channels") -Default @("telegram", "smtp")
$dailyDigestChannels = @($dailyDigestChannels | Where-Object { $_ -in @("telegram", "smtp") })
if ($dailyDigestChannels.Count -eq 0) {
    $dailyDigestChannels = @("telegram", "smtp")
}
$dailyDigestStatePath = Join-Path $stateDir "stories_daily_digest_state.json"

$weeklyDigestCfg = Get-ObjectPropertyValue -Object $observabilityCfg -Name "weekly_digest"
$weeklyDigestEnabled = ConvertTo-BoolSafe -Value (Get-ObjectPropertyValue -Object $weeklyDigestCfg -Name "enabled") -Default $false
$weeklyDigestSendHour = [Math]::Min(23, [Math]::Max(0, (ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $weeklyDigestCfg -Name "send_at_hour") -Default 22)))
$weeklyDigestSendWeekday = [Math]::Min(6, [Math]::Max(0, (ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $weeklyDigestCfg -Name "send_weekday") -Default 0)))
$weeklyDigestWindowDays = [Math]::Min(28, [Math]::Max(1, (ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $weeklyDigestCfg -Name "window_days") -Default 7)))
$weeklyDigestChannels = Normalize-StringArray -Value (Get-ObjectPropertyValue -Object $weeklyDigestCfg -Name "send_channels") -Default @("telegram", "smtp")
$weeklyDigestChannels = @($weeklyDigestChannels | Where-Object { $_ -in @("telegram", "smtp") })
if ($weeklyDigestChannels.Count -eq 0) {
    $weeklyDigestChannels = @("telegram", "smtp")
}
$weeklyDigestStatePath = Join-Path $stateDir "stories_weekly_digest_state.json"

$alertsCfg = Get-ObjectPropertyValue -Object $configObj -Name "alerts"
$alertsLanguage = Normalize-AlertLanguage -Value (Get-ObjectPropertyValue -Object $alertsCfg -Name "language" -Default "pt-BR")
$alertsIncludeDebug = ConvertTo-BoolSafe -Value (Get-ObjectPropertyValue -Object $alertsCfg -Name "include_debug") -Default $false

$alertEventsCfg = Get-ObjectPropertyValue -Object $alertsCfg -Name "events"
$alertNewStoriesCfg = Get-ObjectPropertyValue -Object $alertEventsCfg -Name "new_stories"
$alertNewStoriesEnabled = ConvertTo-BoolSafe -Value (Get-ObjectPropertyValue -Object $alertNewStoriesCfg -Name "enabled") -Default $false
$alertNewStoriesMinDownloaded = [Math]::Max(1, (ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $alertNewStoriesCfg -Name "min_downloaded") -Default 1))
$alertNewStoriesIncludeProfiles = ConvertTo-BoolSafe -Value (Get-ObjectPropertyValue -Object $alertNewStoriesCfg -Name "include_profiles") -Default $true

$alertsQuietHoursCfg = Get-ObjectPropertyValue -Object $alertsCfg -Name "quiet_hours"
$alertsQuietHoursEnabled = ConvertTo-BoolSafe -Value (Get-ObjectPropertyValue -Object $alertsQuietHoursCfg -Name "enabled") -Default $false
$alertsQuietHoursStartHour = [Math]::Min(23, [Math]::Max(0, (ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $alertsQuietHoursCfg -Name "start_hour") -Default 23)))
$alertsQuietHoursEndHour = [Math]::Min(23, [Math]::Max(0, (ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $alertsQuietHoursCfg -Name "end_hour") -Default 7)))
$alertsQuietHoursSeverities = Normalize-StringArray -Value (Get-ObjectPropertyValue -Object $alertsQuietHoursCfg -Name "silence_severities") -Default @("warning", "info")
$alertsQuietHoursSeverities = @($alertsQuietHoursSeverities | ForEach-Object { Normalize-Severity -Value $_ -Default "" } | Where-Object { $_ })
if ($alertsQuietHoursSeverities.Count -eq 0) {
    $alertsQuietHoursSeverities = @("warning", "info")
}

$alertsChannelsCfg = Get-ObjectPropertyValue -Object $alertsCfg -Name "channels"
$alertsTelegramCfg = Get-ObjectPropertyValue -Object $alertsChannelsCfg -Name "telegram"
$alertsSmtpCfg = Get-ObjectPropertyValue -Object $alertsChannelsCfg -Name "smtp"
$alertsTelegramMinSeverity = Normalize-Severity -Value (Get-ObjectPropertyValue -Object $alertsTelegramCfg -Name "min_severity" -Default "warning") -Default "warning"
$alertsSmtpMinSeverity = Normalize-Severity -Value (Get-ObjectPropertyValue -Object $alertsSmtpCfg -Name "min_severity" -Default "critical") -Default "critical"

$script:runAlertEvents = @()
$script:alertsAlreadySent = $false

New-Item -ItemType Directory -Path $jobLogDir -Force | Out-Null
New-Item -ItemType Directory -Path $runLogDir -Force | Out-Null
New-Item -ItemType Directory -Path $stateDir -Force | Out-Null
New-Item -ItemType Directory -Path $downloadsDir -Force | Out-Null
if ($dailySummaryEnabled) {
    New-Item -ItemType Directory -Path $dailySummaryOutputDir -Force | Out-Null
}

function Import-DotEnvFile {
    param([string]$Path)

    if ([string]::IsNullOrWhiteSpace($Path) -or -not (Test-Path -LiteralPath $Path)) {
        return
    }

    Get-Content -Path $Path -Encoding UTF8 | ForEach-Object {
        $line = $_.Trim()
        if ([string]::IsNullOrWhiteSpace($line) -or $line.StartsWith("#")) {
            return
        }

        if ($line.StartsWith("export ")) {
            $line = $line.Substring(7).Trim()
        }

        $separatorIndex = $line.IndexOf("=")
        if ($separatorIndex -le 0) {
            return
        }

        $key = $line.Substring(0, $separatorIndex).Trim()
        $value = $line.Substring($separatorIndex + 1).Trim()
        if ([string]::IsNullOrWhiteSpace($key)) {
            return
        }

        $valueWasQuoted = $false
        if ($value.Length -ge 2) {
            $startsWithDouble = $value.StartsWith('"')
            $endsWithDouble = $value.EndsWith('"')
            $startsWithSingle = $value.StartsWith("'")
            $endsWithSingle = $value.EndsWith("'")
            if (($startsWithDouble -and $endsWithDouble) -or ($startsWithSingle -and $endsWithSingle)) {
                $valueWasQuoted = $true
                $value = $value.Substring(1, $value.Length - 2)
            }
        }
        if (-not $valueWasQuoted) {
            $inlineCommentIdx = $value.IndexOf(" #")
            if ($inlineCommentIdx -ge 0) {
                $value = $value.Substring(0, $inlineCommentIdx).TrimEnd()
            }
        }

        [System.Environment]::SetEnvironmentVariable($key, $value, "Process")
    }
}

$resolvedEnvFile = if ([System.IO.Path]::IsPathRooted($EnvFile)) {
    $EnvFile
} else {
    Join-Path $resolvedProjectRoot $EnvFile
}
$dotenvLoaded = $false
$dotenvLoadError = ""
if (Test-Path -LiteralPath $resolvedEnvFile) {
    try {
        Import-DotEnvFile -Path $resolvedEnvFile
        $dotenvLoaded = $true
    } catch {
        $dotenvLoadError = $_.Exception.Message
    }
}

$heartbeatBaseUrl = [string]$env:HEARTBEAT_URL
if ([string]::IsNullOrWhiteSpace($heartbeatBaseUrl)) {
    $heartbeatBaseUrl = [string]$env:HEALTHCHECKS_PING_URL
}
$heartbeatBaseUrl = $heartbeatBaseUrl.Trim()
if (-not [string]::IsNullOrWhiteSpace($heartbeatBaseUrl)) {
    $heartbeatBaseUrl = $heartbeatBaseUrl.TrimEnd("/")
}

$heartbeatEnabled = -not [string]::IsNullOrWhiteSpace($heartbeatBaseUrl)
$heartbeatSendStart = if ([string]::IsNullOrWhiteSpace($env:HEARTBEAT_SEND_START)) {
    $false
} else {
    @("1", "true", "yes", "on") -contains $env:HEARTBEAT_SEND_START.Trim().ToLowerInvariant()
}

$heartbeatStartUrl = if (-not [string]::IsNullOrWhiteSpace($env:HEARTBEAT_START_URL)) {
    [string]$env:HEARTBEAT_START_URL
} elseif ($heartbeatEnabled) {
    "$heartbeatBaseUrl/start"
} else {
    ""
}
$heartbeatSuccessUrl = if (-not [string]::IsNullOrWhiteSpace($env:HEARTBEAT_SUCCESS_URL)) {
    [string]$env:HEARTBEAT_SUCCESS_URL
} elseif ($heartbeatEnabled) {
    "$heartbeatBaseUrl"
} else {
    ""
}
$heartbeatFailUrl = if (-not [string]::IsNullOrWhiteSpace($env:HEARTBEAT_FAIL_URL)) {
    [string]$env:HEARTBEAT_FAIL_URL
} elseif ($heartbeatEnabled) {
    "$heartbeatBaseUrl/fail"
} else {
    ""
}

function Write-JobLog {
    param(
        [string]$Message,
        [ValidateSet("INFO", "WARN", "ERROR")]
        [string]$Level = "INFO"
    )
    $ts = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    $line = "$ts [$Level] $Message"
    Add-Content -Path $jobLogPath -Value $line -Encoding UTF8
    Write-Output $line
}

function Send-Heartbeat {
    param(
        [ValidateSet("start", "success", "fail")]
        [string]$Event,
        [int]$ExitCode = 0,
        [string]$Details = ""
    )

    if (-not $heartbeatEnabled) {
        return
    }

    $targetUrl = switch ($Event) {
        "start" { $heartbeatStartUrl }
        "success" { $heartbeatSuccessUrl }
        "fail" { $heartbeatFailUrl }
        default { "" }
    }

    if ([string]::IsNullOrWhiteSpace($targetUrl)) {
        Write-JobLog "Heartbeat '$Event' ignorado (URL nao configurada)." "WARN"
        return
    }

    try {
        Invoke-WebRequest -Method Get -Uri $targetUrl -TimeoutSec 20 -UseBasicParsing | Out-Null
        Write-JobLog "Heartbeat '$Event' enviado (exit_code=$ExitCode)."
    } catch {
        Write-JobLog "Falha ao enviar heartbeat '$Event' para '$targetUrl': $($_.Exception.Message)" "WARN"
    }
}



function Clear-OrphanLock {
    param([string]$LockPath)
    if (-not (Test-Path -Path $LockPath)) {
        return
    }

    $pidFromLock = $null
    try {
        $content = Get-Content -Path $LockPath -Raw -Encoding UTF8
        $lockObj = $content | ConvertFrom-Json
        if ($lockObj -and $lockObj.PSObject.Properties.Name -contains "pid") {
            $pidFromLock = [int]$lockObj.pid
        }
    } catch {
        Write-JobLog "Lock existente com JSON invalido: '$LockPath'. Tentando limpeza." "WARN"
    }

    if ($pidFromLock) {
        $proc = Get-Process -Id $pidFromLock -ErrorAction SilentlyContinue
        if ($proc) {
            Write-JobLog "Lock ativo detectado (pid=$pidFromLock). Outro processo ainda esta em execucao." "WARN"
            return
        }
    }

    try {
        Remove-Item -Path $LockPath -Force
        Write-JobLog "Lock orfao removido: '$LockPath'." "WARN"
    } catch {
        Write-JobLog "Falha ao remover lock orfao '$LockPath': $($_.Exception.Message)" "WARN"
    }
}

function Send-TelegramAlert {
    param([string]$Message)
    $token = $env:TELEGRAM_BOT_TOKEN
    $chatId = $env:TELEGRAM_CHAT_ID
    if ([string]::IsNullOrWhiteSpace($token) -or [string]::IsNullOrWhiteSpace($chatId)) {
        return $false
    }
    try {
        $uri = "https://api.telegram.org/bot$token/sendMessage"
        Invoke-RestMethod -Method Post -Uri $uri -Body @{ chat_id = $chatId; text = $Message } -TimeoutSec 20 | Out-Null
        Write-JobLog "Alerta enviado via Telegram."
        return $true
    } catch {
        Write-JobLog "Falha ao enviar alerta Telegram: $($_.Exception.Message)" "WARN"
        return $false
    }
}

function Send-SmtpAlert {
    param(
        [string]$Subject,
        [string]$Body
    )

    $smtpHost = $env:SMTP_HOST
    $smtpFrom = $env:SMTP_FROM
    $smtpTo = $env:SMTP_TO
    if ([string]::IsNullOrWhiteSpace($smtpHost) -or [string]::IsNullOrWhiteSpace($smtpFrom) -or [string]::IsNullOrWhiteSpace($smtpTo)) {
        return $false
    }

    $smtpPort = if ([string]::IsNullOrWhiteSpace($env:SMTP_PORT)) { 587 } else { [int]$env:SMTP_PORT }
    $smtpUseSsl = if ([string]::IsNullOrWhiteSpace($env:SMTP_USE_SSL)) { $true } else { @("1", "true", "yes", "on") -contains $env:SMTP_USE_SSL.ToLowerInvariant() }
    $toList = $smtpTo.Split(",") | ForEach-Object { $_.Trim() } | Where-Object { $_ }

    try {
        if (-not [string]::IsNullOrWhiteSpace($env:SMTP_USER) -and -not [string]::IsNullOrWhiteSpace($env:SMTP_PASS)) {
            $securePass = ConvertTo-SecureString $env:SMTP_PASS -AsPlainText -Force
            $credential = New-Object System.Management.Automation.PSCredential ($env:SMTP_USER, $securePass)
            Send-MailMessage -SmtpServer $smtpHost -Port $smtpPort -UseSsl:$smtpUseSsl -Credential $credential -From $smtpFrom -To $toList -Subject $Subject -Body $Body -ErrorAction Stop
        } else {
            Send-MailMessage -SmtpServer $smtpHost -Port $smtpPort -UseSsl:$smtpUseSsl -From $smtpFrom -To $toList -Subject $Subject -Body $Body -ErrorAction Stop
        }
        Write-JobLog "Alerta enviado via SMTP."
        return $true
    } catch {
        Write-JobLog "Falha ao enviar alerta SMTP: $($_.Exception.Message)" "WARN"
        return $false
    }
}

function Get-SeverityRank {
    param([string]$Severity)

    $normalized = [string]$Severity
    if ([string]::IsNullOrWhiteSpace($normalized)) {
        return 0
    }
    $normalized = $normalized.Trim().ToLowerInvariant()

    switch ($normalized) {
        "critical" { return 3 }
        "warning" { return 2 }
        "info" { return 1 }
        default { return 0 }
    }
}



function Get-SeverityEmoji {
    param([string]$Severity)

    $normalized = [string]$Severity
    if ([string]::IsNullOrWhiteSpace($normalized)) {
        return (Get-UnicodeSymbol -CodePoint 0x26A0 -Fallback "!")
    }
    $normalized = $normalized.Trim().ToLowerInvariant()

    switch ($normalized) {
        "critical" { return (Get-UnicodeSymbol -CodePoint 0x274C -Fallback "X") }
        "warning" { return (Get-UnicodeSymbol -CodePoint 0x26A0 -Fallback "!") }
        "info" { return (Get-UnicodeSymbol -CodePoint 0x2705 -Fallback "OK") }
        default { return (Get-UnicodeSymbol -CodePoint 0x26A0 -Fallback "!") }
    }
}

function Get-SeverityLabel {
    param(
        [string]$Severity,
        [string]$Language = "pt-BR"
    )

    $lang = Normalize-AlertLanguage -Value $Language -Default "pt-BR"
    $normalized = [string]$Severity
    if ([string]::IsNullOrWhiteSpace($normalized)) {
        $normalized = "warning"
    }
    $normalized = $normalized.Trim().ToLowerInvariant()

    if ($lang -eq "en-US") {
        switch ($normalized) {
            "critical" { return "critical" }
            "warning" { return "warning" }
            "info" { return "info" }
            default { return "warning" }
        }
    }

    switch ($normalized) {
        "critical" { return "critico" }
        "warning" { return "atencao" }
        "info" { return "informativo" }
        default { return "atencao" }
    }
}

function Get-AlertDefinition {
    param(
        [string]$Reason,
        [string]$Language = "pt-BR"
    )

    $normalizedReason = [string]$Reason
    if ([string]::IsNullOrWhiteSpace($normalizedReason)) {
        $normalizedReason = "UNKNOWN"
    }
    $normalizedReason = $normalizedReason.Trim().ToUpperInvariant()

    $lang = Normalize-AlertLanguage -Value $Language -Default "pt-BR"
    if ($lang -eq "en-US") {
        switch ($normalizedReason) {
            "FALHA_EXECUCAO" {
                return [ordered]@{
                    reason = $normalizedReason
                    severity = "critical"
                    title = "Execution failure"
                    impact = "Current job did not complete."
                    action = "Check Python/Task Scheduler and rerun the job."
                }
            }
            "RELATORIO_AUSENTE" {
                return [ordered]@{
                    reason = $normalizedReason
                    severity = "critical"
                    title = "Missing run report"
                    impact = "Execution finished without stories_run report."
                    action = "Check write permissions in runs/logs and wrapper logs."
                }
            }
            "RELATORIO_INVALIDO" {
                return [ordered]@{
                    reason = $normalizedReason
                    severity = "critical"
                    title = "Invalid run report"
                    impact = "Run report could not be parsed."
                    action = "Inspect report JSON and rerun the job."
                }
            }
            "NOVOS_STORIES" {
                return [ordered]@{
                    reason = $normalizedReason
                    severity = "info"
                    title = "New stories downloaded"
                    impact = "New stories were saved in this run."
                    action = "Optional: review the downloads folder."
                }
            }
            "DISCO_QUASE_CHEIO" {
                return [ordered]@{
                    reason = $normalizedReason
                    severity = "critical"
                    title = "Low disk space"
                    impact = "Insufficient free space for downloads/state."
                    action = "Free or expand disk space, then rerun."
                }
            }
            "DOWNLOADS_COM_FALHA" {
                return [ordered]@{
                    reason = $normalizedReason
                    severity = "warning"
                    title = "Download failures detected"
                    impact = "Some media may not have been saved."
                    action = "Review failed_downloads and run a manual retry if needed."
                }
            }
            "PROFILE_STATUS_CRITICO" {
                return [ordered]@{
                    reason = $normalizedReason
                    severity = "warning"
                    title = "Critical profile status"
                    impact = "At least one profile has unreliable extraction status."
                    action = "Check profile_status/provider_statuses and validate username/providers."
                }
            }
            "ZERO_EXTRACTED_CONSECUTIVO" {
                return [ordered]@{
                    reason = $normalizedReason
                    severity = "warning"
                    title = "Consecutive zero extraction streak"
                    impact = "Repeated zero-extracted runs increase story loss risk."
                    action = "Validate provider health/connectivity and review threshold."
                }
            }
            default {
                return [ordered]@{
                    reason = $normalizedReason
                    severity = "warning"
                    title = "Operational alert"
                    impact = "Run has an operational anomaly."
                    action = "Review wrapper logs and run report."
                }
            }
        }
    }

    switch ($normalizedReason) {
        "FALHA_EXECUCAO" {
            return [ordered]@{
                reason = $normalizedReason
                severity = "critical"
                title = "O programa parou com erro"
                impact = "A coleta de agora não terminou."
                action = "Vale dar uma olhada ou pedir para eu verificar os logs."
            }
        }
        "RELATORIO_AUSENTE" {
            return [ordered]@{
                reason = $normalizedReason
                severity = "critical"
                title = "Coleta terminou sem salvar o resumo"
                impact = "Não foi possível confirmar se baixou os arquivos."
                action = "Vale pedir para eu verificar o que aconteceu."
            }
        }
        "RELATORIO_INVALIDO" {
            return [ordered]@{
                reason = $normalizedReason
                severity = "critical"
                title = "Resumo da coleta corrompido"
                impact = "Não deu para ler o resultado dessa coleta."
                action = "Vale pedir para eu verificar o arquivo de resumo."
            }
        }
        "NOVOS_STORIES" {
            return [ordered]@{
                reason = $normalizedReason
                severity = "info"
                title = "Novos stories baixados"
                impact = "Novos arquivos foram salvos na pasta downloads."
                action = "Nenhuma ação necessária."
            }
        }
        "DISCO_QUASE_CHEIO" {
            return [ordered]@{
                reason = $normalizedReason
                severity = "critical"
                title = "Pouco espaço livre no computador"
                impact = "Pode faltar espaço para salvar novos vídeos e fotos."
                action = "Libere espaço no disco para continuar baixando."
            }
        }
        "DOWNLOADS_COM_FALHA" {
            return [ordered]@{
                reason = $normalizedReason
                severity = "warning"
                title = "Alguns arquivos não foram baixados"
                impact = "Parte dos stories ou posts ficou para trás."
                action = "Na próxima rodada ele tenta de novo; se repetir, me avise."
            }
        }
        "PROFILE_STATUS_CRITICO" {
            return [ordered]@{
                reason = $normalizedReason
                severity = "warning"
                title = "Problema ao ler alguns perfis"
                impact = "O site pode estar lento ou fora do ar para esses perfis."
                action = "Se continuar assim em outras rodadas, vale checar o site."
            }
        }
        "ZERO_EXTRACTED_CONSECUTIVO" {
            return [ordered]@{
                reason = $normalizedReason
                severity = "warning"
                title = "Várias coletas seguidas sem baixar nada"
                impact = "Pode ser que o site tenha parado de funcionar de novo."
                action = "Me avise para eu testar o site e corrigir antes de perder conteúdo."
            }
        }
        default {
            return [ordered]@{
                reason = $normalizedReason
                severity = "warning"
                title = "Aviso do monitor"
                impact = "Aconteceu algo fora do esperado nesta coleta."
                action = "Se repetir, me avise para eu dar uma olhada."
            }
        }
    }
}

function Add-AlertEvent {
    param(
        [string]$Reason,
        [string]$Details
    )

    $definition = Get-AlertDefinition -Reason $Reason -Language $alertsLanguage
    $detailText = [string]$Details
    if ([string]::IsNullOrWhiteSpace($detailText)) {
        $detailText = if ($alertsLanguage -eq "en-US") { "No details provided." } else { "Sem detalhes adicionais." }
    }

    $script:runAlertEvents += [pscustomobject]([ordered]@{
        reason = [string]$definition.reason
        severity = [string]$definition.severity
        title = [string]$definition.title
        impact = [string]$definition.impact
        action = [string]$definition.action
        details = $detailText
    })

    Write-JobLog "Evento de alerta registrado: reason=$($definition.reason) severity=$($definition.severity)." "WARN" | Out-Null
}

function Build-AggregatedAlertPayload {
    param(
        [object[]]$Events,
        [string]$Language = "pt-BR",
        [bool]$IncludeDebug = $false
    )

    if (-not $Events -or $Events.Count -eq 0) {
        return $null
    }

    $lang = Normalize-AlertLanguage -Value $Language -Default "pt-BR"
    $highestSeverity = "info"
    $highestRank = 0
    foreach ($event in $Events) {
        $severityRank = Get-SeverityRank -Severity ([string](Get-ObjectPropertyValue -Object $event -Name "severity" -Default "warning"))
        if ($severityRank -gt $highestRank) {
            $highestRank = $severityRank
            $highestSeverity = [string](Get-ObjectPropertyValue -Object $event -Name "severity" -Default "warning")
        }
    }

    $severityEmoji = Get-SeverityEmoji -Severity $highestSeverity
    $severityLabel = Get-SeverityLabel -Severity $highestSeverity -Language $lang
    $timestamp = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss")
    $hostName = $env:COMPUTERNAME
    $grouped = $Events | Group-Object -Property reason | Sort-Object @{ Expression = { -1 * (Get-SeverityRank -Severity ([string](Get-ObjectPropertyValue -Object $_.Group[0] -Name "severity" -Default "warning"))) } }, Name

    $lines = @()
    if ($lang -eq "en-US") {
        $lines += "$severityEmoji [stories-job] Run Alerts"
        $lines += "Severity: $severityLabel"
        $lines += "When: $timestamp"
        $lines += "Host: $hostName"
        $lines += "Project: $resolvedProjectRoot"
        $lines += "Events: $($Events.Count)"
    } else {
        $lines += "$severityEmoji Monitor Instagram — Aviso"
        $lines += "Quando: $timestamp"
    }

    $idx = 1
    foreach ($group in $grouped) {
        $entry = $group.Group[0]
        $detailsList = @(
            $group.Group |
                ForEach-Object { [string](Get-ObjectPropertyValue -Object $_ -Name "details") } |
                Where-Object { -not [string]::IsNullOrWhiteSpace($_) } |
                Select-Object -Unique
        )

        $lines += ""
        $lines += "$idx. $([string](Get-ObjectPropertyValue -Object $entry -Name "title"))"
        if ($lang -eq "en-US") {
            $lines += "Impact: $([string](Get-ObjectPropertyValue -Object $entry -Name "impact"))"
            $lines += "Next action: $([string](Get-ObjectPropertyValue -Object $entry -Name "action"))"
            if ($detailsList.Count -gt 0) {
                $lines += "Details: $($detailsList[0])"
            }
            if ($detailsList.Count -gt 1) {
                $lines += "Additional details: $($detailsList.Count - 1)"
            }
            if ($group.Count -gt 1) {
                $lines += "Occurrences: $($group.Count)"
            }
            if ($IncludeDebug) {
                $lines += "Debug: reason=$([string](Get-ObjectPropertyValue -Object $entry -Name "reason")) severity=$([string](Get-ObjectPropertyValue -Object $entry -Name "severity"))"
            }
        } else {
            $lines += "O que aconteceu: $([string](Get-ObjectPropertyValue -Object $entry -Name "impact"))"
            $lines += "O que fazer: $([string](Get-ObjectPropertyValue -Object $entry -Name "action"))"
            if ($detailsList.Count -gt 0) {
                $lines += "Detalhes: $($detailsList[0])"
            }
            if ($detailsList.Count -gt 1) {
                $lines += "Mais detalhes: +$($detailsList.Count - 1)"
            }
            if ($group.Count -gt 1) {
                $lines += "Quantas vezes: $($group.Count)"
            }
            if ($IncludeDebug) {
                $lines += "Debug: reason=$([string](Get-ObjectPropertyValue -Object $entry -Name "reason")) severity=$([string](Get-ObjectPropertyValue -Object $entry -Name "severity"))"
            }
        }
        $idx += 1
    }

    $subject = if ($lang -eq "en-US") {
        "[stories-job][$severityLabel] run-alerts"
    } else {
        "[stories-job][$severityLabel] alertas-da-execucao"
    }

    return [ordered]@{
        subject = $subject
        body = ($lines -join [Environment]::NewLine)
        severity = $highestSeverity
        event_count = $Events.Count
    }
}

function Test-IsWithinQuietHours {
    param(
        [bool]$Enabled,
        [int]$StartHour,
        [int]$EndHour,
        [datetime]$Now = (Get-Date)
    )

    if (-not $Enabled) {
        return $false
    }

    $hour = $Now.Hour
    if ($StartHour -eq $EndHour) {
        return $false
    }

    if ($StartHour -lt $EndHour) {
        return ($hour -ge $StartHour -and $hour -lt $EndHour)
    }

    return ($hour -ge $StartHour -or $hour -lt $EndHour)
}

function Test-ChannelSeverityAllows {
    param(
        [string]$AlertSeverity,
        [string]$ChannelMinSeverity
    )

    $alert = Normalize-Severity -Value $AlertSeverity -Default "warning"
    $min = Normalize-Severity -Value $ChannelMinSeverity -Default "warning"
    return (Get-SeverityRank -Severity $alert) -ge (Get-SeverityRank -Severity $min)
}

function Send-AggregatedAlerts {
    if ($script:alertsAlreadySent) {
        return $true
    }
    if (-not $script:runAlertEvents -or $script:runAlertEvents.Count -eq 0) {
        return $true
    }

    $payload = Build-AggregatedAlertPayload -Events $script:runAlertEvents -Language $alertsLanguage -IncludeDebug:$alertsIncludeDebug
    if (-not $payload) {
        return $true
    }

    $subject = [string](Get-ObjectPropertyValue -Object $payload -Name "subject")
    $body = [string](Get-ObjectPropertyValue -Object $payload -Name "body")
    $severity = Normalize-Severity -Value (Get-ObjectPropertyValue -Object $payload -Name "severity" -Default "warning") -Default "warning"
    $eventCount = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $payload -Name "event_count") -Default $script:runAlertEvents.Count
    $reasons = @($script:runAlertEvents | ForEach-Object { [string](Get-ObjectPropertyValue -Object $_ -Name "reason") } | Select-Object -Unique | Sort-Object)

    $isQuietNow = Test-IsWithinQuietHours -Enabled:$alertsQuietHoursEnabled -StartHour $alertsQuietHoursStartHour -EndHour $alertsQuietHoursEndHour
    if ($isQuietNow -and ($alertsQuietHoursSeverities -contains $severity)) {
        Write-JobLog "Alerta agregado silenciado por quiet_hours: severity=$severity intervalo=$alertsQuietHoursStartHour-$alertsQuietHoursEndHour reasons='$($reasons -join ",")'" "WARN" | Out-Null
        $script:alertsAlreadySent = $true
        return $true
    }

    $allowTelegram = Test-ChannelSeverityAllows -AlertSeverity $severity -ChannelMinSeverity $alertsTelegramMinSeverity
    $allowSmtp = Test-ChannelSeverityAllows -AlertSeverity $severity -ChannelMinSeverity $alertsSmtpMinSeverity

    $sent = $false
    if ($allowTelegram -and (Send-TelegramAlert -Message $body)) {
        $sent = $true
    }
    if ($allowSmtp -and (Send-SmtpAlert -Subject $subject -Body $body)) {
        $sent = $true
    }

    if ($sent) {
        Write-JobLog "Alerta agregado enviado: severity=$severity events=$eventCount reasons='$($reasons -join ",")'" | Out-Null
    } else {
        if (-not $allowTelegram -and -not $allowSmtp) {
            Write-JobLog "Alerta agregado NAO enviado (filtrado por severidade de canal): severity=$severity telegram_min=$alertsTelegramMinSeverity smtp_min=$alertsSmtpMinSeverity reasons='$($reasons -join ",")'" "WARN" | Out-Null
        } else {
            Write-JobLog "Alerta agregado NAO enviado (nenhum canal configurado): reasons='$($reasons -join ",")'" "WARN" | Out-Null
        }
    }

    $script:alertsAlreadySent = $true
    return $sent
}

function Register-AlertAndFlushIfFatal {
    param(
        [string]$Reason,
        [string]$Details
    )

    Add-AlertEvent -Reason $Reason -Details $Details
    Send-AggregatedAlerts | Out-Null
}

function Register-AlertEvent {
    param(
        [string]$Reason,
        [string]$Details
    )

    Add-AlertEvent -Reason $Reason -Details $Details
}

function Send-RunAlertsIfAny {
    Send-AggregatedAlerts | Out-Null
}

$alertStatusInconclusive = if ($alertsLanguage -eq "en-US") { "inconclusive" } else { "inconclusivo" }
$alertStatusUnknown = if ($alertsLanguage -eq "en-US") { "unknown" } else { "desconhecido" }
if ($alertsLanguage -eq "en-US") {
    Write-JobLog "Alerts configured. language='$alertsLanguage' include_debug=$alertsIncludeDebug telegram_min=$alertsTelegramMinSeverity smtp_min=$alertsSmtpMinSeverity quiet_hours_enabled=$alertsQuietHoursEnabled quiet_hours='$alertsQuietHoursStartHour-$alertsQuietHoursEndHour' quiet_severities='$($alertsQuietHoursSeverities -join ",")' statuses='ok,no_stories,not_found_confirmed,provider_issue,$alertStatusInconclusive,$alertStatusUnknown'" | Out-Null
} else {
    Write-JobLog "Alertas configurados. language='$alertsLanguage' include_debug=$alertsIncludeDebug telegram_min=$alertsTelegramMinSeverity smtp_min=$alertsSmtpMinSeverity quiet_hours_enabled=$alertsQuietHoursEnabled quiet_hours='$alertsQuietHoursStartHour-$alertsQuietHoursEndHour' quiet_severities='$($alertsQuietHoursSeverities -join ",")' status='ok,no_stories,not_found_confirmed,provider_issue,$alertStatusInconclusive,$alertStatusUnknown'" | Out-Null
}

function Get-DailyDigestSubjectLine {
    param([string]$DayKey)

    if ($alertsLanguage -eq "en-US") {
        return "[stories-job] daily-summary $DayKey"
    }
    return "[stories-job] resumo-diario $DayKey"
}

function Get-WeeklyDigestSubjectLine {
    param([string]$WeekKey)

    if ($alertsLanguage -eq "en-US") {
        return "[stories-job] weekly-summary $WeekKey"
    }
    return "[stories-job] resumo-semanal $WeekKey"
}

$observabilityScriptPath = Join-Path $PSScriptRoot "observability.ps1"
if (-not (Test-Path -LiteralPath $observabilityScriptPath)) {
    $observabilityScriptPath = Join-Path $resolvedProjectRoot "observability.ps1"
}
if (-not (Test-Path -LiteralPath $observabilityScriptPath)) {
    throw "Arquivo de observabilidade nao encontrado: '$observabilityScriptPath'"
}
. $observabilityScriptPath

function Get-LatestStoriesReportFile {
    param([hashtable]$KnownReports)
    $reports = Get-ChildItem -Path $runLogDir -Filter "stories_run_*.json" -File -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTime -Descending
    if (-not $reports) {
        return $null
    }

    $newReport = $reports | Where-Object { -not $KnownReports.ContainsKey($_.Name) } | Select-Object -First 1
    if ($newReport) {
        return $newReport
    }
    return $reports[0]
}

if ($MaxAttempts -lt 1) {
    throw "MaxAttempts deve ser >= 1."
}

$knownReports = @{}
Get-ChildItem -Path $runLogDir -Filter "stories_run_*.json" -File -ErrorAction SilentlyContinue | ForEach-Object {
    $knownReports[$_.Name] = $true
}

Write-JobLog "Job iniciado. python='$PythonExe' max_attempts=$MaxAttempts backoff='$($BackoffSeconds -join ",")' threshold_zero=$ZeroExtractedConsecutiveAlertThreshold"
if ($dotenvLoaded) {
    Write-JobLog "Arquivo .env carregado: '$resolvedEnvFile'."
} elseif (-not [string]::IsNullOrWhiteSpace($dotenvLoadError)) {
    Write-JobLog "Falha ao carregar .env '$resolvedEnvFile': $dotenvLoadError" "WARN"
}
if ($dailySummaryEnabled) {
    Write-JobLog "Observability daily_summary=ON output='$dailySummaryOutputDir' formats='$($dailySummaryFormats -join ",")' backfill_days=$dailySummaryBackfillDays"
} else {
    Write-JobLog "Observability daily_summary=OFF"
}
if ($dailyDigestEnabled) {
    Write-JobLog "Observability daily_digest=ON send_at_hour=$dailyDigestSendHour catchup_days=$dailyDigestCatchupDays channels='$($dailyDigestChannels -join ",")'"
}
if ($weeklyDigestEnabled) {
    Write-JobLog "Observability weekly_digest=ON send_weekday=$weeklyDigestSendWeekday send_at_hour=$weeklyDigestSendHour window_days=$weeklyDigestWindowDays channels='$($weeklyDigestChannels -join ",")'"
}
Clear-OrphanLock -LockPath $mainLockPath
Invoke-DailySummaryBackfill

function Get-FreeBytesForPath {
    param([string]$Path)
    try {
        $resolved = (Resolve-Path -Path $Path -ErrorAction Stop).Path
        $root = Split-Path -Path $resolved -Qualifier
        if ([string]::IsNullOrWhiteSpace($root)) { return $null }
        $drive = New-Object System.IO.DriveInfo($root)
        return [int64]$drive.AvailableFreeSpace
    } catch {
        return $null
    }
}

$freeDownloads = Get-FreeBytesForPath -Path $downloadsDir
$freeState = Get-FreeBytesForPath -Path $stateDir
$lowestFree = @($freeDownloads, $freeState) | Where-Object { $_ -ne $null } | Measure-Object -Minimum | Select-Object -ExpandProperty Minimum

if ($lowestFree -ne $null -and $lowestFree -lt $MinFreeBytes) {
    $gbFree = [math]::Round($lowestFree / 1GB, 2)
    $gbMin = [math]::Round($MinFreeBytes / 1GB, 2)
    $detail = "Espaco insuficiente: free=${gbFree}GB min=${gbMin}GB paths=($downloadsDir; $stateDir)"
    Write-JobLog $detail "ERROR"
    Register-AlertAndFlushIfFatal -Reason "DISCO_QUASE_CHEIO" -Details $detail
    Send-Heartbeat -Event "fail" -ExitCode 10 -Details $detail
    exit 10
}

function Test-AllProfilesUnhealthy {
    param(
        [int]$Extracted,
        [object]$ProfileStatusCounts
    )
    if ($Extracted -ne 0 -or $null -eq $ProfileStatusCounts) { return $false }
    $keys = if ($ProfileStatusCounts -is [System.Collections.IDictionary]) {
        @($ProfileStatusCounts.Keys)
    } else {
        @($ProfileStatusCounts.PSObject.Properties.Name)
    }
    if ($keys.Count -eq 0) { return $false }
    $unhealthy = @("inconclusive", "provider_issue", "unknown")
    foreach ($k in $keys) {
        if ($unhealthy -notcontains ([string]$k).Trim().ToLowerInvariant()) { return $false }
    }
    return $true
}

function Get-CircuitBreakerSkipUntil {
    param([object]$State)
    $raw = [string](Get-ObjectPropertyValue -Object $State -Name "circuit_open_until" -Default "")
    if ([string]::IsNullOrWhiteSpace($raw)) { return $null }
    $parsed = [DateTimeOffset]::MinValue
    if (-not [DateTimeOffset]::TryParse($raw, [ref]$parsed)) { return $null }
    if ($parsed -gt [DateTimeOffset]::Now) { return $parsed }
    return $null
}

function Get-PreviousAllInconclusiveStreak {
    param([object]$State)
    if ($null -eq $State) { return 0 }
    $hasStreak = if ($State -is [System.Collections.IDictionary]) {
        $State.Contains("all_inconclusive_streak")
    } else {
        $State.PSObject.Properties.Name -contains "all_inconclusive_streak"
    }
    if ($hasStreak) {
        return [Math]::Max(0, (ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $State -Name "all_inconclusive_streak" -Default 0) -Default 0))
    }
    $lastExtracted = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $State -Name "last_extracted" -Default -1) -Default -1
    $lastCounts = Get-ObjectPropertyValue -Object $State -Name "last_profile_status_counts" -Default $null
    if ($lastExtracted -eq 0 -and (Test-AllProfilesUnhealthy -Extracted 0 -ProfileStatusCounts $lastCounts)) {
        return [Math]::Max(0, (ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $State -Name "zero_extracted_streak" -Default 0) -Default 0))
    }
    return 0
}

$preRunState = Read-JsonFile -Path $jobStatePath
if ($CircuitBreakerFailureThreshold -gt 0 -and $CircuitBreakerCooldownHours -gt 0) {
    $openUntil = Get-CircuitBreakerSkipUntil -State $preRunState
    if ($null -ne $openUntil) {
        Write-JobLog "Execucao pulada: circuit breaker aberto ate $($openUntil.ToString('yyyy-MM-ddTHH:mm:ssK'))." "WARN"
        Send-Heartbeat -Event "success" -ExitCode 0 -Details "skipped-circuit-breaker"
        exit 0
    }
    $rawOpenUntil = [string](Get-ObjectPropertyValue -Object $preRunState -Name "circuit_open_until" -Default "")
    if (-not [string]::IsNullOrWhiteSpace($rawOpenUntil)) {
        Write-JobLog "Cooldown do circuit breaker expirado; executando sonda de recuperacao."
    }
}

if ($heartbeatEnabled -and $heartbeatSendStart) {
    Send-Heartbeat -Event "start" -ExitCode 0 -Details "job-started"
}

$finalExitCode = 1
$attemptSucceeded = $false
$skipDueToLock = $false

for ($attempt = 1; $attempt -le $MaxAttempts; $attempt++) {
    Write-JobLog "Tentativa $attempt/$MaxAttempts iniciada."
    try {
        $lockAbortDetected = $false
        $stdoutFile = Join-Path $stateDir ("stories_job_stdout_{0}_{1}.log" -f $PID, $attempt)
        $stderrFile = Join-Path $stateDir ("stories_job_stderr_{0}_{1}.log" -f $PID, $attempt)
        if (Test-Path $stdoutFile) { Remove-Item -Path $stdoutFile -Force -ErrorAction SilentlyContinue }
        if (Test-Path $stderrFile) { Remove-Item -Path $stderrFile -Force -ErrorAction SilentlyContinue }

        if ($DryRun) {
            Write-JobLog "[DRY-RUN] Would execute: $PythonExe instagram_downloader.py --config `"$configPath`" (working dir: $resolvedProjectRoot)"
            $finalExitCode = 0
            $attemptSucceeded = $true
            break
        }

        $processFilePath = $PythonExe
        $processArgs = @("instagram_downloader.py", "--config", $configPath)

        $isWindowsPlatform = $false
        if (Get-Variable -Name IsWindows -ErrorAction SilentlyContinue) {
            $isWindowsPlatform = [bool]$IsWindows
        } elseif ($env:OS -eq "Windows_NT") {
            $isWindowsPlatform = $true
        }

        # In tests on Windows we pass a `.cmd` fake python. Start-Process cannot execute `.cmd` directly with
        # output redirection reliably; use `cmd.exe /c` in that case.
        if ($isWindowsPlatform) {
            try {
                $ext = [System.IO.Path]::GetExtension([string]$PythonExe).ToLowerInvariant()
            } catch {
                $ext = ""
            }
            if ($ext -in @(".cmd", ".bat")) {
                $cmdExe = if ($env:ComSpec) { $env:ComSpec } else { "cmd.exe" }
                $processFilePath = $cmdExe
                $quoted = ('"{0}"' -f ([string]$PythonExe).Replace('"', '""'))
                $escapedConfig = ([string]$configPath).Replace('"', '""')
                $processArgs = "/d /s /c `"$quoted instagram_downloader.py --config `"$escapedConfig`"`""
            }
        }

        $startProcessParams = @{
            FilePath               = $processFilePath
            ArgumentList           = $processArgs
            WorkingDirectory      = $resolvedProjectRoot
            Wait                  = $true
            PassThru              = $true
            RedirectStandardOutput = $stdoutFile
            RedirectStandardError  = $stderrFile
        }

        # `-WindowStyle` is Windows-only; pwsh on Linux/macOS will throw if it's provided.
        if ($isWindowsPlatform) {
            $startProcessParams.WindowStyle = "Hidden"
        }

        $process = Start-Process @startProcessParams

        $finalExitCode = $process.ExitCode

        if (Test-Path $stdoutFile) {
            Get-Content -Path $stdoutFile -Encoding UTF8 | ForEach-Object {
                if ($_ -match "Execucao abortada: Ja existe uma execucao em andamento" -or $_ -match "execution aborted" -or $_ -match "already.*execu") {
                    $lockAbortDetected = $true
                }
                Write-JobLog ("PYTHON> {0}" -f $_)
            }
        }

        if (Test-Path $stderrFile) {
            Get-Content -Path $stderrFile -Encoding UTF8 | ForEach-Object {
                if ($_ -match "Execucao abortada: Ja existe uma execucao em andamento" -or $_ -match "execution aborted" -or $_ -match "already.*execu") {
                    $lockAbortDetected = $true
                }
                Write-JobLog ("PYTHON> {0}" -f $_)
            }
        }
    } catch {
        $finalExitCode = 9001
        $attemptSucceeded = $false
        $excType = $_.Exception.GetType().FullName
        $excMsg = $_.Exception.Message
        Write-JobLog "Erro ao executar python (exe='$PythonExe' wd='$resolvedProjectRoot' type=$excType): $excMsg" "ERROR"
    } finally {
        if ($stdoutFile -and (Test-Path $stdoutFile)) { Remove-Item -Path $stdoutFile -Force -ErrorAction SilentlyContinue }
        if ($stderrFile -and (Test-Path $stderrFile)) { Remove-Item -Path $stderrFile -Force -ErrorAction SilentlyContinue }
    }

    if ($finalExitCode -eq 0) {
        $attemptSucceeded = $true
        Write-JobLog "Tentativa $attempt concluida com sucesso."
        break
    }

    if ($finalExitCode -eq 2 -and $lockAbortDetected) {
        $skipDueToLock = $true
        $attemptSucceeded = $true
        Write-JobLog "Execucao ignorada: lock ativo detectado. Outro processo esta em execucao." "WARN"
        break
    }

    Write-JobLog "Tentativa $attempt falhou com exit code $finalExitCode." "WARN"
    if ($attempt -lt $MaxAttempts) {
        $backoffIndex = [Math]::Min($attempt - 1, [Math]::Max($BackoffSeconds.Count - 1, 0))
        $waitSeconds = if ($BackoffSeconds.Count -gt 0) { [int]$BackoffSeconds[$backoffIndex] } else { 30 }
        Write-JobLog "Aguardando $waitSeconds segundos para retry."
        Start-Sleep -Seconds $waitSeconds
    }
}

if ($skipDueToLock) {
    Send-Heartbeat -Event "success" -ExitCode 0 -Details "skipped-lock"
    exit 0
}

if (-not $attemptSucceeded) {
    $detail = "Falha apos $MaxAttempts tentativa(s). Exit code final: $finalExitCode."
    Write-JobLog $detail "ERROR"
    Register-AlertAndFlushIfFatal -Reason "FALHA_EXECUCAO" -Details $detail
    Send-Heartbeat -Event "fail" -ExitCode $finalExitCode -Details $detail
    exit $finalExitCode
}

$reportFile = Get-LatestStoriesReportFile -KnownReports $knownReports
if (-not $reportFile) {
    $detail = "Execucao python retornou sucesso, mas nenhum stories_run_*.json foi encontrado."
    Write-JobLog $detail "ERROR"
    Register-AlertAndFlushIfFatal -Reason "RELATORIO_AUSENTE" -Details $detail
    Send-Heartbeat -Event "fail" -ExitCode 3 -Details $detail
    exit 3
}

$reportObj = Read-JsonFile -Path $reportFile.FullName
if (-not $reportObj) {
    $detail = "Falha ao ler relatorio: $($reportFile.FullName)"
    Write-JobLog $detail "ERROR"
    Register-AlertAndFlushIfFatal -Reason "RELATORIO_INVALIDO" -Details $detail
    Send-Heartbeat -Event "fail" -ExitCode 4 -Details $detail
    exit 4
}

$extracted = 0
$downloaded = 0
$failedDownloads = 0
if ($reportObj.PSObject.Properties.Name -contains "totals" -and $reportObj.totals) {
    if ($reportObj.totals.PSObject.Properties.Name -contains "extracted") {
        $extracted = [int]$reportObj.totals.extracted
    }
    if ($reportObj.totals.PSObject.Properties.Name -contains "downloaded") {
        $downloaded = [int]$reportObj.totals.downloaded
    }
    if ($reportObj.totals.PSObject.Properties.Name -contains "failed_downloads") {
        $failedDownloads = [int]$reportObj.totals.failed_downloads
    }
}

Write-JobLog "Resumo relatorio: file='$($reportFile.Name)' extracted=$extracted downloaded=$downloaded failed_downloads=$failedDownloads"

$profileStatusCounts = @{}
$criticalProfileStatuses = @()
if ($reportObj.PSObject.Properties.Name -contains "profiles" -and $reportObj.profiles) {
    foreach ($profile in $reportObj.profiles) {
        $username = [string](Get-ObjectPropertyValue -Object $profile -Name "username" -Default "unknown")
        if ([string]::IsNullOrWhiteSpace($username)) {
            $username = "unknown"
        }

        $profileStatus = [string](Get-ObjectPropertyValue -Object $profile -Name "profile_status" -Default "unknown")
        if ([string]::IsNullOrWhiteSpace($profileStatus)) {
            $profileStatus = "unknown"
        }
        $profileStatus = $profileStatus.Trim().ToLowerInvariant()

        if (-not $profileStatusCounts.ContainsKey($profileStatus)) {
            $profileStatusCounts[$profileStatus] = 0
        }
        $profileStatusCounts[$profileStatus] = (ConvertTo-IntSafe -Value $profileStatusCounts[$profileStatus] -Default 0) + 1

        if ($profileStatus -in @("not_found_confirmed", "not_found", "private", "provider_issue")) {
            $friendlyStatus = switch ($profileStatus) {
                "not_found_confirmed" { "perfil não encontrado (mudou de @ ou foi apagado)" }
                "not_found" { "perfil não encontrado (mudou de @ ou foi apagado)" }
                "private" { "perfil virou privado" }
                "provider_issue" { "site falhou ao ler este perfil" }
                default { $profileStatus }
            }
            $criticalProfileStatuses += "@${username} — $friendlyStatus"
        }
    }
}

if ($profileStatusCounts.Count -gt 0) {
    $statusPairs = @()
    foreach ($statusName in ($profileStatusCounts.Keys | Sort-Object)) {
        $statusPairs += "$statusName=$($profileStatusCounts[$statusName])"
    }
    Write-JobLog "Resumo profile_status: $($statusPairs -join ", ")"
}

if ($failedDownloads -gt 0) {
    $detail = "$failedDownloads arquivo(s) não puderam ser baixados nesta rodada."
    Register-AlertEvent -Reason "DOWNLOADS_COM_FALHA" -Details $detail
}

$profilesWithDownloads = @()
if ($reportObj.PSObject.Properties.Name -contains "profiles" -and $reportObj.profiles) {
    $profilesWithDownloads = @(
        $reportObj.profiles |
            Where-Object { ($_ | Get-ObjectPropertyValue -Name "downloaded" -Default 0) -gt 0 } |
            ForEach-Object { [string](Get-ObjectPropertyValue -Object $_ -Name "username" -Default "") } |
            Where-Object { -not [string]::IsNullOrWhiteSpace($_) }
    )
}

if ($alertNewStoriesEnabled -and $downloaded -ge $alertNewStoriesMinDownloaded) {
    $profilePart = ""
    if ($alertNewStoriesIncludeProfiles -and $profilesWithDownloads.Count -gt 0) {
        $profilePart = " perfis: $($profilesWithDownloads -join ", ")"
    }
    $detail = if ($alertsLanguage -eq "en-US") {
        "Downloaded $downloaded new stories.$profilePart"
    } else {
        "Foram baixados $downloaded stories novos.$profilePart"
    }
    Register-AlertEvent -Reason "NOVOS_STORIES" -Details $detail
}

if ($criticalProfileStatuses.Count -gt 0) {
    $detail = ($criticalProfileStatuses -join "; ")
    Register-AlertEvent -Reason "PROFILE_STATUS_CRITICO" -Details $detail
}

$reportDayKey = Get-ReportDayKeyFromFileName -FileName $reportFile.Name
if ([string]::IsNullOrWhiteSpace($reportDayKey)) {
    $reportDayKey = (Get-Date).ToString("yyyy-MM-dd")
}

$dailySummaryForReportDay = $null
if ($dailySummaryEnabled) {
    $dailySummaryForReportDay = Build-DailySummaryForDay -DayKey $reportDayKey
    $dailySummaryRuns = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object (Get-ObjectPropertyValue -Object $dailySummaryForReportDay -Name "runs") -Name "count") -Default 0

    if (-not $dailySummaryOnlyIfRunsExist -or $dailySummaryRuns -gt 0) {
        $writtenDailyPaths = Write-DailySummaryArtifacts -Summary $dailySummaryForReportDay
        Write-JobLog "Resumo diario atualizado para $reportDayKey (runs=$dailySummaryRuns). arquivos='$($writtenDailyPaths -join ",")'"
    } else {
        Write-JobLog "Resumo diario ignorado para $reportDayKey (sem runs)." "WARN"
    }
}

$todayKey = (Get-Date).ToString("yyyy-MM-dd")
$digestSummary = if ($todayKey -eq $reportDayKey) { $dailySummaryForReportDay } else { $null }
Send-DailyDigestIfDue -SummaryForToday $digestSummary
Send-WeeklyDigestIfDue

$jobState = Read-JsonFile -Path $jobStatePath
$previousStreak = 0
if ($jobState -and $jobState.PSObject.Properties.Name -contains "zero_extracted_streak") {
    $previousStreak = [int]$jobState.zero_extracted_streak
}

$currentStreak = if ($extracted -eq 0) { $previousStreak + 1 } else { 0 }
$previousAllInconclusiveStreak = Get-PreviousAllInconclusiveStreak -State $jobState
$allUnhealthy = Test-AllProfilesUnhealthy -Extracted $extracted -ProfileStatusCounts $profileStatusCounts
$circuitOpenUntil = $null
if ($allUnhealthy) {
    $currentAllInconclusiveStreak = $previousAllInconclusiveStreak + 1
    if ($CircuitBreakerFailureThreshold -gt 0 -and $CircuitBreakerCooldownHours -gt 0 -and $currentAllInconclusiveStreak -ge $CircuitBreakerFailureThreshold) {
        $circuitOpenUntil = ([DateTimeOffset]::Now.AddHours($CircuitBreakerCooldownHours)).ToString("yyyy-MM-ddTHH:mm:ssK")
        Write-JobLog "Circuit breaker aberto por ${CircuitBreakerCooldownHours}h (ate $circuitOpenUntil) apos $currentAllInconclusiveStreak execucoes consecutivas sem extracao e com 100% dos perfis em falha/inconclusive." "WARN"
    }
} else {
    $currentAllInconclusiveStreak = 0
    if ($previousAllInconclusiveStreak -ge $CircuitBreakerFailureThreshold -and $CircuitBreakerFailureThreshold -gt 0) {
        Write-JobLog "Circuit breaker fechado: recuperacao detectada."
    }
}
$newState = [ordered]@{
    zero_extracted_streak = $currentStreak
    all_inconclusive_streak = $currentAllInconclusiveStreak
    circuit_open_until = $circuitOpenUntil
    last_report_file = $reportFile.Name
    last_run_at = (Get-Date).ToString("yyyy-MM-ddTHH:mm:ssK")
    last_exit_code = 0
    last_extracted = $extracted
    last_downloaded = $downloaded
    last_failed_downloads = $failedDownloads
    last_profile_status_counts = $profileStatusCounts
}
Write-JsonFile -Path $jobStatePath -Data $newState

if ($ZeroExtractedConsecutiveAlertThreshold -gt 0 -and $currentStreak -eq $ZeroExtractedConsecutiveAlertThreshold) {
    $detail = "Streak de extracted=0 atingiu $currentStreak execucoes consecutivas."
    Register-AlertEvent -Reason "ZERO_EXTRACTED_CONSECUTIVO" -Details $detail
}

Send-RunAlertsIfAny
Send-Heartbeat -Event "success" -ExitCode 0 -Details "run-ok"
Write-JobLog "Job finalizado com sucesso."
exit 0
