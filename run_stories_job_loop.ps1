# Backward-compatibility shim.
# Implementation lives in scripts/windows/run_stories_job_loop.ps1.
param(
    [int]$IntervalSeconds = 900,
    [string[]]$WrapperArgs = @(),
    [switch]$StopOnFailure
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$targetScript = Join-Path $PSScriptRoot "scripts\windows\run_stories_job_loop.ps1"
if (-not (Test-Path -LiteralPath $targetScript)) {
    throw "Script alvo nao encontrado: '$targetScript'"
}

& $targetScript `
    -IntervalSeconds $IntervalSeconds `
    -WrapperArgs $WrapperArgs `
    -StopOnFailure:$StopOnFailure

exit $LASTEXITCODE
