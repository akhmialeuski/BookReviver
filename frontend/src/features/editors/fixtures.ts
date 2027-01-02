import type { PageContext } from '@/features/editors/types';
import { page, row } from '@/features/pages/fixtures';

/**
 * The open page as the tests of the editors hand it to an editor: a page of a book with its row, and no scan, result or
 * picture, any of them changed.
 */

/** The open page of the book `b`, the one page of the strip. */
export function pageContext(overrides: Partial<PageContext> = {}): PageContext {
  const current = { page: page('p'), row: row('p') };
  return {
    bookId: 'b',
    current,
    items: [current],
    scan: null,
    result: null,
    made: null,
    processorKey: 'test.step',
    readingOrder: false,
    pictureSize: null,
    ...overrides,
  };
}
