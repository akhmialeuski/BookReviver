import type OpenSeadragon from 'openseadragon';
import { BrushPad, BrushSize, BrushStrokes } from '@/features/editors/BrushStrokes';
import { extendStroke, radiusOf, startStroke, useBrushPercent } from '@/features/editors/brush';
import {
  colourAt,
  PAPER_COLOUR,
  PAPER_SURFACE,
  PICKED_FIELDS,
  PICKED_SURFACE,
} from '@/features/editors/paperColour';
import type { SceneFrame } from '@/features/editors/scene';
import type { ShapeEditing } from '@/features/editors/shapeEditing';
import { PICK_PAPER, useStepSettings } from '@/features/editors/stepSettings';
import { PaperAction, type Point, type RegionsShape } from '@/features/processing/shapes';
import { MESSAGES } from '@/shared/messages';
import { Button } from '@/shared/ui/button';

/**
 * The paper tools of a step whose spec offers them, drawn beside the picture zones of the regions editor: the pipette
 * that pins the colour of the paper on the open page, and the brushes that protect ink or clean a stain under a stroke.
 *
 * The panel chooses the tool and the layer works with it, both reading it from the step settings, which keep it for one
 * page only, so a tool chosen on one page never paints another. The pipette writes settings of the page at once, and a
 * brush writes its stroke into the edit of the page when the pointer is let go, so a stroke is kept and undone with the
 * zones.
 */

const labels = MESSAGES.editors.paper;
const tools = [
  [PICK_PAPER, labels.sample],
  [PaperAction.Protect, labels.protect],
  [PaperAction.Clean, labels.clear],
] as const;
const PROTECTED = 'rgba(22, 163, 74, 0.45)';
const CLEARED = 'rgba(220, 38, 38, 0.45)';

/**
 * The buttons of the paper tools, the size of the brush, the colour the open page has picked and the buttons that take
 * the colour and the last stroke back.
 *
 * @param shape The regions of the open page.
 * @param commit Save the regions of the open page.
 */
export function PaperPanel({
  shape,
  commit,
}: {
  shape: RegionsShape;
  commit: (next: RegionsShape) => void;
}): React.JSX.Element | null {
  const settings = useStepSettings();
  const paper = settings?.paper;
  if (!settings || !paper) return null;

  const marks = shape.paperMarks ?? [];
  const pinned = PICKED_FIELDS.filter((name) => name in settings.own);
  const colour = settings.own[PAPER_COLOUR];
  const sampled = settings.values[PAPER_SURFACE] === PICKED_SURFACE;
  const brushing = paper.active !== null && paper.active !== PICK_PAPER;

  return (
    <div className="grid gap-2 border-b pb-2 text-sm" data-testid="paper-tools">
      <div className="flex flex-wrap gap-1">
        {tools.map(([tool, label]) => (
          <Button
            key={tool}
            size="sm"
            variant={paper.active === tool ? 'default' : 'outline'}
            aria-pressed={paper.active === tool}
            onClick={() => paper.select(paper.active === tool ? null : tool)}
          >
            {label}
          </Button>
        ))}
      </div>

      {paper.active === PICK_PAPER && <p>{labels.hint}</p>}
      {brushing && (
        <>
          <p>{labels.paint}</p>
          <BrushSize />
        </>
      )}
      {paper.failed && <p role="alert">{labels.pickFailed}</p>}

      {sampled && typeof colour === 'string' && (
        <span data-testid="paper-sample">{labels.sampled(colour)}</span>
      )}
      {pinned.length > 0 && (
        <Button
          size="sm"
          variant="outline"
          disabled={settings.busy}
          onClick={() => settings.clear(pinned)}
        >
          {labels.reset}
        </Button>
      )}
      {marks.length > 0 && (
        <Button
          size="sm"
          variant="outline"
          disabled={settings.busy}
          onClick={() => commit({ ...shape, paperMarks: marks.slice(0, -1) })}
        >
          {labels.undo(marks.length)}
        </Button>
      )}
    </div>
  );
}

/**
 * The paper tools over the page: the strokes of the page, and the pad the chosen tool works on.
 *
 * @param frame The scene the tools work over.
 * @param image The picture the editor shows, which the pipette reads.
 * @param shape The regions of the open page.
 * @param editing The shape of the editor while a stroke is drawn.
 */
export function PaperLayer({
  frame,
  image,
  shape,
  editing,
}: {
  frame: SceneFrame;
  image: OpenSeadragon.TiledImage;
  shape: RegionsShape;
  editing: ShapeEditing<RegionsShape>;
}): React.JSX.Element | null {
  const settings = useStepSettings();
  const [percent] = useBrushPercent();
  const paper = settings?.paper;
  if (!settings || !paper) return null;

  const begin = (at: Point): void => {
    const tool = paper.active;
    if (tool === null || settings.busy) return;

    if (tool === PICK_PAPER) {
      paper.select(null);
      // The colour goes first, so a write that fails never leaves a sampled paper without its colour
      colourAt(image, at, frame.size).then(
        (colour) => settings.set({ [PAPER_COLOUR]: colour, [PAPER_SURFACE]: PICKED_SURFACE }),
        paper.fail,
      );
      return;
    }

    const current = editing.latest.current;
    const stroke = startStroke(at, radiusOf(percent, frame.size));
    editing.change({
      ...current,
      paperMarks: [...(current.paperMarks ?? []), { ...stroke, mode: tool }],
    });
  };

  const move = (at: Point): void => {
    if (!editing.inMotion.current) return;

    const current = editing.latest.current;
    const marks = current.paperMarks ?? [];
    const last = marks.at(-1);
    if (last === undefined) return;

    const stroke = extendStroke({ strokes: [last] }, at).strokes[0];
    if (stroke !== undefined) {
      editing.change({
        ...current,
        paperMarks: [...marks.slice(0, -1), { ...stroke, mode: last.mode }],
      });
    }
  };

  const marks = shape.paperMarks ?? [];
  return (
    <>
      {paper.active !== null && (
        <BrushPad frame={frame} onBegin={begin} onMove={move} onRelease={editing.release} />
      )}
      <BrushStrokes
        strokes={marks}
        mapping={frame.mapping}
        colourOf={(index) => (marks[index]?.mode === PaperAction.Protect ? PROTECTED : CLEARED)}
      />
    </>
  );
}
