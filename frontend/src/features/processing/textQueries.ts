import { type UseQueryResult, useQuery } from '@tanstack/react-query';
import type { PageVersionSchema } from '@/api';
import { getVersionApiV1BooksBookIdPagesPageIdVersionsVersionIdGetOptions } from '@/api/@tanstack/react-query.gen';
import { type PageText, parsePageText } from '@/features/processing/text';

/**
 * Read the text a step of a stage of the text keeps on a page from the file its version points at.
 *
 * The file is served by the IIIF route beside the images of the version, by a path the version gives, so it is read the
 * way the browser reads an image of the version. A version never changes its text, so the file is read once.
 *
 * @param path The path of the file of the text, or null for a version without one.
 */
export function usePageText(path: string | null): UseQueryResult<PageText> {
  return useQuery({
    queryKey: ['page-text', path],
    queryFn: async ({ signal }): Promise<PageText> => {
      const response = await fetch(path ?? '', { signal });
      const text = response.ok ? parsePageText(await response.json()) : null;
      if (text === null) {
        throw new Error(path ?? '');
      }
      return text;
    },
    enabled: path !== null,
    staleTime: Number.POSITIVE_INFINITY,
  });
}

/** The version a step read on a page and the text it holds. */
export interface InputText {
  /** The version the step read, or undefined while it is read or when the step read none. */
  version: PageVersionSchema | undefined;
  text: UseQueryResult<PageText>;
  /** Whether the version or its text could not be read. */
  failed: boolean;
  /** Whether there is no text to read: the step has not run on the page, or the version it read holds no text. */
  missing: boolean;
}

/**
 * Read the text of the version a step read on a page, which is what a step that changes the text starts from.
 *
 * @param bookId The book.
 * @param made The version the step made, whose input is read, or null when the step has not run.
 */
export function useInputText(bookId: string, made: PageVersionSchema | null): InputText {
  const inputId = made?.input_id ?? null;
  const input = useQuery({
    ...getVersionApiV1BooksBookIdPagesPageIdVersionsVersionIdGetOptions({
      path: { book_id: bookId, page_id: made?.page_id ?? '', version_id: inputId ?? '' },
    }),
    enabled: inputId !== null,
    staleTime: Number.POSITIVE_INFINITY,
  });
  const text = usePageText(input.data?.text ?? null);

  return {
    version: input.data,
    text,
    failed: input.isError || text.isError,
    missing: inputId === null || input.data?.text === null,
  };
}
