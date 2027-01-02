// Review: the jobs and images on the left, the gallery and the map beside them, and jobs that go on by themselves.
import { expect, test } from '@playwright/test';
import { misfits } from './misfits.js';
import { grouped, working, records, serve } from './service.js';

let service;
let errors;
test.beforeEach(({ page }) => { errors = []; page.on('pageerror', (error) => errors.push(error.message)); });
test.afterEach(async () => { await service.close(); expect(errors).toEqual([]); });

const start = async (page, data) => {
  service = await serve(data);
  await page.goto(service.address);
  await page.click('nav button:has-text("Review")');
};
const view = (page, name) => page.click(`[aria-label=View] >> text="${name}"`);
const rows = (page) => page.locator('.side .item');

test('a job opens its images, and an image its targets, in the gallery and on the map', async ({ page }) => {
  await start(page, grouped(records()));
  await expect(rows(page)).toHaveText([/^Fujairah.*8 images, 3 to review/, /^Week 51/, /^Not in a job/]);
  await expect(page.locator('.crop')).toHaveCount(6); // of all jobs
  await rows(page).nth(0).locator('.name').click();
  await expect(rows(page)).toHaveCount(9);
  await expect(rows(page).first()).toContainText('All images of the job');
  await expect(rows(page).first()).toHaveAttribute('aria-selected', 'true');
  await expect(page.locator('.crop')).toHaveCount(2);

  const seen = rows(page).filter({ has: page.locator(`[title="${service.data.images[13].name}"]`) });
  const empty = rows(page).filter({ has: page.locator(`[title="${service.data.images[14].name}"]`) });
  await empty.locator('.name').click();
  await expect(page.locator('.crops')).toContainText('Nothing left to review');
  await seen.locator('.name').click();
  await expect(seen).toHaveAttribute('aria-selected', 'true');
  await expect(page.locator('.crop')).toHaveCount(2);
  await view(page, 'Map');
  await expect(page.locator('.card h3')).toContainText('Sentinel-2'); // the image, not one target
  await expect(seen).toHaveAttribute('aria-selected', 'true');
  await empty.locator('.name').click(); // the next image stays on the map
  await expect(page.locator('canvas')).toBeVisible();
  await expect(empty).toHaveAttribute('aria-selected', 'true');
  await view(page, 'Gallery');
  await expect(page.locator('.crops')).toContainText('Nothing left to review');
  await page.getByLabel('Show all images').click();
  await expect(page.locator('.crop')).toHaveCount(2);
  await page.click('text=‹ All jobs');
  await expect(page.locator('.crop')).toHaveCount(6);
});

test('the list is closed for more room, and stays closed', async ({ page }) => {
  await start(page, grouped(records()));
  await rows(page).nth(1).locator('.name').click();
  const list = page.getByTitle('Hides the list of jobs and images');
  await list.click();
  await expect(page.locator('.side')).toHaveCount(0);
  await expect(page.locator('.gallery')).toContainText('Week 51'); // what is seen is still said
  await view(page, 'Map');
  await expect(page.locator('.on-map')).toContainText('Week 51');
  expect(await page.evaluate(misfits)).toEqual([]);
  await page.reload();
  await page.click('nav button:has-text("Review")');
  await expect(page.locator('.side')).toHaveCount(0);
  await page.getByTitle('Shows the list of jobs and images').click();
  await expect(rows(page)).toHaveCount(3);
});

test('the gallery leaves for the map and comes back to the whole job', async ({ page }) => {
  await start(page, grouped(records()));
  await rows(page).nth(0).locator('.name').click();
  await page.locator('.crop > input').nth(1).check();
  await view(page, 'Map');
  await expect(page.locator('.card h3')).toBeVisible();
  await view(page, 'Gallery');
  await expect(rows(page).first()).toHaveAttribute('aria-selected', 'true');
  await expect(page.locator('.crop input:checked')).toHaveCount(1);
  // Ticks are never for targets that are out of sight.
  await page.click('text=‹ All jobs');
  await expect(page.locator('.crop')).toHaveCount(6);
  await expect(page.locator('.crop input:checked')).toHaveCount(0);
});

test('a satellite that was asked for does not hide the targets of an image of another', async ({ page }) => {
  const data = grouped(records());
  await start(page, data);
  await page.selectOption('[aria-label=Show]', 'all');
  const [one, other] = [data.images[5], data.images[13]];
  other.satellite = 'S1';
  service.change();
  await page.selectOption('[aria-label=Satellite]', 'S1');
  await expect(page.locator('.crop')).toHaveCount(3);
  await rows(page).nth(2).locator('.name').click();
  await page.click(`.side button[title="${one.name}"]`);
  await expect(page.locator('.crop')).toHaveCount(3);
});

test('next on the map stays in the job', async ({ page }) => {
  await start(page, grouped(records()));
  await rows(page).nth(0).locator('.name').click();
  await page.keyboard.press('m');
  await expect(page.locator('.card dl')).toBeVisible();
  const asked = [];
  page.on('request', (request) => { const id = request.url().match(/\/targets\/(image\d+)-\d$/); if (id) asked.push(id[1]); });
  for (let i = 0; i < 4; i++) { await page.keyboard.press('n'); await page.waitForTimeout(100); }
  expect(new Set(asked)).toEqual(new Set(['image13']));
});

test('a job that is deleted or an image that moves does not leave Review empty', async ({ page }) => {
  await start(page, grouped(records()));
  await rows(page).nth(0).locator('.name').click();
  await page.click(`.side button[title="${service.data.images[13].name}"]`);
  service.data.images[13].group_id = 'g2';
  service.change();
  await expect(page.locator('.side h3')).toHaveText('Week 51'); // it follows the image
  service.data.groups = service.data.groups.filter((g) => g.id !== 'g2');
  service.data.images.forEach((i) => { if (i.group_id === 'g2') i.group_id = null; });
  service.change();
  await expect(page.locator('.side h3')).toHaveText('Not in a job');
});

test('a job that goes on shows its new images, and raises no alert where they are seen', async ({ page }) => {
  const data = working(records());
  await start(page, data);
  await expect(rows(page).first()).toContainText('2 new');
  await expect(page.locator('.alert')).toBeVisible();
  await rows(page).first().locator('.name').click();
  await expect(page.locator('.side .progress')).toContainText('3 images under way');
  await expect(page.locator('.side .item .new')).toHaveCount(2);
  await expect.poll(() => service.asked).toContain('POST workflows/m0/seen');
  await expect(page.locator('.alert')).toHaveCount(0);
  for (const item of data.items) item.seen = true;

  // Opening one takes its mark away, and only its own.
  await page.click('button:text-is("2 new results")');
  await expect(page.locator('.side .item .new')).toHaveCount(1);
  await page.click('nav button:has-text("Home")');
  await page.click('nav button:has-text("Review")');
  await expect(page.locator('.side .item .new')).toHaveCount(1);

  // Another image comes in. What is on the screen stays.
  const chosen = await page.locator('.side .item[aria-selected=true] .name').getAttribute('title');
  data.images[13].group_id = 'm0';
  data.items.push({ ...data.items[3], key: 'later', image_id: 'image13', seen: false });
  Object.assign(data.workflows[0].counts, { unseen: 1, unseen_targets: 3 });
  service.change();
  await expect(page.locator('.side .item .new')).toHaveCount(2);
  await expect(page.locator('.side .item[aria-selected=true] .name')).toHaveAttribute('title', chosen);
  await expect(page.locator('.alert')).toHaveCount(0);
  expect(service.asked.filter((a) => a.endsWith('/seen'))).toHaveLength(2);
});

test('the insights of a job take in its new images, and keep what is shown meanwhile', async ({ page }) => {
  const data = working(records());
  for (const image of data.images) image.to_review = 0;
  await start(page, data);
  await rows(page).first().locator('.name').click();
  await page.click('nav button:has-text("Insights")');
  const asked = () => service.asked.filter((a) => a.startsWith('POST insights')).map((a) => JSON.parse(a.slice(14)).image_ids);
  await expect.poll(() => asked().at(-1)).toEqual(['image5', 'image6']);
  await expect(page.locator('.finding').first()).toBeVisible();
  await page.click('.topics >> text="Lanes"');
  let gone = false;
  await page.exposeFunction('wentAway', () => { gone = true; });
  await page.evaluate(() => new MutationObserver(() => { if (!document.querySelector('.topics')) window.wentAway(); }).observe(document.body, { childList: true, subtree: true }));

  // An older image comes first in the area, and another one still waits for its review.
  data.images[4].group_id = 'm0'; data.images[4].state = 'reviewed';
  data.images[13].group_id = 'm0'; data.images[13].to_review = 3;
  service.change();
  await expect.poll(() => asked().at(-1)).toEqual(['image4', 'image5', 'image6', 'image13']);
  await expect(page.locator('.left-out')).toContainText('3 targets in 1 image');
  await expect(page.locator('.topics >> text="Lanes"')).toHaveAttribute('aria-pressed', 'true');
  expect(gone).toBe(false);
  await page.click('.left-out button');
  await expect(page.locator('.side h3')).toHaveText('Fujairah anchorage, daily');
});

test('a job without results says so in the insights, and not the numbers of another', async ({ page }) => {
  const data = working(records());
  await start(page, data);
  await page.click('.side button[title^="Images from"]');
  await page.click('nav button:has-text("Insights")');
  await expect(page.getByLabel('Area').locator('option:checked')).toHaveText('Images from the ground station');
  await expect(page.locator('.known')).toContainText('review the targets');
  expect(service.asked.filter((a) => a.startsWith('POST insights'))).toEqual([]);
});

const crops = (page) => page.locator('.crop');
const title = (i) => `.side button[title="${service.data.images[i].name}"]`;

test('a removed image leaves its job open, with all its images', async ({ page }) => {
  await start(page, grouped(records()));
  await rows(page).nth(1).locator('.name').click();
  const name = await page.locator('.side h3').innerText();
  const gone = await rows(page).nth(1).locator('.name').getAttribute('title');
  await rows(page).nth(1).locator('.name').click();
  service.data.images = service.data.images.filter((i) => i.name !== gone);
  service.change();
  await expect(rows(page).first()).toHaveAttribute('aria-selected', 'true');
  await expect(page.locator('.side h3')).toHaveText(name);
  await expect(page.getByLabel('Satellite')).toBeVisible();
});

test('the gallery has the library beside it, and the online search the map', async ({ page }) => {
  const data = records();
  data.online = true;
  data.images = data.images.slice(5, 6);
  await start(page, data);
  await page.click('text=Search online');
  await expect(page.locator('.search')).toBeVisible();
  await page.click('text=From a file');
  await page.click('button:text-is("Search")');
  await page.locator('.search .item .name').first().click();
  await expect(page.getByLabel('Only the chosen image')).toBeVisible(); // it brings the other outlines back
  await view(page, 'Gallery');
  await expect(page.locator('.search')).toHaveCount(0);
  await expect(page.locator('.side h2')).toHaveText('Images');
  await page.click('text=Search online');
  await expect(page.locator('canvas')).toBeVisible();
  await expect(page.locator('.search .item').first()).toBeVisible();
});

test('a press beside the targets of the open image keeps the whole job in the gallery', async ({ page }) => {
  await start(page, grouped(records()));
  await rows(page).first().locator('.name').click();
  await expect(crops(page)).toHaveCount(2);
  await page.keyboard.press('m');
  await expect(page.locator('.card')).toContainText('Confidence');
  await page.getByText('Entire image').click();
  const { x, y, width, height } = await page.locator('canvas').boundingBox();
  await expect(async () => {
    await page.mouse.click(x + width * 0.5, y + height * 0.85);
    await expect(page.locator('.card h3')).toBeVisible({ timeout: 500 }); // the card of the image
  }).toPass();
  await page.keyboard.press('m');
  await expect(crops(page)).toHaveCount(2);
  await expect(page.getByLabel('Show all images')).toHaveCount(0);
});

test('Enter looks closer after an image was chosen in the list', async ({ page }) => {
  await start(page, grouped(records()));
  await rows(page).first().locator('.name').click();
  await page.click(title(13));
  await page.keyboard.press('ArrowRight');
  await page.keyboard.press('Enter');
  await expect(page.locator('dialog.look')).toBeVisible();
});

test('each job keeps the marks of its new images, and failed ones are told', async ({ page }) => {
  const data = working(records());
  data.workflows[0].counts.unseen = 3;
  await start(page, data);
  await rows(page).first().locator('.name').click();
  await expect(page.locator('.side .item .new')).toHaveCount(2);
  await expect(page.locator('#toast')).toContainText('1 image of this job failed');
  await expect(page.locator('.progress')).toContainText('1 failed');
  for (const item of data.items) item.seen = true;
  data.workflows[0].counts.unseen = 0;
  data.images[13].group_id = 'm1';
  data.items.push({ ...data.items[3], key: 'later', image_id: 'image13', seen: false });
  data.workflows[1].counts = { ...data.workflows[1].counts, unseen: 1 };
  service.change();
  await page.click('text=‹ All jobs');
  await page.click('.side button[title^="Images from"]');
  await expect(page.locator('.side .item .new')).toHaveCount(1);
  await page.click('text=‹ All jobs');
  await rows(page).first().locator('.name').click();
  await expect(page.locator('.side .item .new')).toHaveCount(2);
});

test('a workflow that opens its results by itself leaves the place in Review', async ({ page }) => {
  const data = working(records());
  for (const w of data.workflows) w.counts.unseen = 0;
  await start(page, data);
  await rows(page).first().locator('.name').click();
  await page.click(title(5));
  await page.keyboard.press('ArrowRight');
  const at = () => crops(page).evaluateAll((all) => all.findIndex((c) => c.matches('[aria-current], [aria-selected=true]')));
  expect(await at()).toBe(1);
  data.workflows[2].counts = { ...data.workflows[2].counts, unseen: 1 };
  service.change();
  await expect(page.locator('.results h2')).toHaveText('Strait of Hormuz, December');
  await page.click('nav button:has-text("Review")');
  await expect(page.locator('.side h3')).toHaveText('Fujairah anchorage, daily');
  await expect(rows(page).filter({ has: page.locator(`.name[title="${data.images[5].name}"]`) })).toHaveAttribute('aria-selected', 'true');
  await expect.poll(at).toBe(1);
});

test('undo shows a target of another job in its image', async ({ page }) => {
  const data = grouped(records());
  data.images[5].group_id = 'g1'; data.images[13].group_id = 'g2';
  await start(page, data);
  await page.click('.side button[title^="Fujairah"]');
  await page.click(title(5));
  await page.keyboard.press('m');
  await page.getByLabel('Only the chosen image').click(); // all images of the job
  await page.locator('.card').waitFor();
  await view(page, 'Gallery');
  await crops(page).first().locator('button').click();
  await page.keyboard.press('Escape');
  await page.keyboard.press('d');
  await expect.poll(() => service.asked.some((a) => a.startsWith('PATCH targets'))).toBe(true);
  await page.click('text=‹ All jobs');
  await page.click('.side button[title^="Week 51"]');
  await expect(crops(page).first()).toBeVisible();
  await page.keyboard.press('m');
  await expect(page.locator('.card')).toContainText('Confidence');
  await page.keyboard.press('u');
  await expect(page.locator('.side h3')).toContainText('Fujairah');
  await expect(page.locator('.card')).toContainText('Confidence');
});

test('images that are added in an open job go into it', async ({ page }) => {
  await start(page, grouped(records()));
  await page.click('.side button[title^="Week 51"]');
  await page.click('.side >> text=Add');
  await expect(page.locator('dialog')).toContainText('They go into the job Week 51.');
  expect(await page.evaluate(misfits)).toEqual([]);
  await page.click('text=Choose files');
  await expect.poll(() => service.asked).toContain('PUT images/group {"image_ids":["image7"],"group":{"id":"g2"}}');
});

test('the insights stay at their place and their colours while a job goes on, and with all jobs', async ({ page }) => {
  const data = working(records());
  for (const image of data.images) image.to_review = 0;
  await start(page, data);
  await page.click('nav button:has-text("Insights")');
  const before = await page.getByLabel('Area').locator('option:checked').innerText();
  const colours = page.locator('.stage select');
  await colours.selectOption('occupied');
  const asked = () => service.asked.filter((a) => a.startsWith('POST insights')).length;
  const count = asked();
  data.images[13].state = 'reviewed'; data.images[13].targets += 1;
  service.change();
  await expect.poll(asked).toBeGreaterThanOrEqual(count);
  await expect(colours).toHaveValue('occupied');
  await page.click('.topics >> text="Unusual"');
  await page.locator('.finding, .side').getByRole('button', { name: 'Show', exact: true }).first().click();
  await expect(page.locator('canvas')).toBeVisible();
  await page.click('nav button:has-text("Insights")');
  await expect(page.getByLabel('Area').locator('option:checked')).toHaveText(before);
});

test('the small window over the map is closed, and comes back with an image', async ({ page }) => {
  await start(page, grouped(records()));
  await rows(page).first().locator('.name').click();
  await page.click(title(13));
  await page.keyboard.press('m');
  const card = page.locator('.card');
  await expect(card).toContainText('Confidence');
  await card.getByLabel('Close').click();
  await expect(card).toHaveCount(0); // not the window of the image instead
  await page.click(title(13));
  await expect(card.locator('h3')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(card).toHaveCount(0);
  await page.click(title(14));
  await expect(card.locator('h3')).toBeVisible();
});

test('the images come although the connection fails several times at the start', async ({ page }) => {
  let left = 4; // one more than a single request tries
  await page.route('**/api/images', (route) => (left-- > 0 ? route.abort('connectionfailed') : route.fallback()));
  await start(page, records());
  await expect(rows(page).nth(5)).toBeVisible();
});
