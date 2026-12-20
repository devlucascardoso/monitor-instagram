# Load shared helpers if not already available (when called independently of run_stories_job.ps1).
if (-not (Get-Command Get-ObjectPropertyValue -ErrorAction SilentlyContinue)) {
    . (Join-Path $PSScriptRoot "common.ps1")
}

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
    $postsTotals = @{
        downloaded_posts = 0
        downloaded_media = 0
        failed_downloads = 0
    }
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
                $profilesMap[$username]["posts_downloaded"] = 0
                $profilesMap[$username]["posts_media_downloaded"] = 0
                $profilesMap[$username]["posts_failed"] = 0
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

        $postsBlock = Get-ObjectPropertyValue -Object $reportObj -Name "posts"
        if ($postsBlock) {
            $postProfiles = Get-ObjectPropertyValue -Object $postsBlock -Name "profiles" -Default @()
            foreach ($postProfile in $postProfiles) {
                $postUser = [string](Get-ObjectPropertyValue -Object $postProfile -Name "username")
                if ([string]::IsNullOrWhiteSpace($postUser)) {
                    $postUser = "unknown"
                }
                if (-not $profilesMap.ContainsKey($postUser)) {
                    $profilesMap[$postUser] = New-MetricBucket
                    $profilesMap[$postUser]["providers"] = @{}
                    $profilesMap[$postUser]["posts_downloaded"] = 0
                    $profilesMap[$postUser]["posts_media_downloaded"] = 0
                    $profilesMap[$postUser]["posts_failed"] = 0
                }
                $pPosts = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $postProfile -Name "downloaded_posts") -Default 0
                $pMedia = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $postProfile -Name "downloaded_media") -Default 0
                $pFail = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $postProfile -Name "failed_downloads") -Default 0
                $profilesMap[$postUser]["posts_downloaded"] += $pPosts
                $profilesMap[$postUser]["posts_media_downloaded"] += $pMedia
                $profilesMap[$postUser]["posts_failed"] += $pFail
                $postsTotals["downloaded_posts"] += $pPosts
                $postsTotals["downloaded_media"] += $pMedia
                $postsTotals["failed_downloads"] += $pFail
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
            posts_downloaded = ConvertTo-IntSafe -Value $profileBucket["posts_downloaded"] -Default 0
            posts_media_downloaded = ConvertTo-IntSafe -Value $profileBucket["posts_media_downloaded"] -Default 0
            posts_failed = ConvertTo-IntSafe -Value $profileBucket["posts_failed"] -Default 0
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
            posts_downloaded = ConvertTo-IntSafe -Value $postsTotals["downloaded_posts"] -Default 0
            posts_media_downloaded = ConvertTo-IntSafe -Value $postsTotals["downloaded_media"] -Default 0
            posts_failed = ConvertTo-IntSafe -Value $postsTotals["failed_downloads"] -Default 0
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
    $totalPosts = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $totalsObj -Name "posts_downloaded") -Default 0
    $totalPostMedia = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $totalsObj -Name "posts_media_downloaded") -Default 0
    $totalPostsFailed = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $totalsObj -Name "posts_failed") -Default 0
    $combinedFailed = $totalFailed + $totalPostsFailed

    $profilesWithAlert = 0
    foreach ($profile in $profiles) {
        $profileFailures = (ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $profile -Name "failed_downloads") -Default 0) + `
            (ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $profile -Name "posts_failed") -Default 0)
        if ($profileFailures -gt 0) {
            $profilesWithAlert += 1
        }
    }

    # Order by operational relevance: failures first, then total new downloads.
    $sortedProfiles = @(
        $profiles |
            Sort-Object `
                @{ Expression = { -1 * ((ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $_ -Name "failed_downloads") -Default 0) + (ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $_ -Name "posts_failed") -Default 0)) } }, `
                @{ Expression = { -1 * ((ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $_ -Name "downloaded") -Default 0) + (ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $_ -Name "posts_media_downloaded") -Default 0)) } }, `
                @{ Expression = { [string](Get-ObjectPropertyValue -Object $_ -Name "username" -Default "") } }
    )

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
    $warningEmoji = if (Get-Command Get-UnicodeSymbol -ErrorAction SilentlyContinue) {
        Get-UnicodeSymbol -CodePoint 0x26A0 -Fallback "!"
    } else {
        "!"
    }
    $okEmoji = if (Get-Command Get-UnicodeSymbol -ErrorAction SilentlyContinue) {
        Get-UnicodeSymbol -CodePoint 0x2705 -Fallback "OK"
    } else {
        "OK"
    }
    if ($language -eq "en-US") {
        if ($combinedFailed -gt 0 -or $profilesWithAlert -gt 0) {
            $statusLabel = "attention"
            $actionLine = "Next action: review failed runs in runs/logs and rerun if needed."
        } elseif ($totalExtracted -eq 0 -and $totalDownloaded -eq 0 -and $totalPostMedia -eq 0) {
            $statusLabel = "no activity"
            $actionLine = "Next action: verify profile/provider health if this is unexpected."
        } else {
            $statusLabel = "ok"
        }
    } else {
        $lines = @()
        if ($combinedFailed -gt 0 -or $profilesWithAlert -gt 0) {
            $statusLabel = "$warningEmoji Atenção: houve $combinedFailed falha(s) hoje."
            $actionLine = "Se repetir amanhã, me avise para eu dar uma olhada."
        } elseif ($totalDownloaded -eq 0 -and $totalPostMedia -eq 0 -and $totalExtracted -eq 0) {
            $statusLabel = "Nenhum arquivo novo hoje."
            $actionLine = "Se isso se repetir nos próximos dias, me avise para eu testar o site."
        } else {
            $statusLabel = "$okEmoji Tudo funcionando normalmente!"
        }

        $headerPrefix = if ([string]::IsNullOrWhiteSpace($digestEmoji)) { "Resumo do dia" } else { "$digestEmoji Resumo do dia" }
        $lines += "$headerPrefix ($dayKey)"
        $lines += $statusLabel
        $lines += ""
        $lines += "Stories baixados: $totalDownloaded"
        $lines += "Posts baixados: $totalPosts"
        if ($combinedFailed -gt 0) {
            $lines += "Falhas: $combinedFailed"
        }
        $lines += "Rodadas hoje: $runsCount"
        if (-not [string]::IsNullOrWhiteSpace($actionLine)) {
            $lines += ""
            $lines += $actionLine
        }

        $activeLines = @()
        $quietCount = 0
        foreach ($profile in $sortedProfiles) {
            $username = [string](Get-ObjectPropertyValue -Object $profile -Name "username")
            $sDown = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $profile -Name "downloaded") -Default 0
            $sFail = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $profile -Name "failed_downloads") -Default 0
            $pDown = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $profile -Name "posts_downloaded") -Default 0
            $pMedia = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $profile -Name "posts_media_downloaded") -Default 0
            $pFail = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $profile -Name "posts_failed") -Default 0
            $pTotalFail = $sFail + $pFail

            if ($sDown -eq 0 -and $pDown -eq 0 -and $pMedia -eq 0 -and $pTotalFail -eq 0) {
                $quietCount += 1
                continue
            }

            $parts = @()
            if ($sDown -gt 0) {
                $label = if ($sDown -eq 1) { "story" } else { "stories" }
                $parts += "$sDown $label"
            }
            if ($pDown -gt 0 -or $pMedia -gt 0) {
                $postLabel = if ($pDown -eq 1) { "post" } else { "posts" }
                $parts += "$pDown $postLabel"
            }
            if ($pTotalFail -gt 0) {
                $failLabel = if ($pTotalFail -eq 1) { "falha" } else { "falhas" }
                $parts += "$pTotalFail $failLabel"
            }

            $indicator = if ($pTotalFail -gt 0) { $warningEmoji } else { "•" }
            $activeLines += "$indicator @$username — $($parts -join ", ")"
        }

        if ($activeLines.Count -gt 0) {
            $lines += ""
            $lines += "Por perfil:"
            $lines += $activeLines
        }
        if ($quietCount -gt 0) {
            $lines += ""
            $otherLabel = if ($quietCount -eq 1) { "outro perfil sem novidade hoje." } else { "outros perfis sem novidade hoje." }
            $lines += "(+ $quietCount $otherLabel)"
        }

        return ($lines -join [Environment]::NewLine)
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
        $lines += "Per profile (sorted by priority):"
    } else {
        $lines += "$digestTitlePrefix Resumo Diario ($dayKey)"
        $lines += "Runs: $runsCount | Extraidos: $totalExtracted | Novos: $totalDownloaded | Pulados: $totalSkipped | Falhas: $totalFailed"
        $lines += "Perfis com alerta: $profilesWithAlert"
        $lines += "Status: $statusLabel"
        if (-not [string]::IsNullOrWhiteSpace($actionLine)) {
            $lines += $actionLine
        }
        $lines += "Por perfil (ordenado por prioridade):"
    }

    $rank = 1
    foreach ($profile in $sortedProfiles) {
        $username = [string](Get-ObjectPropertyValue -Object $profile -Name "username")
        $profileExtracted = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $profile -Name "extracted") -Default 0
        $profileDownloaded = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $profile -Name "downloaded") -Default 0
        $profileSkipped = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $profile -Name "skipped_seen") -Default 0
        $profileFailed = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $profile -Name "failed_downloads") -Default 0

        $profileIndicator = if ($profileFailed -gt 0) { $warningEmoji } else { $okEmoji }
        if ($language -eq "en-US") {
            $lines += "$rank) $profileIndicator ${username} | new=$profileDownloaded ext=$profileExtracted skip=$profileSkipped fail=$profileFailed"
        } else {
            $lines += "$rank) $profileIndicator ${username} | novos=$profileDownloaded ext=$profileExtracted pulados=$profileSkipped falhas=$profileFailed"
        }
        $rank += 1
    }

    if ($sortedProfiles.Count -eq 0) {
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
    $today = $now.Date
    $todayKey = $today.ToString("yyyy-MM-dd")
    $digestState = Read-JsonFile -Path $dailyDigestStatePath
    $lastSentDay = [string](Get-ObjectPropertyValue -Object $digestState -Name "last_sent_day")

    # Determine catch-up window start (last sent + 1, limited by catchup_days)
    $startDate = $today.AddDays(-1 * ($dailyDigestCatchupDays - 1))
    if (-not [string]::IsNullOrWhiteSpace($lastSentDay)) {
        try {
            $parsedLast = [datetime]::ParseExact($lastSentDay, "yyyy-MM-dd", [System.Globalization.CultureInfo]::InvariantCulture).Date.AddDays(1)
            if ($parsedLast -gt $startDate) {
                $startDate = $parsedLast
            }
        } catch {
        }
    }

    $datesToSend = @()
    $cursor = $startDate
    while ($cursor -le $today) {
        $isToday = ($cursor -eq $today)
        if (-not $isToday -or ($now.Hour -ge $dailyDigestSendHour)) {
            $datesToSend += $cursor
        }
        $cursor = $cursor.AddDays(1)
    }

    if (-not $datesToSend -or $datesToSend.Count -eq 0) {
        return
    }

    foreach ($date in $datesToSend) {
        $dayKey = $date.ToString("yyyy-MM-dd")
        if ($dayKey -eq $lastSentDay) {
            continue
        }

        $summary = if ($dayKey -eq $todayKey -and $SummaryForToday -and [string](Get-ObjectPropertyValue -Object $SummaryForToday -Name "date") -eq $dayKey) {
            $SummaryForToday
        } else {
            Build-DailySummaryForDay -DayKey $dayKey
        }

        $runCount = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object (Get-ObjectPropertyValue -Object $summary -Name "runs") -Name "count") -Default 0
        if ($runCount -eq 0) {
            Write-JobLog "Resumo diario nao enviado (sem runs para $dayKey)."
            continue
        }

        $body = Format-DailyDigestMessage -Summary $summary
        $subject = if (Get-Command Get-DailyDigestSubjectLine -ErrorAction SilentlyContinue) {
            Get-DailyDigestSubjectLine -DayKey $dayKey
        } else {
            "[stories-job] resumo diario $dayKey"
        }

        # Save locally for offline viewing (CLI: monitor-instagram digest)
        $localDigestPath = Join-Path $stateDir "last_daily_digest.txt"
        try {
            $digestContent = "Subject: $subject`nDate: $dayKey`nGenerated: $(Get-Date -Format 'yyyy-MM-ddTHH:mm:ssK')`n`n$body"
            Set-Content -Path $localDigestPath -Value $digestContent -Encoding UTF8
        } catch {
            Write-JobLog "Falha ao salvar digest local em '$localDigestPath': $($_.Exception.Message)" "WARN"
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
                last_sent_day = $dayKey
                last_sent_at = (Get-Date).ToString("yyyy-MM-ddTHH:mm:ssK")
                channels = $dailyDigestChannels
            }
            Write-JsonFile -Path $dailyDigestStatePath -Data $newDigestState
            $lastSentDay = $dayKey
            Write-JobLog "Resumo diario enviado para $dayKey via canais '$($dailyDigestChannels -join ",")'."
        } else {
            Write-JobLog "Resumo diario NAO enviado (canais indisponiveis/falha) para $dayKey." "WARN"
        }
    }
}

function Get-DirectorySizeBytes {
    param([string]$Path)

    if ([string]::IsNullOrWhiteSpace($Path) -or -not (Test-Path -LiteralPath $Path)) {
        return [int64]0
    }

    $bytes = [int64]0
    Get-ChildItem -LiteralPath $Path -File -Recurse -ErrorAction SilentlyContinue | ForEach-Object {
        try {
            $bytes += [int64]$_.Length
        } catch {
        }
    }
    return $bytes
}

function Format-SizeHuman {
    param([int64]$Bytes)

    if ($Bytes -lt 1KB) {
        return "$Bytes B"
    }
    if ($Bytes -lt 1MB) {
        return ("{0:N1} KB" -f ($Bytes / 1KB))
    }
    if ($Bytes -lt 1GB) {
        return ("{0:N1} MB" -f ($Bytes / 1MB))
    }
    return ("{0:N2} GB" -f ($Bytes / 1GB))
}

function Build-WeeklySummary {
    param(
        [datetime]$ReferenceDate = (Get-Date),
        [int]$WindowDays = 7,
        [string]$DownloadsPath = ""
    )

    $windowDaysSafe = [Math]::Min(28, [Math]::Max(1, $WindowDays))
    $dayKeys = @()
    for ($offset = 0; $offset -lt $windowDaysSafe; $offset++) {
        $dayKeys += $ReferenceDate.Date.AddDays(-1 * $offset).ToString("yyyy-MM-dd")
    }
    $dayKeys = @($dayKeys | Sort-Object)

    $totals = New-MetricBucket
    $runsTotal = 0
    $daysWithRuns = 0
    $profilesMap = @{}

    foreach ($dayKey in $dayKeys) {
        $summary = Build-DailySummaryForDay -DayKey $dayKey
        $runsObj = Get-ObjectPropertyValue -Object $summary -Name "runs"
        $runCount = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $runsObj -Name "count") -Default 0
        $runsTotal += $runCount
        if ($runCount -gt 0) {
            $daysWithRuns += 1
        }

        $totalsSource = Get-ObjectPropertyValue -Object $summary -Name "totals"
        Add-MetricsFromSource -Bucket $totals -Source $totalsSource

        $profiles = Get-ObjectPropertyValue -Object $summary -Name "profiles" -Default @()
        foreach ($profile in $profiles) {
            $username = [string](Get-ObjectPropertyValue -Object $profile -Name "username" -Default "unknown")
            if ([string]::IsNullOrWhiteSpace($username)) {
                $username = "unknown"
            }

            if (-not $profilesMap.ContainsKey($username)) {
                $profilesMap[$username] = New-MetricBucket
            }
            Add-MetricsFromSource -Bucket $profilesMap[$username] -Source $profile
        }
    }

    $topProfiles = @()
    foreach ($username in $profilesMap.Keys) {
        $bucket = $profilesMap[$username]
        $topProfiles += [ordered]@{
            username = $username
            extracted = ConvertTo-IntSafe -Value $bucket["extracted"] -Default 0
            downloaded = ConvertTo-IntSafe -Value $bucket["downloaded"] -Default 0
            skipped_seen = ConvertTo-IntSafe -Value $bucket["skipped_seen"] -Default 0
            failed_downloads = ConvertTo-IntSafe -Value $bucket["failed_downloads"] -Default 0
        }
    }
    $topProfiles = @(
        $topProfiles |
            Sort-Object `
                @{ Expression = { -1 * (ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $_ -Name "failed_downloads") -Default 0) } }, `
                @{ Expression = { -1 * (ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $_ -Name "downloaded") -Default 0) } }, `
                @{ Expression = { [string](Get-ObjectPropertyValue -Object $_ -Name "username" -Default "") } } |
            Select-Object -First 5
    )

    $downloadsBytes = Get-DirectorySizeBytes -Path $DownloadsPath
    $startDay = $dayKeys[0]
    $endDay = $dayKeys[-1]

    return [ordered]@{
        date_range = [ordered]@{
            start = $startDay
            end = $endDay
            window_days = $windowDaysSafe
            days_with_runs = $daysWithRuns
        }
        runs = [ordered]@{
            total = $runsTotal
        }
        totals = [ordered]@{
            extracted = ConvertTo-IntSafe -Value $totals["extracted"] -Default 0
            downloaded = ConvertTo-IntSafe -Value $totals["downloaded"] -Default 0
            skipped_seen = ConvertTo-IntSafe -Value $totals["skipped_seen"] -Default 0
            failed_downloads = ConvertTo-IntSafe -Value $totals["failed_downloads"] -Default 0
        }
        storage = [ordered]@{
            downloads_bytes = $downloadsBytes
            downloads_human = Format-SizeHuman -Bytes $downloadsBytes
            downloads_path = $DownloadsPath
        }
        profiles = $topProfiles
    }
}

function Format-WeeklyDigestMessage {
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

    $rangeObj = Get-ObjectPropertyValue -Object $Summary -Name "date_range"
    $totalsObj = Get-ObjectPropertyValue -Object $Summary -Name "totals"
    $runsObj = Get-ObjectPropertyValue -Object $Summary -Name "runs"
    $storageObj = Get-ObjectPropertyValue -Object $Summary -Name "storage"
    $profiles = Get-ObjectPropertyValue -Object $Summary -Name "profiles" -Default @()

    $startDay = [string](Get-ObjectPropertyValue -Object $rangeObj -Name "start" -Default "")
    $endDay = [string](Get-ObjectPropertyValue -Object $rangeObj -Name "end" -Default "")
    $windowDays = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $rangeObj -Name "window_days") -Default 7
    $daysWithRuns = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $rangeObj -Name "days_with_runs") -Default 0
    $runsTotal = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $runsObj -Name "total") -Default 0
    $totalExtracted = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $totalsObj -Name "extracted") -Default 0
    $totalDownloaded = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $totalsObj -Name "downloaded") -Default 0
    $totalFailed = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $totalsObj -Name "failed_downloads") -Default 0
    $storageHuman = [string](Get-ObjectPropertyValue -Object $storageObj -Name "downloads_human" -Default "0 B")

    $trendEmoji = if (Get-Command Get-UnicodeSymbol -ErrorAction SilentlyContinue) {
        Get-UnicodeSymbol -CodePoint 0x1F4C8 -Fallback ""
    } else {
        ""
    }
    $warningEmoji = if (Get-Command Get-UnicodeSymbol -ErrorAction SilentlyContinue) {
        Get-UnicodeSymbol -CodePoint 0x26A0 -Fallback "!"
    } else {
        "!"
    }
    $okEmoji = if (Get-Command Get-UnicodeSymbol -ErrorAction SilentlyContinue) {
        Get-UnicodeSymbol -CodePoint 0x2705 -Fallback "OK"
    } else {
        "OK"
    }

    $titlePrefix = if ([string]::IsNullOrWhiteSpace($trendEmoji)) { "[stories-job]" } else { "$trendEmoji [stories-job]" }
    $statusLabel = if ($totalFailed -gt 0) { if ($language -eq "en-US") { "attention" } else { "atencao" } } else { "ok" }
    $actionLine = if ($language -eq "en-US") {
        if ($totalFailed -gt 0) { "Next action: inspect failed runs and retry affected downloads." } else { "Next action: keep scheduler active and monitor trend continuity." }
    } else {
        if ($totalFailed -gt 0) { "Proxima acao: revisar runs com falha e reexecutar downloads afetados." } else { "Proxima acao: manter scheduler ativo e monitorar continuidade da tendencia." }
    }

    $lines = @()
    if ($language -eq "en-US") {
        $lines += "$titlePrefix Weekly Summary ($startDay to $endDay)"
        $lines += "Runs: $runsTotal | Extracted: $totalExtracted | Downloaded: $totalDownloaded | Failed: $totalFailed"
        $lines += "Coverage: $daysWithRuns/$windowDays day(s) with runs"
        $lines += "Downloads size: $storageHuman"
        $lines += "Status: $statusLabel"
        $lines += $actionLine
        $lines += "Top profiles:"
    } else {
        $lines += "$titlePrefix Resumo Semanal ($startDay a $endDay)"
        $lines += "Runs: $runsTotal | Extraidos: $totalExtracted | Novos: $totalDownloaded | Falhas: $totalFailed"
        $lines += "Cobertura: $daysWithRuns/$windowDays dia(s) com execucao"
        $lines += "Espaco downloads: $storageHuman"
        $lines += "Status: $statusLabel"
        $lines += $actionLine
        $lines += "Top perfis:"
    }

    $rank = 1
    foreach ($profile in $profiles) {
        $username = [string](Get-ObjectPropertyValue -Object $profile -Name "username" -Default "unknown")
        $downloaded = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $profile -Name "downloaded") -Default 0
        $failed = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $profile -Name "failed_downloads") -Default 0
        $extracted = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object $profile -Name "extracted") -Default 0
        $indicator = if ($failed -gt 0) { $warningEmoji } else { $okEmoji }
        if ($language -eq "en-US") {
            $lines += "$rank) $indicator ${username} | new=$downloaded ext=$extracted fail=$failed"
        } else {
            $lines += "$rank) $indicator ${username} | novos=$downloaded ext=$extracted falhas=$failed"
        }
        $rank += 1
    }
    if ($profiles.Count -eq 0) {
        if ($language -eq "en-US") {
            $lines += "- no profile metrics in this window"
        } else {
            $lines += "- sem metricas de perfil nesta janela"
        }
    }

    return ($lines -join [Environment]::NewLine)
}

function Get-WeekKey {
    param([datetime]$Date)

    $calendar = [System.Globalization.CultureInfo]::InvariantCulture.Calendar
    $weekRule = [System.Globalization.CalendarWeekRule]::FirstFourDayWeek
    $firstDay = [System.DayOfWeek]::Monday
    $week = $calendar.GetWeekOfYear($Date, $weekRule, $firstDay)
    return ("{0}-W{1:00}" -f $Date.Year, $week)
}

function Send-WeeklyDigestIfDue {
    $enabled = $false
    try {
        $enabled = [bool](Get-Variable -Name weeklyDigestEnabled -ValueOnly -ErrorAction Stop)
    } catch {
        return
    }
    if (-not $enabled) {
        return
    }

    $sendHour = 22
    $sendWeekday = 0
    $windowDays = 7
    $statePath = ""
    $channels = @("telegram", "smtp")
    $downloadsPath = ""

    try { $sendHour = [Math]::Min(23, [Math]::Max(0, [int](Get-Variable -Name weeklyDigestSendHour -ValueOnly -ErrorAction Stop))) } catch {}
    try { $sendWeekday = [Math]::Min(6, [Math]::Max(0, [int](Get-Variable -Name weeklyDigestSendWeekday -ValueOnly -ErrorAction Stop))) } catch {}
    try { $windowDays = [Math]::Min(28, [Math]::Max(1, [int](Get-Variable -Name weeklyDigestWindowDays -ValueOnly -ErrorAction Stop))) } catch {}
    try { $statePath = [string](Get-Variable -Name weeklyDigestStatePath -ValueOnly -ErrorAction Stop) } catch {}
    try { $downloadsPath = [string](Get-Variable -Name downloadsDir -ValueOnly -ErrorAction Stop) } catch {}
    try { $channels = @(Get-Variable -Name weeklyDigestChannels -ValueOnly -ErrorAction Stop) } catch {}

    $now = Get-Date
    if ($now.Hour -lt $sendHour) {
        return
    }
    if ([int]$now.DayOfWeek -ne $sendWeekday) {
        return
    }

    $weekKey = Get-WeekKey -Date $now
    $digestState = if (-not [string]::IsNullOrWhiteSpace($statePath)) { Read-JsonFile -Path $statePath } else { $null }
    $lastSentWeek = [string](Get-ObjectPropertyValue -Object $digestState -Name "last_sent_week")
    if ($lastSentWeek -eq $weekKey) {
        return
    }

    if ([string]::IsNullOrWhiteSpace($downloadsPath)) {
        $downloadsPath = Join-Path $resolvedProjectRoot "downloads"
    }
    $summary = Build-WeeklySummary -ReferenceDate $now.Date -WindowDays $windowDays -DownloadsPath $downloadsPath
    $runsTotal = ConvertTo-IntSafe -Value (Get-ObjectPropertyValue -Object (Get-ObjectPropertyValue -Object $summary -Name "runs") -Name "total") -Default 0
    if ($runsTotal -eq 0) {
        Write-JobLog "Resumo semanal nao enviado (sem runs na janela)."
        return
    }

    $body = Format-WeeklyDigestMessage -Summary $summary
    $subject = if (Get-Command Get-WeeklyDigestSubjectLine -ErrorAction SilentlyContinue) {
        Get-WeeklyDigestSubjectLine -WeekKey $weekKey
    } else {
        "[stories-job] resumo semanal $weekKey"
    }

    $sent = $false
    if ($channels -contains "telegram") {
        if (Send-TelegramAlert -Message $body) {
            $sent = $true
        }
    }
    if ($channels -contains "smtp") {
        if (Send-SmtpAlert -Subject $subject -Body $body) {
            $sent = $true
        }
    }

    if ($sent) {
        if (-not [string]::IsNullOrWhiteSpace($statePath)) {
            $newWeeklyState = [ordered]@{
                last_sent_week = $weekKey
                last_sent_at = (Get-Date).ToString("yyyy-MM-ddTHH:mm:ssK")
                channels = $channels
            }
            Write-JsonFile -Path $statePath -Data $newWeeklyState
        }
        Write-JobLog "Resumo semanal enviado para $weekKey via canais '$($channels -join ",")'."
    } else {
        Write-JobLog "Resumo semanal NAO enviado (canais indisponiveis/falha)." "WARN"
    }
}
