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
import { waitForStepPicture } from './support/steps';

/**
 * A reader checks the lines of a page in Proofreading by hand, with no model asked: the stage runs the step of the
 * corrections on the text Recognition read, the editor shows the line that waits, and the text the reader types is
 * saved, run, and written into the text the stage keeps, marked as checked.
 */

const TIMEOUT_MS = 240_000;
const TYPED = 'Строка, исправленная вручную';
test.use({ viewport: { width: 1440, height: 1050 } });

/** A model a step can read with, as the API lists it. */
interface ListedModel {
  state: string;
}

/** A version of a page as the API lists it, with only what the scenario reads. */
interface ListedVersion {
  processor: { key: string };
  state: string;
  text: string | null;
  created_at: string;
}

/** A line of the text of a version, with only what the scenario reads. */
interface KeptLine {
  words: { text: string }[];
  checked?: boolean;
}

test('a reader corrects a line of the text by hand and the stage keeps it as checked', async ({
  page,
}) => {
  test.setTimeout(TIMEOUT_MS);

  const folder = await writeCleanPageFolder();
  await openLibrary(page);
  await createBook(page, 'Proofreading');
  await uploadFolder(page, folder, 1);

  const id = openBookId(page);
  await waitForIdleJobs(page, id);
  await markPagesAsText(page);

  const [reader] = (await recipeOf(page, 'recognition')).steps;
  const listed = await page.request.get(`/api/v1/processors/${reader?.processor_key}/models`);
  test.skip(
    !((await listed.json()) as ListedModel[]).some((model) => model.state === 'ready'),
    'Needs the models of the default Recognition step.',
  );

  await page.goto(`/books/${id}/stages/recognition`);
  await runPages(page);
  await waitForIdleJobs(page, id);

  await test.step('the stage asks no model by default and runs the corrections alone', async () => {
    const steps = (await recipeOf(page, 'proofreading')).steps;
    expect(steps.map((step) => [step.processor_key, step.enabled])).toEqual([
      ['proofreading.cloud', false],
      ['proofreading.lines', true],
    ]);
    await page.goto(`/books/${id}/stages/proofreading`);
    await runPages(page);
    await waitForIdleJobs(page, id);
  });

  const panel = page.getByTestId('proof-panel');
  await test.step('the editor shows the lines and lights the one being checked up on the page', async () => {
    await expect(panel).toBeVisible();
    await expect(panel.getByTestId('proof-counts')).toContainText('line');
    await panel.getByTestId('proof-entry').first().click();
    await expect(panel.getByTestId('proof-line')).toHaveAttribute('data-index', '0');
    await expect(page.getByTestId('line-highlight-box')).toBeVisible();
  });

  await test.step('the typed text is saved, run and kept as the checked text of the line', async () => {
    const field = panel.getByTestId('proof-text');
    await field.fill(TYPED);
    await field.press('Enter');
    await expect(panel.getByTestId('proof-entry').first()).toHaveAttribute('data-state', 'checked');
    await waitForIdleJobs(page, id);

    const pages = (await (await page.request.get(`/api/v1/books/${id}/pages`)).json()) as {
      items: { id: string }[];
    };
    const pageId = pages.items[0]?.id;

    await expect
      .poll(async () => {
        const response = await page.request.get(
          `/api/v1/books/${id}/pages/${pageId}/versions?stage=proofreading&size=100`,
        );
        const versions = ((await response.json()) as { items: ListedVersion[] }).items
          .filter(
            (version) =>
              version.processor.key === 'proofreading.lines' && version.state === 'ready',
          )
          .sort((a, b) => b.created_at.localeCompare(a.created_at));

        const path = versions[0]?.text;
        if (path == null) {
          return null;
        }

        const kept = (await (await page.request.get(path)).json()) as { lines: KeptLine[] };
        const first = kept.lines[0];

        return first === undefined
          ? null
          : {
              text: first.words.map((word) => word.text).join(' '),
              checked: first.checked === true,
            };
      })
      .toEqual({ text: TYPED, checked: true });
  });

  // The canvas swaps to the picture of the new run of the step before it is shown
  await waitForStepPicture(page, TIMEOUT_MS);
  await snap(page, 'proofreading-lines');
});
