# Accessibility rules

Target: WCAG 2.2 AA, with practical testing. Accessibility is part of design and implementation, not a final checklist.

## 1. Semantics

- Use native elements first: `button`, `a`, `input`, `select`, `textarea`, `label`, `nav`, `main`, `header`, `footer`, `section` with a heading.
- A clickable `div` is a defect. If a custom control is unavoidable, implement role, keyboard behavior, focus and state.
- One `h1` per page, then a logical heading order. Do not choose heading levels for size.
- Use landmarks and a skip link.
- Lists are lists. Tables are tables, with `<th>`, `scope` and a caption where useful.
- Decorative images have `alt=""`. Informative images have specific alt text. Do not start alt text with "image of".

## 2. Keyboard

- Every interactive element is reachable by Tab and operable by keyboard.
- No keyboard traps. Modals trap focus only while open and return focus on close.
- Escape closes overlays where the pattern expects it.
- The focus order matches the visual order.
- Provide visible `:focus-visible` styles with at least 3:1 contrast against the adjacent background.
- Do not remove outlines without a replacement.
- Custom widgets implement the expected arrow, Home/End, Enter/Space and Escape behavior.

## 3. Forms

- Every input has a visible, programmatic label. Placeholder is not a label.
- Required fields are indicated in text, not only with color or an asterisk.
- Errors are announced and associated with the field. Move focus to the first error or an error summary.
- Helper text is connected with `aria-describedby`.
- Do not block paste in password or confirmation fields.
- Autocomplete tokens are used for names, email, address, phone and payment fields.
- Success and failure states are announced to assistive technology.

## 4. Color and contrast

- 4.5:1 for normal text, 3:1 for large text and essential UI boundaries.
- Do not use color alone to convey status, selection, required state or errors.
- Focus indicators, disabled text and placeholder text still need to be readable.
- Check dark mode and image-backed surfaces.

## 5. Motion and timing

- Respect `prefers-reduced-motion: reduce`.
- No flashing content. No autoplaying motion that cannot be paused if it lasts more than five seconds.
- Do not impose time limits without an extension.
- Animations must not block reading, navigation or form completion.
- Provide pause/stop for auto-advancing carousels and marquees that carry information.

## 6. Content and structure

- Page language is set with `lang`.
- Page titles are unique and descriptive.
- Links describe their destination. "Click here" and "Learn more" need context.
- Error messages say what happened and how to fix it.
- Do not use all-caps for long text. If used, keep it short and add tracking.
- Provide captions/transcripts for meaningful audio/video.
- Support text zoom to 200% without loss of content or function.
- Support reflow at 320 CSS px width without two-dimensional scrolling, except for data tables and maps.

## 7. Targets and interaction

- Touch targets at least 24x24 CSS px minimum (WCAG 2.2), 44x44 preferred.
- Provide spacing between adjacent targets.
- Do not require a precise path or dragging as the only way to operate a control. Provide a single-pointer alternative.
- Do not rely on hover for essential content.
- Do not disable zoom or user scaling.

## 8. Images, media and icons

- Informative images have meaningful alt text.
- Complex images have a longer description nearby.
- Icon-only buttons have an accessible name.
- Decorative icons are hidden from assistive technology.
- Video has captions. Audio has a transcript. Autoplay is muted and controllable.

## 9. Testing

Automated checks are a starting point, not proof. Test:

- Keyboard-only navigation through the main flows.
- Screen reader basics: headings, landmarks, labels, errors, dynamic updates.
- Zoom to 200% and reflow at 320px.
- Reduced motion.
- Forced colors/high contrast where the platform supports it.
- Automated scan (axe or equivalent) if the project has it, with manual verification of every finding.

## 10. Common defects to reject

- `div` with `onClick` and no keyboard handler.
- Icon-only button with no accessible name.
- Input with placeholder as its only label.
- Removed focus outline with no replacement.
- Error indicated only by red border.
- Modal without focus trap or return focus.
- Menu that only opens on hover.
- Text baked into an image.
- `aria-label` on a non-interactive element where visible text would be better.
- Positive `tabindex` values.
- `user-select: none` on body text.
- `maximum-scale=1` or `user-scalable=no`.

## 11. Deliverable

Report accessibility work as:

- What was checked, with tool and method.
- What was fixed.
- What remains and why.
- Manual checks that could not be automated.

Never claim WCAG conformance from an automated scan alone.
