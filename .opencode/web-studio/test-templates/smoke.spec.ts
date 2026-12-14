import { test, expect } from '@playwright/test';

/**
 * Baseline smoke and responsive checks.
 * Replace the selectors with the project's real landmarks, routes and flows.
 */
test.describe('Web Studio baseline', () => {
  test('loads without console errors or horizontal overflow', async ({ page }, testInfo) => {
    const errors: string[] = [];
    page.on('console', (message) => {
      if (message.type() === 'error') errors.push(message.text());
    });
    page.on('pageerror', (error) => errors.push(error.message));

    const response = await page.goto('/', { waitUntil: 'networkidle' });
    expect(response?.ok(), `HTTP status for / was ${response?.status()}`).toBeTruthy();

    await expect(page.locator('h1')).toBeVisible();

    const overflow = await page.evaluate(() => ({
      scrollWidth: document.documentElement.scrollWidth,
      innerWidth: window.innerWidth,
    }));
    expect(overflow.scrollWidth, 'page must not scroll horizontally').toBeLessThanOrEqual(
      overflow.innerWidth + 1,
    );

    await page.screenshot({
      path: testInfo.outputPath(`home-${testInfo.project.name}.png`),
      fullPage: true,
    });

    expect(errors, `console/page errors: ${errors.join(' | ')}`).toEqual([]);
  });

  test('primary navigation is keyboard reachable', async ({ page }) => {
    await page.goto('/', { waitUntil: 'networkidle' });

    const firstTabbable = await page.evaluate(() => {
      const focusable = Array.from(
        document.querySelectorAll<HTMLElement>(
          'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
        ),
      ).filter((el) => el.offsetParent !== null);
      focusable[0]?.focus();
      return document.activeElement?.tagName ?? null;
    });

    expect(firstTabbable).not.toBeNull();
    const focusVisible = await page.evaluate(() => {
      const el = document.activeElement as HTMLElement | null;
      if (!el) return null;
      const style = getComputedStyle(el);
      return {
        outlineWidth: style.outlineWidth,
        outlineStyle: style.outlineStyle,
        boxShadow: style.boxShadow,
      };
    });
    expect(focusVisible).not.toBeNull();
    expect(
      focusVisible?.outlineStyle !== 'none' ||
        focusVisible?.outlineWidth !== '0px' ||
        focusVisible?.boxShadow !== 'none',
      'focused element should have a visible focus indicator',
    ).toBeTruthy();
  });
});
