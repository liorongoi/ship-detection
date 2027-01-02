import { expect, test } from '@playwright/test';
import { faint } from './contrast.js';
import { misfits } from './misfits.js';
import { ALGORITHMS, grouped, records, REGISTERED, serve } from './service.js';

const SIZES = [[1024, 600], [1280, 720], [1366, 768], [1536, 864], [1920, 1080], [3840, 2160], [720, 900]];
const TOPICS = ['In short', 'Crowding', 'Lanes', 'Standing', 'Spacing', 'Days', 'Targets', 'Unusual', 'Accuracy', 'Checks'];
let service;
let errors;

test.beforeEach(async ({ page }) => {
  service = await serve();
  errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  page.on('request', (request) => { if (!/^(http:\/\/127\.0\.0\.1|data:|blob:)/.test(request.url())) errors.push(`left the computer: ${request.url()}`); });
});
test.afterEach(async () => {
  await service.close();
  expect(errors).toEqual([]);
});

/** The map is a view of Review. */
const go = async (page, name) => {
  await page.click(`nav button:has-text("${name === 'Map' ? 'Review' : name}")`);
  if (name === 'Map' || name === 'Review') await page.click(`[aria-label=View] >> text="${name === 'Map' ? 'Map' : 'Gallery'}"`);
};

/** Turns the pages of the list until this shows. The list may turn by itself to what is open when its space changes. */
const turnTo = async (page, row) => {
  const turn = (name) => page.locator('.side').getByRole('button', { name });
  while (!(await row.count()) && await turn('‹ Back').isEnabled()) await turn('‹ Back').click();
  while (!(await row.count())) await turn('Next ›').click();
};

for (const [width, height] of SIZES) {
  test(`every screen fits ${width} x ${height}`, async ({ page }) => {
    test.setTimeout(240_000); // the map is drawn without a graphics card here, up to 4K
    await page.setViewportSize({ width, height });
    await page.goto(service.address);
    await expect(page.locator('.item').first()).toBeVisible();
    // Lists count their rows again a moment after the space changed. One 4K drawing can keep the page busy for seconds.
    const fits = (name) => expect.poll(() => page.evaluate(misfits), { message: name, timeout: 15_000 }).toEqual([]);

    await fits('home');
    await go(page, 'Map');
    await fits('map');
    for (const image of service.data.images.slice(0, 8)) {
      const row = page.locator(`.item button[title="${image.name}"]`);
      await turnTo(page, row);
      await row.click();
      await expect(page.locator('.card h3')).toBeVisible();
      await fits(`map with a ${image.state} image`);
      while (await page.locator('button:has-text("‹ Back"):enabled').count()) await page.click('text=‹ Back');
    }
    await page.click('text=Layers');
    await fits('layers');
    await page.click('text=Adjust');
    await fits('nothing to adjust');
    const seen = service.data.images[5];
    await turnTo(page, page.locator(`.item button[title="${seen.name}"]`));
    await page.click(`.item button[title="${seen.name}"]`);
    await expect(page.getByLabel('Saturation')).toBeVisible();
    await fits('adjust');
    await page.click('text=Adjust');
    while (await page.locator('button:has-text("‹ Back"):enabled').count()) await page.click('text=‹ Back');
    service.data.online = true;
    service.change();
    await page.click('text=Search online');
    await fits('online search');
    await page.click('text=From a file');
    await page.click('button:text-is("Search")');
    await page.locator('.search .item input').first().check();
    await fits('found images');
    await page.click('text=Download 1 image');
    await expect(page.locator('.search .bar')).toBeVisible();
    await fits('downloads');
    await go(page, 'Review');
    await page.selectOption('[aria-label=Show]', 'all');
    await fits('gallery');
    await page.locator('.crop > button').first().click();
    await expect(page.locator('.closer canvas')).toBeVisible();
    await fits('closer look');
    await page.click('.closer >> text=Close');
    await go(page, 'Insights');
    await fits('chat');
    await page.click('.ideas button');
    await expect(page.locator('.talk button')).toHaveCount(4); // the chart and three targets
    await fits('answer');
    await go(page, 'Settings');
    await fits('settings');
    await page.locator('.set:has-text("AIS") button:text-is("Add")').click();
    await expect(page.locator('dialog .columns')).toBeVisible();
    await fits('add AIS');
    await page.keyboard.press('Escape');
    await page.locator('.set:has-text("Algorithm") button:text-is("Choose")').click();
    await expect(page.locator('dialog .item')).toHaveCount(3);
    await fits('algorithms');
    await page.keyboard.press('Escape');
    // The fullest it can be: versions of every detector, during a training.
    for (const detector of service.data.detectors) detector.versions = service.data.detectors[1].versions;
    service.data.training = { satellite: 'S1', stage: 'Checking the published detector', progress: 0.37 };
    service.change();
    await page.click('.set:has-text("Training data") button:text-is("Training…")');
    await expect(page.locator('dialog .versions')).toHaveCount(3);
    await expect(page.locator('dialog >> text=Stop training')).toBeVisible();
    await fits('training');
    await page.keyboard.press('Escape');
    await go(page, 'Home');
    await page.click('.cycle button:has-text("Load")');
    await fits('add');
    await page.click('dialog button:text-is("Choose files")');
    await expect(page.locator('dialog h2')).toHaveText('1 image added');
    await fits('added');
    await page.keyboard.press('Escape');
    await page.locator('.item button:has-text("Delete"):enabled').first().click({ force: width < 820 }).catch(() => {});
    await fits('question');
  });
}

for (const [width, height] of SIZES) {
  test(`the insights fit ${width} x ${height}`, async ({ page }) => {
    test.slow(); // the map is drawn without a graphics card here
    await page.setViewportSize({ width, height });
    await page.goto(service.address);
    // As above: one 4K drawing can keep the page busy for seconds.
    const fits = (name) => expect.poll(() => page.evaluate(misfits), { message: name, timeout: 15_000 }).toEqual([]);
    await go(page, 'Insights');
    await expect(page.locator('.left-out')).toBeVisible();
    await fits('insights before the review');
    for (const topic of TOPICS) {
      await page.locator(`.topics >> text="${topic}"`).click();
      await fits(`insights, ${topic}`);
    }
    await page.click('text=/^Images: /');
    await fits('images of the insights');
    await page.click('button:text-is("Done")');
    await page.click('text=Write the report');
    await expect(page.locator('text=Open the report')).toBeVisible();
    await fits('report');
  });
}

test('the version is on Home and beside every screen', async ({ page }) => {
  await page.goto(service.address);
  await expect(page.locator('.brand')).toHaveText('Navalytics PlusVersion 0.1.0');
  for (const screen of ['Map', 'Review', 'Insights', 'Settings']) {
    await go(page, screen);
    await expect(page.locator('nav .version')).toHaveText('v0.1.0');
  }
});

for (const theme of ['light', 'dark']) {
  test(`words stand out in the ${theme} theme`, async ({ page }) => {
    await page.goto(service.address);
    await go(page, 'Settings');
    await page.selectOption('[aria-label=Colours]', theme);
    const clear = async (name) => expect(await page.evaluate(faint), name).toEqual([]);
    await clear('settings');
    await page.locator('.set:has-text("AIS") button:text-is("Add")').click();
    await expect(page.locator('dialog .columns')).toBeVisible();
    await clear('add AIS');
    await page.keyboard.press('Escape');
    await go(page, 'Home');
    await expect(page.locator('.item').first()).toBeVisible();
    await clear('home');
    await go(page, 'Map');
    await page.locator('.side .item .name').nth(5).click();
    await expect(page.locator('.card h3')).toBeVisible();
    await clear('image');
    await page.click('text=Layers');
    await clear('layers');
    await page.click('text=Adjust');
    await expect(page.getByLabel('Contrast')).toBeVisible();
    await clear('adjust');
    await go(page, 'Insights');
    await clear('chat');
    await page.click('.ideas button');
    await expect(page.locator('.talk button')).toHaveCount(4); // the chart and three targets
    await clear('answer');
    await go(page, 'Review');
    await page.selectOption('[aria-label=Show]', 'all');
    await clear('gallery');
    await page.keyboard.press('Enter');
    await expect(page.locator('.closer canvas')).toBeVisible();
    await clear('closer look');
    await page.keyboard.press('Escape');
    await page.keyboard.press('m');
    await expect(page.locator('.card dl')).toBeVisible();
    await clear('target');
    await go(page, 'Insights');
    await clear('insights before the review');
    for (const topic of TOPICS) {
      await page.locator(`.topics >> text="${topic}"`).click();
      await clear(`insights, ${topic}`);
    }
  });
}

test('Insights wait for the review, draw the area and write the report', async ({ page }) => {
  await page.goto(service.address);
  await go(page, 'Insights');
  await expect(page.locator('.left-out')).toContainText('9 targets in 3 images still wait for your decision');
  await expect(page.locator('.finding').first()).toContainText('targets are visible at once');
  // All images go along. The service leaves out those that wait, and the report says so.
  expect(JSON.parse(service.asked.find((a) => a.startsWith('POST insights')).slice(14)).image_ids).toHaveLength(6);
  await expect(page.locator('.key')).toContainText('targets on 1,000 km²');
  await page.click('.topics >> text="Lanes"');
  await expect(page.locator('.rose path')).not.toHaveCount(0);
  await expect(page.getByLabel('Colours show')).toHaveValue('moving');
  await page.click('.topics >> text="Unusual"');
  await page.click('.odd >> text=Show >> nth=0');
  await expect(page.locator('.card dl')).toBeVisible();
  await go(page, 'Insights');
  await expect(page.locator('.odd').first()).toBeVisible();
  await page.click('text=Write the report');
  await page.click('text=Open the report');
  await expect.poll(() => service.asked).toContain('POST insights/report/Area report 2026-12-25 120000');
  await page.click('text=Save as PDF');
  await expect(page.locator('text=Saved as C:\\images\\good.zip')).toBeVisible();
  expect(service.asked).toContain('POST insights/report/Area report 2026-12-25 120000/pdf {"path":"C:\\\\images\\\\good.zip"}');
});

test('Auto follows the map until it is switched off, and the sliders reset', async ({ page }) => {
  const [levels, tiles] = [[], []];
  page.on('request', (request) => { const url = request.url(); if (url.includes('/levels/')) levels.push(url); else if (/images.*tiles/.test(url)) tiles.push(url); });
  await page.goto(service.address);
  await go(page, 'Map');
  await page.locator('.side .item .name').nth(5).click();
  const auto = page.locator('.tools button:text-is("Auto")');
  await expect.poll(() => tiles.length).toBeGreaterThan(0);
  expect(levels).toEqual([]);
  expect(tiles.some((url) => url.includes('stretch'))).toBe(false);
  await auto.click();
  await expect(auto).toHaveAttribute('aria-pressed', 'true');
  await expect.poll(() => tiles.filter((url) => url.endsWith('&stretch=10-90,20-95,30-99@80')).length).toBeGreaterThan(0);
  const before = levels.length;
  await page.locator('canvas').hover();
  await page.mouse.wheel(0, -400);
  await expect.poll(() => levels.length).toBeGreaterThan(before);
  expect(levels.at(-1)).not.toBe(levels[0]);
  await auto.click();
  await page.waitForTimeout(500);
  const [asked, drawn] = [levels.length, tiles.length];
  await page.locator('canvas').hover();
  await page.mouse.wheel(0, 400);
  await expect.poll(() => tiles.length).toBeGreaterThan(drawn);
  expect(levels.length).toBe(asked);
  expect(tiles.slice(drawn).some((url) => url.includes('stretch'))).toBe(false);

  await page.click('text=Adjust');
  const reset = page.locator('button:text-is("Reset")');
  await expect(reset).toBeDisabled();
  await page.getByLabel('Brightness').fill('60');
  await reset.click();
  await expect(page.getByLabel('Brightness')).toHaveValue('0');
});

test('ticked images start together, inside the drawn area', async ({ page }) => {
  await page.goto(service.address);
  await go(page, 'Map');
  await page.waitForSelector('canvas');
  await page.click('text=Draw area');
  const box = await page.locator('canvas').boundingBox();
  await page.waitForTimeout(500);
  await page.mouse.move(box.x + 300, box.y + 200);
  await page.mouse.down();
  await page.mouse.move(box.x + 420, box.y + 330, { steps: 4 });
  await page.mouse.up();
  await expect(page.locator('text=Only inside the drawn area')).toBeVisible();
  await page.locator('.item input:enabled').first().check();
  await page.click('text=Find targets in 1 image');
  await expect.poll(() => service.asked.length).toBe(1);
  const asked = JSON.parse(service.asked[0].replace('POST jobs ', ''));
  expect(asked.image_ids).toEqual(['image3']); // running, queued and paused ones cannot be ticked
  expect(asked.area.coordinates[0]).toHaveLength(5);
});

test('an area is drawn corner by corner, and a corner is moved', async ({ page }) => {
  await page.goto(service.address);
  await go(page, 'Map');
  const box = await page.locator('canvas').boundingBox();
  await page.click('text=Draw area');
  await page.waitForTimeout(500);
  const at = (x, y) => page.mouse.click(box.x + x, box.y + y, { delay: 30 });
  await at(300, 200); await at(420, 210); await at(400, 330);
  await page.mouse.dblclick(box.x + 310, box.y + 320);
  await expect(page.locator('text=Only inside the drawn area')).toBeVisible();
  const asked = async () => {
    const count = service.asked.length;
    await page.locator('.item input:enabled').first().check();
    await page.click('text=Find targets in 1 image');
    await expect.poll(() => service.asked.length).toBe(count + 1);
    return JSON.parse(service.asked.at(-1).replace('POST jobs ', '')).area.coordinates[0];
  };
  const first = await asked();
  expect(first).toHaveLength(5);
  await page.click('text=Draw area');
  await page.mouse.move(box.x + 420, box.y + 210);
  await page.mouse.down();
  await page.mouse.move(box.x + 460, box.y + 180, { steps: 3 });
  await page.mouse.up();
  await expect(page.locator('button:text-is("Move")')).toHaveAttribute('aria-pressed', 'true');
  const second = await asked();
  expect(second).toHaveLength(5);
  expect(Math.max(...second.map((p) => p[0]))).toBeGreaterThan(Math.max(...first.map((p) => p[0])));
});

test('job buttons ask for the right step, and only when they apply', async ({ page }) => {
  await page.goto(service.address);
  const row = (state) => page.locator('.item').nth({ running: 0, queued: 3 }[state]);
  await expect(row('running').locator('button:text-is("Start")')).toBeDisabled();
  await row('running').locator('button:text-is("Pause")').click();
  await expect.poll(() => service.asked).toEqual(['POST jobs/job-image16/pause']);
  await row('running').locator('button:text-is("Delete")').click();
  await expect(page.locator('dialog')).toContainText('The image itself stays');
  await page.click('dialog >> text=Cancel');
  expect(service.asked).toHaveLength(1);
  await row('running').locator('button:text-is("Delete")').click();
  await page.click('dialog button:text-is("Delete")');
  await expect.poll(() => service.asked.at(-1)).toBe('DELETE jobs/job-image16');
});

test('another earlier radar image is chosen for the next run', async ({ page }) => {
  await page.goto(service.address);
  await go(page, 'Map');
  const [image, older] = [service.data.images[12], service.data.images[4]];
  const row = page.locator(`.item button[title="${image.name}"]`);
  await turnTo(page, row);
  await row.click();
  await page.selectOption('[aria-label="Earlier image"]', older.id);
  await page.locator('.item[aria-selected=true] input').check();
  await page.click('text=Find targets in 1 image');
  await expect.poll(() => service.asked.at(-1)).toBe(`POST jobs {"image_ids":["${image.id}"],"area":null,"earlier_image_ids":{"${image.id}":"${older.id}"},"group":null}`);
});

test('a change in the service shows without a reload, and a lost service is said', async ({ page }) => {
  await page.goto(service.address);
  await expect(page.locator('.item').first()).toContainText('41%');
  service.data.jobs[0].progress = 0.77;
  for (const job of service.data.jobs) if (job.state === 'running') job.progress = 0.77;
  service.change();
  await expect(page.locator('.item').first()).toContainText('77%');
  await service.close();
  await expect(page.locator('#toast')).toContainText('does not answer');
});

test('a target is reviewed from the map', async ({ page }) => {
  await page.goto(service.address);
  await go(page, 'Map');
  await page.locator(`.item button[title="${service.data.images[5].name}"]`).click();
  const box = await page.locator('canvas').boundingBox();
  await expect(async () => { // the map needs a moment to draw them
    await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2); // the first target lies in the middle
    await expect(page.locator('.card')).toContainText('93%', { timeout: 500 });
  }).toPass();
  await expect(page.locator('.card')).toContainText('no earlier image');
  await page.click('.card >> text=Accept');
  await expect.poll(() => service.asked).toEqual(['PATCH targets {"ids":["image5-0"],"review":"accepted"}']);
  await expect(page.locator('.card')).toContainText('accepted');
  await page.click('.card button:text-is("Fixed object")');
  await expect.poll(() => service.asked.at(-1)).toBe('POST targets/image5-0/fixed {"fixed":true}');
  await page.click('.card >> text=No fixed object here');
  await expect(page.locator('.card button:text-is("Fixed object")')).toBeVisible();
  await page.fill('.card [aria-label=Note]', 'barge');
  await page.keyboard.press('Enter');
  await expect.poll(() => service.asked.at(-1)).toBe('PATCH targets/image5-0 {"note":"barge"}');
  expect(await page.evaluate(misfits)).toEqual([]);
});

test('a missed target is drawn, and the lowest score is changed', async ({ page }) => {
  await page.goto(service.address);
  await go(page, 'Map');
  await page.locator(`.item button[title="${service.data.images[5].name}"]`).click();
  await page.locator('[aria-label="Lowest score"]').press('ArrowLeft');
  await expect.poll(() => service.asked.at(-1)).toBe('PUT images/image5/cutoff {"cutoff":0.65}');
  await page.waitForTimeout(700);
  await page.click('text=Add target');
  const box = await page.locator('canvas').boundingBox();
  await page.mouse.move(box.x + box.width / 2, box.y + 200);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width / 2, box.y + 170, { steps: 3 });
  await page.mouse.up();
  await expect.poll(() => service.asked.at(-1)).toMatch(/^POST targets \{"image_id":"image5","line":\{"start":\[/);
  await page.keyboard.press('Escape'); // the slider was used before, and must not keep the key
  await expect(page.locator('button:text-is("Move")')).toHaveAttribute('aria-pressed', 'true');
});

test('targets are added one after the other, without a question, until Esc', async ({ page }) => {
  const [chosen, other] = [service.data.images[5], service.data.images[13]];
  other.footprint = chosen.footprint; // two images of the same place
  await page.goto(service.address);
  await go(page, 'Map');
  await page.locator(`.item button[title="${chosen.name}"]`).click();
  await page.waitForTimeout(700);
  const add = page.locator('button:text-is("Add target")');
  const move = page.locator('button:text-is("Move")');
  const box = await page.locator('canvas').boundingBox();
  const drag = async (x, release = true) => {
    await page.mouse.move(box.x + box.width / 2 + x, box.y + 250);
    await page.mouse.down();
    await page.mouse.move(box.x + box.width / 2 + x, box.y + 210, { steps: 3 });
    if (release) await page.mouse.up();
  };
  const added = () => service.asked.filter((a) => a.startsWith('POST targets {"image_id":"image5"')).length;

  await add.click();
  for (const n of [1, 2, 3]) {
    await drag(n * 30 - 60);
    await expect.poll(added).toBe(n);
    await expect(add).toHaveAttribute('aria-pressed', 'true');
    await expect(page.locator('dialog')).toHaveCount(0);
  }
  await expect(page.locator('#toast')).toContainText('The target was added to the chosen one');
  expect(await page.evaluate(misfits)).toEqual([]);

  // One of them is drawn again, and then the next one is added.
  await page.click('.card >> text=Redraw');
  await drag(40);
  await expect.poll(() => service.asked.at(-1)).toMatch(/^PATCH targets\/image5-0 \{"line":/);
  await expect(add).toHaveAttribute('aria-pressed', 'true');
  await drag(60);
  await expect.poll(added).toBe(4);

  await drag(80, false);
  await page.keyboard.press('Escape'); // also in the middle of a target
  await expect(move).toHaveAttribute('aria-pressed', 'true');
  await page.mouse.up();
  await drag(20); // moves the map
  await page.waitForTimeout(300);
  expect(added()).toBe(4);

  await page.click('.card >> text=Redraw'); // from Move it is for this target only
  await drag(0);
  await expect(move).toHaveAttribute('aria-pressed', 'true');
});

test('a target is looked at closer, with its box from one press of Ctrl to the next', async ({ page }) => {
  await page.goto(service.address);
  await page.click('text=Review 9 targets');
  await page.keyboard.press('Control');
  await expect(page.locator('.crop .boxes').first()).toBeVisible();
  const [x, y] = (await page.locator('.crop .boxes polygon').first().getAttribute('points')).split(' ')[0].split(',').map(Number);
  // Heading 40 degrees, 183 m by 30 m and 10 m of room: the port end lies to the north-east.
  expect(x).toBeCloseTo(101.5 * Math.sin(0.698) - 25 * Math.cos(0.698), 0);
  expect(y).toBeCloseTo(-101.5 * Math.cos(0.698) - 25 * Math.sin(0.698), 0);
  const all = await page.locator('.crop').count();
  await expect(page.locator('.crop .boxes')).toHaveCount(all);
  await expect(page.locator('.crop .boxes polygon')).toHaveCount(2 * all); // its edge and its line: none for a neighbour
  await page.keyboard.press('Control+a'); // is another key
  await page.keyboard.press('Escape');
  await expect(page.locator('.crop .boxes')).toHaveCount(all);
  await go(page, 'Map');
  await go(page, 'Review');
  await expect(page.locator('.crop .boxes')).toHaveCount(all);
  await page.keyboard.press('Control');
  await expect(page.locator('.boxes')).toHaveCount(0);
  await page.keyboard.press(' ');

  await page.locator('.crop > button').nth(1).click();
  const look = page.locator('.closer');
  await expect(look.locator('canvas')).toBeVisible();
  const scale = await look.locator('.foot').textContent();
  await look.locator('canvas').hover();
  await page.mouse.wheel(0, 900);
  await expect(look.locator('.foot')).not.toHaveText(scale);
  const marks = look.locator('button:text-is("Marks")');
  await page.keyboard.press('h');
  await expect(marks).toHaveAttribute('aria-pressed', 'false');
  await page.keyboard.press('Control'); // shows the box, so it shows the marks too
  await expect(marks).toHaveAttribute('aria-pressed', 'true');
  await page.keyboard.press('d'); // for the target in sight, not for the ticked one
  await expect.poll(() => service.asked).toEqual(['PATCH targets {"ids":["image5-1"],"review":"declined"}']);
  await expect(look).toBeVisible(); // and on to the next target
  await page.keyboard.press('Escape');
  await expect(look).toHaveCount(0);
  await expect(page.locator('.crop').first()).toBeVisible();
});

test('a result on the map is compared with what lies under it', async ({ page }) => {
  await page.goto(service.address);
  await page.click('text=Review 9 targets');
  await page.keyboard.press('m');
  const looks = page.locator('.looks');
  const button = (name) => looks.locator(`button:text-is("${name}")`);
  const through = page.getByLabel('Transparency of the image');
  await expect(button('Target')).toBeVisible();
  await expect(through).toHaveValue('0');

  // No orthophoto shows this target, and the app may not go online.
  await button('Orthophoto').click();
  await expect(page.locator('#toast')).toContainText('No orthophoto shows this place');
  await expect(button('Map')).toHaveAttribute('aria-pressed', 'true');
  const [x, y] = service.data.targets[0].geometry.coordinates;
  service.data.orthophotos[0].bounds = [x - 1, y - 1, x + 1, y + 1];
  service.change();
  await expect(button('Orthophoto')).toHaveAttribute('aria-pressed', 'true');
  await button('Map').click();
  await expect(button('Orthophoto')).toHaveAttribute('aria-pressed', 'false');
  await expect(through).toHaveValue('50'); // or the change would be hidden by the image
  await button('Orthophoto').click();
  await expect(button('Orthophoto')).toHaveAttribute('aria-pressed', 'true');
  await through.fill('80');

  // The keys work although the slider was used last.
  const scale = () => page.locator('.foot .scale').evaluate((e) => `${e.parentElement.textContent} ${Math.round(e.getBoundingClientRect().width)}`);
  const settled = async () => { let last; await expect.poll(async () => { const now = await scale(); const same = now === last; last = now; return same; }, { intervals: [300] }).toBe(true); return last; };
  const start = await settled();
  await page.keyboard.press(']');
  await expect.poll(scale).not.toBe(start);
  await settled();
  await page.keyboard.press('[');
  await expect.poll(scale).toBe(start);
  await button('Entire image').click();
  await expect.poll(scale).toContain('km');
  await button('Target').click();
  await expect.poll(scale).toBe(start);

  await page.keyboard.press('h');
  await expect(button('Marks')).toHaveAttribute('aria-pressed', 'false');
  await expect(page.locator('.card dl')).toBeVisible(); // the target stays chosen
  await page.locator('.side .item .name').nth(3).click();
  await page.locator('.side .item .name').nth(5).click();
  await expect(through).toHaveValue('80');
  await page.keyboard.press('h');
  await expect(button('Marks')).toHaveAttribute('aria-pressed', 'true');
  expect(await page.evaluate(misfits)).toEqual([]);
});

test('Ctrl+A ticks every target in the list, on all pages', async ({ page }) => {
  await service.close();
  service = await serve(records(80));
  await page.setViewportSize({ width: 1024, height: 600 });
  await page.addInitScript(() => localStorage.setItem('pictures', 'large')); // so that there are several pages
  await page.goto(service.address);
  await page.click('text=Review 30 targets');
  await expect(page.locator('.gallery .pages')).toContainText('Page 1 of');
  const accept = page.locator('.gallery > .row .main');
  await page.keyboard.press('Control+a');
  await expect(accept).toHaveText('Accept 20'); // ten were removed by a filter
  expect(await page.locator('.crop input:not(:checked)').count()).toBe(0);
  expect(await page.evaluate(misfits)).toEqual([]);
  await page.keyboard.press('Escape');
  await expect(accept).toHaveText('Accept');

  await page.selectOption('[aria-label=Notes]', 'moving');
  await page.locator('[aria-label=Notes]').focus(); // where a click leaves it
  await page.keyboard.press('Control+a');
  await expect(accept).toHaveText('Accept 10');
  await page.keyboard.press('a');
  const moving = service.data.targets.map((s) => s.properties.id).filter((id) => id.endsWith('-1'));
  await expect.poll(() => service.asked).toHaveLength(1);
  expect(JSON.parse(service.asked[0].replace('PATCH targets ', '')).ids.sort()).toEqual(moving.sort());
  await expect(page.locator('.crop')).toHaveCount(0);
  await page.keyboard.press('u');
  await expect(page.locator('.gallery > .row').first()).toContainText('10 targets');

  await page.locator('.crop > button').first().click();
  await page.keyboard.press('Control+a'); // the closer look is for one target
  await page.keyboard.press('Escape');
  await expect(page.locator('.closer')).toHaveCount(0);
  await expect(accept).toHaveText('Accept');
});

test('PgUp and PgDn turn the pages of the review', async ({ page }) => {
  await service.close();
  service = await serve(records(80));
  await page.setViewportSize({ width: 1024, height: 600 });
  await page.addInitScript(() => localStorage.setItem('pictures', 'large')); // so that there are several pages
  await page.goto(service.address);
  await page.click('text=Review 30 targets');
  const pages = page.locator('.gallery .pages');
  await page.keyboard.press('PageDown');
  await expect(pages).toContainText('Page 2 of');
  await page.keyboard.press('PageUp');
  await expect(pages).toContainText('Page 1 of');
  await page.keyboard.press('PageUp');
  await expect(pages).toContainText('Page 1 of');

  const order = page.locator('[aria-label=Order]');
  await order.selectOption('long');
  await order.focus(); // where a click leaves it
  await page.keyboard.press('PageDown');
  await expect(pages).toContainText('Page 2 of');
  await expect(order).toHaveValue('long');
  expect(await page.evaluate(misfits)).toEqual([]);
});

test('M goes to the map and back to the same place in the review', async ({ page }) => {
  await service.close();
  service = await serve(records(80));
  await page.setViewportSize({ width: 1024, height: 600 });
  await page.addInitScript(() => localStorage.setItem('pictures', 'large')); // so that there are several pages
  await page.goto(service.address);
  await page.click('text=Review 30 targets');
  await page.selectOption('[aria-label=Order]', 'long');
  await page.locator('.gallery h2').click();
  await page.keyboard.press('PageDown');
  await page.keyboard.press(' ');
  await page.keyboard.press('ArrowRight');
  const accept = page.locator('.gallery > .row .main');
  const chosen = () => page.locator('.crop').evaluateAll((all) => all.findIndex((c) => c.ariaSelected === 'true'));
  const back = async () => {
    await page.keyboard.press('m');
    await expect(page.locator('.gallery')).toBeVisible();
    await expect(page.locator('.gallery .pages')).toContainText('Page 2 of');
    await expect(page.locator('[aria-label=Order]')).toHaveValue('long');
    await expect(accept).toHaveText('Accept 1');
    expect(await chosen()).toBe(1);
  };
  const away = async () => { await page.keyboard.press('m'); await expect(page.locator('.card dl')).toBeVisible(); };
  await away();
  await back();

  await away();
  await page.keyboard.press('a'); // it leaves the list, and the next one takes its place
  await expect.poll(() => service.asked).toHaveLength(1);
  await back();

  await page.locator('.crop > button').nth(1).click();
  await expect(page.locator('.closer')).toBeVisible();
  await away();
  await page.keyboard.press('m');
  await expect(page.locator('.closer')).toBeVisible(); // it was left from the closer look
  await page.keyboard.press('Escape');
  await expect(page.locator('.gallery .pages')).toContainText('Page 2 of');
});

test('a wrong motion is corrected in the review, and taken back', async ({ page }) => {
  await page.goto(service.address);
  await page.click('text=Review 9 targets');
  await expect(page.locator('.crop .goes').first()).toHaveAttribute('aria-label', 'Moving, heading 40°');
  await page.locator('.crop > button').nth(1).click();
  const target = service.data.targets.find((s) => s.properties.id === 'image5-1').properties;
  await page.click('.closer >> text=Mark as standing');
  await expect.poll(() => service.asked).toEqual(['PUT targets/motion {"ids":["image5-1"],"motion":"standing"}']);
  expect(target.motion).toBe('standing');
  await expect(page.locator('#toast')).toHaveText('Marked as standing, and accepted.');
  await expect(page.locator('.closer')).toBeVisible(); // it shows the next target
  await expect(page.locator('.closer b')).toContainText('to review');
  await page.keyboard.press('u');
  await expect.poll(() => service.asked.slice(1)).toEqual(['PUT targets/motion/before [{"id":"image5-1","motion":"moving","motion_by":"model","speed_kn":12,"review":"unreviewed"}]']);
  await expect(page.locator('.closer b')).toContainText('moving'); // back at the target
  await page.keyboard.press('Escape');
  await page.keyboard.press('m');
  await expect(page.getByLabel('Motion')).toHaveValue('moving');
  await page.getByLabel('Motion').selectOption('standing');
  await expect.poll(() => target.motion).toBe('standing');
});

test('the gallery is reviewed by keyboard only', async ({ page }) => {
  await page.goto(service.address);
  await page.click('text=Review 9 targets');
  await expect(page.locator('.crop')).not.toHaveCount(0);
  const first = await page.locator('.crop').count();
  await page.keyboard.press('a');
  await page.keyboard.press('d');
  await expect.poll(() => service.asked).toEqual(['PATCH targets {"ids":["image5-0"],"review":"accepted"}', 'PATCH targets {"ids":["image5-1"],"review":"declined"}']);
  await page.keyboard.press('u');
  await expect.poll(() => service.asked.at(-1)).toBe('PATCH targets {"ids":["image5-1"],"review":"unreviewed"}');
  await page.keyboard.press(' ');
  await page.keyboard.press('ArrowRight');
  await page.keyboard.press(' ');
  await page.keyboard.press('d');
  await expect.poll(() => JSON.parse(service.asked.at(-1).slice('PATCH targets '.length)).ids).toHaveLength(2);
  await page.selectOption('[aria-label=Show]', 'removed');
  await expect(page.locator('.crop').first()).toContainText('removed');
  await page.selectOption('[aria-label=Show]', 'all');
  expect(await page.locator('.crop').count()).toBeGreaterThanOrEqual(first);
  await page.keyboard.press('m');
  await expect(page.locator('.card')).toContainText('93%');
  await page.keyboard.press('g');
  await expect(page.locator('.crop').first()).toBeVisible();
});

test('a dropped folder is sent file by file', async ({ page }) => {
  await page.goto(service.address);
  const data = await page.evaluateHandle(() => {
    const transfer = new DataTransfer();
    transfer.items.add(new File(['one'], 'a product.zip'));
    return transfer;
  });
  await page.dispatchEvent('.whole', 'drop', { dataTransfer: data });
  await expect(page.locator('dialog h2')).toHaveText('1 image added');
  expect(service.asked).toEqual(['POST drops', `PUT drops/${'0'.repeat(32)}/a product.zip one`, `POST drops/${'0'.repeat(32)}`]);
});

test('nothing online is offered until it is switched on, and images are then downloaded', async ({ page }) => {
  await page.goto(service.address);
  await go(page, 'Map');
  await expect(page.locator('text=Search online')).toHaveCount(0);
  await go(page, 'Settings');
  await page.selectOption('[aria-label=Internet]', 'on');
  await expect.poll(() => service.asked.at(-1)).toBe('PUT online {"on":true}');
  await go(page, 'Map');
  await page.click('text=Search online');
  await expect(page.locator('text=Draw or load an area first')).toBeDisabled();
  await page.click('text=From a file');
  await expect(page.locator('#toast')).toContainText('2 areas');
  await page.click('label:has-text("Sentinel-2")');
  await page.click('button:text-is("Search")');
  await expect.poll(() => service.asked.at(-1)).toMatch(/^POST search .*"satellites":\["S1"\]/);
  await expect(page.locator('.search .item input').nth(3)).toBeDisabled(); // it is in the library
  await page.locator('.search .item input').first().check();
  await page.click('text=Download 1 image, 812 MB');
  // The older image of the same place comes along.
  await expect.poll(() => service.asked.filter((a) => a.startsWith('POST downloads'))).toEqual([
    `POST downloads {"ids":["${service.data.found[0].id}"]}`, 'POST downloads {"ids":["S1C_IW_GRDH_1SDV_20261012T142350_x"]}',
  ]);
  await page.locator('[aria-label^="Stop the download"]').first().click();
  await expect.poll(() => service.asked.at(-1)).toBe(`DELETE downloads/${service.data.found[0].id}`);
});

const maps = async (page) => {
  await page.goto(service.address);
  await go(page, 'Settings');
  await page.locator('.set:has-text("Maps and heights") button').click();
};

test('an orthophoto is added and removed', async ({ page }) => {
  await maps(page);
  await page.click('dialog >> text=Add an orthophoto');
  await expect.poll(() => service.asked).toContain('POST orthophotos {"path":"C:\\\\images\\\\bad.zip"}');
  await page.click('[aria-label^="Remove Harbour orthophoto"]');
  await page.click('dialog:has(h2:text("Remove Harbour")) button:text-is("Remove")');
  await expect.poll(() => service.asked).toContain(`DELETE orthophotos/${'f'.repeat(32)}`);
});

test('the address of a service is put together, and a password is never shown in it', async ({ page }) => {
  await maps(page);
  await page.click('dialog >> text=Add a service');
  const final = page.locator('dialog .final bdi');
  await page.getByLabel('Address').fill('http://10.20.0.16:8080/');
  await expect(final).toHaveText('http://10.20.0.16:8080/');
  await page.getByLabel('User', { exact: true }).fill('navy');
  await page.getByLabel('Password', { exact: true }).fill('example1234');
  await page.getByLabel('Extension').fill('/wms');
  await expect(final).toHaveText('http://10.20.0.16:8080/navy/••••••/wms');
  await page.click('dialog button:text-is("Connect")');
  await page.locator('dialog [role=status]').waitFor();
  const asked = () => JSON.parse(service.asked.findLast((one) => one.startsWith('POST sources/look ')).slice(18));
  expect(asked()).toMatchObject({ address: 'http://10.20.0.16:8080/{user}/{password}/wms', user: 'navy', password: 'example1234' });

  await page.getByLabel('Sign in separately').check();
  await expect(final).toHaveText('http://10.20.0.16:8080/wms');
  await page.getByLabel('Extension').fill('{z}/{x}/{y}.png');
  await page.click('dialog button:text-is("Connect")');
  await page.locator('dialog [role=status]').waitFor();
  expect(asked().address).toBe('http://10.20.0.16:8080/{z}/{x}/{y}.png');
  await page.getByLabel('Name in the app').fill('Port map');
  await page.click('dialog button:text-is("Add")');
  await expect(page.locator('.sources')).toContainText('Port map');
});

test('an image is registered by itself or before a search, and its result can be taken back', async ({ page }) => {
  service.data.images[13].registration = { ...REGISTERED, reference: 'Office map server' };
  await page.goto(service.address);
  await go(page, 'Map');
  const pick = async (image) => {
    const row = page.locator(`.item button[title="${image.name}"]`);
    await turnTo(page, row);
    await row.click();
  };
  await pick(service.data.images[13]);
  await page.locator('.position button').click();
  await expect(page.locator('dialog h2')).toContainText('Moved 42 m');
  await page.click('dialog button:text-is("Before")');
  await page.click('dialog >> text=Put it back');
  await expect.poll(() => service.asked).toContain('DELETE registrations/image13');

  while (await page.locator('button:has-text("‹ Back"):enabled').count()) await page.click('text=‹ Back');
  await page.locator('.side .item:not(.group) input:enabled').first().check();
  await page.locator('.begin input[type=checkbox]').check();
  await page.locator('.begin button.main').click();
  await expect.poll(() => service.asked.findLast((one) => one.startsWith('POST registrations '))).toContain('"target_m":30');
  expect(service.asked.some((one) => one.startsWith('POST jobs '))).toBe(false);
});

const ADDRESSES = [
  // address, extension, and the two together with the user and the password
  ['https://a.example/wms?map=sea', '', 'https://a.example/wms/{user}/{password}?map=sea'],
  ['https://a.example/t/{z}/{x}/{y}', '.png', 'https://a.example/t/{user}/{password}/{z}/{x}/{y}.png'],
  ['https://a.example/t/{z}/{x}/{y}.png', '?style=1', 'https://a.example/t/{user}/{password}/{z}/{x}/{y}.png?style=1'],
  ['https://a.example/wms?map=sea', '&style=1', 'https://a.example/wms/{user}/{password}?map=sea&style=1'],
  ['https://a.example/t/EPSG:3857:{z}/{x}/{y}.png', '', 'https://a.example/t/{user}/{password}/EPSG:3857:{z}/{x}/{y}.png'],
  ['https://a.example/wms?key=', '', 'https://a.example/wms?key={user}/{password}'],
];
test('the user and the password come before a question and before the numbers of a tile', async ({ page }) => {
  await maps(page);
  await page.click('dialog >> text=Add a service');
  await page.getByLabel('User', { exact: true }).fill('navy');
  await page.getByLabel('Password', { exact: true }).fill('example1234');
  for (const [address, extension, whole] of ADDRESSES) {
    await page.getByLabel('Address', { exact: true }).fill(address);
    await page.getByLabel('Extension').fill(extension);
    await expect(page.locator('dialog .final bdi')).toHaveText(whole.replace('{user}', 'navy').replace('{password}', '••••••'));
  }
});

test('the choices of the step before a search are the ones that are sent', async ({ page }) => {
  await page.goto(service.address);
  await go(page, 'Map');
  await page.locator('.side .item:not(.group) input:enabled').first().check();
  await page.locator('.begin input[type=checkbox]').check();
  await page.locator('.begin .row.first button').click();
  await page.getByLabel('Accepted error').selectOption('10');
  await page.click('dialog >> text=Done');
  await expect(page.locator('.begin .row.first button')).toContainText('10 m');
  await page.locator('.begin button.main').click();
  await expect.poll(() => service.asked.findLast((one) => one.startsWith('POST registrations '))).toContain('"target_m":10');
});

test('a correction that failed leaves the earlier one, and a problem is seen above the window', async ({ page }) => {
  service.data.images[13].registration = { ...REGISTERED, state: 'failed', applied: true, before_m: null, check_m: null, pictures: 0, note: 'It was stopped.' };
  await page.goto(service.address);
  await go(page, 'Map');
  const row = page.locator(`.item button[title="${service.data.images[13].name}"]`);
  await turnTo(page, row);
  await row.click();
  await expect(page.locator('.position b')).toHaveText('The earlier correction stays');
  await page.locator('.position button').click();
  await expect(page.locator('dialog')).not.toContainText('Error now');
  await page.route('**/api/registrations/*', (route) => route.fulfill({ status: 409, json: { message: 'This image is being processed. Stop the run first.' } }));
  await page.click('dialog >> text=Put it back');
  await expect(page.locator('#toast')).toContainText('being processed');
  const above = await page.locator('#toast').evaluate((e) => {
    e.closest('body').querySelector('dialog').style.pointerEvents = 'none';
    return e.matches(':popover-open');
  });
  expect(above).toBe(true);
});

test('keys do nothing behind the result of a geo-registration', async ({ page }) => {
  service.data.images[13].registration = { ...REGISTERED, reference: 'Office map server' };
  await page.goto(service.address);
  await go(page, 'Map');
  const row = page.locator(`.item button[title="${service.data.images[13].name}"]`);
  await turnTo(page, row);
  await row.click();
  await page.locator('.position button').click();
  await page.locator('dialog.alone').waitFor();
  await page.keyboard.press('g');
  await expect(page.locator('dialog.alone')).toBeVisible();
  await page.click('dialog.alone >> text=Close');
  await expect(page.locator('[aria-label=View] [aria-pressed=true]')).toHaveText('Map');
});

for (const [width, height] of [[1024, 600], [1920, 1080], [720, 900]]) {
  test(`geo-registration fits ${width} x ${height}`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    service.data.online = true;
    service.data.images[5].registration = { ...REGISTERED, reference: 'Office map server' };
    const fits = (name) => expect.poll(() => page.evaluate(misfits), { message: name, timeout: 15_000 }).toEqual([]);
    await maps(page);
    await fits('maps');
    await page.click('dialog >> text=Heights (DTM)');
    await fits('heights');
    await page.click('dialog >> text=Add a service');
    await page.getByLabel('Address').fill('http://10.20.0.16:8080/');
    await page.getByLabel('User', { exact: true }).fill('navy');
    await page.click('dialog button:text-is("Connect")');
    await page.locator('dialog [role=status]').waitFor();
    await fits('a service');
    await page.click('dialog button:text-is("Back")');
    await page.click('dialog button:text-is("Close")');
    await go(page, 'Map');
    const row = page.locator(`.item button[title="${service.data.images[5].name}"]`);
    await turnTo(page, row);
    await row.click();
    await fits('the card');
    await page.locator('.position button').click();
    await fits('the result');
    await page.click('dialog >> text=Geo-register again');
    await fits('the choices');
  });
}

test('a backup is saved and restored', async ({ page }) => {
  await page.goto(service.address);
  await go(page, 'Settings');
  const line = page.locator('.set:has-text("Backup")');
  await line.locator('input').check();
  await line.locator('text=Save').click();
  await expect.poll(() => service.asked.at(-1)).toMatch(/^POST backup .*"with_images":true/);
  await line.locator('text=Restore').click();
  await page.click('dialog >> text=Cancel');
  await line.locator('text=Restore').click();
  await page.click('dialog >> text=Restore and close');
  await expect.poll(() => service.asked.slice(-2)).toEqual([expect.stringMatching(/^POST restore /), 'POST close']);
  expect(service.asked.filter((a) => a.startsWith('POST restore'))).toHaveLength(1);
});

test('reviewed targets are exported as training data', async ({ page }) => {
  await page.goto(service.address);
  await go(page, 'Settings');
  await page.locator('.set:has-text("Training data")').locator('text=Export').click();
  await expect.poll(() => service.asked.at(-1)).toMatch(/^POST training /);
  await expect(page.locator('text=2 targets saved in')).toContainText('1 target left out');
});

test('a detector is trained, stopped, and another version chosen', async ({ page }) => {
  await page.goto(service.address);
  await go(page, 'Settings');
  await page.locator('.set:has-text("Training data")').locator('button:text-is("Train")').click();
  const radar = page.locator('dialog').getByRole('region', { name: 'Sentinel-1' });
  const optical = page.locator('dialog').getByRole('region', { name: 'Sentinel-2' });
  await expect(optical).toContainText('161 of 170');
  await expect(page.locator('dialog').getByRole('region', { name: 'Landsat' }).locator('text=Train')).toBeDisabled();
  await optical.getByLabel('Version for Sentinel-2').selectOption({ label: 'Use the original' });
  await expect.poll(() => service.asked.at(-1)).toBe('PUT detectors/in-use {"satellite":"S2","id":null}');
  await radar.locator('text=Train').click();
  await expect(page.locator('dialog')).toContainText('Sentinel-1: Training, 37%');
  await expect(radar.locator('text=Train')).toBeDisabled();
  await page.click('dialog >> text=Stop training');
  await expect.poll(() => service.asked.at(-1)).toBe('DELETE detectors/training');
  await expect(radar.locator('text=Train')).toBeEnabled();
});

test('another algorithm opens its own library, and the page takes its words', async ({ page }) => {
  await page.goto(service.address);
  await go(page, 'Settings');
  await page.locator('.set:has-text("Algorithm") button:text-is("Choose")').click();
  await expect(page.locator('dialog')).toContainText('a library of its own');
  await expect(page.locator('dialog')).toContainText('which the app cannot check');
  await page.click('dialog button:text-is("Next ›")');
  await expect(page.locator('dialog')).toContainText('The plug-in roofs has no plugin.json');
  await page.click('dialog button:text-is("‹ Back")');
  await page.locator('dialog label:has-text("Ships") input').click();
  await expect.poll(() => service.asked).toContain('PUT algorithms {"name":"ships"}');
  await expect(page.locator('text=Review 9 ships')).toBeVisible(); // loaded again, at its first screen
  await go(page, 'Settings');
  await expect(page.locator('.set:has(button:text-is("Choose")) b')).toHaveText('Ships');
  await expect(page.locator('.set:has-text("Outlines and wakes as shapefiles")')).toContainText('beside the one with the ships');
  await go(page, 'Map');
  await page.click('text=Add ship');
  await expect(page.locator('#toast')).toContainText('from its stern to its bow');
  expect(await page.evaluate(() => /target/i.test(document.body.innerText))).toBe(false);
});

test('a refused change of the algorithm says why, and a change elsewhere loads the page again', async ({ page }) => {
  await page.route('**/api/algorithms', (route) => route.request().method() === 'PUT'
    ? route.fulfill({ status: 409, json: { message: 'Work is still under way in this library. Wait for its end, or pause it.' } }) : route.fallback());
  await page.goto(service.address);
  await go(page, 'Settings');
  await page.locator('.set:has-text("Algorithm") button:text-is("Choose")').click();
  await page.locator('dialog label:has-text("Ships") input').click();
  await expect(page.locator('#toast')).toContainText('still under way');
  await expect(page.locator('dialog label:has-text("Ships") input')).toBeEnabled();
  service.data.algorithm = ALGORITHMS.ships;
  service.change();
  await expect(page.locator('text=Review 9 ships')).toBeVisible();
});

test('an algorithm for areas says nothing about motion, and its targets are drawn corner by corner', async ({ page }) => {
  service.data.algorithm = ALGORITHMS.fields;
  const target = service.data.targets.find((s) => s.properties.id === 'image5-0');
  const [x, y] = target.geometry.coordinates;
  Object.assign(target.properties, { kind: 'field', area: 250_000, outline: { type: 'Polygon', coordinates: [[[x, y], [x + 0.2, y], [x + 0.2, y + 0.1], [x, y + 0.1], [x, y]]] } });
  target.properties.review = 'accepted';
  await page.goto(service.address);
  await page.click('text=Review 9 targets');
  await expect(page.locator('.crop')).not.toHaveCount(0);
  await expect(page.locator('.goes')).toHaveCount(0);
  await expect(page.locator('button:has-text("Mark as")')).toHaveCount(0);
  await go(page, 'Map');
  await page.locator(`.item button[title="${service.data.images[5].name}"]`).click();
  await page.waitForTimeout(700);
  await page.click('[aria-label="Zoom in"]');
  await page.click('[aria-label="Zoom in"]');
  await expect.poll(() => dots(page, [143, 240, 207])).toBeGreaterThan(200); // its outline
  await expect(page.locator(`.item:has(button[title="${service.data.images[2].name}"]) input`)).toBeDisabled(); // Landsat 8

  await page.click('text=Add target');
  const box = await page.locator('canvas').boundingBox();
  const at = (x, y) => [box.x + box.width / 2 - 100 + x, box.y + 250 + y];
  await page.mouse.click(...at(0, 0));
  await page.mouse.click(...at(60, 0));
  await page.mouse.click(...at(60, 60));
  await page.mouse.click(...at(0, 0));
  await expect.poll(() => service.asked.at(-1)).toMatch(/^POST targets \{"image_id":"image5","target_type":"field","outline":\[\[/);
  await expect(page.locator('.card dt:text-is("Surface")')).toBeVisible();
  await expect(page.locator('.card')).toContainText('0.25 km²');
  await expect(page.locator('.card dt:text-is("Motion")')).toHaveCount(0);
});

test('the operator corrects what a target is', async ({ page }) => {
  await page.goto(service.address);
  await page.click('text=Review 9 targets');
  await page.selectOption('[aria-label="Notes"]', { label: 'Type: Truck' });
  await expect(page.locator('.crop')).toHaveCount(3);
  await page.locator('.crop > button').first().click();
  await page.keyboard.press('m');
  await page.getByLabel('Type').selectOption({ label: 'Storage tank' });
  await expect.poll(() => service.asked.at(-1)).toMatch(/^PATCH targets\/image\d+-1 \{"target_type":"tank"\}$/);
});

test('a failure shows its details, and a new image what will be done', async ({ page }) => {
  await page.goto(service.address);
  await go(page, 'Map');
  await page.locator('.item', { hasText: 'failed' }).locator('.name').first().click();
  await page.locator('.card button:text-is("Details")').click();
  await expect(page.locator('dialog')).toContainText('RasterioIOError: vh.tiff, block 12');
  await page.click('dialog >> text=Cancel');
  await expect(page.locator('.card')).toContainText('Algorithm: Storage tanks and trucks');
});

test('an empty library invites to add images', async ({ page }) => {
  await service.close();
  service = await serve(records(0));
  await page.goto(service.address);
  await expect(page.locator('.work')).toContainText('Add an image to begin');
  await expect(page.locator('text=Nothing to review')).toBeVisible();
});

test('an AIS file is added after the operator checked its columns', async ({ page }) => {
  await page.goto(service.address);
  await go(page, 'Settings');
  await page.locator('.set:has-text("AIS") button:text-is("Add")').click();
  const add = page.locator('dialog button.main');
  await expect(add).toHaveText('Choose latitude and longitude');
  await page.selectOption('[aria-label=Longitude]', 'East');
  await expect(add).toHaveText('Choose the time zone');
  await page.selectOption('[aria-label="Time zone"]', '4');
  await page.selectOption('[aria-label="Order in the dates"]', 'month');
  await add.click();
  await expect(page.locator('dialog')).toHaveCount(0);
  const asked = JSON.parse(service.asked.at(-1).replace('POST ais ', ''));
  expect(asked).toMatchObject({ minutes_from_utc: 240, day_first: false, columns: { lon: 'East', mmsi: 'MMSI', length: null } });
});

test('targets that only AIS knows can be looked at, and matches changed by hand', async ({ page }) => {
  await page.goto(service.address);
  await go(page, 'Map');
  await page.locator('.item button.name').nth(5).click();
  await page.click('.card button:text-is("Show")');
  await expect(page.locator('.card h3')).toHaveText('AIS target 470000000');
  await page.click('text=Next one');
  await expect(page.locator('.card h3')).toHaveText('AIS target 470000001');
  await page.click('text=Draw the target');
  await expect(page.locator('button:text-is("Add target")')).toHaveAttribute('aria-pressed', 'true');
  await go(page, 'Review');
  await page.getByLabel('Show all images').click();
  await page.selectOption('[aria-label=Notes]', 'ais no_match');
  await expect(page.locator('.crop')).toHaveCount(3);
  await page.click('text=Show on the map');
  await page.selectOption('[aria-label="AIS target"]', '470000001');
  await expect.poll(() => service.asked.at(-1)).toMatch(/^PUT targets\/.*\/ais .*"mmsi":"470000001"/);
});

/** Counts the dots of one colour in what the map draws. */
async function dots(page, colour) {
  const picture = (await page.locator('canvas').screenshot()).toString('base64');
  return page.evaluate(async ([picture, colour]) => {
    const image = await createImageBitmap(await (await fetch(`data:image/png;base64,${picture}`)).blob());
    const c = new OffscreenCanvas(image.width, image.height).getContext('2d');
    c.drawImage(image, 0, 0);
    const { data } = c.getImageData(0, 0, image.width, image.height);
    let count = 0;
    for (let i = 0; i < data.length; i += 4) if (colour.every((part, n) => Math.abs(data[i + n] - part) < 12)) count += 1;
    return count;
  }, [picture, colour]);
}

test('the map shows the outlines of all images, or only of the chosen one', async ({ page }) => {
  await page.goto(service.address);
  await go(page, 'Map');
  const box = await page.locator('canvas').boundingBox();
  await page.getByLabel('Only the chosen image').click(); // at first it shows the chosen one
  const only = page.getByLabel('Only the chosen image');
  const row = (n) => page.locator('.side .item').nth(n);
  const blue = [86, 199, 255]; // a running image, and all found ones
  const yellow = [255, 224, 122]; // a paused image

  // The first image runs and the third is paused. The second lies between them.
  await row(1).locator('.name').click();
  await expect.poll(() => dots(page, blue)).toBeGreaterThan(50);
  await expect.poll(() => dots(page, yellow)).toBeGreaterThan(50);
  await only.click();
  await expect(only).toHaveAttribute('aria-pressed', 'true');
  await expect.poll(() => dots(page, blue)).toBe(0);
  await expect.poll(() => dots(page, yellow)).toBe(0);
  await page.mouse.click(box.x + 12, box.y + box.height / 2); // the first image is there, but not shown
  await expect(row(1)).toHaveAttribute('aria-selected', 'true');
  await row(2).locator('.name').click();
  await expect(row(2)).toHaveAttribute('aria-selected', 'true');
  await expect.poll(() => dots(page, blue)).toBe(0);
  await row(1).locator('.name').click();
  await only.click();
  await expect.poll(() => dots(page, yellow)).toBeGreaterThan(50);

  service.data.online = true;
  service.change();
  await page.click('text=Search online');
  await page.click('text=From a file');
  await page.click('button:text-is("Search")');
  await expect(row(0)).toBeVisible();
  await row(0).locator('.name').click();
  await only.click();
  await expect.poll(() => dots(page, yellow)).toBe(0); // the library makes room too
  await expect.poll(() => dots(page, blue)).toBeGreaterThan(50);
  await page.reload();
  await go(page, 'Map');
  await expect(only).toHaveAttribute('aria-pressed', 'true'); // it is remembered
});

test('the map shows the ships and wakes of all images, or only of the chosen one', async ({ page }) => {
  service.data.algorithm = ALGORITHMS.ships;
  // Another image has an accepted ship with a wake in the middle of this one.
  await page.addInitScript(() => localStorage.setItem('outlines', 'all'));
  const green = [143, 240, 207];
  const its = service.data.targets.find((s) => s.properties.image === 'image13');
  its.geometry.coordinates = [58.265, 25.5]; // left of the card
  its.properties.review = 'accepted';
  service.data.wakes = [{ type: 'Feature', properties: { image: 'image13' }, geometry: { type: 'LineString', coordinates: [[58.05, 25.55], [58.25, 25.55]] } }];
  await page.goto(service.address);
  await go(page, 'Map');
  const only = page.getByLabel('Only the chosen image');
  await page.locator('.side .item .name').nth(5).click();
  await expect.poll(() => dots(page, green)).toBeGreaterThan(0); // the map is ready, so the zoom is not lost
  await page.click('[aria-label="Zoom in"]');
  await expect.poll(() => dots(page, green)).toBeGreaterThan(100); // more than the target alone
  await only.click();
  await expect.poll(() => dots(page, green)).toBe(0); // and the map stays at this zoom, where wakes are drawn
  await page.locator('canvas').click(); // its own target is still there
  await expect(page.locator('.card dt:text-is("Confidence")')).toBeVisible();
  await only.click();
  await expect.poll(() => dots(page, green)).toBeGreaterThan(100);

  // A target that is chosen elsewhere brings its image along.
  await only.click();
  await page.locator('.side .item .name').nth(0).click();
  await go(page, 'Review');
  await expect(page.locator('.crop')).toHaveCount(0); // the gallery is of the chosen image
  await page.getByLabel('Show all images').click();
  await page.locator('.crop > button').first().click();
  await page.keyboard.press('m');
  await expect(page.locator('.side .item').nth(5)).toHaveAttribute('aria-selected', 'true');
});

test('the map shows the targets and outlines of all images, or only of the chosen one', async ({ page }) => {
  // Another image has an accepted area in the middle of this one.
  await page.addInitScript(() => localStorage.setItem('outlines', 'all'));
  const green = [143, 240, 207];
  const its = service.data.targets.find((s) => s.properties.image === 'image13');
  its.geometry.coordinates = [58.265, 25.5]; // left of the card
  its.properties.review = 'accepted';
  its.properties.outline = { type: 'Polygon', coordinates: [[[58.05, 25.55], [58.25, 25.55], [58.25, 25.45], [58.05, 25.55]]] };
  await page.goto(service.address);
  await go(page, 'Map');
  const only = page.getByLabel('Only the chosen image');
  await page.locator('.side .item .name').nth(5).click();
  await expect.poll(() => dots(page, green)).toBeGreaterThan(0); // the map is ready, so the zoom is not lost
  await page.click('[aria-label="Zoom in"]');
  await expect.poll(() => dots(page, green)).toBeGreaterThan(100); // more than the target alone
  await only.click();
  await expect.poll(() => dots(page, green)).toBe(0); // and the map stays at this zoom, where outlines are drawn
  await page.locator('canvas').click(); // its own target is still there
  await expect(page.locator('.card dt:text-is("Confidence")')).toBeVisible();
  await only.click();
  await expect.poll(() => dots(page, green)).toBeGreaterThan(100);

  // A target that is chosen elsewhere brings its image along.
  await only.click();
  await page.locator('.side .item .name').nth(0).click();
  await go(page, 'Review');
  await expect(page.locator('.crop')).toHaveCount(0); // the gallery is of the chosen image
  await page.getByLabel('Show all images').click();
  await page.locator('.crop > button').first().click();
  await page.keyboard.press('m');
  await expect(page.locator('.side .item').nth(5)).toHaveAttribute('aria-selected', 'true');
});

test('the review shows many rows, as many as the size of the pictures allows', async ({ page }) => {
  const target = service.data.targets[0];
  service.data.targets = Array.from({ length: 200 }, (_, i) => ({ ...target, properties: { ...target.properties, id: `s${i}`, review: 'unreviewed', removed: null } }));
  await page.goto(service.address);
  await go(page, 'Review');
  const rows = () => page.locator('.crop').evaluateAll((all) => new Set(all.map((c) => Math.round(c.getBoundingClientRect().top))).size);
  for (const [width, height, least] of [[1280, 720, 3], [1440, 810, 4], [1920, 1080, 4]]) {
    await page.setViewportSize({ width, height });
    await expect.poll(rows, `${width}`).toBeGreaterThanOrEqual(least);
    expect(await page.evaluate(misfits)).toEqual([]);
  }
  const small = await page.locator('.crop').count();
  await page.selectOption('[aria-label="Size of the pictures"]', 'large');
  await expect.poll(() => page.locator('.crop').count()).toBeLessThan(small);
  await page.reload();
  await go(page, 'Review');
  await expect(page.locator('[aria-label="Size of the pictures"]')).toHaveValue('large');
});

for (const [width, height] of SIZES) {
  test(`the jobs fit ${width} x ${height}`, async ({ page }) => {
    test.setTimeout(240_000); // as above
    grouped(service.data);
    await page.setViewportSize({ width, height });
    await page.goto(service.address);
    const fits = (name) => expect.poll(() => page.evaluate(misfits), { message: name, timeout: 15_000 }).toEqual([]);
    await expect(page.locator('.item.group').first()).toBeVisible();
    await fits('home');
    await go(page, 'Map');
    await fits('library');
    await page.locator('.side .item input:enabled').first().check();
    await page.selectOption('[aria-label="Job for the ticked images"]', 'new');
    await fits('a new job for ticked images');
    const job = page.locator(`.side .item .name[title="${service.data.groups[0].name}"]`);
    await turnTo(page, job);
    await job.click();
    await fits('the images of a job');
    await page.locator('.side .item .name').nth(1).click();
    await expect(page.locator('.card h3')).toBeVisible();
    await fits('an image in a job');
    await page.click('text=Gallery');
    await fits('the gallery of one image');
    await page.locator('.side .icon.bad').click();
    await expect(page.locator('dialog input[type=radio]')).toHaveCount(3);
    await fits('deleting a job');
    await page.keyboard.press('Escape');
    await page.locator('.side .icon').first().click();
    await fits('renaming a job');
    await page.keyboard.press('Escape');
    await go(page, 'Insights');
    await expect(page.getByLabel('Area')).toBeVisible();
    await fits('insights of a job');
    for (const image of service.data.images) image.to_review = 0;
    service.change();
    await page.click('text=Write the report');
    await expect(page.locator('text=Open the report')).toBeVisible();
    await fits('report of a job');
    const lines = page.locator('.known > .row');
    expect(await lines.evaluateAll((all) => all.map((one) => one.scrollWidth - one.clientWidth))).toEqual([0, 0]);
  });
}

test('Home is grouped by job, and a job folds away', async ({ page }) => {
  grouped(service.data);
  await page.setViewportSize({ width: 1280, height: 3000 });
  await page.goto(service.address);
  const head = page.locator('.item.group .name').first();
  const inside = page.locator('.item.inside');
  await expect(head).toHaveAttribute('aria-expanded', 'true');
  await expect(inside).not.toHaveCount(0);
  await head.click();
  await expect(head).toHaveAttribute('aria-expanded', 'false');
  await page.reload();
  await expect(head).toHaveAttribute('aria-expanded', 'false'); // it is remembered
});

test('a run goes to a new job, to a known one or to none', async ({ page }) => {
  grouped(service.data);
  await page.setViewportSize({ width: 1280, height: 2000 });
  await page.goto(service.address);
  await go(page, 'Map');
  const open = async (job) => { const back = page.locator('text=‹ All jobs'); if (await back.count()) await back.click(); await page.click(`.side .item button[title^="${job}"]`); };
  const tick = async (id) => {
    await open(id < 8 ? 'Not in a job' : 'Fujairah');
    await page.locator('.side .item', { has: page.locator(`[title="${service.data.images[id].name}"]`) }).locator('input').check();
  };
  const where = page.getByLabel('Job for the ticked images');
  const run = page.locator('.side .begin .main');
  const asked = async (count) => { await expect.poll(() => service.asked.length).toBe(count); await expect(where).toHaveCount(0); /* the answer came, and took the ticks away */ return JSON.parse(service.asked.at(-1).replace(/^[A-Z]+ \S+ /, '')); };
  await expect(where).toHaveCount(0);

  await tick(7);
  await expect(where).toHaveValue('none');
  await run.click();
  expect(await asked(1)).toMatchObject({ image_ids: ['image7'], group: null });

  await tick(7);
  await where.selectOption('new');
  await expect(run).toBeDisabled();
  await page.fill('.begin [aria-label="Name of the job"]', 'Khor Fakkan');
  await run.click();
  expect(await asked(2)).toMatchObject({ group: { name: 'Khor Fakkan' } });

  await tick(15); // it is in a job already
  await expect(where).toHaveValue('keep');
  await run.click();
  expect((await asked(3)).group).toBe(null);

  await tick(15);
  await where.selectOption({ label: 'Week 51' });
  await page.click('text=Only move');
  expect(await asked(4)).toEqual({ image_ids: ['image15'], group: { id: 'g2' } });
  expect(service.asked.at(-1)).toMatch(/^PUT images\/group /);

  // On the card of an image that runs, too.
  await open('Not in a job');
  await page.locator(`.item button[title="${service.data.images[0].name}"]`).click();
  await page.getByLabel('Job', { exact: true }).selectOption('new');
  await page.fill('dialog input', 'Night');
  await page.keyboard.press('Enter');
  expect(await asked(5)).toEqual({ image_ids: ['image0'], group: { name: 'Night' } });
});

test('a job is renamed and deleted, with as much as the operator says', async ({ page }) => {
  grouped(service.data);
  await page.goto(service.address);
  await expect(page.locator('.item.group').first()).toContainText('8 images'); // one of them is new, and not in the list
  await page.getByLabel('Rename Week 51').click();
  await page.fill('dialog input', 'Week 52');
  await page.click('dialog >> text=Save');
  await expect.poll(() => service.asked.at(-1)).toBe('PUT groups/g2 {"name":"Week 52"}');
  await page.getByLabel('Delete Week 51').click();
  await page.click('dialog button:text-is("Delete")');
  await expect.poll(() => service.queries.at(-1)).toBe('groups/g2?along=nothing');
  await page.getByLabel('Delete Week 51').click();
  await page.click('dialog >> text=/^Everything/');
  await page.click('dialog button:text-is("Delete")');
  await expect.poll(() => service.queries.at(-1)).toBe('groups/g2?along=images');
});

test('deleting a run can take its image out of the library too', async ({ page }) => {
  await page.goto(service.address);
  await go(page, 'Map');
  const card = async (id) => {
    await page.locator(`.item button[title="${service.data.images[id].name}"]`).click();
    await page.click('.card button:text-is("Delete")');
  };
  await card(0); // it runs, so its image is still needed
  await expect(page.locator('dialog input')).toHaveCount(0);
  await page.keyboard.press('Escape');
  await card(5);
  await page.click('dialog button:text-is("Delete")');
  await expect.poll(() => service.asked).toEqual(['DELETE jobs/job-image5']);
  await card(5);
  await page.locator('dialog input').check();
  await page.click('dialog button:text-is("Delete")');
  await expect.poll(() => service.asked.at(-1)).toBe('DELETE images/image5');
});

test('the insights are of one job, or of all together', async ({ page }) => {
  grouped(service.data);
  for (const image of service.data.images) image.to_review = 0;
  await page.goto(service.address);
  await go(page, 'Insights');
  const area = page.getByLabel('Area');
  await expect(area.locator('option')).toHaveText([/^Fujairah.*, 2 images$/, 'Week 51, 2 images', 'Not in a job, 2 images', 'All jobs, 6 images']);
  const last = () => JSON.parse(service.asked.filter((a) => a.startsWith('POST insights')).at(-1).slice(14)).image_ids;
  await expect.poll(() => service.asked.length).toBeGreaterThan(0);
  expect(last()).toHaveLength(6);
  await area.selectOption({ label: 'Week 51, 2 images' });
  await expect.poll(last).toEqual(['image21', 'image22']);
  // Review is about the same job then, and the other way round.
  await go(page, 'Review');
  await expect(page.locator('.side h3')).toHaveText('Week 51');
  await page.click('text=‹ All jobs');
  await page.click('.side button[title^="Fujairah"]');
  await go(page, 'Insights');
  await expect(area.locator('option:checked')).toHaveText(/^Fujairah/);
  await expect.poll(last).toEqual(['image13', 'image14']);
});
