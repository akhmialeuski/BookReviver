import { expect, type Page } from '@playwright/test';
import { ProblemCode } from '@/shared/http/codes';
import { MESSAGES } from '@/shared/messages';
import { mailedLink } from './support/account';
import { ownAccountTest as test } from './support/fixtures';
import { textOf } from './support/texts';

/**
 * The ways into an account besides the first registration: signing in with the fake provider the end-to-end server
 * offers, the failures of that sign-in, and a forgotten password reset from the mail in the log.
 */

const PASSWORD = 'correct horse battery staple';
const NEW_PASSWORD = 'a completely different phrase';
// The authorization code of the fake provider is the address it vouches for
const PROVIDER_CODE = 'reader@example.org';
// The names of the providers, which the server sends with its list of them
const GOOGLE = 'Google';
const FACEBOOK = 'Facebook';

/** Wait for the mail to the address in the server log and return the path and query of its link to the page. */
async function mailedPath(email: string, page: string): Promise<string> {
  const link = new URL(await mailedLink(email, page));
  return link.pathname + link.search;
}

async function signIn(page: Page, email: string, password: string): Promise<void> {
  await page.getByLabel(MESSAGES.auth.fields.email).fill(email);
  await page.getByLabel(MESSAGES.auth.fields.password).fill(password);
  await page.getByRole('button', { name: MESSAGES.auth.signIn.submit, exact: true }).click();
}

test('a reader signs in with a provider and lands on the book list', async ({ page }) => {
  await test.step('the sign-in and registration screens offer the provider', async () => {
    await page.goto('/register');
    await expect(
      page.getByRole('button', { name: MESSAGES.auth.providers.continueWith(GOOGLE) }),
    ).toBeVisible();
    await expect(
      page.getByRole('button', { name: MESSAGES.auth.providers.continueWith(FACEBOOK) }),
    ).toHaveCount(0);
    await page.goto('/sign-in');
    await expect(
      page.getByRole('button', { name: MESSAGES.auth.providers.continueWith(GOOGLE) }),
    ).toBeVisible();
  });

  await test.step('the button goes through the provider and back to the book list', async () => {
    await page.getByRole('button', { name: MESSAGES.auth.providers.continueWith(GOOGLE) }).click();
    await expect(page).toHaveURL(/\/books$/);
    await expect(page.getByRole('heading', { name: MESSAGES.books.title })).toBeVisible();
  });
});

test('a sign-in the provider refused, or that was not started here, says why', async ({ page }) => {
  await test.step('the user declined at the provider', async () => {
    await page.goto('/auth/google/callback?error=access_denied&state=anything');
    await expect(page).toHaveURL(/\/sign-in\?oauthError=refused$/);
    await expect(page.getByText(MESSAGES.auth.providers.failures.refused)).toBeVisible();
  });

  await test.step('the state does not belong to this browser', async () => {
    await page.goto(`/auth/google/callback?code=${PROVIDER_CODE}&state=forged`);
    await expect(page).toHaveURL(/\/sign-in\?oauthError=invalid-state$/);
    await expect(page.getByText(MESSAGES.auth.providers.failures['invalid-state'])).toBeVisible();
  });
});

test('a reader who forgot the password resets it from the mailed link', async ({ page }) => {
  const email = `forgetful-${Date.now()}@example.com`;

  await test.step('register and confirm the address', async () => {
    await page.goto('/register');
    await page.getByLabel(MESSAGES.auth.fields.email).fill(email);
    await page.getByLabel(MESSAGES.auth.fields.password).fill(PASSWORD);
    await page.getByRole('button', { name: MESSAGES.auth.register.submit }).click();
    await expect(page.getByText(MESSAGES.auth.forgotPassword.doneTitle)).toBeVisible();
    await page.goto(await mailedPath(email, 'verify-email'));
    await expect(page.getByText(MESSAGES.auth.verify.done)).toBeVisible();
  });

  await test.step('ask for a reset mail from the sign-in screen', async () => {
    await page.goto('/sign-in');
    await page.getByRole('link', { name: MESSAGES.auth.signIn.forgotPassword }).click();
    // Both screens have an "Email address" field, so without this wait the text goes into the sign-in form that is
    // still on the screen and the reset form then opens empty. The card title is a div, not a heading.
    await expect(page.getByText(MESSAGES.auth.forgotPassword.title, { exact: true })).toBeVisible();
    await page.getByLabel(MESSAGES.auth.fields.email).fill(email);
    await page.getByRole('button', { name: MESSAGES.auth.forgotPassword.submit }).click();
    await expect(page.getByText(MESSAGES.auth.forgotPassword.doneTitle)).toBeVisible();
  });

  await test.step('open the link and choose a new password', async () => {
    await page.goto(await mailedPath(email, 'reset-password'));
    await page.getByLabel(MESSAGES.auth.fields.newPassword).fill(NEW_PASSWORD);
    await page.getByRole('button', { name: MESSAGES.auth.resetPassword.submit }).click();
    await expect(page.getByText(MESSAGES.auth.resetPassword.doneText)).toBeVisible();
  });

  await test.step('the old password no longer works and the new one does', async () => {
    await page.getByRole('link', { name: MESSAGES.auth.resetPassword.signIn }).click();
    await signIn(page, email, PASSWORD);
    await expect(
      page.getByText(textOf(MESSAGES.problems.codes, ProblemCode.LoginBadCredentials)),
    ).toBeVisible();
    await signIn(page, email, NEW_PASSWORD);
    await expect(page.getByRole('heading', { name: MESSAGES.books.title })).toBeVisible();
  });
});

test('a reset link that was not issued by the server is refused', async ({ page }) => {
  await page.goto('/reset-password?token=forged');
  await page.getByLabel(MESSAGES.auth.fields.newPassword).fill(NEW_PASSWORD);
  await page.getByRole('button', { name: MESSAGES.auth.resetPassword.submit }).click();
  await expect(
    page.getByText(textOf(MESSAGES.problems.codes, ProblemCode.ResetBadToken)),
  ).toBeVisible();
  await expect(
    page.getByRole('link', { name: MESSAGES.auth.resetPassword.askAgain }),
  ).toBeVisible();
});
