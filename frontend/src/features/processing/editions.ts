import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import type { EditionFormat, EditionSchema, JobSchema } from '@/api';
import {
  bindEditionApiV1BooksBookIdEditionsPostMutation,
  listEditionsApiV1BooksBookIdEditionsGetOptions,
} from '@/api/@tanstack/react-query.gen';
import { client } from '@/api/client.gen';
import { invalidateJobs } from '@/features/books/queries';

/**
 * The editions of a book: the pages the Typesetting stage set, bound into a PDF or an EPUB by a job of the book.
 *
 * The list is read again when the record of the book changes, which a binding writes, and when its pages or stages
 * change, which may leave an edition behind. The file is downloaded through a plain link, so the browser saves it under
 * the name the server gives it, the title of the book.
 */

/** The formats a book is bound in, in the order the panel offers them. */
export const EDITION_FORMATS: readonly EditionFormat[] = ['pdf', 'epub', 'djvu'];

/** The kind of the job that binds an edition. */
export const BIND_EDITION = 'bind-edition';

const EDITION_FILE_URL = '/api/v1/books/{book_id}/editions/{format}/file';

/** The address of the file of the last edition of a format. */
export function editionUrl(bookId: string, format: EditionFormat): string {
  return client.buildUrl({ url: EDITION_FILE_URL, path: { book_id: bookId, format } });
}

/** The edition of a format among those the book keeps, or undefined for a format never bound. */
export function editionOf(
  editions: readonly EditionSchema[] | undefined,
  format: EditionFormat,
): EditionSchema | undefined {
  return editions?.find((edition) => edition.format === format);
}

/** Whether a job of the book that binds an edition is queued or running. */
export function isBinding(jobs: readonly JobSchema[] | undefined): boolean {
  return (jobs ?? []).some((job) => job.kind === BIND_EDITION);
}

/** Read the editions the book keeps, the last of each format. */
export function useEditions(bookId: string) {
  return useQuery(listEditionsApiV1BooksBookIdEditionsGetOptions({ path: { book_id: bookId } }));
}

/** Ask for a job that binds an edition, and read the jobs again, which the activity of the book follows. */
export function useBindEdition(bookId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    ...bindEditionApiV1BooksBookIdEditionsPostMutation(),
    onSettled: () => invalidateJobs(queryClient, bookId),
  });
}
