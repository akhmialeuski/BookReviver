import { BrushPad, BrushStrokes } from '@/features/editors/BrushStrokes';
import { extendStroke, radiusOf, startStroke, useBrushPercent } from '@/features/editors/brush';
import { EditorLayer } from '@/features/editors/EditorLayer';
import { useSceneFrame } from '@/features/editors/scene';
import { useShapeEditing } from '@/features/editors/shapeEditing';
import type { CanvasProps } from '@/features/editors/types';
import type { BrushShape } from '@/features/processing/shapes';
import { MESSAGES } from '@/shared/messages';

/**
 * The brush over the page: a drag paints a stroke in translucent red, and the stroke is saved when the pointer is let go.
 *
 * The brush covers the whole page, so a drag on it paints and never pans, and the wheel still zooms. The strokes of the
 * page are drawn again from what was saved, so the brush goes on from where it was left.
 */

const labels = MESSAGES.editors.brush;

const STROKE_COLOR = 'rgba(220, 38, 38, 0.45)';

export function BrushCanvas({
  scene,
  shape,
  size,
  onChange,
  onCommit,
  onCommitLater,
}: CanvasProps<BrushShape>): React.JSX.Element {
  const frame = useSceneFrame(scene, size);
  const [percent] = useBrushPercent();
  // A stroke is a shape in motion until the pointer is let go, and one cut short by the canvas going away is saved
  const { latest, inMotion, change, release } = useShapeEditing(
    frame,
    shape,
    onChange,
    onCommit,
    onCommitLater,
  );

  return (
    <EditorLayer
      scene={scene}
      frame={frame}
      label={labels.name}
      value={{
        min: 0,
        max: shape.strokes.length,
        now: shape.strokes.length,
        text: labels.strokes(shape.strokes.length),
      }}
      data={{ strokes: String(shape.strokes.length), brush: String(percent) }}
    >
      <BrushPad
        frame={frame}
        onBegin={(at) =>
          change({
            strokes: [...latest.current.strokes, startStroke(at, radiusOf(percent, frame.size))],
          })
        }
        onMove={(at) => inMotion.current && change(extendStroke(latest.current, at))}
        onRelease={release}
      />
      <BrushStrokes strokes={shape.strokes} mapping={frame.mapping} colourOf={() => STROKE_COLOR} />
    </EditorLayer>
  );
}
