import { expect } from '@playwright/test';
import { MESSAGES } from '../src/shared/messages';
import {
  createBook,
  markPagesAsText,
  openBookId,
  openLibrary,
  snap,
  uploadFolder,
  waitForIdleJobs,
  writeCleanPageFolder,
} from './support/account';
import { test } from './support/fixtures';
import { runPages, useClassicalLayout, useStepParams } from './support/page-work';

/**
 * A real scan read and set anew in type, then bound: every stage of the book runs on the page in the default order, the
 * Typesetting stage sets the text Recognition read, and the editions under its run bind the book as a PDF, an EPUB and
 * a DjVu, which the links download in the media type of each. Set again in the modern spelling, the page leaves the
 * editions behind.
 */

const TIMEOUT_MS = 300_000;
// The step that sets a page in type
const SET_PAGE = 'typesetting.page';
// The stages a page passes through before it is set, in the default order of the book
const STAGES_BEFORE = ['geometry', 'layout', 'background', 'cleanup', 'recognition'] as const;
const MEDIA_TYPES = {
  pdf: 'application/pdf',
  epub: 'application/epub+zip',
  djvu: 'image/vnd.djvu',
} as const;
// The first bytes of each file: the header of a PDF, the zip an EPUB is and the IFF form of a DjVu document
const MAGIC = { pdf: '%PDF', epub: 'PK', djvu: 'AT&TFORM' } as const;
test.use({ viewport: { width: 1440, height: 1050 } });

test('a reader sets a real scan in type and downloads it as a PDF, an EPUB and a DjVu', async ({
  page,
}) => {
  test.setTimeout(TIMEOUT_MS);

  const folder = await writeCleanPageFolder();
  await openLibrary(page);
  await createBook(page, 'Set anew');
  await uploadFolder(page, folder, 1);
  await markPagesAsText(page);

  const id = openBookId(page);
  await useClassicalLayout(page);

  for (const stage of STAGES_BEFORE) {
    await page.goto(`/books/${id}/stages/${stage}`);
    await expect(page.getByTestId('strip-page')).toHaveCount(1);
    await runPages(page);
  }

  await page.goto(`/books/${id}/stages/typesetting`);
  await expect(page.getByTestId('strip-page')).toHaveCount(1);
  const editions = page.getByTestId('editions');
  await expect(editions).toBeVisible();
  await expect(page.getByTestId('download-pdf')).toHaveCount(0);

  await runPages(page);
  await waitForIdleJobs(page, id);
  await expect(page.getByTestId('viewer-canvas')).toHaveAttribute('data-state', 'ready');

  for (const format of ['pdf', 'epub', 'djvu'] as const) {
    await page.getByTestId(`bind-${format}`).click();
    await waitForIdleJobs(page, id);
    const link = page.getByTestId(`download-${format}`);
    await expect(link).toBeVisible();
    await expect(page.getByTestId(`edition-details-${format}`)).toContainText('1 page');

    const response = await page.request.get((await link.getAttribute('href')) ?? '');
    expect(response.ok()).toBe(true);
    expect(response.headers()['content-type']).toBe(MEDIA_TYPES[format]);
    expect((await response.body()).subarray(0, MAGIC[format].length).toString()).toBe(
      MAGIC[format],
    );
    await snap(page, `typesetting-${format}-bound`);
  }
  await expect(page.getByTestId('edition-outdated-pdf')).toHaveCount(0);

  await useStepParams(page, 'typesetting', SET_PAGE, { spelling: 'modern' });
  await page.reload();
  await runPages(page);
  await waitForIdleJobs(page, id);

  await expect(page.getByText(MESSAGES.processing.footer.allClear)).toBeVisible();
  await expect(page.getByTestId('edition-outdated-pdf')).toBeVisible();

  // The page is opened again, so the viewer draws the version just set rather than the one it held
  await page.reload();
  await expect(page.getByTestId('viewer-canvas')).toHaveAttribute('data-state', 'ready');
  await snap(page, 'typesetting-modern-spelling');
});
