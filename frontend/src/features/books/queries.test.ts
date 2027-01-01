import { QueryClient, QueryObserver } from '@tanstack/react-query';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  bookApiV1BooksBookIdGetQueryKey,
  listBookJobsApiV1BooksBookIdJobsGetQueryKey,
  listHistoryApiV1BooksBookIdPagesPageIdHistoryStageStepIdGetQueryKey,
  listPageStepsApiV1BooksBookIdStagesStagePagesPageIdStepsGetQueryKey,
  listStagePagesApiV1BooksBookIdStagesStagePagesGetQueryKey,
  listStagesApiV1BooksBookIdStagesGetQueryKey,
  listVersionsApiV1BooksBookIdPagesPageIdVersionsGetQueryKey,
} from '@/api/@tanstack/react-query.gen';
import {
  invalidateBook,
  invalidateHistory,
  invalidateJobs,
  invalidateStageRows,
  invalidateStageSummary,
  invalidateVersions,
  refreshQueries,
} from '@/features/books/queries';

/**
 * The refresh that follows a change the screen has just made: a read that is still in flight was asked for before the
 * change, so the refresh must not join it.
 */

interface Deferred<T> {
  promise: Promise<T>;
  resolve: (value: T) => void;
}

function deferred<T>(): Deferred<T> {
  let resolve: (value: T) => void = () => undefined;
  const promise = new Promise<T>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}

describe('refreshQueries', () => {
  let client: QueryClient;
  let unsubscribe: () => void;

  beforeEach(() => {
    client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    unsubscribe = () => undefined;
  });

  afterEach(() => {
    unsubscribe();
    client.clear();
  });

  /**
   * Watch a query whose first read is held back, as a screen does that has just opened, and return what it reads.
   *
   * @param queryKey The key of the query.
   * @returns The first read, to be resolved with the old data, the function every read goes through, and the observer.
   */
  function watch(queryKey: readonly unknown[]) {
    const first = deferred<string>();
    const queryFn = vi.fn().mockReturnValueOnce(first.promise).mockResolvedValue('new');
    const observer = new QueryObserver<string>(client, { queryKey, queryFn });
    unsubscribe = observer.subscribe(() => undefined);
    return { first, queryFn, observer };
  }

  it('reads again, after the change, a query whose first read is still in flight', async () => {
    const key = ['rows'];
    const { first, queryFn, observer } = watch(key);

    await refreshQueries(client, { queryKey: key });
    // The first read was asked for before the change and answers with what the change has since replaced
    first.resolve('old');

    await vi.waitFor(() => expect(observer.getCurrentResult().data).toBe('new'));
    expect(queryFn).toHaveBeenCalledTimes(2);
  });

  it('shows what a read in flight brings, and reads once more after it however many changes came meanwhile', async () => {
    const key = ['rows'];
    const first = deferred<string>();
    const second = deferred<string>();
    const queryFn = vi.fn().mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise);
    const observer = new QueryObserver<string>(client, { queryKey: key, queryFn });
    const seen: (string | undefined)[] = [];
    unsubscribe = observer.subscribe((result) => seen.push(result.data));

    // A run commits changes faster than a read of the rows ends
    for (let change = 0; change < 5; change += 1) {
      await refreshQueries(client, { queryKey: key });
    }
    first.resolve('old');
    await vi.waitFor(() => expect(queryFn).toHaveBeenCalledTimes(2));
    second.resolve('new');

    await vi.waitFor(() => expect(observer.getCurrentResult().data).toBe('new'));
    // The first read was not cancelled: the strip shows its rows while the next read is in flight
    expect(seen).toContain('old');
    expect(queryFn).toHaveBeenCalledTimes(2);
  });

  it('reads again the rows of a stage whose first read is still in flight', async () => {
    const key = listStagePagesApiV1BooksBookIdStagesStagePagesGetQueryKey({
      path: { book_id: 'book', stage: 'cleanup' },
    });
    const { first, queryFn, observer } = watch(key);

    await invalidateStageRows(client, 'book', 'cleanup');
    first.resolve('old');

    await vi.waitFor(() => expect(observer.getCurrentResult().data).toBe('new'));
    expect(queryFn).toHaveBeenCalledTimes(2);
  });

  it('reads again the steps of a page of the stage whose rows changed, and of no other stage or book', async () => {
    const keyOf = (book: string, stage: 'cleanup' | 'geometry') =>
      listPageStepsApiV1BooksBookIdStagesStagePagesPageIdStepsGetQueryKey({
        path: { book_id: book, stage, page_id: 'page' },
        query: { step: ['a', 'b'] },
      });
    for (const key of [
      keyOf('book', 'cleanup'),
      keyOf('book', 'geometry'),
      keyOf('other', 'cleanup'),
    ]) {
      client.setQueryData(key, 'old');
    }

    await invalidateStageRows(client, 'book', 'cleanup');

    expect(client.getQueryState(keyOf('book', 'cleanup'))?.isInvalidated).toBe(true);
    expect(client.getQueryState(keyOf('book', 'geometry'))?.isInvalidated).toBe(false);
    expect(client.getQueryState(keyOf('other', 'cleanup'))?.isInvalidated).toBe(false);
  });

  it('reads again the results of a page whose first read is still in flight', async () => {
    const key = listVersionsApiV1BooksBookIdPagesPageIdVersionsGetQueryKey({
      path: { book_id: 'book', page_id: 'page' },
      query: { stage: 'cleanup' },
    });
    const { first, queryFn, observer } = watch(key);

    await invalidateVersions(client, 'book', 'page');
    first.resolve('old');

    await vi.waitFor(() => expect(observer.getCurrentResult().data).toBe('new'));
    expect(queryFn).toHaveBeenCalledTimes(2);
  });

  it.each([
    [
      'the book',
      () => bookApiV1BooksBookIdGetQueryKey({ path: { book_id: 'book' } }),
      invalidateBook,
    ],
    [
      'the summary of the stages',
      () => listStagesApiV1BooksBookIdStagesGetQueryKey({ path: { book_id: 'book' } }),
      invalidateStageSummary,
    ],
    [
      'the jobs',
      () => listBookJobsApiV1BooksBookIdJobsGetQueryKey({ path: { book_id: 'book' } }),
      invalidateJobs,
    ],
  ] as const)(
    'leaves a read of %s in flight to end, as every tab of the book reads it again on each burst of its events',
    async (_read, keyOf, refresh) => {
      // Twenty tabs read the book again on each burst, and a read cancelled by the next burst after the server began
      // it is work the server does for nothing, so a slow server would only fall further behind
      const key = keyOf();

      const aborted = vi.fn();
      const first = deferred<string>();
      const queryFn = vi
        .fn()
        .mockImplementationOnce(({ signal }: { signal: AbortSignal }) => {
          signal.addEventListener('abort', aborted);
          return first.promise;
        })
        .mockResolvedValue('new');

      const observer = new QueryObserver<string>(client, { queryKey: key, queryFn });
      unsubscribe = observer.subscribe(() => undefined);

      for (let burst = 0; burst < 3; burst += 1) {
        await refresh(client, 'book');
      }
      first.resolve('old');

      await vi.waitFor(() => expect(observer.getCurrentResult().data).toBe('new'));
      expect(aborted).not.toHaveBeenCalled();
      expect(queryFn).toHaveBeenCalledTimes(2);
    },
  );

  it('reads again the histories of the steps whose first read is still in flight', async () => {
    const key = listHistoryApiV1BooksBookIdPagesPageIdHistoryStageStepIdGetQueryKey({
      path: { book_id: 'book', page_id: 'page', stage: 'cleanup', step_id: 'step' },
    });
    const { first, queryFn, observer } = watch(key);

    await invalidateHistory(client);
    first.resolve('old');

    await vi.waitFor(() => expect(observer.getCurrentResult().data).toBe('new'));
    expect(queryFn).toHaveBeenCalledTimes(2);
  });
});
