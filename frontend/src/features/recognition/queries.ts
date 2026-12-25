import { type UseQueryResult, useQuery } from '@tanstack/react-query';
import { type PageText, parsePageText } from '@/features/recognition/text';

/**
 * Read the text a step of Recognition read on a page from the file its version points at.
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
