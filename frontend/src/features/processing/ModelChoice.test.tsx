import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import {
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
  RouterContextProvider,
} from '@tanstack/react-router';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { JobSchema, ModelChoiceSchema } from '@/api';
import { processing, processor } from '@/features/processing/fixtures';
import { ModelChoice } from '@/features/processing/ModelChoice';
import { NO_SERVER_POLL_MS } from '@/features/processing/queries';
import type { StepDraft } from '@/features/processing/recipe';
import { MESSAGES } from '@/shared/messages';

/**
 * The models of a step whose processor lets it choose one: each with its state, the chosen one marked, and the button
 * that installs the chosen one when the server can, which waits for the recipe to be saved and shows how far the job
 * has come.
 *
 * The generated client is replaced by functions the test reads, so what the panel sends is seen as the server gets it.
 * The link to the settings of the account needs a router, so the panel is drawn in the context of a small one that has
 * the settings route and nothing else.
 */

const sdk = vi.hoisted(() => ({ models: vi.fn(), install: vi.fn(), job: vi.fn(), jobs: vi.fn() }));

vi.mock('@/api/sdk.gen', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/sdk.gen')>()),
  listModelsApiV1ProcessorsKeyModelsGet: sdk.models,
  installStepModelApiV1BooksBookIdStepsStepIdModelInstallationPost: sdk.install,
  readJobApiV1BooksBookIdJobsJobIdGet: sdk.job,
  listBookJobsApiV1BooksBookIdJobsGet: sdk.jobs,
}));

const BUTTON = '[data-testid="model-install"]';
const NEEDS_KEY = '[data-testid="model-needs-key"]';
const READER = processor('reader.key', {
  stage: 'recognition',
  outputs: ['text'],
  model_parameter: 'language',
});

const MODELS: ModelChoiceSchema[] = [
  { name: 'old', title: 'Russian before 1918', state: 'missing', installable: true },
  { name: 'new', title: 'Russian', state: 'ready', installable: false },
  { name: 'far', title: 'Cloud reader', state: 'needs-key', installable: false },
  { name: 'near', title: 'Local reader', state: 'no-server', installable: false },
];

function job(state: JobSchema['state'], fraction: number, error = '', model = 'old'): JobSchema {
  return {
    id: 'job-1',
    kind: 'install-model',
    stage: null,
    model,
    state,
    progress: { done: Math.round(fraction * 100), total: 100, fraction },
    error,
    created_at: '2026-12-01T00:00:00Z',
    started_at: null,
    finished_at: null,
  };
}

function listOf(items: JobSchema[]) {
  return { items, total: items.length, page: 1, size: 20, pages: 1 };
}

describe('ModelChoice', () => {
  let container: HTMLDivElement;
  let root: Root;
  let client: QueryClient;

  function render(params: Record<string, unknown>, dirty = false): void {
    const step: StepDraft = {
      id: 'step-0',
      stepId: 'id-reader',
      processorKey: READER.key,
      params,
      enabled: true,
    };

    const rootRoute = createRootRoute();
    const router = createRouter({
      routeTree: rootRoute.addChildren([
        createRoute({ getParentRoute: () => rootRoute, path: '/settings' }),
      ]),
      history: createMemoryHistory({ initialEntries: ['/'] }),
    });

    act(() =>
      root.render(
        <QueryClientProvider client={client}>
          <RouterContextProvider router={router}>
            <ModelChoice processing={processing({ dirty })} step={step} processor={READER} />
          </RouterContextProvider>
        </QueryClientProvider>,
      ),
    );
  }

  const rows = (): HTMLElement[] => [
    ...container.querySelectorAll<HTMLElement>('[data-testid="model-row"]'),
  ];
  const button = (): HTMLButtonElement | null => container.querySelector(BUTTON);

  beforeEach(() => {
    vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
    sdk.models.mockReset();
    sdk.install.mockReset();
    sdk.job.mockReset();
    sdk.jobs.mockReset();

    sdk.models.mockResolvedValue({ data: MODELS });
    sdk.install.mockResolvedValue({ data: job('queued', 0) });
    sdk.job.mockResolvedValue({ data: job('running', 0.4) });
    sdk.jobs.mockResolvedValue({ data: listOf([]) });

    container = document.createElement('div');
    document.body.append(container);
    root = createRoot(container);
    client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  });

  afterEach(() => {
    act(() => root.unmount());
    container.remove();
    client.clear();
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it('lists the models of the processor with the state of each, and marks the one the settings choose', async () => {
    render({ language: 'old' });

    await vi.waitFor(() => expect(rows()).toHaveLength(4));

    expect(sdk.models.mock.calls[0]?.[0]).toMatchObject({ path: { key: 'reader.key' } });
    expect(rows().map((row) => row.dataset.chosen)).toEqual(['true', 'false', 'false', 'false']);

    expect(container.textContent).toContain('Not installed');
    expect(container.textContent).toContain('Ready');
    expect(container.textContent).toContain('Needs the key of its provider');
    expect(container.textContent).toContain('The local model server does not answer');
  });

  it('links a list with a model that needs a key to the settings of the account', async () => {
    render({ language: 'far' });

    await vi.waitFor(() => expect(container.querySelector(NEEDS_KEY)).not.toBeNull());
    expect(container.querySelector<HTMLAnchorElement>(`${NEEDS_KEY} a`)?.getAttribute('href')).toBe(
      '/settings',
    );
  });

  it('asks for the recipe to be saved before it links to the settings, since leaving the stage drops the draft', async () => {
    render({ language: 'far' }, true);

    await vi.waitFor(() => expect(container.querySelector(NEEDS_KEY)).not.toBeNull());
    expect(container.querySelector(`${NEEDS_KEY} a`)).toBeNull();
    expect(container.querySelector(NEEDS_KEY)?.textContent).toContain(
      MESSAGES.processing.steps.models.saveBeforeSettings,
    );
  });

  it('shows no link to the settings when no model needs a key', async () => {
    sdk.models.mockResolvedValue({ data: MODELS.filter((model) => model.state !== 'needs-key') });
    render({ language: 'new' });

    await vi.waitFor(() => expect(rows()).toHaveLength(3));
    expect(container.querySelector(NEEDS_KEY)).toBeNull();
  });

  it('offers no install for a chosen model that is ready or that the server cannot install', async () => {
    render({ language: 'new' });
    await vi.waitFor(() => expect(rows()).toHaveLength(4));
    expect(button()).toBeNull();

    render({ language: 'far' });
    expect(button()).toBeNull();
  });

  it('installs the chosen model for the saved step and shows how far the job has come', async () => {
    render({ language: 'old' });
    await vi.waitFor(() => expect(button()?.textContent).toContain('Install Russian before 1918'));

    await act(async () => button()?.click());

    expect(sdk.install.mock.calls[0]?.[0]).toMatchObject({
      path: { book_id: 'book', step_id: 'id-reader' },
    });
    await vi.waitFor(() => expect(button()?.textContent).toContain('Installing… 40%'));
    expect(button()?.disabled).toBe(true);
    expect(container.querySelector('[data-testid="model-install-progress"]')).not.toBeNull();
  });

  it('says the install waits while the jobs of the book before it run', async () => {
    sdk.job.mockResolvedValue({ data: job('queued', 0, '') });
    render({ language: 'old' });
    await vi.waitFor(() => expect(button()).not.toBeNull());

    await act(async () => button()?.click());

    await vi.waitFor(() =>
      expect(container.querySelector('[data-testid="model-install-waiting"]')).not.toBeNull(),
    );
  });

  it('says why the install failed once its job ends', async () => {
    sdk.job.mockResolvedValue({ data: job('failed', 0.4, 'The download was refused.') });
    render({ language: 'old' });
    await vi.waitFor(() => expect(button()).not.toBeNull());

    await act(async () => button()?.click());

    await vi.waitFor(() =>
      expect(container.textContent).toContain(
        'The model was not installed. The download was refused.',
      ),
    );
    expect(button()?.disabled).toBe(false);
  });

  it('waits for the recipe to be saved, since the job reads the saved settings', async () => {
    render({ language: 'old' }, true);

    await vi.waitFor(() => expect(button()?.disabled).toBe(true));
    expect(container.textContent).toContain('Save the recipe before installing the model.');
  });

  it('shows an install the book is running when the panel is drawn anew, and offers no second one', async () => {
    sdk.jobs.mockResolvedValue({ data: listOf([job('running', 0.6)]) });

    render({ language: 'old' });

    await vi.waitFor(() => expect(button()?.textContent).toContain('Installing… 60%'));
    expect(button()?.disabled).toBe(true);
  });

  it('shows no install of another model the book is running as the install of the chosen one', async () => {
    sdk.jobs.mockResolvedValue({ data: listOf([job('running', 0.6, '', 'new')]) });

    render({ language: 'old' });

    await vi.waitFor(() => expect(button()?.textContent).toBe('Install Russian before 1918'));
    expect(button()?.disabled).toBe(false);
    expect(container.querySelector('[data-testid="model-install-progress"]')).toBeNull();
  });

  it('asks for the models again while the server of a model does not answer, and stops once it does', async () => {
    const local = { name: 'near', title: 'Local reader' };
    const away: ModelChoiceSchema[] = [{ ...local, state: 'no-server', installable: false }];
    const started: ModelChoiceSchema[] = [{ ...local, state: 'missing', installable: true }];
    sdk.models.mockResolvedValueOnce({ data: away }).mockResolvedValue({ data: started });
    vi.useFakeTimers({ shouldAdvanceTime: true });

    render({ language: 'near' });
    await vi.waitFor(() => expect(rows()[0]?.dataset.state).toBe('no-server'));
    await act(async () => vi.advanceTimersByTimeAsync(NO_SERVER_POLL_MS));
    await vi.waitFor(() => expect(rows()[0]?.dataset.state).toBe('missing'));
    await act(async () => vi.advanceTimersByTimeAsync(NO_SERVER_POLL_MS * 2));

    expect(sdk.models).toHaveBeenCalledTimes(2);
  });
});
