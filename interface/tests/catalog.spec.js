// The catalog of images: the screen at every size in both languages, and what the operator does there.
import { expect, test } from '@playwright/test';
import { HEBREW } from '../src/he';
import { faint } from './contrast.js';
import { misfits } from './misfits.js';
import { ALGORITHMS, catalogued, records, serve } from './service.js';

const SIZES = [[1024, 600], [1280, 720], [1366, 768], [1536, 864], [1920, 1080], [3840, 2160], [720, 900]];
let service;
let errors;
let asked;

/** The catalog screen with made-up folders. `change` prepares them. */
async function open(page, change = () => undefined) {
  const data = catalogued(records());
  data.algorithm = ALGORITHMS.ships;
  change(data);
  service = await serve(data);
  await page.goto(service.address);
  await page.click(`nav button:has-text("${data.language === 'he' ? HEBREW.Catalog : 'Catalog'}")`);
  await expect(page.locator('.catalog .side .item, .results.start').first()).toBeVisible({ timeout: 15_000 }); // the map is drawn first
}
test.beforeEach(({ page }) => {
  [errors, asked] = [[], []];
  page.on('request', (request) => { if (request.method() !== 'GET') asked.push({ call: `${request.method()} ${new URL(request.url()).pathname}`, body: request.postData() }); });
  page.on('pageerror', (error) => errors.push(error.message));
});
test.afterEach(async () => {
  await service.close();
  expect(errors).toEqual([]);
});
const calls = () => asked.map((one) => one.call);
const searched = () => JSON.parse(asked.filter((one) => one.call === 'POST /api/catalog/search').at(-1)?.body ?? '{}');
const items = (page) => page.locator('.catalog .side .item');
const folders = (page) => page.locator('dialog .item');

for (const lang of ['en', 'he']) {
  for (const [width, height] of SIZES) {
    test(`the catalog fits ${width} x ${height} in ${lang}`, async ({ page }) => {
      test.setTimeout(180_000); // the map is drawn without a graphics card here, up to 4K
      await page.setViewportSize({ width, height });
      await open(page, (data) => { data.language = lang; });
      const fits = (name) => expect.poll(() => page.evaluate(misfits), { message: name, timeout: 15_000 }).toEqual([]);
      await expect(items(page).first()).toBeVisible();
      await fits('images');
      await items(page).first().locator('input').check();
      await fits('with a tick');
      for (const show of ['others', 'unusable']) {
        await page.locator('.catalog select').first().selectOption(show);
        await expect(items(page)).toHaveCount(2, { timeout: 15_000 }); // drawing at 4K holds up the answer
        await fits(show);
      }
      await page.locator('.catalog .side h2 ~ button').click();
      await expect(folders(page).first()).toBeVisible();
      await fits('folders');
      await folders(page).first().locator('.plain').click();
      await fits('a folder on its way out');
      await page.keyboard.press('Escape');
      service.data.folders = [];
      service.change();
      await page.reload();
      await page.click(`nav button:has-text("${lang === 'he' ? HEBREW.Catalog : 'Catalog'}")`);
      await expect(page.locator('.results.start')).toBeVisible();
      await fits('start');
    });
  }
}

for (const theme of ['light', 'dark']) {
  test(`words of the catalog stand out in the ${theme} theme`, async ({ page }) => {
    await page.addInitScript((value) => localStorage.setItem('theme', value), theme);
    await open(page);
    const clear = async (name) => expect(await page.evaluate(faint), name).toEqual([]);
    await expect(items(page).first()).toBeVisible();
    await clear('images');
    await page.click('.catalog .side button:has-text("Folders")');
    await expect(folders(page).first()).toBeVisible();
    await clear('folders');
  });
}

test('the first folder is where imports are saved', async ({ page }) => {
  await open(page, (data) => { data.folders = []; data.chosen = ['D:\\Images']; });
  await page.click('button:has-text("Choose the catalog folder")');
  await expect(page.locator('.catalog .side')).toBeVisible();
  expect(JSON.parse(asked.find((one) => one.call === 'POST /api/catalog/folders').body)).toMatchObject({ home: true });
});

test('images are found, ticked and added to the library', async ({ page }) => {
  test.slow(); // two maps, drawn without a graphics card
  await open(page);
  await expect(items(page).first()).toBeVisible();
  await expect(items(page).nth(1).locator('input')).toBeDisabled(); // in the library already
  await page.getByLabel('Satellite', { exact: true }).selectOption('S2');
  await page.getByLabel('First date').fill('2026-12-01');
  await page.getByLabel('Most cloud').fill('40');
  await page.getByLabel('Search by name or folder').fill('S2');
  await expect.poll(searched).toMatchObject({ show: 'images', satellites: ['S2'], start: '2026-12-01', most_cloud: 40, words: 'S2' });
  await page.click('.catalog button:text-is("Show all")');
  await expect.poll(searched).toMatchObject({ satellites: [], start: null, most_cloud: 100, words: '' });
  await expect(page.locator('.catalog .side .main')).toBeDisabled();
  await items(page).nth(0).locator('input').check();
  await items(page).nth(2).locator('input').check();
  await page.click('.catalog .side .main:has-text("Add 2 images to the library")');
  await expect.poll(() => asked.find((one) => one.call === 'POST /api/catalog/import')?.body).toBe(JSON.stringify({ ids: ['c0', 'c2'] }));
  await expect(page.locator('.catalog')).toHaveCount(0); // the map shows the new image
});

test('the map shows all outlines, or only the chosen image', async ({ page }) => {
  await open(page);
  await expect(items(page).first()).toBeVisible();
  const all = page.getByRole('button', { name: 'All footprints' });
  await expect(all).toHaveAttribute('aria-pressed', 'true');
  const box = await page.locator('.catalog canvas').boundingBox();
  await items(page).first().locator('.name').click();
  await page.waitForTimeout(700); // the map has moved to the images
  const picture = () => page.screenshot({ clip: box });
  const before = await picture();
  await all.click();
  await expect(all).toHaveAttribute('aria-pressed', 'false');
  await expect.poll(async () => (await picture()).equals(before)).toBe(false);
  await page.reload(); // the choice stays
  await page.click('nav button:has-text("Catalog")');
  await expect(all).toHaveAttribute('aria-pressed', 'false');
});

test('a connection that fails once leaves no list empty', async ({ page }) => {
  const left = new Set(['/api/workflows', '/api/catalog/folders', '/api/catalog/search']);
  await page.route('**/api/**', (route) => (left.delete(new URL(route.request().url()).pathname) ? route.abort('connectionfailed') : route.fallback()));
  await open(page);
  await expect(items(page).first()).toBeVisible();
  await expect(page.locator('.catalog .side h2 ~ button .wrong')).toBeVisible(); // a folder has a problem
  expect(left.size).toBe(0);
  await page.click('nav button:has-text("Map")');
  await expect(page.locator('.item').first()).toBeVisible();
});

test('a tick goes when its image leaves the list', async ({ page }) => {
  await open(page);
  await items(page).first().locator('input').check();
  service.data.entries.shift();
  service.data.folders[0].images -= 1;
  service.change();
  await expect(page.locator('.catalog .side .main')).toBeDisabled();
});

test('folders are checked, marked and taken out', async ({ page }) => {
  await open(page);
  await page.click('.catalog .side button:has-text("Folders")');
  await folders(page).nth(0).locator('button:has-text("Check now")').click();
  await folders(page).nth(1).locator('input').click();
  await expect(folders(page).nth(1).locator('input')).toBeChecked();
  await folders(page).nth(1).locator('.plain').click();
  await folders(page).nth(1).locator('button:text-is("Cancel")').click();
  expect(calls()).not.toContain('DELETE /api/catalog/folders/c1');
  await folders(page).nth(1).locator('.plain').click();
  await folders(page).nth(1).locator('button:text-is("Take it out")').click();
  await expect(folders(page)).toHaveCount(1);
  expect(calls()).toEqual(expect.arrayContaining(['POST /api/catalog/folders/c0/look', 'PUT /api/catalog/folders/c1/home', 'DELETE /api/catalog/folders/c1']));
});

test('the catalog has no English left in Hebrew', async ({ page }) => {
  await open(page, (data) => { data.language = 'he'; data.folders[1].problem = 'אי אפשר להגיע לתיקייה.'; });
  const english = () => page.evaluate(() => {
    const found = new Set();
    const look = (text) => { if (/[a-z]{3,}/.test((text ?? '').replace(/Sentinel|Landsat|S[12][ABC]_\S+|(D:|\\\\station)\\.*|\S+\.(mp4|tif)/g, ''))) found.add(text); };
    for (const one of document.querySelectorAll('main *, dialog *')) {
      for (const node of one.childNodes) if (node.nodeType === 3) look(node.data);
      for (const name of ['title', 'aria-label', 'placeholder']) look(one.getAttribute(name)?.replace(/[A-Z]\S*_\S+/g, ''));
    }
    return [...found];
  });
  await expect(items(page).first()).toBeVisible();
  expect(await english()).toEqual([]);
  await items(page).first().locator('input').check();
  expect(await english()).toEqual([]);
  await page.locator('.catalog .side h2 ~ button').click();
  await expect(folders(page).first()).toBeVisible();
  await folders(page).first().locator('.plain').click();
  expect(await english()).toEqual([]);
});
