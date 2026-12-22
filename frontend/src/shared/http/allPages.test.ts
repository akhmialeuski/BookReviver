import { describe, expect, it, vi } from 'vitest';
import { readAllPages } from './allPages';

/**
 * Reading a whole paged list: every page the server names is asked for once, in order, and the items keep the order of
 * the list.
 */

describe('readAllPages', () => {
  it('asks for each page up to the count the server names and joins the items in order', async () => {
    const pages = [['a', 'b'], ['c', 'd'], ['e']];
    const read = vi.fn(async (page: number) => ({
      data: { items: pages[page - 1] ?? [], pages: pages.length },
    }));

    const items = await readAllPages(read);

    expect(read.mock.calls.map(([page]) => page)).toEqual([1, 2, 3]);
    expect(items).toEqual(['a', 'b', 'c', 'd', 'e']);
  });

  it('asks once for a list that fits one page, or that is empty', async () => {
    const read = vi.fn(async () => ({ data: { items: [] as string[], pages: 0 } }));

    expect(await readAllPages(read)).toEqual([]);
    expect(read).toHaveBeenCalledTimes(1);
  });

  it('stops at the count of pages the last answer names when the list shrinks while it is read', async () => {
    const read = vi.fn(async (page: number) => ({
      data: { items: [`item ${page}`], pages: page === 1 ? 3 : 2 },
    }));

    expect(await readAllPages(read)).toEqual(['item 1', 'item 2']);
    expect(read).toHaveBeenCalledTimes(2);
  });

  it('passes on the error of a page and reads no further', async () => {
    const read = vi.fn(async (page: number) => {
      if (page === 2) {
        throw new Error('gone');
      }

      return { data: { items: ['first'], pages: 3 } };
    });

    await expect(readAllPages(read)).rejects.toThrow('gone');
    expect(read).toHaveBeenCalledTimes(2);
  });
});
