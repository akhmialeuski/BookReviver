import { EraserIcon } from 'lucide-react';
import { BrushSize } from '@/features/editors/BrushStrokes';
import type { PanelProps } from '@/features/editors/types';
import type { BrushShape } from '@/features/processing/shapes';
import { MESSAGES } from '@/shared/messages';
import { Button } from '@/shared/ui/button';

/**
 * The part of the brush editor in the panel: the size of the brush, and the button that takes every stroke back.
 */

const labels = MESSAGES.editors.brush;

export function BrushPanel({ shape, onCommit }: PanelProps<BrushShape>): React.JSX.Element {
  return (
    <div className="grid basis-full gap-2" data-testid="brush-panel">
      <BrushSize />
      <Button
        variant="outline"
        size="sm"
        className="justify-self-start"
        disabled={shape.strokes.length === 0}
        data-testid="brush-clear"
        onClick={() => onCommit({ strokes: [] })}
      >
        <EraserIcon />
        {labels.clear}
      </Button>
    </div>
  );
}
