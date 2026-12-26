// The box for questions: only where the assistant is installed, and without a scroll bar.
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
  await expect(page.locator('nav button:has-text("Ask")')).toHaveCount(0);
});

test('without a card the box says so', async ({ page }) => {
  service.data.chat = 'no_card';
  await page.goto(service.address);
  await page.click('nav button:has-text("Ask")');
  await expect(page.locator('.chat')).toContainText('no NVIDIA graphics card');
  await expect(page.locator('.chat textarea')).toHaveCount(0);
});

test('an answer shows what it rests on, and its ships on the map', async ({ page }) => {
  await page.goto(service.address);
  await page.click('nav button:has-text("Ask")');
  await ask(page, 'How many ships move?');
  await expect(page.locator('.talk')).toContainText('There are 9 ships.');
  await expect(page.locator('.talk')).toContainText('Looked up: number of ships (motion moving, group by image): 9.');
  await ask(page, 'And in the first?');
  await expect(page.locator('.talk .asked')).toHaveCount(2);
  await expect.poll(() => service.asked.filter((a) => a.startsWith('POST chat')).length).toBe(2);
  await expect(page.locator('.talk button')).toHaveCount(6);
  await page.click('.talk button:text-is("Ship 1") >> nth=1');
  await expect(page.locator('.card dl')).toBeVisible(); // the ship on the map
  await expect(page.locator('.chat')).toBeVisible();
});

test('a question of the assistant is answered with a button', async ({ page }) => {
  service.data.says = ({ text }) => (text === 'Radar' ? { text: 'There are 4 ships.', basis: 'data', lookups: [], ships: [] }
    : { text: 'Which images do you mean?', basis: 'question', options: ['Radar', 'All images'], lookups: [], ships: [] });
  await page.goto(service.address);
  await page.click('nav button:has-text("Ask")');
  await ask(page, 'How many ships are there?');
  await expect(page.locator('.talk')).toContainText('It asks, so that it does not have to guess.');
  expect((await page.evaluate(misfits)).filter((w) => !w.startsWith('P '))).toEqual([]);
  await page.click('.talk button:text-is("Radar")');
  await expect(page.locator('.talk')).toContainText('There are 4 ships.');
  await expect(page.locator('.talk button')).toHaveCount(0);
});

test('a long conversation turns pages, and follows the newest answer', async ({ page }) => {
  const line = 'This is a sentence of an answer that is long enough to need more than one line in the box.';
  service.data.says = ({ text }) => ({ text: `${text} begins.\n${Array(16).fill(line).join('\n')}`, basis: 'data', lookups: [], ships: [] });
  await page.setViewportSize({ width: 1024, height: 600 });
  await page.goto(service.address);
  await page.click('nav button:has-text("Ask")');
  const seen = (words) => page.locator('.talk p', { hasText: words }).evaluate((p) => {
    const [a, b] = [p.getClientRects()[0], p.closest('.talk').getBoundingClientRect()];
    return a.left >= b.left - 1 && a.right <= b.right + 1 && a.top >= b.top - 1 && a.bottom <= b.bottom + 1;
  });
  await ask(page, 'First');
  await expect(page.locator('.chat .pages')).toContainText(/Page 1 of [2-9]/);
  expect(await seen('First begins')).toBe(true);
  await ask(page, 'Second');
  await expect(page.locator('.talk')).toContainText('Second begins');
  await expect.poll(() => seen('Second begins')).toBe(true);
  expect(await seen('First begins')).toBe(false);
  await page.click('.chat >> text=‹ Back');
  await page.click('.chat >> text=Next ›');
  await expect.poll(() => seen('Second begins')).toBe(true);
  expect((await page.evaluate(misfits)).filter((w) => !w.startsWith('P '))).toEqual([]);
});

test('a failure keeps the question, and Stop gives it back', async ({ page }) => {
  service.data.says = () => ({ problem: 'The assistant is still busy with another question. Wait a moment.' });
  await page.goto(service.address);
  await page.click('nav button:has-text("Ask")');
  await ask(page, 'Hello?');
  await expect(page.locator('.talk .bad')).toContainText('still busy');
  service.data.wait = 10_000;
  await ask(page, 'Again?');
  await page.click('.chat button:text-is("Stop")');
  await expect(page.locator('.chat textarea')).toHaveValue('Again?');
  await expect(page.locator('.talk .asked')).toHaveCount(1);
});
