# Animation rules

Motion is a design material with a cost. These rules set the default bar. If the project loads `design-taste-frontend`, its specific motion layer (hover lift, image zoom, entrance, gate) wins for those components; the physics, accessibility and performance rules here still apply.

## 1. Purpose test

An animation must do at least one of:

- Explain a state change.
- Preserve spatial continuity between views.
- Confirm an action.
- Direct attention to new content.
- Express the product's character at a moment that matters.

If it does none of these, remove it.

## 2. Decision order

1. Purpose.
2. Trigger.
3. Element and spatial relationship.
4. Property.
5. Curve and duration.
6. Interruption behavior.
7. Exit behavior.
8. Reduced-motion equivalent.

Do not start with a library or a duration.

## 3. Properties

Animate:

- `transform` (translate, scale, rotate).
- `opacity`.
- `clip-path`, `filter` and `background-position` only when measured and justified.

Avoid on the hot path:

- `width`, `height`, `top`, `left`, `right`, `bottom`, `margin`, `padding`.
- `box-shadow` on large surfaces.
- `filter: blur()` on large areas or many elements.

If layout must change, animate a transform-based surrogate or accept an instant layout change with a crossfade.

## 4. Timing

Typical ranges, to be tuned per interaction:

| Interaction | Duration |
| --- | --- |
| Hover/press feedback | 120-180 ms |
| Small state transition | 180-240 ms |
| Dropdown/tooltip | 160-220 ms |
| Modal/sheet/panel | 240-320 ms |
| Page or view transition | 300-500 ms |
| Hero entrance | 400-700 ms, with stagger |

- Exit animations are usually faster than entrances.
- Stagger by 30-70 ms and cap the total. A 12-item list should not take 2 seconds.
- Do not use one global duration for every interaction. A tooltip and a modal are not the same event.

## 5. Easing and springs

- Entrances: ease-out variants that decelerate into place.
- Exits: ease-in or a faster ease-out.
- State changes: a smooth ease-in-out with a slight overshoot only when the product's character supports it.
- Springs: define stiffness/damping or use a proven preset. Avoid bouncy springs on error, destructive or professional financial interactions.
- Motion should start from the user's current expectation. Do not jump to a start state before animating.

## 6. Interruption and reversal

- Rapid hover in/out must not flicker or queue.
- A modal opened and closed mid-animation must settle cleanly.
- A view swap must cancel or reverse the outgoing animation.
- A route change must not leave orphaned overlays or scroll locks.
- Test with a slow CPU and repeated input.

## 7. Scroll

- Prefer native scroll.
- Scroll-triggered reveals are allowed when they clarify sequence; they must not hide content from users who scroll quickly or use keyboard navigation.
- Do not hijack scroll, pin sections for long narratives or force users through a timeline to reach the content they came for.
- Parallax must not cause motion sickness or layout shift. Disable it under reduced motion.
- Scroll listeners must be passive and must not perform layout reads on every event.

## 8. Gestures

- Gestures supplement controls; they do not replace accessible buttons.
- Define thresholds, velocity behavior, cancellation and snap points.
- Respect the platform's back gesture and scroll direction.
- Test on touch hardware or an accurate emulator; a mouse drag is not a touch test.

## 9. Reduced motion

Every animation has a reduced-motion behavior:

- Remove transforms, parallax, blur, large scale changes and long scroll effects.
- Keep opacity fades short or make the state change instant.
- Do not remove essential content or feedback.
- Respect both `prefers-reduced-motion: reduce` and a user-facing motion preference if the product has one.

## 10. Performance

- Target 60 fps on a mid-range device. Measure with a trace when in doubt.
- Keep animations on the compositor when possible.
- Use `will-change` only around the animation and remove it afterward.
- Avoid animating many independent layers at once.
- Test with CPU throttling and a realistic viewport, not only on a high-end desktop.

## 11. Library policy

- CSS transitions for hover, focus, press and simple state changes.
- Web Animations API for imperative sequences that need cancellation or dynamic values.
- Motion for layout animations, gestures, springs, presence and orchestration.
- Do not add a motion library for one fade. Do not hand-roll spring physics when a proven library is already installed.
- Do not mix two motion systems in the same interaction unless there is a documented reason.

## 12. Review checklist

- Purpose stated.
- Trigger and interruption defined.
- Properties are compositor-friendly or justified.
- Duration and easing fit the event.
- Exit is handled.
- Reduced motion is complete.
- No scroll hijack.
- No layout shift.
- No flicker on rapid input.
- Measured or observed in a real browser.
