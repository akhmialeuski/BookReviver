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
const PAPER_MARGIN = 0.22;
const PRINT_START = 0.36;
const PRINT_END = 0.45;
const OUTER_MARGIN = 0.75;
const CENTER = 0.5;
const DRAG_STEPS = 8;
test.use({ viewport: { width: 1440, height: 1050 } });

test('Background keeps the picked tone and both brushes on reload', async ({ page }) => {
  test.skip(
    !existsSync(path.join(root, 'data/models/heron.onnx')),
    'Needs the pinned Heron graph.',
  );
  test.setTimeout(TIMEOUT_MS);
  const folder = await mkdtemp(path.join(tmpdir(), 'bookreviver-paper-'));
  try {
    await copyFile(
      path.join(root, 'tests/harness/data/book_clean_page.jpg'),
      path.join(folder, 'page.jpg'),
    );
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
    const point = page.getByTestId('paper-sample');
    const settle = async () => {
      await expect(page.getByTestId('editor-busy')).toHaveCount(0);
      await waitForIdleJobs(page, id);
      await expect(page.getByTestId('viewer-canvas')).toHaveAttribute('data-state', 'ready');
    };
    const paint = async (name: string, offset: number, end?: number) => {
      await settle();
      const button = tools.getByRole('button', { name, exact: true });
      await button.click();
      await expect(button).toHaveAttribute('aria-pressed', 'true');
      const box = await layer.boundingBox();
      if (!box) throw new Error('No paper canvas');
      const saved = page.waitForResponse(
        (response) =>
          response.request().method() === 'PUT' && response.url().includes('/edits/background/'),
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
    await paint('Pick paper colour', PAPER_MARGIN);
    await expect(point).toBeVisible();
    await paint('Protect ink', PRINT_START, PRINT_END);
    await paint('Clean stain', OUTER_MARGIN);
    const undo = tools.getByRole('button', { name: 'Undo stroke (2)' });
    await expect(undo).toBeVisible();
    await page.reload();
    await expect(point).toBeVisible();
    await expect(undo).toBeVisible();
    await settle();
    await tools.scrollIntoViewIfNeeded();
    await snap(page, 'paper-tools');
    await undo.click();
    await expect(tools.getByRole('button', { name: 'Undo stroke (1)' })).toBeVisible();
    await settle();
    await tools.getByRole('button', { name: 'Use recipe colour' }).click();
    await expect(point).toHaveCount(0);
    await settle();
  } finally {
    await rm(folder, { recursive: true, force: true });
  }
});
