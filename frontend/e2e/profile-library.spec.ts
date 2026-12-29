import { readFile } from 'node:fs/promises';
import { expect, type Page } from '@playwright/test';
import { MESSAGES } from '@/shared/messages';
import {
  createBook,
  openBookId,
  registerAndSignIn,
  snap,
  uploadFolder,
  writePagesFolder,
} from './support/account';
import { ownAccountTest as test } from './support/fixtures';
import { TEXT_GEOMETRY } from './support/geometry';
import { isStepOn, STEP_TITLES, toggleStepInWindow } from './support/steps';
import { textOf } from './support/texts';

/**
 * The library of profiles in the side panel of a book: it lists the profiles of the book, applies one to the book,
 * copies one, saves one to a file and reads a file back, and turns away a file that is not a profile. The profile menu
 * opens the library.
 */

const PAGES = 2;
const SCENARIO_TIMEOUT_MS = 300_000;
const PROFILE_NAME = 'Photographed book';
const COPY_NAME = `${PROFILE_NAME} (copy)`;
const FILE_NAME = 'photographed-book.bookreviver-profile.json';
const BUILT_IN_STEPS = TEXT_GEOMETRY.length;

// Tall enough for the pictures of the key states to show the panel with its cards
test.use({ viewport: { width: 1280, height: 1000 } });

/** The cards of the library that hold a profile of the given name, oldest first. */
function cardsOf(page: Page, name: string) {
  return page.locator(`[data-testid="profile-row"][data-name="${name}"]`);
}

/** Create a book, upload the pages into it and open its Geometry stage. */
async function openNewGeometry(page: Page, title: string, folder: string): Promise<void> {
  await page.goto('/books');
  await createBook(page, title);
  await uploadFolder(page, folder, PAGES);
  const bookPath = new URL(page.url()).pathname.replace(/\/stages\/import$/, '');
  await page.goto(`${bookPath}/stages/geometry`);
  await expect(page.getByTestId('stage-title')).toHaveText(MESSAGES.stages.names.geometry);
  await expect(page.getByTestId('bar-step').first()).toBeVisible();
}

/** Open the library from the entry of the profile menu. */
async function openLibrary(page: Page): Promise<void> {
  await page.getByTestId('profile-button').click();
  await page.getByTestId('profile-manage').click();
  await expect(page.getByTestId('profile-library-panel')).toBeVisible();
}

/** Shut the library and wait until it is gone, so nothing is left over the page. */
async function closeLibrary(page: Page): Promise<void> {
  await page.keyboard.press('Escape');
  await expect(page.getByTestId('profile-library-panel')).toHaveCount(0);
}

test('the library applies, copies, exports and imports the profiles of a book', async ({
  page,
}) => {
  test.setTimeout(SCENARIO_TIMEOUT_MS);
  const folder = await writePagesFolder(PAGES);

  await test.step('the steps of the book are kept as a profile', async () => {
    await registerAndSignIn(page);
    await openNewGeometry(page, 'A photographed book', folder);
    await page.getByTestId('profile-button').click();
    await page.getByTestId('profile-save-new').click();
    await page.getByLabel(MESSAGES.profiles.save.nameLabel).fill(PROFILE_NAME);
    await page.getByTestId('profile-save-submit').click();
    await expect(page.getByTestId('profile-saved')).toContainText(PROFILE_NAME);
  });

  await test.step('the library opens from the profile menu and lists the profile', async () => {
    await openLibrary(page);
    // The library opens on the stage of the book
    await expect(page.locator('[data-testid="profile-tab"][aria-selected="true"]')).toHaveAttribute(
      'data-tab',
      'geometry',
    );
    const card = cardsOf(page, PROFILE_NAME);
    await expect(card).toHaveCount(1);
    await expect(card.getByTestId('profile-steps')).toContainText(
      MESSAGES.profiles.library.steps.line([STEP_TITLES.perspective, STEP_TITLES.deskew]),
    );
    await snap(page, 'profile-library');
  });

  await test.step('a profile is duplicated', async () => {
    await cardsOf(page, PROFILE_NAME).getByTestId('profile-duplicate').click();
    await expect(cardsOf(page, COPY_NAME)).toHaveCount(1);
  });

  let exported = '';
  await test.step('a profile is saved to a file, which holds its steps and no identifiers', async () => {
    const download = page.waitForEvent('download');
    await cardsOf(page, PROFILE_NAME).getByTestId('profile-export').click();
    const file = await download;
    expect(file.suggestedFilename()).toBe(FILE_NAME);
    exported = (await file.path()) ?? '';
    const content = JSON.parse(await readFile(exported, 'utf8')) as {
      version: number;
      stage: string;
      name: string;
      steps: Record<string, unknown>[];
    };
    expect([content.version, content.stage, content.name]).toEqual([2, 'geometry', PROFILE_NAME]);
    expect(content.steps).toHaveLength(BUILT_IN_STEPS);
    expect(content.steps.every((step) => !('step_id' in step))).toBe(true);
  });

  await test.step('the file is read back as a profile, and a file that is not one is turned away', async () => {
    await page.getByTestId('profile-import-file').setInputFiles(exported);
    await expect(page.getByTestId('profile-library-notice')).toContainText(
      MESSAGES.profiles.library.imported(PROFILE_NAME),
    );
    await expect(cardsOf(page, PROFILE_NAME)).toHaveCount(2);

    await page.getByTestId('profile-import-file').setInputFiles({
      name: 'notes.json',
      mimeType: 'application/json',
      buffer: Buffer.from('this is not a profile'),
    });
    await expect(page.getByTestId('profile-import-problem')).toContainText(
      textOf(MESSAGES.profiles.library.fileProblems, 'not-json'),
    );
    await expect(cardsOf(page, PROFILE_NAME)).toHaveCount(2);
  });

  await test.step('the profile is applied to the recipe for text of the book', async () => {
    await cardsOf(page, PROFILE_NAME).first().getByTestId('profile-apply-book').click();
    await expect(cardsOf(page, PROFILE_NAME).first().getByTestId('profile-notice')).toContainText(
      MESSAGES.profiles.library.appliedBook(MESSAGES.processing.recipe.kinds.text, PROFILE_NAME),
    );
    await snap(page, 'profile-applied');
    await closeLibrary(page);
    await expect(page.getByTestId('profile-name')).toHaveText(PROFILE_NAME);
  });
});

test('a reader copies a Geometry profile from another book and applies the independent copy', async ({
  page,
}) => {
  test.setTimeout(SCENARIO_TIMEOUT_MS);
  const folder = await writePagesFolder(PAGES);
  await registerAndSignIn(page);

  await openNewGeometry(page, 'Photographs of volume one', folder);
  const sourceId = openBookId(page);
  const sourceUrl = page.url();

  const perspective = 'geometry.perspective';
  await toggleStepInWindow(page, perspective);
  expect(await isStepOn(page, perspective)).toBe(false);

  await page.getByTestId('profile-button').click();
  await page.getByTestId('profile-save-new').click();
  await page.getByLabel(MESSAGES.profiles.save.nameLabel).fill(PROFILE_NAME);
  await page.getByTestId('profile-save-submit').click();
  await expect(page.getByTestId('profile-saved')).toContainText(PROFILE_NAME);

  await openNewGeometry(page, 'Photographs of volume two', folder);
  const destinationId = openBookId(page);
  expect(await isStepOn(page, perspective)).toBe(true);
  await openLibrary(page);
  await expect(cardsOf(page, PROFILE_NAME)).toHaveCount(0);

  await page.getByTestId('profile-other-book').click();
  const sources = page.getByLabel(MESSAGES.profiles.library.copy.source);
  await sources.selectOption(sourceId);
  await expect(page.getByTestId('source-profile')).toContainText(PROFILE_NAME);
  await expect(sources).toHaveValue(sourceId);
  await snap(page, 'source-profile');

  await page.getByTestId('copy-profile').click();
  await expect(page.getByTestId('profile-copy-notice')).toContainText(PROFILE_NAME);
  expect(openBookId(page)).toBe(destinationId);
  const copy = cardsOf(page, PROFILE_NAME);
  await expect(copy).toHaveCount(1);

  await copy.getByTestId('profile-apply-book').click();
  await expect(copy.getByTestId('profile-notice')).toContainText(
    MESSAGES.profiles.library.appliedBook(MESSAGES.processing.recipe.kinds.text, PROFILE_NAME),
  );
  await snap(page, 'applied-copy');

  await closeLibrary(page);
  await page.reload();
  await expect(page.getByTestId('profile-button')).toContainText(PROFILE_NAME);
  expect(await isStepOn(page, perspective)).toBe(false);
  await openLibrary(page);

  const localName = 'Volume two only';
  await copy.getByTestId('profile-rename').click();
  await page.getByLabel(MESSAGES.profiles.page.renameLabel).fill(localName);
  await page.getByTestId('profile-rename-submit').click();
  await expect(cardsOf(page, localName)).toHaveCount(1);

  await page.goto(sourceUrl);
  await openLibrary(page);
  await expect(cardsOf(page, PROFILE_NAME)).toHaveCount(1);
  await expect(cardsOf(page, localName)).toHaveCount(0);
});
