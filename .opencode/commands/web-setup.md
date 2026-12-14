---
description: Analyze the project and prepare the visual system, tooling and quality baseline before design work.
agent: web-director
---

Run the Web Studio setup phase for this project.

Target or scope: $ARGUMENTS

Steps:

1. Read `AGENTS.md`, `DESIGN.md`, `package.json`, the lockfile, framework config, `tsconfig`, existing styles, tokens and component structure.
2. Detect the real stack and conventions. Do not propose a framework swap or a new styling system unless the current one cannot meet the brief.
3. Inventory the existing routes, pages, components, design tokens, assets, forms and interactive states.
4. Verify the MCP servers in `.opencode/opencode.jsonc`:
   - `figma` is configured but requires OAuth through `/mcps`. Do not claim it is connected unless `opencode mcp list` says `connected`.
   - `playwright` should connect automatically on first use.
5. If `DESIGN.md` is missing or is still the studio template, run the discovery and direction work now. Produce a real direction, not a list of adjectives.
6. Record the baseline: current viewports, known visual defects, console errors, test setup and performance risks.
7. Create or update the project test plan if the project uses Playwright. Do not install packages without approval.
8. Return a short report:
   - Stack and conventions detected.
   - Design-system status.
   - MCP status, with unauthenticated servers named.
   - Missing inputs (brand, copy, imagery, Figma link).
   - Recommended next command (`/web-design`, `/web-build`, `/web-review`, `/web-test`, `/web-optimize`).

Do not write production UI in this command. The output is a trustworthy starting point.
