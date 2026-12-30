import { rm } from 'node:fs/promises';
import path from 'node:path';
import { expect } from '@playwright/test';
import { MESSAGES } from '@/shared/messages';
import { createBook, openLibrary, uploadFolder, writePagesFolder } from './support/account';
import { test } from './support/fixtures';

/**
 * Reading a book in the viewer: open it from the header of the book, turn pages with the buttons, the keys, the slider and
 * the go-to field, show a spread, and come back to the same view by reloading the address.
 */

const PAGES = 6;

test('a reader turns the pages of a book in the viewer', async ({ page }) => {
  const folder = await writePagesFolder(PAGES);
  const canvas = page.getByTestId('viewer-canvas');
  const caption = page.getByTestId('viewer-caption');

  await test.step('upload six pages into a new book', async () => {
    await openLibrary(page);
    await createBook(page, 'A book to read');
    await uploadFolder(page, folder, PAGES);
  });

  await test.step('open the viewer on the first page', async () => {
    await page.getByRole('link', { name: MESSAGES.workspace.header.read }).click();
    await expect(page).toHaveURL(/\/books\/[^/]+\/viewer$/);
    await expect(canvas).toHaveAttribute('data-state', 'ready');
    await expect(caption).toContainText(MESSAGES.viewer.caption('', 1, PAGES));
    await expect(page.getByTestId('page-panel').getByRole('button')).toHaveCount(PAGES);
  });

  await test.step('turn pages with the buttons and the keys', async () => {
    await page.getByRole('button', { name: MESSAGES.viewer.toolbar.next }).click();
    await expect(caption).toContainText(MESSAGES.viewer.caption('', 2, PAGES));
    await expect(page).toHaveURL(/viewer\?page=/);
    await expect(canvas).toHaveAttribute('data-state', 'ready');

    await page.keyboard.press('ArrowRight');
    await expect(caption).toContainText(MESSAGES.viewer.caption('', 3, PAGES));
    await page.keyboard.press('ArrowLeft');
    await expect(caption).toContainText(MESSAGES.viewer.caption('', 2, PAGES));
    await page.keyboard.press('End');
    await expect(caption).toContainText(MESSAGES.viewer.caption('', 6, PAGES));
    await expect(page.getByRole('button', { name: MESSAGES.viewer.toolbar.next })).toBeDisabled();
    await page.keyboard.press('Home');
    await expect(caption).toContainText(MESSAGES.viewer.caption('', 1, PAGES));
    await expect(
      page.getByRole('button', { name: MESSAGES.viewer.toolbar.previous }),
    ).toBeDisabled();
  });

  await test.step('go to a position with the field and the slider', async () => {
    await page.getByLabel(MESSAGES.viewer.toolbar.goTo).fill('4');
    await page
      .getByRole('button', { name: MESSAGES.viewer.toolbar.goToSubmit, exact: true })
      .click();
    await expect(caption).toContainText(MESSAGES.viewer.caption('', 4, PAGES));

    await page.getByTestId('page-slider').focus();
    await page.keyboard.press('ArrowLeft');
    await page.keyboard.press('ArrowLeft');
    await expect(caption).toContainText(MESSAGES.viewer.caption('', 2, PAGES));
    await expect(canvas).toHaveAttribute('data-state', 'ready');
  });

  await test.step('open a page from the panel and collapse the panel', async () => {
    await page.getByTestId('page-panel').getByRole('button').nth(4).click();
    await expect(caption).toContainText(MESSAGES.viewer.caption('', 5, PAGES));
    await expect(page.getByTestId('page-panel').getByRole('button').nth(4)).toHaveAttribute(
      'aria-current',
      'page',
    );

    await page.getByRole('button', { name: MESSAGES.viewer.toolbar.hidePanel }).click();
    await expect(page.getByTestId('page-panel')).toHaveCount(0);
    await page.getByRole('button', { name: MESSAGES.viewer.toolbar.showPanel }).click();
    await expect(page.getByTestId('page-panel')).toBeVisible();
  });

  await test.step('fit the page, fit the width and zoom', async () => {
    await page.getByRole('button', { name: MESSAGES.viewer.toolbar.fitWidth }).click();
    await expect(
      page.getByRole('button', { name: MESSAGES.viewer.toolbar.fitWidth }),
    ).toHaveAttribute('aria-pressed', 'true');
    await page.getByRole('button', { name: MESSAGES.viewer.toolbar.zoomIn }).click();
    await page.getByRole('button', { name: MESSAGES.viewer.toolbar.zoomOut }).click();
    await page.getByRole('button', { name: MESSAGES.viewer.toolbar.fitPage }).click();
    await expect(
      page.getByRole('button', { name: MESSAGES.viewer.toolbar.fitPage }),
    ).toHaveAttribute('aria-pressed', 'true');
  });

  await test.step('show two pages at once, and keep the view across a reload', async () => {
    await page.getByRole('button', { name: MESSAGES.viewer.toolbar.onePage }).click();
    await expect(page).toHaveURL(/spread=true/);
    // The first page lies alone and the pairs follow it, so page 5 is the right half of the pair 4 and 5
    await expect(caption).toContainText(MESSAGES.viewer.caption('', 4, PAGES));
    await expect(caption).toContainText(MESSAGES.viewer.caption('', 5, PAGES));
    await expect(canvas).toHaveAttribute('data-state', 'ready');

    await page.keyboard.press('ArrowLeft');
    await expect(caption).toContainText(MESSAGES.viewer.caption('', 2, PAGES));
    await expect(caption).toContainText(MESSAGES.viewer.caption('', 3, PAGES));

    await page.reload();
    await expect(canvas).toHaveAttribute('data-state', 'ready');
    await expect(caption).toContainText(MESSAGES.viewer.caption('', 2, PAGES));
    await expect(caption).toContainText(MESSAGES.viewer.caption('', 3, PAGES));
    await expect(
      page.getByRole('button', { name: MESSAGES.viewer.toolbar.twoPages }),
    ).toBeVisible();
  });

  await rm(path.dirname(folder), { recursive: true, force: true });
});
