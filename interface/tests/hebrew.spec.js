// The app in Hebrew: from right to left, with nothing left in English and nothing cut off (UI-10).
import { readdirSync, readFileSync } from 'node:fs';
import { expect, test } from '@playwright/test';
import ts from 'typescript';
import { HEBREW, NOUNS } from '../src/he';
import { faint } from './contrast.js';
import { misfits } from './misfits.js';
import { ALGORITHMS, grouped, records, REGISTERED, serve } from './service.js';

const SIZES = [[1024, 600], [1280, 720], [1366, 768], [1536, 864], [1920, 1080], [3840, 2160], [720, 900]];
const TOPICS = ['In short', 'Crowding', 'Lanes', 'Standing', 'Spacing', 'Days', 'Targets', 'Unusual', 'Accuracy', 'Checks'];
const he = (english) => { if (!HEBREW[english]) throw new Error(`no Hebrew for ${english}`); return HEBREW[english]; };
let service;
let errors;

test.beforeEach(async ({ page }) => {
  const data = records();
  data.language = 'he';
  // What the service writes itself, it writes in Hebrew.
  for (const job of data.jobs) Object.assign(job, { stage: 'מאתר מטרות', error: job.error && 'הערוץ VH פגום או לא שלם. העתיקו את המוצר שוב.', details: null });
  data.detectors[2].missing = 'נדרשות 100 מטרות שנבדקו ב-4 הדמאות או יותר. יש 12 ב-2.';
  data.algorithm = { ...data.algorithm, title: 'מכלים ומשאיות', classes: [{ name: 'tank', title: 'מכל' }, { name: 'truck', title: 'משאית' }] };
  service = await serve(data);
  errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
});
test.afterEach(async () => {
  await service.close();
  expect(errors).toEqual([]);
});

/** Turns the pages of the list until this shows. The list may turn by itself to what is open when its space changes. */
async function turnTo(page, row) {
  const turn = (name) => page.locator('.side').getByRole('button', { name: he(name) });
  while (!(await row.count()) && await turn('‹ Back').isEnabled()) await turn('‹ Back').click();
  while (!(await row.count())) await turn('Next ›').click();
}

/** The map is a view of Review. */
async function open(page, name) {
  await page.click(`nav button:has-text("${he(name === 'Map' ? 'Review' : name)}")`);
  if (name === 'Map' || name === 'Review') await page.click(`[aria-label="${he('View')}"] >> text="${he(name === 'Map' ? 'Map' : 'Gallery')}"`);
}

/** Texts and labels in English words. Names of files, satellites, formats and keys stay as they are. */
function english() {
  const names = /Navalytics Plus|https?:\S+|National orthophoto.*|Office map server|Map server of the harbour|Orthophoto 202\d|Coastline|Coast and harbours|D:\\\S+|DTM 10 m|copernicus-dem\S+|Copernicus heights, 90 m|maps\.example\.com|ArcGIS|ImageServer|\b(wms|wcs)\b|Sentinel|Landsat|Copernicus|USGS|WorldCover|Natural Earth|Satlas|Microsoft|OpenStreetMap|OpenSeaMap|Windows|Shapefile|GeoTIFF|MBTiles|GeoPackage|GeoJSON|English|Language|(Space|Enter|Ctrl|Esc|PgUp|PgDn)|(MMSI|Position time|Latitude|East)|S[12][ABC]_\S+|C:\\\S+( report 2026)?|Not using an NVIDIA.*|Harbour orthophoto.*|AIS of the Gulf.*|Python|Storage tank.*|Truck|Flooded.*|Ships|Cargo|Tug|The plug-in roofs.*|Level|\b(zip|tar)\b|EOX.*/g;
  const found = new Set();
  const look = (text) => { if (/[a-z]{3,}/.test((text ?? '').replace(names, ''))) found.add(text); };
  const texts = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (texts.nextNode()) if (texts.currentNode.parentElement.checkVisibility() && !texts.currentNode.parentElement.closest('script, style')) look(texts.currentNode.data);
  for (const one of document.querySelectorAll('[title], [aria-label], [placeholder]')) for (const name of ['title', 'aria-label', 'placeholder']) look(one.getAttribute(name));
  return [...found];
}

test('every text of the screens has its Hebrew', () => {
  const folder = new URL('../src/', import.meta.url);
  const missing = [];
  for (const name of readdirSync(folder).filter((name) => /\.tsx?$/.test(name) && !['he.ts', 'language.ts', 'schema.ts'].includes(name))) {
    const file = ts.createSourceFile(name, readFileSync(new URL(name, folder), 'utf8'), ts.ScriptTarget.Latest, true);
    (function look(node) {
      if (ts.isTaggedTemplateExpression(node) && node.tag.getText(file) === 't') {
        const text = node.template;
        const key = ts.isNoSubstitutionTemplateLiteral(text) ? text.text : text.head.text + text.templateSpans.map((span, i) => `{${i}}${span.literal.text}`).join('');
        if (/[a-z]/i.test(key.replace(/\{\d\}/g, '')) && !(key in HEBREW)) missing.push(`${name}: ${key}`);
      }
      if (ts.isCallExpression(node) && node.expression.getText(file) === 'many' && ts.isStringLiteral(node.arguments[1]) && !(node.arguments[1].text in NOUNS)) missing.push(`${name}: ${node.arguments[1].text}`);
      ts.forEachChild(node, look);
    })(file);
  }
  expect(missing).toEqual([]);
  // Each number and name of the English is in the Hebrew too.
  const holes = (text) => [...new Set(text.match(/\{\d\}/g) ?? [])].sort().join();
  expect(Object.entries(HEBREW).filter(([key, text]) => holes(key) !== holes(text))).toEqual([]);
});

for (const [width, height] of SIZES) {
  test(`every screen fits in Hebrew ${width} x ${height}`, async ({ page }) => {
    test.setTimeout(240_000); // the map is drawn without a graphics card here, up to 4K
    await page.setViewportSize({ width, height });
    await page.goto(service.address);
    await expect(page.locator('.item').first()).toBeVisible();
    const fits = async (name) => {
      await expect.poll(() => page.evaluate(misfits), { message: name, timeout: 15_000 }).toEqual([]);
      expect(await page.evaluate(english), name).toEqual([]);
    };
    const go = (name) => open(page, name);
    const next = page.locator(`.side button:text-is("${he('Next ›')}")`);

    await fits('home');
    await go('Map');
    await fits('map');
    for (const image of service.data.images.slice(3, 7)) {
      const row = page.locator(`.item button[title="${image.name}"]`);
      await turnTo(page, row);
      await row.click();
      await expect(page.locator('.card h3')).toBeVisible();
      await fits(`map with a ${image.state} image`);
      if (image.state === 'needs_review') {
        await page.click(`text="${he('Layers')}"`);
        await fits('layers');
        await page.click(`text="${he('Adjust')}"`);
        await expect(page.getByLabel(he('saturation'))).toBeVisible();
        await fits('adjust');
        await page.click(`text="${he('Adjust')}"`);
      }
      while (await page.locator(`.side button:text-is("${he('‹ Back')}"):enabled`).count()) await page.click(`.side button:text-is("${he('‹ Back')}")`);
    }
    service.data.online = true;
    service.change();
    await page.click(`text="${he('Search online')}"`);
    await fits('online search');
    await page.click(`text="${he('From a file')}"`);
    await page.click(`button:text-is("${he('Search')}")`);
    await page.locator('.search .item input').first().check();
    await fits('found images');
    await go('Review');
    await page.getByLabel(he('Show all images')).click();
    await page.selectOption(`[aria-label="${he('Show')}"]`, 'all');
    await fits('gallery');
    await page.locator('.crop > button').first().click();
    await expect(page.locator('.closer canvas')).toBeVisible();
    await fits('closer look');
    await page.keyboard.press('Escape');
    await go('Settings');
    await fits('settings');
    await page.locator(`.set:has-text("AIS") button:text-is("${he('Add')}")`).click();
    await expect(page.locator('dialog .columns')).toBeVisible();
    await fits('add AIS');
    await page.keyboard.press('Escape');
    await page.click(`button:text-is("${he('Choose')}")`);
    await expect(page.locator('dialog .item')).toHaveCount(3);
    await fits('algorithms');
    await page.keyboard.press('Escape');
    for (const detector of service.data.detectors) detector.versions = service.data.detectors[1].versions;
    service.data.training = { satellite: 'S1', stage: 'בודק את הגלאי המקורי', progress: 0.37 };
    service.change();
    await page.click(`button:text-is("${he('Training…')}")`);
    await expect(page.locator('dialog .versions')).toHaveCount(3);
    await fits('training');
    await page.keyboard.press('Escape');
    await go('Home');
    await page.locator('.cycle button').first().click();
    await fits('add');
  });

  test(`the insights fit in Hebrew ${width} x ${height}`, async ({ page }) => {
    test.setTimeout(240_000); // as above
    await page.setViewportSize({ width, height });
    await page.goto(service.address);
    const fits = async (name) => {
      await expect.poll(() => page.evaluate(misfits), { message: name, timeout: 15_000 }).toEqual([]);
      expect(await page.evaluate(english), name).toEqual([]);
    };
    await page.click(`nav button:has-text("${he('Insights')}")`);
    await expect(page.locator('.left-out')).toBeVisible();
    await fits('insights before the review');
    for (const topic of TOPICS) {
      await page.locator(`.topics >> text="${he(topic)}"`).click();
      await fits(`insights, ${topic}`);
    }
    service.data.says = () => ({
      text: 'יש 9 מטרות בתנועה.\nרובן בהדמאה הראשונה.', basis: 'data', lookups: [{ name: 'count_targets', choices: { motion: 'moving', group_by: 'image' }, found: 9 }],
      targets: service.data.targets.slice(0, 3).map((target) => ({ id: target.properties.id, image_id: target.properties.image })),
      tables: [{ title: 'מטרות בתנועה לפי הדמאה', columns: ['הדמאה', 'מטרות', 'אורך חציוני, מ׳'], rows: [['Sentinel-1', 3, 182], ['Sentinel-2', 6, null]], chart: [1], note: '' }],
    });
    await page.click('.ideas button');
    await expect(page.locator('.talk button')).toHaveCount(4, { timeout: 15_000 }); // the chart and three targets
    await fits('answer');
    await page.click(`text="${he('Back to the map')}"`);
    await page.click(`text="${he('Write the report')}"`);
    await expect(page.locator(`text="${he('Open the report')}"`)).toBeVisible();
    await fits('report');
  });
}

for (const theme of ['light', 'dark']) {
  test(`Hebrew words stand out in the ${theme} theme`, async ({ page }) => {
    await page.addInitScript((theme) => localStorage.setItem('theme', theme), theme);
    await page.goto(service.address);
    await expect(page.locator('.item').first()).toBeVisible();
    for (const name of ['Home', 'Map', 'Review', 'Insights', 'Settings']) {
      await open(page, name);
      expect(await page.evaluate(faint), name).toEqual([]);
    }
  });
}

test('geo-registration has no English left in Hebrew, and fits', async ({ page }) => {
  service.data.images[5].registration = { ...REGISTERED, reference: 'Office map server' };
  for (const one of service.data.sources) one.problem = null; // the service writes these in Hebrew
  const good = async (name) => {
    await expect.poll(() => page.evaluate(misfits), { message: name, timeout: 15_000 }).toEqual([]);
    expect(await page.evaluate(english), name).toEqual([]);
  };
  await page.goto(service.address);
  await page.click(`nav button:has-text("${he('Settings')}")`);
  await page.locator('.set', { hasText: 'DTM' }).locator('button').click();
  await good('maps');
  await page.locator('dialog .tabs button').nth(1).click();
  await good('heights');
  await page.locator('dialog button.main').click();
  await page.locator('dialog input').nth(0).fill('http://10.20.0.16:8080');
  await page.locator('dialog input').nth(1).fill('123');
  await page.locator('dialog button.main').click();
  await page.locator('dialog [role=status]').waitFor();
  await good('a service');
  await page.locator('dialog form > .row:last-child button').last().click();
  await page.locator('dialog .row.wrap button').last().click();
  await open(page, 'Map');
  const row = page.locator(`.item button[title="${service.data.images[5].name}"]`);
  await turnTo(page, row);
  await row.click();
  await good('the card');
  await page.locator('.position button').click();
  await good('the result');
});

test('the word of the algorithm is in every text', async ({ page }) => {
  service.data.algorithm = { ...ALGORITHMS.ships, title: 'ספינות', classes: [{ name: 'cargo', title: 'משא' }] };
  await page.goto(service.address);
  await expect(page.locator('body')).toContainText('ספינות');
  await open(page, 'Map');
  await expect(page.locator('button:text-is("הוספת ספינה")')).toBeVisible();
  expect(await page.evaluate(() => document.body.innerText.match(/מטר(ה|ות|ת)/))).toBe(null);
});

test('the language is chosen in the settings, and the windows turn around', async ({ page }) => {
  service.data.language = 'en';
  await page.goto(service.address);
  const side = async () => (await page.locator('nav').first().boundingBox()).x;
  expect(await side()).toBe(0);
  await page.click('nav button:has-text("Settings")');
  await page.selectOption('[aria-label=Language]', 'he');
  await expect(page.locator(`nav button:has-text("${he('Settings')}")`)).toBeVisible();
  expect(service.asked).toContain('PUT language {"language":"he"}');
  await expect(page.locator('html')).toHaveAttribute('dir', 'rtl');
  expect(await side()).toBeGreaterThan(1000);
  await page.click(`nav button:has-text("${he('Settings')}")`);
  await page.selectOption('[aria-label=Language]', 'en');
  await expect(page.locator('nav button:has-text("Settings")')).toBeVisible();
  expect(await side()).toBe(0);
});

test('in Hebrew the left arrow goes on to the next target', async ({ page }) => {
  await page.goto(service.address);
  await page.click(`nav button:has-text("${he('Review')}")`);
  const first = page.locator('.crop').nth(0);
  const second = page.locator('.crop').nth(1);
  await expect(second).toBeVisible();
  expect((await second.boundingBox()).x).toBeLessThan((await first.boundingBox()).x);
  const now = () => page.locator('.crop').evaluateAll((all) => all.findIndex((one) => one.ariaSelected === 'true'));
  const start = await now();
  await page.keyboard.press('ArrowLeft');
  await expect.poll(now).toBe(start + 1);
});

for (const [width, height] of [[1024, 600], [1920, 1080], [720, 900]]) {
  test(`the jobs fit in Hebrew ${width} x ${height}`, async ({ page }) => {
    test.setTimeout(240_000); // as above
    grouped(service.data);
    service.data.groups = [{ id: 'g1', name: 'המעגן של פוג׳יירה והנתיבים אל מצר הורמוז' }, { id: 'g2', name: 'שבוע 51' }];
    await page.setViewportSize({ width, height });
    await page.goto(service.address);
    const fits = async (name) => {
      await expect.poll(() => page.evaluate(misfits), { message: name, timeout: 15_000 }).toEqual([]);
      expect(await page.evaluate(english), name).toEqual([]);
    };
    await expect(page.locator('.item.group').first()).toBeVisible();
    await fits('home');
    await open(page, 'Map');
    await fits('the list of jobs');
    await page.locator('.side .item input:enabled').first().check();
    await page.selectOption(`[aria-label="${he('Job for the ticked images')}"]`, 'new');
    await fits('a new job for ticked images');
    const job = page.locator('.side .item .name[title="שבוע 51"]');
    await turnTo(page, job);
    await job.click();
    await fits('the images of a job');
    await page.locator('.side .item .name').nth(1).click();
    await expect(page.locator('.card h3')).toBeVisible();
    await fits('an image in a job');
    await page.locator('.side .icon.bad').click();
    await fits('deleting a job');
    await page.keyboard.press('Escape');
    await page.click(`nav button:has-text("${he('Insights')}")`);
    await expect(page.getByLabel(he('Area'), { exact: true })).toBeVisible();
    await fits('insights of a job');
  });
}
