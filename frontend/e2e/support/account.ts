import { randomUUID } from 'node:crypto';
import { existsSync } from 'node:fs';
import { copyFile, mkdir, mkdtemp, readFile, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { expect, type Page, test } from '@playwright/test';
import { MESSAGES } from '@/shared/messages';
import { DEFAULT_LANDING } from '../../src/features/auth/redirect';
import { CSRF_COOKIE_NAME, CSRF_HEADER_NAME } from '../../src/shared/http/csrf';
import { workerServer } from './env';
import { platePng, sheetPng, solidPng } from './png';

/**
 * The steps every scenario starts with: a confirmed account that is signed in, a book, and a folder of page images
 * uploaded into it.
 *
 * The first journey in `upload.spec.ts` walks through these steps screen by screen. The later scenarios only need
 * their result, so they take it from here and spend their time on what they are about.
 */

export const PASSWORD = 'correct horse battery staple';
const PAGE_SIZE = 40;
const IMPORT_TIMEOUT_MS = 60_000;
const JOBS_TIMEOUT_MS = 90_000;
// The most pages one batch request adds, which is the limit of the server
const PAGES_PER_BATCH = 1000;
// Hex digits of the random suffix of a title, enough that two titles of one run never share it
const SUFFIX_LENGTH = 8;
// The checkout the frontend lies in, which holds the downloaded models and the scans of the tests of the backend
const REPOSITORY = path.resolve(process.cwd(), '..');
// The pinned Docling Heron graph that `bookreviver-models` downloads, and a real page of an old book
const HERON_MODEL = path.join(REPOSITORY, 'data/models/heron.onnx');
const CLEAN_PAGE_SCAN = path.join(REPOSITORY, 'tests/harness/data/book_clean_page.jpg');

/**
 * Wait for a mail to the given address in the server log and return the link of the given page that it holds.
 *
 * The log mailer writes one record for each mail, which begins with `Mail to <address>:` and holds the whole body, so
 * the link is read from the record of that address and never from whatever mail was written last, even though the
 * scenarios of one worker, which share its server, run one after another.
 *
 * @param email The address the mail was sent to.
 * @param route The page the link opens, such as `verify-email` or `reset-password`.
 */
export async function mailedLink(email: string, route: string): Promise<string> {
  const linkPattern = new RegExp(`https?://\\S+/${route}\\?token=\\S+`);
  const recordStart = `Mail to ${email}:`;
  let link = '';

  await expect
    .poll(async () => {
      const log = await readFile(workerServer().log, 'utf8').catch(() => '');
      // Each record starts at its own "Mail to", so a chunk of the log never holds the link of another record
      const records = log.split(/(?=Mail to )/).filter((record) => record.startsWith(recordStart));
      link = records.map((record) => record.match(linkPattern)?.[0] ?? '').findLast(Boolean) ?? '';
      return link;
    })
    .not.toBe('');

  return link;
}

/** Wait for the mail of the registration of the given address and return the confirmation link it holds. */
export function confirmationLink(email: string): Promise<string> {
  return mailedLink(email, 'verify-email');
}

/**
 * Register a new reader, confirm the address from the mailed link and sign in.
 *
 * @returns The address the reader registered with, so another browser can sign in as the same account.
 */
export async function registerAndSignIn(page: Page): Promise<string> {
  const email = `reader-${Date.now()}-${Math.floor(Math.random() * 1e6)}@example.com`;
  await page.goto('/register');
  await page.getByLabel(MESSAGES.auth.fields.email).fill(email);
  await page.getByLabel(MESSAGES.auth.fields.password).fill(PASSWORD);
  await page.getByRole('button', { name: MESSAGES.auth.register.submit }).click();
  await expect(page.getByText(MESSAGES.auth.register.doneTitle)).toBeVisible();

  const link = await confirmationLink(email);
  await page.goto(new URL(link).pathname + new URL(link).search);
  await expect(page.getByText(MESSAGES.auth.verify.done)).toBeVisible();

  await page.getByRole('link', { name: MESSAGES.auth.verify.signIn }).click();
  await page.getByLabel(MESSAGES.auth.fields.email).fill(email);
  await page.getByLabel(MESSAGES.auth.fields.password).fill(PASSWORD);
  await page.getByRole('button', { name: MESSAGES.auth.signIn.submit }).click();
  await expect(page.getByRole('heading', { name: MESSAGES.books.title })).toBeVisible();
  return email;
}

/** Sign in with an address that was registered earlier, such as from a second browser of the same reader. */
export async function signIn(page: Page, email: string): Promise<void> {
  await page.goto('/sign-in');
  await page.getByLabel(MESSAGES.auth.fields.email).fill(email);
  await page.getByLabel(MESSAGES.auth.fields.password).fill(PASSWORD);
  await page.getByRole('button', { name: MESSAGES.auth.signIn.submit }).click();
  await expect(page.getByRole('heading', { name: MESSAGES.books.title })).toBeVisible();
}

/**
 * Open the list of the books of the signed-in reader, where `registerAndSignIn` leaves the page.
 *
 * A scenario that runs with the account of its worker starts here, since the context is signed in already and no
 * registration has taken the page to the list.
 */
export async function openLibrary(page: Page): Promise<void> {
  await page.goto(DEFAULT_LANDING);
  await expect(page.getByRole('heading', { name: MESSAGES.books.title })).toBeVisible();
}

/**
 * Make a title that no other scenario of the run produces, by appending a random suffix to the given words.
 *
 * The scenarios of a worker share the library of its account, and Playwright matches a role name
 * or a text as a substring unless it is exact, so two books titled "A long book" and "A long book to resume" would
 * answer to one locator. A scenario that needs a second title of its own, such as the one a book is renamed to, takes
 * it from here.
 *
 * @param title The words of the title that a reader of the scenario recognises the book by.
 */
export function uniqueTitle(title: string): string {
  return `${title} ${randomUUID().slice(0, SUFFIX_LENGTH)}`;
}

/**
 * Create a book with a title, which opens on its first stage with the title in the header.
 *
 * The title gets a suffix of its own (see `uniqueTitle`), so the book never collides with a book of another scenario
 * of the same account.
 *
 * @param title The words of the title, without the suffix.
 * @returns The title the book was created with. A scenario that finds the book by its title, in a heading, a card or a
 * field, takes the title from here and never repeats the words it passed in.
 */
export async function createBook(page: Page, title: string): Promise<string> {
  const unique = uniqueTitle(title);
  await page.getByRole('button', { name: MESSAGES.books.create.open }).click();
  await page.getByLabel(MESSAGES.books.create.titleLabel, { exact: true }).fill(unique);
  await page.getByRole('button', { name: MESSAGES.books.create.submit }).click();
  await expect(page.getByRole('heading', { name: unique, exact: true })).toBeVisible();
  return unique;
}

// The folder that writePagesFolder writes, whose name the book puts before the name of each of its files
const PAGES_FOLDER = 'book';

/** The name of the image of a page that writePagesFolder writes, numbered from one. */
function pageFileName(number: number): string {
  return `page-${String(number).padStart(2, '0')}.png`;
}

/** The name the book gives the image of a page from the folder of writePagesFolder, with the folder before it. */
export function uploadedPageName(number: number): string {
  return `${PAGES_FOLDER}/${pageFileName(number)}`;
}

/**
 * Write a folder of solid-colour page images, `page-01.png`, `page-02.png` and so on, and return its path.
 *
 * @param count Number of pages.
 */
export async function writePagesFolder(count: number): Promise<string> {
  const root = path.join(await mkdtemp(path.join(tmpdir(), 'bookreviver-')), PAGES_FOLDER);
  await mkdir(root, { recursive: true });
  for (let number = 1; number <= count; number += 1) {
    // A colour of its own for every page, so the server does not take one for a duplicate of another
    const color = [(number * 37) % 256, (number * 91) % 256, (number * 53) % 256] as const;
    await writeFile(
      path.join(root, pageFileName(number)),
      solidPng(PAGE_SIZE, PAGE_SIZE + number, color),
    );
  }
  return root;
}

const PLATE_SCAN_SIZE = { width: 420, height: 580 };

/**
 * Write a folder of four scans, a solid page, a plate in colour, a plate in black and white and another solid page, in
 * that order, and return its path. The solid pages show no picture, and a plate is a picture of continuous tones that
 * covers most of the page, which the detection of the content of the pages tells from text.
 */
export async function writeMixedFolder(): Promise<string> {
  const root = path.join(await mkdtemp(path.join(tmpdir(), 'bookreviver-')), 'mixed');
  await mkdir(root, { recursive: true });
  const pages = [
    solidPng(PAGE_SIZE, PAGE_SIZE + 1, [228, 208, 164]),
    platePng(PLATE_SCAN_SIZE.width, PLATE_SCAN_SIZE.height, 5, true),
    platePng(PLATE_SCAN_SIZE.width, PLATE_SCAN_SIZE.height, 3),
    solidPng(PAGE_SIZE, PAGE_SIZE + 2, [220, 200, 150]),
  ];
  for (const [index, content] of pages.entries()) {
    await writeFile(path.join(root, `page-${String(index + 1).padStart(2, '0')}.png`), content);
  }
  return root;
}

const SHEET_SCAN_SIZE = { width: 420, height: 580 };

/**
 * Write a folder of scans of a sheet of paper with lines of words on a dark binding, which the Geometry stage can find,
 * straighten and cut to the frame of its words, and return its path.
 *
 * @param count Number of scans.
 * @param options `scale` makes the scans larger, with the words on them larger in step, and `dust` puts that many specks
 * of dust on the paper of each.
 */
export async function writeSheetsFolder(
  count: number,
  { scale = 1, dust = 0 }: { scale?: number; dust?: number } = {},
): Promise<string> {
  const root = path.join(await mkdtemp(path.join(tmpdir(), 'bookreviver-')), 'sheets');
  await mkdir(root, { recursive: true });
  for (let number = 1; number <= count; number += 1) {
    await writeFile(
      path.join(root, `sheet-${String(number).padStart(2, '0')}.png`),
      sheetPng(SHEET_SCAN_SIZE.width * scale, SHEET_SCAN_SIZE.height * scale, number * 7919, {
        textScale: scale,
        dust,
      }),
    );
  }
  return root;
}

/** The size in pixels of a scan of a sheet, and the scale of the text on it, which is 1 unless given. */
interface SheetScan {
  width: number;
  height: number;
  textScale?: number;
}

/** Write a folder with one scan for each sheet, numbered in order, and return its path. */
async function writeSheetScans(name: string, sheets: readonly SheetScan[]): Promise<string> {
  const root = path.join(await mkdtemp(path.join(tmpdir(), 'bookreviver-')), name);
  await mkdir(root, { recursive: true });

  for (const [index, { width, height, textScale = 1 }] of sheets.entries()) {
    await writeFile(
      path.join(root, `sheet-${String(index + 1).padStart(2, '0')}.png`),
      sheetPng(Math.round(width), Math.round(height), (index + 1) * 7919, { textScale }),
    );
  }

  return root;
}

/**
 * Write a folder of scans of sheets with lines of words, each taken at its own scale of the text as a scan and a
 * photograph of one book are, and return its path. A scan of a larger scale is larger by the same factor, so the sheet and
 * its words keep their proportions and only the size of the text differs.
 *
 * @param scales The scale of the text of each scan, such as `[1, 1.2]`.
 */
export async function writeScaledSheetsFolder(scales: readonly number[]): Promise<string> {
  const { width, height } = SHEET_SCAN_SIZE;
  return writeSheetScans(
    'scaled-sheets',
    scales.map((scale) => ({ width: width * scale, height: height * scale, textScale: scale })),
  );
}

/**
 * Write a folder of scans of sheets with lines of words at one scale of the text, each as many times as high as the
 * sheet as its stretch says, and return its path. A taller scan holds more lines of the same words, as a page of a book
 * whose text runs longer does, so its block of text is taller while its type keeps its size.
 *
 * @param stretches The height of each scan as a multiple of the height of the sheet, such as `[1, 1.3]`.
 */
export async function writeTallSheetsFolder(stretches: readonly number[]): Promise<string> {
  const { width, height } = SHEET_SCAN_SIZE;
  return writeSheetScans(
    'tall-sheets',
    stretches.map((stretch) => ({ width, height: height * stretch })),
  );
}

/**
 * Write a folder of scans of a sheet of paper whose lines are bent into the gutter, as a page of a thick book is, and
 * return its path.
 *
 * @param count Number of scans.
 * @param bendPx How far the right edge of the scene is moved down.
 */
export async function writeBentSheetsFolder(count: number, bendPx: number): Promise<string> {
  const root = path.join(await mkdtemp(path.join(tmpdir(), 'bookreviver-')), 'bent');
  await mkdir(root, { recursive: true });
  for (let number = 1; number <= count; number += 1) {
    await writeFile(
      path.join(root, `bent-${String(number).padStart(2, '0')}.png`),
      sheetPng(SHEET_SCAN_SIZE.width, SHEET_SCAN_SIZE.height, number * 7919, { bendPx }),
    );
  }
  return root;
}

const SCAN_SIZE = { width: 160, height: 90 };
const TALL_SCAN_SIZE = { width: 60, height: 90 };

/**
 * Write a folder of wide solid-colour scans, which look like open books, and one tall page, and return its path.
 *
 * @param wideScans Number of scans wider than tall.
 */
export async function writeScansFolder(wideScans: number): Promise<string> {
  const root = path.join(await mkdtemp(path.join(tmpdir(), 'bookreviver-')), 'scans');
  await mkdir(root, { recursive: true });
  for (let number = 1; number <= wideScans; number += 1) {
    const color = [(number * 61) % 256, (number * 17) % 256, 200] as const;
    await writeFile(
      path.join(root, `scan-${number}.png`),
      solidPng(SCAN_SIZE.width, SCAN_SIZE.height, color),
    );
  }
  await writeFile(
    path.join(root, 'tall.png'),
    solidPng(TALL_SCAN_SIZE.width, TALL_SCAN_SIZE.height, [10, 200, 30]),
  );
  return root;
}

/** Skip the running test unless the Heron graph is downloaded, since its blocks are what a scenario on a real scan reads. */
export function skipWithoutHeron(): void {
  test.skip(!existsSync(HERON_MODEL), 'Needs the pinned Heron graph.');
}

/** Write a folder that holds one real scan of a page of an old book, `page.jpg`, and return its path. */
export async function writeCleanPageFolder(): Promise<string> {
  const root = path.join(await mkdtemp(path.join(tmpdir(), 'bookreviver-')), 'clean');
  await mkdir(root, { recursive: true });
  await copyFile(CLEAN_PAGE_SCAN, path.join(root, 'page.jpg'));
  return root;
}

/** Return the identifier of the book open in the page, read from its address. */
export function openBookId(page: Page): string {
  const id = new URL(page.url()).pathname.match(/\/books\/([^/]+)/)?.[1];
  if (id === undefined) {
    throw new Error(`No book is open at ${page.url()}.`);
  }
  return id;
}

/** A recipe of a stage as the API gives it: the kind of page it is for, its steps and what is wrong with their order. */
export interface StoredRecipe {
  kind: string;
  steps: { processor_key: string; step_id: string }[];
  order_issues: { kind: string; processor_key: string }[];
}

/**
 * Read the recipe of a kind of page of a stage of the open book. A stage has one recipe for each kind of page, each with
 * steps of its own.
 *
 * @param kind The kind of page the recipe is for, `text` unless the scenario is about another kind.
 */
export async function recipeOf(page: Page, stage: string, kind = 'text'): Promise<StoredRecipe> {
  const response = await page.request.get(
    `/api/v1/books/${openBookId(page)}/stages/${stage}/recipes`,
  );
  const recipe = ((await response.json()) as { items: StoredRecipe[] }).items.find(
    (entry) => entry.kind === kind,
  );
  if (recipe === undefined) {
    throw new Error(`The stage ${stage} has no recipe for pages of the kind ${kind}.`);
  }
  return recipe;
}

/**
 * Read the identifiers of the steps of the recipe of a kind of page of a stage that run a processor, in the order of the
 * recipe. A manual edit is addressed by the identifier of its step, which the saves of a scenario are told apart by.
 *
 * @param kind The kind of page the recipe is for, `text` unless the scenario is about another kind.
 */
export async function stepIdsOf(
  page: Page,
  stage: string,
  processor: string,
  kind = 'text',
): Promise<string[]> {
  return (await recipeOf(page, stage, kind)).steps
    .filter((step) => step.processor_key === processor)
    .map((step) => step.step_id);
}

/** The place a reader left a book at, as the server holds it. */
export interface StoredPlace {
  mode: string;
  stage: string;
  page_id: string | null;
  scan_id: string | null;
  source_id: string | null;
  view: string;
  compare: string;
  filter: string;
  canvas: { zoom: number; centre_x: number; centre_y: number } | null;
  strip_page_id: string | null;
}

/**
 * Read the place the signed-in reader left a book at straight from the server.
 *
 * @returns The status of the answer, and the place when there is one: none for a book the reader has not worked on
 * (204) and for a book that is not theirs (404).
 */
export async function readPlace(
  page: Page,
  bookId: string,
): Promise<{ status: number; place: StoredPlace | null }> {
  const response = await page.request.get(`/api/v1/books/${bookId}/place`);
  const status = response.status();
  return { status, place: status === 200 ? ((await response.json()) as StoredPlace) : null };
}

/**
 * Wait until the book has no job queued or running, as the server counts them.
 *
 * A scenario that changes something a run reads, one change after another, waits with this between them, since the server
 * refuses a run while another is going and the screen cannot know of a job before it is told. The collection of old
 * versions that follows a run is stored with the end of the run, so the list is never empty between the two.
 */
export async function waitForIdleJobs(page: Page, bookId: string): Promise<void> {
  await expect
    .poll(
      async () => {
        const response = await page.request.get(`/api/v1/books/${bookId}/jobs?active=true&size=20`);
        const body = (await response.json()) as { items: unknown[] };
        return body.items.length;
      },
      { timeout: JOBS_TIMEOUT_MS },
    )
    .toBe(0);
}

/** Change a field of the page at a position of the open book straight through the API, as the screen does. */
async function patchPageAt(
  page: Page,
  position: number,
  changes: Record<string, string>,
): Promise<void> {
  const bookId = openBookId(page);
  const listed = await page.request.get(`/api/v1/books/${bookId}/pages?size=100`);
  const items = ((await listed.json()) as { items: { id: string; position: number }[] }).items;
  const target = items.find((item) => item.position === position);
  if (target === undefined) {
    throw new Error(`The book has no page at position ${position}.`);
  }
  const cookies = await page.context().cookies();
  const token = cookies.find((cookie) => cookie.name === CSRF_COOKIE_NAME)?.value ?? '';
  const response = await page.request.patch(`/api/v1/books/${bookId}/pages/${target.id}`, {
    headers: { [CSRF_HEADER_NAME]: token },
    data: changes,
  });
  expect(response.ok()).toBe(true);
}

/** Change the kind of the page at a position of the open book, as the Order stage does, straight through the API. */
export async function setKind(page: Page, position: number, kind: string): Promise<void> {
  await patchPageAt(page, position, { kind });
}

/**
 * Say by hand what the page at a position of the open book shows, as the menu of the canvas toolbar does.
 *
 * @param contentType What the page shows: `text`, `color-picture` or `bw-picture`.
 */
export async function setContentType(
  page: Page,
  position: number,
  contentType: string,
): Promise<void> {
  await patchPageAt(page, position, { content_type: contentType });
}

/**
 * Say by hand that every page of the open book is a page of text, but the pages at the positions that are left out.
 *
 * The scans the sheet fixtures draw show a sheet on a dark table, which the detection of the content reads as a picture,
 * and a picture is processed by the recipe for pictures, not by the steps of text. A scenario about the steps of a page of
 * text says so, and the detection leaves a content type that was set by hand alone.
 */
export async function markPagesAsText(page: Page, leftOut: readonly number[] = []): Promise<void> {
  const bookId = openBookId(page);
  const listed = await page.request.get(`/api/v1/books/${bookId}/pages?size=100`);
  const items = ((await listed.json()) as { items: { id: string; position: number }[] }).items;
  const cookies = await page.context().cookies();
  const token = cookies.find((cookie) => cookie.name === CSRF_COOKIE_NAME)?.value ?? '';
  for (const item of items.filter((entry) => !leftOut.includes(entry.position))) {
    const response = await page.request.patch(`/api/v1/books/${bookId}/pages/${item.id}`, {
      headers: { [CSRF_HEADER_NAME]: token },
      data: { content_type: 'text' },
    });
    expect(response.ok()).toBe(true);
  }
}

/** Send a mutating request to the API as the signed-in reader, with the CSRF header the browser would add. */
export async function deleteAsReader(page: Page, apiPath: string): Promise<number> {
  const cookies = await page.context().cookies();
  const token = cookies.find((cookie) => cookie.name === CSRF_COOKIE_NAME)?.value ?? '';
  const response = await page.request.delete(apiPath, { headers: { [CSRF_HEADER_NAME]: token } });
  return response.status();
}

/**
 * Append placeholder pages labelled with their numbers to the open book, a thousand to a request, as the Order stage
 * does, and come back to the book on the given stage. A long book is made this way, since importing hundreds of scans
 * would spend the run on the import.
 *
 * The browser leaves the book meanwhile, because the open book would read its pages again after the pages are added.
 *
 * @param stage The stage the book opens on afterwards, such as `geometry` or `page-order`.
 */
export async function addPlaceholderPages(page: Page, count: number, stage: string): Promise<void> {
  const bookId = openBookId(page);
  await page.goto('about:blank');
  const cookies = await page.context().cookies();
  const token = cookies.find((cookie) => cookie.name === CSRF_COOKIE_NAME)?.value ?? '';
  for (let first = 1; first <= count; first += PAGES_PER_BATCH) {
    const last = Math.min(first + PAGES_PER_BATCH - 1, count);
    const data = Array.from({ length: last - first + 1 }, (_, offset) => ({
      origin: 'placeholder',
      kind: 'text',
      label: String(first + offset),
    }));
    const response = await page.request.post(`/api/v1/books/${bookId}/pages/batch`, {
      headers: { [CSRF_HEADER_NAME]: token },
      data,
    });
    expect(response.ok()).toBe(true);
  }
  await page.goto(`/books/${bookId}/stages/${stage}`);
}

/**
 * Capture a key state of a scenario for the task report: the visible part of the page, saved as `<name>.png` in the
 * output folder of the running test.
 *
 * @param name What the picture shows, in kebab-case, such as `strip-first-page`.
 */
export async function snap(page: Page, name: string): Promise<void> {
  await page.screenshot({ path: test.info().outputPath(`${name}.png`), fullPage: false });
}

/** Open the Import stage of the open book, which shows its files and their scans, or the drop area of an empty book. */
export async function openImportStage(page: Page): Promise<void> {
  await page.getByTestId('stage-import').click();
  await expect(page).toHaveURL(/\/books\/[^/]+\/stages\/import(\?|$)/);
  await expect(page.getByTestId('stage-screen')).toHaveAttribute('data-stage', 'import');
  await expect(page.getByTestId('stage-title')).toHaveText(MESSAGES.stages.names.import);
}

/** Open the Order stage of the open book, which shows its pages as a grid. */
export async function openOrderStage(page: Page): Promise<void> {
  await page.getByTestId('stage-page-order').click();
  await expect(page).toHaveURL(/\/books\/[^/]+\/stages\/page-order(\?|$)/);
  await expect(page.getByTestId('order-grid')).toBeVisible();
}

/**
 * Upload a folder into the open book, which has no files yet, and wait until its import has finished.
 *
 * The drop area of the empty book starts the import as soon as the folder is chosen, so there is no dialog to answer.
 * The wait ends when the book lists every file and no import row is left.
 *
 * @param files Number of files in the folder, each of which becomes a file of the book.
 */
export async function uploadFolder(page: Page, folder: string, files: number): Promise<void> {
  await openImportStage(page);
  await page.getByTestId('folder-input').setInputFiles(folder);
  await expect(page.getByTestId('source-name')).toHaveCount(files, {
    timeout: IMPORT_TIMEOUT_MS,
  });
  // The job goes on after the last file is listed, so its row needs the same time as the import
  await expect(page.getByTestId('import-row')).toHaveCount(0, { timeout: IMPORT_TIMEOUT_MS });
  // The import starts the split of the new pages, and until it ends a later stage has no page and refuses a run
  await waitForIdleJobs(page, openBookId(page));
}
