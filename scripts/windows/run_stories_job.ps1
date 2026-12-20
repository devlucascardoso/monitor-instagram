# Backward-compatibility shim.
# Implementation lives in run_stories_job_impl.ps1.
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

$targetScript = Join-Path $PSScriptRoot "run_stories_job_impl.ps1"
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
    -CircuitBreakerFailureThreshold $CircuitBreakerFailureThreshold `
    -CircuitBreakerCooldownHours $CircuitBreakerCooldownHours `
    -MinFreeBytes $MinFreeBytes `
    -DryRun:$DryRun

exit $LASTEXITCODE
