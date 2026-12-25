import { access } from 'node:fs/promises';
import path from 'node:path';
import { expect, type Page } from '@playwright/test';
import { MESSAGES } from '@/shared/messages';
import { createBook, openBookId, openLibrary, uniqueTitle } from './support/account';
import { workerServer } from './support/env';
import { test } from './support/fixtures';

/**
 * The About tab and the library: a description saves by itself and is still there after a reload, a field the
 * server would refuse is held back with its reason, the library card of the book draws its ten stages, and the book
 * is deleted from the last item of the tab after a confirmation.
 */

const TITLE = 'A book to describe';
const RENAMED_WORDS = 'A book that was described';
const STAGE_COUNT = 10;
// Where the server of the worker keeps the directory of each book: its data folder, the storage of the books, its name
const booksDir = (): string => path.join(workerServer().dir, 'data', 'storage', 'books');

/** Wait until the line under the form says the changes were saved. */
async function expectSaved(page: Page): Promise<void> {
  await expect(page.getByTestId('autosave-status')).toHaveAttribute('data-state', 'saved');
}

test('a reader describes a book and finds the description after a reload', async ({ page }) => {
  let aboutUrl = '';
  // The title the book is renamed to is unique too, since the library of the account holds the books of other scenarios
  const renamed = uniqueTitle(RENAMED_WORDS);

  await test.step('open the About tab of a new book', async () => {
    await openLibrary(page);
    const title = await createBook(page, TITLE);
    const bookId = new URL(page.url()).pathname.split('/')[2] ?? '';
    aboutUrl = `/books/${bookId}/about`;
    await page.goto(aboutUrl);
    await expect(page.getByLabel(MESSAGES.about.fields.title, { exact: true })).toHaveValue(title);
  });

  await test.step('change the title and see it saved by itself, and kept after a reload', async () => {
    await page.getByLabel(MESSAGES.about.fields.title, { exact: true }).fill(renamed);
    await expectSaved(page);
    await page.reload();
    await expect(page.getByLabel(MESSAGES.about.fields.title, { exact: true })).toHaveValue(
      renamed,
    );
  });

  await test.step('add a contributor and a language, and keep them after a reload', async () => {
    await page.getByRole('button', { name: MESSAGES.about.contributors.add }).click();
    await page.getByLabel(MESSAGES.about.contributors.name, { exact: true }).fill('Н. П. Соколовъ');
    await page.getByLabel(MESSAGES.about.fields.languages, { exact: true }).fill('rus');
    await expectSaved(page);
    await page.reload();
    await expect(page.getByLabel(MESSAGES.about.contributors.name, { exact: true })).toHaveValue(
      'Н. П. Соколовъ',
    );
    await expect(page.getByLabel(MESSAGES.about.contributors.role, { exact: true })).toHaveValue(
      'aut',
    );
    await expect(page.getByLabel(MESSAGES.about.fields.languages, { exact: true })).toHaveValue(
      'rus',
    );
  });

  await test.step('hold back a language code the server would refuse and say why', async () => {
    await page.getByLabel(MESSAGES.about.fields.languages, { exact: true }).fill('ru');
    await expect(page.getByText(MESSAGES.about.problems['language-code'])).toBeVisible();
    await expect(page.getByTestId('autosave-status')).toHaveAttribute('data-state', 'invalid');
    await page.getByLabel(MESSAGES.about.fields.languages, { exact: true }).fill('rus bel');
    await expectSaved(page);
    await expect(page.getByText(MESSAGES.about.problems['language-code'])).toHaveCount(0);
  });

  await test.step('choose the image policy and keep the choice after a reload', async () => {
    await page
      .getByRole('radio', { name: MESSAGES.about.imagePolicy.options.lossless.label })
      .check();
    await expectSaved(page);
    await page.reload();
    await expect(
      page.getByRole('radio', { name: MESSAGES.about.imagePolicy.options.lossless.label }),
    ).toBeChecked();
    await expect(page.getByText(MESSAGES.about.imagePolicy.note)).toBeVisible();
  });

  await test.step('see the library card with the ten stages and the next one', async () => {
    await page.goto('/books');
    const card = page.getByTestId('book-card').filter({ hasText: renamed });
    await expect(card).toBeVisible();
    await expect(card.getByTestId('stage-segment')).toHaveCount(STAGE_COUNT);
    await expect(card.getByTestId('next-stage')).toContainText(MESSAGES.stages.names.import);
  });

  await test.step('delete the book from the tab after the confirmation', async () => {
    await page.goto(aboutUrl);
    await page.getByRole('button', { name: MESSAGES.about.delete }).click();
    await expect(page.getByText(MESSAGES.books.delete.title)).toBeVisible();
    await page.getByRole('button', { name: MESSAGES.books.delete.submit, exact: true }).click();
    await expect(page).toHaveURL(/\/books(\?.*)?$/);
    await expect(page.getByTestId('book-card').filter({ hasText: renamed })).toHaveCount(0);
  });
});

/** Tell whether the directory of a book is on the disk of the server. */
function directoryExists(bookId: string): Promise<boolean> {
  return access(path.join(booksDir(), bookId)).then(
    () => true,
    () => false,
  );
}

test('deleting a book removes it from the library and from the disk and leaves its neighbour open', async ({
  page,
}) => {
  await openLibrary(page);
  const doomed = await createBook(page, 'A book to delete');
  const doomedId = openBookId(page);
  await openLibrary(page);
  const kept = await createBook(page, 'A book to keep');
  const keptId = openBookId(page);

  await test.step('both books have a directory on the disk and a card in the library', async () => {
    expect(await directoryExists(doomedId)).toBe(true);
    expect(await directoryExists(keptId)).toBe(true);
    await page.goto('/books');
    await expect(page.getByTestId('book-card').filter({ hasText: doomed })).toHaveCount(1);
    await expect(page.getByTestId('book-card').filter({ hasText: kept })).toHaveCount(1);
  });

  await test.step('the book is deleted after the confirmation and leaves the library', async () => {
    await page.goto(`/books/${doomedId}/about`);
    await page.getByRole('button', { name: MESSAGES.about.delete }).click();
    await page.getByRole('button', { name: MESSAGES.books.delete.submit, exact: true }).click();
    await expect(page).toHaveURL(/\/books(\?.*)?$/);
    await expect(page.getByTestId('book-card').filter({ hasText: doomed })).toHaveCount(0);
    await expect(page.getByTestId('book-card').filter({ hasText: kept })).toHaveCount(1);
  });

  await test.step('the server no longer knows the book and its directory is gone', async () => {
    expect((await page.request.get(`/api/v1/books/${doomedId}`)).status()).toBe(404);
    expect(await directoryExists(doomedId)).toBe(false);
  });

  await test.step('the neighbouring book is still on the disk and opens', async () => {
    expect(await directoryExists(keptId)).toBe(true);
    await page.goto(`/books/${keptId}/about`);
    await expect(page.getByLabel(MESSAGES.about.fields.title, { exact: true })).toHaveValue(kept);
  });
});
