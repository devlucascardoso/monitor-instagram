# Backward-compatibility shim.
# Implementation lives in scripts/windows/observability.ps1.
Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$targetScript = Join-Path $PSScriptRoot "scripts\windows\observability.ps1"
if (-not (Test-Path -LiteralPath $targetScript)) {
    throw "Script alvo nao encontrado: '$targetScript'"
}

. $targetScript
