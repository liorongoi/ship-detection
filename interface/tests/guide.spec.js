// The guides must be readable without an app, a script or a scroll bar (UI-1, INS-7).
import { expect, test } from '@playwright/test';
import { fileURLToPath } from 'node:url';

const at = (name) => `file://${fileURLToPath(new URL(`../public/guide/${name}`, import.meta.url))}`;

for (const [width, height] of [[1024, 600], [1366, 657], [1536, 730], [1920, 969], [3840, 2049]]) {
  test(`every topic of the guides fits ${width} x ${height}`, async ({ page }) => {
    test.slow(); // four guides, topic by topic
    await page.setViewportSize({ width, height });
    for (const name of ['index.html', 'admin.html', 'he/index.html', 'he/admin.html']) {
      await page.goto(at(name));
      await expect(page.locator('section:visible')).toHaveCount(1);
      const links = page.locator('nav a[href^="#"]');
      expect(await links.count()).toBe(await page.locator('section').count());
      for (const link of await links.all()) {
        await link.click();
        const topic = page.locator(`section${await link.getAttribute('href')}`);
        await expect(topic).toBeVisible();
        expect(await topic.evaluate((s) => Math.max(s.scrollHeight - s.clientHeight, s.scrollWidth - s.clientWidth)), `${name} ${await topic.getAttribute('id')}`).toBeLessThanOrEqual(0);
      }
      expect(await page.locator('nav').evaluate((n) => n.scrollHeight - n.clientHeight)).toBeLessThanOrEqual(0);
    }
  });
}
