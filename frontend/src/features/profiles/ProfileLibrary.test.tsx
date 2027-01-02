import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { BOOKS_PAGE_SIZE } from '@/features/books/paging';
import { deskew, processing, processor, recipe, step } from '@/features/processing/fixtures';
import { profile, profilePage } from '@/features/profiles/fixtures';
import { ProfileLibrary } from '@/features/profiles/ProfileLibrary';
import { ProfileLibraryPanel } from '@/features/profiles/ProfileLibraryPanel';
import { parseProblem } from '@/shared/http/problem';

/**
 * The library of profiles of a book: a tab for each stage with profiles, a card for each profile with its steps, the
 * application of a profile to the recipe of a kind of page, the copy, the file that is saved and the file that is
 * read.
 *
 * The generated client is replaced by functions the test reads, so each request is seen as the server gets it.
 */

const sdk = vi.hoisted(() => ({
  books: vi.fn(),
  list: vi.fn(),
  processors: vi.fn(),
  apply: vi.fn(),
  duplicate: vi.fn(),
  exporter: vi.fn(),
  importer: vi.fn(),
  jobs: vi.fn(),
  recipes: vi.fn(),
}));

const files = vi.hoisted(() => ({ save: vi.fn() }));

vi.mock('@/api/sdk.gen', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/sdk.gen')>()),
  listBooksApiV1BooksGet: sdk.books,
  listProfilesApiV1BooksBookIdRecipeProfilesGet: sdk.list,
  listProcessorsApiV1ProcessorsGet: sdk.processors,
  applyProfileApiV1BooksBookIdRecipeProfilesProfileIdApplyPost: sdk.apply,
  duplicateProfileApiV1BooksBookIdRecipeProfilesProfileIdDuplicatePost: sdk.duplicate,
  exportProfileApiV1BooksBookIdRecipeProfilesProfileIdExportGet: sdk.exporter,
  importProfileApiV1BooksBookIdRecipeProfilesImportPost: sdk.importer,
  listBookJobsApiV1BooksBookIdJobsGet: sdk.jobs,
  listRecipesApiV1BooksBookIdStagesStageRecipesGet: sdk.recipes,
}));

// The browser is asked to save the file, which a test only needs to see being asked
vi.mock('@/features/profiles/profileFile', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/profiles/profileFile')>()),
  saveTextFile: files.save,
}));

// In the order the server lists them: by stage of the pipeline, then oldest first
const PROFILES = [
  profile('p3', { name: 'Plain split', stage: 'page-split', steps: [step('split.none')] }),
  profile('p1', {
    name: 'Clean flatbed scan',
    steps: [step('geometry.deskew'), step('geometry.crop')],
  }),
  profile('p2', {
    name: 'Old book with plates',
    steps: [step('geometry.deskew', {}), step('geometry.deskew', { enabled: false })],
  }),
];

const EMPTY_PAGE = { data: { items: [], total: 0, page: 1, size: 100, pages: 1 } };

function applied(missing: string[] = []): { data: unknown } {
  return {
    data: {
      recipe: recipe('made'),
      missing_processors: missing,
      job: null,
    },
  };
}

describe('ProfileLibrary', () => {
  let container: HTMLDivElement;
  let root: Root;
  let client: QueryClient;
  const chooseRecipe = vi.fn();

  const all = (id: string): HTMLElement[] => [
    ...document.body.querySelectorAll<HTMLElement>(`[data-testid="${id}"]`),
  ];
  const byId = (id: string): HTMLElement | null => all(id)[0] ?? null;

  async function flush(): Promise<void> {
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
  }

  async function render(options: { dirty?: boolean; savable?: boolean } = {}): Promise<void> {
    const book = {
      processing: processing({
        chooseRecipe,
        dirty: options.dirty ?? false,
        savable: options.savable ?? true,
      }),
    };

    await act(async () => {
      root.render(
        <QueryClientProvider client={client}>
          <ProfileLibrary book={book} />
        </QueryClientProvider>,
      );
    });

    await flush();
  }

  async function click(element: HTMLElement | null): Promise<void> {
    await act(async () => {
      element?.click();
    });
    await flush();
  }

  const cardOf = (name: string): HTMLElement | undefined =>
    all('profile-row').find((card) => card.dataset.name === name);
  const inCard = (name: string, id: string): HTMLElement | null =>
    cardOf(name)?.querySelector<HTMLElement>(`[data-testid="${id}"]`) ?? null;

  async function choose(file: File): Promise<void> {
    const input = byId('profile-import-file') as HTMLInputElement;
    Object.defineProperty(input, 'files', { configurable: true, value: [file] });
    await act(async () => {
      input.dispatchEvent(new Event('change', { bubbles: true }));
    });
    // The file is read before it is sent, which takes a turn of its own
    await flush();
    await flush();
  }

  beforeEach(() => {
    vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
    for (const fake of [...Object.values(sdk), files.save, chooseRecipe]) {
      fake.mockReset();
    }

    sdk.list.mockResolvedValue(profilePage(PROFILES));
    sdk.processors.mockResolvedValue({
      data: {
        items: [
          deskew(),
          processor('geometry.crop', { title: 'Crop' }),
          processor('split.none', { title: 'Whole scan', stage: 'page-split' }),
        ],
        total: 3,
        page: 1,
        size: 100,
        pages: 1,
      },
    });

    sdk.jobs.mockResolvedValue(EMPTY_PAGE);
    sdk.recipes.mockResolvedValue(EMPTY_PAGE);
    sdk.apply.mockResolvedValue(applied());

    sdk.duplicate.mockResolvedValue({ data: profile('p4', { name: 'Clean flatbed scan (copy)' }) });
    sdk.exporter.mockResolvedValue({
      data: {
        version: 3,
        stage: 'geometry',
        name: 'Clean flatbed scan',
        order: 'usual',
        steps: [],
      },
    });
    sdk.importer.mockResolvedValue({ data: profile('p5', { name: 'From a file' }) });

    container = document.createElement('div');
    document.body.append(container);
    root = createRoot(container);
    client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  });

  afterEach(() => {
    act(() => root.unmount());
    container.remove();
    client.clear();
    vi.unstubAllGlobals();
  });

  describe('tabs and cards', () => {
    it('opens on the stage of the book, with a tab for each stage that has profiles and one for all', async () => {
      await render();

      expect(all('profile-tab').map((tab) => tab.dataset.tab)).toEqual([
        'page-split',
        'geometry',
        'all',
      ]);
      expect(
        all('profile-tab').find((tab) => tab.getAttribute('aria-selected') === 'true')?.dataset.tab,
      ).toBe('geometry');
      expect(all('profile-row').map((card) => card.dataset.name)).toEqual([
        'Clean flatbed scan',
        'Old book with plates',
      ]);
    });

    it('names the steps by their titles, with the ones that are off', async () => {
      await render();

      expect(inCard('Clean flatbed scan', 'profile-steps')?.textContent).toBe('Deskew · Crop');
      expect(inCard('Old book with plates', 'profile-steps')?.textContent).toBe(
        'Deskew · Deskew (off)',
      );
    });

    it('shows every stage under its own heading on the tab for all of them', async () => {
      await render();
      await click(all('profile-tab').find((tab) => tab.dataset.tab === 'all') ?? null);

      expect(all('profile-stage').map((section) => section.dataset.stage)).toEqual([
        'page-split',
        'geometry',
      ]);
      expect(all('profile-row')).toHaveLength(3);
    });

    it('says so when the stage of the book has no profile yet', async () => {
      sdk.list.mockResolvedValue(profilePage(PROFILES.slice(0, 1)));

      await render();

      expect(byId('profiles-empty')?.textContent).toContain('no Geometry profile');
      expect(byId('profiles-empty')?.textContent).toContain('“From another book”');
      expect(all('profile-row')).toHaveLength(0);
    });
  });

  describe('copying from another book', () => {
    const source = { id: 'source', details: { title: 'First volume' }, page_count: 42 };
    const current = { ...source, id: 'book', details: { title: 'Second volume' } };

    async function chooseSource(): Promise<void> {
      await click(byId('profile-other-book'));
      const select = document.querySelector<HTMLSelectElement>('select');
      if (!select) throw new Error('No source selector');
      expect([...select.options].map((option) => option.value)).toEqual(['', source.id]);
      await act(async () => {
        select.value = source.id;
        select.dispatchEvent(new Event('change', { bubbles: true }));
      });
      await flush();
    }

    beforeEach(() => {
      sdk.books.mockResolvedValue({ data: { items: [current, source], pages: 1 } });
    });

    it('reads just the chosen book, then imports the snapshot into the open book without applying it', async () => {
      const snapshot = {
        version: 3,
        name: source.details.title,
        stage: 'geometry',
        order: 'free',
        steps: [],
      };
      sdk.exporter.mockResolvedValue({ data: snapshot });
      sdk.importer.mockResolvedValue({ data: profile('copy', { name: snapshot.name }) });

      await render();
      expect(sdk.books).not.toHaveBeenCalled();

      await chooseSource();
      expect(sdk.books).toHaveBeenCalledWith(
        expect.objectContaining({ query: { page: 1, size: BOOKS_PAGE_SIZE } }),
      );
      expect(sdk.list).toHaveBeenLastCalledWith(
        expect.objectContaining({ path: { book_id: source.id } }),
      );
      expect(all('source-profile')).toHaveLength(PROFILES.length);
      expect(byId('profile-rename')).toBeNull();

      await click(byId('copy-profile'));
      await flush();

      expect(sdk.exporter).toHaveBeenCalledWith(
        expect.objectContaining({
          path: { book_id: source.id, profile_id: PROFILES[0]?.id },
        }),
      );
      expect(sdk.importer).toHaveBeenCalledWith(
        expect.objectContaining({
          path: { book_id: current.id },
          body: snapshot,
        }),
      );

      expect(files.save).not.toHaveBeenCalled();
      expect(sdk.apply).not.toHaveBeenCalled();
      expect(byId('profile-copy-notice')?.textContent).toContain(snapshot.name);
    });

    it('does not write a copy if access to the source is lost', async () => {
      sdk.exporter.mockRejectedValue(new Error('Source removed'));
      await render();
      await chooseSource();

      await click(byId('copy-profile'));
      await flush();

      expect(sdk.importer).not.toHaveBeenCalled();
      expect(byId('copy-profile')).not.toBeNull();
      expect(byId('profile-copy-notice')).toBeNull();
    });

    it('shows why the open book refused the copy, and keeps the picker open', async () => {
      sdk.importer.mockRejectedValue(
        parseProblem({ detail: 'The profile names a stage this book does not know' }, 422),
      );
      await render();
      await chooseSource();

      await click(byId('copy-profile'));

      expect(sdk.exporter).toHaveBeenCalledTimes(1);
      expect(sdk.importer).toHaveBeenCalledTimes(1);
      expect(container.textContent).toContain('The profile names a stage this book does not know');
      expect(byId('copy-profile')).not.toBeNull();
      expect(byId('profile-copy-notice')).toBeNull();
    });

    it('still saves the copy when the panel is closed while the profile is read', async () => {
      let answer: (value: unknown) => void = () => undefined;
      sdk.exporter.mockReturnValue(
        new Promise((resolve) => {
          answer = resolve;
        }),
      );
      await render();
      await chooseSource();
      await click(byId('copy-profile'));

      await act(async () => {
        root.render(<QueryClientProvider client={client}>{null}</QueryClientProvider>);
      });
      await act(async () => {
        answer({
          data: { version: 3, name: 'Snapshot', stage: 'geometry', order: 'free', steps: [] },
        });
      });
      await flush();

      expect(sdk.importer).toHaveBeenCalledWith(
        expect.objectContaining({ path: { book_id: current.id } }),
      );
    });

    describe('when the reader leaves the source while the copy is saved', () => {
      let settle: { answer: (value: unknown) => void; refuse: (reason: unknown) => void };

      beforeEach(() => {
        sdk.importer.mockReturnValue(
          new Promise((answer, refuse) => {
            settle = { answer, refuse };
          }),
        );
      });

      async function leaveDuringCopy(): Promise<void> {
        await render();
        await chooseSource();
        await click(byId('copy-profile'));

        await click(
          [...container.querySelectorAll('button')].find(
            (button) => button.textContent === 'Back to profiles',
          ) ?? null,
        );
      }

      it('shows the copy once it is saved and opens the tab of its stage', async () => {
        await leaveDuringCopy();
        expect((byId('profile-other-book') as HTMLButtonElement | null)?.disabled).toBe(true);

        await act(async () => {
          settle.answer({ data: profile('copy', { name: 'Copied scan' }) });
        });
        await flush();

        expect(byId('profile-copy-notice')?.textContent).toContain('Copied scan');
        expect(
          all('profile-tab').find((tab) => tab.getAttribute('aria-selected') === 'true')?.dataset
            .tab,
        ).toBe('geometry');
      });

      it('shows why the open book refused the copy in the library', async () => {
        await leaveDuringCopy();

        await act(async () => {
          settle.refuse(parseProblem({ detail: 'The profile names an unknown stage' }, 422));
        });
        await flush();

        expect(byId('profile-copy-error')?.textContent).toContain(
          'The profile names an unknown stage',
        );
        expect(byId('profile-copy-notice')).toBeNull();
      });
    });

    it('keeps the list of books on the screen with the chosen book, so the next one is a change of it away', async () => {
      const other = { ...source, id: 'other', details: { title: 'Third volume' } };
      sdk.books.mockResolvedValue({ data: { items: [current, source, other], pages: 1 } });
      await render();
      await click(byId('profile-other-book'));
      const select = document.querySelector<HTMLSelectElement>('select');

      for (const book of [source, other]) {
        await act(async () => {
          if (select) {
            select.value = book.id;
            select.dispatchEvent(new Event('change', { bubbles: true }));
          }
        });
        await flush();

        expect(document.querySelector('select')).toBe(select);
        expect(select?.value).toBe(book.id);
        expect(sdk.list).toHaveBeenLastCalledWith(
          expect.objectContaining({ path: { book_id: book.id } }),
        );
        expect(container.textContent).toContain(book.details.title);
      }
    });

    it('clears the choice and its profiles when the chosen book leaves the list', async () => {
      await render();
      await chooseSource();
      expect(all('source-profile')).toHaveLength(PROFILES.length);

      sdk.books.mockResolvedValue({ data: { items: [current], pages: 1 } });
      await act(async () => {
        await client.invalidateQueries({ queryKey: [{ _id: 'listBooksApiV1BooksGet' }] });
      });
      await flush();

      expect(all('source-profile')).toHaveLength(0);
      expect(container.textContent).not.toContain('Profiles from');
      expect(byId('copy-profile')).toBeNull();
    });

    it('moves to the last page of books that exists when the one asked for is gone', async () => {
      sdk.books.mockImplementation(({ query }) => ({
        data:
          query.page === 2
            ? { items: [], pages: 1 }
            : { items: [current, source], pages: sdk.books.mock.calls.length === 1 ? 2 : 1 },
      }));
      await render();
      await click(byId('profile-other-book'));

      await click(
        [...container.querySelectorAll('button')].find((button) => button.textContent === 'Next') ??
          null,
      );
      await flush();

      expect(sdk.books.mock.calls.map(([options]) => options.query.page)).toEqual([1, 2, 1]);
      expect(container.textContent).not.toContain('There are no other books');
      expect(document.querySelector('select')?.options).toHaveLength(2);
    });

    it('keeps the list and the pager of the page being left until the next page has come', async () => {
      const other = { ...source, id: 'other', details: { title: 'Third volume' } };
      let answer: (value: unknown) => void = () => undefined;
      sdk.books.mockImplementation(({ query }) =>
        query.page === 1
          ? { data: { items: [current, source], pages: 2 } }
          : new Promise((resolve) => {
              answer = resolve;
            }),
      );

      const next = (): HTMLButtonElement | undefined =>
        [...container.querySelectorAll('button')].find((button) => button.textContent === 'Next');

      await render();
      await click(byId('profile-other-book'));

      await click(next() ?? null);

      expect(document.querySelector('select')?.disabled).toBe(true);
      expect(next()).toBeDefined();
      expect(container.textContent).not.toContain('Loading your books');

      await act(async () => {
        answer({ data: { items: [other], pages: 2 } });
      });
      await flush();

      expect(document.querySelector('select')?.disabled).toBe(false);
      expect(
        [...(document.querySelector('select')?.options ?? [])].map((option) => option.value),
      ).toEqual(['', other.id]);
    });

    it('says that the chosen book has no profiles, without the actions of the open book', async () => {
      sdk.list.mockImplementation(({ path }) =>
        path.book_id === source.id ? EMPTY_PAGE : profilePage(PROFILES),
      );
      await render();

      await chooseSource();

      expect(all('source-profile')).toHaveLength(0);
      expect(container.textContent).toContain('The chosen book has no saved profiles');
      expect(container.textContent).not.toContain('Import a profile file');
    });

    it('explains when the account has no other books', async () => {
      sdk.books.mockResolvedValue({ data: { items: [current], pages: 1 } });
      await render();
      await click(byId('profile-other-book'));

      expect(container.textContent).toContain('There are no other books');
      expect(sdk.list).toHaveBeenCalledTimes(1);
    });

    it('includes profiles beyond the first response in source and destination', async () => {
      const last = profile('last', { name: 'Last profile' });
      sdk.list.mockImplementation(({ query }) => ({
        data: {
          ...profilePage(query.page === 1 ? PROFILES : [last]).data,
          page: query.page,
          pages: 2,
        },
      }));

      await render();
      expect(cardOf(last.name)).toBeDefined();

      await chooseSource();
      expect(all('source-profile').at(-1)?.textContent).toContain(last.name);
    });
  });

  describe('applying to the book', () => {
    it('puts the profile into the recipe of the kind chosen and opens it in the panel', async () => {
      await render();
      await click(inCard('Clean flatbed scan', 'profile-apply-book'));

      expect(sdk.apply).toHaveBeenCalledWith(
        expect.objectContaining({
          path: { book_id: 'book', profile_id: 'p1' },
          body: { kind: 'text' },
        }),
      );
      expect(chooseRecipe).toHaveBeenCalledWith('made');
      expect(inCard('Clean flatbed scan', 'profile-notice')?.textContent).toContain(
        'Applied the profile “Clean flatbed scan” to the recipe for text of this book.',
      );
    });

    it('applies the profile to the kind of page chosen above the list', async () => {
      sdk.apply.mockResolvedValue({
        data: {
          recipe: recipe('made', { kind: 'blank' }),
          missing_processors: [],
          job: null,
        },
      });

      await render();
      await act(async () => {
        const select = byId('profile-kind') as HTMLSelectElement;
        select.value = 'blank';
        select.dispatchEvent(new Event('change', { bubbles: true }));
      });
      await click(inCard('Clean flatbed scan', 'profile-apply-book'));

      expect(sdk.apply).toHaveBeenCalledWith(
        expect.objectContaining({
          path: { book_id: 'book', profile_id: 'p1' },
          body: { kind: 'blank' },
        }),
      );
      expect(inCard('Clean flatbed scan', 'profile-notice')?.textContent).toContain(
        'to the recipe for blank page of this book',
      );
    });

    it('names the steps that were left out because their processor is not installed', async () => {
      sdk.apply.mockResolvedValue(applied(['geometry.gone']));

      await render();
      await click(inCard('Clean flatbed scan', 'profile-apply-book'));

      expect(inCard('Clean flatbed scan', 'profile-left-out')?.textContent).toContain(
        'geometry.gone',
      );
    });

    it('does not open the recipe of another stage in the panel', async () => {
      await render();
      await click(all('profile-tab').find((tab) => tab.dataset.tab === 'page-split') ?? null);
      await click(inCard('Plain split', 'profile-apply-book'));

      expect(sdk.apply).toHaveBeenCalledOnce();
      expect(chooseRecipe).not.toHaveBeenCalled();
    });

    it('waits for the unsaved changes of the recipe to be saved or reverted', async () => {
      await render({ dirty: true });

      expect(inCard('Clean flatbed scan', 'profile-apply-book')).toHaveProperty('disabled', true);
    });

    it('shows the answer of the server when the profile cannot be applied', async () => {
      sdk.apply.mockRejectedValue(parseProblem({ detail: 'No step can run' }, 422));

      await render();
      await click(inCard('Clean flatbed scan', 'profile-apply-book'));

      expect(cardOf('Clean flatbed scan')?.textContent).toContain('No step can run');
      expect(chooseRecipe).not.toHaveBeenCalled();
    });
  });

  describe('copying and exchanging', () => {
    it('duplicates a profile through the server and reads the list again', async () => {
      await render();
      await click(inCard('Clean flatbed scan', 'profile-duplicate'));

      expect(sdk.duplicate).toHaveBeenCalledWith(
        expect.objectContaining({ path: { book_id: 'book', profile_id: 'p1' } }),
      );
      expect(sdk.list).toHaveBeenCalledTimes(2);
      expect(inCard('Clean flatbed scan', 'profile-notice')?.textContent).toBe(
        'Saved the copy “Clean flatbed scan (copy)”.',
      );
    });

    it('saves a profile to a file named after it, with the file the server wrote', async () => {
      await render();
      await click(inCard('Clean flatbed scan', 'profile-export'));

      expect(sdk.exporter).toHaveBeenCalledWith(
        expect.objectContaining({ path: { book_id: 'book', profile_id: 'p1' } }),
      );
      expect(files.save).toHaveBeenCalledWith(
        'clean-flatbed-scan.bookreviver-profile.json',
        expect.stringContaining('"version": 3'),
      );
    });

    it('reads a chosen file, sends it as it is, and reads the list again', async () => {
      const file = { version: 1, stage: 'geometry', name: 'From a file', steps: [] };

      await render();
      await choose(new File([JSON.stringify(file)], 'profile.json'));

      expect(sdk.importer).toHaveBeenCalledWith(expect.objectContaining({ body: file }));
      expect(sdk.list).toHaveBeenCalledTimes(2);
      expect(byId('profile-library-notice')?.textContent).toBe(
        'Imported the profile “From a file”.',
      );
      // The notice stands under the button that was pressed, at the bottom of a panel that scrolls
      expect(
        byId('profile-import')?.compareDocumentPosition(byId('profile-library-notice') as Node),
      ).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    });

    it('turns away a file that is not a profile without a request', async () => {
      await render();
      await choose(new File(['not json'], 'profile.json'));

      expect(sdk.importer).not.toHaveBeenCalled();
      expect(byId('profile-import-problem')?.textContent).toContain('does not hold JSON');
    });

    it('turns away a file of a version it does not know without a request', async () => {
      await render();
      await choose(
        new File(
          [JSON.stringify({ version: 9, stage: 'geometry', name: 'N', steps: [] })],
          'p.json',
        ),
      );

      expect(sdk.importer).not.toHaveBeenCalled();
      expect(byId('profile-import-problem')?.textContent).toContain('version');
    });

    it('shows what the server found wrong with a file, such as a processor that is not installed', async () => {
      sdk.importer.mockRejectedValue(
        parseProblem(
          {
            detail: 'The profile file needs processors that are not installed here: geometry.gone.',
          },
          422,
        ),
      );

      await render();
      await choose(
        new File(
          [
            JSON.stringify({
              version: 1,
              stage: 'geometry',
              name: 'N',
              steps: [{ processor_key: 'geometry.gone' }],
            }),
          ],
          'p.json',
        ),
      );

      expect(byId('profile-import-error')?.textContent).toContain('geometry.gone');
      expect(byId('profile-library-notice')).toBeNull();
    });

    it('opens the dialog that keeps the steps of the book as a new profile', async () => {
      await render();
      await click(byId('profile-from-book'));

      expect(document.body.querySelector('[role="dialog"]')).not.toBeNull();
      expect(byId('profile-save-submit')).not.toBeNull();
    });

    it('offers no dialog for a draft of the book that cannot be saved', async () => {
      await render({ dirty: true, savable: false });

      expect((byId('profile-from-book') as HTMLButtonElement | null)?.disabled).toBe(true);
    });
  });

  describe('the side panel', () => {
    it('holds the library of the book while it is open, and nothing while it is shut', async () => {
      const book = { processing: processing() };
      const draw = async (open: boolean): Promise<void> => {
        await act(async () => {
          root.render(
            <QueryClientProvider client={client}>
              <ProfileLibraryPanel open={open} onOpenChange={() => undefined} book={book} />
            </QueryClientProvider>,
          );
        });
        await flush();
      };

      await draw(false);
      expect(byId('profile-library-panel')).toBeNull();
      await draw(true);

      expect(byId('profile-library-panel')?.textContent).toContain('Profiles');
      expect(all('profile-row')).toHaveLength(2);
    });
  });
});
