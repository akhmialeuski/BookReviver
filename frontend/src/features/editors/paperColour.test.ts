// @vitest-environment jsdom
import OpenSeadragon from 'openseadragon';
import { describe, expect, it } from 'vitest';
import { hexOf, tilePixelOf } from '@/features/editors/paperColour';

/** Where the pipette of the paper tools reads a pixel, checked against a real tile source of OpenSeadragon. */

const PICTURE = { width: 1000, height: 1500 };
const TILE = 256;
const PREVIEW = 2;

function tiles(): OpenSeadragon.TileSource {
  const source = new OpenSeadragon.TileSource({
    width: PICTURE.width,
    height: PICTURE.height,
    tileSize: TILE,
    tileOverlap: 0,
  });
  source.getTileUrl = (level, x, y) => `/tiles/${level}/${x}/${y}`;
  return source;
}

describe('tilePixelOf', () => {
  it('finds the pixel in the tile of the finest level', () => {
    const source = tiles();

    expect(tilePixelOf(source, { x: 600.7, y: 300.2 }, PICTURE)).toEqual({
      url: `/tiles/${source.maxLevel}/2/1`,
      x: 600 - 2 * TILE,
      y: 300 - TILE,
    });
  });

  it('reads an edit kept in pixels of another size', () => {
    const edit = { width: PICTURE.width * PREVIEW, height: PICTURE.height * PREVIEW };

    expect(tilePixelOf(tiles(), { x: 600 * PREVIEW, y: 300 * PREVIEW }, edit)).toEqual(
      tilePixelOf(tiles(), { x: 600, y: 300 }, PICTURE),
    );
  });

  it('keeps a point on the far edge on the last pixel', () => {
    const source = tiles();

    expect(tilePixelOf(source, { x: PICTURE.width, y: PICTURE.height }, PICTURE)).toEqual({
      url: `/tiles/${source.maxLevel}/3/5`,
      x: PICTURE.width - 1 - 3 * TILE,
      y: PICTURE.height - 1 - 5 * TILE,
    });
  });
});

describe('hexOf', () => {
  it('writes the red, green and blue of a pixel and leaves its alpha out', () => {
    expect(hexOf([255, 0, 16, 255])).toBe('#ff0010');
  });
});
