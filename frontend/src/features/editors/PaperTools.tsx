import type { KonvaEventObject } from 'konva/lib/Node';
import { Circle, Line, Rect } from 'react-konva';
import {
  BRUSH_MAX_PERCENT,
  BRUSH_MIN_PERCENT,
  BRUSH_STEP_PERCENT,
  extendStroke,
  radiusOf,
  startStroke,
  useBrushPercent,
} from '@/features/editors/brush';
import { clampToScan } from '@/features/editors/line';
import type { SceneFrame } from '@/features/editors/scene';
import type { ShapeEditing } from '@/features/editors/shapeEditing';
import { PICK_PAPER, useStepSettings } from '@/features/editors/stepSettings';
import { PaperAction, type RegionsShape } from '@/features/processing/shapes';
import { MESSAGES } from '@/shared/messages';
import { Button } from '@/shared/ui/button';
import { Slider } from '@/shared/ui/slider';

const labels = MESSAGES.editors.paper;
const brush = MESSAGES.editors.brush;
const modes = [
  [PICK_PAPER, labels.sample],
  [PaperAction.Protect, labels.protect],
  [PaperAction.Clean, labels.clear],
] as const;
const PROTECTED = 'rgba(22,163,74,0.45)';
const CLEARED = 'rgba(220,38,38,0.45)';
const DIAMETER = 2;
const MARKER_RADIUS = 7;
const MARKER_WIDTH = 2;

interface Props {
  shape: RegionsShape;
  commit: (next: RegionsShape) => void;
}

export function PaperPanel({ shape, commit }: Props) {
  const settings = useStepSettings();
  const [percent, setPercent] = useBrushPercent();
  const paper = settings?.paper;
  if (!paper) return null;
  const marks = shape.paperMarks ?? [];
  const point = shape.paperPoint;
  return (
    <div className="grid gap-2 border-b pb-2 text-sm" data-testid="paper-tools">
      <div className="flex flex-wrap gap-1">
        {modes.map(([mode, label]) => (
          <Button
            key={mode}
            size="sm"
            variant={paper.active === mode ? 'default' : 'outline'}
            aria-pressed={paper.active === mode}
            onClick={() => paper.select(paper.active === mode ? null : mode)}
          >
            {label}
          </Button>
        ))}
      </div>
      {paper.active === PICK_PAPER ? (
        <p>{labels.hint}</p>
      ) : (
        paper.active && (
          <>
            <p>{labels.paint}</p>
            <Slider
              min={BRUSH_MIN_PERCENT}
              max={BRUSH_MAX_PERCENT}
              step={BRUSH_STEP_PERCENT}
              value={[percent]}
              thumbLabel={brush.size}
              onValueChange={([next]) => next !== undefined && setPercent(next)}
            />
            <span>{brush.sizeValue(percent)}</span>
          </>
        )
      )}
      {point && (
        <>
          <span data-testid="paper-sample">
            {labels.sampled(Math.floor(point.x), Math.floor(point.y))}
          </span>
          <Button
            size="sm"
            variant="outline"
            disabled={settings.busy}
            onClick={() => {
              const next = { ...shape };
              delete next.paperPoint;
              commit(next);
            }}
          >
            {labels.reset}
          </Button>
        </>
      )}
      {marks.length > 0 && (
        <Button
          size="sm"
          variant="outline"
          disabled={settings.busy}
          onClick={() => commit({ ...shape, paperMarks: marks.slice(0, -1) })}
        >
          {labels.undo} ({marks.length})
        </Button>
      )}
    </div>
  );
}

export function PaperLayer({
  frame,
  shape,
  editing,
  commit,
}: Props & { frame: SceneFrame; editing: ShapeEditing<RegionsShape> }) {
  const settings = useStepSettings();
  const [percent] = useBrushPercent();
  const paper = settings?.paper;
  if (!paper) return null;
  const { mapping } = frame;
  const pointer = (e: KonvaEventObject<PointerEvent>) => {
    const position = e.target.getStage()?.getPointerPosition();
    if (!position) return null;
    const p = mapping.toImage(position);
    return clampToScan(p, frame.size);
  };
  const begin = (event: KonvaEventObject<PointerEvent>) => {
    const at = pointer(event);
    const mode = paper.active;
    if (!at || !mode || settings.busy) return;
    const current = editing.latest.current;
    if (mode === PICK_PAPER) {
      paper.select(null);
      commit({ ...current, paperPoint: at });
      return;
    }
    const stroke = startStroke(at, radiusOf(percent, frame.size));
    editing.change({
      ...current,
      paperMarks: [...(current.paperMarks ?? []), { ...stroke, mode }],
    });
  };
  const move = (event: KonvaEventObject<PointerEvent>) => {
    if (!editing.inMotion.current) return;
    const at = pointer(event);
    const current = editing.latest.current;
    const marks = current.paperMarks ?? [];
    const last = marks.at(-1);
    if (!at || !last) return;
    const stroke = extendStroke({ strokes: [last] }, at).strokes[0];
    if (stroke)
      editing.change({
        ...current,
        paperMarks: [...marks.slice(0, -1), { ...stroke, mode: last.mode }],
      });
  };
  return (
    <>
      {paper.active && (
        <Rect
          width={frame.stage.width}
          height={frame.stage.height}
          fill="transparent"
          onPointerDown={begin}
          onPointerMove={move}
          onPointerUp={editing.release}
          onPointerLeave={editing.release}
        />
      )}
      {shape.paperMarks?.map(({ points, radius, mode }, index) => {
        const [first] = points;
        if (!first) return null;
        const color = mode === PaperAction.Protect ? PROTECTED : CLEARED;
        const r = radius * mapping.pixelLength();
        const id = `paper-stroke-${index}`;
        return points.length === 1 ? (
          <Circle key={id} {...mapping.toScreen(first)} radius={r} fill={color} listening={false} />
        ) : (
          <Line
            key={id}
            points={points.flatMap((point) => {
              const p = mapping.toScreen(point);
              return [p.x, p.y];
            })}
            stroke={color}
            strokeWidth={r * DIAMETER}
            lineCap="round"
            lineJoin="round"
            listening={false}
          />
        );
      })}
      {shape.paperPoint && (
        <Circle
          {...mapping.toScreen(shape.paperPoint)}
          radius={MARKER_RADIUS}
          stroke="black"
          strokeWidth={MARKER_WIDTH}
          listening={false}
        />
      )}
    </>
  );
}
