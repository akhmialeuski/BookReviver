import { contentBoxOf } from '@/features/editors/contentBox';
import { INPUT_EDITOR } from '@/features/editors/inputEditor';
import { MarginsCanvas } from '@/features/editors/MarginsCanvas';
import { MarginsPanel } from '@/features/editors/MarginsPanel';
import { rectEditor } from '@/features/editors/rectEditor';
import type { EditorDefinition } from '@/features/editors/types';
import {
  type ContentBoxShape,
  readContentBox,
  writeContentBox,
} from '@/features/processing/shapes';

/**
 * The editor of the Margins step: the box of the content of the page, which is the edit, and the border of the page grown
 * from it by the margins, whose sides set the margins of the page.
 *
 * It lies on the picture the step reads, in its pixels, and starts from the box the step found, which the server works out
 * for a page that has not been run too. The alignment of the box on the page is chosen in the panel. Round both stands the
 * page of the book as the step made it, which is larger than the border on a short page of a book of one page size. The
 * border and the page may lie beyond the picture, so the canvas is fitted to hold the picture and both of them.
 */

export const marginsEditor: EditorDefinition<ContentBoxShape> = {
  ...INPUT_EDITOR,
  // The border and the page are wider than the picture when the margins are, so the canvas is fitted to hold them. The
  // page the step made always holds its border, which is the reach of an older version that recorded no page
  reach: ({ result }) => result?.sheetBox ?? result?.marginBox ?? null,
  fallback: ({ size, result }) => contentBoxOf(result, size),
  read: readContentBox,
  write: writeContentBox,
  // The box has the four numbers of a frame, and the history words it the same way
  describe: rectEditor.describe,
  Canvas: MarginsCanvas,
  Panel: MarginsPanel,
};
