import { rm } from 'node:fs/promises';
import path from 'node:path';
import { expect } from '@playwright/test';
import { MESSAGES } from '@/shared/messages';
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

/**
 * The paper tools of Background on a real scan: a reader picks the colour of the paper, protects a line of print and
 * cleans a margin, reloads the page and finds all three kept, then takes back a stroke and the colour. The pick is
 * saved as a setting of the page and each stroke as the edit of the page.
 */

const TIMEOUT_MS = 120_000;
const PAPER_MARGIN = 0.22;
const PRINT_START = 0.36;
const PRINT_END = 0.45;
const OUTER_MARGIN = 0.75;
const CENTER = 0.5;
const DRAG_STEPS = 8;
// What each tool saves: the pipette the surface of the page, a brush the edit of the page
const PICK_SAVE = '/values/surface';
const STROKE_SAVE = '/edits/background/';
test.use({ viewport: { width: 1440, height: 1050 } });

test('Background keeps the picked tone and both brushes on reload', async ({ page }) => {
  skipWithoutHeron();
  test.setTimeout(TIMEOUT_MS);

  const folder = await writeCleanPageFolder();
  try {
    await openLibrary(page);
    await createBook(page, 'Paper tools');
    await uploadFolder(page, folder, 1);
    const id = openBookId(page);
    await waitForIdleJobs(page, id);
    await markPagesAsText(page);

    for (const stage of ['geometry', 'layout', 'background']) {
      await page.goto(`/books/${id}/stages/${stage}`);
      await expect(page.getByTestId('strip-page')).toHaveCount(1);
      await runPages(page);
      await waitForIdleJobs(page, id);
    }

    const tools = page.getByTestId('paper-tools');
    const layer = page.getByTestId('editor-layer');
    const sample = page.getByTestId('paper-sample');

    const settle = async () => {
      await expect(page.getByTestId('editor-busy')).toHaveCount(0);
      await waitForIdleJobs(page, id);
      await expect(page.getByTestId('viewer-canvas')).toHaveAttribute('data-state', 'ready');
    };

    const paint = async (name: string, saves: string, offset: number, end?: number) => {
      await settle();
      const button = tools.getByRole('button', { name, exact: true });
      await button.click();
      await expect(button).toHaveAttribute('aria-pressed', 'true');

      const box = await layer.boundingBox();
      if (!box) throw new Error('No paper canvas');
      const saved = page.waitForResponse(
        (response) => response.request().method() === 'PUT' && response.url().includes(saves),
      );

      const y = box.y + box.height * CENTER;
      await page.mouse.move(box.x + box.width * offset, y);
      await page.mouse.down();
      if (end !== undefined)
        await page.mouse.move(box.x + box.width * end, y, { steps: DRAG_STEPS });
      await page.mouse.up();

      expect((await saved).ok()).toBe(true);
      await settle();
    };

    await paint(MESSAGES.editors.paper.sample, PICK_SAVE, PAPER_MARGIN);
    await expect(sample).toBeVisible();
    await paint(MESSAGES.editors.paper.protect, STROKE_SAVE, PRINT_START, PRINT_END);
    await paint(MESSAGES.editors.paper.clear, STROKE_SAVE, OUTER_MARGIN);

    const undo = tools.getByRole('button', { name: MESSAGES.editors.paper.undo(2) });
    await expect(undo).toBeVisible();
    await page.reload();
    await expect(sample).toBeVisible();
    await expect(undo).toBeVisible();
    await settle();

    await tools.scrollIntoViewIfNeeded();
    await snap(page, 'paper-tools');

    await undo.click();
    await expect(tools.getByRole('button', { name: MESSAGES.editors.paper.undo(1) })).toBeVisible();
    await settle();

    await tools.getByRole('button', { name: MESSAGES.editors.paper.reset }).click();
    await expect(sample).toHaveCount(0);
    await settle();
  } finally {
    await rm(path.dirname(folder), { recursive: true, force: true });
  }
});
