$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$tokenPath = Join-Path $Root "data\token"
if (-not (Test-Path $tokenPath)) {
    Write-Host "No hay token; JARVIS no parece estar iniciado." -ForegroundColor Yellow
    exit 1
}
$token = (Get-Content $tokenPath -Raw).Trim()
try {
    Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8765/api/system/stop" `
        -Headers @{ "X-JARVIS-Token" = $token } -TimeoutSec 10 | Out-Null
    Write-Host "JARVIS se está deteniendo." -ForegroundColor Green
} catch {
    Write-Host "No se pudo contactar con el servicio: $($_.Exception.Message)" -ForegroundColor Yellow
    $processes = Get-CimInstance Win32_Process | Where-Object {
        $_.Name -match '^python(w)?\.exe$' -and $_.CommandLine -like '*-m jarvis run*'
    }
    foreach ($process in $processes) {
        Write-Host "Deteniendo PID $($process.ProcessId)..." -ForegroundColor Yellow
        Stop-Process -Id $process.ProcessId -Force -ErrorAction SilentlyContinue
    }
}
