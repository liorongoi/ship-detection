import { defineConfig } from '@playwright/test';

export default defineConfig({
  testDir: 'tests',
  forbidOnly: true,
  // GitHub's machine has two cores and no graphics card. While one test draws the map at 4K, the
  // test beside it is up to six times slower. What is right at once still passes at once.
  timeout: 120_000,
  expect: { timeout: 15_000 },
  use: {
    launchOptions: process.env.CHROMIUM ? { executablePath: process.env.CHROMIUM } : {},
  },
});
