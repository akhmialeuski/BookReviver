import { expect, type Page } from '@playwright/test';
import { registerAndSignIn, snap } from './support/account';
import { ownAccountTest as test } from './support/fixtures';

/**
 * The keys of the cloud providers in the settings of the account: a key saved for a provider shows as saved, is never
 * shown again, stays saved after a reload, and is gone once removed.
 */

// Not a real key: the scenario saves it and never asks the provider
const KEY = 'sk-ant-e2e-a-key-that-asks-nothing';

function rowOf(page: Page, provider: string) {
  return page.locator(`[data-testid="provider-key"][data-provider="${provider}"]`);
}

test('a reader saves the key of a provider, sees it saved, and removes it', async ({ page }) => {
  const anthropic = rowOf(page, 'anthropic');

  await test.step('open the settings from the header', async () => {
    await registerAndSignIn(page);
    await page.getByRole('link', { name: 'Settings' }).click();
    await expect(page).toHaveURL(/\/settings$/);
    await expect(page.getByText('Provider keys', { exact: true })).toBeVisible();
    await expect(anthropic).toHaveAttribute('data-saved', 'false');
    await snap(page, 'provider-keys-empty');
  });

  await test.step('save a key, which shows as saved and never comes back', async () => {
    await anthropic.getByLabel('Key of Anthropic Claude').fill(KEY);
    await anthropic.getByRole('button', { name: 'Save' }).click();
    await expect(anthropic).toHaveAttribute('data-saved', 'true');
    await expect(anthropic.getByText('Key saved')).toBeVisible();
    await expect(anthropic.getByLabel('Key of Anthropic Claude')).toHaveValue('');
    await snap(page, 'provider-keys-saved');

    await page.reload();
    await expect(anthropic).toHaveAttribute('data-saved', 'true');
    await expect(page.locator('body')).not.toContainText(KEY);
    await expect(rowOf(page, 'google')).toHaveAttribute('data-saved', 'false');
  });

  await test.step('remove the key, which is no longer saved', async () => {
    await anthropic.getByRole('button', { name: 'Remove' }).click();
    await expect(anthropic).toHaveAttribute('data-saved', 'false');
    await page.reload();
    await expect(anthropic).toHaveAttribute('data-saved', 'false');
    await expect(anthropic.getByRole('button', { name: 'Remove' })).toHaveCount(0);
  });
});
