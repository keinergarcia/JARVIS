$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$edge = @(
    "${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe",
    "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe"
) | Where-Object { Test-Path $_ } | Select-Object -First 1
$url = "http://127.0.0.1:8765/dashboard"
if ($edge) {
    Start-Process $edge -ArgumentList @("--app=$url", "--window-size=1500,1000")
} else {
    Start-Process $url
}
Write-Host "Dashboard abierto: $url" -ForegroundColor Green
