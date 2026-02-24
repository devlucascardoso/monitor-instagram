function Get-ReportDayKeyFromFileName {
    param([string]$FileName)

    $match = [regex]::Match($FileName, "^stories_run_(\d{8})_\d{6}\.json$")
    if (-not $match.Success) {
        return $null
    }

    try {
        $day = [datetime]::ParseExact($match.Groups[1].Value, "yyyyMMdd", [System.Globalization.CultureInfo]::InvariantCulture)
        return $day.ToString("yyyy-MM-dd")
    } catch {
        return $null
    }
}

function New-MetricBucket {
    return [ordered]@{
        runs = 0
        extracted = 0
        downloaded = 0
        skipped_seen = 0
        failed_downloads = 0
    }
}

function Add-MetricsFromSource {
    param(
        [System.Collections.IDictionary]$Bucket,
        [object]$Source,
        [switch]$IncrementRuns
    )

    if ($IncrementRuns) {
        $Bucket["runs"] = ConvertTo-IntSafe -Value $Bucket["runs"] -Default 0
        $Bucket["runs"] += 1
    }

    $Bucket["extracted"] = (ConvertTo-IntSafe -Value $Bucket["extracted"] -Default 0) + (ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $Source -Name "extracted") -Default 0)
    $Bucket["downloaded"] = (ConvertTo-IntSafe -Value $Bucket["downloaded"] -Default 0) + (ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $Source -Name "downloaded") -Default 0)
    $Bucket["skipped_seen"] = (ConvertTo-IntSafe -Value $Bucket["skipped_seen"] -Default 0) + (ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $Source -Name "skipped_seen") -Default 0)
    $Bucket["failed_downloads"] = (ConvertTo-IntSafe -Value $Bucket["failed_downloads"] -Default 0) + (ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $Source -Name "failed_downloads") -Default 0)
}

function Get-DailySummaryOutputBase {
    param([string]$DayKey)
    return Join-Path $dailySummaryOutputDir ("stories_daily_{0}" -f $DayKey)
}

function Test-DailySummaryExistsForDay {
    param([string]$DayKey)

    $basePath = Get-DailySummaryOutputBase -DayKey $DayKey
    if ($dailySummaryFormats -contains "json") {
        if (-not (Test-Path -LiteralPath ("$basePath.json"))) {
            return $false
        }
    }
    if ($dailySummaryFormats -contains "csv") {
        if (-not (Test-Path -LiteralPath ("$basePath.csv"))) {
            return $false
        }
    }
    return $true
}

function Build-DailySummaryForDay {
    param([string]$DayKey)

    $reports = Get-ChildItem -Path $runLogDir -Filter "stories_run_*.json" -File -ErrorAction SilentlyContinue |
        Where-Object { (Get-ReportDayKeyFromFileName -FileName $_.Name) -eq $DayKey } |
        Sort-Object Name

    $totals = New-MetricBucket
    $profilesMap = @{}
    $providersMap = @{}
    $runIds = @()
    $runFiles = @()
    $validRuns = 0

    foreach ($reportFileItem in $reports) {
        $reportObj = Read-JsonFile -Path $reportFileItem.FullName
        if (-not $reportObj) {
            continue
        }

        $validRuns += 1
        $runFiles += $reportFileItem.Name
        $runId = [string](Get-ObjectPropertyValue -Object $reportObj -Name "run_id")
        if (-not [string]::IsNullOrWhiteSpace($runId)) {
            $runIds += $runId
        }

        $totalsSource = Get-ObjectPropertyValue -Object $reportObj -Name "totals"
        Add-MetricsFromSource -Bucket $totals -Source $totalsSource

        $profiles = Get-ObjectPropertyValue -Object $reportObj -Name "profiles" -Default @()
        foreach ($profile in $profiles) {
            $username = [string](Get-ObjectPropertyValue -Object $profile -Name "username")
            if ([string]::IsNullOrWhiteSpace($username)) {
                $username = "unknown"
            }

            if (-not $profilesMap.ContainsKey($username)) {
                $profilesMap[$username] = New-MetricBucket
                $profilesMap[$username]["providers"] = @{}
            }
            $profileBucket = $profilesMap[$username]
            Add-MetricsFromSource -Bucket $profileBucket -Source $profile -IncrementRuns

            $providerOutcomeCount = 0
            $providerOutcomes = Get-ObjectPropertyValue -Object $profile -Name "provider_outcomes"
            if ($providerOutcomes) {
                if ($providerOutcomes -is [System.Collections.IDictionary]) {
                    $providerEntries = $providerOutcomes.GetEnumerator()
                } else {
                    $providerEntries = $providerOutcomes.PSObject.Properties
                }

                foreach ($entry in $providerEntries) {
                    $providerName = if ($providerOutcomes -is [System.Collections.IDictionary]) { [string]$entry.Key } else { [string]$entry.Name }
                    $providerValue = if ($providerOutcomes -is [System.Collections.IDictionary]) { $entry.Value } else { $entry.Value }
                    if ([string]::IsNullOrWhiteSpace($providerName)) {
                        $providerName = "unknown"
                    }
                    $providerName = $providerName.Trim().ToLowerInvariant()

                    if (-not $profileBucket["providers"].ContainsKey($providerName)) {
                        $profileBucket["providers"][$providerName] = New-MetricBucket
                    }
                    if (-not $providersMap.ContainsKey($providerName)) {
                        $providersMap[$providerName] = New-MetricBucket
                    }

                    Add-MetricsFromSource -Bucket $profileBucket["providers"][$providerName] -Source $providerValue -IncrementRuns
                    Add-MetricsFromSource -Bucket $providersMap[$providerName] -Source $providerValue -IncrementRuns
                    $providerOutcomeCount += 1
                }
            }

            if ($providerOutcomeCount -eq 0) {
                $providerCounts = Get-ObjectPropertyValue -Object $profile -Name "providers"
                if ($providerCounts) {
                    if ($providerCounts -is [System.Collections.IDictionary]) {
                        $providerCountEntries = $providerCounts.GetEnumerator()
                    } else {
                        $providerCountEntries = $providerCounts.PSObject.Properties
                    }

                    foreach ($entry in $providerCountEntries) {
                        $providerName = if ($providerCounts -is [System.Collections.IDictionary]) { [string]$entry.Key } else { [string]$entry.Name }
                        $providerValue = if ($providerCounts -is [System.Collections.IDictionary]) { $entry.Value } else { $entry.Value }
                        if ([string]::IsNullOrWhiteSpace($providerName)) {
                            $providerName = "unknown"
                        }
                        $providerName = $providerName.Trim().ToLowerInvariant()
                        $extractedFromProvider = ConvertTo-IntSafe -Value $providerValue -Default 0

                        if (-not $profileBucket["providers"].ContainsKey($providerName)) {
                            $profileBucket["providers"][$providerName] = New-MetricBucket
                        }
                        if (-not $providersMap.ContainsKey($providerName)) {
                            $providersMap[$providerName] = New-MetricBucket
                        }

                        $profileBucket["providers"][$providerName]["runs"] = (ConvertTo-IntSafe -Value $profileBucket["providers"][$providerName]["runs"] -Default 0) + 1
                        $profileBucket["providers"][$providerName]["extracted"] = (ConvertTo-IntSafe -Value $profileBucket["providers"][$providerName]["extracted"] -Default 0) + $extractedFromProvider
                        $providersMap[$providerName]["runs"] = (ConvertTo-IntSafe -Value $providersMap[$providerName]["runs"] -Default 0) + 1
                        $providersMap[$providerName]["extracted"] = (ConvertTo-IntSafe -Value $providersMap[$providerName]["extracted"] -Default 0) + $extractedFromProvider
                    }
                }
            }
        }
    }

    $profileRows = @()
    foreach ($username in ($profilesMap.Keys | Sort-Object)) {
        $profileBucket = $profilesMap[$username]
        $providerMap = $profileBucket["providers"]
        $providerRows = [ordered]@{}
        foreach ($providerName in ($providerMap.Keys | Sort-Object)) {
            $providerBucket = $providerMap[$providerName]
            $providerRows[$providerName] = [ordered]@{
                runs = ConvertTo-IntSafe -Value $providerBucket["runs"] -Default 0
                extracted = ConvertTo-IntSafe -Value $providerBucket["extracted"] -Default 0
                downloaded = ConvertTo-IntSafe -Value $providerBucket["downloaded"] -Default 0
                skipped_seen = ConvertTo-IntSafe -Value $providerBucket["skipped_seen"] -Default 0
                failed_downloads = ConvertTo-IntSafe -Value $providerBucket["failed_downloads"] -Default 0
            }
        }

        $profileRows += [ordered]@{
            username = $username
            runs = ConvertTo-IntSafe -Value $profileBucket["runs"] -Default 0
            extracted = ConvertTo-IntSafe -Value $profileBucket["extracted"] -Default 0
            downloaded = ConvertTo-IntSafe -Value $profileBucket["downloaded"] -Default 0
            skipped_seen = ConvertTo-IntSafe -Value $profileBucket["skipped_seen"] -Default 0
            failed_downloads = ConvertTo-IntSafe -Value $profileBucket["failed_downloads"] -Default 0
            providers = $providerRows
        }
    }

    $providerRows = @()
    foreach ($providerName in ($providersMap.Keys | Sort-Object)) {
        $providerBucket = $providersMap[$providerName]
        $providerRows += [ordered]@{
            provider = $providerName
            runs = ConvertTo-IntSafe -Value $providerBucket["runs"] -Default 0
            extracted = ConvertTo-IntSafe -Value $providerBucket["extracted"] -Default 0
            downloaded = ConvertTo-IntSafe -Value $providerBucket["downloaded"] -Default 0
            skipped_seen = ConvertTo-IntSafe -Value $providerBucket["skipped_seen"] -Default 0
            failed_downloads = ConvertTo-IntSafe -Value $providerBucket["failed_downloads"] -Default 0
        }
    }

    return [ordered]@{
        date = $DayKey
        generated_at = (Get-Date).ToString("yyyy-MM-ddTHH:mm:ssK")
        runs = [ordered]@{
            count = $validRuns
            run_ids = @($runIds | Sort-Object -Unique)
            files = @($runFiles | Sort-Object)
        }
        totals = [ordered]@{
            extracted = ConvertTo-IntSafe -Value $totals["extracted"] -Default 0
            downloaded = ConvertTo-IntSafe -Value $totals["downloaded"] -Default 0
            skipped_seen = ConvertTo-IntSafe -Value $totals["skipped_seen"] -Default 0
            failed_downloads = ConvertTo-IntSafe -Value $totals["failed_downloads"] -Default 0
        }
        profiles = $profileRows
        providers = $providerRows
    }
}

function Convert-DailySummaryToCsvRows {
    param([object]$Summary)

    $rows = @()
    $dayKey = [string](Get-ObjectPropertyValue -Object $Summary -Name "date")
    $runsObj = Get-ObjectPropertyValue -Object $Summary -Name "runs"
    $totalsObj = Get-ObjectPropertyValue -Object $Summary -Name "totals"
    $totalRuns = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $runsObj -Name "count") -Default 0

    $rows += [pscustomobject]@{
        date = $dayKey
        scope = "total"
        profile = ""
        provider = ""
        runs = $totalRuns
        extracted = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $totalsObj -Name "extracted") -Default 0
        downloaded = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $totalsObj -Name "downloaded") -Default 0
        skipped_seen = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $totalsObj -Name "skipped_seen") -Default 0
        failed_downloads = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $totalsObj -Name "failed_downloads") -Default 0
    }

    $profiles = Get-ObjectPropertyValue -Object $Summary -Name "profiles" -Default @()
    foreach ($profile in $profiles) {
        $username = [string](Get-ObjectPropertyValue -Object $profile -Name "username")
        $rows += [pscustomobject]@{
            date = $dayKey
            scope = "profile"
            profile = $username
            provider = ""
            runs = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $profile -Name "runs") -Default 0
            extracted = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $profile -Name "extracted") -Default 0
            downloaded = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $profile -Name "downloaded") -Default 0
            skipped_seen = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $profile -Name "skipped_seen") -Default 0
            failed_downloads = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $profile -Name "failed_downloads") -Default 0
        }

        $profileProviders = Get-ObjectPropertyValue -Object $profile -Name "providers"
        if ($profileProviders) {
            if ($profileProviders -is [System.Collections.IDictionary]) {
                $providerEntries = $profileProviders.GetEnumerator()
            } else {
                $providerEntries = $profileProviders.PSObject.Properties
            }

            foreach ($entry in $providerEntries) {
                $providerName = if ($profileProviders -is [System.Collections.IDictionary]) { [string]$entry.Key } else { [string]$entry.Name }
                $providerObj = if ($profileProviders -is [System.Collections.IDictionary]) { $entry.Value } else { $entry.Value }
                $rows += [pscustomobject]@{
                    date = $dayKey
                    scope = "profile_provider"
                    profile = $username
                    provider = $providerName
                    runs = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $providerObj -Name "runs") -Default 0
                    extracted = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $providerObj -Name "extracted") -Default 0
                    downloaded = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $providerObj -Name "downloaded") -Default 0
                    skipped_seen = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $providerObj -Name "skipped_seen") -Default 0
                    failed_downloads = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $providerObj -Name "failed_downloads") -Default 0
                }
            }
        }
    }

    $providers = Get-ObjectPropertyValue -Object $Summary -Name "providers" -Default @()
    foreach ($provider in $providers) {
        $providerName = [string](Get-ObjectPropertyValue -Object $provider -Name "provider")
        $rows += [pscustomobject]@{
            date = $dayKey
            scope = "provider"
            profile = ""
            provider = $providerName
            runs = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $provider -Name "runs") -Default 0
            extracted = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $provider -Name "extracted") -Default 0
            downloaded = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $provider -Name "downloaded") -Default 0
            skipped_seen = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $provider -Name "skipped_seen") -Default 0
            failed_downloads = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $provider -Name "failed_downloads") -Default 0
        }
    }

    return $rows
}

function Write-DailySummaryArtifacts {
    param([object]$Summary)

    $dayKey = [string](Get-ObjectPropertyValue -Object $Summary -Name "date")
    if ([string]::IsNullOrWhiteSpace($dayKey)) {
        return @()
    }

    $writtenPaths = @()
    $basePath = Get-DailySummaryOutputBase -DayKey $dayKey

    if ($dailySummaryFormats -contains "json") {
        $jsonPath = "$basePath.json"
        Write-JsonFile -Path $jsonPath -Data $Summary
        $writtenPaths += $jsonPath
    }

    if ($dailySummaryFormats -contains "csv") {
        $csvRows = Convert-DailySummaryToCsvRows -Summary $Summary
        $csvPath = "$basePath.csv"
        $tmpCsvPath = "$csvPath.tmp"
        $csvRows | Export-Csv -Path $tmpCsvPath -NoTypeInformation -Encoding UTF8
        Move-Item -Path $tmpCsvPath -Destination $csvPath -Force
        $writtenPaths += $csvPath
    }

    return $writtenPaths
}

function Format-DailyDigestMessage {
    param([object]$Summary)

    $language = "pt-BR"
    if (Get-Command Normalize-AlertLanguage -ErrorAction SilentlyContinue) {
        try {
            $configuredLanguage = Get-Variable -Name alertsLanguage -ValueOnly -ErrorAction Stop
            $language = Normalize-AlertLanguage -Value $configuredLanguage -Default "pt-BR"
        } catch {
            $language = "pt-BR"
        }
    }

    $dayKey = [string](Get-ObjectPropertyValue -Object $Summary -Name "date")
    $runsObj = Get-ObjectPropertyValue -Object $Summary -Name "runs"
    $totalsObj = Get-ObjectPropertyValue -Object $Summary -Name "totals"
    $profiles = Get-ObjectPropertyValue -Object $Summary -Name "profiles" -Default @()

    $runsCount = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $runsObj -Name "count") -Default 0
    $totalExtracted = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $totalsObj -Name "extracted") -Default 0
    $totalDownloaded = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $totalsObj -Name "downloaded") -Default 0
    $totalSkipped = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $totalsObj -Name "skipped_seen") -Default 0
    $totalFailed = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $totalsObj -Name "failed_downloads") -Default 0

    $profilesWithAlert = 0
    foreach ($profile in $profiles) {
        $profileFailures = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $profile -Name "failed_downloads") -Default 0
        if ($profileFailures -gt 0) {
            $profilesWithAlert += 1
        }
    }

    $statusLabel = ""
    $actionLine = ""
    $digestEmoji = if (Get-Command Get-UnicodeSymbol -ErrorAction SilentlyContinue) {
        Get-UnicodeSymbol -CodePoint 0x1F4CA -Fallback ""
    } else {
        ""
    }
    $digestTitlePrefix = if ([string]::IsNullOrWhiteSpace($digestEmoji)) {
        "[stories-job]"
    } else {
        "$digestEmoji [stories-job]"
    }
    if ($language -eq "en-US") {
        if ($totalFailed -gt 0 -or $profilesWithAlert -gt 0) {
            $statusLabel = "attention"
            $actionLine = "Action: review failed runs in runs/logs and rerun if needed."
        } elseif ($totalExtracted -eq 0 -and $totalDownloaded -eq 0) {
            $statusLabel = "no activity"
            $actionLine = "Action: verify profile/provider health if this is unexpected."
        } else {
            $statusLabel = "ok"
        }
    } else {
        if ($totalFailed -gt 0 -or $profilesWithAlert -gt 0) {
            $statusLabel = "atencao"
            $actionLine = "Acao: revisar runs com falha em runs/logs e reexecutar se necessario."
        } elseif ($totalExtracted -eq 0 -and $totalDownloaded -eq 0) {
            $statusLabel = "sem atividade"
            $actionLine = "Acao: validar saude de perfil/provider se isso for inesperado."
        } else {
            $statusLabel = "ok"
        }
    }

    $lines = @()
    if ($language -eq "en-US") {
        $lines += "$digestTitlePrefix Daily Summary ($dayKey)"
        $lines += "Runs: $runsCount | Extracted: $totalExtracted | Downloaded: $totalDownloaded | Skipped: $totalSkipped | Failed: $totalFailed"
        $lines += "Profiles with alerts: $profilesWithAlert"
        $lines += "Status: $statusLabel"
        if (-not [string]::IsNullOrWhiteSpace($actionLine)) {
            $lines += $actionLine
        }
        $lines += "Per profile:"
    } else {
        $lines += "$digestTitlePrefix Resumo Diario ($dayKey)"
        $lines += "Runs: $runsCount | Extraidos: $totalExtracted | Novos: $totalDownloaded | Pulados: $totalSkipped | Falhas: $totalFailed"
        $lines += "Perfis com alerta: $profilesWithAlert"
        $lines += "Status: $statusLabel"
        if (-not [string]::IsNullOrWhiteSpace($actionLine)) {
            $lines += $actionLine
        }
        $lines += "Por perfil:"
    }

    foreach ($profile in $profiles) {
        $username = [string](Get-ObjectPropertyValue -Object $profile -Name "username")
        $profileExtracted = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $profile -Name "extracted") -Default 0
        $profileDownloaded = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $profile -Name "downloaded") -Default 0
        $profileSkipped = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $profile -Name "skipped_seen") -Default 0
        $profileFailed = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $profile -Name "failed_downloads") -Default 0
        $lines += "- ${username}: ext=$profileExtracted new=$profileDownloaded skip=$profileSkipped fail=$profileFailed"
    }

    if ($profiles.Count -eq 0) {
        if ($language -eq "en-US") {
            $lines += "- no profiles in this summary"
        } else {
            $lines += "- nenhum perfil no resumo"
        }
    }

    return ($lines -join [Environment]::NewLine)
}

function Invoke-DailySummaryBackfill {
    if (-not $dailySummaryEnabled -or -not $dailySummaryBackfillOnStart) {
        return
    }

    $today = (Get-Date).Date
    $minDate = $today.AddDays(-1 * $dailySummaryBackfillDays)
    $candidateDays = @{}

    $reports = Get-ChildItem -Path $runLogDir -Filter "stories_run_*.json" -File -ErrorAction SilentlyContinue
    foreach ($report in $reports) {
        $dayKey = Get-ReportDayKeyFromFileName -FileName $report.Name
        if ([string]::IsNullOrWhiteSpace($dayKey)) {
            continue
        }

        try {
            $dayDate = [datetime]::ParseExact($dayKey, "yyyy-MM-dd", [System.Globalization.CultureInfo]::InvariantCulture)
        } catch {
            continue
        }

        if ($dayDate -ge $today -or $dayDate -lt $minDate) {
            continue
        }
        $candidateDays[$dayKey] = $true
    }

    foreach ($dayKey in ($candidateDays.Keys | Sort-Object)) {
        if (Test-DailySummaryExistsForDay -DayKey $dayKey) {
            continue
        }

        $summary = Build-DailySummaryForDay -DayKey $dayKey
        $runCount = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object (Get-ObjectPropertyValue -Object $summary -Name "runs") -Name "count") -Default 0
        if ($dailySummaryOnlyIfRunsExist -and $runCount -eq 0) {
            continue
        }

        $writtenPaths = Write-DailySummaryArtifacts -Summary $summary
        Write-JobLog "Backfill resumo diario gerado para $dayKey (runs=$runCount). arquivos='$($writtenPaths -join ",")'"
    }
}

function Send-DailyDigestIfDue {
    param([object]$SummaryForToday = $null)

    if (-not $dailyDigestEnabled) {
        return
    }

    $now = Get-Date
    if ($now.Hour -lt $dailyDigestSendHour) {
        return
    }

    $todayKey = $now.ToString("yyyy-MM-dd")
    $digestState = Read-JsonFile -Path $dailyDigestStatePath
    $lastSentDay = [string](Get-ObjectPropertyValue -Object $digestState -Name "last_sent_day")
    if ($lastSentDay -eq $todayKey) {
        return
    }

    $summary = $SummaryForToday
    if (-not $summary -or [string](Get-ObjectPropertyValue -Object $summary -Name "date") -ne $todayKey) {
        $summary = Build-DailySummaryForDay -DayKey $todayKey
    }

    $runCount = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object (Get-ObjectPropertyValue -Object $summary -Name "runs") -Name "count") -Default 0
    if ($runCount -eq 0) {
        Write-JobLog "Resumo diario nao enviado (sem runs para $todayKey)."
        return
    }

    $body = Format-DailyDigestMessage -Summary $summary
    $subject = if (Get-Command Get-DailyDigestSubjectLine -ErrorAction SilentlyContinue) {
        Get-DailyDigestSubjectLine -DayKey $todayKey
    } else {
        "[stories-job] resumo diario $todayKey"
    }

    $sent = $false
    if ($dailyDigestChannels -contains "telegram") {
        if (Send-TelegramAlert -Message $body) {
            $sent = $true
        }
    }
    if ($dailyDigestChannels -contains "smtp") {
        if (Send-SmtpAlert -Subject $subject -Body $body) {
            $sent = $true
        }
    }

    if ($sent) {
        $newDigestState = [ordered]@{
            last_sent_day = $todayKey
            last_sent_at = (Get-Date).ToString("yyyy-MM-ddTHH:mm:ssK")
            channels = $dailyDigestChannels
        }
        Write-JsonFile -Path $dailyDigestStatePath -Data $newDigestState
        Write-JobLog "Resumo diario enviado para $todayKey via canais '$($dailyDigestChannels -join ",")'."
    } else {
        Write-JobLog "Resumo diario NAO enviado (canais indisponiveis/falha)." "WARN"
    }
}
