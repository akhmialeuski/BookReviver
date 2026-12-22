import { expect, type Locator, type Page } from '@playwright/test';

/**
 * Lift the focused item and wait for both the live region and the keyboard sensor.
 * dnd-kit queues a timer during Space to install its keydown listener without
 * catching the Space that started the drag. The announcement can precede it.
 * HTML timers with equal delays on the same window run in registration order,
 * so a subsequent timer in the page lets the sensor attach before the first arrow.
 */
export async function liftWithKeyboard(
  page: Page,
  region: Locator,
  message: string,
): Promise<void> {
  await page.keyboard.press('Space');
  await expect(region).toHaveText(message);
  await page.evaluate(() => new Promise<void>((resolve) => window.setTimeout(resolve)));
}
