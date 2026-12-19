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

test('a reader corrects a block label and the reading order on a real scan', async ({ page }) => {
  test.skip(
    !existsSync(path.join(root, 'data/models/heron.onnx')),
    'Needs the pinned Heron graph.',
  );
  test.setTimeout(TIMEOUT_MS);

  const folder = await mkdtemp(path.join(tmpdir(), 'bookreviver-layout-'));
  try {
    await copyFile(
      path.join(root, 'tests/harness/data/book_clean_page.jpg'),
      path.join(folder, 'page.jpg'),
    );

    await openLibrary(page);
    await createBook(page, 'Reading order');
    await uploadFolder(page, folder, 1);
    await markPagesAsText(page);

    const id = openBookId(page);
    await page.goto(`/books/${id}/stages/layout`);
    await expect(page.getByTestId('strip-page')).toHaveCount(1);
    await runPages(page);

    const order = page.getByRole('combobox', { name: 'Reading order', exact: true });
    const type = page.getByRole('combobox', { name: 'Block type', exact: true });
    const settled = async () => {
      await expect(page.getByTestId('editor-busy')).toHaveCount(0);
      await waitForIdleJobs(page, id);
      await expect(page.getByTestId('viewer-canvas')).toHaveAttribute('data-state', 'ready');
    };

    await expect(page.getByTestId('layout-toolbar')).toBeVisible();
    await settled();
    await expect(order).toContainText('Footnote');
    await snap(page, 'layout-automatic');
    const pins = page.getByRole('combobox', { name: 'Pinned blocks', exact: true });
    const others = page.getByRole('combobox', { name: 'Pin another block', exact: true });
    const originalCount = await order.locator('option').count();
    await order.selectOption('0');
    await page.getByRole('button', { name: 'Pin block', exact: true }).click();
    await expect(pins).toBeVisible();
    await settled();
    await pins.selectOption('0');
    await type.selectOption('page_number');
    await expect(pins).toContainText('Page number');
    await settled();
    await page.reload();
    await expect(pins).toContainText('Page number');
    await settled();
    await expect(others.locator('option')).toHaveCount(originalCount);
    await others.selectOption('1');
    await expect(pins.locator('option')).toHaveCount(3);
    await settled();
    await snap(page, 'layout-pinned');
    const release = page.getByRole('button', { name: 'Release block for automatic detection' });
    await pins.selectOption('1');
    await release.click();
    await settled();
    await pins.selectOption('0');
    await release.click();
    await expect(order).toBeVisible();
    await settled();
    await expect(order.locator('option')).toHaveCount(originalCount);

    await order.selectOption('0');
    await type.selectOption('page_number');
    await expect(page.getByTestId('bar-step').first()).toHaveAttribute('data-state', 'by-hand');
    await settled();

    await page.getByRole('button', { name: 'Read later' }).click();
    await expect(order.locator('option').nth(2)).toHaveText('2. Page number');
    await settled();

    await page.reload();
    await expect(order.locator('option').nth(2)).toHaveText('2. Page number');

    await order.selectOption('1');
    await settled();
    await snap(page, 'layout-corrected');

    await page.getByTestId('canvas-auto').click();
    await expect(order.locator('option').nth(2)).not.toHaveText('2. Page number');
  } finally {
    await rm(folder, { recursive: true, force: true });
  }
});
