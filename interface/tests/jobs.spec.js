// Jobs that work by themselves: every screen at every size in both languages, and what the operator does there.
import { expect, test } from '@playwright/test';
import { HEBREW } from '../src/he';
import { faint } from './contrast.js';
import { misfits } from './misfits.js';
import { ALGORITHMS, catalogued, working, records, serve } from './service.js';

const SIZES = [[1024, 600], [1280, 720], [1366, 768], [1536, 864], [1920, 1080], [3840, 2160], [720, 900]];
let service;
let errors;
let asked;

/** The page with made-up jobs. `change` prepares them. */
async function open(page, change = () => undefined) {
  const data = working(records());
  data.algorithm = ALGORITHMS.ships;
  data.online = true;
  change(data);
  service = await serve(data);
  await page.goto(service.address);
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

const next = (page) => page.locator('.editor > .row').last().locator('button.main').click();
const step = (page, n) => page.locator('.steps button').nth(n).click();
const sent = (call) => asked.find((one) => one.call === call)?.body;
/** A rectangle on the map of the workflow. */
async function draw(page) {
  const box = await page.locator('.picking .stage').boundingBox();
  await page.mouse.move(box.x + box.width * 0.3, box.y + box.height * 0.45);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width * 0.6, box.y + box.height * 0.7, { steps: 4 });
  await page.mouse.up();
}

for (const lang of ['en', 'he']) {
  for (const [width, height] of SIZES) {
    test(`the workflows fit ${width} x ${height} in ${lang}`, async ({ page }) => {
      test.setTimeout(180_000); // the map is drawn without a graphics card here, up to 4K
      await page.setViewportSize({ width, height });
      await open(page, (data) => { data.language = lang; });
      const fits = (name) => expect.poll(() => page.evaluate(misfits), { message: name, timeout: 15_000 }).toEqual([]);
      await expect(page.locator('.alert')).toBeVisible();
      await fits('alert');
      await page.click('.alert .main');
      await expect(page.locator('.results .item').first()).toBeVisible();
      await fits('results');
      await page.locator('.jobview .side .item .name').nth(1).click();
      await fits('a problem');
      await page.locator('.jobview .side .main').click();
      await fits('mode');
      await page.locator('.naming input').fill('Port');
      for (const mode of [0, 1, 2, 3]) {
        await step(page, 0);
        await page.locator('.modes button').nth(mode).click();
        await step(page, 1);
        await expect(page.locator('.picking canvas')).toBeVisible();
        await fits(`images of mode ${mode}`);
        await step(page, 3);
        await fits(`timing of mode ${mode}`);
      }
      await step(page, 1);
      await draw(page);
      await expect(page.locator('.fields input[type=range]')).toHaveCount(2);
      await fits('images with an area');
      await step(page, 2);
      await page.locator('.switch').check();
      await fits('process');
      await step(page, 3);
      await page.locator('.timing select').last().selectOption('day');
      await fits('timing with an end');
    });
  }
}

test('the first job is introduced', async ({ page }) => {
  await open(page, (data) => { data.workflows = []; data.groups = []; data.images.forEach((image) => { image.group_id = null; }); });
  await page.click('nav button:has-text("Jobs")');
  await expect(page.locator('.results.start')).toContainText('Let a job work by itself');
  expect(await page.evaluate(misfits)).toEqual([]);
  await page.locator('.results.start .main').click();
  await expect(page.locator('.editor')).toBeVisible();
});

for (const theme of ['light', 'dark']) {
  test(`words of the jobs stand out in the ${theme} theme`, async ({ page }) => {
    await page.addInitScript((value) => localStorage.setItem('theme', value), theme);
    await open(page);
    const clear = async (name) => expect(await page.evaluate(faint), name).toEqual([]);
    await expect(page.locator('.alert')).toBeVisible();
    await clear('alert');
    await page.click('.alert .main');
    await expect(page.locator('.results .item').first()).toBeVisible();
    await clear('results');
    await page.locator('.jobview .side .main').click();
    for (const n of [0, 1, 2, 3]) {
      await step(page, n);
      await clear(`step ${n}`);
    }
  });
}

test('a hybrid job is made with all its choices', async ({ page }) => {
  await open(page);
  await page.click('nav button:has-text("Jobs")');
  await page.locator('.jobview .side .main').click();
  await expect(page.locator('.editor button.main')).toBeDisabled();
  await page.locator('.naming input').fill('Haifa');
  await page.click('.modes button:has-text("Past and future")');
  await next(page);
  await expect(page.locator('.editor button.main')).toBeDisabled(); // no area yet
  await draw(page);
  await page.getByLabel('From, UTC').fill('2026-11-01T00:00');
  await page.getByLabel('Radar (SAR)').uncheck();
  await page.getByLabel('Most cloud').fill('20');
  await page.getByLabel('Least share of the area').fill('75');
  await page.click('text=Count the images');
  await expect(page.locator('.fields [role=status]')).toHaveText('46 images fit now');
  await next(page);
  await page.locator('.switch').check();
  await next(page);
  await page.getByLabel('Time between two looks').fill('2');
  await page.getByLabel('Unit of time').selectOption('1440');
  await page.click('.modes button:has-text("Open the results")');
  await page.click('text=Start the job');
  await expect(page.locator('.results h2')).toHaveText('Haifa');
  const { group, plan } = JSON.parse(sent('POST /api/workflows'));
  expect(group).toEqual({ name: 'Haifa' });
  expect(plan).toMatchObject({
    mode: 'hybrid', source: 'online', start: '2026-11-01T00:00:00Z', until: null, radar: false, optical: true, most_cloud: 20,
    least_cover: 75, minutes: 2880, georegister: true, notify: 'screen',
  });
  expect(plan.area.coordinates[0]).toHaveLength(5);
});

test('a job searches the past of the catalog, with no area and no dates', async ({ page }) => {
  await open(page, (data) => { data.online = false; catalogued(data); });
  await page.click('nav button:has-text("Jobs")');
  await page.locator('.jobview .side .main').click();
  await page.locator('.naming input').fill('Own images');
  await page.click('.modes button:has-text("Search the past")');
  await next(page);
  await page.getByLabel('Source').selectOption('catalog');
  await expect(page.locator('.flow')).toContainText('Your catalog');
  await expect(page.locator('.fields button:has-text("Choose a folder")')).toHaveCount(0);
  await page.click('text=Count the images');
  await expect(page.locator('.fields [role=status]')).toHaveText('46 images fit now');
  await page.getByLabel('From, UTC').fill('');
  await next(page);
  await expect(page.locator('.process')).not.toContainText('Copy the images');
  await next(page);
  await page.click('text=Start the job');
  await expect(page.locator('.results h2')).toHaveText('Own images');
  await expect(page.locator('.results .flow')).toContainText('Your catalog');
  expect(JSON.parse(sent('POST /api/workflows')).plan).toMatchObject({ mode: 'history', source: 'catalog', area: null, start: null });
});

test('a folder is watched, and geo-registration can say why it is not there', async ({ page }) => {
  await open(page, (data) => { data.georegistration = 'Geo-registration is not in this version yet.'; });
  await page.click('nav button:has-text("Jobs")');
  await page.locator('.jobview .side .main').click();
  await page.locator('.naming input').fill('Station');
  await page.click('.modes button:has-text("Watch a folder")');
  await next(page);
  await expect(page.locator('.editor button.main')).toBeDisabled();
  await page.click('.fields button:has-text("Choose a folder")');
  await next(page);
  await expect(page.locator('.switch')).toBeDisabled();
  await expect(page.locator('.process')).toContainText('not in this version yet');
  await next(page);
  await page.click('text=Start the job');
  await expect(page.locator('.results h2')).toHaveText('Station');
  const { plan } = JSON.parse(sent('POST /api/workflows'));
  expect(plan).toMatchObject({ mode: 'folder', source: 'folder', minutes: 5, georegister: false });
  expect(plan.folder).toBeTruthy();
});

test('a workflow registers its images with the chosen map and heights', async ({ page }) => {
  await open(page, () => undefined);
  await page.click('nav button:has-text("Jobs")');
  await page.locator('.jobview .side .main').click();
  await page.locator('.naming input').fill('Station');
  await page.click('.modes button:has-text("Watch a folder")');
  await next(page);
  await page.click('.fields button:has-text("Choose a folder")');
  await next(page);
  await page.locator('.switch').check();
  await page.getByLabel('Compare with').selectOption({ label: 'Office map server' });
  await page.getByLabel('Heights (DTM)').selectOption({ label: 'DTM 10 m' });
  await next(page);
  await page.click('text=Start the job');
  await expect(page.locator('.results h2')).toHaveText('Station');
  const { plan } = JSON.parse(sent('POST /api/workflows'));
  expect(plan).toMatchObject({ georegister: true, georegister_options: { reference: 'm2', heights: 'h1', target_m: 30 } });
});

test('a workflow is changed, paused, resumed, checked and deleted', async ({ page }) => {
  await open(page);
  await page.click('nav button:has-text("Jobs")');
  const button = (name) => page.locator(`.results button:text-is("${name}")`).first();
  await button('Pause').click();
  await expect(button('Check now')).toBeDisabled();
  await button('Resume').click();
  await button('Check now').click();
  await button('Edit').click();
  await step(page, 3);
  await page.getByLabel('Time between two looks').fill('12');
  await page.click('button:text-is("Save")');
  await expect(page.locator('.results')).toContainText('every 12 hours');
  await button('Delete the workflow').click();
  await page.click('dialog button:text-is("Delete")');
  await expect(page.locator('.jobview .side .item')).toHaveCount(3); // the job stays
  await expect(button('Add a workflow')).toBeVisible();
  for (const call of ['POST /api/workflows/m0/pause', 'POST /api/workflows/m0/resume', 'POST /api/workflows/m0/check', 'DELETE /api/workflows/m0']) {
    expect(asked.map((one) => one.call)).toContain(call);
  }
});

test('a job without a workflow gets one, and shows its images', async ({ page }) => {
  await open(page, (data) => { data.workflows.shift(); });
  await page.click('nav button:has-text("Jobs")');
  await expect(page.locator('.results.by-hand .item')).toHaveCount(2);
  expect(await page.evaluate(misfits)).toEqual([]);
  expect(await page.evaluate(faint)).toEqual([]);
  await page.click('.results button:text-is("Rename")');
  await expect(page.locator('dialog h2')).toHaveText('Rename the job');
  await page.keyboard.press('Escape');
  await page.click('text=Add a workflow');
  await expect(page.locator('.naming select')).toHaveValue('m0');
  await page.click('.modes button:has-text("Watch a folder")');
  await next(page);
  await page.click('.fields button:has-text("Choose a folder")');
  await next(page);
  await next(page);
  await page.click('text=Start the job');
  await expect(page.locator('.results .flow')).toBeVisible();
  expect(JSON.parse(sent('POST /api/workflows')).group).toEqual({ id: 'm0' });
});

test('an alert waits after Later, comes back with more, and ends when the results were seen', async ({ page }) => {
  await open(page);
  await expect(page.locator('.alert')).toContainText('2 new results');
  await page.click('.alert button:text-is("Later")');
  await expect(page.locator('.alert')).toHaveCount(0);
  await expect(page.locator('nav .new')).toHaveText('2');
  service.data.workflows[0].counts.unseen = 3;
  service.change();
  await expect(page.locator('.alert')).toContainText('3 new results');
  await page.click('.alert .main');
  await expect(page.locator('.results h2')).toHaveText('Fujairah anchorage, daily');
  await expect(page.locator('nav .new')).toHaveCount(0);
});

test('after the results were seen, fewer new ones alert again', async ({ page }) => {
  await open(page);
  await page.click('.alert button:text-is("Later")');
  await page.click('nav button:has-text("Jobs")');
  await expect(page.locator('nav .new')).toHaveCount(0);
  await page.click('nav button:has-text("Settings")');
  service.data.workflows[0].counts.unseen = 1;
  service.change();
  await expect(page.locator('.alert')).toContainText('1 new result');
});

test('a page that nobody sees leaves the results new, and tells it outside of the page', async ({ page }) => {
  await page.addInitScript(() => {
    window.told = [];
    window.Notification = class { static permission = 'granted'; constructor(title) { window.told.push(title); } };
    let hidden = false;
    Object.defineProperty(document, 'visibilityState', { get: () => (hidden ? 'hidden' : 'visible') });
    window.hide = (on) => { hidden = on; document.dispatchEvent(new Event('visibilitychange')); };
  });
  await open(page, (data) => { data.workflows[0].counts.unseen = 0; });
  await page.click('nav button:has-text("Jobs")');
  await page.evaluate(() => window.hide(true));
  service.data.workflows[0].counts.unseen = 2;
  service.change();
  await expect.poll(() => page.evaluate(() => window.told)).toEqual(['Fujairah anchorage, daily']);
  expect(sent('POST /api/workflows/m0/seen')).toBeUndefined();
  await page.evaluate(() => window.hide(false));
  await expect(page.locator('nav .new')).toHaveCount(0);
});

test('the results open by themselves, but not over a question', async ({ page }) => {
  await open(page, (data) => { data.workflows[0].counts.unseen = 0; });
  await page.click('nav button:has-text("Settings")');
  service.data.workflows[2].counts.unseen = 1;
  service.change();
  await expect(page.locator('.results h2')).toHaveText('Strait of Hormuz, December');
  await page.click('nav button:has-text("Home")');
  await page.locator('.cycle button').first().click();
  await expect(page.locator('dialog')).toBeVisible();
  service.data.workflows[2].counts.unseen = 2;
  service.change();
  await page.waitForTimeout(500);
  await expect(page.locator('dialog')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.locator('.results h2')).toHaveText('Strait of Hormuz, December');
});

test('the Jobs screen has no English left in Hebrew', async ({ page }) => {
  await open(page, (data) => {
    data.language = 'he';
    data.groups.forEach((group, i) => { group.name = `נמל ${i}`; });
    data.workflows.forEach((one, i) => { one.name = `נמל ${i}`; one.problem = null; });
    for (const item of data.items) item.note &&= 'הערה';
    data.algorithm = { ...data.algorithm, title: 'אניות' };
  });
  const english = () => page.evaluate(() => {
    const found = new Set();
    const look = (text) => { if (/[a-z]{3,}/.test((text ?? '').replace(/Navalytics Plus|Sentinel|Landsat|Windows|Shapefile|S[12][ABC]_\S+|\S*[\\/]\S*/g, ''))) found.add(text); };
    for (const one of document.querySelectorAll('main *, .alert *')) {
      for (const node of one.childNodes) if (node.nodeType === 3) look(node.data);
      for (const name of ['title', 'aria-label', 'placeholder']) look(one.getAttribute(name));
    }
    return [...found];
  });
  await expect(page.locator('.alert')).toBeVisible();
  expect(await english()).toEqual([]);
  await page.click('.alert .main');
  await expect(page.locator('.results .item').first()).toBeVisible();
  expect(await english()).toEqual([]);
  await page.locator('.jobview .side .main').click();
  await page.click(`.modes button:has-text("${HEBREW['Past and future']}")`);
  for (const n of [0, 1, 2, 3]) {
    await step(page, n);
    expect(await english(), `step ${n}`).toEqual([]);
  }
});
