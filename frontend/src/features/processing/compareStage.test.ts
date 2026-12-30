// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { type PairPlacement, Side, SourceKind } from '@/features/processing/compare';
import { CompareStage } from '@/features/processing/compareStage';
import { CompareMode } from '@/features/processing/stageParams';

/**
 * Where the compare stage puts its two pictures in the world: as tall as a page at the origin, or one inside the other where
 * the transform of the step places it.
 *
 * OpenSeadragon needs a canvas that jsdom does not have, so it is a stand-in whose pictures know their size in pixels and
 * keep the height and the position they are given. The pictures drawn by a real browser are checked by the end-to-end
 * scenario of the margins.
 */

const fake = vi.hoisted(() => {
  /** The size in pixels of each picture by its address. */
  const sizes = new Map<string, { x: number; y: number }>();
  /** The addresses of the pictures read, in the order the reads were asked for. */
  const reads: string[] = [];
  /** The addresses whose reads answer only when `release` is called, as a slow server does. */
  const held = new Set<string>();
  const pending: (() => void)[] = [];

  function release(): void {
    for (const answer of pending.splice(0)) {
      answer();
    }
  }

  class Point {
    x: number;
    y: number;
    constructor(x: number, y: number) {
      this.x = x;
      this.y = y;
    }
  }

  class Rect {
    x: number;
    y: number;
    width: number;
    height: number;
    constructor(x: number, y: number, width: number, height: number) {
      this.x = x;
      this.y = y;
      this.width = width;
      this.height = height;
    }
  }

  class Item {
    height = 1;
    position = new Point(0, 0);
    opacity = 0;
    readonly size: { x: number; y: number };
    readonly url: string;
    constructor(size: { x: number; y: number }, url: string) {
      this.size = size;
      this.url = url;
    }
    setHeight(height: number): void {
      this.height = height;
    }
    setPosition(position: Point): void {
      this.position = position;
    }
    setOpacity(opacity: number): void {
      this.opacity = opacity;
    }
    setClip = vi.fn();
    getContentSize(): { x: number; y: number } {
      return this.size;
    }
    getBounds(): Rect {
      return new Rect(
        this.position.x,
        this.position.y,
        (this.height * this.size.x) / this.size.y,
        this.height,
      );
    }
  }

  const viewers: unknown[] = [];

  function viewer() {
    const items: Item[] = [];
    const made = {
      items,
      world: {
        getItemCount: () => items.length,
        setItemIndex: vi.fn(),
        removeItem: vi.fn(),
      },
      viewport: {
        getContainerSize: () => new Point(1000, 800),
        fitBounds: vi.fn(),
        getBounds: () => new Rect(0, 0, 1, 1),
        getAspectRatio: () => 1.25,
        getZoom: () => 1,
        getCenter: () => new Point(0.5, 0.5),
        pointFromPixel: (point: Point) => point,
        zoomTo: vi.fn(),
        panTo: vi.fn(),
        applyConstraints: vi.fn(),
      },
      addHandler: vi.fn(),
      addTiledImage: (options: {
        tileSource: { url: string };
        success: (event: { item: Item }) => void;
      }) => {
        const { url } = options.tileSource;
        const item = new Item(sizes.get(url) ?? { x: 100, y: 100 }, url);
        reads.push(url);

        const answer = () => {
          items.push(item);
          options.success({ item });
        };

        if (held.has(url)) {
          pending.push(answer);
        } else {
          answer();
        }
      },
      forceResize: vi.fn(),
      isDestroyed: () => false,
      destroy: vi.fn(),
    };

    viewers.push(made);
    return made;
  }

  return { sizes, reads, held, pending, release, Point, Rect, viewer, viewers };
});

vi.mock('openseadragon', () => ({
  default: Object.assign(fake.viewer, { Point: fake.Point, Rect: fake.Rect }),
}));

const BEFORE = { kind: SourceKind.Image, url: '/before.png' } as const;
const AFTER = { kind: SourceKind.Image, url: '/after.png' } as const;
const WIDTH = 1600;
const HEIGHT = 2800;

describe('CompareStage', () => {
  let element: HTMLDivElement;
  let stage: CompareStage;

  const picture = (index: number) =>
    (fake.viewers[0] as { items: unknown[] }).items[index] as {
      height: number;
      position: { x: number; y: number };
      getBounds: () => { x: number; y: number; width: number; height: number };
    };

  beforeEach(() => {
    fake.viewers.length = 0;
    fake.sizes.clear();
    fake.reads.length = 0;
    fake.held.clear();
    fake.pending.length = 0;

    // The block of 1276 by 2645 pixels, and the page of the margins
    fake.sizes.set(BEFORE.url, { x: 1276, y: 2645 });
    fake.sizes.set(AFTER.url, { x: WIDTH, y: HEIGHT });

    element = document.createElement('div');
    stage = new CompareStage(element, document.createElement('div'));
  });

  it('draws both pictures as tall as a page at the origin when there is no place for them', async () => {
    await stage.show(BEFORE, AFTER, 'p1');

    // The picture after is added first, then the picture before
    for (const index of [0, 1]) {
      expect(picture(index).height).toBe(1);
      expect(picture(index).position).toMatchObject({ x: 0, y: 0 });
    }
  });

  it('draws the page of the margins whole and the block inside it where the transform puts it', async () => {
    const placement: PairPlacement = {
      base: Side.After,
      left: 162 / WIDTH,
      top: 60 / HEIGHT,
      width: 1276 / WIDTH,
      height: 2645 / HEIGHT,
    };
    await stage.show(BEFORE, AFTER, 'p1', placement);

    const page = picture(0).getBounds();
    const block = picture(1).getBounds();
    expect(page).toMatchObject({ x: 0, y: 0, height: 1 });
    expect(block.x).toBeCloseTo((162 / WIDTH) * page.width);
    expect(block.y).toBeCloseTo(60 / HEIGHT);
    expect(block.height).toBeCloseTo(2645 / HEIGHT);
    // The block is drawn at the scale of the page: its width over its height is that of its pixels
    expect(block.width / block.height).toBeCloseTo(1276 / 2645);
    expect(element.dataset.afterBox).toBe('0.0000,0.0000,0.5714,1.0000');
  });

  it('draws the input whole and the result inside it for a page that was cut', async () => {
    fake.sizes.set(BEFORE.url, { x: 1695, y: 2795 });
    fake.sizes.set(AFTER.url, { x: 1277, y: 2645 });
    await stage.show(BEFORE, AFTER, 'p1', {
      base: Side.Before,
      left: 237 / 1695,
      top: 150 / 2795,
      width: 1277 / 1695,
      height: 2645 / 2795,
    });

    const input = picture(1).getBounds();
    const result = picture(0).getBounds();
    expect(input).toMatchObject({ x: 0, y: 0, height: 1 });
    expect(result.x).toBeCloseTo((237 / 1695) * input.width);
    expect(result.y).toBeCloseTo(150 / 2795);
    expect(result.height).toBeCloseTo(2645 / 2795);
  });

  describe('fitted to hold what the editor draws beyond the page', () => {
    // The picture after is 1600 by 2800 pixels, so it is 0.5714 wide and one tall in the world
    const BORDER = { left: -160, top: -280, width: 1920, height: 3360 };

    const lastFit = (): { x: number; y: number; width: number; height: number } => {
      const [first] = fake.viewers as {
        viewport: {
          fitBounds: {
            mock: { lastCall?: [{ x: number; y: number; width: number; height: number }] };
          };
        };
      }[];
      const call = first?.viewport.fitBounds.mock.lastCall;
      if (call === undefined) {
        throw new Error('the view was not fitted');
      }
      return call[0];
    };

    it('holds the border that lies beyond the picture on every side, with the room for its handles', async () => {
      await stage.show(null, AFTER, 'p1');
      stage.setPadding(0.08);
      stage.setReach({ rect: BORDER, size: { width: WIDTH, height: HEIGHT } });

      const fit = lastFit();
      const aspect = WIDTH / HEIGHT;
      // The border reaches a tenth of the page past the picture on every side, and the room for the handles lies beyond it
      expect(fit.x).toBeCloseTo(-0.1 * aspect - 0.08);
      expect(fit.y).toBeCloseTo(-0.1 - 0.08);
      expect(fit.x + fit.width).toBeGreaterThanOrEqual(aspect * 1.1 + 0.08 - 1e-9);
      expect(fit.y + fit.height).toBeGreaterThanOrEqual(1.1 + 0.08 - 1e-9);
    });

    it('fits the picture alone while the editor draws nothing beyond it', async () => {
      await stage.show(null, AFTER, 'p1');
      stage.setPadding(0.08);

      expect(lastFit().x).toBeCloseTo(-0.08);
    });

    it('leaves a view the reader zoomed where it is when the editor makes room round the page', async () => {
      await stage.show(null, AFTER, 'p1');
      const [first] = fake.viewers as { addHandler: { mock: { calls: [string, () => void][] } } }[];
      const scroll = first?.addHandler.mock.calls.find(([name]) => name === 'canvas-scroll');
      scroll?.[1]();
      const before = lastFit();
      stage.setPadding(0.08);

      expect(lastFit()).toBe(before);
    });

    it('leaves a view the reader moved where it is when the border changes', async () => {
      await stage.show(null, AFTER, 'p1');
      stage.setPadding(0.08);
      const [first] = fake.viewers as { addHandler: { mock: { calls: [string, () => void][] } } }[];
      const drag = first?.addHandler.mock.calls.find(([name]) => name === 'canvas-drag');
      drag?.[1]();
      const before = lastFit();
      stage.setReach({ rect: BORDER, size: { width: WIDTH, height: HEIGHT } });

      expect(lastFit()).toBe(before);
    });
  });

  describe('the place of the reader', () => {
    const PLACE = { zoom: 0.67, centre_x: 0.3, centre_y: 0.5 };

    it('is restored on the first picture and not on a view with none, so the rows that are still read do not spend it', async () => {
      const restore = vi.fn(() => PLACE);
      stage = new CompareStage(element, document.createElement('div'), { restore });

      await stage.show(null, null, 'p1');
      expect(restore).not.toHaveBeenCalled();

      await stage.show(BEFORE, AFTER, 'p1');
      expect(restore).toHaveBeenCalledTimes(1);
      // The stage of this test is the second viewer, the first being the one the other tests share
      const restored = fake.viewers.at(-1) as {
        viewport: { zoomTo: { mock: { calls: unknown[][] } } };
      };
      expect(restored.viewport.zoomTo.mock.calls).toHaveLength(1);
    });

    it('keeps the zoom of the reader across a view with no picture when the same pages come back', async () => {
      await stage.show(BEFORE, AFTER, 'p1');
      const [first] = fake.viewers as {
        viewport: { fitBounds: { mock: { calls: unknown[][] } } };
      }[];
      const fitted = first?.viewport.fitBounds.mock.calls.length;

      await stage.show(null, null, 'p1');
      await stage.show(BEFORE, AFTER, 'p1');

      expect(first?.viewport.fitBounds.mock.calls).toHaveLength(fitted ?? -1);
    });
  });

  it('keeps the picture after in the second viewer where it stands in the first, in the side by side mode', async () => {
    await stage.show(BEFORE, AFTER, 'p1', {
      base: Side.After,
      left: 0.1,
      top: 0.05,
      width: 0.8,
      height: 0.9,
    });
    stage.setMode(CompareMode.Side);
    await vi.waitFor(() => expect(fake.viewers).toHaveLength(2));
    await vi.waitFor(() => expect((fake.viewers[1] as { items: unknown[] }).items).toHaveLength(1));

    const [, aside] = fake.viewers as { items: { getBounds: () => unknown }[] }[];
    expect(aside?.items[0]?.getBounds()).toEqual(picture(0).getBounds());
  });

  describe('the pictures of the pages around the open one', () => {
    const NEXT = { kind: SourceKind.Image, url: '/next.png' } as const;
    const OTHER = { kind: SourceKind.Image, url: '/other.png' } as const;

    const first = () =>
      fake.viewers[0] as {
        items: { opacity: number; setClip: { mock: { calls: unknown[][] } } }[];
        world: { removeItem: { mock: { calls: unknown[][] } } };
      };

    it('are read hidden once the open page is on the stage, and a turn to one draws it without reading it again', async () => {
      await stage.show(null, AFTER, 'p1');
      stage.keep([NEXT], [AFTER]);
      await vi.waitFor(() => expect(first().items).toHaveLength(2));
      const kept = first().items[1];
      expect(kept?.opacity).toBe(0);

      await stage.show(null, NEXT, 'p2');

      expect(first().items).toHaveLength(2);
      expect(kept?.opacity).toBe(1);
      expect(first().items[0]?.opacity).toBe(0);
    });

    it('wait for the open page when the screen asks for them before its pictures are on the stage', async () => {
      // The place of the pair is still read, so the screen keeps the pictures before it shows the open page
      stage.keep([NEXT, OTHER], [AFTER]);
      await new Promise((resolve) => setTimeout(resolve, 0));
      expect(fake.reads).toEqual([]);

      await stage.show(null, AFTER, 'p1');

      await vi.waitFor(() => expect(fake.reads).toEqual([AFTER.url, NEXT.url, OTHER.url]));
    });

    it('leave the world once no page asks for them, and the picture of the open page stays', async () => {
      await stage.show(null, AFTER, 'p1');
      stage.keep([NEXT], [AFTER]);
      await vi.waitFor(() => expect(first().items).toHaveLength(2));
      const kept = first().items[1];

      stage.keep([OTHER], [AFTER]);

      await vi.waitFor(() => expect(first().world.removeItem.mock.calls).toEqual([[kept]]));
      await vi.waitFor(() => expect(first().items).toHaveLength(3));
    });

    it('keep the pictures the screen asks for while it waits to show them', async () => {
      await stage.show(null, AFTER, 'p1');
      stage.keep([NEXT], [AFTER]);
      await vi.waitFor(() => expect(first().items).toHaveLength(2));

      // The open page has turned to the next one, whose pictures are asked for before the place of the pair is read
      stage.keep([AFTER], [NEXT]);
      await stage.show(null, NEXT, 'p2');

      expect(first().world.removeItem.mock.calls).toEqual([]);
      expect(first().items).toHaveLength(2);
    });

    it('stop being read when the screen asks for other pages around before they are all read', async () => {
      await stage.show(null, AFTER, 'p1');
      stage.keep([NEXT, OTHER], [AFTER]);
      // The first neighbour is read at once, and the screen asks for others before the second is
      stage.keep([BEFORE], [AFTER]);

      await vi.waitFor(() => expect(first().items).toHaveLength(3));
      await new Promise((resolve) => setTimeout(resolve, 0));
      // The open page, the first neighbour that was read and let go, and the neighbour asked for now
      expect(first().items).toHaveLength(3);
    });

    it('take back their clip when a picture that was swiped stays only for a page around', async () => {
      await stage.show(BEFORE, AFTER, 'p1');
      stage.setMode(CompareMode.Swipe);
      await vi.waitFor(() =>
        expect(first().items[1]?.setClip.mock.calls.length).toBeGreaterThan(0),
      );
      stage.keep([BEFORE], [NEXT]);

      await stage.show(null, NEXT, 'p2');

      expect(first().items[1]?.setClip.mock.calls.at(-1)).toEqual([null]);
      expect(first().items[1]?.opacity).toBe(0);
    });
  });

  it('shows beside the open page its own picture after a turn made while the page before was read aside', async () => {
    const KEPT = { kind: SourceKind.Image, url: '/kept.png' } as const;
    const LATER = { kind: SourceKind.Image, url: '/later.png' } as const;
    await stage.show(null, AFTER, 'p1');
    stage.setMode(CompareMode.Side);
    stage.keep([KEPT], [AFTER]);
    await vi.waitFor(() => expect(fake.reads).toContain(KEPT.url));

    // The kept page is on the stage at once, and its picture aside answers only after the turn to the next page
    fake.held.add(KEPT.url);
    const toKept = stage.show(null, KEPT, 'p2');
    await vi.waitFor(() => expect(fake.pending).toHaveLength(1));
    const toLater = stage.show(null, LATER, 'p3');
    fake.release();
    await Promise.all([toKept, toLater]);

    const aside = fake.viewers[1] as {
      items: { url: string; opacity: number }[];
      world: { removeItem: { mock: { calls: unknown[][] } } };
    };
    const removed = aside.world.removeItem.mock.calls.map(([item]) => item);
    const drawn = aside.items.filter((item) => item.opacity === 1 && !removed.includes(item));
    expect(drawn.map((item) => item.url)).toEqual([LATER.url]);
  });

  it('keeps one picture aside when the mode and the pictures change together, and only that of the open page after a turn', async () => {
    const LATER = { kind: SourceKind.Image, url: '/later.png' } as const;
    await stage.show(BEFORE, BEFORE, 'p1');

    // The result comes with the side by side mode in one render, so both read the picture aside
    fake.held.add(AFTER.url);
    const shown = stage.show(BEFORE, AFTER, 'p1');
    stage.setMode(CompareMode.Side);
    await vi.waitFor(() => expect(fake.pending.length).toBeGreaterThanOrEqual(2));
    while (fake.pending.length > 0) {
      fake.pending.shift()?.();
      await new Promise((resolve) => setTimeout(resolve, 0));
    }
    await shown;

    await stage.show(BEFORE, LATER, 'p2');
    const aside = fake.viewers[1] as {
      items: { url: string; opacity: number }[];
      world: { removeItem: { mock: { calls: unknown[][] } } };
    };
    await vi.waitFor(() => expect(aside.items.map((item) => item.url)).toContain(LATER.url));
    const removed = aside.world.removeItem.mock.calls.map(([item]) => item);
    const drawn = aside.items.filter((item) => item.opacity === 1 && !removed.includes(item));
    expect(drawn.map((item) => item.url)).toEqual([LATER.url]);
  });

  it('draws one picture for both sides when they are the same, whatever key is held', async () => {
    await stage.show(BEFORE, BEFORE, 'p1');
    const items = (fake.viewers[0] as { items: { opacity: number }[] }).items;
    stage.setHolding(true);
    const held = items[0]?.opacity;
    stage.setHolding(false);

    expect(items).toHaveLength(1);
    expect(held).toBe(1);
    expect(items[0]?.opacity).toBe(1);
  });
});
