import { defineConfig, devices } from '@playwright/test';
import { type E2eServer, SERVERS, WORKERS } from './e2e/support/env';

/**
 * Playwright configuration of the end-to-end scenarios.
 *
 * The scenarios run against the real thing: the built frontend served by the backend through `app.frontend()`, on
 * fresh databases in `.e2e-data`, with the mail written to the log and a fake provider offered in place of Google.
 * `npm run e2e` builds the frontend first.
 * Every worker has a server of its own (see `e2e/support/env.ts`), so the scenarios of one worker never wait behind
 * those of another for the event loop, the writer of a database or a step process of their server.
 * Where the Chromium that Playwright expects is not installed, `BOOKREVIVER_E2E_CHROMIUM` names another one.
 */

// uvicorn closes an idle connection after 5 s by default, which races the keep-alive of the HTTP client of Playwright
// (a request reuses a socket the server is closing and fails with "socket hang up"), so the server keeps it longer
const SERVER_KEEP_ALIVE_S = 75;

/** The command that empties the folder of a server, migrates its catalogue and starts it, its log written beside. */
function serverCommand(server: E2eServer): string {
  return [
    `rm -rf ${server.dir}`,
    `mkdir -p ${server.dir}`,
    'uv run bookreviver-migrate upgrade head --no-prompt',
    `uv run uvicorn tests.harness.apps.e2e:app --port ${server.port} --timeout-keep-alive ${SERVER_KEEP_ALIVE_S} 2>&1 | tee ${server.log}`,
  ].join(' && ');
}

// Each server serves one scenario at a time: one step process for its previews and two for the pages of its runs. The
// default of two thirds of the cores for every server would start more processes than the machine has cores
const STEP_PROCESSES = 3;
// The spans of the measurements: the server of each worker writes a file of its own, `<name>-<slot>.jsonl` beside the
// file BOOKREVIVER_TRACING__EXPORT_PATH names, and the trace report reads the file of one server
const SPANS_PATH = process.env.BOOKREVIVER_TRACING__EXPORT_PATH;

/** The file the spans of a server go to, when the measurements are on. */
function spansOf(slot: number): Record<string, string> {
  return SPANS_PATH === undefined
    ? {}
    : { BOOKREVIVER_TRACING__EXPORT_PATH: SPANS_PATH.replace(/(\.jsonl)?$/, `-${slot}.jsonl`) };
}

const TEST_TIMEOUT_MS = 90_000;
const EXPECT_TIMEOUT_MS = 15_000;
// A click on an element that never comes fails as soon as an expectation would, not at the end of the scenario
const ACTION_TIMEOUT_MS = EXPECT_TIMEOUT_MS;
const NAVIGATION_TIMEOUT_MS = 30_000;
const SERVER_SHUTDOWN_TIMEOUT_MS = 30_000;

export default defineConfig({
  testDir: 'e2e',
  // Every scenario works on a server of its own worker, in books of its own, so any scenario runs beside any other
  fullyParallel: true,
  workers: WORKERS,
  timeout: TEST_TIMEOUT_MS,
  expect: { timeout: EXPECT_TIMEOUT_MS },
  retries: 0,
  reporter: 'list',
  use: {
    actionTimeout: ACTION_TIMEOUT_MS,
    navigationTimeout: NAVIGATION_TIMEOUT_MS,
    screenshot: 'only-on-failure',
    // Recording the trace of every scenario took a quarter of the run (6.7 minutes against 5.0 on four cores), so only
    // CI, whose report keeps the trace of a failure, records it. A failure on a desk is run again with `--trace on`
    trace: process.env.CI ? 'retain-on-failure' : 'off',
  },
  projects: [
    {
      name: 'chromium',
      use: {
        ...devices['Desktop Chrome'],
        launchOptions: { executablePath: process.env.BOOKREVIVER_E2E_CHROMIUM },
      },
    },
  ],
  webServer: SERVERS.map((server, slot) => ({
    command: serverCommand(server),
    cwd: '..',
    url: server.baseUrl,
    timeout: 120_000,
    reuseExistingServer: false,
    // The lifespan of the server flushes what it still holds, such as the queued spans of the measurements, and
    // without a graceful signal Playwright kills the server and the lifespan never runs
    gracefulShutdown: { signal: 'SIGTERM', timeout: SERVER_SHUTDOWN_TIMEOUT_MS },
    env: {
      BOOKREVIVER_AUTH__SECRET: 'end-to-end-secret-that-is-long-enough-to-sign-with',
      BOOKREVIVER_AUTH__COOKIE_SECURE: 'false',
      BOOKREVIVER_PUBLIC_URL: server.baseUrl,
      BOOKREVIVER_DATA_DIR: `${server.dir}/data`,
      BOOKREVIVER_FRONTEND_DIR: 'frontend/dist',
      BOOKREVIVER_PROCESSING__STEP_PROCESSES: String(STEP_PROCESSES),
      ...spansOf(slot),
    },
  })),
});
