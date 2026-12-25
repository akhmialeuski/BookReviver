import { expect, type Page } from '@playwright/test';
import { MESSAGES } from '@/shared/messages';
import { liftWithKeyboard } from './drag';
import { STEP_TITLES, windowStepOf } from './steps';

/** Order and accessible titles expected in a new book's default text recipe. */
export const TEXT_GEOMETRY = [
  { processor: 'geometry.perspective', title: STEP_TITLES.perspective },
  { processor: 'geometry.deskew', title: STEP_TITLES.deskew },
  { processor: 'geometry.dewarp', title: STEP_TITLES.dewarp },
  { processor: 'geometry.crop', title: STEP_TITLES.selectContent },
  { processor: 'geometry.text_size', title: STEP_TITLES.textSize },
  { processor: 'geometry.normalize', title: STEP_TITLES.margins },
];

const drag = MESSAGES.processing.steps.drag;

/** Wait for the line the list announces to a screen reader, which is how a key pressed in a drag is known to be taken. */
export async function announced(page: Page, text: string): Promise<void> {
  await expect(page.getByRole('status').filter({ hasText: text })).toHaveCount(1);
}

/**
 * Lift the step of a processor with Space and move it up by the arrow key as many places as it is asked to, waiting for
 * what the list announces after each key, and leave it held. The step is over its own place as soon as it is lifted. The
 * announcement of the last key is the one given, for a place the list answers otherwise than by naming the step it is over.
 */
export async function liftAndMoveUp(
  page: Page,
  processor: string,
  places: number,
  lastAnnouncement?: string,
): Promise<void> {
  const index = TEXT_GEOMETRY.findIndex((step) => step.processor === processor);
  const titleAt = (place: number): string => {
    const step = TEXT_GEOMETRY[index - place];
    if (!step) throw new Error(`Cannot move ${processor} up ${place} places in the text recipe`);
    return step.title;
  };

  await windowStepOf(page, processor)
    .getByRole('button', { name: MESSAGES.processing.steps.move(titleAt(0)), exact: true })
    .focus();
  const lifted = drag.over(titleAt(0));
  await liftWithKeyboard(page, page.getByRole('status').filter({ hasText: lifted }), lifted);

  for (let place = 1; place <= places; place += 1) {
    await page.keyboard.press('ArrowUp');
    await announced(
      page,
      place === places && lastAnnouncement !== undefined
        ? lastAnnouncement
        : drag.over(titleAt(place)),
    );
  }
}
