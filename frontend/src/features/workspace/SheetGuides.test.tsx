import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import type { PageVersionSchema } from '@/api';
import type { EditorScene } from '@/features/editors/scene';
import { sourceOfResult } from '@/features/processing/compare';
import { version } from '@/features/processing/fixtures';
import { guideVersionOf, SheetGuides } from '@/features/workspace/SheetGuides';

/**
 * The guides draw the sheet a page was given and the block reserved for its text over the picture on the canvas, each
 * corner projected on its own, and nothing for a version that records no frame. They stand on the version whose picture
 * the canvas shows, and only while the compare is off.
 */

// A sheet of 100 by 120 pixels with a block inset 10 pixels on each side
const SHEET = { width_px: 100, height_px: 120 };
const FRAME = { left: 10, top: 10, width: 80, height: 100 };
// The viewer draws the picture at twice its size
const ZOOM = 2;

/**
 * A scene whose picture has the given size and is drawn at {@link ZOOM}.
 *
 * @param width Width of the picture in its own pixels.
 * @param height Height of the picture in its own pixels.
 */
function sceneOf(width: number, height: number): EditorScene {
  const viewer = {
    addHandler: () => undefined,
    removeHandler: () => undefined,
    isDestroyed: () => false,
    viewport: { getContainerSize: () => ({ x: 800, y: 600 }), getRotation: () => 0 },
  };
  const image = {
    getContentSize: () => ({ x: width, y: height }),
    imageToViewerElementCoordinates: (point: { x: number; y: number }) => ({
      x: point.x * ZOOM,
      y: point.y * ZOOM,
    }),
  };
  return { viewer, image } as unknown as EditorScene;
}

function framed(id: string, contentFrame: object | null = FRAME): PageVersionSchema {
  return version(id, { data: { ...SHEET, content_frame: contentFrame } });
}

describe('SheetGuides', () => {
  let container: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    container = document.createElement('div');
    document.body.append(container);
    root = createRoot(container);
  });

  afterEach(() => {
    act(() => root.unmount());
    container.remove();
  });

  const points = (testId: string): string | null =>
    container.querySelector(`[data-testid="${testId}"]`)?.getAttribute('points') ?? null;

  it('draws the sheet and the block at the corners the scene maps them to', () => {
    act(() => root.render(<SheetGuides scene={sceneOf(100, 120)} version={framed('a')} />));

    expect(points('sheet-outline')).toBe('0,0 200,0 200,240 0,240');
    expect(points('block-outline')).toBe('20,20 180,20 180,220 20,220');
  });

  it('follows the width and the height of the version on a picture of another size', () => {
    act(() => root.render(<SheetGuides scene={sceneOf(50, 60)} version={framed('a')} />));

    expect(points('sheet-outline')).toBe('0,0 100,0 100,120 0,120');
    expect(points('block-outline')).toBe('10,10 90,10 90,110 10,110');
  });

  it('draws nothing for a version that records no frame', () => {
    act(() => root.render(<SheetGuides scene={sceneOf(100, 120)} version={framed('a', null)} />));

    expect(container.querySelector('[data-testid="sheet-guides"]')).toBeNull();
  });
});

describe('guideVersionOf', () => {
  const step = framed('step');
  const result = framed('result');

  it('finds the version whose picture the canvas shows', () => {
    expect(guideVersionOf(true, sourceOfResult(result), [null, step, result])).toBe(result);
  });

  it('stays off while the compare is on or the grid is off', () => {
    expect(guideVersionOf(false, sourceOfResult(result), [step, result])).toBeUndefined();
  });

  it('finds nothing when no version draws the picture', () => {
    expect(guideVersionOf(true, null, [step, result])).toBeUndefined();
  });
});
