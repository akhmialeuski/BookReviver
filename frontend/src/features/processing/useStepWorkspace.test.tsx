import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { CarryOverSchema, FigureState, StagePageSchema, StepFlag } from '@/api';
import { page, row, stepPage } from '@/features/pages/fixtures';
import { deskew, processing, processor, recipe, step } from '@/features/processing/fixtures';
import type { StripItem } from '@/features/processing/strip';
import { type StepWorkspace, useStepWorkspace } from '@/features/processing/useStepWorkspace';

/**
 * The workspace of the open step: which step the address names, what that step did on every page of the book, and the
 * state of each step on the open page.
 *
 * The generated client is replaced by functions the test reads, so the requests are seen as the server gets them: the
 * open step is read for the whole book, and every step for the open page in one request.
 */

const sdk = vi.hoisted(() => ({ rows: vi.fn(), steps: vi.fn() }));

vi.mock('@/api/sdk.gen', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/sdk.gen')>()),
  listStagePagesApiV1BooksBookIdStagesStagePagesGet: sdk.rows,
  listPageStepsApiV1BooksBookIdStagesStagePagesPageIdStepsGet: sdk.steps,
}));

const SAVED = recipe('r1', {
  steps: [
    step('geometry.perspective', { step_id: 'a' }),
    step('geometry.deskew', { step_id: 'b' }),
    step('geometry.deskew', { step_id: 'c' }),
  ],
});
const STATE = processing({
  catalogue: [processor('geometry.perspective', { title: 'Perspective' }), deskew()],
  recipes: [SAVED],
  recipe: SAVED,
});
// The second page of the book is open
const CURRENT: StripItem = { page: page('p2', { position: 1 }), row: row('p2') };

/** What a step says of a page. */
type States = Record<string, Record<string, FigureState>>;

/** What the server is asked for the rows of a step: the step, the page of the window and its size. */
interface RowsRequest {
  query: { step: string; page: number; size: number };
}

/** What the server is asked for the rows of a page at steps: the page, and the steps in the order of the rows. */
interface StepsRequest {
  path: { page_id: string };
  query: { step: string[]; page: number; size: number };
}

/** The size of the window that reads the whole book for the open step. */
const WHOLE_BOOK = 1000;

function stepRow(stepId: string, pageId: string, state: FigureState): StagePageSchema {
  const flags: StepFlag[] =
    state === 'by-hand' ? ['by-hand'] : state === 'skipped' ? ['skipped'] : [];
  return row(pageId, { step: stepPage(stepId, state, { flags }) });
}

describe('useStepWorkspace', () => {
  let container: HTMLDivElement;
  let root: Root;
  let client: QueryClient;
  let seen: StepWorkspace | undefined;

  /** What each step of the test book says of each of its pages. */
  const STATES: States = {
    a: { p1: 'default', p2: 'found', p3: 'default' },
    b: { p1: 'found', p2: 'by-hand', p3: 'skipped' },
    c: { p1: 'skipped', p2: 'skipped', p3: 'found' },
  };

  /** Answer a request for the rows of a step for the whole book as the server does. */
  async function serveRows({ query }: RowsRequest) {
    const items = ['p1', 'p2', 'p3'].map((id) =>
      stepRow(query.step, id, STATES[query.step]?.[id] ?? 'default'),
    );
    return { data: { items, total: 3, page: query.page, size: query.size, pages: 1 } };
  }

  /** Answer a request for the rows of a page at steps as the server does: one row for each step, in their order. */
  async function serveSteps({ path, query }: StepsRequest) {
    const items = query.step.map((id) => stepPage(id, STATES[id]?.[path.page_id] ?? 'default'));
    return { data: { items, total: items.length, page: query.page, size: query.size, pages: 1 } };
  }

  function Probe({
    stepId,
    state,
    current,
  }: {
    stepId: string | undefined;
    state: ReturnType<typeof processing>;
    current: StripItem;
  }): null {
    seen = useStepWorkspace(state, stepId, current);
    return null;
  }

  async function render(
    stepId: string | undefined,
    state = STATE,
    current = CURRENT,
  ): Promise<void> {
    await act(async () => {
      root.render(
        <QueryClientProvider client={client}>
          <Probe stepId={stepId} state={state} current={current} />
        </QueryClientProvider>,
      );
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
  }

  beforeEach(() => {
    vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
    seen = undefined;

    sdk.rows.mockReset();
    sdk.rows.mockImplementation(serveRows);
    sdk.steps.mockReset();
    sdk.steps.mockImplementation(serveSteps);

    container = document.createElement('div');
    document.body.append(container);
    root = createRoot(container);

    client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  });

  afterEach(() => {
    act(() => root.unmount());
    container.remove();
    client.clear();
    vi.unstubAllGlobals();
  });

  const requests = (): { step: string; page: number; size: number }[] =>
    sdk.rows.mock.calls.map(([options]) => options.query);
  const stepRequests = (): { page: string; steps: string[] }[] =>
    sdk.steps.mock.calls.map(([options]) => ({
      page: options.path.page_id,
      steps: options.query.step,
    }));

  it('reads the open step for the whole book and every step for the open page in one request', async () => {
    await render('b');

    expect(requests()).toEqual([expect.objectContaining({ step: 'b', size: WHOLE_BOOK })]);
    expect(stepRequests()).toEqual([{ page: 'p2', steps: ['a', 'b', 'c'] }]);
  });

  it('tells the state of every step on the open page', async () => {
    await render('b');

    expect([...(seen?.states ?? [])]).toEqual([
      ['a', 'found'],
      ['b', 'by-hand'],
      ['c', 'skipped'],
    ]);
  });

  it('names the open step and the page it did on the open page', async () => {
    await render('b');

    expect(seen?.open?.number).toBe(2);
    expect(seen?.page?.state).toBe('by-hand');
  });

  it('moves to another step without reading the book again for the one it leaves', async () => {
    await render('b');
    await render('c');

    expect(seen?.open?.stepId).toBe('c');
    expect(seen?.page?.state).toBe('skipped');
    expect(requests().map((query) => query.step)).toEqual(['b', 'c']);
    expect(stepRequests()).toHaveLength(1);
  });

  it('reads the steps of the open page when no step is open, so the bar still has its dots', async () => {
    await render(undefined);

    expect(seen?.open).toBeNull();
    expect(requests()).toEqual([]);
    expect([...(seen?.states ?? [])]).toEqual([
      ['a', 'found'],
      ['b', 'by-hand'],
      ['c', 'skipped'],
    ]);
  });

  it('opens no step for an address that names a step the recipe does not have', async () => {
    await render('gone');

    expect(seen?.open).toBeNull();
    expect(seen?.page).toBeNull();
  });

  it('reads the steps again for another page, and leaves them without a state until they are read', async () => {
    await render(undefined);
    sdk.steps.mockImplementation(() => new Promise(() => undefined));
    await render(undefined, STATE, { page: page('p3', { position: 2 }), row: row('p3') });

    expect(stepRequests().map((request) => request.page)).toEqual(['p2', 'p3']);
    expect([...(seen?.states ?? [])].map(([, state]) => state)).toEqual([null, null, null]);
  });

  it('gives the rows of the open step with the flags the server put on them, and none when no step is open', async () => {
    await render('b');
    const withStep = seen?.rows?.map((entry) => [entry.page_id, entry.step?.flags]);
    await render(undefined);

    expect(withStep).toEqual([
      ['p1', []],
      ['p2', ['by-hand']],
      ['p3', ['skipped']],
    ]);
    expect(seen?.rows).toBeNull();
  });

  it('waits for the rows of the open step while they are read, and not once they are, nor with no step open', async () => {
    // The read of the whole book for the open step never answers, and the steps of the open page do
    sdk.rows.mockImplementation(() => new Promise(() => undefined));
    await render('b');
    const whileRead = { rows: seen?.rows, pending: seen?.rowsPending };

    sdk.rows.mockImplementation(serveRows);
    await render('c');
    const afterRead = { rows: seen?.rows?.length, pending: seen?.rowsPending };

    await render(undefined);

    expect(whileRead).toEqual({ rows: null, pending: true });
    expect(afterRead).toEqual({ rows: 3, pending: false });
    expect(seen?.rowsPending).toBe(false);
  });

  it('waits for the step an address names while the recipe that holds it is still read, and not for a step it lacks', async () => {
    // The recipe is not read yet, so the bar has no step, and the address already names one
    await render('b', { ...STATE, recipe: undefined, ready: false });
    const whileRecipeIsRead = { open: seen?.open, pending: seen?.rowsPending };
    await render('gone');

    expect(whileRecipeIsRead).toEqual({ open: null, pending: true });
    expect({ open: seen?.open, pending: seen?.rowsPending }).toEqual({
      open: null,
      pending: false,
    });
  });

  it('stops waiting for the rows of the open step when their read fails, which leaves them null', async () => {
    sdk.rows.mockImplementation(async () => {
      throw new Error('The rows of the step are not served.');
    });

    await render('b');

    expect({ rows: seen?.rows, pending: seen?.rowsPending }).toEqual({
      rows: null,
      pending: false,
    });
  });

  it('has the bar of steps for Cleanup as it has for Geometry', async () => {
    const cleanup = recipe('c1', {
      stage: 'cleanup',
      steps: [
        step('cleanup.binarize', { step_id: 'a' }),
        step('cleanup.thickness', { step_id: 'b' }),
      ],
    });
    await render('b', {
      ...STATE,
      stage: 'cleanup',
      catalogue: [
        processor('cleanup.binarize', { title: 'Binarization', stage: 'cleanup' }),
        processor('cleanup.thickness', { title: 'Thickness', stage: 'cleanup' }),
      ],
      recipes: [cleanup],
      recipe: cleanup,
    });

    expect(seen?.steps.map((entry) => entry.title)).toEqual(['Binarization', 'Thickness']);
    expect(seen?.open?.title).toBe('Thickness');
    expect(requests()).toEqual(
      expect.arrayContaining([expect.objectContaining({ step: 'b', size: WHOLE_BOOK })]),
    );
  });

  describe('what a carry-over did', () => {
    // A carry-over that reached no page, which is enough to tell one result from another by identity
    const DONE = { batch_id: 'one', changes: [], skipped: [] } satisfies CarryOverSchema;
    const OTHER_PAGE: StripItem = { page: page('p3', { position: 2 }), row: row('p3') };

    it('stays with its step when the open page changes and changes back', async () => {
      await render('b');
      act(() => seen?.setCarried(DONE));
      expect(seen?.carried).toBe(DONE);

      await render('b', STATE, OTHER_PAGE);
      expect(seen?.carried).toBe(DONE);

      await render('b', STATE, CURRENT);
      expect(seen?.carried).toBe(DONE);
    });

    it('belongs to the step it was made on and to no other', async () => {
      await render('b');
      act(() => seen?.setCarried(DONE));

      await render('c');
      expect(seen?.carried).toBeNull();

      await render('b');
      expect(seen?.carried).toBe(DONE);
    });

    it('is forgotten once it is taken back', async () => {
      await render('b');
      act(() => seen?.setCarried(DONE));
      act(() => seen?.setCarried(null));

      expect(seen?.carried).toBeNull();
    });

    it('is not kept while no step is open', async () => {
      await render(undefined);
      act(() => seen?.setCarried(DONE));
      await render('b');

      expect(seen?.carried).toBeNull();
    });
  });

  it('reads nothing for a stage that has no bar of steps', async () => {
    await render('b', { ...STATE, stage: 'page-split' });

    expect(sdk.rows).not.toHaveBeenCalled();
    expect(seen?.steps).toEqual([]);
    expect(seen?.open).toBeNull();
  });
});
