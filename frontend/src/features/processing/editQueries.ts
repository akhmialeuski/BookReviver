import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import type { Stage } from '@/api';
import {
  deleteEditApiV1BooksBookIdPagesPageIdStepsStepIdEditDeleteMutation,
  listEditsApiV1BooksBookIdPagesPageIdStagesStageEditsGetOptions,
  listEditsApiV1BooksBookIdPagesPageIdStagesStageEditsGetQueryKey,
  putEditApiV1BooksBookIdPagesPageIdStepsStepIdEditPutMutation,
} from '@/api/@tanstack/react-query.gen';

/**
 * The manual edits of a page in one stage, and the changes that save or delete one.
 *
 * Saving an edit marks the stage of the page out of date on the server and processes nothing, so the callers run the
 * stage themselves. The changes of edits share one mutation scope per book, so they reach the server in the order they
 * were made and an older save never lands over a newer one. A change reads the edits of its page again before it ends,
 * so a caller that awaits it sees the edit the server holds.
 */

/** Edits asked for per request; a page has one per step at most, and the route accepts at most this many. */
const EDITS_PAGE_SIZE = 100;

/** Read the manual edits a stage has on a page, one per step. */
export function useEdits(bookId: string, pageId: string | undefined, stage: Stage, enabled = true) {
  return useQuery({
    ...listEditsApiV1BooksBookIdPagesPageIdStagesStageEditsGetOptions({
      path: { book_id: bookId, page_id: pageId ?? '', stage },
      query: { size: EDITS_PAGE_SIZE },
    }),
    select: (page) => page.items,
    enabled: enabled && pageId !== undefined,
  });
}

/** The changes that save and delete an edit of a step of the stage, which read the edits of its page again. */
export function useEditChanges(bookId: string, stage: Stage) {
  const queryClient = useQueryClient();
  const scope = { id: `page-edits:${bookId}` };
  const onSettled = (
    _data: unknown,
    _error: unknown,
    { path }: { path: { book_id: string; page_id: string } },
  ) =>
    queryClient.invalidateQueries({
      queryKey: listEditsApiV1BooksBookIdPagesPageIdStagesStageEditsGetQueryKey({
        path: { book_id: path.book_id, page_id: path.page_id, stage },
      }),
    });
  return {
    save: useMutation({
      ...putEditApiV1BooksBookIdPagesPageIdStepsStepIdEditPutMutation(),
      scope,
      onSettled,
    }),
    remove: useMutation({
      ...deleteEditApiV1BooksBookIdPagesPageIdStepsStepIdEditDeleteMutation(),
      scope,
      onSettled,
    }),
  };
}
