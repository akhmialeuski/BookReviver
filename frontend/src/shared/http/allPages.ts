/**
 * Reading a whole list that the server answers a page at a time.
 *
 * The lists of the sources, the reported files, the pages and the profiles of a book are each wanted whole, while the
 * server caps the size of one answer. The loop that asks page after page until the count of pages it last named is
 * reached lives here once, so a change to how a list is read whole is made in one place.
 */

/** The part of a page of a list that the loop reads, which every paged answer of the server has. */
interface ServerPage<Item> {
  items: Item[];
  pages: number;
}

/** Read every page of a list the server answers in pages, in the order of the list. */
export async function readAllPages<Item>(
  read: (page: number) => Promise<{ data: ServerPage<Item> }>,
): Promise<Item[]> {
  const items: Item[] = [];
  let page = 1;
  let pages = 1;

  while (page <= pages) {
    const { data } = await read(page);
    items.push(...data.items);
    pages = data.pages;
    page += 1;
  }

  return items;
}
