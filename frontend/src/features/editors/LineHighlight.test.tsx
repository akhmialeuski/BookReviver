import type OpenSeadragon from 'openseadragon';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { LineHighlight } from '@/features/editors/LineHighlight';
import type { EditorScene } from '@/features/editors/scene';
import { type ReadLine, WordDoubt } from '@/features/processing/text';

/**
 * The selected line lit up on the page at the corners the scene maps its frame to, and a quick click on the page that
 * selects the line under it, while a drag selects nothing.
 */

// The viewer draws the picture at twice its size
const ZOOM = 2;

const LINES: ReadLine[] = [
  {
    block: 0,
    suggestion: null,
    checked: false,
    box: { left: 10, top: 10, width: 80, height: 10 },
    words: [{ text: 'Въ', confidence: 1, doubt: WordDoubt.Sure }],
  },
  {
    block: 0,
    suggestion: null,
    checked: false,
    box: { left: 10, top: 30, width: 80, height: 10 },
    words: [{ text: 'городѣ', confidence: 1, doubt: WordDoubt.Sure }],
  },
];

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

describe('LineHighlight', () => {
  let container: HTMLDivElement;
  let root: Root;
  let clicks: ClickHandler[];

  function render(
    selected: number | null,
    onSelect: (index: number) => void = () => undefined,
  ): void {
    act(() =>
      root.render(
        <LineHighlight
          scene={sceneOf(clicks)}
          size={null}
          lines={LINES}
          selected={selected}
          onSelect={onSelect}
        />,
      ),
    );
  }

  const click = (quick: boolean, x: number, y: number): void =>
    clicks.at(-1)?.({ quick, position: { x, y } as OpenSeadragon.Point });

  beforeEach(() => {
    vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
    clicks = [];
    container = document.createElement('div');
    document.body.append(container);
    root = createRoot(container);
  });

  afterEach(() => {
    act(() => root.unmount());
    container.remove();
    vi.unstubAllGlobals();
  });

  it('draws the frame of the selected line where the scene maps it', () => {
    render(1);

    expect(
      container.querySelector('[data-testid="line-highlight-box"]')?.getAttribute('points'),
    ).toBe('20,60 180,60 180,80 20,80');
  });

  it('draws nothing while no line is selected', () => {
    render(null);

    expect(container.querySelector('[data-testid="line-highlight"]')).toBeNull();
  });

  it('selects the line a quick click on the page falls on', () => {
    const onSelect = vi.fn();
    render(null, onSelect);

    click(true, 100, 70);

    expect(onSelect).toHaveBeenCalledWith(1);
  });

  it('selects nothing at the end of a drag or between the lines', () => {
    const onSelect = vi.fn();
    render(null, onSelect);

    click(false, 100, 70);
    click(true, 100, 50);

    expect(onSelect).not.toHaveBeenCalled();
  });
});
