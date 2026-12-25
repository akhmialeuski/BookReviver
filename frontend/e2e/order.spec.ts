import { rm } from 'node:fs/promises';
import path from 'node:path';
import { expect, type Page } from '@playwright/test';
import { MESSAGES } from '@/shared/messages';
import {
  createBook,
  openLibrary,
  openOrderStage,
  uploadFolder,
  writePagesFolder,
} from './support/account';
import { liftWithKeyboard } from './support/drag';
import { test } from './support/fixtures';
import { MOVE_TAKEN } from './support/page-work';
import { withAnyText } from './support/texts';

/**
 * The Order stage: a grid of the pages of the book that is selected with the click, Shift and Ctrl, rearranged by
 * dragging with the mouse and with the keyboard, shown in spreads, numbered with a preview from the server, checked
 * for gaps in the printed numbers, and added to and deleted from.
 */

const PAGES = 6;
const SCENARIO_TIMEOUT_MS = 180_000;
const SAME_PLACE = 5;
// The numbers that numbering from 10 gives the pages, and the reason the server gives for a move it refused
const NEW_NUMBERS = ['10', '11', '12', '13', '14'];
const tileTexts = MESSAGES.order.tile;
const panelTexts = MESSAGES.order.panel;
const dragTexts = MESSAGES.order.drag;

/** The ids of the tiles of the grid in the order they stand, which is the order of the book. */
async function tileIds(page: Page): Promise<string[]> {
  return page
    .getByTestId('order-tile')
    .evaluateAll((tiles) => tiles.map((tile) => tile.getAttribute('data-page-id') ?? ''));
}

function tile(page: Page, id: string) {
  return page.locator(`[data-testid="order-tile"][data-page-id="${id}"]`);
}

function bookIdOf(page: Page): string {
  const id = new URL(page.url()).pathname.match(/\/books\/([^/]+)/)?.[1];
  if (id === undefined) {
    throw new Error(`The address ${page.url()} names no book`);
  }
  return id;
}

/**
 * Wait until the grid is no longer waiting for the server: no change is in flight, the pages are not being read again,
 * and the labels of a numbering are not being worked out. Until then it may show the state before the last change.
 */
async function settled(page: Page): Promise<void> {
  await expect(page.getByTestId('order-grid')).toHaveAttribute('aria-busy', 'false');
}

/**
 * Pick the focused tile up with the space bar, and wait for the announcement that follows the lift: the held page is
 * over itself, which is no place. Then the page sets the key listeners of the drag before the next key.
 */
async function pickUp(page: Page): Promise<void> {
  await liftWithKeyboard(page, page.locator('[aria-live="assertive"]'), dragTexts.overSelf);
}

/**
 * Press the right arrow while a page is held, and wait for the announcement that says where the held page is now.
 *
 * dnd-kit works the next move out from the render of the last one, so keys pressed faster than a person presses them
 * can start from the old place. The announcement is what a screen reader hears, and it comes after the move.
 */
async function arrowRight(page: Page, announcement: string): Promise<void> {
  await page.keyboard.press('ArrowRight');
  await expect(page.locator('[aria-live="assertive"]')).toHaveText(announcement);
}

/** Open the library, make a book of `PAGES` pages and open its Order stage. */
async function openBook(page: Page, title: string): Promise<string> {
  const folder = await writePagesFolder(PAGES);
  await openLibrary(page);
  await createBook(page, title);
  await uploadFolder(page, folder, PAGES);
  await openOrderStage(page);
  await expect(page.getByTestId('order-tile')).toHaveCount(PAGES);
  return folder;
}

/** Write the printed number of one page from the panel, which saves when the field is left. */
async function labelPage(page: Page, id: string, label: string): Promise<void> {
  await tile(page, id).click();
  await page.getByLabel(MESSAGES.order.panel.label).fill(label);
  await page.getByLabel(MESSAGES.order.panel.label).blur();
  await expect(tile(page, id)).toContainText(
    label === '' ? MESSAGES.order.tile.noNumber : MESSAGES.order.tile.printed(label),
  );
}

test('a reader selects, shows and drags the pages of a book', async ({ page }) => {
  test.setTimeout(SCENARIO_TIMEOUT_MS);
  const folder = await openBook(page, 'A book to arrange');
  const tiles = page.getByTestId('order-tile');
  const selected = page.getByTestId('panel-page');
  let ids: string[] = [];

  await test.step('the grid shows every page with its place in the book', async () => {
    ids = await tileIds(page);
    await expect(page.getByTestId('stage-title')).toHaveText(MESSAGES.stages.names['page-order']);
    await expect(tiles.nth(0)).toContainText(tileTexts.position(1));
    await expect(tiles.nth(5)).toContainText(tileTexts.position(PAGES));
    await expect(tiles.nth(0)).toContainText(MESSAGES.order.tile.noNumber);
    await expect(tiles.nth(0)).toContainText(MESSAGES.pages.kinds.text);
  });

  await test.step('the size slider changes the size of the tiles', async () => {
    const before = (await tiles.nth(0).boundingBox())?.width ?? 0;
    await page.getByTestId('tile-size').fill('280');
    await expect
      .poll(async () => (await tiles.nth(0).boundingBox())?.width ?? 0)
      .toBeGreaterThan(before);
  });

  await test.step('a click selects a page, Shift a range and Ctrl one more', async () => {
    await tiles.nth(1).click();
    await expect(tiles.nth(1)).toHaveAttribute('aria-pressed', 'true');
    await expect(selected).toContainText(withAnyText((range) => panelTexts.selected(1, range)));

    await tiles.nth(3).click({ modifiers: ['Shift'] });
    await expect(selected).toContainText(withAnyText((range) => panelTexts.selected(3, range)));
    await expect(selected).toContainText(
      panelTexts.range(tileTexts.position(2), tileTexts.position(4)),
    );

    await tiles.nth(5).click({ modifiers: ['ControlOrMeta'] });
    await expect(selected).toContainText(withAnyText((range) => panelTexts.selected(4, range)));

    await page.getByRole('button', { name: MESSAGES.workspace.grid.clear }).click();
    await expect(page.getByTestId('selection-panel')).toHaveCount(0);
    await expect(tiles.nth(1)).toHaveAttribute('aria-pressed', 'false');
  });

  await test.step('spreads keep the cover alone on the right and pair the pages after it', async () => {
    await page.getByRole('button', { name: MESSAGES.order.toolbar.spreads }).click();
    await expect(page).toHaveURL(/view=spread/);
    const groups = page.getByTestId('order-group');
    await expect(groups).toHaveCount(4);
    await expect(groups.nth(0)).toHaveAttribute('data-empty-side', 'left');
    await expect(groups.nth(0).getByTestId('order-tile')).toHaveCount(1);
    await expect(groups.nth(1).getByTestId('order-tile')).toHaveCount(2);
    await expect(groups.nth(3)).toHaveAttribute('data-empty-side', 'right');

    await page.reload();
    await expect(page.getByTestId('order-group')).toHaveCount(4);
    await page.getByRole('button', { name: MESSAGES.order.toolbar.pages, exact: true }).click();
    await expect(page).not.toHaveURL(/view=spread/);
    await expect(page.getByTestId('order-group')).toHaveCount(PAGES);
  });

  await test.step('the keyboard picks a page up, moves it and drops it', async () => {
    await tiles.nth(0).focus();
    await pickUp(page);
    await arrowRight(page, dragTexts.over(tileTexts.position(2)));
    await arrowRight(page, dragTexts.over(tileTexts.position(3)));
    await page.keyboard.press('Space');
    await expect
      .poll(() => tileIds(page))
      .toEqual([ids[1], ids[2], ids[0], ids[3], ids[4], ids[5]]);
    // Dropping did not select the page, as Space is not the key that selects
    await expect(tile(page, ids[0] ?? '')).toHaveAttribute('aria-pressed', 'false');
  });

  await test.step('a selected group travels together, and the stack shows how many pages', async () => {
    // The book reads 1 2 0 3 4 5, so the group of the first two tiles is ids 1 and 2
    await tiles.nth(0).click();
    await tiles.nth(1).click({ modifiers: ['ControlOrMeta'] });
    await expect(selected).toContainText(withAnyText((range) => panelTexts.selected(2, range)));

    await tiles.nth(0).focus();
    await pickUp(page);
    await expect(page.getByTestId('drag-count')).toHaveText(MESSAGES.order.drag.stack(2));
    // The second tile is one of the carried pages, which is no place to drop on, and the keyboard says so
    await arrowRight(page, dragTexts.overSelf);
    await arrowRight(page, dragTexts.over(tileTexts.position(3)));
    await arrowRight(page, dragTexts.over(tileTexts.position(4)));
    await page.keyboard.press('Space');
    // The group of ids 1 and 2 lands after the page it was dropped on, and keeps its order
    await expect
      .poll(() => tileIds(page))
      .toEqual([ids[0], ids[3], ids[1], ids[2], ids[4], ids[5]]);
    await page.getByRole('button', { name: MESSAGES.workspace.grid.clear }).click();
  });

  await test.step('a drag with the mouse draws the bar and moves the page', async () => {
    // The order to start from is the one the server has, after the move before this one has been read back
    await settled(page);
    const order = await tileIds(page);
    const source = tile(page, order[0] ?? '');
    const target = tile(page, order[2] ?? '');
    const from = await source.boundingBox();
    const to = await target.boundingBox();
    if (from === null || to === null) {
      throw new Error('The tiles have no box');
    }
    await page.mouse.move(from.x + from.width / 2, from.y + from.height / 2);
    await page.mouse.down();
    await page.mouse.move(
      from.x + from.width / 2 + SAME_PLACE,
      from.y + from.height / 2 + SAME_PLACE,
    );
    await page.mouse.move(to.x + to.width / 2, to.y + to.height / 2, { steps: 12 });
    await expect(page.getByTestId('drop-bar')).toHaveAttribute('data-side', 'after');
    await page.mouse.up();
    await expect
      .poll(() => tileIds(page))
      .toEqual([order[1], order[2], order[0], ...order.slice(3)]);
  });

  await test.step('a refused move puts the grid back and says why', async () => {
    const before = await tileIds(page);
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
    await tiles.nth(0).focus();
    await pickUp(page);
    await arrowRight(page, dragTexts.over(tileTexts.position(2)));
    await page.keyboard.press('Space');

    const failure = page.getByTestId('move-error');
    await expect(failure).toContainText(MESSAGES.pages.conflict(MOVE_TAKEN));
    await expect.poll(() => tileIds(page)).toEqual(before);
    await page.unroute('**/api/v1/books/*/pages/move');
    await page.getByRole('button', { name: MESSAGES.order.grid.dismiss }).click();
    await expect(failure).toHaveCount(0);
  });

  await rm(path.dirname(folder), { recursive: true, force: true });
});

test('a reader numbers pages with a preview and finds the pages that are missing', async ({
  page,
}) => {
  test.setTimeout(SCENARIO_TIMEOUT_MS);
  const folder = await openBook(page, 'A book to number');
  const tiles = page.getByTestId('order-tile');
  const ids = await tileIds(page);
  const panel = page.getByTestId('numbering-panel');
  const firstId = ids[0] ?? '';
  const lastId = ids.at(-1) ?? '';

  await test.step('a plate keeps its place and takes no number', async () => {
    await tile(page, ids[1] ?? '').click();
    await page.getByLabel(MESSAGES.order.panel.kind).selectOption('plate');
    await expect(tile(page, ids[1] ?? '')).toContainText(MESSAGES.pages.kinds.plate);
  });

  await test.step('the preview shows the new numbers in blue and saves nothing', async () => {
    await page.getByRole('button', { name: MESSAGES.order.numbering.title }).click();
    await expect(panel).toBeVisible();
    await page.getByLabel(MESSAGES.order.numbering.first, { exact: true }).selectOption(firstId);
    await page.getByLabel(MESSAGES.order.numbering.last, { exact: true }).selectOption(lastId);
    await page.getByLabel(MESSAGES.order.numbering.start).fill('10');

    await expect(page.getByTestId('new-number')).toHaveText(NEW_NUMBERS);
    await expect(page.getByTestId('numbering-counts')).toHaveText(
      MESSAGES.order.numbering.counts(NEW_NUMBERS.length, 1),
    );
    await expect(page.getByTestId('numbering-preview-note')).toContainText(
      MESSAGES.order.numbering.preview,
    );

    // Nothing was written: the pages still have no number after a reload
    await page.reload();
    await expect(tiles).toHaveCount(PAGES);
    await expect(page.getByTestId('numbering-panel')).toHaveCount(0);
    await expect(tiles.nth(0)).toContainText(MESSAGES.order.tile.noNumber);
  });

  let shown: string[] = [];
  await test.step('the numbers that are saved are the numbers that were shown', async () => {
    await page.getByRole('button', { name: MESSAGES.order.numbering.title }).click();
    await page.getByLabel(MESSAGES.order.numbering.first, { exact: true }).selectOption(firstId);
    await page.getByLabel(MESSAGES.order.numbering.start).fill('10');
    // Until the server has answered for this number, the grid still shows the numbers of the one before it
    await settled(page);
    await expect(page.getByTestId('new-number')).toHaveCount(5);
    shown = await page.getByTestId('new-number').allTextContents();

    await page.getByRole('button', { name: MESSAGES.order.numbering.apply }).click();
    await expect(page.getByTestId('numbering-panel')).toHaveCount(0);
    await expect(page.getByTestId('new-number')).toHaveCount(0);
    // The plate is the second page and keeps no number, and the others carry the numbers that were shown
    const numbered = [0, 2, 3, 4, 5];
    for (const [index, number] of shown.entries()) {
      await expect(tiles.nth(numbered[index] ?? 0)).toContainText(
        MESSAGES.order.tile.printed(number),
      );
    }
    await expect(tiles.nth(1)).toContainText(MESSAGES.order.tile.noNumber);
  });

  await test.step('numbers written by hand leave a jump that shows as a card', async () => {
    const labels = ['1', '2', '5', '6', '7', '8'];
    for (const [index, label] of labels.entries()) {
      await labelPage(page, ids[index] ?? '', label);
    }
    // The plate of the second page took a number by hand, so every page now has one
    const card = page.getByTestId('gap-card');
    await expect(card).toHaveCount(1);
    await expect(card).toContainText(MESSAGES.order.gap.title('3', '4', 2));
    await expect(card).toContainText(MESSAGES.order.gap.jump('2', '5'));
    await expect(page.getByTestId('places-to-check')).toContainText(
      MESSAGES.order.panel.places.title(1),
    );
    await page.getByRole('button', { name: MESSAGES.workspace.grid.clear }).click();
  });

  await test.step('numbering straight through would hide the gap, and says so', async () => {
    await page.getByRole('button', { name: MESSAGES.order.numbering.title }).click();
    await page.getByLabel(MESSAGES.order.numbering.first, { exact: true }).selectOption(firstId);
    await page.getByLabel(MESSAGES.order.numbering.last, { exact: true }).selectOption(lastId);
    await page.getByLabel(MESSAGES.order.numbering.start).fill('1');
    // Every kind is counted, so the plate of the second page takes its number too
    await page.getByRole('checkbox', { name: MESSAGES.pages.kinds.plate }).uncheck();

    const warning = page.getByTestId('hides-gap');
    await expect(warning).toContainText(MESSAGES.order.numbering.hides.title);
    await expect(warning).toContainText(MESSAGES.order.numbering.hides.text('2', '5'));

    // Two runs stop the first run before the gap, which leaves the gap where it is
    await page.getByRole('button', { name: MESSAGES.order.numbering.hides.twoRuns }).click();
    await expect(page.getByTestId('hides-gap')).toHaveCount(0);

    await page.getByLabel(MESSAGES.order.numbering.last, { exact: true }).selectOption(lastId);
    await expect(warning).toBeVisible();
    // The warning of the numbering before is still shown until the server has answered for this one
    await settled(page);
    await expect(warning).toBeVisible();
    await page.getByRole('button', { name: MESSAGES.order.numbering.hides.addFirst }).click();
    await expect(tiles).toHaveCount(PAGES + 2);
    await expect(page.getByTestId('hides-gap')).toHaveCount(0);
    await page.getByRole('button', { name: MESSAGES.common.cancel }).click();
  });

  await test.step('the pages that were added stand for the missing numbers', async () => {
    await expect(page.getByTestId('gap-card')).toHaveCount(0);
    await expect(tiles.nth(2)).toContainText(MESSAGES.order.tile.printed('3'));
    await expect(tiles.nth(2)).toContainText(MESSAGES.order.tile.missing);
    await expect(tiles.nth(3)).toContainText(MESSAGES.order.tile.printed('4'));
    await expect(page.getByTestId('places-to-check')).toContainText(
      MESSAGES.order.panel.places.title(2),
    );
    await expect(page.getByTestId('places-to-check')).toContainText(
      MESSAGES.order.panel.places.waitingMany(2),
    );
  });

  await rm(path.dirname(folder), { recursive: true, force: true });
});

test('a reader adds and deletes pages, and follows a link from a file', async ({ page }) => {
  test.setTimeout(SCENARIO_TIMEOUT_MS);
  const folder = await openBook(page, 'A book to extend');
  const tiles = page.getByTestId('order-tile');
  const ids = await tileIds(page);

  await test.step('a blank leaf goes before the selected page', async () => {
    await tile(page, ids[2] ?? '').click();
    await page.getByRole('button', { name: MESSAGES.order.toolbar.insert, exact: true }).click();
    await page.getByRole('menuitem', { name: MESSAGES.order.insert.blankBefore }).click();
    await expect(tiles).toHaveCount(PAGES + 1);
    await settled(page);
    const order = await tileIds(page);
    expect(order.slice(0, 2)).toEqual(ids.slice(0, 2));
    expect(order.slice(3)).toEqual(ids.slice(2));
    await expect(tiles.nth(2)).toContainText(MESSAGES.pages.kinds.blank);
  });

  await test.step('a missing page goes at the end, and a scan is attached to it', async () => {
    await page.getByRole('button', { name: MESSAGES.order.toolbar.insert, exact: true }).click();
    await page.getByRole('menuitem', { name: MESSAGES.order.insert.missingEnd }).click();
    await expect(tiles).toHaveCount(PAGES + 2);
    const missing = tiles.last();
    await expect(missing).toContainText(MESSAGES.order.tile.missing);
    await missing.click();
    await page.getByRole('button', { name: MESSAGES.order.panel.attach }).click();
    await page.getByRole('button', { name: MESSAGES.book.scans.label(1), exact: true }).click();
    await page.getByLabel(MESSAGES.pages.attach.takeOver).check();
    await page.getByRole('button', { name: MESSAGES.pages.attach.submit }).click();
    // The page that showed the scan is gone, and the missing page became a page of its own
    await expect(tiles).toHaveCount(PAGES + 1);
    await expect(page.getByText(MESSAGES.order.tile.missing, { exact: true })).toHaveCount(0);
  });

  await test.step('the selected pages are deleted after the confirmation', async () => {
    await tiles.nth(0).click();
    await tiles.nth(1).click({ modifiers: ['Shift'] });
    await page.getByRole('button', { name: MESSAGES.order.panel.delete(2) }).click();
    await expect(page.getByRole('heading', { name: MESSAGES.order.remove.title(2) })).toBeVisible();
    await page.getByRole('button', { name: MESSAGES.order.remove.submit(2), exact: true }).click();
    await expect(tiles).toHaveCount(PAGES - 1);
  });

  await test.step('a link from a file opens the stage with the pages of that file selected', async () => {
    const bookId = bookIdOf(page);
    const response = await page.request.get(`/api/v1/books/${bookId}/pages?size=100`);
    const items: { id: string; source_id: string | null }[] = (await response.json()).items;
    const wanted = items.find((item) => item.source_id !== null);
    expect(wanted).toBeDefined();

    await page.goto(`/books/${bookId}/stages/page-order?source=${wanted?.source_id}`);
    await expect(page.getByTestId('panel-page')).toContainText(
      withAnyText((range) => panelTexts.selected(1, range)),
    );
    await expect(tile(page, wanted?.id ?? '')).toHaveAttribute('aria-pressed', 'true');
  });

  await rm(path.dirname(folder), { recursive: true, force: true });
});
