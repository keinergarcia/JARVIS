param(
    [switch]$NoDashboard,
    [switch]$Config,
    [string]$ConfigPath = ""
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$python = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    throw "Falta .venv. Ejecuta primero .\scripts\setup.ps1"
}

if ($ConfigPath) {
    $env:JARVIS_CONFIG = (Resolve-Path $ConfigPath).Path
}

# Si ya hay un servicio sano, solo abre el dashboard.
try {
    $health = Invoke-RestMethod "http://127.0.0.1:8765/health" -TimeoutSec 2
    if ($health.ok) {
        Write-Host "JARVIS ya está en ejecución." -ForegroundColor Green
        if (-not $NoDashboard) { & (Join-Path $PSScriptRoot "open-dashboard.ps1") }
        return
    }
} catch { }

New-Item -ItemType Directory -Force -Path "data\logs" | Out-Null
$outLog = Join-Path $Root "data\logs\service.out.log"
$errLog = Join-Path $Root "data\logs\service.err.log"
Write-Host "Iniciando servicio local JARVIS..." -ForegroundColor Cyan
$process = Start-Process -FilePath $python -ArgumentList @("-m", "jarvis", "run") `
    -WorkingDirectory $Root -WindowStyle Hidden -PassThru `
    -RedirectStandardOutput $outLog -RedirectStandardError $errLog

$ready = $false
for ($i = 0; $i -lt 40; $i++) {
    Start-Sleep -Milliseconds 500
    try {
        $health = Invoke-RestMethod "http://127.0.0.1:8765/health" -TimeoutSec 2
        if ($health.ok) { $ready = $true; break }
    } catch { }
}
if (-not $ready) {
    Write-Host "El servicio no respondió. Revisa $errLog" -ForegroundColor Red
    if (Test-Path $errLog) { Get-Content $errLog -Tail 30 }
    exit 1
}

Write-Host "JARVIS activo (PID $($process.Id))." -ForegroundColor Green
Write-Host "Dashboard: http://127.0.0.1:8765/dashboard"
if (-not $NoDashboard) { & (Join-Path $PSScriptRoot "open-dashboard.ps1") }
Write-Host "Detener: .\scripts\stop.ps1"
