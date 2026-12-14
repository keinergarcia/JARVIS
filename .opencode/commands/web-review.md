---
description: Audit the rendered interface for hierarchy, composition, typography, spacing, color, responsive and UI-guideline defects.
agent: web-director
---

Run the Web Studio visual review.

Scope: $ARGUMENTS

1. Read `DESIGN.md`, `AGENTS.md` and `.opencode/web-studio/rules/visual-quality.md`, `design-system.md`, `responsive-design.md` and `accessibility.md`.
2. Confirm the app is running. If not, start it with the project's real command and record the URL.
3. Delegate to `design-reviewer`. Require screenshots at 1440x900, 1024x768 and 390x844, plus console-error capture.
4. Require the reviewer to load:
   - `impeccable` for `critique` and `audit`.
   - `design-taste-frontend` for its checker and finish gate where the project matches its scope.
   - `web-design-guidelines` for the Web Interface Guidelines.
   - `review-animations` explicitly when motion is in scope.
5. Review in this order: first impression, hierarchy, composition, typography, color/contrast, spacing, imagery/icons, states, responsive, motion, copy, consistency.
6. Compare against Figma only if the Figma MCP server is verified as connected. Otherwise say the comparison was not possible and review against `DESIGN.md`.
7. Every finding must include severity, evidence (screenshot path, viewport, selector), observation, why it matters, a specific fix and an owner.
8. Route fixes:
   - Visual/art direction: `ui-designer`.
   - Implementation: `frontend-engineer`.
   - Motion: `motion-engineer`.
   - Performance: `performance-engineer`.
9. Re-review after fixes. End with `PASS`, `PASS WITH FIXES` or `FAIL` and the conditions to change the verdict.

Do not accept "looks good" as a review. Do not claim a pass for viewports that were not captured.
