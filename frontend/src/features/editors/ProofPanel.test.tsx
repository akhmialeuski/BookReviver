import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { PageVersionSchema } from '@/api';
import { pageContext } from '@/features/editors/fixtures';
import { ProofPanel } from '@/features/editors/ProofPanel';
import { version } from '@/features/processing/fixtures';
import type { TextCorrectionsShape } from '@/features/processing/shapes';
import { MESSAGES } from '@/shared/messages';

/**
 * The panel of the editor of Proofreading: it reads the text of the version the step read, shows the first line that
 * waits with what a model suggests, and saves the text a person accepts, keeps or types as a correction of the line.
 */

const TEXT_PATH = '/api/v1/iiif/book/read/text.json';
const BOX = { left: 0, top: 0, width: 100, height: 20 };
const FILE = {
  lines: [
    { block: 0, box: BOX, words: [{ text: 'Въ', confidence: 1, doubt: 'sure' }] },
    {
      block: 0,
      box: { ...BOX, top: 30 },
      words: [{ text: 'городе', confidence: 0.4, doubt: 'doubtful' }],
      suggestion: 'городѣ',
    },
    {
      block: 0,
      box: { ...BOX, top: 60 },
      words: [{ text: 'жилъ', confidence: 0.2, doubt: 'likely-wrong' }],
    },
  ],
};

// Three lines wait, so going up from the first of them comes round to the last and going down reaches the second
const MOVING = {
  lines: [
    ...FILE.lines,
    {
      block: 0,
      box: { ...BOX, top: 90 },
      words: [{ text: 'былъ', confidence: 0.2, doubt: 'likely-wrong' }],
    },
  ],
};

const answering = (file: unknown, init?: ResponseInit) =>
  vi.fn(async () => new Response(JSON.stringify(file), init));

const READ = version('read', { stage: 'recognition', text: TEXT_PATH });
const MADE = version('made', { stage: 'proofreading', input_id: READ.id });

const sdk = vi.hoisted(() => ({ version: vi.fn() }));

vi.mock('@/api/sdk.gen', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/sdk.gen')>()),
  getVersionApiV1BooksBookIdPagesPageIdVersionsVersionIdGet: sdk.version,
}));

describe('ProofPanel', () => {
  let container: HTMLDivElement;
  let root: Root;
  let client: QueryClient;
  const onCommit = vi.fn();

  function render(shape: TextCorrectionsShape, made: PageVersionSchema | null = MADE): void {
    act(() =>
      root.render(
        <QueryClientProvider client={client}>
          <ProofPanel
            shape={shape}
            context={pageContext({ made, processorKey: 'proofreading.lines' })}
            processorKey="proofreading.lines"
            params={{}}
            size={null}
            onChange={vi.fn()}
            onCommit={onCommit}
          />
        </QueryClientProvider>,
      ),
    );
  }

  const find = (testId: string): HTMLElement | null =>
    container.querySelector(`[data-testid="${testId}"]`);
  const click = (testId: string): void => act(() => find(testId)?.click());

  beforeEach(() => {
    vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
    sdk.version.mockResolvedValue({ data: READ });
    vi.stubGlobal('fetch', answering(FILE));
    onCommit.mockReset();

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

  it('shows the first line that waits, with the word the suggestion changes marked', async () => {
    render({ corrections: [] });

    await vi.waitFor(() => expect(sdk.version).toHaveBeenCalled());
    expect(sdk.version.mock.calls[0]?.[0]).toMatchObject({
      path: { book_id: 'b', page_id: MADE.page_id, version_id: READ.id },
    });

    await vi.waitFor(() => expect(find('proof-line')?.dataset.index).toBe('1'));
    expect(find('proof-counts')?.textContent).toBe('2 to check · 0 checked · 3 lines');
    expect(find('proof-read')?.textContent).toBe('городе');
    expect(find('proof-changed')?.textContent).toBe('городѣ');
    expect((find('proof-text') as HTMLInputElement | null)?.value).toBe('городѣ');
  });

  it('saves the suggestion a person accepts as the text of the line, and moves to the next line that waits', async () => {
    render({ corrections: [] });
    await vi.waitFor(() => expect(find('proof-accept')).not.toBeNull());

    click('proof-accept');

    expect(onCommit).toHaveBeenCalledWith({
      corrections: [{ line: 1, read: 'городе', text: 'городѣ' }],
    });
    expect(find('proof-line')?.dataset.index).toBe('2');
  });

  it('saves a line kept as read, which has no suggestion to accept', async () => {
    render({ corrections: [] });
    await vi.waitFor(() => expect(find('proof-line')).not.toBeNull());
    act(() =>
      (container.querySelectorAll('[data-testid="proof-entry"]')[2] as HTMLElement).click(),
    );

    expect(find('proof-accept')).toBeNull();
    click('proof-keep');

    expect(onCommit).toHaveBeenCalledWith({
      corrections: [{ line: 2, read: 'жилъ', text: 'жилъ' }],
    });
  });

  it('shows a corrected line as checked with the text the person gave it, which they can take back and retype', async () => {
    const correction = { line: 1, read: 'городе', text: 'градѣ' };
    render({ corrections: [correction] });
    await vi.waitFor(() => expect(find('proof-line')).not.toBeNull());
    act(() =>
      (container.querySelectorAll('[data-testid="proof-entry"]')[1] as HTMLElement).click(),
    );

    expect(find('proof-line')?.dataset.state).toBe('checked');
    expect(find('proof-given')?.textContent).toBe('градѣ');
    click('proof-take-back');

    expect(onCommit).toHaveBeenCalledWith({ corrections: [] });
    // The line stays selected, so the person can give it another text
    expect(find('proof-line')?.dataset.index).toBe('1');
    expect(document.activeElement).toBe(find('proof-text'));
  });

  it('lists each correction whose line was read otherwise and offers to drop them', async () => {
    const corrected = { line: 0, read: 'Во', text: 'Во!' };
    const removed = { line: 1, read: 'шумъ', text: '' };
    render({ corrections: [corrected, removed] });

    await vi.waitFor(() => expect(find('proof-stale')).not.toBeNull());
    const listed = [...(find('proof-lost')?.querySelectorAll('li') ?? [])].map(
      (item) => item.textContent,
    );
    act(() => find('proof-stale')?.querySelector('button')?.click());

    expect(listed).toEqual([
      MESSAGES.editors.proof.lost(1, 'Во', 'Во!'),
      MESSAGES.editors.proof.lost(2, 'шумъ', ''),
    ]);
    expect(onCommit).toHaveBeenCalledWith({ corrections: [] });
  });

  it.each([
    { name: 'the button down', move: 'proof-next', key: null, index: '2' },
    { name: 'the button up', move: 'proof-previous', key: null, index: '3' },
    { name: 'Alt and the arrow down', move: null, key: 'ArrowDown', index: '2' },
    { name: 'Alt and the arrow up', move: null, key: 'ArrowUp', index: '3' },
  ])(
    'goes with $name to the line that waits that way, round the page',
    async ({ move, key, index }) => {
      vi.stubGlobal('fetch', answering(MOVING));
      render({ corrections: [] });
      await vi.waitFor(() => expect(find('proof-line')).not.toBeNull());
      act(() =>
        (container.querySelectorAll('[data-testid="proof-entry"]')[1] as HTMLElement).click(),
      );

      if (move !== null) {
        click(move);
      } else {
        act(() => {
          find('proof-text')?.dispatchEvent(
            new KeyboardEvent('keydown', { key, altKey: true, bubbles: true }),
          );
        });
      }

      expect(find('proof-line')?.dataset.index).toBe(index);
    },
  );

  it('says the lines could not be read when the file of the text fails', async () => {
    vi.stubGlobal('fetch', answering({}, { status: 500 }));
    render({ corrections: [] });

    await vi.waitFor(() =>
      expect(container.textContent).toContain('The lines of this page could not be read.'),
    );
  });

  it('says the lines could not be read when the version the step read fails', async () => {
    sdk.version.mockRejectedValue(new Error('down'));
    render({ corrections: [] });

    await vi.waitFor(() =>
      expect(container.textContent).toContain('The lines of this page could not be read.'),
    );
  });

  it('says no text was read on a page whose text has no line', async () => {
    vi.stubGlobal('fetch', answering({ lines: [] }));
    render({ corrections: [] });

    await vi.waitFor(() =>
      expect(container.textContent).toContain('No text was read on this page.'),
    );
  });

  it.each([
    { name: 'the step has not run on the page', made: null, read: READ },
    { name: 'the version the step read holds no text', made: MADE, read: { ...READ, text: null } },
  ])('asks to run Recognition when $name', async ({ made, read }) => {
    sdk.version.mockResolvedValue({ data: read });
    render({ corrections: [] }, made);

    await vi.waitFor(() =>
      expect(container.textContent).toContain('Run the Recognition stage on it, then this stage.'),
    );
  });
});
