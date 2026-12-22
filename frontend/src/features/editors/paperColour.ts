import OpenSeadragon from 'openseadragon';
import type { Point, Size } from '@/features/processing/shapes';

/**
 * The pipette of the paper tools: it reads the colour of one pixel of the picture the editor shows and pins it on the
 * open page as the settings of a sampled paper, so the page keeps that colour whatever later moves its pixels.
 *
 * The pixel is read from the tile of the finest level that holds it, which is the picture the reader looked at when
 * picking, and drawn alone on a canvas of one pixel.
 */

/** The setting that says what paper the page is given. */
export const PAPER_SURFACE = 'surface';

/** The value of the surface that gives the page the colour of the setting below. */
export const PICKED_SURFACE = 'sample';

/** The setting the picked colour is written to. */
export const PAPER_COLOUR = 'colour';

/** The settings the pipette pins on the page, which taking the colour of the recipe back clears. */
export const PICKED_FIELDS = [PAPER_SURFACE, PAPER_COLOUR] as const;

// The centre of a pixel, which no edge of a tile passes through
const HALF_PIXEL = 0.5;
const HEX_RADIX = 16;
const HEX_DIGITS = 2;
const CHANNELS = 3;

/** Where one pixel of a picture is stored: the address of the tile that holds it and its place in that tile. */
export interface TilePixel {
  url: string;
  x: number;
  y: number;
}

/**
 * Find the pixel under a point of an edit in the tile of the finest level of a picture.
 *
 * @param source The tiles of the picture.
 * @param at The point, in the pixels the edit is kept in.
 * @param size The size of the picture in the pixels the edit is kept in.
 * @returns The address of the tile and the column and row of the pixel in it.
 */
export function tilePixelOf(source: OpenSeadragon.TileSource, at: Point, size: Size): TilePixel {
  const level = source.maxLevel;
  const scale = source.getLevelScale(level);
  const width = source.dimensions.x * scale;
  const height = source.dimensions.y * scale;

  const ratio = width / size.width;
  const column = Math.max(0, Math.min(Math.floor(at.x * ratio), Math.ceil(width) - 1));
  const row = Math.max(0, Math.min(Math.floor(at.y * ratio), Math.ceil(height) - 1));

  // A tile source measures both axes in shares of the width of the picture
  const centre = new OpenSeadragon.Point((column + HALF_PIXEL) / width, (row + HALF_PIXEL) / width);
  const tile = source.getTileAtPoint(level, centre);
  const bounds = source.getTileBounds(level, tile.x, tile.y);
  const url = source.getTileUrl(level, tile.x, tile.y);

  return {
    url: typeof url === 'function' ? url() : url,
    x: column - Math.round(bounds.x * width),
    y: row - Math.round(bounds.y * width),
  };
}

/**
 * Write the red, green and blue of a pixel as a colour of the settings.
 *
 * @param data The channels of the pixel, red first.
 * @returns The colour as `#rrggbb`.
 */
export function hexOf(data: ArrayLike<number>): string {
  const channels = Array.from({ length: CHANNELS }, (_, index) => data[index] ?? 0);
  return `#${channels.map((value) => value.toString(HEX_RADIX).padStart(HEX_DIGITS, '0')).join('')}`;
}

/**
 * Read the colour of the pixel of the picture under a point of an edit.
 *
 * @param image The picture the editor shows.
 * @param at The point, in the pixels the edit is kept in.
 * @param size The size of the picture in the pixels the edit is kept in.
 * @returns The colour as `#rrggbb`, or a rejection when the tile cannot be loaded or drawn.
 */
export async function colourAt(
  image: OpenSeadragon.TiledImage,
  at: Point,
  size: Size,
): Promise<string> {
  const pixel = tilePixelOf(image.source, at, size);
  const picture = new Image();
  picture.src = pixel.url;
  await picture.decode();

  const canvas = document.createElement('canvas');
  canvas.width = 1;
  canvas.height = 1;
  const context = canvas.getContext('2d', { willReadFrequently: true });
  if (context === null) {
    throw new Error(pixel.url);
  }

  context.drawImage(picture, pixel.x, pixel.y, 1, 1, 0, 0, 1, 1);
  return hexOf(context.getImageData(0, 0, 1, 1).data);
}
