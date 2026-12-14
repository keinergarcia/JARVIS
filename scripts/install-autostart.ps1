param(
    [switch]$Remove
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$startup = [Environment]::GetFolderPath("Startup")
$shortcutPath = Join-Path $startup "JARVIS.lnk"

if ($Remove) {
    if (Test-Path $shortcutPath) {
        Remove-Item $shortcutPath -Force
        Write-Host "Inicio automático de JARVIS eliminado." -ForegroundColor Yellow
    } else {
        Write-Host "No había inicio automático configurado." -ForegroundColor DarkGray
    }
    exit 0
}

$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($shortcutPath)
$shortcut.TargetPath = "powershell.exe"
$shortcut.Arguments = "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$Root\scripts\start-background.ps1`""
$shortcut.WorkingDirectory = $Root
$shortcut.WindowStyle = 7
$shortcut.Description = "JARVIS en segundo plano (voz y visión local)"
$shortcut.Save()
Write-Host "JARVIS se iniciará en segundo plano al iniciar sesión." -ForegroundColor Green
Write-Host "Overlay: indicador flotante con micrófono/captura; doble clic abre el dashboard."
Write-Host "Para quitarlo: .\scripts\install-autostart.ps1 -Remove"
