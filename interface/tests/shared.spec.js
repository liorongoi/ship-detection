// The page of a shared server: no window of the system, downloads, and who may do what.
import { expect, test } from '@playwright/test';
import { misfits } from './misfits.js';
import { records, serve } from './service.js';

const ADMINISTRATOR = { name: 'Dana', administrator: true, makes_pdf: false };
const people = () => Array.from({ length: 14 }, (_, i) => ({ id: `p${i}`, name: i ? `Operator ${i} of the northern harbour` : 'Dana', role: i ? 'member' : 'administrator', created_utc: '2027-01-02T10:00:00Z', seen_utc: i % 2 ? null : '2027-01-02T10:00:00Z' }));
let service;
let errors;

const begin = async (page, me, more = {}) => {
  service = await serve({ ...records(), me, people: people(), ...more });
  errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  await page.goto(service.address);
};
test.afterEach(async () => {
  await service.close();
  expect(errors).toEqual([]);
});
const fits = (page, name) => expect.poll(() => page.evaluate(misfits), { message: name }).toEqual([]);

for (const [width, height] of [[1024, 600], [1920, 1080]]) for (const language of ['en', 'he']) {
  test(`the screens of a server fit ${width} x ${height} in ${language}`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await begin(page, ADMINISTRATOR, { language });
    await page.locator('nav button').last().click();
    await expect(page.locator('.options')).toBeVisible();
    await fits(page, 'settings');
    await page.locator('.set').last().getByRole('button').click();
    await expect(page.locator('dialog .item').first()).toBeVisible();
    await page.locator('dialog form input').fill('Noa');
    await page.locator('dialog form .main').click();
    await expect(page.locator('dialog .link input')).toHaveValue(/#key=/);
    await fits(page, 'people');
    await page.keyboard.press('Escape');
    await page.locator('nav button').first().click();
    await page.evaluate(() => undefined);
  });
}

test('images are chosen from the folders of the server', async ({ page }) => {
  await page.setViewportSize({ width: 1024, height: 600 });
  await begin(page, ADMINISTRATOR);
  await page.click('nav button:has-text("Review")');
  await page.locator('.side').getByRole('button', { name: 'Add', exact: true }).first().click();
  await page.click('text="Choose files"');
  const dialog = page.locator('dialog.pick, dialog:has(.pick)');
  await dialog.getByText('/data/images').click();
  await expect(dialog.getByText('week 51')).toBeVisible();
  await fits(page, 'choosing');
  await dialog.locator('input[type=checkbox]').nth(1).check();
  await dialog.locator('input[type=checkbox]').nth(2).check();
  await dialog.getByRole('button', { name: 'Choose', exact: true }).click();
  await expect.poll(() => service.asked.find((one) => one.startsWith('POST images '))).toContain('/data/images/0.zip","/data/images/1.zip');
  expect(service.asked).not.toContain('POST choose');
});

test('what the server writes is saved by the browser', async ({ page }) => {
  await begin(page, ADMINISTRATOR);
  await page.click('nav button:has-text("Settings")');
  const [download] = await Promise.all([page.waitForEvent('download'), page.click('text="Save log"')]);
  expect(download.suggestedFilename()).toBe('log.zip');
  expect(service.asked).toContain('POST support {"path":"/data/exchange/x/log.zip"}');
});

test('an area comes from the computer of the person', async ({ page }) => {
  await begin(page, ADMINISTRATOR);
  await page.click('nav button:has-text("Settings")');
  await page.locator('.set', { hasText: 'AIS' }).getByRole('button', { name: 'Add' }).click();
  await page.locator('dialog input[type=file]').setInputFiles({ name: 'ships.csv', mimeType: 'text/csv', buffer: Buffer.from('a,b') });
  await expect.poll(() => service.asked.some((one) => one.startsWith('PUT uploads/ships.csv'))).toBe(true);
  await expect.poll(() => service.asked.some((one) => one.startsWith('POST ais/look'))).toBe(true);
});

test('a member sees no settings that count for everyone', async ({ page }) => {
  await begin(page, { ...ADMINISTRATOR, name: 'Noa', administrator: false });
  await page.click('nav button:has-text("Settings")');
  await expect(page.getByText('You are Noa.')).toBeVisible();
  for (const name of ['Backup', 'Training data', 'Processor', 'Self-test', 'Close the app']) await expect(page.locator('.set', { hasText: name })).toHaveCount(0);
});

test('the browser remembers who it is, and a page without a link tells nothing', async ({ page, context }) => {
  await begin(page, ADMINISTRATOR);
  const plain = service.address.split('#')[0];
  const second = await context.newPage();
  await second.goto(plain);
  await expect(second.locator('nav')).toBeVisible();
  await second.evaluate(() => localStorage.clear());
  await second.goto(plain);
  await expect(second.getByText('Open the app with your personal link.')).toBeVisible();
  await expect(second.locator('nav')).toHaveCount(0);
});
