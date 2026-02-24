param(
    [string]$ProjectRoot = $PSScriptRoot,
    [string]$PythonExe = "python",
    [string]$EnvFile = ".env",
    [int]$MaxAttempts = 3,
    [int[]]$BackoffSeconds = @(30, 90),
    [int]$ZeroExtractedConsecutiveAlertThreshold = 3
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

function Get-ObjectPropertyValue {
    param(
        [object]$Object,
        [string]$Name,
        [object]$Default = $null
    )

    if ($null -eq $Object) {
        return $Default
    }

    if ($Object -is [System.Collections.IDictionary]) {
        if ($Object.Contains($Name)) {
            return $Object[$Name]
        }
        return $Default
    }

    if ($Object.PSObject.Properties.Name -contains $Name) {
        return $Object.$Name
    }

    return $Default
}

function ConvertTo-IntSafe {
    param(
        [object]$Value,
        [int]$Default = 0
    )

    if ($null -eq $Value) {
        return $Default
    }

    try {
        return [int]$Value
    } catch {
        return $Default
    }
}

function ConvertTo-BoolSafe {
    param(
        [object]$Value,
        [bool]$Default = $false
    )

    if ($null -eq $Value) {
        return $Default
    }

    if ($Value -is [bool]) {
        return [bool]$Value
    }

    $text = [string]$Value
    if ([string]::IsNullOrWhiteSpace($text)) {
        return $Default
    }

    return @("1", "true", "yes", "on") -contains $text.Trim().ToLowerInvariant()
}

function Normalize-StringArray {
    param(
        [object]$Value,
        [string[]]$Default = @()
    )

    $items = @()
    if ($null -eq $Value) {
        return $Default
    }

    if ($Value -is [System.Array] -or $Value -is [System.Collections.IList]) {
        foreach ($entry in $Value) {
            $text = [string]$entry
            if ([string]::IsNullOrWhiteSpace($text)) {
                continue
            }
            $normalized = $text.Trim().ToLowerInvariant()
            if ($items -contains $normalized) {
                continue
            }
            $items += $normalized
        }
    } else {
        $text = [string]$Value
        if (-not [string]::IsNullOrWhiteSpace($text)) {
            $items += $text.Trim().ToLowerInvariant()
        }
    }

    if ($items.Count -eq 0) {
        return $Default
    }
    return $items
}

$resolvedProjectRoot = (Resolve-Path -Path $ProjectRoot).Path
$jobLogDir = Join-Path $resolvedProjectRoot "runs\job_logs"
$runLogDir = Join-Path $resolvedProjectRoot "runs\logs"
$jobLogPath = Join-Path $jobLogDir ("stories_job_{0}.log" -f (Get-Date -Format "yyyyMMdd"))

$configPath = Join-Path $resolvedProjectRoot "config.json"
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
$dailyDigestChannels = Normalize-StringArray -Value (Get-ObjectPropertyValue -Object $dailyDigestCfg -Name "send_channels") -Default @("telegram", "smtp")
$dailyDigestChannels = @($dailyDigestChannels | Where-Object { $_ -in @("telegram", "smtp") })
if ($dailyDigestChannels.Count -eq 0) {
    $dailyDigestChannels = @("telegram", "smtp")
}
$dailyDigestStatePath = Join-Path $stateDir "stories_daily_digest_state.json"

New-Item -ItemType Directory -Path $jobLogDir -Force | Out-Null
New-Item -ItemType Directory -Path $runLogDir -Force | Out-Null
New-Item -ItemType Directory -Path $stateDir -Force | Out-Null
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

function Read-JsonFile {
    param([string]$Path)
    if (-not (Test-Path -Path $Path)) {
        return $null
    }
    try {
        return Get-Content -Path $Path -Raw -Encoding UTF8 | ConvertFrom-Json
    } catch {
        Write-JobLog "Falha ao ler JSON em '$Path': $($_.Exception.Message)" "WARN"
        return $null
    }
}

function Write-JsonFile {
    param(
        [string]$Path,
        [object]$Data
    )
    $tmpPath = "$Path.tmp"
    $json = $Data | ConvertTo-Json -Depth 8
    Set-Content -Path $tmpPath -Value $json -Encoding UTF8
    Move-Item -Path $tmpPath -Destination $Path -Force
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

function Send-Alert {
    param(
        [string]$Reason,
        [string]$Details
    )
    $timestamp = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss")
    $hostName = $env:COMPUTERNAME
    $subject = "[stories-job] $Reason"
    $body = @(
        "Reason: $Reason"
        "When: $timestamp"
        "Host: $hostName"
        "Details: $Details"
        "Project: $resolvedProjectRoot"
    ) -join [Environment]::NewLine

    $sent = $false
    if (Send-TelegramAlert -Message $body) {
        $sent = $true
    }
    if (Send-SmtpAlert -Subject $subject -Body $body) {
        $sent = $true
    }
    if (-not $sent) {
        Write-JobLog "Alerta NAO enviado (nenhum canal configurado): $Reason | $Details" "WARN"
    }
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
    Write-JobLog "Observability daily_digest=ON send_at_hour=$dailyDigestSendHour channels='$($dailyDigestChannels -join ",")'"
}
Clear-OrphanLock -LockPath $mainLockPath
Invoke-DailySummaryBackfill

if ($heartbeatEnabled -and $heartbeatSendStart) {
    Send-Heartbeat -Event "start" -ExitCode 0 -Details "job-started"
}

$finalExitCode = 1
$attemptSucceeded = $false

for ($attempt = 1; $attempt -le $MaxAttempts; $attempt++) {
    Write-JobLog "Tentativa $attempt/$MaxAttempts iniciada."
    try {
        $stdoutFile = Join-Path $stateDir ("stories_job_stdout_{0}_{1}.log" -f $PID, $attempt)
        $stderrFile = Join-Path $stateDir ("stories_job_stderr_{0}_{1}.log" -f $PID, $attempt)
        if (Test-Path $stdoutFile) { Remove-Item -Path $stdoutFile -Force -ErrorAction SilentlyContinue }
        if (Test-Path $stderrFile) { Remove-Item -Path $stderrFile -Force -ErrorAction SilentlyContinue }

        $process = Start-Process `
            -FilePath $PythonExe `
            -ArgumentList "instagram_downloader.py" `
            -WorkingDirectory $resolvedProjectRoot `
            -NoNewWindow `
            -Wait `
            -PassThru `
            -RedirectStandardOutput $stdoutFile `
            -RedirectStandardError $stderrFile

        $finalExitCode = $process.ExitCode

        if (Test-Path $stdoutFile) {
            Get-Content -Path $stdoutFile -Encoding UTF8 | ForEach-Object {
                Write-JobLog ("PYTHON> {0}" -f $_)
            }
            Remove-Item -Path $stdoutFile -Force -ErrorAction SilentlyContinue
        }

        if (Test-Path $stderrFile) {
            Get-Content -Path $stderrFile -Encoding UTF8 | ForEach-Object {
                Write-JobLog ("PYTHON> {0}" -f $_)
            }
            Remove-Item -Path $stderrFile -Force -ErrorAction SilentlyContinue
        }
    } catch {
        $finalExitCode = 9001
        Write-JobLog "Erro ao executar python: $($_.Exception.Message)" "ERROR"
    }

    if ($finalExitCode -eq 0) {
        $attemptSucceeded = $true
        Write-JobLog "Tentativa $attempt concluida com sucesso."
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

if (-not $attemptSucceeded) {
    $detail = "Falha apos $MaxAttempts tentativa(s). Exit code final: $finalExitCode."
    Write-JobLog $detail "ERROR"
    Send-Alert -Reason "FALHA_EXECUCAO" -Details $detail
    Send-Heartbeat -Event "fail" -ExitCode $finalExitCode -Details $detail
    exit $finalExitCode
}

$reportFile = Get-LatestStoriesReportFile -KnownReports $knownReports
if (-not $reportFile) {
    $detail = "Execucao python retornou sucesso, mas nenhum stories_run_*.json foi encontrado."
    Write-JobLog $detail "ERROR"
    Send-Alert -Reason "RELATORIO_AUSENTE" -Details $detail
    Send-Heartbeat -Event "fail" -ExitCode 3 -Details $detail
    exit 3
}

$reportObj = Read-JsonFile -Path $reportFile.FullName
if (-not $reportObj) {
    $detail = "Falha ao ler relatorio: $($reportFile.FullName)"
    Write-JobLog $detail "ERROR"
    Send-Alert -Reason "RELATORIO_INVALIDO" -Details $detail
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

        if ($profileStatus -in @("not_found_confirmed", "provider_issue")) {
            $criticalProfileStatuses += "${username}:$profileStatus"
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
    $detail = "Relatorio '$($reportFile.Name)' registrou failed_downloads=$failedDownloads."
    Send-Alert -Reason "DOWNLOADS_COM_FALHA" -Details $detail
}

if ($criticalProfileStatuses.Count -gt 0) {
    $detail = "Relatorio '$($reportFile.Name)' registrou status critico em perfil: $($criticalProfileStatuses -join "; ")."
    Send-Alert -Reason "PROFILE_STATUS_CRITICO" -Details $detail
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

$jobState = Read-JsonFile -Path $jobStatePath
$previousStreak = 0
if ($jobState -and $jobState.PSObject.Properties.Name -contains "zero_extracted_streak") {
    $previousStreak = [int]$jobState.zero_extracted_streak
}

$currentStreak = if ($extracted -eq 0) { $previousStreak + 1 } else { 0 }
$newState = [ordered]@{
    zero_extracted_streak = $currentStreak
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
    Send-Alert -Reason "ZERO_EXTRACTED_CONSECUTIVO" -Details $detail
}

Send-Heartbeat -Event "success" -ExitCode 0 -Details "run-ok"
Write-JobLog "Job finalizado com sucesso."
exit 0
