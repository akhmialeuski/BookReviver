import { INPUT_EDITOR } from '@/features/editors/inputEditor';
import { ProofCanvas } from '@/features/editors/ProofCanvas';
import { ProofPanel } from '@/features/editors/ProofPanel';
import type { EditorDefinition } from '@/features/editors/types';
import {
  readTextCorrections,
  type TextCorrectionsShape,
  writeTextCorrections,
} from '@/features/processing/shapes';
import { MESSAGES } from '@/shared/messages';

/**
 * The editor of Proofreading: the text a person gives the lines of a page, over the text the step reads and the page
 * it was read on.
 *
 * It is open whenever its stage is, since checking the lines is the work of the stage, and it is offered once the step
 * has run on the page, since the lines are those of the text the step read. The edit holds only the lines a person
 * corrected or confirmed, so a line nobody touched keeps the text it was read as. The edit is about the lines of one
 * page, so it is never carried over to other pages.
 */

export const proofEditor: EditorDefinition<TextCorrectionsShape> = {
  ...INPUT_EDITOR,
  alwaysOn: true,
  // A correction names a line of one page by its text, which another page does not print
  carries: false,
  fallback: () => ({ corrections: [] }),
  read: readTextCorrections,
  write: writeTextCorrections,
  describe: ({ corrections }) => MESSAGES.processing.timeline.hand.proof(corrections.length),
  Canvas: ProofCanvas,
  Panel: ProofPanel,
};
