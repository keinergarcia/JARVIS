# DESIGN.md

> This file is the visual contract for this project. Replace every instruction with a real decision before building UI. Keep it current. If a decision changes, change it here first.

## 1. Context

- **Product:**
- **One-line description:**
- **Audience:**
- **Primary job of the first screen:**
- **Primary conversion or action:**
- **Brand attributes (3-5, specific):**
- **What this is deliberately not:**

## 2. Art direction

- **Concept (one paragraph):**
- **Visual references (with links):**
- **Subject-world cues (materials, places, tools, vernacular):**
- **Composition strategy (editorial, product-led, data-led, image-led, etc.):**
- **What makes this identity impossible to swap onto a competitor:**

## 3. Palette

| Token | Value | Role | Contrast on background |
| --- | --- | --- | --- |
| `--color-bg` | | Page background | |
| `--color-surface` | | Cards, panels | |
| `--color-surface-elevated` | | Modals, popovers | |
| `--color-text` | | Primary text | |
| `--color-text-muted` | | Secondary text | |
| `--color-text-subtle` | | Captions, metadata | |
| `--color-border` | | Dividers, inputs | |
| `--color-accent` | | Primary action | |
| `--color-accent-hover` | | Hover | |
| `--color-focus` | | Focus ring | |
| `--color-success` | | Success | |
| `--color-warning` | | Warning | |
| `--color-danger` | | Error/destructive | |

Dark mode strategy:

- [ ] Separate palette with re-checked contrast
- [ ] Not supported (state why)

## 4. Typography

- **Display family:**
- **Body family:**
- **Mono family (if any):**
- **Loading strategy:**

| Role | Size | Weight | Line height | Tracking | Use |
| --- | --- | --- | --- | --- | --- |
| Display | | | | | Hero |
| H1 | | | | | Page title |
| H2 | | | | | Section |
| H3 | | | | | Subsection |
| Body | | | | | Reading |
| Label | | | | | UI |
| Caption | | | | | Metadata |

- **Body measure:** 45-75 characters.
- **Responsive type strategy:** (clamp values, breakpoint changes)
- **Fallback stack and metric matching:**

## 5. Space and grid

- **Spacing scale:**
- **Section rhythm:**
- **Container widths:**
- **Grid:**
- **Alignment rules:**
- **Maximum content width for reading:**

## 6. Surfaces

- **Radii scale:**
- **Border rules:**
- **Elevation scale and purpose:**
- **Background treatments allowed:**
- **Background treatments forbidden:**

## 7. Components

For each component, list anatomy, variants and states.

| Component | Variants | States | Notes |
| --- | --- | --- | --- |
| Button | primary, secondary, ghost, destructive | default, hover, focus, active, disabled, loading | |
| Input | text, select, textarea | default, focus, filled, error, disabled | |
| Card | | | |
| Modal | | | |
| Navigation | desktop, mobile | | |
| Table | | | |
| Empty state | | | |

## 8. Imagery and icons

- **Image sources and licensing:**
- **Art direction (crop, color, grain, treatment):**
- **Icon family and stroke:**
- **Illustration policy:**
- **Alt-text policy:**

## 9. Motion

- **Principles:**
- **Duration tokens:**
- **Easing/spring tokens:**
- **Entrance strategy:**
- **Hover/press strategy:**
- **Scroll strategy:**
- **Reduced-motion behavior:**

## 10. Responsive

| Name | Width | Layout changes | Navigation |
| --- | --- | --- | --- |
| Mobile | 390 | | |
| Tablet portrait | 768 | | |
| Tablet landscape | 1024 | | |
| Desktop | 1440 | | |

## 11. Accessibility commitments

- Target: WCAG 2.2 AA.
- Contrast verified for every text/background pair.
- Keyboard paths:
- Focus management:
- Screen-reader notes:
- Reduced motion:
- Known exceptions and why:

## 12. Content and tone

- **Voice:**
- **Headline style:**
- **CTA style:**
- **Words to avoid:**
- **Real content status:** (final copy / draft approved by user / missing)

## 13. Constraints and open questions

- **Technical constraints:**
- **Brand assets missing:**
- **Figma source:** (link, or "not provided")
- **Open questions:**
- **Decisions made without the user and why:**
