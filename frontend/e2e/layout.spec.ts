import { expect, type Page } from '@playwright/test';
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
test.use({ viewport: { width: 1440, height: 1050 } });

/** Wait until the editor, the jobs of the book and the image of the page have all settled. */
async function settle(page: Page, id: string): Promise<void> {
  await expect(page.getByTestId('editor-busy')).toHaveCount(0);
  await waitForIdleJobs(page, id);
  await expect(page.getByTestId('viewer-canvas')).toHaveAttribute('data-state', 'ready');
}

test('a reader corrects a block label and the reading order on a real scan', async ({ page }) => {
  skipWithoutHeron();
  test.setTimeout(TIMEOUT_MS);

  const folder = await writeCleanPageFolder();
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
  const settled = () => settle(page, id);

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
});

test('a reader finds the blocks of a real scan without a neural model and pins one', async ({
  page,
}) => {
  test.setTimeout(TIMEOUT_MS);

  const folder = await writeCleanPageFolder();
  await openLibrary(page);
  await createBook(page, 'Classical layout');
  await uploadFolder(page, folder, 1);
  await markPagesAsText(page);

  const id = openBookId(page);
  await page.goto(`/books/${id}/stages/layout`);
  await expect(page.getByTestId('strip-page')).toHaveCount(1);

  await page.getByTestId('bar-step').first().click();
  const method = page
    .getByTestId('panel-settings')
    .locator('button[aria-haspopup="listbox"]')
    .first();
  await expect(method).toHaveText('Docling Heron');
  await expect(page.getByText('Without it, choose the classical method.')).toBeVisible();

  await method.click();
  await page.getByRole('option', { name: 'Classical', exact: true }).click();
  await expect(page.getByRole('slider', { name: 'Minimum model confidence' })).toHaveCount(0);
  await page.getByTestId('recipe-save').click();
  await expect(page.getByTestId('recipe-save-bar')).toHaveCount(0);

  await runPages(page);
  const order = page.getByRole('combobox', { name: 'Reading order', exact: true });
  await expect(page.getByTestId('layout-toolbar')).toBeVisible();
  await settle(page, id);
  await expect(order).toContainText('Footnote');

  await order.selectOption('0');
  await page.getByRole('button', { name: 'Pin block', exact: true }).click();
  await expect(page.getByRole('combobox', { name: 'Pinned blocks', exact: true })).toBeVisible();
  await settle(page, id);
  await snap(page, 'layout-classical');
});
