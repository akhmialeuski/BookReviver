import { rm } from 'node:fs/promises';
import path from 'node:path';
import { expect } from '@playwright/test';
import { MESSAGES } from '@/shared/messages';
import {
  createBook,
  openBookId,
  openLibrary,
  snap,
  uploadFolder,
  waitForIdleJobs,
  writePagesFolder,
  writeScansFolder,
} from './support/account';
import { test } from './support/fixtures';
import { TEXT_GEOMETRY } from './support/geometry';
import { openTimeline, RESULT_ROWS, runPages } from './support/page-work';
import { SETTING_TITLES, STEP_TITLES } from './support/steps';

/**
 * The processing workspace on the Geometry stage: the recipe drawn from the schema of its processor, a preview of the
 * open page that is asked for once and not again, the compare of the page before and after, a run on all pages, the
 * Check filter with the reason under each page, and the choice of an earlier result of a page. Then the Split stage:
 * the book that is split by its import, the doubtful cuts under Check, and the choice of one page or two that a run on all
 * pages keeps.
 *
 * The pages are solid colours, which have no lines of text to level, so the step leaves each one as it was and marks it
 * for a look, which is what the Check filter is for.
 */

const PAGES = 4;
const SCENARIO_TIMEOUT_MS = 240_000;
const RUN_TIMEOUT_MS = 90_000;
// The keys the plugins give the settings whose titles the form shows in their place
const SMALLEST_SHEET_KEY = 'min_sheet_fraction';
const SMALLEST_SPECK_KEY = 'noise_min_area';

test('a reader runs and checks the Geometry stage', async ({ page }) => {
  test.setTimeout(SCENARIO_TIMEOUT_MS);
  const folder = await writePagesFolder(PAGES);
  const canvas = page.getByTestId('viewer-canvas');
  const previews: string[] = [];
  page.on('request', (request) => {
    if (request.method() === 'POST' && request.url().includes('/stages/geometry/preview')) {
      previews.push(request.url());
    }
  });
  let bookPath = '';

  await test.step('a book with pages opens on the Geometry stage', async () => {
    await openLibrary(page);
    await createBook(page, 'A book to straighten');
    await uploadFolder(page, folder, PAGES);
    bookPath = new URL(page.url()).pathname.replace(/\/stages\/import$/, '');
    await page.goto(`${bookPath}/stages/geometry`);
    await expect(page.getByTestId('stage-title')).toHaveText(MESSAGES.stages.names.geometry);
    await expect(page.getByTestId('strip-page')).toHaveCount(PAGES);
    await expect(canvas).toHaveAttribute('data-state', 'ready');
    // A stage that never ran opens on its last step, whose editor looks at the page by a preview of its own, which the
    // server answers before it takes another ask
    await expect(page).toHaveURL(/\/stages\/geometry\/steps\/[0-9a-f-]{36}(\?|$)/);
    await expect.poll(() => previews.length).toBe(1);
    await waitForIdleJobs(page, openBookId(page));
  });

  await test.step('the recipe is drawn from the processor and its schema', async () => {
    await expect(page.getByTestId('recipe-select')).toContainText(
      MESSAGES.processing.recipe.kinds.text,
    );

    const barSteps = page.getByTestId('bar-step');
    await expect(barSteps).toHaveCount(TEXT_GEOMETRY.length);

    for (const [index, step] of TEXT_GEOMETRY.entries()) {
      await expect(barSteps.nth(index)).toContainText(step.title);
    }

    await expect(page.getByTestId('recipe-steps')).toHaveCount(0);

    // The settings of a step are in its panel, with the titles of the schema and no name of the code
    await barSteps.nth(0).click();
    await expect(
      page
        .getByTestId('panel-settings')
        .getByRole('slider', { name: SETTING_TITLES.smallestSheet }),
    ).toBeVisible();
    await expect(page.getByTestId('stage-panel')).not.toContainText(SMALLEST_SHEET_KEY);
  });

  await test.step('the settings of the last step are opened, and a value outside its limits cannot be saved', async () => {
    await page.getByTestId('bar-step').filter({ hasText: STEP_TITLES.selectContent }).click();
    const speck = page.getByRole('spinbutton', { name: SETTING_TITLES.smallestSpeck });
    await expect(speck).toHaveValue('4');
    await expect(page.getByTestId('stage-panel')).not.toContainText(SMALLEST_SPECK_KEY);
    await speck.fill('99999');
    await expect(speck).toHaveAttribute('aria-invalid', 'true');
    await expect(page.getByTestId('recipe-save')).toBeDisabled();
    await speck.fill('4');
    await expect(page.getByTestId('recipe-save-bar')).toHaveCount(0);
  });

  await test.step('a run on all pages goes over every page and the strip follows it', async () => {
    await runPages(page);
    await expect(page.getByTestId('run-summary')).toContainText(
      MESSAGES.processing.footer.allClear,
      {
        timeout: RUN_TIMEOUT_MS,
      },
    );
    // Every page has a result now, and the step was unsure of each
    await page.getByTestId('strip-filter-check').click();
    await expect(page).toHaveURL(/filter=check/);
    await expect(page.getByTestId('strip-page')).toHaveCount(PAGES, { timeout: RUN_TIMEOUT_MS });
  });

  await test.step('the page before and after is compared by a swipe, side by side and with a key held', async () => {
    // Margins puts the page it reads on a page of the book, so what it reads and what it made differ. The compare is off
    // until the reader asks for one
    await page.getByTestId('bar-step').filter({ hasText: STEP_TITLES.margins }).click();
    await expect(canvas).toHaveAttribute('data-mode', 'off');
    await page.getByTestId('compare-menu').click();
    await page.getByTestId('compare-side').click();
    await expect(page).toHaveURL(/compare=side/);
    await expect(page.getByTestId('viewer-canvas-after')).toBeVisible();
    await expect(page.getByTestId('compare-handle')).toHaveCount(0);

    await page.getByTestId('compare-menu').click();
    await page.getByTestId('compare-swipe').click();
    await expect(page.getByTestId('viewer-canvas-after')).toBeHidden();
    await page.getByTestId('compare-handle').focus();
    await page.keyboard.press('ArrowRight');
    await expect(page.getByTestId('compare-handle')).toHaveAttribute('aria-valuenow', '55');

    // The handle has moved right of centre. Clicking the image must let
    // Space reach the canvas even when the menu has just finished closing.
    await canvas.click();

    await page.keyboard.down('Space');
    try {
      await expect(canvas).toHaveAttribute('data-holding', 'true');
      await expect(page.getByTestId('compare-handle')).toHaveCount(0);
      await expect(page.getByTestId('compare-menu')).toHaveAttribute('aria-expanded', 'false');
      await snap(page, 'swipe-holding-before');
    } finally {
      await page.keyboard.up('Space');
    }

    await expect(canvas).toHaveAttribute('data-holding', 'false');
    await expect(page.getByTestId('compare-handle')).toHaveAttribute('aria-valuenow', '55');

    // The compare is turned off again, which gives the canvas back to the editor of the open step
    await page.getByTestId('compare-menu').click();
    await page.getByTestId('compare-off').click();
    await expect(canvas).toHaveAttribute('data-mode', 'off');
  });

  await test.step('the Check filter says why under each page and offers the way out on the page', async () => {
    await expect(page.getByTestId('strip-reason').first()).toContainText(
      MESSAGES.processing.reasons.notApplied(null),
    );
    await expect(page.getByTestId('strip-reason')).toHaveCount(PAGES);
    await page.getByTestId('strip-page').first().click();
    await expect(page.getByTestId('this-page-review')).toContainText(
      MESSAGES.processing.thisPage.reviewTitle['not-applied'],
    );
    await expect(page.getByTestId('this-page-facts')).toContainText(
      MESSAGES.processing.thisPage.confidence,
    );
    // The way out is in the step the page was left by: its shape stands on the page, ready to be set by hand
    await expect(page.getByTestId('strip-reason').first()).toContainText(STEP_TITLES.perspective);
    await page.getByTestId('bar-step').filter({ hasText: STEP_TITLES.perspective }).click();
    await expect(page.getByTestId('editor-layer')).toHaveAttribute(
      'aria-label',
      MESSAGES.editors.quad.name,
    );
  });

  await test.step('a changed recipe says how many pages it makes out of date and is saved by the button', async () => {
    // The result of the stage is the page the last step made, so its settings are the ones the history tells apart
    await page.getByTestId('bar-step').filter({ hasText: STEP_TITLES.margins }).click();
    // The profile stands at the top of the panel, with no row to save while nothing changed. The recipe is chosen in the
    // bar of the steps while a step is open, so the panel does not draw the same choice again
    await expect(page.getByTestId('panel-bar').getByTestId('profile-button')).toBeVisible();
    await expect(page.getByTestId('recipe-bar-select')).toHaveCount(0);
    await expect(page.getByTestId('recipe-select')).toBeVisible();
    await expect(page.getByTestId('recipe-save-bar')).toHaveCount(0);

    // The name of the profile takes the rest of the row beside the choice of the recipe, so it is drawn whole
    const name = page.getByTestId('panel-bar').getByTestId('profile-name');
    expect(await name.evaluate((element) => element.scrollWidth <= element.clientWidth)).toBe(true);
    await snap(page, 'recipe-bar-saved');

    await page
      .getByTestId('panel-settings')
      .getByRole('spinbutton', { name: SETTING_TITLES.topMargin, exact: true })
      .fill('12');
    await expect(page.getByTestId('recipe-stale-warning')).toHaveText(
      MESSAGES.processing.save.staleWarning(PAGES),
    );
    await expect(page.getByTestId('panel-bar').getByTestId('recipe-save-bar')).toBeVisible();
    await snap(page, 'recipe-bar-unsaved');

    await page.getByTestId('recipe-save').click();
    await expect(page.getByTestId('recipe-save-bar')).toHaveCount(0);
    // The foot of the panel counts the pages the saved recipe made out of date, and its button runs them once the pages
    // out of date are chosen again: the button keeps the pages chosen for the run before, which were all of them
    await expect(page.getByTestId('stale-summary')).toHaveText(
      MESSAGES.processing.footer.outOfDate(PAGES) +
        MESSAGES.processing.footer.cause(MESSAGES.processing.stale.causes.recipe, null),
    );
    await snap(page, 'stale-recipe');

    await page.getByTestId('run-menu').click();
    await page.getByTestId('run-pages-attention').click();
    await page.keyboard.press('Escape');
    await expect(page.getByTestId('run-start')).toContainText(
      MESSAGES.processing.runMenu.onAttention(PAGES, PAGES, 0),
    );
  });

  await test.step('the stale pages are run again and the page keeps the result that was marked good beside the new one', async () => {
    // A result the run replaces is deleted by the collection that follows it, unless it is marked good or commented
    await openTimeline(page);
    await page.locator(RESULT_ROWS).first().getByTestId('result-mark-good').click();
    await expect(page.locator(RESULT_ROWS).first().getByTestId('result-mark-good')).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    await page.getByTestId('run-start').click();
    await expect(page.getByTestId('run-summary')).toContainText(
      MESSAGES.processing.footer.allClear,
      {
        timeout: RUN_TIMEOUT_MS,
      },
    );
    await expect(page.locator(RESULT_ROWS)).toHaveCount(2, { timeout: RUN_TIMEOUT_MS });
    await expect(page.locator(RESULT_ROWS).first()).toHaveAttribute('data-current', 'true');
  });

  await test.step('the earlier result is chosen from the history and becomes the current one', async () => {
    // The choice is a job of the book that waits behind the tile cutting and the collection of the run, so the history
    // is read for the result it makes current once it has run
    const entries = page.locator(RESULT_ROWS);
    await expect(entries.nth(1)).toHaveAttribute('data-current', 'false');
    await entries.nth(1).getByTestId('page-history-use').click();
    await expect(entries.nth(1)).toHaveAttribute('data-current', 'true', {
      timeout: RUN_TIMEOUT_MS,
    });
    await expect(entries.first()).toHaveAttribute('data-current', 'false');
    await expect(entries.nth(1)).toContainText(
      MESSAGES.processing.timeline.fact(SETTING_TITLES.topMargin, '10'),
    );
  });

  await rm(path.dirname(folder), { recursive: true, force: true });
});

const WIDE_SCANS = 3;

test('an imported folder of spreads and single pages is split by itself, and the doubtful cuts are listed to check', async ({
  page,
}) => {
  test.setTimeout(SCENARIO_TIMEOUT_MS);
  const folder = await writeScansFolder(WIDE_SCANS);
  const strip = page.getByTestId('strip-page');

  await test.step('the book has its pages as soon as the import is done, with no action of the reader', async () => {
    await openLibrary(page);
    await createBook(page, 'A book of spreads');
    await uploadFolder(page, folder, WIDE_SCANS + 1);
    const bookPath = new URL(page.url()).pathname.replace(/\/stages\/import$/, '');
    await page.goto(`${bookPath}/stages/page-split`);
    await expect(page.getByTestId('stage-title')).toHaveText(MESSAGES.stages.names['page-split']);
    // Each wide scan is a left page and a right page, and the tall scan stays one page
    await expect(strip).toHaveCount(WIDE_SCANS * 2 + 1, { timeout: RUN_TIMEOUT_MS });
    await expect(page.getByTestId('split-banner')).toHaveCount(0);
  });

  await test.step('the cuts of the scans with no gutter in them are listed under Check, with the reason', async () => {
    await page.getByTestId('strip-filter-check').click();
    await expect(page).toHaveURL(/filter=check/);
    await expect(strip).toHaveCount(WIDE_SCANS * 2);
    await expect(page.getByTestId('strip-reason').first()).toContainText(
      MESSAGES.processing.reasons.unsureGutter(null),
    );
    await strip.first().click();
    await expect(page.getByTestId('this-page-review')).toContainText(
      MESSAGES.processing.thisPage.reviewTitle['unsure-gutter'],
    );
    await expect(page.getByTestId('this-page-facts')).toContainText(
      MESSAGES.processing.thisPage.pages + MESSAGES.processing.thisPage.pagesValue(2),
    );
    await expect(page.getByTestId('this-page-facts')).toContainText(
      MESSAGES.processing.thisPage.slant,
    );
  });

  await rm(path.dirname(folder), { recursive: true, force: true });
});

test('the choice of one page or two is kept through a run on all pages, and Auto gives the decision back', async ({
  page,
}) => {
  test.setTimeout(SCENARIO_TIMEOUT_MS);
  const folder = await writeScansFolder(WIDE_SCANS);
  const total = WIDE_SCANS * 2 + 1;
  const strip = page.getByTestId('strip-page');

  const runAll = async (): Promise<void> => {
    await runPages(page);
    await expect(page.getByTestId('run-summary')).toContainText(
      MESSAGES.processing.footer.allClear,
      {
        timeout: RUN_TIMEOUT_MS,
      },
    );
  };

  await test.step('the book is split by the import', async () => {
    await openLibrary(page);
    await createBook(page, 'A book with choices');
    await uploadFolder(page, folder, WIDE_SCANS + 1);
    const bookPath = new URL(page.url()).pathname.replace(/\/stages\/import$/, '');
    await page.goto(`${bookPath}/stages/page-split`);
    await expect(strip).toHaveCount(total, { timeout: RUN_TIMEOUT_MS });
  });

  await test.step('two pages for the tall scan cuts it at once, and a run on all pages keeps it cut', async () => {
    await strip.last().click();
    await expect(
      page.getByRole('radio', { name: MESSAGES.processing.split.onePage }),
    ).toBeChecked();
    await expect(page.getByTestId('split-automatic')).toBeVisible();
    await page.getByRole('radio', { name: MESSAGES.processing.split.twoPages }).click();
    await expect(strip).toHaveCount(total + 1, { timeout: RUN_TIMEOUT_MS });
    await expect(page.getByTestId('split-chosen')).toHaveText(
      MESSAGES.processing.split.chosen(MESSAGES.processing.split.twoPages),
    );

    await runAll();
    await expect(strip).toHaveCount(total + 1);
    await expect(
      page.getByRole('radio', { name: MESSAGES.processing.split.twoPages }),
    ).toBeChecked();
  });

  await test.step('one page for a spread asks first, and a run on all pages keeps the scan whole', async () => {
    await strip.first().click();
    await expect(
      page.getByRole('radio', { name: MESSAGES.processing.split.twoPages }),
    ).toBeChecked();
    await page.getByRole('radio', { name: MESSAGES.processing.split.onePage }).click();
    const dialog = page.getByRole('dialog', { name: MESSAGES.processing.split.confirmOne.title });
    await expect(dialog).toBeVisible();
    await dialog.getByRole('button', { name: MESSAGES.processing.split.cancel }).click();
    await expect(strip).toHaveCount(total + 1);

    await page.getByRole('radio', { name: MESSAGES.processing.split.onePage }).click();
    await page.getByTestId('unsplit-confirm').click();
    await expect(strip).toHaveCount(total, { timeout: RUN_TIMEOUT_MS });

    await runAll();
    await expect(strip).toHaveCount(total);
    await expect(
      page.getByRole('radio', { name: MESSAGES.processing.split.onePage }),
    ).toBeChecked();
  });

  await test.step('Auto deletes the choice, and the automatic split cuts the spread again', async () => {
    await expect(page.getByTestId('split-chosen')).toHaveText(
      MESSAGES.processing.split.chosen(MESSAGES.processing.split.onePage),
    );
    await page.getByTestId('split-auto').click();
    await expect(strip).toHaveCount(total + 1, { timeout: RUN_TIMEOUT_MS });
    await expect(page.getByTestId('split-automatic')).toBeVisible();
    await expect(
      page.getByRole('radio', { name: MESSAGES.processing.split.twoPages }),
    ).toBeChecked();
  });

  await rm(path.dirname(folder), { recursive: true, force: true });
});
