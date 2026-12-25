import { rm } from 'node:fs/promises';
import path from 'node:path';
import { expect } from '@playwright/test';
import { MESSAGES } from '@/shared/messages';
import {
  createBook,
  openImportStage,
  openLibrary,
  uploadedPageName,
  uploadFolder,
  writePagesFolder,
} from './support/account';
import { test } from './support/fixtures';
import { pageIds } from './support/page-work';
import { withAnyText } from './support/texts';

/**
 * The Import stage of a book with files: the list with its counts, the panel of the chosen file, a scan opened large
 * on the canvas, the way to the Order stage with the file named in the address, and the deletion of a file.
 */

const FILES = 4;
// The files of the folder the scenario uploads, by the names the book gives them
const FILE_NAMES = Array.from({ length: FILES }, (_, index) => uploadedPageName(index + 1));
const FIRST_FILE = uploadedPageName(1);
const THIRD_FILE = uploadedPageName(3);

test('the Import stage lists the files, opens their scans and leads on to Order', async ({
  page,
}) => {
  const folder = await writePagesFolder(FILES);
  let importPath = '';

  await test.step('upload a folder into a new book', async () => {
    await openLibrary(page);
    await createBook(page, 'A book of files');
    await uploadFolder(page, folder, FILES);
    importPath = new URL(page.url()).pathname;
  });

  await test.step('the list counts the files and their scans', async () => {
    await expect(page.getByTestId('files-summary')).toContainText(
      withAnyText((size) => MESSAGES.import.files.summary(FILES, FILES, size)),
    );
    await expect(page.getByTestId('source-name')).toHaveText(FILE_NAMES);
  });

  await test.step('the first file is chosen, and its panel states what it is', async () => {
    const panel = page.getByTestId('stage-panel');
    await expect(page.getByTestId('source-row').first()).toHaveAttribute('aria-pressed', 'true');
    await expect(panel).toContainText(FIRST_FILE);
    await expect(panel).toContainText(MESSAGES.import.files.kinds.png);
    await expect(panel).toContainText(MESSAGES.import.panel.imported);
    await expect(page.getByTestId('file-pages')).toContainText(
      MESSAGES.import.panel.becamePages(1, 1, '1'),
    );
    await expect(page.getByTestId('scan-tile')).toHaveCount(1);
  });

  await test.step('choosing a file is in the address and survives a reload', async () => {
    await page.getByTestId('source-row').nth(2).click();
    await expect(page).toHaveURL(/[?&]source=/);
    await expect(page.getByTestId('stage-panel')).toContainText(THIRD_FILE);

    await page.reload();
    await expect(page.getByTestId('source-row').nth(2)).toHaveAttribute('aria-pressed', 'true');
    await expect(page.getByTestId('stage-panel')).toContainText(THIRD_FILE);
  });

  await test.step('a scan opens large on the canvas and the way back keeps the file', async () => {
    await page.getByTestId('scan-tile').click();
    await expect(page).toHaveURL(/[?&]scan=/);
    await expect(page.getByTestId('scan-viewer')).toBeVisible();
    await expect(page.getByTestId('viewer-canvas')).toHaveAttribute('data-state', 'ready');
    await expect(page.getByTestId('scan-caption')).toHaveText(MESSAGES.import.viewer.caption(1, 1));
    // The panel of the file stays beside the large scan
    await expect(page.getByTestId('stage-panel')).toContainText(THIRD_FILE);

    await page.getByTestId('scan-back').click();
    await expect(page).not.toHaveURL(/[?&]scan=/);
    await expect(page.getByTestId('scan-grid')).toBeVisible();
    await expect(page.getByTestId('source-row').nth(2)).toHaveAttribute('aria-pressed', 'true');
  });

  await test.step('the pages of the file are shown in Order with the file in the address', async () => {
    const sourceId = new URL(page.url()).searchParams.get('source');
    expect(sourceId).not.toBeNull();

    await page.getByRole('link', { name: MESSAGES.import.panel.showInOrder }).click();
    await expect(page).toHaveURL(new RegExp(`/stages/page-order\\?source=${sourceId}$`));
    await expect(page.getByTestId('stage-title')).toHaveText(MESSAGES.stages.names['page-order']);

    await page.goto(importPath);
    await openImportStage(page);
    await page.getByTestId('source-row').nth(1).click();
    await page.getByRole('link', { name: MESSAGES.import.panel.moveElsewhere }).click();
    await expect(page).toHaveURL(/\/stages\/page-order\?source=/);
  });

  await test.step('a file is deleted only after the question, which says what becomes of its pages', async () => {
    await openImportStage(page);
    await page.getByTestId('source-row').nth(3).click();
    await page.getByRole('button', { name: MESSAGES.book.sources.remove }).click();
    const dialog = page.getByRole('dialog');
    await expect(dialog).toContainText(
      withAnyText((name) => MESSAGES.book.sources.removeDescription(name, 1)),
    );

    await dialog.getByRole('button', { name: MESSAGES.common.cancel }).click();
    await expect(page.getByTestId('source-name')).toHaveCount(FILES);

    await page.getByRole('button', { name: MESSAGES.book.sources.remove }).click();
    await page.getByRole('button', { name: MESSAGES.book.sources.removeSubmit }).click();
    await expect(page.getByTestId('source-name')).toHaveCount(FILES - 1);
    await expect(page.getByTestId('files-summary')).toContainText(
      withAnyText((size) => MESSAGES.import.files.summary(FILES - 1, FILES - 1, size)),
    );
    // The pages cut from the file stay in the book
    expect(await pageIds(page)).toHaveLength(FILES);
  });

  await rm(path.dirname(folder), { recursive: true, force: true });
});
