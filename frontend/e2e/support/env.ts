import { availableParallelism } from 'node:os';
import path from 'node:path';

/**
 * Where the end-to-end run keeps its servers: one server for each Playwright worker, each with a port, a database and a
 * log of its own, to which the server writes the mail.
 *
 * The Playwright configuration starts a server for every worker slot, and a scenario talks only to the server of the
 * slot it runs in, so no scenario waits for the event loop, the writer of the database or the step processes of
 * another. The scenarios read the log, because without an SMTP server the confirmation mail is only a log line.
 */

// Three workers for four cores: a scenario waits for its jobs and its browser for a good part of its time, so a worker
// keeps about one core and a third busy. Three workers on four cores ended the run in 6.7 minutes and two in 7.2. At
// least two, and at most six, as every worker takes about a gigabyte of memory for its browser, its server and the
// step processes of the server, and the longest scenarios alone take most of the run beyond that
const WORKERS_PER_CORE = 3 / 4;
const MIN_WORKERS = 2;
const MAX_WORKERS = 6;
export const WORKERS = Number(
  process.env.BOOKREVIVER_E2E_WORKERS ??
    Math.min(
      MAX_WORKERS,
      Math.max(MIN_WORKERS, Math.floor(availableParallelism() * WORKERS_PER_CORE)),
    ),
);

// Two runs at once, such as in two worktrees, each take ports of their own through the environment: a run takes the
// first port and the ports after it, one for each worker
const FIRST_PORT = Number(process.env.BOOKREVIVER_E2E_PORT ?? 8765);
// BOOKREVIVER_E2E_DATA_DIR moves the run elsewhere, one folder for each first port so that parallel runs keep apart
const DATA_ROOT = process.env.BOOKREVIVER_E2E_DATA_DIR;
export const RUN_DIR =
  DATA_ROOT === undefined
    ? path.resolve(import.meta.dirname, '..', '..', '.e2e-data')
    : path.join(DATA_ROOT, String(FIRST_PORT));

/** A server of the run, which the scenarios of one worker slot talk to. */
export interface E2eServer {
  port: number;
  baseUrl: string;
  /** The folder of the server: its data, the log and the cookies of the account of its worker. */
  dir: string;
  /** The log the server writes, in which the mail it sends is a record of its own. */
  log: string;
}

/** The server of the worker slot with the given parallel index, counted from 0. */
export function serverOf(slot: number): E2eServer {
  const port = FIRST_PORT + slot;
  const dir = path.join(RUN_DIR, `server-${slot}`);
  return { port, baseUrl: `http://127.0.0.1:${port}`, dir, log: path.join(dir, 'server.log') };
}

/** The servers of the run, one for each worker slot. */
export const SERVERS: readonly E2eServer[] = Array.from({ length: WORKERS }, (_, slot) =>
  serverOf(slot),
);

/**
 * The server of the worker slot with the given parallel index, refusing a slot the run started no server for.
 *
 * The servers follow `BOOKREVIVER_E2E_WORKERS`, while Playwright's `--workers` option overrides the workers of the
 * configuration, so more workers than servers would send the scenarios of the extra slots to a port nobody listens on.
 */
export function serverOfSlot(slot: number): E2eServer {
  if (slot >= WORKERS) {
    throw new Error(
      `Worker slot ${slot} has no server: set BOOKREVIVER_E2E_WORKERS instead of passing --workers.`,
    );
  }

  return serverOf(slot);
}

/**
 * The server of the worker this code runs in. Playwright names the slot of a worker in `TEST_PARALLEL_INDEX`, the same
 * number as `parallelIndex` of its `TestInfo` and `WorkerInfo`, so a helper that is given no test finds its server too.
 */
export function workerServer(): E2eServer {
  const slot = process.env.TEST_PARALLEL_INDEX;
  if (slot === undefined) {
    throw new Error('The server of a worker is asked for outside a Playwright worker.');
  }

  return serverOfSlot(Number(slot));
}
