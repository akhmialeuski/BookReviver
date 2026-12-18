import { existsSync } from 'node:fs';
import { copyFile, mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { expect } from '@playwright/test';
import {
  createBook,
  markPagesAsText,
  openBookId,
  openLibrary,
  snap,
  uploadFolder,
  waitForIdleJobs,
} from './support/account';
import { test } from './support/fixtures';
import { runPages } from './support/page-work';

const root = path.resolve(process.cwd(), '..');
const TIMEOUT_MS = 120_000;
test.use({ viewport: { width: 1440, height: 1050 } });

test('Grid shows the read-only sheet and reserved block after Geometry', async ({ page }) => {
  test.skip(
    !existsSync(path.join(root, 'data/models/heron.onnx')),
    'Needs the pinned Heron graph.',
  );
  test.setTimeout(TIMEOUT_MS);
  const folder = await mkdtemp(path.join(tmpdir(), 'bookreviver-guides-'));
  try {
    await copyFile(
      path.join(root, 'tests/harness/data/book_clean_page.jpg'),
      path.join(folder, 'page.jpg'),
    );
    await openLibrary(page);
    await createBook(page, 'Page guides');
    await uploadFolder(page, folder, 1);
    const id = openBookId(page);
    await waitForIdleJobs(page, id);
    await markPagesAsText(page);
    const toggle = page.getByTestId('canvas-grid-toggle');
    const guides = page.getByTestId('sheet-guides');
    for (const stage of ['geometry', 'layout', 'background', 'cleanup']) {
      await page.goto(`/books/${id}/stages/${stage}`);
      await expect(page.getByTestId('strip-page')).toHaveCount(1);
      await runPages(page);
      await waitForIdleJobs(page, id);
      if (stage === 'geometry') continue;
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
  } finally {
    await rm(folder, { recursive: true, force: true });
  }
});
