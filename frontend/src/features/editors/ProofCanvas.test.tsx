import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type OpenSeadragon from 'openseadragon';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { pageContext } from '@/features/editors/fixtures';
import { ProofCanvas } from '@/features/editors/ProofCanvas';
import type { EditorScene } from '@/features/editors/scene';
import { page, row } from '@/features/pages/fixtures';
import { version } from '@/features/processing/fixtures';

/**
 * The part of the editor of Proofreading on the page: the first line that waits is lit while no line is selected, and a
 * quick click on the page selects the line under it, which is then the one lit.
 */

// The viewer draws the picture at twice its size
const ZOOM = 2;
const TEXT_PATH = '/api/v1/iiif/book/read/text.json';
const FILE = {
  lines: [
    {
      block: 0,
      box: { left: 10, top: 10, width: 80, height: 10 },
      words: [{ text: 'Въ', confidence: 1, doubt: 'sure' }],
    },
    {
      block: 0,
      box: { left: 10, top: 30, width: 80, height: 10 },
      words: [{ text: 'городе', confidence: 0.4, doubt: 'doubtful' }],
    },
    {
      block: 0,
      box: { left: 10, top: 50, width: 80, height: 10 },
      words: [{ text: 'жилъ', confidence: 1, doubt: 'sure' }],
    },
  ],
};

const READ = version('read', { stage: 'recognition', text: TEXT_PATH, data: {} });
const MADE = version('made', { stage: 'proofreading', input_id: READ.id });

const sdk = vi.hoisted(() => ({ version: vi.fn() }));

vi.mock('@/api/sdk.gen', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/sdk.gen')>()),
  getVersionApiV1BooksBookIdPagesPageIdVersionsVersionIdGet: sdk.version,
}));

type ClickHandler = (event: Pick<OpenSeadragon.CanvasClickEvent, 'quick' | 'position'>) => void;

/** A scene whose picture is 100 by 120 pixels, drawn at {@link ZOOM}, which keeps the click handlers it is given. */
function sceneOf(clicks: ClickHandler[]): EditorScene {
  const viewer = {
    addHandler: (name: string, handler: ClickHandler) => {
      if (name === 'canvas-click') {
        clicks.push(handler);
      }
    },
    removeHandler: () => undefined,
    isDestroyed: () => false,
    viewport: { getContainerSize: () => ({ x: 800, y: 600 }), getRotation: () => 0 },
  };

  const image = {
    getContentSize: () => ({ x: 100, y: 120 }),
    imageToViewerElementCoordinates: (point: { x: number; y: number }) => ({
      x: point.x * ZOOM,
      y: point.y * ZOOM,
    }),
    viewerElementToImageCoordinates: (point: { x: number; y: number }) => ({
      x: point.x / ZOOM,
      y: point.y / ZOOM,
    }),
  };

  return { viewer, image } as unknown as EditorScene;
}

describe('ProofCanvas', () => {
  let container: HTMLDivElement;
  let root: Root;
  let client: QueryClient;
  let clicks: ClickHandler[];

  // Each test opens a page of its own, so the line one test selects is not selected in the next
  function render(pageId: string): void {
    const current = { page: page(pageId), row: row(pageId) };
    act(() =>
      root.render(
        <QueryClientProvider client={client}>
          <ProofCanvas
            scene={sceneOf(clicks)}
            shape={{ corrections: [] }}
            size={null}
            context={pageContext({
              current,
              items: [current],
              made: MADE,
              processorKey: 'proofreading.lines',
            })}
            figure="default"
            onChange={vi.fn()}
            onCommit={vi.fn()}
            onCommitLater={vi.fn()}
          />
        </QueryClientProvider>,
      ),
    );
  }

  const box = (): string | null | undefined =>
    container.querySelector('[data-testid="line-highlight-box"]')?.getAttribute('points');

  beforeEach(() => {
    vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
    sdk.version.mockResolvedValue({ data: READ });
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response(JSON.stringify(FILE))),
    );
    clicks = [];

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

  it('lights the first line that waits while no line is selected', async () => {
    render('first');

    await vi.waitFor(() => expect(box()).toBe('20,60 180,60 180,80 20,80'));
  });

  it('selects the line a quick click on the page falls on, which is then the one lit', async () => {
    render('clicked');
    await vi.waitFor(() => expect(box()).not.toBeUndefined());

    act(() =>
      clicks.at(-1)?.({ quick: true, position: { x: 100, y: 110 } as OpenSeadragon.Point }),
    );

    expect(box()).toBe('20,100 180,100 180,120 20,120');
  });

  it('lights the first line that waits once the line selected is gone from a new reading', async () => {
    render('reread');
    await vi.waitFor(() => expect(box()).not.toBeUndefined());
    act(() =>
      clicks.at(-1)?.({ quick: true, position: { x: 100, y: 110 } as OpenSeadragon.Point }),
    );

    act(() => root.unmount());
    client.clear();
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response(JSON.stringify({ lines: FILE.lines.slice(0, 2) }))),
    );

    root = createRoot(container);
    render('reread');

    await vi.waitFor(() => expect(box()).toBe('20,60 180,60 180,80 20,80'));
  });
});
