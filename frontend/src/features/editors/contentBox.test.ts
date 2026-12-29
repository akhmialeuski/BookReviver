import { describe, expect, it } from 'vitest';
import {
  contentBoxOf,
  marginAt,
  marginsOf,
  outerOf,
  sameMargins,
  settingOf,
  sheetOf,
  sidePoint,
  withMargin,
} from '@/features/editors/contentBox';
import { readResult } from '@/features/processing/results';

/** The arithmetic of the Margins editor. */

const FOUND_DATA = {
  content_box: { left: 100, top: 200, width: 300, height: 400 },
  margin_box: { left: 70, top: 150, width: 380, height: 520 },
  // The page of the book is taller than the border, since the box is short and stands at the top of the page, and
  // across it the box and its margins fill the page
  sheet_box: { left: 70, top: 150, width: 380, height: 900 },
  sheet_anchors: ['center', 'start'],
  margin_pixels_per_mm: 4,
};
const FOUND = readResult({ data: FOUND_DATA });
const BOX = { left: 100, top: 200, width: 300, height: 400 };

describe('marginsOf', () => {
  it('reads the margins as the distance of the border from the box on each side', () => {
    expect(marginsOf(FOUND)).toEqual({ left: 30, top: 50, right: 50, bottom: 70 });
  });

  it('gives none when the step recorded no border, or no result is there', () => {
    expect(marginsOf(readResult({ data: {} }))).toBeNull();
    expect(marginsOf(null)).toBeNull();
  });
});

describe('outerOf', () => {
  it('grows the box by the margins', () => {
    expect(outerOf(BOX, { left: 30, top: 50, right: 50, bottom: 70 })).toEqual({
      left: 70,
      top: 150,
      width: 380,
      height: 520,
    });
  });

  it('follows the box when it moves and keeps the margins', () => {
    const margins = marginsOf(FOUND);
    expect(margins).not.toBeNull();
    const moved = outerOf(
      { ...BOX, left: 110, top: 190 },
      margins ?? { left: 0, top: 0, right: 0, bottom: 0 },
    );

    expect(moved.left).toBe(80);
    expect(moved.top).toBe(140);
  });
});

describe('sheetOf', () => {
  const MARGINS = { left: 30, top: 50, right: 50, bottom: 70 };

  /** A box of 1200 x 1000 px whose margins fill a page of the book, laid by the anchors given. */
  function filled(across: string, down: string) {
    return readResult({
      data: {
        content_box: { left: 100, top: 200, width: 1200, height: 1000 },
        margin_box: { left: -50, top: 120, width: 1496, height: 1200 },
        sheet_box: { left: -50, top: 120, width: 1496, height: 1200 },
        sheet_anchors: [across, down],
      },
    });
  }

  const FILLED_MARGINS = { left: 150, top: 80, right: 146, bottom: 120 };

  it('gives the page the step made where it recorded it, round the box it found', () => {
    expect(sheetOf(FOUND, BOX, MARGINS)).toEqual({ left: 70, top: 150, width: 380, height: 900 });
  });

  it('keeps the page at the margins the box was laid against when the box moves or grows', () => {
    // Across, the 50 pixels the narrower box frees fall in the middle; down, the box stays against the top margin
    expect(sheetOf(FOUND, { ...BOX, left: 120, top: 180, width: 250 }, MARGINS)).toEqual({
      left: 65,
      top: 130,
      width: 380,
      height: 900,
    });
  });

  it('keeps a centred box in the middle of a page it fills, when its right side is dragged in', () => {
    const narrower = { left: 100, top: 200, width: 1000, height: 1000 };

    expect(sheetOf(filled('center', 'start'), narrower, FILLED_MARGINS)).toEqual({
      left: -150,
      top: 120,
      width: 1496,
      height: 1200,
    });
  });

  it('keeps a box laid at the bottom against the bottom margin of a page it fills, when its foot is dragged up', () => {
    const lower = { left: 100, top: 200, width: 1200, height: 800 };

    expect(sheetOf(filled('start', 'end'), lower, FILLED_MARGINS)).toEqual({
      left: -50,
      top: -80,
      width: 1496,
      height: 1200,
    });
  });

  it('holds a widened margin on a page sized by its box, which grows round it', () => {
    const wider = { ...FILLED_MARGINS, left: 190 };

    expect(
      sheetOf(filled('start', 'start'), filled('start', 'start').contentBox ?? BOX, wider),
    ).toEqual({
      left: -90,
      top: 120,
      width: 1536,
      height: 1200,
    });
  });

  it('holds a widened margin on a larger page, which keeps its size and gives up the room', () => {
    // The page is 600 pixels wide and the box and its margins take 380, so a centred box has 110 on each side
    const larger = readResult({
      data: { ...FOUND_DATA, sheet_box: { left: -40, top: 150, width: 600, height: 900 } },
    });

    expect(sheetOf(larger, BOX, MARGINS)?.left).toBe(-40);
    expect(sheetOf(larger, BOX, { ...MARGINS, left: 70 })).toEqual({
      left: -60,
      top: 150,
      width: 600,
      height: 900,
    });
  });

  it('gives none for a version that recorded no page or no anchors, or no result', () => {
    const older = readResult({
      data: {
        content_box: BOX,
        margin_box: BOX,
        sheet_box: { left: 0, top: 0, width: 400, height: 600 },
      },
    });

    expect(sheetOf(older, BOX, MARGINS)).toBeNull();
    expect(sheetOf(null, BOX, MARGINS)).toBeNull();
  });
});

describe('sidePoint', () => {
  it('gives the middle of each side', () => {
    expect(sidePoint(BOX, 'left')).toEqual({ x: 100, y: 400 });
    expect(sidePoint(BOX, 'right')).toEqual({ x: 400, y: 400 });
    expect(sidePoint(BOX, 'top')).toEqual({ x: 250, y: 200 });
    expect(sidePoint(BOX, 'bottom')).toEqual({ x: 250, y: 600 });
  });
});

describe('marginAt', () => {
  it('measures a side dragged to a point from the same side of the box', () => {
    expect(marginAt(BOX, 'left', { x: 60, y: 400 })).toBe(40);
    expect(marginAt(BOX, 'right', { x: 460, y: 400 })).toBe(60);
    expect(marginAt(BOX, 'top', { x: 250, y: 120 })).toBe(80);
    expect(marginAt(BOX, 'bottom', { x: 250, y: 650 })).toBe(50);
  });

  it('keeps the border outside the box', () => {
    expect(marginAt(BOX, 'left', { x: 150, y: 400 })).toBe(0);
    expect(marginAt(BOX, 'bottom', { x: 250, y: 500 })).toBe(0);
  });
});

describe('settingOf', () => {
  it('turns a distance on the picture into millimetres of the page, to a tenth', () => {
    expect(settingOf(40, 4)).toBe(10);
    expect(settingOf(50, 11.811)).toBe(4.2);
  });
});

describe('withMargin and sameMargins', () => {
  const margins = { left: 30, top: 50, right: 50, bottom: 70 };

  it('changes one side and no other', () => {
    expect(withMargin(margins, 'top', 12)).toEqual({ ...margins, top: 12 });
  });

  it('compares margins to the pixel', () => {
    expect(sameMargins(margins, { ...margins, top: 50.3 })).toBe(true);
    expect(sameMargins(margins, { ...margins, top: 52 })).toBe(false);
  });
});

describe('contentBoxOf', () => {
  it('starts from the box the step found', () => {
    expect(contentBoxOf(FOUND, { width: 1000, height: 1500 })).toEqual(BOX);
  });

  it('starts from the picture less a free margin when the step found none', () => {
    expect(contentBoxOf(null, { width: 1000, height: 1500 })).toEqual({
      left: 100,
      top: 150,
      width: 800,
      height: 1200,
    });
  });
});
