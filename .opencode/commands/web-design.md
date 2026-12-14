---
description: Create or improve the art direction, design system and project DESIGN.md.
agent: web-director
---

Run the Web Studio design phase.

Brief or scope: $ARGUMENTS

1. Read `AGENTS.md`, the current `DESIGN.md`, the existing UI and any brand assets or Figma links.
2. Load `frontend-design` and `design-taste-frontend`. Use `ui-ux-pro-max` only as a searchable reference, not as the identity.
3. If the brief is thin, propose one concrete subject, audience and primary job, and state your assumptions. Do not stall on questions you can answer with a defensible proposal.
4. Produce one direction with a point of view:
   - Concept and references grounded in the subject.
   - Palette with semantic roles and contrast pairs.
   - Type families, scale, weights, line heights, tracking and measure.
   - Spacing scale, grid, container widths and breakpoints.
   - Radii, borders, elevation and surfaces.
   - Imagery, icon and illustration rules.
   - Motion principles and triggers.
   - Component anatomy and states.
5. Write the decisions into `DESIGN.md`. Remove template guidance that no longer applies. Keep it readable by every agent.
6. If the project already has an interface, use `impeccable` (`critique`, `audit`, `typeset`, `layout`, `colorize`) to identify what to keep, change or remove.
7. Specify the first build: sections, hierarchy, responsive changes, content requirements and edge cases.
8. Return the direction summary, the changed `DESIGN.md`, open questions and the recommended build order.

Do not write production components in this command unless the user explicitly asks for a design spike. Do not install packages.
