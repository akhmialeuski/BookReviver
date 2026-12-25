import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { pageContext } from '@/features/editors/fixtures';
import { ProofPanel } from '@/features/editors/ProofPanel';
import { version } from '@/features/processing/fixtures';
import type { TextCorrectionsShape } from '@/features/processing/shapes';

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

  function render(shape: TextCorrectionsShape): void {
    act(() =>
      root.render(
        <QueryClientProvider client={client}>
          <ProofPanel
            shape={shape}
            context={pageContext({ made: MADE, processorKey: 'proofreading.lines' })}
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
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response(JSON.stringify(FILE))),
    );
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

  it('offers to drop a correction whose line was read otherwise', async () => {
    const lost = { line: 0, read: 'Во', text: 'Въ' };
    render({ corrections: [lost] });

    await vi.waitFor(() => expect(find('proof-stale')).not.toBeNull());
    act(() => find('proof-stale')?.querySelector('button')?.click());

    expect(onCommit).toHaveBeenCalledWith({ corrections: [] });
  });
});
