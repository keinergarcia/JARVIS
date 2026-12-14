# AGENTS.md — ELCHIVALEZ Web Studio

<!-- ELCHIVALEZ WEB STUDIO:START -->
## Web Studio operating contract

This project uses **ELCHIVALEZ Web Studio**. The full system lives in `.opencode/` and the detailed rules are in `.opencode/web-studio/rules/`.

### Before any UI work

1. Read `DESIGN.md`. If it is missing or still a template, run `/web-setup` or `/web-design` before writing interface code.
2. Read `package.json`, the framework config and the existing component conventions. Do not replace the stack without approval.
3. Read the relevant rule files:
   - `.opencode/web-studio/rules/design-system.md`
   - `.opencode/web-studio/rules/visual-quality.md`
   - `.opencode/web-studio/rules/frontend-architecture.md`
   - `.opencode/web-studio/rules/animation-rules.md`
   - `.opencode/web-studio/rules/responsive-design.md`
   - `.opencode/web-studio/rules/accessibility.md`
   - `.opencode/web-studio/rules/performance.md`
   - `.opencode/web-studio/rules/quality-gates.md`

### Default routing

| Work | Agent | Skills |
| --- | --- | --- |
| Direction, art direction, design system | `ui-designer` | `frontend-design`, `design-taste-frontend`, `impeccable`, `ui-ux-pro-max` |
| React/TypeScript implementation | `frontend-engineer` | `react-best-practices`, `composition-patterns`, `web-design-guidelines` |
| Motion | `motion-engineer` | `animate`, `choreograph`, `animation-performance`, `review-animations` |
| Visual review | `design-reviewer` | `impeccable`, `design-taste-frontend`, `web-design-guidelines` |
| Functional and responsive QA | `qa-engineer` | Playwright MCP + Playwright Test |
| Performance, SEO, a11y measurement | `performance-engineer` | measurement tools |

The `web-director` coordinates. Do not launch dependent specialists in parallel or let two agents edit the same file.

### Commands

- `/web-setup` — inspect the project and prepare the visual system.
- `/web-design` — create or revise the art direction and `DESIGN.md`.
- `/web-build` — implement pages and components.
- `/web-animate` — design and implement motion.
- `/web-review` — visual audit with screenshots.
- `/web-test` — Playwright functional, responsive and visual tests.
- `/web-optimize` — performance, SEO and accessibility.
- `/web-full-audit` — complete audit, fix loop and verdict.
- `/impeccable` — the vendor design command set.

### Non-negotiables

- No generic AI templates, random gradients, card soup, fake testimonials or lorem ipsum in a delivery.
- No animation without a purpose, trigger and reduced-motion behavior.
- No page is done because it compiles. Verify at **1440x900, 1024x768 and 390x844**, plus 768x1024 when the layout has a tablet breakpoint.
- Capture screenshots and check console errors. A desktop-only screenshot is not responsive coverage.
- Do not claim Figma, Lighthouse, test or MCP results you did not verify.
- The Figma MCP server requires OAuth through `/mcps`. If it is not connected, say so.
- No commit, push, deploy, publish or destructive command without explicit approval.
- No dependency install, framework swap or global OpenCode configuration change without approval.
- Preserve user-authored files. Record deliberate deviations from the rules in `DESIGN.md`.

### Evidence of done

Report:

- Files changed.
- Commands run and exact results.
- Screenshot paths and viewports.
- Known limitations and unverified areas.
- Remaining risks and next step.
<!-- ELCHIVALEZ WEB STUDIO:END -->
