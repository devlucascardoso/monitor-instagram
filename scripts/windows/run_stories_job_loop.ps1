param(
    [int]$IntervalSeconds = 900,
    [string[]]$WrapperArgs = @(),
    [switch]$StopOnFailure
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$wrapperPath = Join-Path $PSScriptRoot "run_stories_job.ps1"
if (-not (Test-Path -LiteralPath $wrapperPath)) {
    throw "Wrapper nao encontrado: $wrapperPath"
}

while ($true) {
    Start-Process -FilePath "powershell" -ArgumentList @("-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-File", $wrapperPath) + $WrapperArgs -Wait -NoNewWindow -PassThru | Out-Null
    # capture exit code from child process
    $exit = $LASTEXITCODE
    Write-Output "Execucao finalizada com exit=$exit"

    if ($StopOnFailure -and $exit -ne 0) {
        Write-Output "StopOnFailure ativo e exit != 0; encerrando loop."
        exit $exit
    }

    Write-Output "Aguardando $IntervalSeconds segundos para proxima execucao..."
    Start-Sleep -Seconds $IntervalSeconds
}
