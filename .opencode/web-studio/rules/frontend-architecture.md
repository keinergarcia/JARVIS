# Frontend architecture rules

These rules apply to new work and to refactors. Existing project conventions win when they are coherent; document deviations instead of silently rewriting the stack.

## 1. Inspect before deciding

Before writing code, read:

- `package.json`, lockfile, `tsconfig.json`, framework config and scripts.
- The routing model, data layer, styling system, component library and test setup.
- Existing components that solve a similar problem.

Do not change the framework, router, styling system, state library or build tool without explicit approval.

## 2. Recommended stack when starting fresh

Choose only what the brief needs:

- React + TypeScript for interactive product UI.
- Vite for a client-rendered app; Next.js when SEO, server rendering, server actions or route-level data justify it.
- Tailwind CSS or CSS Modules with design tokens. Do not mix three styling approaches in one feature.
- Motion (or the project's existing animation library) for layout, gestures, springs and orchestration; CSS for simple state transitions.
- TanStack Query for server state when the app has client-side data fetching and caching needs.
- React Router for client routing when the framework does not provide it.
- Zod for runtime validation at trust boundaries.
- Lucide for icons when the project has no icon system.
- Supabase only when the product actually uses it; never add a backend because it is convenient for a demo.

## 3. Component architecture

- Components own one reason to change. Extract when a component owns a distinct behavior, not at an arbitrary line count.
- Prefer composition over boolean-prop proliferation. Use compound components, slots and explicit variants.
- Keep a clear boundary between primitives, composites and page-level sections.
- Co-locate styles, tests and stories with the component when the project does.
- Public component APIs are typed and documented. Internal helpers stay internal.
- Avoid inline components defined inside render. They remount and lose state.
- Do not create a generic `Card` with twelve props; create the composition the product needs.

## 4. React and Next.js

- Server components by default in Next.js. Add `use client` at the smallest interactive boundary.
- Do not use `useEffect` for derived state. Compute during render or move the work to the event.
- Use functional state updates when the next state depends on the previous one.
- Memoize only when a measured or structurally obvious render cost exists. Do not blanket `useMemo`/`useCallback`.
- Keep context providers narrow. Split state and actions when consumers need only one.
- Use `useDeferredValue`/`useTransition` for expensive UI that should not block input.
- Avoid barrel imports that pull large modules into the client bundle.
- Use dynamic imports for heavy, below-the-fold or interaction-only code.
- In Next.js, use the framework's image, font and metadata primitives unless there is a measured reason not to.

## 5. State

- Local UI state stays local.
- Lift state only when a sibling or parent genuinely needs it.
- Server state belongs in TanStack Query, SWR, framework loaders or the existing data layer.
- URL state belongs in the URL when it should be shareable, bookmarkable or back-button friendly.
- Global stores are for genuinely global client state, not for avoiding prop drilling through two levels.
- Model async state as a discriminated union (`idle | loading | success | error`), not three booleans.

## 6. Data and forms

- Validate external data at the boundary. Do not trust API responses or URL params.
- Keep secrets server-side. Never put tokens in client code, localStorage or source files.
- Handle loading, empty, error, success and partial-failure states.
- Prevent double submits and preserve user input on error.
- Use optimistic updates only when rollback is defined.
- Use accessible labels, descriptions, error messages and focus management. Placeholder text is not a label.

## 7. Styling

- Tokens over raw values.
- A predictable class strategy: utility-first, CSS Modules or a component library, not all three in one feature.
- No global CSS for a single component unless the project's system requires it.
- Keep z-index on a documented scale. Arbitrary `z-index: 9999` is a defect.
- Prefer logical properties (`margin-inline`, `padding-block`) for internationalization.
- Support dark mode through tokens, not duplicated component styles.

## 8. TypeScript

- `strict` for new projects.
- No `any` in new code. Use `unknown` and narrow.
- Discriminated unions for state and variants.
- Validate at the boundary with Zod or the existing validator.
- Export public prop types; keep internal types local.
- Do not weaken compiler or lint settings to make a build pass.

## 9. Testing

- Unit tests for pure logic and tricky state.
- Component tests for interaction and accessibility behavior.
- E2E for critical user journeys, not every button.
- Visual regression for stable, high-value regions, not the whole page by default.
- Test behavior and accessible roles, not implementation details.

## 10. Hygiene

- No unused dependencies.
- No dead code or commented-out blocks in a delivery.
- No `console.log` left in production code unless it is a deliberate, gated diagnostic.
- No `!important` unless overriding a third-party style and documented.
- No `dangerouslySetInnerHTML` with untrusted content.
- No client-side authorization checks as the only protection.
- Keep the bundle lean: inspect what a dependency costs before adding it.
