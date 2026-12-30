import type { Query, QueryClient, QueryFilters } from '@tanstack/react-query';
import type { Stage } from '@/api';
import {
  bookApiV1BooksBookIdGetQueryKey,
  collectableVersionsApiV1BooksBookIdVersionsCollectableGetQueryKey,
  getStageOrderApiV1BooksBookIdStageOrderGetQueryKey,
  listBookJobsApiV1BooksBookIdJobsGetQueryKey,
  listBooksApiV1BooksGetQueryKey,
  listEditionsApiV1BooksBookIdEditionsGetQueryKey,
  listEditsApiV1BooksBookIdPagesPageIdStagesStageEditsGetQueryKey,
  listPagesApiV1BooksBookIdPagesGetQueryKey,
  listPaginationSectionsApiV1BooksBookIdPaginationSectionsGetQueryKey,
  listProfilesApiV1BooksBookIdRecipeProfilesGetQueryKey,
  listRecipesApiV1BooksBookIdStagesStageRecipesGetQueryKey,
  listScansApiV1BooksBookIdScansGetQueryKey,
  listSourcesApiV1BooksBookIdSourcesGetQueryKey,
  listStagePagesApiV1BooksBookIdStagesStagePagesGetQueryKey,
  listStagesApiV1BooksBookIdStagesGetQueryKey,
  listVersionsApiV1BooksBookIdPagesPageIdVersionsGetQueryKey,
  readJobApiV1BooksBookIdJobsJobIdGetQueryKey,
} from '@/api/@tanstack/react-query.gen';
import type * as sdk from '@/api/sdk.gen';
import { STAGES } from '@/features/stages/stages';

// A stage to build the key of the recipes of a book with, whose identifier and address alone are kept
const ANY_STAGE: Stage = 'import';

/**
 * Which cached queries a change of a book makes stale.
 *
 * The keys come from the generated client, and a key without parameters matches every query of its endpoint, so
 * one call refreshes all pages and filters of a list. The event stream calls these for the parts of the book a change
 * named, and the changes of the pages call them as they end.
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

/** Refresh the list of books, whose counts and order change when a book is created, deleted or imported into. */
export function invalidateBookList(queryClient: QueryClient): Promise<void> {
  return refreshQueries(queryClient, { queryKey: listBooksApiV1BooksGetQueryKey() });
}

/** Refresh the book itself with its counts. */
export function invalidateBook(queryClient: QueryClient, bookId: string): Promise<void> {
  return refreshQueries(queryClient, {
    queryKey: bookApiV1BooksBookIdGetQueryKey({ path: { book_id: bookId } }),
  });
}

/** Refresh the sources of a book. */
export function invalidateSources(queryClient: QueryClient, bookId: string): Promise<void> {
  return refreshQueries(queryClient, {
    queryKey: listSourcesApiV1BooksBookIdSourcesGetQueryKey({
      path: { book_id: bookId },
    }),
  });
}

/**
 * The mutation scope of the changes that rewrite pages that exist, which TanStack Query runs one after the other.
 *
 * The server reads a page, changes it and writes the whole row, so two changes of one page that are in flight together
 * each write back the page as it was before the other, and the first change is lost.
 */
export function pagesScope(bookId: string): { id: string } {
  return { id: `pages-${bookId}` };
}

/**
 * Count the changes that rewrite pages of a book and are queued or in flight.
 *
 * While there are some, the pages read from the server lack a change that the screen already shows, so a read must
 * wait, and the last of the changes reads the pages when it ends.
 */
export function pageChangesInFlight(queryClient: QueryClient, bookId: string): number {
  const { id } = pagesScope(bookId);
  return queryClient.isMutating({ predicate: (mutation) => mutation.options.scope?.id === id });
}

/**
 * Refresh the pages of a book, in every request shape the manifest has been read with, unless a change of the pages is
 * still queued or in flight.
 *
 * A read made while a change is in flight lacks it and writes the pages without it over what the screen shows, so the
 * grid flips a moved page back until the next read. Every read of the pages comes through here, the ones the events of
 * the book ask for included, and the last change to end reads the pages and sees whatever the skipped reads would have.
 *
 * @param queryClient The client that holds the queries.
 * @param bookId The book whose pages to refresh.
 * @param settling How many of the changes in flight are the one that calls this, one for a change of the pages that
 * reads them as it ends and none for anything else.
 */
export async function invalidatePages(
  queryClient: QueryClient,
  bookId: string,
  settling = 0,
): Promise<void> {
  if (pageChangesInFlight(queryClient, bookId) > settling) {
    return;
  }
  await refreshQueries(queryClient, {
    queryKey: listPagesApiV1BooksBookIdPagesGetQueryKey({ path: { book_id: bookId } }),
  });
}

/** Refresh the pagination sections of a book, which a change of its pages can move, hand over or renumber. */
export function invalidateSections(queryClient: QueryClient, bookId: string): Promise<void> {
  return refreshQueries(queryClient, {
    queryKey: listPaginationSectionsApiV1BooksBookIdPaginationSectionsGetQueryKey({
      path: { book_id: bookId },
    }),
  });
}

/** Refresh the summary of the stages of a book, which the stage bar draws. */
export function invalidateStageSummary(queryClient: QueryClient, bookId: string): Promise<void> {
  return refreshQueries(queryClient, {
    queryKey: listStagesApiV1BooksBookIdStagesGetQueryKey({
      path: { book_id: bookId },
    }),
  });
}

/** Refresh the order of the image stages of a book with the steps of its recipes that it puts off their place. */
export function invalidateStageOrder(queryClient: QueryClient, bookId: string): Promise<void> {
  return refreshQueries(queryClient, {
    queryKey: getStageOrderApiV1BooksBookIdStageOrderGetQueryKey({
      path: { book_id: bookId },
    }),
  });
}

/** Refresh the editions of a book, which a binding adds and a page set again or left out puts behind. */
export function invalidateEditions(queryClient: QueryClient, bookId: string): Promise<void> {
  return refreshQueries(queryClient, {
    queryKey: listEditionsApiV1BooksBookIdEditionsGetQueryKey({
      path: { book_id: bookId },
    }),
  });
}

/** Refresh the rows of one stage, where each page of the book stands in it, which the strip draws. */
export function invalidateStageRows(
  queryClient: QueryClient,
  bookId: string,
  stage: Stage,
): Promise<void> {
  return refreshQueries(queryClient, {
    queryKey: listStagePagesApiV1BooksBookIdStagesStagePagesGetQueryKey({
      path: { book_id: bookId, stage },
    }),
  });
}

/** Refresh the rows of every stage; only the stage on screen is read again at once, the others when it is opened. */
export async function invalidateAllStageRows(
  queryClient: QueryClient,
  bookId: string,
): Promise<void> {
  await Promise.all(STAGES.map(({ stage }) => invalidateStageRows(queryClient, bookId, stage)));
}

/** What the event of a ready version leaves in the cache for the page it is about. */
export interface VersionReady {
  versionId: string;
  /** When the event arrived, so a version announced twice is still a change the screen waiting for it sees. */
  at: number;
}

/** The key under which the last version announced ready for a page is kept, which a preview waits on. */
export function versionReadyKey(bookId: string, pageId: string): readonly string[] {
  return ['version-ready', bookId, pageId];
}

/** Refresh the results of a page, which a run adds to when its version is ready. */
export function invalidateVersions(
  queryClient: QueryClient,
  bookId: string,
  pageId: string,
): Promise<void> {
  return refreshQueries(queryClient, {
    queryKey: listVersionsApiV1BooksBookIdPagesPageIdVersionsGetQueryKey({
      path: { book_id: bookId, page_id: pageId },
    }),
  });
}

/**
 * Refresh the results of every page of a book, which a collection of old versions changes by taking the files of some
 * away. The key names the book alone, so it matches the results of each of its pages.
 */
export function invalidateAllVersions(queryClient: QueryClient, bookId: string): Promise<void> {
  const [{ _id, baseUrl }] = listVersionsApiV1BooksBookIdPagesPageIdVersionsGetQueryKey({
    path: { book_id: bookId, page_id: '' },
  });
  return refreshQueries(queryClient, { queryKey: [{ _id, baseUrl, path: { book_id: bookId } }] });
}

/** Refresh the count of what a collection of old versions of a book would delete, which every new or marked result changes. */
export function invalidateCollectable(queryClient: QueryClient, bookId: string): Promise<void> {
  return refreshQueries(queryClient, {
    queryKey: collectableVersionsApiV1BooksBookIdVersionsCollectableGetQueryKey({
      path: { book_id: bookId },
    }),
  });
}

/** Refresh the recipes of every stage of a book. The key names the book alone, so it matches the recipes of each stage. */
export function invalidateAllRecipes(queryClient: QueryClient, bookId: string): Promise<void> {
  const [{ _id, baseUrl }] = listRecipesApiV1BooksBookIdStagesStageRecipesGetQueryKey({
    path: { book_id: bookId, stage: ANY_STAGE },
  });
  return refreshQueries(queryClient, { queryKey: [{ _id, baseUrl, path: { book_id: bookId } }] });
}

/**
 * Read the edits of a page again. The key names the page alone, so it matches its edits in every stage.
 *
 * A save drops its draft once this ends, so it waits for a read made after the save. `refreshQueries` would leave a
 * read in flight to end and return before it, and the screen would show the edit from before the save.
 */
export function invalidatePageEdits(
  queryClient: QueryClient,
  bookId: string,
  pageId: string,
): Promise<void> {
  const [{ _id, baseUrl }] = listEditsApiV1BooksBookIdPagesPageIdStagesStageEditsGetQueryKey({
    path: { book_id: bookId, page_id: pageId, stage: ANY_STAGE },
  });
  return queryClient.invalidateQueries({
    queryKey: [{ _id, baseUrl, path: { book_id: bookId, page_id: pageId } }],
  });
}

/** Refresh the profiles of a book. The key names the book alone, so it matches every list of them, whatever its stage. */
export function invalidateProfiles(queryClient: QueryClient, bookId: string): Promise<void> {
  const [{ _id, baseUrl }] = listProfilesApiV1BooksBookIdRecipeProfilesGetQueryKey({
    path: { book_id: bookId },
  });
  return refreshQueries(queryClient, { queryKey: [{ _id, baseUrl, path: { book_id: bookId } }] });
}

/** Refresh every job read one by one, such as the job a preview waits for, whose events a break of the stream lost. */
export function invalidateJobReads(queryClient: QueryClient): Promise<void> {
  const [{ _id, baseUrl }] = readJobApiV1BooksBookIdJobsJobIdGetQueryKey({
    path: { book_id: '', job_id: '' },
  });
  return refreshQueries(queryClient, { queryKey: [{ _id, baseUrl }] });
}

/** Refresh the jobs of a book, those running and the latest of any state, which the activity shows. */
export function invalidateJobs(queryClient: QueryClient, bookId: string): Promise<void> {
  return refreshQueries(queryClient, {
    queryKey: listBookJobsApiV1BooksBookIdJobsGetQueryKey({
      path: { book_id: bookId },
    }),
  });
}

/** Refresh the scans of a book, in every filter. */
export function invalidateScans(queryClient: QueryClient, bookId: string): Promise<void> {
  return refreshQueries(queryClient, {
    queryKey: listScansApiV1BooksBookIdScansGetQueryKey({ path: { book_id: bookId } }),
  });
}

// The generated client names each query by the function that makes it, so these are checked against the client
const HISTORY_QUERY: keyof typeof sdk =
  'listHistoryApiV1BooksBookIdPagesPageIdStepsStepIdHistoryGet';
const SETTINGS_QUERY: keyof typeof sdk =
  'listSettingsApiV1BooksBookIdPagesPageIdStagesStageSettingsGet';
const EDITS_QUERY: keyof typeof sdk = 'listEditsApiV1BooksBookIdPagesPageIdStagesStageEditsGet';
const MODELS_QUERY: keyof typeof sdk = 'listModelsApiV1ProcessorsKeyModelsGet';

// What an undo and a carry-over change: the histories, the settings and the edits of the pages
const UNDONE_QUERIES: ReadonlySet<unknown> = new Set([HISTORY_QUERY, SETTINGS_QUERY, EDITS_QUERY]);

function queryIdOf(key: readonly unknown[]): unknown {
  const head = key[0];
  return typeof head === 'object' && head !== null && '_id' in head ? head._id : undefined;
}

/**
 * Mark the models the steps can read with out of date, for every processor, so a list on screen shows a model that was
 * just installed as ready. The models belong to the machine, so the key names no book.
 */
export function invalidateModels(queryClient: QueryClient): Promise<void> {
  return refreshQueries(queryClient, {
    predicate: (query) => queryIdOf(query.queryKey) === MODELS_QUERY,
  });
}

/** Mark the histories of the steps out of date, so the ones on screen are read again. */
export function invalidateHistory(queryClient: QueryClient): Promise<void> {
  return refreshQueries(queryClient, {
    predicate: (query) => queryIdOf(query.queryKey) === HISTORY_QUERY,
  });
}

/**
 * Mark the settings, the edits and the histories of the pages out of date, which a change that reaches several pages
 * writes to, so the ones on screen are read again.
 */
export function invalidatePageLayers(queryClient: QueryClient): Promise<void> {
  return refreshQueries(queryClient, {
    predicate: (query) => UNDONE_QUERIES.has(queryIdOf(query.queryKey)),
  });
}

/**
 * The key every preview of a numbering of a book extends, by the body it asks about. A change of the pages of the book
 * makes every such preview stale.
 */
export function numberingPreviewKey(bookId: string): readonly string[] {
  return ['order', 'numbering-preview', bookId];
}
