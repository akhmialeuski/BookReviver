import { mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { expect } from '@playwright/test';
import { MESSAGES } from '@/shared/messages';
import { confirmationLink, PASSWORD, uniqueTitle } from './support/account';
import { ownAccountTest as test } from './support/fixtures';
import { pageIds } from './support/page-work';
import { solidPng } from './support/png';
import { withAnyText } from './support/texts';

/**
 * The first journey of a reader: register, confirm the address from the mailed link, sign in, create a book, drop a
 * first file on the empty Import stage, add a folder of page images with a system file and an unsupported file in it
 * through the dialog, rearrange it, and see the files of the book, their scans and the pages once the import has run.
 */

const PAGE_SIZE = 40;
const COVER_COLOR = [120, 60, 20] as const;

// The names of the files the scenario writes, which the interface shows back as the reader gave them
const COVER = 'cover.png';
const FOLDER = 'book';
const FIRST_VOLUME = 'vol1';
const SECOND_VOLUME = 'vol2';
const ONE = '1.png';
const TWO = '2.png';
const TEN = '10.png';
const A_ONE = 'a-1.png';
const A_TWO = 'a-2.png';
const BROKEN = 'broken.png';
const THUMBNAILS = 'Thumbs.db';
const RESOURCE_FORK = '._1.png';
const NOTES = 'notes.txt';

// Page images by their folder and name, each with a colour of its own so none repeats another
const PAGES: ReadonlyArray<readonly [string, string, readonly [number, number, number]]> = [
  [FIRST_VOLUME, ONE, [200, 40, 40]],
  [FIRST_VOLUME, TWO, [40, 200, 40]],
  [FIRST_VOLUME, TEN, [40, 40, 200]],
  [SECOND_VOLUME, A_ONE, [200, 200, 40]],
  [SECOND_VOLUME, A_TWO, [40, 200, 200]],
];

/** The path that the book gives a file of the chosen folder, which starts with the name of the folder. */
function inFolder(volume: string, name?: string): string {
  return name === undefined ? `${FOLDER}/${volume}` : `${FOLDER}/${volume}/${name}`;
}

/** Write the folder the scenario uploads and return its path. */
async function writeBookFolder(): Promise<string> {
  const root = path.join(await mkdtemp(path.join(tmpdir(), 'bookreviver-')), FOLDER);
  await mkdir(path.join(root, FIRST_VOLUME), { recursive: true });
  await mkdir(path.join(root, SECOND_VOLUME), { recursive: true });
  for (const [volume, name, color] of PAGES) {
    await writeFile(path.join(root, volume, name), solidPng(PAGE_SIZE, PAGE_SIZE, color));
  }
  // A page the server cannot read, two system files and a file of a type no source can be
  await writeFile(path.join(root, SECOND_VOLUME, BROKEN), 'this is not an image');
  await writeFile(path.join(root, FIRST_VOLUME, THUMBNAILS), 'thumbnails');
  await writeFile(path.join(root, FIRST_VOLUME, RESOURCE_FORK), 'resource fork');
  await writeFile(path.join(root, SECOND_VOLUME, NOTES), 'not a page');
  return root;
}

test('a reader uploads a folder and sees the book with its pages', async ({ page }) => {
  const folder = await writeBookFolder();
  const email = `reader-${Date.now()}@example.com`;

  await test.step('a visitor is sent to the sign-in page', async () => {
    await page.goto('/books');
    await expect(page).toHaveURL(/\/sign-in\?redirect=%2Fbooks$/);
  });

  await test.step('register and confirm the address from the mailed link', async () => {
    await page.getByRole('link', { name: MESSAGES.auth.signIn.register }).click();
    // Both screens have an "Email address" field, so without this wait the text goes into the sign-in form that is
    // still on the screen and the register form then opens empty. The card title is a div, not a heading.
    await expect(page.getByText(MESSAGES.auth.register.title, { exact: true })).toBeVisible();
    await page.getByLabel(MESSAGES.auth.fields.email).fill(email);
    await page.getByLabel(MESSAGES.auth.fields.password).fill(PASSWORD);
    await page.getByRole('button', { name: MESSAGES.auth.register.submit }).click();
    await expect(page.getByText(MESSAGES.auth.register.doneTitle)).toBeVisible();

    const link = await confirmationLink(email);
    await page.goto(new URL(link).pathname + new URL(link).search);
    await expect(page.getByText(MESSAGES.auth.verify.done)).toBeVisible();
  });

  await test.step('sign in and create a book', async () => {
    await page.getByRole('link', { name: MESSAGES.auth.verify.signIn }).click();
    await page.getByLabel(MESSAGES.auth.fields.email).fill(email);
    await page.getByLabel(MESSAGES.auth.fields.password).fill(PASSWORD);
    await page.getByRole('button', { name: MESSAGES.auth.signIn.submit }).click();
    await expect(page.getByRole('heading', { name: MESSAGES.books.title })).toBeVisible();
    await expect(page.getByText(MESSAGES.books.empty)).toBeVisible();

    await page.getByRole('button', { name: MESSAGES.books.create.open }).click();
    const title = uniqueTitle('An old primer');
    await page.getByLabel(MESSAGES.books.create.titleLabel, { exact: true }).fill(title);
    await page.getByRole('button', { name: MESSAGES.books.create.submit }).click();
    await expect(page.getByRole('heading', { name: title, exact: true })).toBeVisible();
    await expect(page).toHaveURL(/\/books\/[^/]+\/stages\/import$/);
  });

  await test.step('the Import stage has no files yet and the book waits for pages', async () => {
    await expect(page.getByTestId('import-empty')).toBeVisible();
    await expect(page.getByText(MESSAGES.upload.dropHere)).toBeVisible();
    await expect(page.getByTestId('panel-page')).toContainText(MESSAGES.import.empty.tipsTitle);
    await expect(page.getByTestId('stage-page-order')).toHaveAttribute('data-status', 'waiting');
  });

  await test.step('a file dropped on the empty stage is imported without a dialog', async () => {
    // A synthetic drop has no folder entries, so the zone reads the plain file, as it does for a dropped file
    const dropped = await page.evaluateHandle(
      ({ bytes, name }) => {
        const transfer = new DataTransfer();
        transfer.items.add(new File([new Uint8Array(bytes)], name, { type: 'image/png' }));
        return transfer;
      },
      { bytes: Array.from(solidPng(PAGE_SIZE, PAGE_SIZE, COVER_COLOR)), name: COVER },
    );
    await page.getByTestId('drop-zone').dispatchEvent('drop', { dataTransfer: dropped });

    await expect(page.getByTestId('source-name')).toHaveText([COVER], { timeout: 60_000 });
    await expect(page.getByRole('dialog')).toHaveCount(0);
    await expect(page.getByTestId('import-row')).toHaveCount(0);
    await expect(page.getByTestId('files-summary')).toContainText(
      withAnyText((size) => MESSAGES.import.files.summary(1, 1, size)),
    );
  });

  await test.step('choose the folder and check the list before sending', async () => {
    await page.getByRole('button', { name: MESSAGES.upload.open }).click();
    await page.getByTestId('folder-input').setInputFiles(folder);

    // Natural order: 10 comes after 2, and the folders follow each other
    await expect(page.getByTestId('file-name')).toHaveText([ONE, TWO, TEN, A_ONE, A_TWO, BROKEN]);
    await expect(
      page.getByText(withAnyText((size) => MESSAGES.upload.review.title(6, size))),
    ).toBeVisible();

    // The two system files and the text file are named and not sent
    await page.getByTestId('skipped-files').getByText(MESSAGES.upload.skipped.title(3)).click();
    const skipped = page.getByTestId('skipped-files');
    await expect(skipped).toContainText(inFolder(FIRST_VOLUME, THUMBNAILS));
    await expect(skipped).toContainText(inFolder(FIRST_VOLUME, RESOURCE_FORK));
    await expect(skipped).toContainText(MESSAGES.upload.skipped.reasons['system-file']);
    await expect(skipped).toContainText(inFolder(SECOND_VOLUME, NOTES));
    await expect(skipped).toContainText(MESSAGES.upload.skipped.reasons['unsupported-type']);
  });

  await test.step('take out a file and move a folder', async () => {
    await page.getByRole('button', { name: MESSAGES.upload.review.remove(A_TWO) }).click();
    await expect(
      page.getByText(withAnyText((size) => MESSAGES.upload.review.title(5, size))),
    ).toBeVisible();

    await page
      .getByRole('button', { name: MESSAGES.upload.review.moveFolderUp(inFolder(SECOND_VOLUME)) })
      .click();
    await expect(page.getByTestId('file-name')).toHaveText([A_ONE, BROKEN, ONE, TWO, TEN]);
  });

  await test.step('send and follow the import to its end', async () => {
    await page.getByRole('button', { name: MESSAGES.upload.submit(5) }).click();
    await expect(page.getByRole('dialog')).toHaveCount(0);

    // The report lists the files the import rejected and stays under the list until it is closed
    const rejected = page.getByTestId('rejected-files');
    await expect(rejected).toContainText(inFolder(SECOND_VOLUME, BROKEN), { timeout: 60_000 });
    await expect(rejected).toContainText(MESSAGES.importJob.reasons.unreadable);
    await expect(page.getByTestId('import-row')).toHaveCount(0);
  });

  await test.step('the book lists its files in the order that was chosen, and counts their pages', async () => {
    expect(await pageIds(page)).toHaveLength(5);
    await expect(page.getByTestId('source-name')).toHaveText([
      COVER,
      inFolder(SECOND_VOLUME, A_ONE),
      inFolder(FIRST_VOLUME, ONE),
      inFolder(FIRST_VOLUME, TWO),
      inFolder(FIRST_VOLUME, TEN),
    ]);
    await expect(page.getByTestId('files-summary')).toContainText(
      withAnyText((size) => MESSAGES.import.files.summary(5, 5, size)),
    );
  });

  await test.step('choose a file to see its scans and what became of its pages', async () => {
    // The first file is chosen until another is
    await expect(page.getByTestId('source-row').first()).toHaveAttribute('aria-pressed', 'true');

    await page.getByTestId('source-row').nth(2).click();
    await expect(page).toHaveURL(/[?&]source=/);
    await expect(page.getByTestId('source-row').nth(2)).toHaveAttribute('aria-pressed', 'true');
    await expect(page.getByTestId('stage-panel')).toContainText(inFolder(FIRST_VOLUME, ONE));
    await expect(page.getByTestId('file-pages')).toContainText(
      MESSAGES.import.panel.becamePages(1, 1, '3'),
    );
    await expect(page.getByTestId('scan-tile')).toHaveCount(1);
    await expect(page.getByRole('img', { name: MESSAGES.book.scans.label(1) })).toBeVisible();
  });

  await test.step('close the report of the import', async () => {
    await page
      .getByTestId('import-status')
      .getByRole('button', { name: MESSAGES.importJob.dismiss })
      .click();
    await expect(page.getByTestId('import-status')).toHaveCount(0);
    // Closing deletes the rejected file on the server, so the report does not come back, and the book keeps its files
    await page.reload();
    await expect(page.getByTestId('source-row')).toHaveCount(5);
    await expect(page.getByTestId('import-status')).toHaveCount(0);
  });

  await test.step('sign out closes the book again', async () => {
    await page.getByRole('button', { name: MESSAGES.workspace.header.accountMenu }).click();
    await page.getByRole('menuitem', { name: MESSAGES.auth.signOut }).click();
    await expect(page).toHaveURL(/\/sign-in/);
    await page.goBack();
    await expect(page).toHaveURL(/\/sign-in\?redirect=/);
  });

  await rm(path.dirname(folder), { recursive: true, force: true });
});
