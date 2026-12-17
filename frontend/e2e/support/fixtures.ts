import { access } from 'node:fs/promises';
import path from 'node:path';
import { test as base } from '@playwright/test';
import { registerAndSignIn } from './account';
import { type E2eServer, serverOfSlot } from './env';

/**
 * The `test` of the scenarios: each Playwright worker talks to a server of its own, and the scenarios that work in books
 * of their own and need no account of their own start signed in as one account of the worker.
 *
 * The server of a worker is the one of its slot (`serverOfSlot`), which the configuration starts for every slot, so the
 * address of every page and every request of a scenario is that of its own server.
 *
 * The account is the approach "one account per parallel worker" of https://playwright.dev/docs/auth: the worker
 * registers and signs in once, and every browser context of its scenarios starts signed in. The scenarios of a worker
 * run one after another, but the books of one scenario stay in the library for the next, so `createBook` gives every
 * book a title of its own by a random suffix and returns it. A scenario that is about the account itself, such as the
 * registration, the sign-in, the sign-out and the password, or that reads the whole library, the profiles or the
 * settings of the account, takes `ownAccountTest` instead and registers the account it needs with `registerAndSignIn`.
 *
 * Each registration and each sign-in hashes a password, which costs the server tens of milliseconds of one core, so
 * registering once for a worker spares the run about a hundred hashes.
 */

const WORKER_ACCOUNT_TIMEOUT_MS = 60_000;

/** The `test` of a scenario that registers the accounts it needs: it talks to the server of its worker, signed out. */
export const ownAccountTest = base.extend<Record<never, never>, { server: E2eServer }>({
  server: [
    // biome-ignore lint/correctness/noEmptyPattern: Playwright reads the fixtures a fixture needs from this pattern
    async ({}, use, workerInfo) => use(serverOfSlot(workerInfo.parallelIndex)),
    { scope: 'worker' },
  ],
  baseURL: ({ server }, use) => use(server.baseUrl),
});

/** The `test` of a scenario that works signed in as the account of its worker. */
export const test = ownAccountTest.extend<Record<never, never>, { workerStorageState: string }>({
  // Every context of the worker starts with the cookies of the account of the worker
  storageState: ({ workerStorageState }, use) => use(workerStorageState),

  workerStorageState: [
    async ({ browser, server }, use) => {
      // The slot names the server and survives a restart of the worker after a failed scenario, so the restarted worker
      // finds the account of its slot and uses it again. The file lives in the folder of the server, which the server
      // empties at its start, so it never outlives the database that holds the account.
      const fileName = path.join(server.dir, 'account.json');
      const registered = await access(fileName).then(
        () => true,
        () => false,
      );

      if (!registered) {
        // A browser of the worker has no options of the project, so the context is given the address of the server
        const page = await browser.newPage({ baseURL: server.baseUrl });
        await registerAndSignIn(page);
        await page.context().storageState({ path: fileName });
        await page.close();
      }

      await use(fileName);
    },
    { scope: 'worker', timeout: WORKER_ACCOUNT_TIMEOUT_MS },
  ],
});
