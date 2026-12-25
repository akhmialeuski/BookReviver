import { expect } from '@playwright/test';
import { MESSAGES } from '../src/shared/messages';
import { createBook, openLibrary, snap } from './support/account';
import { test } from './support/fixtures';

/**
 * The order of the image stages of a book: the button beside the Image phase opens a window that moves Layout,
 * Background and Cleanup after Geometry. An order a step of the recipes cannot work in is refused with its reason, one a
 * step usually avoids is saved with that step named, and the stage bar and the keys of the stages follow the saved order
 * after a reload.
 */

const labels = MESSAGES.workspace.stageOrder;
// The rule of the mixed output of the text recipe of Cleanup, which keeps the pictures Layout found
const MIXED_NEEDS_LAYOUT =
  'Mixed output with the picture zones of Layout keeps in tones the pictures Layout found.';
// The usual rule of the binarization, which reads the paper Background evened
const BINARIZE_READS_BACKGROUND =
  'Binarization thresholds the paper Background evened, so its shadows do not turn into ink.';
// The image stages in the bar once Cleanup stands between Layout and Background
const SAVED_ORDER = ['stage-geometry', 'stage-layout', 'stage-cleanup', 'stage-background'];

test('a reader puts Cleanup between Layout and Background', async ({ page }) => {
  const bar = page.getByTestId('stage-bar');
  const dialog = page.getByTestId('stage-order-dialog');
  const imageStages = (): Promise<(string | null)[]> =>
    bar
      .locator('[data-testid^="stage-"][data-status]')
      .evaluateAll((links) => links.slice(3, 7).map((link) => link.getAttribute('data-testid')));

  await test.step('a new book keeps the default order', async () => {
    await openLibrary(page);
    await createBook(page, 'A book in its own order');
    expect(await imageStages()).toEqual([
      'stage-geometry',
      'stage-layout',
      'stage-background',
      'stage-cleanup',
    ]);
  });

  await test.step('Cleanup before Layout is refused with the reason of the mixed output', async () => {
    await bar.getByTestId('stage-order-open').click();
    await expect(dialog.getByRole('heading', { name: labels.title })).toBeVisible();
    await dialog.getByRole('button', { name: labels.up('Cleanup') }).click();
    await dialog.getByRole('button', { name: labels.up('Cleanup') }).click();
    await dialog.getByTestId('stage-order-save').click();

    await expect(dialog.getByRole('alert')).toContainText(MIXED_NEEDS_LAYOUT);
    await expect(dialog.getByTestId('stage-order-list')).toHaveText(/^Cleanup.*Layout.*Background/);
  });

  await test.step('Cleanup after Layout is kept, with the step that reads Background named', async () => {
    await dialog.getByRole('button', { name: labels.down('Cleanup') }).click();
    await dialog.getByTestId('stage-order-save').click();

    await expect(dialog.getByTestId('stage-order-issue')).toHaveText(
      labels.issue('Binarization', 'Cleanup', 'Background', BINARIZE_READS_BACKGROUND),
    );
    await expect(dialog.getByTestId('stage-order-save')).toBeDisabled();
    // The bar behind the window follows the saved order without a reload
    await expect.poll(imageStages).toEqual(SAVED_ORDER);
    await snap(page, 'stage-order-warning');
    await dialog.getByRole('button', { name: labels.done }).click();
    await expect(dialog).toHaveCount(0);
  });

  await test.step('the bar and the keys of the stages follow the order after a reload', async () => {
    await page.reload();
    await expect(bar.getByTestId('stage-cleanup')).toContainText('6');
    expect(await imageStages()).toEqual(SAVED_ORDER);
    await page.keyboard.press('Alt+6');
    await expect(page).toHaveURL(/\/stages\/cleanup(\/|$)/);
    await expect(page.getByTestId('stage-title')).toHaveText('Cleanup');
  });
});
