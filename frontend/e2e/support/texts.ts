/**
 * The texts of the interface that a scenario looks for come from `MESSAGES`, so a change of wording changes the
 * scenario with it and a scenario fails only when the behaviour changes.
 */

/**
 * The text that a table of `MESSAGES` holds for a key the server sends, such as the kind of a block or a method.
 *
 * The interface shows the key itself where the table has no text for it, but a scenario names a key the table holds,
 * so a missing one fails at once rather than looking for the key on the screen.
 */
export function textOf(texts: Readonly<Record<string, string>>, key: string): string {
  const text = texts[key];
  if (text === undefined) {
    throw new Error(`MESSAGES has no text for ${key}`);
  }
  return text;
}

// A number and a text no scenario reaches, which stand in a message for a value the scenario cannot know
const ANY_NUMBER = 987_654_321;
const ANY_TEXT = '\u0000any\u0000';

/** The text made into a pattern that finds it anywhere, with the given place left open. */
function opened(text: string, value: string, pattern: string): RegExp {
  return new RegExp(escaped(text).replaceAll(value, pattern));
}

/** The text with every character a pattern reads as an operator escaped. */
function escaped(text: string): string {
  return text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

/**
 * The pattern of the text that a message makes for numbers the scenario cannot know, such as how many pages a step
 * found unsure, with every number the message takes left open. The message has to keep its words for every number.
 */
export function withAnyNumber(message: (...numbers: number[]) => string): RegExp {
  const numbers = Array.from({ length: message.length }, () => ANY_NUMBER);
  return opened(message(...numbers), String(ANY_NUMBER), '\\d+');
}

/** The pattern of the text that a message makes for a name the scenario cannot know, such as the number a page gets. */
export function withAnyText(message: (value: string) => string): RegExp {
  return opened(message(ANY_TEXT), ANY_TEXT, '.+');
}

/** The pattern that matches only a whole text, for a check that compares all of what an element shows. */
export function whole(pattern: RegExp): RegExp {
  return new RegExp(`^${pattern.source}$`);
}

/** The pattern of a text that begins with the given one, such as a title that may carry a name after it. */
export function startingWith(text: string): RegExp {
  return new RegExp(`^${escaped(text)}`);
}
