import { LineHighlight } from '@/features/editors/LineHighlight';
import {
  proofTextOf,
  selectionKeyOf,
  shownLineOf,
  useSelectedLine,
} from '@/features/editors/proof';
import type { CanvasProps } from '@/features/editors/types';
import type { TextCorrectionsShape } from '@/features/processing/shapes';
import { textSizeOf } from '@/features/processing/text';
import { useInputText } from '@/features/processing/textQueries';

/**
 * The part of the editor of Proofreading on the canvas: the line being checked, lit up on the page, and a click on the
 * page that selects the line under the pointer. While no line is selected, or the one selected is gone, the first line that waits is the one shown.
 */

export function ProofCanvas({
  scene,
  shape,
  context,
}: CanvasProps<TextCorrectionsShape>): React.JSX.Element | null {
  const { version, text } = useInputText(context.bookId, context.made);
  const [stored, select] = useSelectedLine(selectionKeyOf(context));

  if (version === undefined || text.data === undefined) {
    return null;
  }

  const proof = proofTextOf(text.data, shape);
  return (
    <LineHighlight
      scene={scene}
      size={textSizeOf(version)}
      lines={text.data.lines}
      selected={shownLineOf(proof.lines, stored)}
      onSelect={select}
    />
  );
}
