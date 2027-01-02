import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { StageOrderIssueSchema, StageOrderSchema } from '@/api';
import { getStageOrderApiV1BooksBookIdStageOrderGetQueryKey } from '@/api/@tanstack/react-query.gen';
import { processor } from '@/features/processing/fixtures';
import { processorsOptions } from '@/features/processing/queries';
import { StageOrderDialog } from '@/features/workspace/StageOrderDialog';
import { ProblemError } from '@/shared/http/problem';

/**
 * The window that puts the image stages of a book in another order: it moves a stage at a time, sends the whole order
 * on save, lists the steps the kept order puts off their place, and shows the reason the server refuses an order with.
 */

const sdk = vi.hoisted(() => ({ put: vi.fn() }));

vi.mock('@/api/sdk.gen', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/sdk.gen')>()),
  putStageOrderApiV1BooksBookIdStageOrderPut: sdk.put,
}));

const BOOK_ID = 'book-1';

const DEFAULT_ORDER: StageOrderSchema = {
  image: ['layout', 'background', 'cleanup'],
  stages: [
    'import',
    'page-split',
    'page-order',
    'geometry',
    'layout',
    'background',
    'cleanup',
    'recognition',
    'proofreading',
    'typesetting',
  ],
  issues: [],
};

const PAPER_ISSUE: StageOrderIssueSchema = {
  stage: 'background',
  processor_key: 'background.paper',
  kind: 'usual',
  other_stage: 'layout',
  kinds: ['text', 'blank'],
  reason:
    'Paper and illumination leaves the pictures Layout found as they are, and without Layout evens them like paper. It also keeps the print of the blocks in cleared margins.',
};

const PAPER_FIRST: StageOrderSchema = {
  ...DEFAULT_ORDER,
  image: ['background', 'layout', 'cleanup'],
  issues: [PAPER_ISSUE],
};

describe('StageOrderDialog', () => {
  let container: HTMLDivElement;
  let root: Root;
  let client: QueryClient;
  const onOpenChange = vi.fn();

  function render(order: StageOrderSchema = DEFAULT_ORDER): void {
    client.setQueryData(
      getStageOrderApiV1BooksBookIdStageOrderGetQueryKey({ path: { book_id: BOOK_ID } }),
      order,
    );
    act(() =>
      root.render(
        <QueryClientProvider client={client}>
          <StageOrderDialog bookId={BOOK_ID} open={true} onOpenChange={onOpenChange} />
        </QueryClientProvider>,
      ),
    );
  }

  const byId = (id: string): HTMLElement | null =>
    document.body.querySelector<HTMLElement>(`[data-testid="${id}"]`);

  const shown = (): (string | null)[] =>
    [...document.body.querySelectorAll('[data-testid="stage-order-list"] > li')].map((item) =>
      item.getAttribute('data-testid'),
    );

  async function press(id: string): Promise<void> {
    await act(async () => {
      byId(id)?.click();
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
  }

  beforeEach(() => {
    vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
    sdk.put.mockReset();
    onOpenChange.mockReset();

    container = document.createElement('div');
    document.body.append(container);
    root = createRoot(container);

    client = new QueryClient({
      defaultOptions: { queries: { retry: false, staleTime: Number.POSITIVE_INFINITY } },
    });

    client.setQueryData(processorsOptions().queryKey, {
      items: [processor('background.paper', { title: 'Paper and illumination' })],
      total: 1,
      page: 1,
      size: 100,
      pages: 1,
    });
  });

  afterEach(() => {
    act(() => root.unmount());
    container.remove();
    client.clear();
    vi.unstubAllGlobals();
  });

  it('moves a stage next to its neighbour and saves nothing until asked', async () => {
    render();
    expect(byId('stage-order-up-layout')?.hasAttribute('disabled')).toBe(true);
    expect(byId('stage-order-down-cleanup')?.hasAttribute('disabled')).toBe(true);
    expect(byId('stage-order-save')?.hasAttribute('disabled')).toBe(true);

    await press('stage-order-down-layout');

    expect(shown()).toEqual([
      'stage-order-background',
      'stage-order-layout',
      'stage-order-cleanup',
    ]);
    expect(byId('stage-order-save')?.hasAttribute('disabled')).toBe(false);
    expect(sdk.put).not.toHaveBeenCalled();
  });

  it('lets a stage moved back to its place go unsaved', async () => {
    render();
    await press('stage-order-down-layout');
    await press('stage-order-up-layout');

    expect(byId('stage-order-save')?.hasAttribute('disabled')).toBe(true);
  });

  it('sends the whole order and closes when it breaks no rule of a step', async () => {
    sdk.put.mockResolvedValue({
      data: { ...DEFAULT_ORDER, image: ['layout', 'cleanup', 'background'] },
    });
    render();
    await press('stage-order-up-cleanup');
    await press('stage-order-save');

    expect(sdk.put.mock.calls[0]?.[0]).toMatchObject({
      path: { book_id: BOOK_ID },
      body: { image: ['layout', 'cleanup', 'background'] },
    });
    expect(onOpenChange).toHaveBeenCalledWith(false);
  });

  it('stays open on an order a step usually avoids and lists the step with its reason', async () => {
    sdk.put.mockResolvedValue({ data: PAPER_FIRST });
    render();
    await press('stage-order-down-layout');
    await press('stage-order-save');

    expect(onOpenChange).not.toHaveBeenCalledWith(false);
    expect(shown()).toEqual([
      'stage-order-background',
      'stage-order-layout',
      'stage-order-cleanup',
    ]);
    const issue = byId('stage-order-issue');
    expect(issue?.textContent).toBe(
      'Paper and illumination in Background comes before Layout in the recipes for Text, Blank page. Paper and illumination leaves the pictures Layout found as they are, and without Layout evens them like paper. It also keeps the print of the blocks in cleared margins.',
    );
    expect(byId('stage-order-save')?.hasAttribute('disabled')).toBe(true);
  });

  it('lists the steps the kept order puts off their place as soon as it opens, those that cannot work apart', () => {
    const required: StageOrderIssueSchema = {
      stage: 'cleanup',
      processor_key: 'cleanup.binarize',
      kind: 'required',
      other_stage: 'layout',
      kinds: ['blank'],
      reason: 'Mixed output keeps the pictures Layout found.',
    };
    render({ ...PAPER_FIRST, issues: [PAPER_ISSUE, required] });

    expect(byId('stage-order-issues-usual')?.textContent).toContain(
      'Paper and illumination in Background',
    );
    expect(byId('stage-order-issues-required')?.textContent).toContain(
      'cleanup.binarize in Cleanup comes before Layout in the recipes for Blank page.',
    );
  });

  it('lists two rules of one step about the same stage as two lines, each with a key of its own', () => {
    const rule = (reason: string): StageOrderIssueSchema => ({
      stage: 'cleanup',
      processor_key: 'cleanup.binarize',
      kind: 'required',
      other_stage: 'layout',
      kinds: ['text'],
      reason,
    });
    const errors = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    render({
      ...PAPER_FIRST,
      issues: [
        rule('Mixed output keeps the pictures Layout found.'),
        rule('A larger output resolution moves what Layout drew.'),
      ],
    });

    const lines = byId('stage-order-issues-required')?.querySelectorAll('li') ?? [];
    const keyed = errors.mock.calls.some((call) => String(call[0]).includes('same key'));
    errors.mockRestore();
    expect(lines).toHaveLength(2);
    expect(keyed).toBe(false);
  });

  it('keeps the moved order and shows the reason of a refusal until the order is moved again', async () => {
    const reason =
      'Mixed output with the picture zones of Layout keeps in tones the pictures Layout found.';
    sdk.put.mockRejectedValue(new ProblemError(reason, 422, null, []));
    render();
    await press('stage-order-up-cleanup');
    await press('stage-order-up-cleanup');
    await press('stage-order-save');

    expect(byId('stage-order-dialog')?.textContent).toContain(reason);
    expect(shown()).toEqual([
      'stage-order-cleanup',
      'stage-order-layout',
      'stage-order-background',
    ]);
    expect(onOpenChange).not.toHaveBeenCalledWith(false);

    await press('stage-order-down-cleanup');

    expect(byId('stage-order-dialog')?.textContent).not.toContain(reason);
  });
});
