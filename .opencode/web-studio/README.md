# ELCHIVALEZ Web Studio — project runtime

This folder is managed by ELCHIVALEZ Web Studio. Activate, check, update or remove it from the central installation:

```powershell
# Activate (installs the studio into this project)
& "$env:USERPROFILE\.config\opencode\web-studio\web-studio.ps1" -ProjectPath "C:\path\to\project" -Action Install

# Verify
& "$env:USERPROFILE\.config\opencode\web-studio\web-studio.ps1" -ProjectPath "C:\path\to\project" -Action Check

# Remove only the studio's own files
& "$env:USERPROFILE\.config\opencode\web-studio\web-studio.ps1" -ProjectPath "C:\path\to\project" -Action Remove
```

What is installed:

- `.opencode/skills/` — the verified upstream skills.
- `.opencode/agents/` — Web Director and six specialists.
- `.opencode/commands/` — `/web-*` commands and `/impeccable`.
- `.opencode/web-studio/rules/` — the detailed rules.
- `.opencode/opencode.jsonc` — Figma and Playwright MCP entries, merged without overwriting.
- `AGENTS.md` — a managed block with the operating contract.
- `DESIGN.md` — seeded only when absent.

Do not edit vendor skill folders by hand. Change the central installation and re-activate. Project-specific design decisions belong in `DESIGN.md`.

Figma requires OAuth: run `/mcps`, select `figma`, and sign in. The server is configured but is not connected until you do. Playwright connects automatically on first use.

See the central docs in `~/.config/opencode/web-studio/docs/`.
