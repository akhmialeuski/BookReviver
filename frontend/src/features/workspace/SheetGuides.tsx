import type { PageVersionSchema } from '@/api';
import { FIGURE_STYLE } from '@/features/editors/figure';
import { handlePoint, RectHandle } from '@/features/editors/rect';
import { type EditorScene, useSceneFrame } from '@/features/editors/scene';
import { type RectShape, readRect, recordOf } from '@/features/processing/shapes';

const CORNERS = [
  RectHandle.TopLeft,
  RectHandle.TopRight,
  RectHandle.BottomRight,
  RectHandle.BottomLeft,
];
const STYLE = FIGURE_STYLE.found;

/** Project each corner separately so a rotated page keeps its own axes while the grid stays level. */
function Outlines({
  scene,
  sheet,
  block,
}: {
  scene: EditorScene;
  sheet: RectShape;
  block: RectShape;
}) {
  const { mapping, stage } = useSceneFrame(scene, sheet);
  const polygon = (box: RectShape) =>
    CORNERS.map((corner) => {
      const { x, y } = mapping.toScreen(handlePoint(box, corner));
      return [x, y].join(',');
    }).join(' ');
  return (
    <svg
      aria-hidden="true"
      data-testid="sheet-guides"
      className="pointer-events-none absolute inset-0 z-10"
      width={stage.width}
      height={stage.height}
      fill="none"
      stroke={STYLE.stroke}
      strokeWidth={STYLE.lineWidth}
    >
      <polygon data-testid="sheet-outline" points={polygon(sheet)} />
      <polygon data-testid="block-outline" points={polygon(block)} />
    </svg>
  );
}

/** Read the reserved frame from the displayed version, including any output DPI conversion. */
export function SheetGuides({
  scene,
  version,
}: {
  scene: EditorScene;
  version: PageVersionSchema;
}) {
  const { data } = version;
  const sheet = readRect({ left: 0, top: 0, width: data.width_px, height: data.height_px });
  const block = readRect(recordOf(data.content_frame));
  return sheet && block ? <Outlines scene={scene} sheet={sheet} block={block} /> : null;
}
