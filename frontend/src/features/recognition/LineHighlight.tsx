import type OpenSeadragon from 'openseadragon';
import { useEffect } from 'react';
import { SceneMapping } from '@/features/editors/mapping';
import { handlePoint, RectHandle } from '@/features/editors/rect';
import { type EditorScene, useSceneFrame } from '@/features/editors/scene';
import type { RectShape, Size } from '@/features/processing/shapes';
import { lineAt, type ReadLine } from '@/features/recognition/text';

/**
 * The line of the text that is selected, lit up on the page under it, and a click on the page that selects the line
 * under the pointer.
 *
 * The frame is drawn as a polygon of its four corners, each projected on its own, so it stays on its line when the view
 * is turned. The layer takes no pointer, so the page still pans and zooms under it, and a click is heard from the viewer:
 * a quick click, which is no drag, selects the line it falls on.
 */

const CORNERS = [
  RectHandle.TopLeft,
  RectHandle.TopRight,
  RectHandle.BottomRight,
  RectHandle.BottomLeft,
];

/** How the frame of the selected line looks: the primary colour of the app, filled faintly. */
const HIGHLIGHT_STYLE = {
  stroke: 'var(--color-primary)',
  fill: 'var(--color-primary)',
  fillOpacity: 0.12,
  lineWidth: 2,
} as const;

export function LineHighlight({
  scene,
  size,
  lines,
  selected,
  onSelect,
}: {
  scene: EditorScene;
  /** The size of the full image the frames of the lines are in, or null when they are in the picture's own pixels. */
  size: Size | null;
  lines: readonly ReadLine[];
  /** The place of the selected line, or null when none is. */
  selected: number | null;
  onSelect: (index: number) => void;
}): React.JSX.Element | null {
  const { mapping, stage } = useSceneFrame(scene, size);
  const { viewer, image } = scene;

  useEffect(() => {
    const clicked = (event: OpenSeadragon.CanvasClickEvent): void => {
      if (!event.quick) {
        return;
      }
      const content = image.getContentSize();
      const picture: Size = { width: content.x, height: content.y };
      const point = new SceneMapping(image, size ?? picture, picture).toImage(event.position);
      const index = lineAt(lines, point);
      if (index !== null) {
        onSelect(index);
      }
    };

    viewer.addHandler('canvas-click', clicked);

    return () => {
      if (!viewer.isDestroyed()) {
        viewer.removeHandler('canvas-click', clicked);
      }
    };
  }, [viewer, image, size, lines, onSelect]);

  const box = selected === null ? undefined : lines[selected]?.box;
  if (box === undefined) {
    return null;
  }
  const polygon = (rect: RectShape): string =>
    CORNERS.map((corner) => {
      const { x, y } = mapping.toScreen(handlePoint(rect, corner));
      return [x, y].join(',');
    }).join(' ');

  return (
    <svg
      aria-hidden="true"
      data-testid="line-highlight"
      className="pointer-events-none absolute inset-0 z-10"
      width={stage.width}
      height={stage.height}
    >
      <polygon
        data-testid="line-highlight-box"
        points={polygon(box)}
        stroke={HIGHLIGHT_STYLE.stroke}
        strokeWidth={HIGHLIGHT_STYLE.lineWidth}
        fill={HIGHLIGHT_STYLE.fill}
        fillOpacity={HIGHLIGHT_STYLE.fillOpacity}
      />
    </svg>
  );
}
