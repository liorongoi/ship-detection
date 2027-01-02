// The box for questions: only where the assistant is installed, and under the insights.
import { expect, test } from '@playwright/test';
import { misfits } from './misfits.js';
import { serve } from './service.js';

let service;
test.beforeEach(async () => { service = await serve(); });
test.afterEach(() => service.close());

const ask = async (page, text) => { await page.fill('.chat textarea', text); await page.keyboard.press('Enter'); };

test('without the assistant there is no box', async ({ page }) => {
  service.data.chat = 'none';
  await page.goto(service.address);
  await expect(page.locator('nav button:has-text("Settings")')).toBeVisible();
  await expect(page.locator('.item').first()).toBeVisible();
  await page.click('nav button:has-text("Insights")');
  await expect(page.locator('.known')).toBeVisible();
  await expect(page.locator('.chat')).toHaveCount(0);
});

test('without a card the box says so', async ({ page }) => {
  service.data.chat = 'no_card';
  await page.goto(service.address);
  await page.click('nav button:has-text("Insights")');
  await expect(page.locator('.chat')).toContainText('no NVIDIA graphics card');
  await expect(page.locator('.chat textarea')).toHaveCount(0);
});

test('an answer shows what it rests on, and its targets on the map', async ({ page }) => {
  await page.goto(service.address);
  await page.click('nav button:has-text("Insights")');
  await ask(page, 'How many targets move?');
  await expect(page.locator('.talk')).toContainText('There are 9 targets.');
  await expect(page.locator('.talk')).toContainText('Looked up: number of targets (motion moving, group by image): 9.');
  await ask(page, 'And in the first?');
  await expect(page.locator('.talk .asked')).toHaveCount(2);
  await expect.poll(() => service.asked.filter((a) => a.startsWith('POST chat')).length).toBe(2);
  await expect(page.locator('.talk button')).toHaveCount(8); // three targets and a chart each
  await page.click('.talk button:text-is("Target 1") >> nth=1');
  await expect(page.locator('.card dl')).toBeVisible(); // the target, on the map beside the answer
  await expect(page.locator('.talk .asked')).toHaveCount(2);
  await page.click('text=See it in the image');
  await expect(page.locator('nav [aria-current]')).toHaveText('Review');
  await expect(page.locator('.card dl')).toBeVisible();
  await page.click('nav button:has-text("Insights")');
  await expect(page.locator('.talk .asked')).toHaveCount(2); // the conversation stays
});

test('a question of the assistant is answered with a button', async ({ page }) => {
  service.data.says = ({ text }) => (text === 'Radar' ? { text: 'There are 4 targets.', basis: 'data', lookups: [], targets: [] }
    : { text: 'Which images do you mean?', basis: 'question', options: ['Radar', 'All images'], lookups: [], targets: [] });
  await page.goto(service.address);
  await page.click('nav button:has-text("Insights")');
  await ask(page, 'How many targets are there?');
  await expect(page.locator('.talk')).toContainText('It asks, so that it does not have to guess.');
  expect((await page.evaluate(misfits))).toEqual([]);
  await page.click('.talk button:text-is("Radar")');
  await expect(page.locator('.talk')).toContainText('There are 4 targets.');
  await expect(page.locator('.talk button')).toHaveCount(0);
});

test('a long conversation scrolls, and follows the newest answer', async ({ page }) => {
  const line = 'This is a sentence of an answer that is long enough to need more than one line in the box.';
  service.data.says = ({ text }) => ({ text: `${text} begins.\n${Array(16).fill(line).join('\n')}`, basis: 'data', lookups: [], targets: [] });
  await page.setViewportSize({ width: 1024, height: 600 });
  await page.goto(service.address);
  await page.click('nav button:has-text("Insights")');
  const seen = (words) => page.locator('.talk p', { hasText: words }).evaluate((p) => {
    const [a, b] = [p.getClientRects()[0], p.closest('.talk').getBoundingClientRect()];
    return a.top >= b.top - 1 && a.bottom <= b.bottom + 1;
  });
  await ask(page, 'First');
  await expect(page.locator('.talk')).toContainText('First begins');
  await expect.poll(() => seen('First begins')).toBe(true);
  await ask(page, 'Second');
  await expect(page.locator('.talk')).toContainText('Second begins');
  await expect.poll(() => seen('Second begins')).toBe(true);
  expect(await seen('First begins')).toBe(false);
  await page.hover('.talk');
  await page.mouse.wheel(0, -20_000);
  await expect.poll(() => seen('First begins')).toBe(true);
  expect(await page.evaluate(misfits)).toEqual([]);
});

test('an answer arrives while another screen is open', async ({ page }) => {
  service.data.wait = 1500;
  await page.goto(service.address);
  await page.click('nav button:has-text("Insights")');
  await ask(page, 'How many targets move?');
  await page.click('nav button:has-text("Review")');
  await page.waitForTimeout(2000);
  await page.click('nav button:has-text("Insights")');
  await expect(page.locator('.talk')).toContainText('There are 9 targets.');
});

test('a failure keeps the question, and Stop gives it back', async ({ page }) => {
  service.data.says = () => ({ problem: 'The assistant is still busy with another question. Wait a moment.' });
  await page.goto(service.address);
  await page.click('nav button:has-text("Insights")');
  await ask(page, 'Hello?');
  await expect(page.locator('.talk .bad')).toContainText('still busy');
  service.data.wait = 10_000;
  await ask(page, 'Again?');
  await page.click('.chat button:text-is("Stop")');
  await expect(page.locator('.chat textarea')).toHaveValue('Again?');
  await expect(page.locator('.talk .asked')).toHaveCount(1);
});

test('what an answer compared is shown as a chart and a table, instead of the map', async ({ page }) => {
  const rows = Array.from({ length: 31 }, (_, i) => [`2026-10-${String(i + 1).padStart(2, '0')}`, i + 4, i, 4, 120.5, i % 3 ? 11.2 : null]);
  service.data.says = ({ text }) => ({ text: 'The last day has the most.', basis: 'data', lookups: [], targets: [],
    tables: text === 'Plain?' ? [] : [
      { title: 'Targets by day', columns: ['Day', 'Targets', 'Moving', 'Standing', 'Median length, m', 'Median speed, kn'], rows, chart: [2, 3], note: '31 of 40 are shown' },
      { title: 'Lengths and speeds of 94 targets', columns: ['Measure', 'Smallest', 'Largest'], rows: [['Length, m', 21, 333]], chart: [], note: '' }] });
  await page.goto(service.address);
  await page.click('nav button:has-text("Insights")');
  await ask(page, 'How many each day?');
  const board = page.locator('.board');
  await expect(board.locator('h2')).toHaveText('Targets by day');
  await expect(board.locator('.pile')).toHaveCount(31);
  const high = (n) => board.locator('.pile').nth(n).evaluate((p) => [...p.children].reduce((sum, i) => sum + i.getBoundingClientRect().height, 0));
  expect(await high(30)).toBeGreaterThan(100); // the most targets
  expect(await high(0) / await high(30)).toBeCloseTo(4 / 34, 1);
  await expect(board.locator('.line').nth(1)).toHaveText('2026-10-01404120.5–');
  await expect(page.locator('.stage .tools')).toBeHidden();
  for (const [width, height] of [[1440, 810], [1024, 600], [720, 900]]) {
    await page.setViewportSize({ width, height });
    await page.waitForTimeout(150);
    expect(await page.evaluate(misfits), `${width}`).toEqual([]);
  }
  await board.locator('button:text-is("Table")').click(); // both do not fit here
  await expect(board.locator('.line').nth(1)).toBeVisible();
  await board.locator('button:has-text("Lengths and speeds")').click();
  await expect(board.locator('.pile')).toHaveCount(0);
  await expect(board).toContainText('333');
  await board.locator('text=Back to the map').click();
  await expect(page.locator('.stage .tools')).toBeVisible();
  await page.click('.talk button:text-is("Show the chart")');
  await expect(board.locator('.pile')).toHaveCount(31);
  await ask(page, 'Plain?'); // nothing to compare, so the map is back
  await expect(board).toHaveCount(0);
});
