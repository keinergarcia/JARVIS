---
description: Measure and improve Core Web Vitals, loading, JavaScript cost, rendering, technical SEO and accessibility.
agent: web-director
---

Run the Web Studio optimization phase.

Scope: $ARGUMENTS

1. Read `DESIGN.md`, `package.json`, the build config, deployment target and `.opencode/web-studio/rules/performance.md`, `accessibility.md` and `quality-gates.md`.
2. Measure before changing anything. Use the project's existing tooling first, then Lighthouse, Playwright traces, build output and bundle analysis.
3. Record the environment and exact numbers:
   - LCP, CLS, INP (or TBT as a labeled lab proxy).
   - Total and route JS, CSS and image weight.
   - Render-blocking requests, third-party scripts and font loading.
   - Accessibility and technical SEO issues that affect the brief.
4. Delegate diagnosis to `performance-engineer`. It reports; it does not edit.
5. Prioritize by user impact:
   - Remove or defer work blocking the first render.
   - Fix LCP, then CLS, then main-thread work and INP.
   - Optimize below-the-fold media last.
6. Route approved fixes to `frontend-engineer`. Do not sacrifice accessibility, content or correctness for a score.
7. Re-measure after each change and keep or revert based on evidence.
8. Update the project's performance budget and where it is enforced.
9. Report before/after tables with tool, device/profile and value; list what could not be measured and why.

Do not claim Core Web Vitals pass from a single lab run. Do not quote a score from a different page, build or device. Do not install packages, commit, push or deploy without approval.
