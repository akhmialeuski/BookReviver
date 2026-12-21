import { rm } from 'node:fs/promises';
import path from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';
import { expect, type Request } from '@playwright/test';
import {
  createBook,
  markPagesAsText,
  openBookId,
  openLibrary,
  snap,
  stepIdsOf,
  uploadFolder,
  waitForIdleJobs,
  writeScaledSheetsFolder,
} from './support/account';
import { test } from './support/fixtures';

// Exceed the burst interval so book changes arrive while a row request is in flight.
const SLOW_READ_MS = 1000;
const BOOK_LENGTH = 24;
const RUN_TIMEOUT_MS = 180_000;
const ORIGINAL_SCALE = 1;

test('Deskew displays the first slow read and refreshes during a Geometry run', async ({
  page,
}, info) => {
  test.setTimeout(RUN_TIMEOUT_MS);
  const folder = await writeScaledSheetsFolder(
    Array.from({ length: BOOK_LENGTH }, () => ORIGINAL_SCALE),
  );
  try {
    await openLibrary(page);
    await createBook(page, 'Slow strip during Geometry');
    await uploadFolder(page, folder, BOOK_LENGTH);
    const book = openBookId(page);
    await waitForIdleJobs(page, book);
    await markPagesAsText(page);
    await page.goto(`/books/${book}/stages/geometry`);
    const chip = page.getByTestId('activity-chip');
    const deskew = page.getByTestId('bar-step').filter({ hasText: 'Deskew' });
    await expect(deskew).toBeVisible();
    await waitForIdleJobs(page, book);
    const [step] = await stepIdsOf(page, 'geometry', 'geometry.deskew');
    expect(step).toBeTruthy();
    // The editor separately asks for a single page. Delay only the whole strip.
    const matches = (url: URL) =>
      url.pathname.endsWith('/stages/geometry/pages') &&
      url.searchParams.get('step') === step &&
      Number(url.searchParams.get('size')) >= BOOK_LENGTH;
    const tracked = (request: Request) => matches(new URL(request.url()));
    // Block subsequent responses until the first response alone has drawn the page.
    let release!: () => void;
    const displayed = new Promise<void>((resolve) => {
      release = resolve;
    });
    let started = 0;
    let completed = 0;
    let failed = 0;
    page.on('requestfinished', (request) => {
      if (tracked(request)) completed++;
    });
    page.on('requestfailed', (request) => {
      if (tracked(request)) failed++;
    });
    await page.route(matches, async (route) => {
      const first = ++started === 1;
      const response = await route.fetch();
      expect(response.ok()).toBe(true);
      if (!first) await displayed;
      await delay(SLOW_READ_MS);
      await route.fulfill({ response });
    });
    await page.getByTestId('run-menu').click();
    await page.getByTestId('run-pages-all').click();
    await page.keyboard.press('Escape');
    await page.getByTestId('run-start').click();
    await expect(chip).toHaveAttribute('data-busy', 'true');
    await deskew.click();
    await expect.poll(() => completed).toBeGreaterThan(0);
    await expect(page.getByTestId('viewer-canvas')).toHaveAttribute('data-state', 'ready');
    const thumb = page.getByTestId('strip-page').first().locator('img');
    await expect
      .poll(() => thumb.evaluate((image) => (image as HTMLImageElement).naturalWidth))
      .toBeGreaterThan(0);
    await expect(chip).toHaveAttribute('data-busy', 'true');
    expect(completed).toBe(1);
    release();
    await expect.poll(() => completed).toBeGreaterThan(1);
    await expect(chip).toHaveAttribute('data-busy', 'true');
    await snap(page, 'deskew-during-run');
    await expect(chip).toHaveAttribute('data-busy', 'false', { timeout: RUN_TIMEOUT_MS });
    await expect.poll(() => completed + failed === started).toBe(true);
    const report = JSON.stringify({ started, completed, failed });
    console.log(report);
    await info.attach('Deskew reads', { body: report, contentType: 'application/json' });
    expect(failed).toBe(0);
  } finally {
    await rm(path.dirname(folder), { recursive: true, force: true });
  }
});
