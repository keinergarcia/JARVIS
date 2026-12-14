---
description: Run Playwright functional, responsive, interaction and visual regression tests and fix reproducible failures.
agent: web-director
---

Run the Web Studio test phase.

Scope: $ARGUMENTS

1. Inspect the project's test setup, `playwright.config.ts`, scripts and existing tests. Do not replace an existing runner without approval.
2. If Playwright Test is missing, propose the exact install command and ask for approval before installing `@playwright/test` or browsers.
3. Delegate to `qa-engineer`. Require the test matrix:
   - 1440x900 desktop.
   - 1024x768 tablet.
   - 390x844 mobile.
   - Add 768x1024 if the layout has a tablet-specific breakpoint.
4. Cover the real flows: routes, navigation, mobile menu, CTAs, forms and validation, modals/drawers, loading, empty, error and success states, keyboard-only navigation, focus, horizontal overflow and console errors.
5. Explore with Playwright MCP first; then automate stable flows with Playwright Test. Use real selectors, not brittle text matches where a role/name is available.
6. Capture screenshots and, where appropriate, visual baselines. Store artifacts under the project's test output directory.
7. For each failure, record viewport, URL, selector, steps, expected, actual, screenshot and console log.
8. Route fixes to the owning specialist, then re-run the failed tests and the full suite.
9. Clean up temporary files you created. Do not delete user assets or baselines.

Return the pass/fail matrix, exact commands, artifact paths, flaky/unverified areas and the gate verdict. A compiling app is not a tested app.
