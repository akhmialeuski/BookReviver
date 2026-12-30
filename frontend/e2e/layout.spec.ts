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
import { textOf } from './support/texts';

const TIMEOUT_MS = 120_000;
// The page number, second in the reading order once it is moved later
const PAGE_NUMBER_SECOND = MESSAGES.editors.regions.numbered(
  2,
  textOf(MESSAGES.editors.regions.blockNames, 'page_number'),
);
test.use({ viewport: { width: 1440, height: 1050 } });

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

  const order = page.getByRole('combobox', {
    name: MESSAGES.editors.regions.readingOrder,
    exact: true,
  });
  const type = page.getByRole('combobox', {
    name: MESSAGES.editors.regions.blockType,
    exact: true,
  });

  const settled = async () => {
    await expect(page.getByTestId('editor-busy')).toHaveCount(0);
    await waitForIdleJobs(page, id);
    await expect(page.getByTestId('viewer-canvas')).toHaveAttribute('data-state', 'ready');
  };

  await expect(page.getByTestId('layout-toolbar')).toBeVisible();
  await settled();
  await expect(order).toContainText(textOf(MESSAGES.editors.regions.blockNames, 'footnote'));
  await snap(page, 'layout-automatic');

  const pins = page.getByRole('combobox', { name: MESSAGES.editors.regions.pinned, exact: true });
  const others = page.getByRole('combobox', {
    name: MESSAGES.editors.regions.pinMore,
    exact: true,
  });
  const originalCount = await order.locator('option').count();

  await order.selectOption('0');
  await page.getByRole('button', { name: MESSAGES.editors.regions.pinBlock, exact: true }).click();
  await expect(pins).toBeVisible();
  await settled();

  await pins.selectOption('0');
  await type.selectOption('page_number');
  await expect(pins).toContainText(textOf(MESSAGES.editors.regions.blockNames, 'page_number'));
  await settled();

  await page.reload();
  await expect(pins).toContainText(textOf(MESSAGES.editors.regions.blockNames, 'page_number'));
  await settled();

  await expect(others.locator('option')).toHaveCount(originalCount);
  await others.selectOption('1');
  await expect(pins.locator('option')).toHaveCount(3);
  await settled();
  await snap(page, 'layout-pinned');

  const release = page.getByRole('button', { name: MESSAGES.editors.regions.unpin });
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

  await page.getByRole('button', { name: MESSAGES.editors.regions.later }).click();
  await expect(order.locator('option').nth(2)).toHaveText(PAGE_NUMBER_SECOND);
  await settled();

  await page.reload();
  await expect(order.locator('option').nth(2)).toHaveText(PAGE_NUMBER_SECOND);

  await order.selectOption('1');
  await settled();
  await snap(page, 'layout-corrected');

  await page.getByTestId('canvas-auto').click();
  await expect(order.locator('option').nth(2)).not.toHaveText(PAGE_NUMBER_SECOND);
});
