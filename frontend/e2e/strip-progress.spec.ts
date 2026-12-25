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
import { STEP_TITLES } from './support/steps';

/**
 * The strip of a step opened while a run changes the book. The run asks for the rows again more often than one slow
 * read takes, so a refresh that cancelled the read in flight would leave the strip blank until the run ends. The
 * scenario slows the reads of the whole strip down and checks that the first one is drawn and that later ones follow.
 */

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
    const deskew = page.getByTestId('bar-step').filter({ hasText: STEP_TITLES.deskew });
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

    const tiles = page.getByTestId('strip-page');
    const thumbs = tiles.locator('img');
    const drawn = () =>
      thumbs.evaluateAll(
        (images) => images.filter((image) => (image as HTMLImageElement).naturalWidth > 0).length,
      );
    await expect.poll(drawn).toBeGreaterThan(0);
    await expect(chip).toHaveAttribute('data-busy', 'true');
    expect(completed).toBe(1);

    // Perspective leaves these flat sheets as they were, so Deskew reads the same pictures all run long. A later read
    // shows itself by the state of a page the run has finished, which turns from not processed to up to date
    const firstTiles = await tiles.allTextContents();
    const firstDrawn = await drawn();

    release();
    await expect.poll(() => completed).toBeGreaterThan(1);

    await expect
      .poll(() => tiles.allTextContents(), { timeout: RUN_TIMEOUT_MS })
      .not.toEqual(firstTiles);
    await expect(thumbs).toHaveCount(firstTiles.length);
    await expect.poll(drawn).toBeGreaterThanOrEqual(firstDrawn);
    await expect(chip).toHaveAttribute('data-busy', 'true');
    await snap(page, 'deskew-during-run');

    await expect(chip).toHaveAttribute('data-busy', 'false', { timeout: RUN_TIMEOUT_MS });
    await expect.poll(() => completed + failed === started).toBe(true);
    await info.attach('Deskew reads', {
      body: JSON.stringify({ started, completed, failed }),
      contentType: 'application/json',
    });
    expect(failed).toBe(0);
  } finally {
    await page.unrouteAll({ behavior: 'ignoreErrors' });
    await rm(path.dirname(folder), { recursive: true, force: true });
  }
});
