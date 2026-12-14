---
description: Run the complete Web Studio audit, fix what is broken, retest and deliver an evidence-backed verdict.
agent: web-director
---

Run the full ELCHIVALEZ Web Studio audit.

Scope: $ARGUMENTS

This command is a coordinated pipeline, not seven agents launched at once. Run phases in order and keep one owner per file.

1. **Baseline**
   - Read `AGENTS.md`, `DESIGN.md`, `package.json`, framework config, tests and current MCP status.
   - Start the app with the real command. Record the URL, build mode and viewports.
   - If `DESIGN.md` is missing, run the setup and design phases before judging the UI.

2. **Direction check**
   - Confirm the interface follows the approved direction. If it does not, route to `ui-designer` and update `DESIGN.md`.

3. **Visual review**
   - Delegate to `design-reviewer` with 1440x900, 1024x768 and 390x844.
   - Require `impeccable` critique/audit, `design-taste-frontend` gate where applicable and `web-design-guidelines`.
   - Require evidence and specific fixes, not opinions.

4. **Functional QA**
   - Delegate to `qa-engineer`.
   - Cover routes, navigation, forms, modals, loading/empty/error states, keyboard, console errors and overflow.
   - Automate the stable flows with Playwright Test.

5. **Motion review**
   - Load `review-animations` and `animation-performance` when motion is present.
   - Verify purpose, interruption and reduced motion.

6. **Performance and accessibility**
   - Delegate measurement to `performance-engineer`.
   - Check contrast, focus, labels, semantics, target sizes, reduced motion and technical SEO.

7. **Fix loop**
   - Group findings by owner. Fix blockers and majors first.
   - Re-run the affected checks after each fix. Do not stack unverified changes.
   - Stop when the gates pass or when a remaining issue needs a user decision.

8. **Deliver**
   - Pass/fail gate table.
   - Before/after evidence and screenshot paths.
   - Files changed.
   - Commands and tests run with results.
   - Unauthenticated or unavailable tools, named explicitly.
   - Remaining risks and recommended next steps.
   - Confirmation that nothing was committed, pushed or deployed without approval.

Do not declare success because the build compiles. Do not fabricate Figma parity, Lighthouse scores, test results or MCP connections.
