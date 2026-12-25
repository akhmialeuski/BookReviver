import { rm } from 'node:fs/promises';
import path from 'node:path';
import { type Browser, type BrowserContext, expect, type Request } from '@playwright/test';
import { MESSAGES } from '@/shared/messages';
import {
  createBook,
  openBookId,
  openLibrary,
  openOrderStage,
  readPlace,
  uploadFolder,
  writePagesFolder,
} from './support/account';
import { test } from './support/fixtures';
import { pageIds } from './support/page-work';

/**
 * Many open tabs of one book do not hinder the work in another: every open tab holds a server-sent event stream, and a
 * stream that kept a database connection for as long as its tab stayed open would leave the saves of the reading place
 * and of a page waiting for a connection of the pool until the pool gave up.
 */

const PAGES = 3;
const SCENARIO_TIMEOUT_MS = 180_000;
const STREAMS_TIMEOUT_MS = 120_000;
// Exceed the reader pool so a connection retained by every subscription would block further reads.
const TABS = 20;
// Bound the full interaction, including time queued in Chromium before the server receives the request.
const SAVE_TIMEOUT_MS = 15_000;
const NOTE = 'Seen with twenty tabs open';
// What stands for the answer of a save that did not come in time
const LATE = 'late';

/**
 * Open the book in a browser context of its own for each tab, signed in as the reader, and wait until the server has
 * answered the request of its event stream.
 *
 * Chromium allows six HTTP/1.1 connections to a host for a whole profile, so tabs of one context beyond the sixth would
 * wait in the browser and never reach the server. Each context has a network stack of its own and holds its stream.
 *
 * The tabs open the description of the book, which holds the stream of the book as every screen of the book does and
 * reads little else. Twenty stage screens opened at the same moment would ask the server for some two thousand
 * pictures and rows at once, and this scenario measures held connections, not a burst of reads.
 *
 * @param title Expected title once the About form has finished loading.
 * @param contexts Receives every context as it is made, so the caller can close them even when a tab fails to open.
 * @param storageState The cookies of the signed-in reader, which every context starts with.
 */
async function openTabs(
  browser: Browser,
  contexts: BrowserContext[],
  storageState: Awaited<ReturnType<BrowserContext['storageState']>>,
  bookId: string,
  title: string,
): Promise<void> {
  const eventsPath = `/api/v1/books/${bookId}/events`;
  await Promise.all(
    Array.from({ length: TABS }, async () => {
      const context = await browser.newContext({ storageState });
      contexts.push(context);

      const tab = await context.newPage();

      // The response arrives with the headers of the stream, after the server has checked the owner of the book
      const answered = tab.waitForResponse((response) => response.url().endsWith(eventsPath), {
        timeout: STREAMS_TIMEOUT_MS,
      });

      await tab.goto(`/books/${bookId}/about`);
      const response = await answered;

      expect(response.status()).toBe(200);
      expect(response.headers()['content-type']).toContain('text/event-stream');

      // SSE headers can arrive while the tab is still fetching its book.
      // Require all twenty forms to show the same book before timing a save.
      await expect(tab.getByLabel(MESSAGES.about.fields.title, { exact: true })).toHaveValue(
        title,
        {
          timeout: STREAMS_TIMEOUT_MS,
        },
      );
    }),
  );
}

test('twenty open tabs of a book do not hinder saving the reading place and editing a page', async ({
  page,
  browser,
}) => {
  test.setTimeout(SCENARIO_TIMEOUT_MS);
  const folder = await writePagesFolder(PAGES);
  const contexts: BrowserContext[] = [];

  try {
    await openLibrary(page);
    const title = await createBook(page, 'A book in many tabs');
    await uploadFolder(page, folder, PAGES);
    const bookId = openBookId(page);
    await page.goto(`/books/${bookId}/stages/geometry`);
    await expect(page.getByTestId('viewer-canvas')).toHaveAttribute('data-state', 'ready');

    await test.step(`the book is open in ${TABS} tabs, each with its event stream`, async () => {
      await openTabs(browser, contexts, await page.context().storageState(), bookId, title);
      expect(contexts).toHaveLength(TABS);
    });

    await test.step('the reading place is saved in the normal time', async () => {
      const second = (await pageIds(page))[1] ?? '';
      expect(second).not.toBe('');
      const placePath = `/api/v1/books/${bookId}/place`;
      // Every save of the place the screen sends, so a failure can tell a save that named another page from none,
      // and every request the screen makes from here on that has no answer yet, with the time it has waited. A
      // browser lends a host six connections and the event stream, opened earlier, holds one, so five or more others
      // at a failure are a save that waited in the browser, and the save alone is a save that waited in the server
      const saves: string[] = [];
      const waiting = new Map<Request, number>();
      page.on('request', (request) => {
        waiting.set(request, Date.now());
        if (request.method() === 'PUT' && request.url().endsWith(placePath)) {
          saves.push(request.postData() ?? '');
        }
      });
      page.on('requestfinished', (request) => waiting.delete(request));
      page.on('requestfailed', (request) => waiting.delete(request));
      const unanswered = (): string =>
        JSON.stringify(
          [...waiting].map(
            ([request, began]) =>
              `${request.method()} ${new URL(request.url()).pathname} for ${Date.now() - began} ms`,
          ),
        );
      // One clock runs from before the click to the answer, and the request is awaited apart from its answer, so a
      // failure says which of the two did not come in time
      const clicked = Date.now();
      const asked = page
        .waitForRequest(
          (request) =>
            request.method() === 'PUT' &&
            request.url().endsWith(placePath) &&
            (request.postData() ?? '').includes(second),
          { timeout: SAVE_TIMEOUT_MS },
        )
        .catch(() => null);
      await page.getByTestId('strip-page').nth(1).click();
      await expect(page.getByTestId('canvas-caption')).toContainText(
        MESSAGES.viewer.caption('', 2, PAGES),
      );
      const request = await asked;
      if (request === null) {
        throw new Error(
          `The screen sent no save of the place of the second page in ${SAVE_TIMEOUT_MS} ms. ` +
            `The saves it sent: ${JSON.stringify(saves)}. The requests without an answer: ${unanswered()}`,
        );
      }
      const left = Math.max(SAVE_TIMEOUT_MS - (Date.now() - clicked), 0);
      const answer = await Promise.race([
        request.response(),
        new Promise<typeof LATE>((resolve) => setTimeout(() => resolve(LATE), left)),
      ]);
      const times = `The save had no answer ${Date.now() - clicked} ms after the click. The requests without an answer: ${unanswered()}`;
      expect(answer, times).not.toBe(LATE);
      expect(answer !== LATE && answer?.ok(), times).toBe(true);
      expect((await readPlace(page, bookId)).place?.page_id).toBe(second);
    });

    await test.step('a page is edited in the normal time', async () => {
      await openOrderStage(page);
      await page.getByTestId('order-tile').first().click();
      await page.getByLabel(MESSAGES.order.panel.notes).fill(NOTE);
      const saved = page.waitForResponse(
        (response) =>
          response.request().method() === 'PATCH' &&
          (response.request().postData() ?? '').includes(NOTE),
        { timeout: SAVE_TIMEOUT_MS },
      );
      await page.getByLabel(MESSAGES.order.panel.notes).blur();
      expect((await saved).ok()).toBe(true);
    });
  } finally {
    await Promise.all(contexts.map((context) => context.close()));
    await rm(path.dirname(folder), { recursive: true, force: true });
  }
});
