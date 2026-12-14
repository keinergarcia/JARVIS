param(
    [string]$ConfigPath = ""
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

# Sin dashboard y sin consola: el servicio corre oculto y el overlay muestra
# micrófono/captura y permite silenciar, pausar o detener.
$args = @()
if ($ConfigPath) {
    & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot "start.ps1") -NoDashboard -Config -ConfigPath $ConfigPath
} else {
    & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot "start.ps1") -NoDashboard
}
