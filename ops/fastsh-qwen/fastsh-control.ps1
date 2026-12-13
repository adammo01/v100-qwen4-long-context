# Check each configured stdio endpoint and show local metadata by default.
[CmdletBinding()]
param(
    [ValidateSet("check","apply","rollback")][string]$Action = "check",
    [ValidateSet("claude","workbuddy","qwen","opencode","desktop","web")][string[]]$Client
)
$ErrorActionPreference="Stop"
Push-Location -LiteralPath $PSScriptRoot
try {
    & "C:\Python311\python.exe" -B -X utf8 deploy.py $Action @Client
    if ($LASTEXITCODE -ne 0) {throw "Check the affected client entry before continuing"}
    if ($Action -eq "check") {
        $Usage = Join-Path $env:LOCALAPPDATA 'qwen-fastsh\v1\usage.jsonl'
        if (Test-Path -LiteralPath $Usage) {
            $Recent = @(Get-Content -LiteralPath $Usage -Tail 1000 | ConvertFrom-Json | Where-Object { $_.t -gt ([DateTimeOffset]::UtcNow.ToUnixTimeSeconds()-86400) })
            if ($Recent.Count) {
                $Sorted = @($Recent.ms | Sort-Object)
                [pscustomobject]@{
                    Calls = $Recent.Count
                    Queries = ($Recent.jobs | Measure-Object -Sum).Sum
                    Errors = @($Recent | Where-Object { $_.error }).Count
                    P50ms = $Sorted[[Math]::Ceiling(0.5 * $Sorted.Count)-1]
                    P90ms = $Sorted[[Math]::Ceiling(0.9 * $Sorted.Count)-1]
                }
            }
        }
    }
} finally {
    Pop-Location
}
