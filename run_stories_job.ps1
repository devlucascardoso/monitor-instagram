# Backward-compatibility shim.
# Implementation lives in scripts/windows/run_stories_job.ps1.
param(
    [string]$ProjectRoot = $PSScriptRoot,
    [string]$ConfigPath = "config.json",
    [string]$PythonExe = "python",
    [string]$EnvFile = ".env",
    [int]$MaxAttempts = 3,
    [int[]]$BackoffSeconds = @(30, 90),
    [int]$ZeroExtractedConsecutiveAlertThreshold = 3,
    [switch]$DryRun
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$targetScript = Join-Path $PSScriptRoot "scripts\\windows\\run_stories_job.ps1"
if (-not (Test-Path -LiteralPath $targetScript)) {
    throw "Script alvo nao encontrado: '$targetScript'"
}

& $targetScript `
    -ProjectRoot $ProjectRoot `
    -ConfigPath $ConfigPath `
    -PythonExe $PythonExe `
    -EnvFile $EnvFile `
    -MaxAttempts $MaxAttempts `
    -BackoffSeconds $BackoffSeconds `
    -ZeroExtractedConsecutiveAlertThreshold $ZeroExtractedConsecutiveAlertThreshold `
    -DryRun:$DryRun

exit $LASTEXITCODE

