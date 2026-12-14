# Quality gates

A task is not done because it compiles, because one screenshot looks acceptable, or because the agent says it is done. It is done when the gates below pass, or when a remaining failure is explicitly accepted by the user.

## Gate 0: Scope and safety

- [ ] The request and scope are stated.
- [ ] The stack and conventions were inspected before changes.
- [ ] No framework, router, styling system or state library was replaced without approval.
- [ ] No dependency was installed without approval.
- [ ] No secrets, tokens or credentials were written to the project.
- [ ] No commit, push, deploy or publish happened without approval.
- [ ] No destructive command was run.
- [ ] Existing user work was preserved or explicitly discussed.

## Gate 1: Direction

- [ ] `DESIGN.md` exists and contains real decisions, not template text.
- [ ] The direction is specific to the product and audience.
- [ ] Palette, type, spacing, radii, elevation, components, states, motion and breakpoints are defined.
- [ ] The anti-slop list was checked.
- [ ] The design is not a generic hero + three cards + CTA template.
- [ ] Copy is real, specific and free of lorem ipsum.

## Gate 2: Implementation

- [ ] TypeScript typecheck passes (or the project's equivalent).
- [ ] Lint passes (or the project's equivalent).
- [ ] Production build passes.
- [ ] No new `any`, unsafe cast or weakened compiler setting.
- [ ] No unused dependency or dead code.
- [ ] Components use tokens, not scattered raw values.
- [ ] Loading, empty, error, success and disabled states exist where relevant.
- [ ] Forms have labels, validation, error association and success behavior.
- [ ] No dead buttons or placeholder links in a delivery.

## Gate 3: Accessibility

- [ ] Semantic HTML and logical headings.
- [ ] Keyboard access through the main flows.
- [ ] Visible focus-visible styles.
- [ ] Labels for every input and accessible names for icon-only controls.
- [ ] Contrast meets WCAG 2.2 AA.
- [ ] Errors are announced and associated with fields.
- [ ] Modals trap focus and return it on close.
- [ ] `prefers-reduced-motion` is respected.
- [ ] Text zoom to 200% and reflow at 320px do not lose content.
- [ ] Automated scan findings were manually verified.

## Gate 4: Responsive

- [ ] 1440x900 captured.
- [ ] 1024x768 captured.
- [ ] 390x844 captured.
- [ ] 768x1024 captured when the layout has a tablet breakpoint.
- [ ] No horizontal overflow.
- [ ] No clipped text or overlapping controls.
- [ ] Navigation works at every viewport.
- [ ] Touch targets are adequate.
- [ ] Images crop intentionally and do not distort.

## Gate 5: Functional QA

- [ ] Routes and navigation work.
- [ ] Menus, modals, drawers and dropdowns open and close correctly.
- [ ] Forms validate, submit and recover from errors.
- [ ] Loading, empty, error and success states were exercised.
- [ ] Keyboard-only navigation works.
- [ ] Console has no unhandled errors.
- [ ] Network failures are handled or reported.
- [ ] Tests were actually run and the results are reported.

## Gate 6: Motion

- [ ] Every animation has a stated purpose.
- [ ] Triggers, interruption and exit are defined.
- [ ] Hot-path properties are compositor-friendly or justified.
- [ ] Reduced motion is complete.
- [ ] No scroll hijacking, flicker or layout shift.
- [ ] Motion was reviewed in a real browser.

## Gate 7: Performance

- [ ] LCP <= 2.5 s on the target profile, or the exception is documented.
- [ ] CLS <= 0.1.
- [ ] INP <= 200 ms, or TBT is reported as a labeled proxy.
- [ ] Images are correctly sized, formatted and prioritized.
- [ ] Fonts are limited and do not cause avoidable layout shift.
- [ ] Initial route JS and CSS are within the project budget.
- [ ] Third-party scripts are justified and measured.
- [ ] Measurements name the tool, profile and build.

## Gate 8: Delivery

- [ ] Files changed are listed.
- [ ] Commands run and exact results are reported.
- [ ] Screenshots and viewport sizes are listed.
- [ ] Known limitations and unverified areas are stated.
- [ ] Unauthenticated MCP servers are named (for example, Figma before OAuth).
- [ ] Remaining risks are listed.
- [ ] Nothing was committed, pushed or deployed without approval.
- [ ] The user has a clear next step.

## Verdicts

- **PASS:** every applicable gate passes and evidence is provided.
- **PASS WITH FIXES:** only minor/polish items remain, listed with owners and no blockers.
- **FAIL:** any blocker, major visual defect, broken flow, accessibility blocker, unverified critical claim or missing evidence.

The Web Director owns the verdict. A specialist cannot self-certify a gate outside its responsibility.
