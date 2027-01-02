import type { Query, QueryClient, QueryFilters } from '@tanstack/react-query';
import type * as sdk from '@/api/sdk.gen';

/**
 * Refreshing the cached answers of the server after a change, which every feature that changes something shares.
 */

// The queries that are read once more when their read in flight ends, so the changes that arrive during one read ask
// for one read after it and not one each
const readingAgain = new WeakSet<Query>();

/**
 * Mark some queries stale and read them again after a change of the book, whether this screen made it or its events
 * told of it.
 *
 * `invalidateQueries` on a query whose first read is still in flight joins that read instead of starting a new one, so
 * the answer it brings was asked for before the change and lacks it. Cancelling that read loses it instead: during a
 * run the changes come faster than a read of the rows of a stage ends, so each read is cancelled by the next change
 * and a step opened during the run shows no rows until the run is over. A read in flight is therefore left to end and
 * show what it brings, and the query is read once more right after it, however many changes arrived meanwhile. The
 * other queries are read again at once.
 *
 * The same holds for the tabs of a book: each reads its queries again on every burst of the events of the book, and a
 * server slower than the bursts would otherwise see each read cancelled by the next one after it had begun the work of
 * it, so the reads it never finished would pile up and leave every other request of the server waiting.
 *
 * @param queryClient The client that holds the queries.
 * @param filters The queries to refresh: a key that is a prefix matches every query that extends it.
 */
export async function refreshQueries(
  queryClient: QueryClient,
  filters: Pick<QueryFilters, 'queryKey' | 'predicate'>,
): Promise<void> {
  for (const query of queryClient.getQueryCache().findAll(filters)) {
    if (query.state.fetchStatus !== 'idle') {
      readAgainAfter(queryClient, query);
    }
  }
  await queryClient.invalidateQueries({ ...filters, fetchStatus: 'idle' });
}

/**
 * Read a query again once its read in flight ends, unless that is already arranged.
 *
 * The read that follows starts after the change that asked for it, so it may join a read someone else started in the
 * meantime, which came after the change as well.
 */
function readAgainAfter(queryClient: QueryClient, query: Query): void {
  const read = query.promise;
  if (read === undefined || readingAgain.has(query)) {
    return;
  }

  readingAgain.add(query);

  // A read that fails or is cancelled is followed all the same, since the query still lacks the change
  void read
    .catch(() => undefined)
    .then(() => {
      readingAgain.delete(query);
      return queryClient.invalidateQueries(
        { queryKey: query.queryKey, exact: true },
        { cancelRefetch: false },
      );
    });
}

/**
 * The identifier of the endpoint a key of the generated client was built for.
 *
 * @param key The key of a query.
 * @returns The identifier of the endpoint, or nothing for a key the generated client did not build.
 */
export function queryIdOf(key: readonly unknown[]): unknown {
  const head = key[0];
  return typeof head === 'object' && head !== null && '_id' in head ? head._id : undefined;
}

const MODELS_QUERY: keyof typeof sdk = 'listModelsApiV1ProcessorsKeyModelsGet';

/**
 * Mark the models the steps can read with out of date, for every processor, so a list on screen shows a model that was
 * just installed, or a cloud model whose key was just saved or removed, as it now stands. A model of the machine is
 * the same for every book, and a cloud model is ready by the keys of the signed-in account, so the key names no book.
 */
export function invalidateModels(queryClient: QueryClient): Promise<void> {
  return refreshQueries(queryClient, {
    predicate: (query) => queryIdOf(query.queryKey) === MODELS_QUERY,
  });
}
