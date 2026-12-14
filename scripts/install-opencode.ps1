param(
    [switch]$Global
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
New-Item -ItemType Directory -Force -Path "backups" | Out-Null

$globalConfig = Join-Path $env:USERPROFILE ".config\opencode\opencode.jsonc"
if (Test-Path $globalConfig) {
    Copy-Item $globalConfig "backups\opencode.global.$stamp.jsonc"
    Write-Host "Copia de seguridad de la configuración global creada." -ForegroundColor Green
}

if ($Global) {
    $cli = & "$env:APPDATA\ai.opencode.desktop\cli\2.2.5-x64\opencode-cli.exe" --version 2>$null
    if (-not $cli) {
        Write-Host "No se encontró opencode-cli.exe; configura el MCP manualmente con docs/SETUP.md" -ForegroundColor Yellow
        exit 1
    }
    $python = Join-Path $Root ".venv\Scripts\python.exe"
    $server = Join-Path $Root "mcp-server\server.py"
    & "$env:APPDATA\ai.opencode.desktop\cli\2.2.5-x64\opencode-cli.exe" mcp add jarvis --global -- $python $server
    Write-Host "Servidor MCP jarvis añadido a la configuración global." -ForegroundColor Green
} else {
    Write-Host "Configuración del proyecto ya incluida en .opencode\opencode.jsonc" -ForegroundColor Green
    Write-Host "OpenCode la detecta al abrir esta carpeta. Comprueba: opencode mcp list" -ForegroundColor DarkGray
}
