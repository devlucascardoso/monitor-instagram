# common.ps1 — Shared helper functions for monitor-instagram PowerShell scripts.
# Dot-source this file from run_stories_job.ps1 and observability.ps1.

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

function Normalize-AlertLanguage {
    param(
        [object]$Value,
        [string]$Default = "pt-BR"
    )

    $raw = [string]$Value
    if ([string]::IsNullOrWhiteSpace($raw)) {
        return $Default
    }

    $normalized = $raw.Trim().ToLowerInvariant()
    switch ($normalized) {
        "pt" { return "pt-BR" }
        "pt-br" { return "pt-BR" }
        "en" { return "en-US" }
        "en-us" { return "en-US" }
        default { return $Default }
    }
}

function Normalize-Severity {
    param(
        [object]$Value,
        [string]$Default = "warning"
    )

    $raw = [string]$Value
    if ([string]::IsNullOrWhiteSpace($raw)) {
        return $Default
    }

    $normalized = $raw.Trim().ToLowerInvariant()
    switch ($normalized) {
        "critical" { return "critical" }
        "warning" { return "warning" }
        "info" { return "info" }
        default { return $Default }
    }
}

function Get-UnicodeSymbol {
    param(
        [int]$CodePoint,
        [string]$Fallback = ""
    )

    try {
        return [char]::ConvertFromUtf32($CodePoint)
    } catch {
        return $Fallback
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
        if (Get-Command Write-JobLog -ErrorAction SilentlyContinue) {
            Write-JobLog "Falha ao ler JSON em '$Path': $($_.Exception.Message)" "WARN" | Out-Null
        }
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
