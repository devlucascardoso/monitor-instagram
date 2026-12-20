$ErrorActionPreference = 'Stop'

function New-IsolatedJobRoot {
    param(
        [string]$CircuitOpenUntil,
        [int]$AllInconclusiveStreak = 3,
        [int]$ProbeExtracted = 0,
        [string]$ProbeProfileStatus = "inconclusive"
    )
    $root = Join-Path $env:TEMP ("stories_cb_test_" + [Guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Path (Join-Path $root "state") -Force | Out-Null
    New-Item -ItemType Directory -Path (Join-Path $root "runs\logs") -Force | Out-Null

    $cfg = @{
        observability = @{
            daily_summary = @{ enabled = $false }
            daily_digest = @{ enabled = $false }
            weekly_digest = @{ enabled = $false }
        }
    } | ConvertTo-Json -Depth 5
    Set-Content -Path (Join-Path $root "config.json") -Value $cfg -Encoding UTF8

    $state = [ordered]@{
        zero_extracted_streak = $AllInconclusiveStreak
        all_inconclusive_streak = $AllInconclusiveStreak
        circuit_open_until = $CircuitOpenUntil
        last_extracted = 0
        last_profile_status_counts = @{ inconclusive = 1 }
    } | ConvertTo-Json -Depth 4
    Set-Content -Path (Join-Path $root "state\stories_job_state.json") -Value $state -Encoding UTF8

    $report = [ordered]@{
        totals = @{
            extracted = $ProbeExtracted
            downloaded = $ProbeExtracted
            failed_downloads = 0
        }
        profiles = @(
            @{
                username = "tester"
                extracted = $ProbeExtracted
                downloaded = $ProbeExtracted
                profile_status = $ProbeProfileStatus
            }
        )
    } | ConvertTo-Json -Depth 5
    Set-Content -Path (Join-Path $root "runs\logs\stories_run_20261202_000001.json") -Value $report -Encoding UTF8

    return $root
}

function Invoke-StoriesJobDryRun {
    param([string]$RootPath)
    $script = Join-Path $PSScriptRoot "..\run_stories_job.ps1"
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = "powershell"
    $psi.Arguments = "-NoProfile -ExecutionPolicy Bypass -File `"$script`" -ProjectRoot `"$RootPath`" -DryRun"
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.UseShellExecute = $false
    $proc = [System.Diagnostics.Process]::Start($psi)
    $stdout = $proc.StandardOutput.ReadToEnd()
    $stderr = $proc.StandardError.ReadToEnd()
    $proc.WaitForExit()
    return [pscustomobject]@{
        ExitCode = $proc.ExitCode
        Output = "$stdout`n$stderr"
    }
}

Describe "run_stories_job.ps1 circuit breaker" {
    It "skips execution when circuit_open_until is in the future" {
        $future = ([DateTimeOffset]::Now.AddHours(6)).ToString("yyyy-MM-ddTHH:mm:ssK")
        $root = New-IsolatedJobRoot -CircuitOpenUntil $future
        try {
            $res = Invoke-StoriesJobDryRun -RootPath $root
            $res.ExitCode | Should Be 0
            ($res.Output -match "circuit breaker aberto") | Should Be $true
            ($res.Output -match "\[DRY-RUN\] Would execute") | Should Be $false
        } finally {
            Remove-Item -Path $root -Recurse -Force -ErrorAction SilentlyContinue
        }
    }

    It "runs recovery probe when cooldown expired and resets on healthy report" {
        $past = ([DateTimeOffset]::Now.AddHours(-1)).ToString("yyyy-MM-ddTHH:mm:ssK")
        $root = New-IsolatedJobRoot -CircuitOpenUntil $past -ProbeExtracted 1 -ProbeProfileStatus "ok"
        try {
            $res = Invoke-StoriesJobDryRun -RootPath $root
            $res.ExitCode | Should Be 0
            ($res.Output -match "\[DRY-RUN\] Would execute") | Should Be $true
            $updated = Get-Content -Path (Join-Path $root "state\stories_job_state.json") -Raw | ConvertFrom-Json
            $updated.all_inconclusive_streak | Should Be 0
            $updated.circuit_open_until | Should Be $null
        } finally {
            Remove-Item -Path $root -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
}
