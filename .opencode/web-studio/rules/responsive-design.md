# Responsive design rules

Responsive is a composition problem, not a CSS afterthought. Every page is designed and verified at the widths below, plus any project-specific breakpoint.

## 1. Required viewports

| Name | Size | Purpose |
| --- | --- | --- |
| Desktop | 1440x900 | Primary composition and above-the-fold story |
| Small desktop / landscape tablet | 1024x768 | Layout compression and navigation changes |
| Tablet portrait | 768x1024 | Breakpoint behavior, grids, tables |
| Mobile | 390x844 | Primary mobile composition and touch |

Projects may add widths for their real breakpoints. Do not test only 1440 and call it responsive.

## 2. Breakpoints

- Choose breakpoints from content behavior, not device names alone.
- Document them in `DESIGN.md`.
- Test just above and just below each breakpoint, not only at the named width.
- Avoid a breakpoint for every component. Use container queries when a component's layout depends on its container, not the viewport.
- Use `clamp()` for fluid type and spacing with sensible min/max values. Do not let text become unreadably small on mobile or absurdly large on wide screens.

## 3. Layout

- No horizontal scroll at any viewport unless it is an intentional, accessible data table or carousel.
- No clipped text, overlapping elements or controls pushed off-screen.
- Reorder content by importance on mobile. Do not preserve desktop DOM order if it hurts the mobile story.
- Collapse multi-column layouts at the point where the columns stop being readable, not at a fixed device width.
- Preserve equal content edges and the grid's rhythm across widths.
- Avoid fixed heights on content containers. Let content define height.
- Use `min-height` with `dvh`/`svh` carefully and provide fallbacks.

## 4. Navigation

- Desktop navigation does not become a tiny hamburger with the same density.
- Mobile menus: focus trap, Escape to close, return focus, scroll lock, visible close control, keyboard access.
- Do not hide primary navigation behind a hover-only interaction.
- Sticky headers must not cover anchored content or consume too much mobile height.
- Provide a skip link and a logical focus order.

## 5. Touch and input

- Touch targets at least 44x44 CSS px where practical, with spacing between adjacent targets.
- Do not rely on hover for essential information or actions.
- Provide visible `:active` feedback.
- Inputs use the correct `type`, `inputmode`, `autocomplete` and font size (at least 16px on iOS to avoid zoom).
- Do not disable zoom.
- Test with a keyboard, touch and a screen reader, not only a mouse.

## 6. Typography and media

- Body text remains readable without zoom at 390px.
- Headings wrap intentionally. Avoid orphan words and single-character lines.
- Images use responsive sources and `sizes`; reserve dimensions to prevent layout shift.
- Art direction may crop differently per breakpoint; do not simply scale down a wide image.
- Video and heavy media must not autoplay with sound or block interaction.

## 7. Tables and data

- Tables scroll inside a labeled container rather than forcing the page to scroll.
- On mobile, consider a stacked card view, priority columns or a detail view. Do not shrink a 12-column table into unreadable text.
- Keep numeric alignment and units consistent.
- Charts remain legible and have a text or table alternative.

## 8. States

- Test loading, empty, error and long-content states at every viewport.
- A modal that fits on desktop may need a full-screen sheet on mobile.
- A dropdown that fits on desktop may need a different pattern on touch.
- Sticky footers and cookie banners must not cover the primary action.

## 9. Verification

At each required viewport:

- Capture a screenshot.
- Check `document.documentElement.scrollWidth <= window.innerWidth`.
- Check for clipped or overlapping elements.
- Navigate with the keyboard.
- Open and close menus, modals and forms.
- Check console errors.
- Test reduced motion.

A desktop screenshot is not evidence of mobile quality.
