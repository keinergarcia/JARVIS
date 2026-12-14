# Configuración de OpenCode para JARVIS

Este proyecto incluye `.opencode/opencode.jsonc` con:

- Servidor MCP local `jarvis` (stdio).
- Skill `jarvis-desktop` desde `./skills`.
- Plugin V2 local desde `./opencode-plugin`.

Abre OpenCode en la carpeta `JARVIS` y ejecuta `/reload` si ya estaba abierto. Comprueba el servidor con:

```powershell
opencode mcp list
opencode mcp add jarvis --env JARVIS_URL=http://127.0.0.1:8765 -- "C:\Users\Keine\Desktop\PROYECTOS\JARVIS\scripts\jarvis-mcp.cmd"
```

Para instalación global, haz una copia de seguridad y usa `--global`; este repositorio no modifica tu configuración global automáticamente:

```powershell
Copy-Item "$env:USERPROFILE\.config\opencode\opencode.jsonc" "backups\opencode.global.$(Get-Date -Format yyyyMMdd-HHmmss).jsonc"
opencode mcp add jarvis --global -- "C:\Users\Keine\Desktop\PROYECTOS\JARVIS\scripts\jarvis-mcp.cmd"
```

El plugin V2 se puede cargar desde la configuración del proyecto. Si editas su código TypeScript, compílalo con:

```powershell
cd opencode-plugin
npm install
npm run build
```

La Skill se descubre automáticamente por estar en `skills/jarvis-desktop/SKILL.md` y por la entrada `skills` del proyecto.
