import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ActivityChip } from '@/features/workspace/ActivityChip';

/**
 * The chip of the header, which is the one place the progress of a job is counted.
 *
 * The generated client is replaced by a function the test reads, so the chip shows the jobs the test gives it.
 */

const sdk = vi.hoisted(() => ({ jobs: vi.fn() }));

vi.mock('@/api/sdk.gen', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/sdk.gen')>()),
  listBookJobsApiV1BooksBookIdJobsGet: sdk.jobs,
}));

describe('ActivityChip', () => {
  let container: HTMLDivElement;
  let root: Root;

  const chip = (): HTMLElement | null => container.querySelector('[data-testid="activity-chip"]');

  function render(items: readonly object[]): void {
    sdk.jobs.mockResolvedValue({
      data: { items, total: items.length, page: 1, size: 20, pages: 1 },
    });
    act(() =>
      root.render(
        <QueryClientProvider client={new QueryClient()}>
          <ActivityChip bookId="book" />
        </QueryClientProvider>,
      ),
    );
  }

  beforeEach(() => {
    vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
    sdk.jobs.mockReset();
    container = document.createElement('div');
    document.body.append(container);
    root = createRoot(container);
  });

  afterEach(() => {
    act(() => root.unmount());
    container.remove();
    vi.unstubAllGlobals();
  });

  it('names the run that is going by its stage and counts its pages', async () => {
    render([
      {
        id: 'run',
        kind: 'run-stage',
        stage: 'geometry',
        state: 'running',
        progress: { done: 0, total: 2, fraction: 0 },
        created_at: '2026-01-01T10:00:00Z',
        started_at: '2026-01-01T10:00:00Z',
      },
    ]);

    await vi.waitFor(() => expect(chip()?.textContent).toBe('Geometry run · 0 of 2'));
    expect(chip()?.dataset.busy).toBe('true');
  });

  it('is at rest while no job is queued or running', async () => {
    render([]);

    await vi.waitFor(() => expect(sdk.jobs).toHaveBeenCalled());
    expect(chip()?.textContent).toBe('Activity');
    expect(chip()?.dataset.busy).toBe('false');
  });
});
