import { queryOptions, type UseQueryResult, useQuery } from '@tanstack/react-query';
import {
  type JobSchema,
  type ListStagesApiV1BooksBookIdStagesGetError,
  listBookJobsApiV1BooksBookIdJobsGet,
  listPageStepsApiV1BooksBookIdStagesStagePagesPageIdStepsGet,
  listStagePagesApiV1BooksBookIdStagesStagePagesGet,
  type Stage,
  type StagePageSchema,
  type StageSummarySchema,
  type StepPageSchema,
} from '@/api';
import {
  listBookJobsApiV1BooksBookIdJobsGetQueryKey,
  listPageStepsApiV1BooksBookIdStagesStagePagesPageIdStepsGetQueryKey,
  listStagePagesApiV1BooksBookIdStagesStagePagesGetQueryKey,
  listStagesApiV1BooksBookIdStagesGetOptions,
} from '@/api/@tanstack/react-query.gen';
import { readAllPages } from '@/shared/http/allPages';

/**
 * The queries behind the workspace: the summary of the stages, the rows of one stage, the steps of the open page, and
 * the jobs of the book.
 *
 * Their keys are the generated ones, so the invalidations that the event stream calls, such as `invalidateStageRows`,
 * reach them. The rows are read like the manifest, whole and as one list, since the strip is virtual and the
 * book of a thousand pages fits in one request.
 */

/** Rows asked for per request; the route accepts at most this many. */
export const ROWS_PAGE_SIZE = 1000;

/** How many jobs the list of the activity shows, the newest first. */
export const JOBS_LISTED = 20;

/**
 * Query options of the whole manifest of rows of one stage.
 *
 * @param bookId The book.
 * @param stage The stage.
 * @param step A step of the recipe to place every page at, or undefined for the rows of the stage alone.
 */
export function stageRowsOptions(bookId: string, stage: Stage, step?: string) {
  const extra = step === undefined ? {} : { step };
  return queryOptions({
    queryKey: listStagePagesApiV1BooksBookIdStagesStagePagesGetQueryKey({
      path: { book_id: bookId, stage },
      query: { size: ROWS_PAGE_SIZE, ...extra },
    }),
    queryFn: ({ signal }): Promise<StagePageSchema[]> =>
      readAllPages((page) =>
        listStagePagesApiV1BooksBookIdStagesStagePagesGet({
          path: { book_id: bookId, stage },
          query: { page, size: ROWS_PAGE_SIZE, ...extra },
          signal,
          throwOnError: true,
        }),
      ),
  });
}

/** Read where every page of the book stands in one stage. */
export function useStageRows(bookId: string, stage: Stage): UseQueryResult<StagePageSchema[]> {
  return useQuery(stageRowsOptions(bookId, stage));
}

/**
 * Read where every page of the book stands at one step of a stage; nothing is read while no step is open.
 *
 * The rows of a step change with every run of a step before it, and the rows of a step nobody looks at are only marked
 * stale by those runs, not read again. Kept in the cache, they would be shown as current when the step opens again, and
 * an editor would start from a step that had not run yet. So they are dropped as soon as their step closes, and a step
 * that opens again has no rows until the server answers.
 */
export function useStepRows(
  bookId: string,
  stage: Stage,
  step: string | undefined,
): UseQueryResult<StagePageSchema[]> {
  return useQuery({
    ...stageRowsOptions(bookId, stage, step),
    enabled: step !== undefined,
    gcTime: 0,
  });
}

/** Read the summary of every stage of the book, in the order of the pipeline. */
export function useStageSummaries(
  bookId: string,
): UseQueryResult<StageSummarySchema[], ListStagesApiV1BooksBookIdStagesGetError> {
  return useQuery({
    ...listStagesApiV1BooksBookIdStagesGetOptions({ path: { book_id: bookId } }),
    select: (page) => page.items,
  });
}

/**
 * Query options of the jobs of the book.
 *
 * @param bookId The book.
 * @param active Whether to list only the jobs that are queued or running, as the chip does, or the latest of any state.
 */
export function jobsOptions(bookId: string, active: boolean) {
  const query = active ? { active: true, size: JOBS_LISTED } : { size: JOBS_LISTED };
  return queryOptions({
    queryKey: listBookJobsApiV1BooksBookIdJobsGetQueryKey({
      path: { book_id: bookId },
      query,
    }),
    queryFn: async ({ signal }): Promise<JobSchema[]> => {
      const { data } = await listBookJobsApiV1BooksBookIdJobsGet({
        path: { book_id: bookId },
        query,
        signal,
        throwOnError: true,
      });
      return data.items;
    },
  });
}

/** Read the jobs of the book that are queued or running. */
export function useActiveJobs(bookId: string): UseQueryResult<JobSchema[]> {
  return useQuery(jobsOptions(bookId, true));
}

/** Read the latest jobs of the book in every state, for the list of the activity when it is open. */
export function useRecentJobs(bookId: string, enabled: boolean): UseQueryResult<JobSchema[]> {
  return useQuery({ ...jobsOptions(bookId, false), enabled });
}

/** Rows of a page at the steps of a stage asked for per request, the most the route gives in one. */
const PAGE_STEPS_PAGE_SIZE = 100;

/**
 * Query options of the rows of one page at some steps of a stage, which the step bar reads in one request to tell the
 * state of every step on the open page.
 *
 * @param bookId The book.
 * @param stage The stage.
 * @param pageId The page.
 * @param steps The steps of the recipe to place the page at, in the order of the rows.
 */
export function pageStepsOptions(
  bookId: string,
  stage: Stage,
  pageId: string,
  steps: readonly string[],
) {
  const query = { step: [...steps], size: PAGE_STEPS_PAGE_SIZE };
  return queryOptions({
    queryKey: listPageStepsApiV1BooksBookIdStagesStagePagesPageIdStepsGetQueryKey({
      path: { book_id: bookId, stage, page_id: pageId },
      query,
    }),
    queryFn: ({ signal }): Promise<StepPageSchema[]> =>
      readAllPages((page) =>
        listPageStepsApiV1BooksBookIdStagesStagePagesPageIdStepsGet({
          path: { book_id: bookId, stage, page_id: pageId },
          query: { ...query, page },
          signal,
          throwOnError: true,
        }),
      ),
  });
}
