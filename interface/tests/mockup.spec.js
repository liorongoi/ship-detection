import { expect, test } from '@playwright/test';

const address = new URL('../mockup/index.html', import.meta.url).href;
const SIZES = [[1024, 600], [1280, 720], [1366, 768], [1536, 864], [1920, 1080], [3840, 2160], [720, 900], [390, 780]];

/** Names everything that is cut off by the window or by its own panel, or that would scroll. */
function misfits() {
  const found = [];
  const dialog = document.querySelector('dialog[open]');
  for (const e of (dialog ?? document).querySelectorAll('button, input, select, h1, h2, h3, p, dt, dd, small, label, kbd')) {
    const box = e.getBoundingClientRect();
    if (!e.checkVisibility() || !box.width || e.closest('#toast')) continue;
    let [left, top, right, bottom] = [0, 0, innerWidth, innerHeight];
    for (let p = e.parentElement; p; p = p.parentElement) {
      if (getComputedStyle(p).overflow === 'visible') continue;
      const b = p.getBoundingClientRect();
      [left, top, right, bottom] = [Math.max(left, b.left), Math.max(top, b.top), Math.min(right, b.right), Math.min(bottom, b.bottom)];
    }
    if (box.left < left - 1.5 || box.top < top - 1.5 || box.right > right + 1.5 || box.bottom > bottom + 1.5) {
      found.push(`${e.tagName} ${(e.textContent || e.id).trim().slice(0, 30)}`);
    }
  }
  for (const e of document.querySelectorAll('*')) {
    if (/auto|scroll/.test(getComputedStyle(e).overflowY) && e.scrollHeight > e.clientHeight + 2) found.push(`${e.tagName} scrolls`);
  }
  return found;
}

for (const [width, height] of SIZES) {
  test(`every screen fits ${width} x ${height}`, async ({ page }) => {
    const errors = [];
    page.on('pageerror', (error) => errors.push(error.message));
    await page.setViewportSize({ width, height });
    await page.goto(address);
    const fits = async (name) => expect(await page.evaluate(misfits), name).toEqual([]);

    await fits('home');
    await page.click('nav [data-id=map]');
    await fits('map');
    await page.click('[data-act=layers]');
    await fits('layers');
    await page.click('nav [data-id=gallery]');
    await fits('gallery');
    await page.locator('.tile .tick').first().click();
    await fits('gallery with a chosen ship');
    await page.click('nav [data-id=options]');
    for (const tab of ['General', 'Detection', 'AIS data', 'Storage', 'Shortcuts', 'Self-test']) {
      await page.click(`[data-id="${tab}"]`);
      await fits(tab);
    }
    for (const dialog of ['add', 'search', 'ais']) {
      await page.evaluate((name) => actions[name](), dialog);
      await fits(`${dialog} dialog`);
      await page.keyboard.press('Escape');
    }
    expect(errors).toEqual([]);
  });
}

test('ships are reviewed with the keyboard, and undone', async ({ page }) => {
  await page.goto(address);
  const left = () => page.evaluate(() => count('to review'));
  await page.keyboard.press('3');
  const before = await left();
  await page.keyboard.press('a');
  await page.keyboard.press('d');
  expect(await left()).toBe(before - 2);
  await page.keyboard.press('z');
  await page.keyboard.press('z');
  expect(await left()).toBe(before);
});

test('air-gapped mode hides online search', async ({ page }) => {
  await page.goto(address);
  await expect(page.locator('[data-act=search]')).toHaveCount(1);
  await page.click('#mode');
  await expect(page.locator('[data-act=search]')).toHaveCount(0);
});
