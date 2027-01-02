import { rectOf } from '@/features/editors/rect';
import {
  MARGIN_SIDES,
  type MarginSide,
  type PageResult,
  type SheetAnchor,
} from '@/features/processing/results';
import type { Point, RectShape, Size } from '@/features/processing/shapes';

/**
 * The arithmetic of the Margins editor: the box of the content, the border of the page grown from it by the margins, and how
 * a side of the border sets the margin of that side.
 *
 * Everything here is in the pixels of the picture the step reads. The margins of the page are set in millimetres of the
 * paper, so a distance on the picture is divided by the pixels of the picture in a millimetre, which the step recorded, to
 * be a setting. The step says which setting holds the margin of each side, since that depends on the side of the book.
 */

/** The distance of each side of the border from the box, in the pixels of the picture. */
export type Margins = Readonly<Record<MarginSide, number>>;

/**
 * Read the margins the step found, as the distance of the border it recorded from the box it recorded.
 *
 * @param result What the step found on the page.
 * @returns The margins, or null when the step did not record both boxes.
 */
export function marginsOf(result: PageResult | null): Margins | null {
  const box = result?.contentBox ?? null;
  const border = result?.marginBox ?? null;
  if (box === null || border === null) {
    return null;
  }
  return {
    left: box.left - border.left,
    top: box.top - border.top,
    right: border.left + border.width - (box.left + box.width),
    bottom: border.top + border.height - (box.top + box.height),
  };
}

/** Grow the box by the margins, which is the border of the page. */
export function outerOf(box: RectShape, margins: Margins): RectShape {
  return {
    left: box.left - margins.left,
    top: box.top - margins.top,
    width: box.width + margins.left + margins.right,
    height: box.height + margins.top + margins.bottom,
  };
}

/** Where a box stands along one axis: the start of it and its length. */
interface Span {
  start: number;
  length: number;
}

/**
 * Give where the page stands along one axis round the box and its margins, at the place the alignment laid the box.
 *
 * The page is at least as long as the box and its two margins, and the room left over lies after the box, on both sides
 * of it, or before it, as the box was laid against the margin at the start, in the middle or against the one at the end.
 */
function sheetAlong(
  anchor: SheetAnchor,
  sheetLength: number,
  box: Span,
  before: number,
  after: number,
): Span {
  const taken = before + box.length + after;
  const length = Math.max(sheetLength, taken);
  const free = length - taken;
  const lead = { start: 0, center: free / 2, end: free }[anchor];
  return { start: box.start - before - lead, length };
}

/**
 * Give the page of the book the step made round the box and the margins as they are now, so it follows a box that is
 * moved or resized, and a margin that is dragged, until the step runs again.
 *
 * @param result What the step found on the page.
 * @param box The box as it is now, moved or not.
 * @param margins The margins the border is drawn with, dragged or not.
 * @returns The page, or null when the step did not record it and where it laid the box.
 */
export function sheetOf(
  result: PageResult | null,
  box: RectShape,
  margins: Margins,
): RectShape | null {
  const sheet = result?.sheetBox ?? null;
  const anchors = result?.sheetAnchors ?? null;
  if (sheet === null || anchors === null) {
    return null;
  }

  const across = sheetAlong(
    anchors.across,
    sheet.width,
    { start: box.left, length: box.width },
    margins.left,
    margins.right,
  );
  const down = sheetAlong(
    anchors.down,
    sheet.height,
    { start: box.top, length: box.height },
    margins.top,
    margins.bottom,
  );

  return { left: across.start, top: down.start, width: across.length, height: down.length };
}

/** Give the place of the middle of a side of a rectangle. */
export function sidePoint(rect: RectShape, side: MarginSide): Point {
  switch (side) {
    case 'left':
      return { x: rect.left, y: rect.top + rect.height / 2 };
    case 'right':
      return { x: rect.left + rect.width, y: rect.top + rect.height / 2 };
    case 'top':
      return { x: rect.left + rect.width / 2, y: rect.top };
    case 'bottom':
      return { x: rect.left + rect.width / 2, y: rect.top + rect.height };
  }
}

/**
 * Give the margin a side has when it is dragged to a point: the distance of the point from that side of the box, which is
 * never less than none, since the border stays outside the box.
 */
export function marginAt(box: RectShape, side: MarginSide, to: Point): number {
  switch (side) {
    case 'left':
      return Math.max(box.left - to.x, 0);
    case 'right':
      return Math.max(to.x - (box.left + box.width), 0);
    case 'top':
      return Math.max(box.top - to.y, 0);
    case 'bottom':
      return Math.max(to.y - (box.top + box.height), 0);
  }
}

/** Digits of a millimetre a margin is kept to, which is as fine as the form of the step takes it. */
const MILLIMETRE_DIGITS = 1;

/**
 * Turn a margin on the picture into the setting of the page, in millimetres, to a tenth.
 *
 * @param margin The distance on the picture the step read, in its pixels.
 * @param pixelsPerMm The pixels of that picture in a millimetre of the margins, which the step recorded.
 */
export function settingOf(margin: number, pixelsPerMm: number): number {
  return Number((margin / pixelsPerMm).toFixed(MILLIMETRE_DIGITS));
}

/** Give the margins of the sides a drag has moved over the ones the step found. */
export function withMargin(margins: Margins, side: MarginSide, value: number): Margins {
  return { ...margins, [side]: value };
}

/** Tell whether the margins of two borders are the same, to the pixel. */
export function sameMargins(a: Margins, b: Margins): boolean {
  return MARGIN_SIDES.every((side) => Math.round(a[side]) === Math.round(b[side]));
}

/**
 * Give the box to start the editor from: the box the step found, else the picture less a free margin.
 *
 * @param result What the step found on the page, or null when it has not run.
 * @param size The size of the picture the step reads.
 */
export function contentBoxOf(result: PageResult | null, size: Size | null): RectShape {
  return result?.contentBox ?? rectOf(null, size);
}
