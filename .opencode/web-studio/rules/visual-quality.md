# Visual quality rules

The bar is a design studio that would be embarrassed by a generic template. These rules are review criteria, not suggestions.

## 1. Hierarchy

- Each screen has one primary message and one primary action. Secondary actions must be visibly secondary.
- A viewer should understand what the page is, who it is for and what to do next within three seconds.
- Use size, weight, contrast, position and space to establish order. Do not make everything large, bold or colored.
- Section headings should describe the content, not decorate the page.
- If two elements compete for attention, one of them is wrong.

## 2. Composition

- Align to a grid. Check optical alignment, not only mathematical alignment.
- Keep equal left and right content edges unless an intentional editorial break is part of the direction.
- Vary section rhythm: not every section is a centered stack, and not every section is a three-column card row.
- Use asymmetry deliberately. A 7/5 split can be stronger than a 6/6 split when the content supports it.
- Do not let the hero consume the entire story. The first screen should earn the scroll.
- Avoid excessive borders, pills, badges and shadows. Use one strong surface treatment instead of five weak ones.

## 3. Typography

- The display face must be chosen for the subject, not for a trend.
- Establish a clear scale. Adjacent levels should be visibly different.
- Body line length: 45-75 characters. Line height: roughly 1.5-1.7 for reading text.
- Headings need tighter tracking and line height than body, not the same values scaled up.
- Avoid orphan words and single-word last lines in hero headlines where practical.
- Use real content for type tests. Long headings, long names, numbers and dates expose weak scales.
- Do not use more than two families without a documented editorial reason.

## 4. Color and contrast

- Every text/background pair meets WCAG 2.2 AA. Verify, do not assume.
- Focus indicators are visible on every surface. Never remove the focus ring without a replacement.
- Disabled states remain readable. "Looks disabled" is not a reason to fail contrast.
- Use color as a supporting signal, never the only signal.
- Gradients, glows and blurs must have a compositional reason and must not reduce text contrast.
- Dark mode is a separate design pass. Check elevation, borders and image treatment.

## 5. Imagery

- Use real, relevant imagery at the highest quality the page can afford.
- Do not stretch, squash or crop away the subject's meaning.
- Reserve aspect ratios and dimensions to avoid layout shift.
- The hero image is usually the LCP element: prioritize it, do not lazy-load it.
- Decorative imagery is `alt=""`. Informative imagery gets specific alt text.
- Avoid generic abstract blobs when the subject has a real visual world.

## 6. Icons

- One family. Consistent stroke weight, corner style and optical size.
- Icons support labels; they do not replace labels for unfamiliar actions.
- Icon-only buttons need an accessible name and a tooltip where the meaning is not obvious.
- Do not use emoji as UI icons.

## 7. States

Design and verify:

- Default, hover, focus-visible, active, disabled, loading, error, success, empty and permission-denied.
- Long content, missing images and slow network.
- First load, refresh and navigation between views.
- Dark/light and reduced motion.

A component that only has a default state is unfinished.

## 8. Responsive composition

- Mobile is a composition, not a squeezed desktop.
- Reorder content by importance, not by DOM accident.
- Touch targets are at least 44x44 CSS px where practical.
- No horizontal scroll. No clipped text. No overlap.
- Navigation patterns change with the viewport; a desktop mega-menu does not become a tiny hamburger with the same content density.

## 9. Copy

- Specific beats generic. "Book a 30-minute fitting" beats "Get started".
- No lorem ipsum in a delivery.
- No claims that cannot be supported by the product.
- Error messages say what happened, why and what to do next.
- Empty states explain the value and the next action.
- One tone of voice across the page. Do not mix corporate, playful and technical registers without a reason.

## 10. Anti-slop list

Reject or revise:

- Centered hero + gradient blob + three feature cards + generic dashboard mockup.
- Purple-to-blue gradients used as a substitute for a brand.
- Glassmorphism on every surface.
- Random border radii and inconsistent shadows.
- Six accent colors with no semantic roles.
- Icon sets mixed across libraries.
- Cards inside cards inside cards.
- Huge empty sections with one small line of text.
- Animation that hides a weak composition.
- Stock photos of people pointing at laptops.
- Fake testimonials, fake logos and fake metrics in a delivery.
- "Empower", "seamless", "next-generation", "unlock" and "revolutionize" without evidence.
- A design that could be swapped onto a competitor with no changes.

## 11. Review standard

A visual finding must include:

- Severity and evidence (screenshot, viewport, selector).
- The observed defect and its user consequence.
- A specific fix, not a vibe.
- The owner.

"Looks good" is not a review. "Looks bad" is not a review either.
