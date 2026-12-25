import { rm } from 'node:fs/promises';
import path from 'node:path';
import { expect, type Page } from '@playwright/test';
import { MESSAGES } from '@/shared/messages';
import {
  createBook,
  openImportStage,
  openLibrary,
  openOrderStage,
  uploadFolder,
  writePagesFolder,
} from './support/account';
import { test } from './support/fixtures';
import { MOVE_TAKEN } from './support/page-work';
import { withAnyText } from './support/texts';

/**
 * Arranging the pages of a book: open a page from the grid, and a scan and a file from the Import stage, move a page
 * from the viewer, move groups from the panel and the pages of a file that the Import stage selects on the Order
 * stage, edit and number pages, add a missing page and bind a scan to it, delete a page and a file, read a refusal of
 * the server, and see a change made in another tab arrive without a reload. Dragging, spreads, gaps and the preview of
 * a numbering are in `order.spec.ts`.
 */

const PAGES = 5;
const IMAGE_TIMEOUT_MS = 30_000;
const SCENARIO_TIMEOUT_MS = 180_000;
// The reason the server gives for a move it refused, which the scenario sends in its place

/** The ids of the tiles of the grid in the order they stand. */
async function tileOrder(page: Page): Promise<string[]> {
  return page
    .getByTestId('order-tile')
    .evaluateAll((tiles) => tiles.map((tile) => tile.getAttribute('data-page-id') ?? ''));
}

function tile(page: Page, id: string) {
  return page.locator(`[data-testid="order-tile"][data-page-id="${id}"]`);
}

/** The row of a file on the Import stage, found by its name. */
function sourceRow(page: Page, name: string) {
  return page.getByTestId('source-row').filter({ hasText: name });
}

/** Choose the page a move goes next to, on the strip of thumbnails of the move dialog. */
function anchorTile(page: Page, id: string) {
  return page.locator(`[data-testid="move-strip-page"][data-page-id="${id}"]`);
}

test('a reader arranges the pages of a book', async ({ page }) => {
  test.setTimeout(SCENARIO_TIMEOUT_MS);
  const folder = await writePagesFolder(PAGES);
  const tiles = page.getByTestId('order-tile');
  const caption = page.getByTestId('viewer-caption');
  let ids: string[] = [];

  await test.step('upload five pages and see them in the grid', async () => {
    await openLibrary(page);
    await createBook(page, 'A book to arrange');
    await uploadFolder(page, folder, PAGES);
    await openOrderStage(page);
    await expect(tiles).toHaveCount(PAGES);
    ids = await tileOrder(page);
    for (const id of ids) {
      await expect(
        tile(page, id).getByText(MESSAGES.pages.kinds.text, { exact: true }),
      ).toBeVisible();
    }
    for (const [index, id] of ids.entries()) {
      await expect(tile(page, id)).toContainText(MESSAGES.order.tile.position(index + 1));
    }
  });

  await test.step('open a page from the grid, from a scan and from a file', async () => {
    await tile(page, ids[2] ?? '').dblclick();
    await expect(page).toHaveURL(new RegExp(`viewer\\?page=${ids[2]}`));
    await expect(caption).toContainText(MESSAGES.viewer.caption('', 3, PAGES));

    await page.goBack();
    await expect(tiles).toHaveCount(PAGES);
    // The scans and the files are on the Import stage, where a scan opens large in place
    await openImportStage(page);
    await sourceRow(page, 'book/page-02.png').click();
    await page.getByTestId('scan-tile').first().click();
    await expect(page).toHaveURL(/[?&]scan=/);
    // The large scan takes the place of the list, and the address brings the list back
    await page.goBack();
    await expect(sourceRow(page, 'book/page-04.png')).toBeVisible();

    // A file leads to its pages, selected on the Order stage
    await sourceRow(page, 'book/page-04.png').click();
    await page.getByRole('link', { name: MESSAGES.import.panel.showInOrder }).click();
    await expect(page).toHaveURL(/stages\/page-order\?.*source=/);
    await expect(tile(page, ids[3] ?? '')).toHaveAttribute('data-selected', 'true');

    const book = new URL(page.url()).pathname.replace(/\/stages\/.*$/, '');
    await page.goto(`${book}/viewer?page=${ids[3]}`);
    await expect(caption).toContainText(MESSAGES.viewer.caption('', 4, PAGES));
  });

  await test.step('move a page from the viewer, and keep the link to it', async () => {
    await page
      .getByRole('button', { name: MESSAGES.viewer.actions.move(MESSAGES.pages.name(4, '')) })
      .click();
    await expect(page.getByRole('heading', { name: MESSAGES.order.move.title(1) })).toBeVisible();
    await anchorTile(page, ids[4] ?? '').click();
    await page.getByRole('radio', { name: MESSAGES.order.move.after }).check();
    // The dialog says how the book will read, with the moved page set apart, and names the move in its button
    await expect(page.getByTestId('move-reading').getByRole('listitem')).toHaveText([
      MESSAGES.order.tile.position(3),
      MESSAGES.order.tile.position(5),
      MESSAGES.order.tile.position(4),
    ]);
    await page
      .getByRole('button', {
        name: MESSAGES.order.move.submit('after', MESSAGES.order.tile.position(5)),
      })
      .click();
    // The page keeps its id, so the address still names it, and it now stands last
    await expect(page).toHaveURL(new RegExp(`viewer\\?page=${ids[3]}`));
    await expect(caption).toContainText(MESSAGES.viewer.caption('', 5, PAGES));
    await expect(page.getByTestId('viewer-canvas')).toHaveAttribute('data-state', 'ready');

    // Back to the book opens the stage it was left on, and the grid is on the Order stage
    await page.getByRole('link', { name: MESSAGES.viewer.back }).click();
    await openOrderStage(page);
    await expect.poll(() => tileOrder(page)).toEqual([ids[0], ids[1], ids[2], ids[4], ids[3]]);
  });

  await test.step('move a group of pages after another page', async () => {
    await tile(page, ids[0] ?? '').click();
    await tile(page, ids[1] ?? '').click({ modifiers: ['ControlOrMeta'] });
    await expect(page.getByTestId('panel-page')).toContainText(
      withAnyText((range) => MESSAGES.order.panel.selected(2, range)),
    );
    await page.getByRole('button', { name: MESSAGES.order.panel.move }).click();
    await expect(page.getByRole('heading', { name: MESSAGES.order.move.title(2) })).toBeVisible();
    // The pages that move are on the strip but cannot be chosen, since a place next to oneself is not defined
    await expect(anchorTile(page, ids[0] ?? '')).toBeDisabled();
    await expect(anchorTile(page, ids[1] ?? '')).toBeDisabled();
    await anchorTile(page, ids[3] ?? '').click();
    await page
      .getByRole('button', {
        name: MESSAGES.order.move.submit('after', MESSAGES.order.tile.position(5)),
      })
      .click();
    // A refusal of the server keeps the dialog open, so it fails on this line and not in the order below
    await expect(page.getByRole('heading', { name: MESSAGES.order.move.title(2) })).toBeHidden();
    await expect.poll(() => tileOrder(page)).toEqual([ids[2], ids[4], ids[3], ids[0], ids[1]]);
    await page.getByRole('button', { name: MESSAGES.workspace.grid.clear }).click();
  });

  await test.step('read the refusal of the server when a move conflicts', async () => {
    await page.route('**/api/v1/books/*/pages/move', (route) =>
      route.fulfill({
        status: 409,
        contentType: 'application/problem+json',
        body: JSON.stringify({
          type: 'about:blank',
          title: 'Conflict',
          status: 409,
          detail: MOVE_TAKEN,
        }),
      }),
    );
    await tile(page, ids[0] ?? '').click();
    await page.getByRole('button', { name: MESSAGES.order.panel.move }).click();
    await page
      .getByRole('button', {
        name: withAnyText((name) => MESSAGES.order.move.submit('after', name)),
      })
      .click();
    await expect(page.getByRole('dialog')).toContainText(MESSAGES.pages.conflict(MOVE_TAKEN));
    await page.unroute('**/api/v1/books/*/pages/move');
    await page.getByRole('button', { name: MESSAGES.common.cancel }).click();
    await page.getByRole('button', { name: MESSAGES.workspace.grid.clear }).click();
    // The order is the one the server has, which the refused move did not change
    await expect.poll(() => tileOrder(page)).toEqual([ids[2], ids[4], ids[3], ids[0], ids[1]]);
  });

  await test.step('edit the number, kind, inclusion and notes of a page', async () => {
    const edited = tile(page, ids[2] ?? '');
    await edited.click();
    await page.getByLabel(MESSAGES.order.panel.label).fill('iv');
    await page.getByLabel(MESSAGES.order.panel.label).blur();
    await expect(edited).toContainText(MESSAGES.order.tile.printed('iv'));
    await page.getByLabel(MESSAGES.order.panel.kind).selectOption('plate');
    await expect(edited.getByText(MESSAGES.pages.kinds.plate, { exact: true })).toBeVisible();
    await page.getByLabel(MESSAGES.order.panel.included).uncheck();
    await expect(edited).toContainText(MESSAGES.order.tile.leftOut);
    await page.getByLabel(MESSAGES.order.panel.notes).fill('A colour plate');
    // The save waits its turn behind the changes before it, so the reload below waits for its answer
    const saved = page.waitForResponse(
      (response) =>
        response.request().method() === 'PATCH' &&
        (response.request().postData() ?? '').includes('A colour plate'),
    );
    await page.getByLabel(MESSAGES.order.panel.notes).blur();
    await saved;

    // The notes are saved with the other fields
    await page.reload();
    await tile(page, ids[2] ?? '').click();
    await expect(page.getByLabel(MESSAGES.order.panel.notes)).toHaveValue('A colour plate');
    await page.getByRole('button', { name: MESSAGES.workspace.grid.clear }).click();
  });

  await test.step('number the pages of the book, leaving the plate and the excluded page alone', async () => {
    await tile(page, ids[2] ?? '').click();
    await page.getByRole('button', { name: MESSAGES.order.panel.number }).click();
    await expect(page.getByTestId('new-number')).toHaveCount(4);
    await page.getByRole('button', { name: MESSAGES.order.numbering.apply }).click();
    await expect(page.getByTestId('numbering-panel')).toHaveCount(0);
    await expect(tiles.nth(0)).toContainText(MESSAGES.order.tile.printed('iv'));
    for (const [index, number] of ['1', '2', '3', '4'].entries()) {
      await expect(tiles.nth(index + 1)).toContainText(MESSAGES.order.tile.printed(number));
    }
  });

  await test.step('add a missing page at the end of the book', async () => {
    await page.getByRole('button', { name: MESSAGES.order.toolbar.insert, exact: true }).click();
    await page.getByRole('menuitem', { name: MESSAGES.order.insert.missingEnd }).click();
    await expect(tiles).toHaveCount(PAGES + 1);
    const added = tiles.last();
    await expect(added).toContainText(MESSAGES.order.tile.missing);
    await added.click();
    await page.getByLabel(MESSAGES.order.panel.label).fill('i');
    await page.getByLabel(MESSAGES.order.panel.label).blur();
    await expect(added).toContainText(MESSAGES.order.tile.printed('i'));
  });

  await test.step('bind a scan to the missing page by taking it over', async () => {
    await page.getByRole('button', { name: MESSAGES.order.panel.attach }).click();
    await page.getByRole('button', { name: MESSAGES.book.scans.label(1), exact: true }).click();
    await page.getByLabel(MESSAGES.pages.attach.takeOver).check();
    await page.getByRole('button', { name: MESSAGES.pages.attach.submit }).click();
    // The page that showed the scan is gone, and the missing page became a page of its own
    await expect(tiles).toHaveCount(PAGES);
    await expect(page.getByText(MESSAGES.order.tile.missing, { exact: true })).toHaveCount(0);
    await expect(tiles.last()).toContainText(MESSAGES.order.tile.printed('i'));
  });

  await test.step('move every page of a file to the start of the book', async () => {
    // The file's action opens the Order stage with the pages of the file selected, and they move like any selection
    await openImportStage(page);
    await sourceRow(page, 'book/page-02.png').click();
    await page.getByRole('link', { name: MESSAGES.import.panel.moveElsewhere }).click();
    await expect(page).toHaveURL(/stages\/page-order\?.*source=/);
    await expect(tile(page, ids[1] ?? '')).toHaveAttribute('data-selected', 'true');
    await page.getByRole('button', { name: MESSAGES.order.panel.move }).click();
    await page.getByTestId('move-strip-page').first().click();
    await page.getByRole('radio', { name: MESSAGES.order.move.before }).check();
    await page
      .getByRole('button', {
        name: withAnyText((name) => MESSAGES.order.move.submit('before', name)),
      })
      .click();
    await expect.poll(async () => (await tileOrder(page))[0]).toBe(ids[1]);
  });

  await test.step('delete a file after the confirmation, and keep its page', async () => {
    await openImportStage(page);
    await sourceRow(page, 'book/page-03.png').click();
    await page.getByRole('button', { name: MESSAGES.book.sources.remove }).click();
    await expect(page.getByText(MESSAGES.book.sources.removeTitle)).toBeVisible();
    await page.getByRole('button', { name: MESSAGES.book.sources.removeSubmit }).click();
    await expect(page.getByTestId('source-name')).toHaveCount(PAGES - 1);
    await openOrderStage(page);
    await expect(tiles).toHaveCount(PAGES);
  });

  await test.step('delete a page after the confirmation', async () => {
    await tiles.last().click();
    await page.getByRole('button', { name: MESSAGES.order.panel.delete(1) }).click();
    await expect(page.getByRole('heading', { name: MESSAGES.order.remove.title(1) })).toBeVisible();
    await page.getByRole('button', { name: MESSAGES.order.remove.submit(1), exact: true }).click();
    await expect(tiles).toHaveCount(PAGES - 1);
  });

  await test.step('see a change made in another tab arrive without a reload', async () => {
    const other = await page.context().newPage();
    await other.goto(page.url());
    await expect(other.getByTestId('order-tile')).toHaveCount(PAGES - 1);
    await other.getByTestId('order-tile').first().click();
    await other.getByLabel(MESSAGES.order.panel.label).fill('live');
    await other.getByLabel(MESSAGES.order.panel.label).blur();

    await expect(tiles.first()).toContainText(MESSAGES.order.tile.printed('live'));
    await other.close();
  });

  await test.step('add a blank leaf and watch its image appear when the job has written it', async () => {
    await page.getByRole('button', { name: MESSAGES.order.toolbar.insert, exact: true }).click();
    await page.getByRole('menuitem', { name: MESSAGES.order.insert.blankEnd }).click();
    await expect(tiles).toHaveCount(PAGES);

    const leaf = tiles.last();
    await expect(leaf).toContainText(MESSAGES.pages.kinds.blank);
    // A job writes the white image, and the event of its page version makes the grid read the manifest again
    await expect(leaf.locator('img')).toBeVisible({ timeout: IMAGE_TIMEOUT_MS });
  });

  await rm(path.dirname(folder), { recursive: true, force: true });
});
