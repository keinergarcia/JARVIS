---
description: Design and implement purposeful motion, microinteractions and transitions.
agent: web-director
---

Run the Web Studio motion phase.

Motion scope: $ARGUMENTS

1. Read `DESIGN.md`, the existing interaction code and `.opencode/web-studio/rules/animation-rules.md` and `performance.md`.
2. Load `find-animation-opportunities` and run a read-only audit. It proposes motion with exact values; it does not implement it.
3. Reject every proposal that does not have a purpose, trigger and spatial relationship. Record the rejected items.
4. For the accepted items, load `animate` for new motion and `choreograph` for sequences, entrances, staggers and view swaps.
5. Delegate implementation to `motion-engineer`. Prefer CSS transitions, then the Web Animations API, then Motion or the project's existing library when layout, gestures, springs or orchestration justify it.
6. Require:
   - `transform`/`opacity` on the hot path.
   - Clean interruption and reversal.
   - No scroll hijacking.
   - A complete `prefers-reduced-motion: reduce` behavior.
   - No animation that delays access to content or controls.
7. Load `review-animations` explicitly and review the result against its bar. Use `animation-performance` if there is any jank or frame-budget concern.
8. Verify in the browser at 1440x900, 1024x768 and 390x844. Capture before/after evidence.
9. If the user corrected the motion, load `learn-taste` and write the correction into `DESIGN.md` or the project rules.

Return the motion inventory table, files changed, evidence, rejected animations and remaining risks.
