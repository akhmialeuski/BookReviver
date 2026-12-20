import { expect } from '@playwright/test';
import {
  createBook,
  markPagesAsText,
  openBookId,
  openLibrary,
  skipWithoutHeron,
  snap,
  uploadFolder,
  waitForIdleJobs,
  writeCleanPageFolder,
} from './support/account';
import { test } from './support/fixtures';
import { runPages } from './support/page-work';

const TIMEOUT_MS = 120_000;
// The stages after Geometry, whose results stand on the sheet Geometry gave the page
const DOWNSTREAM_STAGES = ['layout', 'background', 'cleanup'] as const;
test.use({ viewport: { width: 1440, height: 1050 } });

test('Grid shows the read-only sheet and reserved block after Geometry', async ({ page }) => {
  skipWithoutHeron();
  test.setTimeout(TIMEOUT_MS);

  const folder = await writeCleanPageFolder();
  await openLibrary(page);
  await createBook(page, 'Page guides');
  await uploadFolder(page, folder, 1);

  const id = openBookId(page);
  await waitForIdleJobs(page, id);
  await markPagesAsText(page);

  await page.goto(`/books/${id}/stages/geometry`);
  await expect(page.getByTestId('strip-page')).toHaveCount(1);
  await runPages(page);
  await waitForIdleJobs(page, id);

  const toggle = page.getByTestId('canvas-grid-toggle');
  const guides = page.getByTestId('sheet-guides');

  for (const stage of DOWNSTREAM_STAGES) {
    await page.goto(`/books/${id}/stages/${stage}`);
    await expect(page.getByTestId('strip-page')).toHaveCount(1);
    await runPages(page);
    await waitForIdleJobs(page, id);
    await expect(page.getByTestId('viewer-canvas')).toHaveAttribute('data-state', 'ready');

    await expect(guides).toHaveCount(0);
    await toggle.click();
    await expect(guides).toHaveCSS('pointer-events', 'none');

    for (const frame of ['sheet-outline', 'block-outline']) {
      const outline = guides.getByTestId(frame);
      await expect(outline).toBeVisible();
      await expect(outline).toHaveCSS('pointer-events', 'none');
    }

    await snap(page, `guides-${stage}`);
    await page.keyboard.press('g');
    await expect(guides).toHaveCount(0);
  }
});
