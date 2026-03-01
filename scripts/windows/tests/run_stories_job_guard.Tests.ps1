$ErrorActionPreference = 'Stop'

Describe "run_stories_job.ps1 space guard" {
    It "fails early when free space is below MinFreeBytes" {
        $script = Join-Path $PSScriptRoot "..\\run_stories_job.ps1"

        $psi = New-Object System.Diagnostics.ProcessStartInfo
        $psi.FileName = "powershell"
        $psi.Arguments = "-NoProfile -ExecutionPolicy Bypass -File `"$script`" -MinFreeBytes 100TB -DryRun"
        $psi.RedirectStandardOutput = $true
        $psi.RedirectStandardError = $true
        $psi.UseShellExecute = $false

        $proc = [System.Diagnostics.Process]::Start($psi)
        $proc.WaitForExit()

        $proc.ExitCode | Should -Be 10
    }
}
