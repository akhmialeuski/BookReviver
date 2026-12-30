import { expect, type Page } from '@playwright/test';
import { MESSAGES } from '@/shared/messages';
import {
  createBook,
  registerAndSignIn,
  snap,
  uploadFolder,
  writePagesFolder,
} from './support/account';
import { ownAccountTest as test } from './support/fixtures';
import { announced, liftAndMoveUp, TEXT_GEOMETRY } from './support/geometry';
import { closeStepsWindow, openStepsWindow, STEP_TITLES, windowStepOf } from './support/steps';

/**
 * A recipe set up in a book is kept as a profile of the book: the steps are put in another order and one is switched off,
 * the steps on the screen are kept as a profile from the profile menu in one go, and the profile is renamed in the
 * library of the book.
 */

const PAGES = 2;
const SCENARIO_TIMEOUT_MS = 240_000;
const PROFILE_NAME = 'Photographed book';
const RENAMED = 'Photographed pages';
const CROP = 'geometry.crop';
const PERSPECTIVE = 'geometry.perspective';
const BUILT_IN_STEPS = TEXT_GEOMETRY;
const BUILT_IN = BUILT_IN_STEPS.map((step) => step.processor);

// Tall enough for the pictures of the key states to show the bar and the panel of the recipe
test.use({ viewport: { width: 1280, height: 1000 } });

/** A step as the window of the gear draws it: the processor and whether the step is switched on. */
interface ScreenStep {
  processor: string;
  on: boolean;
}

/** Read the steps the open window of the gear lists, in the order they are listed. */
async function stepsInWindow(page: Page): Promise<ScreenStep[]> {
  return page.getByTestId('recipe-step').evaluateAll((items) =>
    items.map((item) => ({
      processor: item.getAttribute('data-processor') ?? '',
      on:
        item.querySelector('[data-testid="step-enabled"]')?.getAttribute('data-state') ===
        'checked',
    })),
  );
}

/** Open the window of the gear, read the steps it lists, and shut it. */
async function stepsOnScreen(page: Page): Promise<ScreenStep[]> {
  await openStepsWindow(page);
  const steps = await stepsInWindow(page);
  await closeStepsWindow(page);
  return steps;
}

/** Open the Geometry stage of the open book, whose bar lists the steps. */
async function openGeometry(page: Page, bookPath: string): Promise<void> {
  await page.goto(`${bookPath}/stages/geometry`);
  await expect(page.getByTestId('stage-title')).toHaveText(MESSAGES.stages.names.geometry);
  await expect(page.getByTestId('bar-step').first()).toBeVisible();
}

/** Create a book from the library, upload the pages into it and return the address of the book. */
async function newBookWithPages(page: Page, title: string, folder: string): Promise<string> {
  await page.goto('/books');
  await createBook(page, title);
  await uploadFolder(page, folder, PAGES);
  return new URL(page.url()).pathname.replace(/\/stages\/import$/, '');
}

test('a recipe is saved as a profile and the profile is renamed in the library of the book', async ({
  page,
}) => {
  test.setTimeout(SCENARIO_TIMEOUT_MS);
  const folder = await writePagesFolder(PAGES);
  let setUp: ScreenStep[] = [];

  await test.step('the steps of the book are reordered and one is switched off', async () => {
    await registerAndSignIn(page);
    await openGeometry(page, await newBookWithPages(page, 'A photographed book', folder));
    expect((await stepsOnScreen(page)).map((step) => step.processor)).toEqual(BUILT_IN);

    await openStepsWindow(page);
    await liftAndMoveUp(page, CROP, BUILT_IN.indexOf(CROP));
    await page.keyboard.press('Space');
    await announced(page, MESSAGES.processing.steps.drag.dropped(STEP_TITLES.selectContent));
    await snap(page, 'profile-reordered');

    const reordered = [CROP, ...BUILT_IN.filter((key) => key !== CROP)];
    expect((await stepsInWindow(page)).map((step) => step.processor)).toEqual(reordered);

    await windowStepOf(page, PERSPECTIVE).getByTestId('step-enabled').click();
    setUp = await stepsInWindow(page);
    expect(setUp).toEqual(
      reordered.map((processor) => ({ processor, on: processor !== PERSPECTIVE })),
    );

    await closeStepsWindow(page);
  });

  await test.step('the steps on the screen are kept as a profile, which saves the recipe of the book first', async () => {
    await page.getByTestId('profile-button').click();
    await page.getByTestId('profile-save-new').click();
    await expect(page.getByLabel(MESSAGES.profiles.save.nameLabel)).toBeVisible();
    await page.getByLabel(MESSAGES.profiles.save.nameLabel).fill(PROFILE_NAME);
    await page.getByTestId('profile-save-submit').click();
    await expect(page.getByTestId('profile-saved')).toContainText(PROFILE_NAME);
  });

  await test.step('the profile is renamed in the library of the book', async () => {
    await page.getByTestId('profile-button').click();
    await page.getByTestId('profile-manage').click();
    await expect(page.getByTestId('profile-library-panel')).toBeVisible();
    const row = page.locator(`[data-testid="profile-row"][data-name="${PROFILE_NAME}"]`);
    await expect(row.getByTestId('profile-steps')).toContainText(
      MESSAGES.profiles.library.steps.line([
        STEP_TITLES.selectContent,
        MESSAGES.profiles.library.steps.titleOff(STEP_TITLES.perspective),
        STEP_TITLES.deskew,
      ]),
    );
    await snap(page, 'profile-in-library');
    await row.getByTestId('profile-rename').click();
    await page.getByLabel(MESSAGES.profiles.page.renameLabel).fill(RENAMED);
    await page.getByTestId('profile-rename-submit').click();
    const renamed = page.locator(`[data-testid="profile-row"][data-name="${RENAMED}"]`);
    await expect(renamed).toHaveCount(1);
    // The picture is taken once the dialog of the name has faded out; the library it opened from is a dialog too, and stays
    await expect(page.getByLabel(MESSAGES.profiles.page.renameLabel)).toHaveCount(0);
    await snap(page, 'profile-renamed');
  });
});
