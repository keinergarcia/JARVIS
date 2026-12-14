---
description: Implement pages and components from the approved DESIGN.md with production frontend quality.
agent: web-director
---

Run the Web Studio build phase.

Scope: $ARGUMENTS

Preconditions:

- `DESIGN.md` exists and contains real decisions. If it is still a template, stop and run `/web-design` first.
- The stack has been detected from the repository. Do not replace it without approval.

1. Break the scope into sections and components. Name the files that will change.
2. Delegate to `frontend-engineer`. Require it to load `react-best-practices` and `composition-patterns` when the stack is React, and `web-design-guidelines` before completion.
3. Build in this order:
   - Semantic structure and content hierarchy.
   - Layout and responsive composition.
   - Design tokens and component states.
   - Data, forms and integration.
   - Motion only after the static composition works.
4. Enforce:
   - 1440x900, 1024x768 and 390x844 at minimum.
   - No horizontal overflow, clipped text or unreachable controls.
   - Visible focus, keyboard access and correct labels.
   - Real copy and real assets, or an explicit, labeled placeholder approved by the user.
   - No dead buttons, placeholder links or fake data in the delivery.
5. Run the project's real typecheck, lint, build and relevant tests. Report exact results.
6. Do not install packages, commit, push or deploy without approval.
7. Return: files changed, sections completed, commands run, screenshots or preview instructions, and remaining work for motion, review, QA or performance.

If a decision is missing from `DESIGN.md`, make the smallest defensible decision, record it in `DESIGN.md`, and continue. Do not silently invent a second visual system.
