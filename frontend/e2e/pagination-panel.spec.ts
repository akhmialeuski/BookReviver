import { expect, type Page } from '@playwright/test';
import { MESSAGES } from '@/shared/messages';
import { CSRF_COOKIE_NAME, CSRF_HEADER_NAME } from '../src/shared/http/csrf';
import {
  createBook,
  openBookId,
  openLibrary,
  openOrderStage,
  setKind,
  snap,
  uploadFolder,
  writePagesFolder,
} from './support/account';
import { test } from './support/fixtures';
import { withAnyText } from './support/texts';

/**
 * The pagination of the book on the Order stage: the panel that lists the sections, the colour of a section on the
 * thumbnails, a section started at the selected page, a section edited and deleted, a number written by hand that no
 * section takes back, and "Number pages" that makes a section.
 *
 * The sections of a book with a cover, a half title, a text and a plate are made through the API, since the panel and
 * the grid are what the scenario is about. The section of the text is made with the form, as a reader does.
 */

const PAGES = 8;
const COVER = 0;
const HALF_TITLE = 1;
const TEXT = 3;
const PLATE = 6;
const SCENARIO_TIMEOUT_MS = 240_000;
// The sections the scenario names, in the order the panel lists them
const COVER_SECTION = 'Cover';
const PLATES_SECTION = 'Plates';
const TITLE_SECTION = 'Half title and title';
const TEXT_SECTION = 'Text';
const SECTION_NAMES = [COVER_SECTION, PLATES_SECTION, TITLE_SECTION];
// The name the server gives the section that Number pages makes
const NUMBERED_SECTION = 'Numbered pages';
// The prefix the plates take before their Roman number, and the number the first plate is printed with
const PLATE_PREFIX = 'Plate ';
const FIRST_PLATE_NUMBER = `${PLATE_PREFIX}I`;
const sections = MESSAGES.order.sections;

// Tall enough for the pictures of the key states to show the panel, the grid and the page that is selected
test.use({ viewport: { width: 1280, height: 1000 } });

/** The ids of the pages of the open book in book order, read from the server. */
async function pageIds(page: Page): Promise<string[]> {
  const listed = await page.request.get(`/api/v1/books/${openBookId(page)}/pages?size=100`);
  const items = ((await listed.json()) as { items: { id: string; position: number }[] }).items;
  return items.toSorted((a, b) => a.position - b.position).map((item) => item.id);
}

/** Make a pagination section of the open book through the API, as the signed-in reader. */
async function makeSection(page: Page, body: Record<string, unknown>): Promise<void> {
  const cookies = await page.context().cookies();
  const token = cookies.find((cookie) => cookie.name === CSRF_COOKIE_NAME)?.value ?? '';
  const response = await page.request.post(
    `/api/v1/books/${openBookId(page)}/pagination-sections`,
    { headers: { [CSRF_HEADER_NAME]: token }, data: body },
  );
  expect(response.status()).toBe(201);
}

test('a reader numbers a book by sections, sees them on the thumbnails and changes them from the panel', async ({
  page,
}) => {
  test.setTimeout(SCENARIO_TIMEOUT_MS);
  const folder = await writePagesFolder(PAGES);
  await openLibrary(page);
  await createBook(page, 'A book with a preface');
  await uploadFolder(page, folder, PAGES);
  await setKind(page, PLATE, 'plate');

  const ids = await pageIds(page);
  const tiles = page.getByTestId('order-tile');
  const rows = page.getByTestId('section-row');
  const dialog = page.getByTestId('section-dialog');
  const numberOf = (position: number) => tiles.nth(position).getByTestId('page-number');
  const rowNamed = (name: string) => rows.filter({ has: page.getByText(name, { exact: true }) });

  await test.step('a book without sections asks for the first one', async () => {
    await openOrderStage(page);
    await expect(tiles).toHaveCount(PAGES);
    await expect(page.getByTestId('pagination-panel')).toBeVisible();
    await expect(page.getByTestId('sections-empty')).toBeVisible();
    await expect(numberOf(HALF_TITLE)).toHaveText(MESSAGES.order.tile.noNumber);
  });

  await test.step('the sections made through the API are listed in book order, with their numbers', async () => {
    await makeSection(page, {
      first_page_id: ids[COVER],
      name: COVER_SECTION,
      style: 'arabic',
      display: 'not-counted',
    });
    await makeSection(page, {
      first_page_id: ids[COVER],
      name: PLATES_SECTION,
      style: 'roman-upper',
      prefix: PLATE_PREFIX,
      kinds: ['plate'],
    });
    await makeSection(page, {
      first_page_id: ids[HALF_TITLE],
      name: TITLE_SECTION,
      style: 'roman-lower',
      display: 'counted',
    });
    await page.reload();
    await expect(tiles).toHaveCount(PAGES);

    await expect(rows).toHaveCount(3);
    await expect(page.getByTestId('section-name')).toHaveText(SECTION_NAMES);
    await expect(page.getByTestId('section-numbers')).toHaveText([
      sections.noNumbers,
      sections.numbers(FIRST_PLATE_NUMBER, FIRST_PLATE_NUMBER),
      sections.numbers('[i]', '[vi]'),
    ]);
  });

  await test.step('a section starts at the selected page from the form', async () => {
    await tiles.nth(TEXT).click();
    await page.getByTestId('section-add').click();
    await expect(dialog).toBeVisible();
    await expect(dialog.getByLabel(MESSAGES.order.sections.form.first)).toHaveValue(
      ids[TEXT] ?? '',
    );

    await dialog.getByLabel(MESSAGES.order.sections.form.name).fill(TEXT_SECTION);
    await dialog.getByRole('button', { name: MESSAGES.order.sections.form.save }).click();
    await expect(dialog).toHaveCount(0);

    await expect(rows).toHaveCount(4);
    await expect(rowNamed(TEXT_SECTION).getByTestId('section-numbers')).toHaveText(
      sections.numbers('1', '4'),
    );
    await expect(rowNamed(TEXT_SECTION)).toContainText(MESSAGES.order.sections.styleNames.arabic);
  });

  await test.step('the pages carry the numbers of their sections, and a counted page shows its number in brackets', async () => {
    await expect(numberOf(COVER)).toHaveText(MESSAGES.order.tile.noNumber);
    await expect(numberOf(HALF_TITLE)).toHaveText(MESSAGES.order.tile.printed('[i]'));
    await expect(numberOf(2)).toHaveText(MESSAGES.order.tile.printed('[ii]'));
    await expect(numberOf(TEXT)).toHaveText(MESSAGES.order.tile.printed('1'));
    await expect(numberOf(5)).toHaveText(MESSAGES.order.tile.printed('3'));
    // The plate has a sequence of its own and does not use up a number of the text
    await expect(numberOf(PLATE)).toHaveText(MESSAGES.order.tile.printed(FIRST_PLATE_NUMBER));
    await expect(numberOf(7)).toHaveText(MESSAGES.order.tile.printed('4'));
  });

  await test.step('the number of a page is ringed in the colour of its section', async () => {
    // Counted sections take the colours in the order of the book, a section that is not counted is grey
    await expect(numberOf(COVER)).toHaveClass(/border-gray-400/);
    await expect(numberOf(PLATE)).toHaveClass(/border-purple-500/);
    await expect(numberOf(HALF_TITLE)).toHaveClass(/border-blue-500/);
    await expect(numberOf(TEXT)).toHaveClass(/border-green-600/);
    await expect(tiles.nth(TEXT)).toHaveAttribute('data-section-id', /.+/);

    await page.getByRole('button', { name: MESSAGES.workspace.grid.clear }).click();
    await snap(page, 'pagination-panel-with-sections');
    await snap(page, 'pagination-thumbnails-in-section-colours');
  });

  await test.step('a page counted but not printed shows its number in brackets in the panel of the page', async () => {
    await tiles.nth(HALF_TITLE).click();
    await expect(page.getByLabel(MESSAGES.order.panel.label)).toHaveValue('[i]');
    await expect(numberOf(HALF_TITLE)).toHaveText(MESSAGES.order.tile.printed('[i]'));
    await snap(page, 'pagination-counted-not-printed-in-brackets');
  });

  await test.step('a number written by hand is marked and does not move the pages around it', async () => {
    await tiles.nth(4).click();
    await page.getByLabel(MESSAGES.order.panel.label).fill('2a');
    await page.getByLabel(MESSAGES.order.panel.label).blur();

    await expect(numberOf(4)).toHaveText(MESSAGES.order.tile.printed('2a'));
    await expect(numberOf(4)).toHaveAttribute('data-manual', 'true');
    await expect(numberOf(5)).toHaveText(MESSAGES.order.tile.printed('3'));
    await expect(numberOf(TEXT)).not.toHaveAttribute('data-manual', 'true');
  });

  await test.step('a section is changed from its row, and the pages follow', async () => {
    await rowNamed(TEXT_SECTION).click();
    await expect(dialog.getByLabel(MESSAGES.order.sections.form.name)).toHaveValue(TEXT_SECTION);
    await dialog.getByLabel(MESSAGES.order.sections.form.start).fill('5');
    await dialog.getByRole('button', { name: MESSAGES.order.sections.form.save }).click();
    await expect(dialog).toHaveCount(0);

    await expect(numberOf(TEXT)).toHaveText(MESSAGES.order.tile.printed('5'));
    await expect(numberOf(5)).toHaveText(MESSAGES.order.tile.printed('7'));
    await expect(rowNamed(TEXT_SECTION).getByTestId('section-numbers')).toHaveText(
      sections.numbers('5', '8'),
    );
  });

  await test.step('a section the server refuses leaves the form open with its reason', async () => {
    await page.getByTestId('section-add').click();
    await dialog.getByLabel(MESSAGES.order.sections.form.first).selectOption(ids[TEXT] ?? '');
    await dialog.getByRole('button', { name: MESSAGES.order.sections.form.save }).click();
    await expect(dialog).toContainText(withAnyText(MESSAGES.pages.conflict));
    await dialog.getByRole('button', { name: MESSAGES.common.cancel }).click();
    await expect(dialog).toHaveCount(0);
    await expect(rows).toHaveCount(4);
  });

  await test.step('deleting a section gives its pages to the section before it', async () => {
    await rowNamed(TITLE_SECTION).click();
    await dialog.getByRole('button', { name: MESSAGES.order.sections.form.remove }).click();
    await expect(dialog).toHaveCount(0);

    await expect(rows).toHaveCount(3);
    // The cover section does not count, so the pages that fell to it have no number
    await expect(numberOf(HALF_TITLE)).toHaveText(MESSAGES.order.tile.noNumber);
    await expect(numberOf(2)).toHaveText(MESSAGES.order.tile.noNumber);
  });

  await test.step('"Number pages" makes a section that the panel lists', async () => {
    await page.getByRole('button', { name: MESSAGES.order.toolbar.number }).click();
    await expect(page.getByTestId('panel-step')).toContainText(
      MESSAGES.order.numbering.description,
    );
    await page.getByRole('button', { name: MESSAGES.order.numbering.apply }).click();
    await expect(page.getByTestId('numbering-panel')).toHaveCount(0);

    await expect(rowNamed(NUMBERED_SECTION)).toBeVisible();
  });
});
