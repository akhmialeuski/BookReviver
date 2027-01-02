import type { ReactNode } from 'react';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MarginsCanvas } from '@/features/editors/MarginsCanvas';
import type { EditorScene } from '@/features/editors/scene';
import type { PageContext } from '@/features/editors/types';
import { page, row } from '@/features/pages/fixtures';
import { type PageResult, readResult } from '@/features/processing/results';
import type { RectShape } from '@/features/processing/shapes';
import { MESSAGES } from '@/shared/messages';

/**
 * The border and the page the Margins editor draws round the box of the content, as the results of the step follow one
 * another: a drag of a side moves both until the step has found the page again, and a result the step has found after
 * that draws the page the step made.
 */

// The handles of the sides, by their names, whose drags the test plays
const handles = new Map<string, { onDragMove?: (event: unknown) => void }>();

vi.mock('react-konva', () => ({
  Stage: ({ children }: { children: ReactNode }) => <div>{children}</div>,
  Layer: ({ children }: { children: ReactNode }) => <div>{children}</div>,
  Rect: (props: { name?: string; onDragMove?: (event: unknown) => void }) => {
    if (props.name !== undefined) {
      handles.set(props.name, props);
    }
    return null;
  },
}));

const BOOK_ID = 'b1';

const PICTURE = { width: 1600, height: 1400 };

const BOX: RectShape = { left: 250, top: 300, width: 1050, height: 1000 };

const FIRST_BORDER: RectShape = { left: 150, top: 200, width: 1250, height: 1200 };

// The left side of the first border dragged from 150 to 50 pixels
const DRAGGED_LEFT = 50;

const DRAGGED_BORDER: RectShape = { left: 50, top: 200, width: 1350, height: 1200 };

const FIRST_LIST = '150,200,1250,1200';

const DRAGGED_LIST = '50,200,1350,1200';

const PIXELS_PER_MM = 10;

const MARGIN_PARAMS = {
  left: 'margin_inner',
  top: 'margin_top',
  right: 'margin_outer',
  bottom: 'margin_bottom',
};

/** A picture drawn at its own size, so a point on the stage is the point of the picture. */
function scene(): EditorScene {
  const viewer = {
    addHandler: () => undefined,
    removeHandler: () => undefined,
    isDestroyed: () => false,
    viewport: {
      getContainerSize: () => ({ x: PICTURE.width, y: PICTURE.height }),
      getRotation: () => 0,
    },
  };

  const image = {
    getContentSize: () => ({ x: PICTURE.width, y: PICTURE.height }),
    imageToViewerElementCoordinates: (point: { x: number; y: number }) => point,
    viewerElementToImageCoordinates: (point: { x: number; y: number }) => point,
  };

  return { viewer, image } as unknown as EditorScene;
}

/** What the step found when it laid the box inside the border, on a page as large as the border. */
function found(border: RectShape): PageResult {
  return readResult({
    data: {
      content_box: BOX,
      margin_box: border,
      sheet_box: border,
      sheet_anchors: ['start', 'start'],
      margin_pixels_per_mm: PIXELS_PER_MM,
      margin_params: MARGIN_PARAMS,
    },
  });
}

function contextOf(result: PageResult): PageContext {
  return {
    bookId: BOOK_ID,
    current: { page: page('p1'), row: row('p1') },
    items: [],
    scan: null,
    result,
    made: null,
    processorKey: 'geometry.normalize',
    readingOrder: false,
    pictureSize: PICTURE,
  };
}

describe('MarginsCanvas', () => {
  const SCENE = scene();
  let container: HTMLDivElement;
  let root: Root;

  function render(result: PageResult): void {
    act(() =>
      root.render(
        <MarginsCanvas
          scene={SCENE}
          shape={BOX}
          size={null}
          context={contextOf(result)}
          figure="found"
          onChange={vi.fn()}
          onCommit={vi.fn()}
          onCommitLater={vi.fn()}
        />,
      ),
    );
  }

  function layer(): HTMLElement {
    const element = container.querySelector<HTMLElement>('[data-testid="editor-layer"]');
    if (element === null) {
      throw new Error('The editor drew no layer.');
    }
    return element;
  }

  function dragLeftSideTo(x: number): void {
    const handle = handles.get(MESSAGES.editors.margins.side('left'));
    const target = {
      x: () => x,
      y: () => BOX.top + BOX.height / 2,
      position: () => undefined,
    };
    act(() => handle?.onDragMove?.({ target }));
  }

  beforeEach(() => {
    vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
    handles.clear();
    container = document.createElement('div');
    root = createRoot(container);
  });

  afterEach(() => {
    act(() => root.unmount());
    vi.unstubAllGlobals();
  });

  it('moves the border and the page with a dragged side until the step has found the page again', () => {
    render(found(FIRST_BORDER));
    dragLeftSideTo(DRAGGED_LEFT);

    expect(layer().dataset.outer).toBe(DRAGGED_LIST);
    expect(layer().dataset.sheet).toBe(DRAGGED_LIST);
  });

  it('draws the first result again once the step is back at it after the result of a drag', () => {
    render(found(FIRST_BORDER));
    dragLeftSideTo(DRAGGED_LEFT);
    render(found(DRAGGED_BORDER));
    render(found(FIRST_BORDER));

    expect(layer().dataset.outer).toBe(FIRST_LIST);
    expect(layer().dataset.sheet).toBe(FIRST_LIST);
  });
});
