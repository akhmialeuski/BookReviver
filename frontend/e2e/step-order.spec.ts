import { rm } from 'node:fs/promises';
import path from 'node:path';
import { expect } from '@playwright/test';
import { MESSAGES } from '../src/shared/messages';
import {
  createBook,
  openLibrary,
  recipeOf,
  snap,
  uploadFolder,
  writePagesFolder,
} from './support/account';
import { test } from './support/fixtures';
import { announced, liftAndMoveUp, TEXT_GEOMETRY } from './support/geometry';
import {
  closeStepsWindow,
  openStepsWindow,
  processorsInWindow,
  stepsWindow,
  windowStepOf,
} from './support/steps';

/**
 * The order of the steps of the Geometry recipe, which is set in the window of the gear: a step dragged off its usual place
 * is marked with the reason, in the window and in the panel of the step, and put back by "Restore the usual order" without a
 * change of settings, a place where a step cannot work is refused while dragging with the reason, and the free order lets
 * the step stand and saves the recipe with a warning. Margins sets the one page size of the book, so a recipe that switches it
 * off cannot be saved in the usual order either, and the free order saves it with a warning.
 */

const PAGES = 2;
const SCENARIO_TIMEOUT_MS = 240_000;
const CROP = 'geometry.crop';
const NORMALIZE = 'geometry.normalize';
const BUILT_IN_STEPS = TEXT_GEOMETRY;
const BUILT_IN = BUILT_IN_STEPS.map((step) => step.processor);
const CROP_PLACE = BUILT_IN.indexOf(CROP);
const MARGINS_PLACE = BUILT_IN.indexOf(NORMALIZE);
const TO_CROP = MARGINS_PLACE - CROP_PLACE;
const drag = MESSAGES.processing.steps.drag;

// Tall enough for the pictures of the key states to show the window of the steps
test.use({ viewport: { width: 1280, height: 1000 } });

test('a step off its usual place is marked and put back, a place where it cannot work is refused, and the free order allows it', async ({
  page,
}) => {
  test.setTimeout(SCENARIO_TIMEOUT_MS);
  const folder = await writePagesFolder(PAGES);
  const window = stepsWindow(page);
  const marks = window.getByTestId('step-order-mark');

  await test.step('a new book opens the Geometry stage with its steps in the usual order, none of them marked', async () => {
    await openLibrary(page);
    await createBook(page, 'A book for the order of steps');
    await uploadFolder(page, folder, PAGES);
    const bookPath = new URL(page.url()).pathname.replace(/\/stages\/import$/, '');
    await page.goto(`${bookPath}/stages/geometry`);
    await expect(page.getByTestId('stage-title')).toHaveText('Geometry');
    await expect(page.getByTestId('bar-step').first()).toBeVisible();
    // The steps are in the window of the gear only, and the panel of the recipe lists none
    await expect(page.getByTestId('recipe-steps')).toHaveCount(0);
    await openStepsWindow(page);
    expect(await processorsInWindow(page)).toEqual(BUILT_IN);
    await expect(marks).toHaveCount(0);
  });

  await test.step('Select content is dragged above Perspective, which is allowed and marked with the reason', async () => {
    await liftAndMoveUp(page, CROP, CROP_PLACE);
    await page.keyboard.press('Space');
    await announced(page, drag.dropped('Select content'));
    expect((await processorsInWindow(page))[0]).toBe(CROP);
    const mark = windowStepOf(page, CROP).getByTestId('step-order-mark');
    await expect(mark).toHaveText('Out of place');
    await expect(mark).toHaveAttribute('data-kind', 'usual');
    // The first step of the window is open, so its reasons are written out under it
    await expect(windowStepOf(page, CROP).getByTestId('step-order-details')).toContainText(
      'Select content',
    );
    await expect(marks).toHaveCount(1);
    await snap(page, 'step-out-of-its-usual-place');
    await closeStepsWindow(page);
  });

  await test.step('"Restore the usual order" in the panel of the step puts every step back and changes no setting', async () => {
    await page.getByTestId('bar-step').filter({ hasText: 'Select content' }).click();
    const details = page.getByTestId('step-order-details');
    await expect(details).toBeVisible();
    await expect(details).toContainText('Select content');
    await page.getByTestId('step-restore-order').click();
    await expect(details).toHaveCount(0);
    await openStepsWindow(page);
    expect(await processorsInWindow(page)).toEqual(BUILT_IN);
    await expect(marks).toHaveCount(0);
    // The draft is the saved recipe again, so there is nothing to save
    await expect(page.getByTestId('recipe-save-bar')).toHaveCount(0);
  });

  await test.step('Margins is dragged above Select content, which is refused with the reason, and the step stays', async () => {
    await liftAndMoveUp(page, NORMALIZE, TO_CROP, 'This place is not allowed.');

    const notice = page.getByTestId('order-refusal');
    await expect(notice).toHaveAttribute('data-mode', 'usual');
    await expect(notice).toContainText('This place is not allowed.');
    await expect(notice).toContainText('cannot come before Select content');
    await expect(windowStepOf(page, CROP)).toHaveClass(/border-destructive/);

    await snap(page, 'place-refused-with-its-reason');

    await page.keyboard.press('Space');
    await announced(page, drag.cancelled);
    await expect(notice).toHaveCount(0);

    expect(await processorsInWindow(page)).toEqual(BUILT_IN);
  });

  await test.step('Margins switched off keeps the recipe from being saved with the reason, the free order only warns, and switched on again it can be saved', async () => {
    const margins = windowStepOf(page, NORMALIZE);
    const missing = window.getByTestId('recipe-step-missing');
    await margins.getByTestId('step-enabled').click();
    await expect(missing).toContainText('every Geometry recipe keeps it switched on');
    await expect(window.getByTestId('recipe-save')).toBeDisabled();
    await snap(page, 'margins-kept-in-every-recipe');

    await window.getByTestId('order-free').click();
    await expect(window.getByTestId('recipe-step-missing-free')).toContainText(
      'which the free order allows',
    );
    await expect(missing).toHaveCount(0);
    await expect(window.getByTestId('recipe-save')).toBeEnabled();

    // Saved in the free order, the recipe without Margins opens in the free order again, which its next save needs
    await window.getByTestId('recipe-save').click();
    await expect(page.getByTestId('recipe-save-bar')).toHaveCount(0);

    // The panel, where the stage is run, names the step the recipe goes without, as the window of the gear does
    await page.reload();
    await expect(page.getByTestId('recipe-step-missing-free')).toBeVisible();

    await openStepsWindow(page);
    await expect(window.getByTestId('order-free')).toHaveAttribute('data-state', 'checked');
    await expect(window.getByTestId('recipe-step-missing-free')).toBeVisible();

    // In the usual order the unchanged recipe still names the step it goes without
    await window.getByTestId('order-free').click();
    await expect(missing).toContainText('every Geometry recipe keeps it switched on');

    await margins.getByTestId('step-enabled').click();
    await window.getByTestId('recipe-save').click();
    await expect(page.getByTestId('recipe-save-bar')).toHaveCount(0);
    await expect(missing).toHaveCount(0);
  });

  await test.step('in the free order the same drop is allowed with a warning, and the recipe is saved with it', async () => {
    await window.getByTestId('order-free').click();
    await liftAndMoveUp(page, NORMALIZE, TO_CROP);

    const notice = page.getByTestId('order-refusal');
    await expect(notice).toHaveAttribute('data-mode', 'free');
    await expect(notice).toContainText('Allowed in the free order.');

    await page.keyboard.press('Space');
    await announced(page, drag.dropped('Margins'));

    const placed = [...BUILT_IN];
    placed.splice(MARGINS_PLACE, 1);
    placed.splice(CROP_PLACE, 0, NORMALIZE);

    expect(await processorsInWindow(page)).toEqual(placed);
    await expect(windowStepOf(page, NORMALIZE).getByTestId('step-order-mark')).toHaveAttribute(
      'data-kind',
      'required',
    );

    await window.getByTestId('recipe-save').click();
    await expect(page.getByTestId('recipe-save-bar')).toHaveCount(0);

    const recipe = await recipeOf(page, 'geometry');
    expect(recipe.steps.map((step) => step.processor_key)).toEqual(placed);

    // Moving Margins above Select content crosses both the required crop
    // dependency and the recommended type measurement.
    expect(recipe.order_issues).toHaveLength(TO_CROP);
    expect(recipe.order_issues).toEqual(
      expect.arrayContaining([
        expect.objectContaining({
          kind: 'usual',
          processor_key: NORMALIZE,
          other_key: 'geometry.text_size',
        }),
        expect.objectContaining({ kind: 'required', processor_key: NORMALIZE, other_key: CROP }),
      ]),
    );

    // A recipe saved in the free order is opened in it, so the next save is not refused
    await expect(window.getByTestId('order-free')).toHaveAttribute('data-state', 'checked');
  });

  await rm(path.dirname(folder), { recursive: true, force: true });
});
