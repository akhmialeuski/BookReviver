import { expect, type Page } from '@playwright/test';
import { MESSAGES } from '../../src/shared/messages';
import { liftWithKeyboard } from './drag';
import { windowStepOf } from './steps';

/** Order and accessible titles expected in a new book's default text recipe. */
export const TEXT_GEOMETRY = [
  { processor: 'geometry.perspective', title: 'Perspective' },
  { processor: 'geometry.deskew', title: 'Deskew' },
  { processor: 'geometry.dewarp', title: 'Dewarp' },
  { processor: 'geometry.crop', title: 'Select content' },
  { processor: 'geometry.text_size', title: 'Text size' },
  { processor: 'geometry.normalize', title: 'Margins' },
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
    .getByRole('button', { name: /^Move the/ })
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
