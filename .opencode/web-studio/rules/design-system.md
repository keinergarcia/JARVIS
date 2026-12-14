# Design system rules

These rules define how a Web Studio project turns a brief into a coherent visual system. They are defaults, not a universal identity. `DESIGN.md` is the source of truth for each project.

## 1. Direction before components

No component is built until `DESIGN.md` answers:

- What is the product, who is it for and what is the primary job of the first screen?
- What is the one visual idea that makes this identity specific?
- What are we deliberately not doing?
- Which references ground the direction in the subject's world?

A direction described only as "modern", "clean", "minimal" or "premium" is not a direction.

## 2. Tokens are the contract

Every project defines tokens for:

- Color: background, surface, elevated surface, text primary/secondary/tertiary, border, accent, accent-hover, success, warning, danger, focus.
- Typography: display, heading, body, label, caption, code; size, weight, line height, tracking.
- Spacing: 4/8-based scale with a documented maximum and section rhythm.
- Radius: a small set (typically 0, 4, 8, 12, full). Do not invent a radius per component.
- Elevation: a small set with a stated purpose. If a surface does not need elevation, do not add it.
- Motion: duration and easing tokens, plus reduced-motion behavior.
- Breakpoints: content-driven, with documented behavior at each.

Components reference tokens. Raw hex values, magic spacing and one-off z-index values in components are defects unless they are explicitly documented as an exception.

## 3. Type

- Choose typefaces for the subject, not for a mood board cliché. A financial dashboard and a ceramics studio should not share a display face by default.
- Use a maximum of two families unless the project has a strong editorial reason for more.
- Body text is at least 16px on screen, with a line height around 1.5-1.7 for reading text.
- Body measure is 45-75 characters. Long-form text needs a narrower column than a dashboard.
- Use weight, size, case and spacing for hierarchy. Do not rely on color alone.
- Avoid all-caps for long labels. If used, add tracking and keep it short.
- Test real content: long names, long headings, numbers, dates, currencies, translations and RTL if applicable.

## 4. Color

- Define semantic roles, not a pile of swatches. `--color-accent` is a role; `--blue-500` is a palette entry.
- Meet WCAG 2.2 AA contrast: 4.5:1 for normal text, 3:1 for large text and UI boundaries. Check focus rings against adjacent colors.
- Do not encode meaning in color alone. Pair it with text, icon or shape.
- Gradients are allowed only when they serve a compositional or material purpose. No random purple-to-blue hero gradients.
- Dark mode is designed, not inverted. Re-check contrast, elevation and image treatment.
- Test in grayscale to verify hierarchy survives without hue.

## 5. Space and composition

- Use a consistent spacing scale. Section spacing should create rhythm, not equal padding everywhere.
- Align to a grid. Equal left and right content edges unless an intentional editorial break is documented.
- Prefer fewer, stronger sections over many thin ones. Every section needs a job.
- Use negative space deliberately. Empty space is not a bug, but accidental gaps are.
- Cards are a tool, not a default. Do not put every piece of content in a rounded card with a border and shadow.
- Avoid card-inside-card nesting unless it represents a real hierarchy.

## 6. Imagery and icons

- Prefer real product, place, people or material imagery. If the client has none, use licensed stand-ins and label the limitation internally.
- One image should do one job. Do not use decorative stock photos to fill a layout.
- Reserve aspect ratios and dimensions to prevent layout shift.
- Use one icon family with a consistent stroke weight and corner style. Do not mix filled, outline and emoji icons.
- Decorative imagery is `alt=""`; meaningful imagery has specific alt text.

## 7. Components and states

Every interactive component specifies:

- Default, hover, focus-visible, active, disabled, loading, error and success states.
- Keyboard behavior and focus order.
- Touch target size (at least 44x44 CSS px where practical).
- Content limits and overflow behavior.
- Responsive behavior.
- Reduced-motion behavior.

Buttons must do something. Links must go somewhere. A visual mockup labeled as a prototype is acceptable only when the user asks for one.

## 8. Consistency without monoculture

- Shared patterns belong in shared components or tokens.
- A one-off variant needs a documented reason, not a different padding value.
- Do not force every page into the same hero, three-card row and CTA band. Vary composition by content while keeping the system coherent.
- The design system is a language, not a template.

## 9. DESIGN.md requirements

`DESIGN.md` must contain:

- Brand and product context.
- Audience and primary jobs.
- Art direction and references.
- Palette with roles and contrast pairs.
- Typography and scale.
- Spacing, grid and breakpoints.
- Radii, borders, elevation and surfaces.
- Component inventory and states.
- Imagery and icon rules.
- Motion principles and tokens.
- Accessibility commitments.
- Known constraints and open questions.

Keep it current. A stale `DESIGN.md` is worse than none because agents will follow it.
