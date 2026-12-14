# Performance rules

Performance is a product feature. Measure, change one thing, re-measure. Never present a lab score as field data.

## 1. Targets

For a typical content or marketing page on a mid-range mobile device:

| Metric | Target |
| --- | --- |
| LCP | <= 2.5 s |
| CLS | <= 0.1 |
| INP | <= 200 ms |
| TTFB | <= 800 ms where controllable |
| Total JS (compressed, initial route) | <= 200 KB for a marketing page; justify anything above |
| Total CSS (compressed) | <= 60 KB for a marketing page; justify anything above |

For apps and dashboards, set route-level budgets in `DESIGN.md` or the project performance doc. Do not apply marketing budgets to a complex authenticated app without context.

## 2. Measure correctly

- Lighthouse for lab metrics, mobile and desktop, with the same build and device profile.
- Playwright traces or Chrome performance profiles for runtime cost.
- Build output for bundle sizes.
- Bundle analyzer for composition.
- Real-user monitoring for field data, clearly labeled.
- Test on a throttled mid-range profile, not only a high-end desktop.

Record tool, version, device/profile, URL, build mode and date.

## 3. Loading

- Serve compressed text (Brotli/gzip).
- Preconnect only to origins that are actually used on the critical path. Do not preconnect to ten domains.
- Preload the LCP image and the primary font when appropriate. Do not preload everything.
- Defer non-critical scripts. Avoid render-blocking third-party tags.
- Use HTTP caching and immutable hashed assets.
- Use a CDN/edge according to the deployment target.
- Avoid redirect chains and unnecessary round trips.

## 4. Images

- Use AVIF/WebP with fallbacks when the platform supports it.
- Serve responsive `srcset`/`sizes`; do not send a 2400px image to a 390px viewport.
- Set width/height or aspect ratio to reserve space.
- The hero/LCP image is not lazy-loaded. Below-the-fold images are.
- Compress and crop intentionally. Do not ship a 4 MB PNG for a decorative element.
- Use CSS/SVG for simple shapes and icons instead of raster images.

## 5. Fonts

- Prefer a small number of weights and styles.
- Use `font-display: swap` or `optional` according to the brand tradeoff.
- Subset when possible.
- Self-host where privacy, reliability or performance justifies it.
- Avoid layout shift from font swapping: match fallback metrics or use `size-adjust`.
- Do not load a 900 KB variable font for one heading.

## 6. JavaScript

- Keep the initial route's JS lean.
- Use route-level code splitting and dynamic imports for heavy or interaction-only code.
- Avoid barrel imports that pull an entire library into the client.
- Audit dependencies before adding them; prefer platform APIs and small focused packages.
- Avoid hydration of static content. Use server components or static HTML where possible.
- Move expensive work off the main thread (Web Workers) when it blocks interaction.
- Do not ship polyfills for browsers the project does not support.
- Remove unused dependencies and dead code.

## 7. Rendering and interaction

- Avoid long tasks. Break up work or defer it.
- Avoid layout thrashing: batch reads and writes.
- Use `content-visibility` and virtualization for long lists where appropriate.
- Use passive listeners for scroll and touch.
- Debounce/throttle only when the interaction semantics allow it; do not make input feel laggy.
- Avoid animating layout properties. See `animation-rules.md`.
- Keep INP low: event handlers should do the minimum synchronous work.

## 8. CSS

- Avoid unused CSS and heavy frameworks for a small page.
- Keep critical CSS small; load the rest without blocking.
- Avoid expensive selectors and excessive `filter`/`backdrop-filter` on large surfaces.
- Use containment (`contain`, `content-visibility`) where it helps.
- Do not use `@import` for critical styles.

## 9. Third parties

- Every third-party script needs a job and an owner.
- Load analytics and marketing tags after the main content or on interaction, where the vendor allows.
- Do not add a chat widget, heatmap and A/B tool to a page that has not measured the cost.
- Audit third-party main-thread and network cost.

## 10. Technical SEO

- One descriptive `<title>` and meta description per page.
- Canonical URL where needed.
- Correct status codes and redirects.
- `robots.txt` and sitemap for indexable sites.
- Structured data only where it is accurate.
- Semantic headings and crawlable content. Do not hide primary content behind client-only rendering without SSR/prerender if search visibility matters.
- Open Graph and social images with correct dimensions.
- `lang` and hreflang when multilingual.

## 11. Budget enforcement

- Define budgets in the project and enforce them in CI or a pre-delivery check where possible.
- Track the initial route, not only the total build.
- Fail or flag a regression rather than relying on memory.

## 12. Reporting

A performance report includes:

- Before/after table with metric, tool, profile and value.
- What changed and why.
- What could not be measured.
- Remaining risks.
- No score quoted from a different page, build or device.
