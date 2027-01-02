import { expect } from '@playwright/test';
import {
  createBook,
  markPagesAsText,
  openBookId,
  openLibrary,
  recipeOf,
  snap,
  uploadFolder,
  waitForIdleJobs,
  writeCleanPageFolder,
} from './support/account';
import { test } from './support/fixtures';
import { runPages } from './support/page-work';

/**
 * A reader runs Recognition on a real scan of an old page with the step the recipe starts with, and reads the text
 * beside the page: the lines are listed, and a click on one lights its frame up on the page.
 */

const TIMEOUT_MS = 180_000;
test.use({ viewport: { width: 1440, height: 1050 } });

/** A model a step can read with, as the API lists it. */
interface ListedModel {
  name: string;
  state: string;
}

test('a reader reads the text of a page beside it and lights a line up on the page', async ({
  page,
}) => {
  test.setTimeout(TIMEOUT_MS);

  const folder = await writeCleanPageFolder();
  await openLibrary(page);
  await createBook(page, 'Recognition');
  await uploadFolder(page, folder, 1);

  const id = openBookId(page);
  await waitForIdleJobs(page, id);
  await markPagesAsText(page);

  // The default step reads with a model of its own choice, which the machine must have installed
  const [step] = (await recipeOf(page, 'recognition')).steps;
  expect(step).toBeDefined();
  const listed = await page.request.get(`/api/v1/processors/${step?.processor_key}/models`);
  const models = (await listed.json()) as ListedModel[];
  test.skip(
    !models.some((model) => model.state === 'ready'),
    'Needs the models of the default Recognition step.',
  );

  await page.goto(`/books/${id}/stages/recognition`);
  await expect(page.getByTestId('strip-page')).toHaveCount(1);
  await runPages(page);
  await waitForIdleJobs(page, id);
  await expect(page.getByTestId('viewer-canvas')).toHaveAttribute('data-state', 'ready');

  const panel = page.getByTestId('text-panel');
  await expect(panel).toBeVisible();
  await expect(panel.getByTestId('text-counts')).toContainText('line');
  const lines = panel.getByTestId('text-line');
  await expect(lines.first()).toBeVisible();
  expect(await lines.count()).toBeGreaterThan(0);

  const highlight = page.getByTestId('line-highlight-box');
  await expect(highlight).toHaveCount(0);

  await lines.first().click();
  await expect(lines.first()).toHaveAttribute('data-selected', 'true');
  await expect(highlight).toBeVisible();

  // The frame stands over the page and leaves the page to pan under it
  await expect(page.getByTestId('line-highlight')).toHaveCSS('pointer-events', 'none');

  const box = await highlight.boundingBox();
  expect(box?.width ?? 0).toBeGreaterThan(0);
  expect(box?.height ?? 0).toBeGreaterThan(0);

  await snap(page, 'recognition-text');
});
