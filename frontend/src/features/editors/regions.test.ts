import { describe, expect, it } from 'vitest';
import {
  addZone,
  boundsOf,
  isDetection,
  moveCorner,
  newZone,
  readingNumberOf,
  removeZone,
} from '@/features/editors/regions';
import { PaperAction, readRegions, writeRegions, ZoneMode } from '@/features/processing/shapes';

const SIZE = { width: 1000, height: 2000 };

describe('newZone', () => {
  it('stands a rectangle of two fifths of the page in the middle of it', () => {
    const zone = newZone(ZoneMode.Add, SIZE);

    expect(zone.mode).toBe('add');
    expect(zone.points).toEqual([
      { x: 300, y: 600 },
      { x: 700, y: 600 },
      { x: 700, y: 1400 },
      { x: 300, y: 1400 },
    ]);
  });
});

describe('addZone and removeZone', () => {
  it('puts a new zone after the others and takes one away by its place', () => {
    const first = newZone(ZoneMode.Add, SIZE);
    const second = newZone(ZoneMode.Remove, SIZE);
    const both = addZone(addZone({ zones: [] }, first), second);

    expect(both.zones).toEqual([first, second]);
    expect(removeZone(both, 0).zones).toEqual([second]);
  });
});

describe('moveCorner', () => {
  const regions = { zones: [newZone(ZoneMode.Add, SIZE), newZone(ZoneMode.Remove, SIZE)] };

  it('moves one corner of one zone and leaves the rest as they were', () => {
    const moved = moveCorner(regions, 1, 2, { x: 800, y: 1500 }, SIZE);

    expect(moved.zones[1]?.points[2]).toEqual({ x: 800, y: 1500 });
    expect(moved.zones[1]?.points[0]).toEqual(regions.zones[1]?.points[0]);
    expect(moved.zones[0]).toBe(regions.zones[0]);
  });

  it('holds the corner on the page', () => {
    const moved = moveCorner(regions, 0, 0, { x: -50, y: 9999 }, SIZE);

    expect(moved.zones[0]?.points[0]).toEqual({ x: 0, y: 2000 });
  });
});

describe('boundsOf', () => {
  it('gives the box a zone fills', () => {
    expect(boundsOf(newZone(ZoneMode.Add, SIZE).points)).toEqual([300, 600, 400, 800]);
  });
});

describe('the zones as the server stores them', () => {
  it('survive a write and a read', () => {
    const regions = { zones: [newZone(ZoneMode.Add, SIZE), newZone(ZoneMode.Remove, SIZE)] };

    expect(readRegions(writeRegions(regions))).toEqual(regions);
  });

  it.each([
    ['no list', {}],
    [
      'a zone of two points',
      {
        zones: [
          {
            mode: 'add',
            points: [
              { x: 1, y: 1 },
              { x: 2, y: 2 },
            ],
          },
        ],
      },
    ],
    [
      'an unknown mode',
      {
        zones: [
          {
            mode: 'hide',
            points: [
              { x: 0, y: 0 },
              { x: 1, y: 0 },
              { x: 1, y: 1 },
            ],
          },
        ],
      },
    ],
    [
      'a point without a number',
      { zones: [{ mode: 'add', points: [{ x: 0 }, { x: 1, y: 0 }, { x: 1, y: 1 }] }] },
    ],
  ])('are not read from %s', (_name, geometry) => {
    expect(readRegions(geometry)).toBeNull();
  });

  it('are read as none from an edit that has no zones in it', () => {
    expect(readRegions({ zones: [] })).toEqual({ zones: [] });
    expect(readRegions(null)).toBeNull();
  });
});

describe('manual reading order', () => {
  it('preserves a manually empty page and typed blocks through picture edits', () => {
    const blocks = [{ kind: 'footnote', rect: { left: 10, top: 80, width: 120, height: 15 } }];
    const shape = addZone({ zones: [], blocks }, newZone(ZoneMode.Add, SIZE));
    const moved = moveCorner(shape, 0, 0, { x: 15, y: 15 }, SIZE);
    expect(readRegions(writeRegions(removeZone(moved, 0)))).toEqual({ zones: [], blocks });
    expect(readRegions(writeRegions({ zones: [], blocks: [] }))).toEqual({ zones: [], blocks: [] });
    expect(readRegions({ zones: [], blocks: [{ kind: 'text', rect: {} }] })).toBeNull();
  });
});

describe('pinned layout corrections', () => {
  const source = { left: 3, top: 5, width: 150, height: 24 };
  const rect = { ...source, left: 7.25 };

  it('keeps the original detection while the reader adjusts a frame and adds a picture', () => {
    const shape = {
      zones: [],
      refreshBlocks: true,
      blocks: [{ kind: 'page_number', rect, source }],
    };
    const modified = addZone(shape, newZone(ZoneMode.Add, SIZE));

    expect(readRegions(writeRegions(modified))).toEqual(modified);
  });

  it('drops the original detection from a list the reader fixed without pins', () => {
    const shape = { zones: [], blocks: [{ kind: 'page_number', rect, source }] };

    expect(writeRegions(shape).blocks).toEqual([{ kind: 'page_number', rect }]);
  });

  it('rejects an incomplete detection without dropping other corrections silently', () => {
    expect(
      readRegions({
        zones: [],
        refresh_blocks: true,
        blocks: [{ kind: 'text', rect, source: {} }],
      }),
    ).toBeNull();
  });
});

describe('readingNumberOf', () => {
  const frame = (top: number) => ({ kind: 'text', rect: { left: 0, top, width: 100, height: 20 } });
  const [first, second, third] = [frame(0), frame(40), frame(80)];
  const order = [first, second, third];

  it.each([
    {
      name: 'a pin numbered by its place in the reading order',
      block: first,
      place: 1,
      pinned: true,
      number: 1,
    },
    {
      name: 'a pin the result does not hold yet by its place',
      block: frame(200),
      place: 1,
      pinned: true,
      number: 2,
    },
    {
      name: 'a frame of a fixed list by its place in it',
      block: third,
      place: 0,
      pinned: false,
      number: 1,
    },
  ])('numbers $name', ({ block, place, pinned, number }) => {
    expect(readingNumberOf(block, place, { order, pinned })).toBe(number);
  });

  it('gives pins and the blocks around them one numbering', () => {
    const pins = [third, first];

    const numbers = pins.map((block, place) =>
      readingNumberOf(block, place, { order, pinned: true }),
    );

    expect(numbers).toEqual([3, 1]);
  });
});

describe('isDetection', () => {
  const found = { left: 16, top: 20, width: 160, height: 40 };
  const dragged = { ...found, height: 60 };
  // The pin after its first drag, and after a rerun stored it and the reader dragged it again
  const pin = { kind: 'text', rect: dragged, source: found };
  const draggedAgain = { ...pin, rect: { ...dragged, height: 80 } };

  it.each([
    {
      name: 'the detection a dragged pin was found at',
      block: { kind: 'text', rect: found, score: 0.9 },
      pins: [pin],
      offered: false,
    },
    {
      name: 'the record of a pin a rerun stored before a second drag',
      block: { kind: 'text', rect: dragged },
      pins: [draggedAgain],
      offered: false,
    },
    {
      name: 'a fresh detection elsewhere on the page',
      block: { kind: 'footnote', rect: { ...found, top: 300 }, score: 0.9 },
      pins: [draggedAgain],
      offered: true,
    },
  ])('tells $name', ({ block, pins, offered }) => {
    expect(isDetection(block, pins)).toBe(offered);
  });
});

describe('page paper corrections', () => {
  const at = { x: 20, y: 40 };
  const mark = { points: [at], radius: 5, mode: PaperAction.Protect };

  it('retains the ordered brushes while editing artwork', () => {
    const page = {
      zones: [],
      paperMarks: [mark, { ...mark, mode: PaperAction.Clean }],
    };

    const changed = addZone(page, newZone(ZoneMode.Add, SIZE));
    expect(readRegions(writeRegions(changed))).toEqual({ ...page, zones: changed.zones });
  });

  it('rejects unknown actions and incomplete strokes', () => {
    expect(readRegions({ zones: [], paper_marks: [{ ...mark, mode: 'unknown' }] })).toBeNull();
    expect(
      readRegions({ zones: [], paper_marks: [{ ...mark, points: [{ x: at.x }] }] }),
    ).toBeNull();
  });
});
