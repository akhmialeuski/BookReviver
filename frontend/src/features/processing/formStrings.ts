import { englishStringTranslator, TranslatableString } from '@rjsf/utils';
import { MESSAGES } from '@/shared/messages';

/**
 * The words the forms of the settings of a step draw themselves, in the words of the interface.
 *
 * Both forms take them: the settings of the step and the editor of a value for part of the pages.
 */

const LIST = MESSAGES.processing.steps.list;

/** The words a form draws round a setting that is a list. */
const LIST_STRINGS: Partial<Record<TranslatableString, string>> = {
  [TranslatableString.AddItemButton]: LIST.add,
  [TranslatableString.RemoveButton]: LIST.remove,
  [TranslatableString.MoveUpButton]: LIST.moveUp,
  [TranslatableString.MoveDownButton]: LIST.moveDown,
};

/**
 * Give a word a form draws itself, from the messages of the interface where it has one.
 *
 * @param string - The word the form asks for.
 * @param params - The values the word is filled with.
 * @returns The word to draw.
 */
export function formString(string: TranslatableString, params?: string[]): string {
  return LIST_STRINGS[string] ?? englishStringTranslator(string, params);
}
