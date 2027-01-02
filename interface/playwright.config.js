import { defineConfig } from '@playwright/test';

export default defineConfig({
  testDir: 'tests',
  forbidOnly: true,
  expect: { timeout: 15_000 }, // the maps of another test, drawn without a graphics card, can take the processor for seconds
  use: {
    launchOptions: process.env.CHROMIUM ? { executablePath: process.env.CHROMIUM } : {},
  },
});
