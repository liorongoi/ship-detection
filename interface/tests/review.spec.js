// Review: the jobs and images on the left, the gallery and the map beside them, and jobs that go on by themselves.
import { expect, test } from '@playwright/test';
import { misfits } from './misfits.js';
import { grouped, missions, records, serve } from './service.js';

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
  const data = missions(records());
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
  const data = missions(records());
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
  await page.click('.left-out >> text=Review');
  await expect(page.locator('.side h3')).toHaveText('Fujairah anchorage, daily');
});

test('a job without results says so in the insights, and not the numbers of another', async ({ page }) => {
  const data = missions(records());
  await start(page, data);
  await page.click('.side button[title^="Images from"]');
  await page.click('nav button:has-text("Insights")');
  await expect(page.getByLabel('Area').locator('option:checked')).toHaveText('Images from the ground station');
  await expect(page.locator('.known')).toContainText('review the targets');
  expect(service.asked.filter((a) => a.startsWith('POST insights'))).toEqual([]);
});
