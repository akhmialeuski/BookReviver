import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { PageVersionSchema } from '@/api';
import { version } from '@/features/processing/fixtures';
import { ReadingSplit, usePageReading } from '@/features/recognition/PageReading';

/**
 * The text of the result on show beside the page: read from the file the version points at, for a version that has
 * one only, with the line selected on it forgotten once another version is shown.
 */

const TEXT_PATH = '/api/v1/iiif/book/text.json';
const FILE = {
  lines: [
    {
      block: 0,
      suggestion: null,
      checked: false,
      box: { left: 0, top: 0, width: 100, height: 20 },
      words: [{ text: 'Въ', confidence: 1, doubt: 'sure' }],
    },
  ],
};

function Screen({ shown }: { shown: PageVersionSchema }): React.JSX.Element {
  const reading = usePageReading(shown);
  return reading === null ? (
    <p data-testid="page-alone" />
  ) : (
    <ReadingSplit reading={reading}>
      <p data-testid="page" />
    </ReadingSplit>
  );
}

describe('usePageReading', () => {
  let container: HTMLDivElement;
  let root: Root;
  let client: QueryClient;
  const fetchText = vi.fn();

  function render(shown: PageVersionSchema): void {
    act(() =>
      root.render(
        <QueryClientProvider client={client}>
          <Screen shown={shown} />
        </QueryClientProvider>,
      ),
    );
  }

  const line = (): HTMLButtonElement | null => container.querySelector('[data-testid="text-line"]');

  beforeEach(() => {
    vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
    fetchText.mockReset();
    fetchText.mockResolvedValue(new Response(JSON.stringify(FILE)));
    vi.stubGlobal('fetch', fetchText);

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

  it('leaves the page alone for a result that holds no text', () => {
    render(version('image'));

    expect(container.querySelector('[data-testid="page-alone"]')).not.toBeNull();
    expect(fetchText).not.toHaveBeenCalled();
  });

  it('reads the text from the path the version gives and shows it beside the page', async () => {
    render(version('read', { text: TEXT_PATH }));

    await vi.waitFor(() => expect(line()?.textContent).toBe('Въ'));
    expect(fetchText.mock.calls[0]?.[0]).toBe(TEXT_PATH);
    expect(container.querySelector('[data-testid="page"]')).not.toBeNull();
  });

  it('forgets the selected line once another result is shown', async () => {
    render(version('read', { text: TEXT_PATH }));
    await vi.waitFor(() => expect(line()).not.toBeNull());

    act(() => line()?.click());
    expect(line()?.dataset.selected).toBe('true');

    render(version('again', { text: TEXT_PATH }));
    expect(line()?.dataset.selected).toBe('false');
  });
});
