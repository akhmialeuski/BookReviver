import type { KonvaEventObject } from 'konva/lib/Node';
import { Circle, Line, Rect } from 'react-konva';
import {
  BRUSH_MAX_PERCENT,
  BRUSH_MIN_PERCENT,
  BRUSH_STEP_PERCENT,
  useBrushPercent,
} from '@/features/editors/brush';
import { clampToScan } from '@/features/editors/line';
import type { SceneMapping } from '@/features/editors/mapping';
import type { SceneFrame } from '@/features/editors/scene';
import type { Point, StrokeShape } from '@/features/processing/shapes';
import { MESSAGES } from '@/shared/messages';
import { Slider } from '@/shared/ui/slider';

/**
 * The parts every brush of the editors shares: the pad a drag paints on, the strokes drawn over the page and the slider
 * of the size of the brush. The eraser and the paper tools differ only in the colour each stroke is drawn in.
 */

const labels = MESSAGES.editors.brush;

const HIT_COLOR = 'transparent';
const DIAMETER = 2;

/**
 * Catch the pointer over the whole stage and hand on the point of the page under it.
 *
 * @param frame The scene the brush paints over.
 * @param onBegin Called with the point where the pointer went down.
 * @param onMove Called with each point the pointer moves to.
 * @param onRelease Called when the pointer is let go or leaves the stage.
 */
export function BrushPad({
  frame,
  onBegin,
  onMove,
  onRelease,
}: {
  frame: SceneFrame;
  onBegin: (at: Point) => void;
  onMove: (at: Point) => void;
  onRelease: () => void;
}): React.JSX.Element {
  const pointerAt = (event: KonvaEventObject<PointerEvent>): Point | null => {
    const place = event.target.getStage()?.getPointerPosition();
    return place === null || place === undefined
      ? null
      : clampToScan(frame.mapping.toImage(place), frame.size);
  };

  return (
    <Rect
      x={0}
      y={0}
      width={frame.stage.width}
      height={frame.stage.height}
      fill={HIT_COLOR}
      onPointerDown={(event) => {
        const at = pointerAt(event);
        if (at !== null) onBegin(at);
      }}
      onPointerMove={(event) => {
        const at = pointerAt(event);
        if (at !== null) onMove(at);
      }}
      onPointerUp={onRelease}
      onPointerLeave={onRelease}
    />
  );
}

/**
 * Draw strokes of a brush over the page: a dot for a click and a line with round ends for a drag.
 *
 * @param strokes The strokes in the order they were drawn, in image pixels.
 * @param mapping How image pixels map to the stage.
 * @param colourOf The colour of the stroke at a place in the list.
 */
export function BrushStrokes({
  strokes,
  mapping,
  colourOf,
}: {
  strokes: readonly StrokeShape[];
  mapping: SceneMapping;
  colourOf: (index: number) => string;
}): React.JSX.Element {
  const pixel = mapping.pixelLength();
  const flat = (points: readonly Point[]): number[] =>
    points.flatMap((point) => {
      const at = mapping.toScreen(point);
      return [at.x, at.y];
    });

  return (
    <>
      {strokes.map((stroke, index) => {
        const [first] = stroke.points;
        if (first === undefined) {
          return null;
        }

        const id = `stroke-${index}`;
        const colour = colourOf(index);

        return stroke.points.length === 1 ? (
          <Circle
            key={id}
            {...mapping.toScreen(first)}
            radius={stroke.radius * pixel}
            fill={colour}
            listening={false}
          />
        ) : (
          <Line
            key={id}
            points={flat(stroke.points)}
            stroke={colour}
            strokeWidth={stroke.radius * DIAMETER * pixel}
            lineCap="round"
            lineJoin="round"
            listening={false}
          />
        );
      })}
    </>
  );
}

/** The slider of the size of the brush, which every brush of the session shares. */
export function BrushSize(): React.JSX.Element {
  const [percent, setPercent] = useBrushPercent();

  return (
    <div className="grid gap-1 text-sm">
      <span className="font-medium">{labels.size}</span>
      <div className="flex items-center gap-3">
        <Slider
          min={BRUSH_MIN_PERCENT}
          max={BRUSH_MAX_PERCENT}
          step={BRUSH_STEP_PERCENT}
          value={[percent]}
          thumbLabel={labels.size}
          onValueChange={([next]) => next !== undefined && setPercent(next)}
        />
        <span className="w-44 shrink-0 text-muted-foreground" data-testid="brush-size">
          {labels.sizeValue(percent)}
        </span>
      </div>
    </div>
  );
}
