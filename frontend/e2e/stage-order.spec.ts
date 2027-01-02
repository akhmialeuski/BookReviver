import { rm } from 'node:fs/promises';
import path from 'node:path';
import { expect, type Page } from '@playwright/test';
import { MESSAGES } from '../src/shared/messages';
import {
  createBook,
  markPagesAsText,
  openBookId,
  openLibrary,
  snap,
  uploadFolder,
  waitForIdleJobs,
  writePagesFolder,
} from './support/account';
import { test } from './support/fixtures';
import { changeHeaders, readStageRows, runPages } from './support/page-work';

/**
 * The order of the image stages of a book: the button beside the Image phase opens a window that moves Layout,
 * Background and Cleanup after Geometry. An order a step of the recipes cannot work in is refused with its reason, one a
 * step usually avoids is saved with that step named, and the stage bar and the keys of the stages follow the saved order
 * after a reload. Once the pages have run, Background put before Layout is saved with the step that reads Layout named, and
 * the pages of both stages go out of date for the order while Geometry stays as it was.
 */

const labels = MESSAGES.workspace.stageOrder;
// The rule of the mixed output of the text recipe of Cleanup, which keeps the pictures Layout found
const MIXED_NEEDS_LAYOUT =
  'Mixed output with the picture zones of Layout keeps in tones the pictures Layout found.';
// The usual rule of the binarization, which reads the paper Background evened
const BINARIZE_READS_BACKGROUND =
  'Binarization thresholds the paper Background evened, so its shadows do not turn into ink.';
// The usual rule of the paper step, which keeps the pictures Layout found and the print of its blocks
const PAPER_READS_LAYOUT =
  'Paper and illumination leaves the pictures Layout found as they are, and without Layout evens them like paper. It also keeps the print of the blocks in cleared margins.';
// The recipes of every kind of page hold both steps, so each issue names all the kinds
const EVERY_KIND = Object.values(MESSAGES.processing.recipe.kinds);
// The image stages in the bar of a new book
const DEFAULT_ORDER = ['stage-geometry', 'stage-layout', 'stage-background', 'stage-cleanup'];
// The image stages in the bar once Cleanup stands between Layout and Background
const SAVED_ORDER = ['stage-geometry', 'stage-layout', 'stage-cleanup', 'stage-background'];
const PAGES = 2;
const RUN_TIMEOUT_MS = 180_000;
const LAYOUT_BLOCKS = 'layout.blocks';
// The method of the blocks that needs no neural model, so the scenario runs where the Heron graph is missing
const CLASSICAL_LAYOUT = { method: 'classical' };
// The stages the scenario runs, in the default order of the book
const RUN_STAGES = ['geometry', 'layout', 'background'] as const;

interface StepOfRecipe {
  processor_key: string;
  params: Record<string, unknown>;
  enabled: boolean;
  step_id: string;
}

interface RecipeOfStage {
  id: string;
  kind: string;
  steps: StepOfRecipe[];
}

/**
 * Make the Layout recipe of text pages find the blocks by the analysis of Tesseract, keeping its steps. The settings of
 * the step are the method alone, since those of Heron are no fields of the other method, and the server fills in the
 * defaults of the classical one.
 */
async function useClassicalLayout(page: Page): Promise<void> {
  const base = `/api/v1/books/${openBookId(page)}/stages/layout/recipes`;
  const listed = (await (await page.request.get(base)).json()) as { items: RecipeOfStage[] };
  const recipe = listed.items.find((item) => item.kind === 'text');
  if (recipe === undefined) {
    throw new Error('The Layout stage has no recipe for text pages.');
  }

  const steps = recipe.steps.map((step) =>
    step.processor_key === LAYOUT_BLOCKS ? { ...step, params: CLASSICAL_LAYOUT } : step,
  );

  const response = await page.request.put(`${base}/${recipe.id}`, {
    headers: await changeHeaders(page),
    data: { steps },
  });
  expect(response.ok()).toBe(true);
}

test('a reader puts Cleanup between Layout and Background', async ({ page }) => {
  const bar = page.getByTestId('stage-bar');
  const dialog = page.getByTestId('stage-order-dialog');
  const imageStages = (): Promise<(string | null)[]> =>
    bar
      .locator('[data-testid^="stage-"][data-status]')
      .evaluateAll((links) => links.slice(3, 7).map((link) => link.getAttribute('data-testid')));

  await test.step('a new book keeps the default order', async () => {
    await openLibrary(page);
    await createBook(page, 'A book in its own order');
    // The bar draws the stages once the new book has loaded them, so it is read until it has
    await expect.poll(imageStages).toEqual(DEFAULT_ORDER);
  });

  await test.step('Cleanup before Layout is refused with the reason of the mixed output', async () => {
    await bar.getByTestId('stage-order-open').click();
    await expect(dialog.getByRole('heading', { name: labels.title })).toBeVisible();
    await dialog.getByRole('button', { name: labels.up('Cleanup') }).click();
    await dialog.getByRole('button', { name: labels.up('Cleanup') }).click();
    await dialog.getByTestId('stage-order-save').click();

    await expect(dialog.getByRole('alert')).toContainText(MIXED_NEEDS_LAYOUT);
    await expect(dialog.getByTestId('stage-order-list')).toHaveText(/^Cleanup.*Layout.*Background/);
  });

  await test.step('Cleanup after Layout is kept, with the step that reads Background named', async () => {
    await dialog.getByRole('button', { name: labels.down('Cleanup') }).click();
    await dialog.getByTestId('stage-order-save').click();

    await expect(dialog.getByTestId('stage-order-issue')).toHaveText(
      labels.issue('Binarization', 'Cleanup', 'Background', EVERY_KIND, BINARIZE_READS_BACKGROUND),
    );
    await expect(dialog.getByTestId('stage-order-save')).toBeDisabled();
    // The bar behind the window follows the saved order without a reload
    await expect.poll(imageStages).toEqual(SAVED_ORDER);
    await snap(page, 'stage-order-warning');
    await dialog.getByRole('button', { name: labels.done }).click();
    await expect(dialog).toHaveCount(0);
  });

  await test.step('the bar and the keys of the stages follow the order after a reload', async () => {
    await page.reload();
    await expect(bar.getByTestId('stage-cleanup')).toContainText('6');
    await expect.poll(imageStages).toEqual(SAVED_ORDER);
    await page.keyboard.press('Alt+6');
    await expect(page).toHaveURL(/\/stages\/cleanup(\/|$)/);
    await expect(page.getByTestId('stage-title')).toHaveText('Cleanup');
  });
});

test('Background put before Layout is saved with a warning and puts the pages of both stages out of date', async ({
  page,
}) => {
  test.setTimeout(RUN_TIMEOUT_MS);
  const dialog = page.getByTestId('stage-order-dialog');
  const processing = MESSAGES.processing;
  const folder = await writePagesFolder(PAGES);

  try {
    await test.step('the pages of a book run through Geometry, Layout and Background', async () => {
      await openLibrary(page);
      await createBook(page, 'A book whose paper is evened first');
      await uploadFolder(page, folder, PAGES);
      const id = openBookId(page);
      await waitForIdleJobs(page, id);

      await markPagesAsText(page);
      await useClassicalLayout(page);

      for (const stage of RUN_STAGES) {
        await page.goto(`/books/${id}/stages/${stage}`);
        await expect(page.getByTestId('strip-page')).toHaveCount(PAGES);
        await runPages(page);
        await waitForIdleJobs(page, id);
      }

      for (const stage of RUN_STAGES) {
        const statuses = (await readStageRows(page, stage)).map((row) => row.status);
        expect(statuses).toEqual(Array.from({ length: PAGES }, () => 'fresh'));
      }
    });

    const geometry = await readStageRows(page, 'geometry');

    await test.step('Background before Layout is saved with the step that reads Layout named', async () => {
      await page.getByTestId('stage-bar').getByTestId('stage-order-open').click();
      await dialog.getByRole('button', { name: labels.up('Background') }).click();
      await dialog.getByTestId('stage-order-save').click();

      await expect(dialog.getByTestId('stage-order-issue')).toHaveText(
        labels.issue(
          'Paper and illumination',
          'Background',
          'Layout',
          EVERY_KIND,
          PAPER_READS_LAYOUT,
        ),
      );
      await expect(dialog.getByTestId('stage-order-issues-usual')).toBeVisible();
      await expect(dialog.getByTestId('stage-order-save')).toBeDisabled();

      await dialog.getByRole('button', { name: labels.done }).click();
      await expect(dialog).toHaveCount(0);
    });

    await test.step('the pages of Layout and Background are out of date for the order, and Geometry is kept', async () => {
      for (const stage of ['layout', 'background']) {
        const rows = await readStageRows(page, stage);
        expect(rows.map((row) => row.status)).toEqual(Array.from({ length: PAGES }, () => 'stale'));
      }
      expect(await readStageRows(page, 'geometry')).toEqual(geometry);

      await page.goto(`/books/${openBookId(page)}/stages/layout`);
      await expect(page.getByTestId('stale-summary')).toHaveText(
        `${processing.footer.outOfDate(PAGES)} · ${processing.stale.causes.stages}`,
      );
      await expect(page.getByTestId('viewer-canvas')).toHaveAttribute('data-state', 'ready');
      await snap(page, 'stage-order-out-of-date');
    });
  } finally {
    await rm(path.dirname(folder), { recursive: true, force: true });
  }
});
