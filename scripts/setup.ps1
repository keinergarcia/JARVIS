param(
    [switch]$SkipModels,
    [switch]$Force
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
Write-Host "JARVIS · preparación del entorno" -ForegroundColor Cyan
Write-Host "Raíz: $Root"

$python = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $python) -or $Force) {
    Write-Host "Creando entorno virtual .venv..." -ForegroundColor Yellow
    python -m venv .venv
}

& $python -m pip install --upgrade pip wheel
& $python -m pip install -r requirements.txt

if (-not (Test-Path "config\jarvis.json")) {
    Copy-Item "config\jarvis.example.json" "config\jarvis.json"
    Write-Host "Configuración creada desde el ejemplo." -ForegroundColor Green
}

if (Test-Path "opencode-plugin\package.json") {
    Push-Location "opencode-plugin"
    if (-not (Test-Path "node_modules")) {
        Write-Host "Instalando dependencias del plugin OpenCode..." -ForegroundColor Yellow
        npm install --no-audit --no-fund
    }
    npm run build
    Pop-Location
}

$env:PYTHONPATH = $Root
if (-not $SkipModels) {
    Write-Host "Descargando/verificando modelos locales (wake, Piper, Whisper)..." -ForegroundColor Yellow
    & $python -m jarvis setup-models
}

& $python -m jarvis doctor
Write-Host ""
Write-Host "Listo. Inicia JARVIS con:" -ForegroundColor Green
Write-Host "  powershell -ExecutionPolicy Bypass -File .\scripts\start.ps1" -ForegroundColor White
Write-Host "Para LM Studio: descarga un VLM GGUF y cárgalo; JARVIS lo detecta automáticamente." -ForegroundColor DarkGray
