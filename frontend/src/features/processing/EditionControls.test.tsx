import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { EditionSchema } from '@/api';
import { EditionControls } from '@/features/processing/EditionControls';
import { ProblemError } from '@/shared/http/problem';

/**
 * The edition of the book under the run of the Typesetting stage: a button for each format that asks the server to bind
 * the book, and the link and the state of the last edition of each format.
 *
 * The generated client is replaced by functions the test reads, so what the buttons send is seen as the server gets it.
 */

const sdk = vi.hoisted(() => ({ editions: vi.fn(), bind: vi.fn(), jobs: vi.fn() }));

vi.mock('@/api/sdk.gen', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/sdk.gen')>()),
  listEditionsApiV1BooksBookIdEditionsGet: sdk.editions,
  bindEditionApiV1BooksBookIdEditionsPost: sdk.bind,
  listBookJobsApiV1BooksBookIdJobsGet: sdk.jobs,
}));

const NOT_SET = 'No page kept in the book is set in type yet. Run the Typesetting stage first.';
const READ_FAILED = 'The editions of the book could not be read.';
const NO_JOBS = { data: { items: [], total: 0, page: 1, size: 20, pages: 1 } };
const PDF: EditionSchema = {
  format: 'pdf',
  built_at: '2026-12-25T12:00:00Z',
  size_bytes: 1536,
  pages: 3,
  set_pages: 3,
  current: true,
};

describe('EditionControls', () => {
  let container: HTMLDivElement;
  let root: Root;
  let client: QueryClient;

  async function render(): Promise<void> {
    await act(async () =>
      root.render(
        <QueryClientProvider client={client}>
          <EditionControls bookId="book" />
        </QueryClientProvider>,
      ),
    );
  }

  function find(testId: string): HTMLElement | null {
    return container.querySelector<HTMLElement>(`[data-testid="${testId}"]`);
  }

  beforeEach(() => {
    vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
    sdk.editions.mockReset();
    sdk.bind.mockReset();
    sdk.jobs.mockReset();

    sdk.editions.mockResolvedValue({ data: [] });
    sdk.bind.mockResolvedValue({ data: { id: 'job' } });
    sdk.jobs.mockResolvedValue(NO_JOBS);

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

  it('asks the server to bind the book in the format of the button', async () => {
    await render();

    await act(async () => {
      find('bind-epub')?.click();
    });

    expect(sdk.bind).toHaveBeenCalledTimes(1);
    expect(sdk.bind.mock.calls[0]?.[0]).toMatchObject({
      path: { book_id: 'book' },
      body: { format: 'epub' },
    });
  });

  it('offers no file of a format the book was never bound in', async () => {
    await render();

    expect(find('download-pdf')).toBeNull();
    expect(find('bind-pdf')?.textContent).toBe('Bind PDF');
  });

  it('links the last edition of a format with its pages and size', async () => {
    sdk.editions.mockResolvedValue({ data: [PDF] });
    await render();

    await vi.waitFor(() => {
      expect(find('download-pdf')?.getAttribute('href')).toBe(
        '/api/v1/books/book/editions/pdf/file',
      );
    });
    expect(find('edition-details-pdf')?.textContent).toContain('3 pages · 1.5 KB');
    expect(find('bind-pdf')?.textContent).toBe('Bind PDF again');
    expect(find('edition-outdated-pdf')).toBeNull();
  });

  it('says how many pages of an edition of part of the book were set', async () => {
    sdk.editions.mockResolvedValue({ data: [{ ...PDF, set_pages: 2 }] });
    await render();

    await vi.waitFor(() => {
      expect(find('edition-details-pdf')?.textContent).toContain('2 of 3 pages set · 1.5 KB');
    });
  });

  it('says an edition is behind once the pages, the description or the numbering changed', async () => {
    sdk.editions.mockResolvedValue({ data: [{ ...PDF, current: false }] });
    await render();

    await vi.waitFor(() => {
      expect(find('edition-outdated-pdf')?.textContent).toContain(
        'The pages, the description or the page numbers of the book changed',
      );
    });
  });

  it('waits while a binding is queued or running', async () => {
    sdk.jobs.mockResolvedValue({
      data: {
        items: [
          {
            id: 'j',
            state: 'queued',
            kind: 'bind-edition',
            stage: null,
            progress: { done: 0, total: 0 },
            error: '',
            created_at: '2026-12-25T12:00:00Z',
            started_at: null,
            finished_at: null,
          },
        ],
        total: 1,
        page: 1,
        size: 20,
        pages: 1,
      },
    });
    await render();

    await vi.waitFor(() => {
      expect(find('bind-pdf')?.hasAttribute('disabled')).toBe(true);
    });
    expect(find('bind-epub')?.textContent).toBe('Binding…');
  });

  it('shows why the server refused to bind', async () => {
    sdk.bind.mockRejectedValue(new ProblemError(NOT_SET, 409, null, []));
    await render();

    await act(async () => {
      find('bind-pdf')?.click();
    });

    await vi.waitFor(() => {
      expect(container.textContent).toContain(NOT_SET);
    });
  });

  it('shows why the editions could not be read instead of offering the book as never bound', async () => {
    sdk.editions.mockRejectedValue(new ProblemError(READ_FAILED, 500, null, []));
    await render();

    await vi.waitFor(() => {
      expect(container.textContent).toContain(READ_FAILED);
    });
  });
});
