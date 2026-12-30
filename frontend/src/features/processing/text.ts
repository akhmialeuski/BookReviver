import type { PageVersionSchema } from '@/api';
import { readResult, sourceSize } from '@/features/processing/results';
import {
  type Point,
  type RectShape,
  readRect,
  recordOf,
  type Size,
} from '@/features/processing/shapes';

/**
 * The text a step of a stage of the text keeps on a page, as the file its version points at holds it: the lines in
 * reading order, each with its frame in the pixels of the full image of the version and its words, and how much the step
 * doubts each word. Recognition reads the text, and Proofreading adds to a line what a model suggests it says and whether
 * a person has checked it.
 *
 * The step judges the doubt of a word from the limits of its own settings, so the interface marks a word by its doubt
 * and never by its confidence.
 */

/** How much a step doubts a word it read, as `WordDoubt` of the backend spells it. */
export const WordDoubt = {
  Sure: 'sure',
  Doubtful: 'doubtful',
  LikelyWrong: 'likely-wrong',
} as const;

/** One doubt of a word (derived from {@link WordDoubt}). */
export type WordDoubt = (typeof WordDoubt)[keyof typeof WordDoubt];

const DOUBTS: ReadonlySet<string> = new Set<string>(Object.values(WordDoubt));

/** One word of a line as the step read it. */
export interface ReadWord {
  text: string;
  /** How sure the step is of the word, from 0 to 1. */
  confidence: number;
  doubt: WordDoubt;
}

/** One line of a page as the step read it. */
export interface ReadLine {
  /** The number of the block of text the line belongs to, from 0 in reading order. */
  block: number;
  /** The frame of the line in the pixels of the full image of the version. */
  box: RectShape;
  words: ReadWord[];
  /** What a model suggests the line says, or null when no model was asked or it read the line as the step did. */
  suggestion: string | null;
  /** Whether a person has corrected the line or confirmed it as read. */
  checked: boolean;
}

/** The text of a page. */
export interface PageText {
  /** The lines in reading order. */
  lines: ReadLine[];
}

/** The lines of one block of text, each with its place among all the lines of the page. */
export interface TextBlock {
  block: number;
  lines: { line: ReadLine; index: number }[];
}

/** How many lines the page has and how many of its words the step doubts. */
export interface TextCounts {
  lines: number;
  doubtful: number;
  likelyWrong: number;
}

/** What stands between two words of a line when the line is written out, as the backend writes it. */
export const WORD_SEPARATOR = ' ';

/** The marks of a word in the text by its doubt: a sure word has none, the others an underline of the colour of their doubt. */
export const DOUBT_CLASS: Readonly<Record<WordDoubt, string>> = {
  sure: '',
  doubtful: 'underline decoration-status-attention decoration-2 underline-offset-4',
  'likely-wrong': 'underline decoration-status-failed decoration-2 underline-offset-4',
};

function isDoubt(value: unknown): value is WordDoubt {
  return typeof value === 'string' && DOUBTS.has(value);
}

function wordOf(value: unknown): ReadWord | null {
  const record = recordOf(value);
  const { text, confidence, doubt } = record ?? {};
  return typeof text === 'string' && typeof confidence === 'number' && isDoubt(doubt)
    ? { text, confidence, doubt }
    : null;
}

function lineOf(value: unknown): ReadLine | null {
  const record = recordOf(value);
  const box = readRect(recordOf(record?.box));
  const block = record?.block;
  if (box === null || typeof block !== 'number' || !Array.isArray(record?.words)) {
    return null;
  }

  const words = record.words.map(wordOf).filter((word) => word !== null);
  const suggestion = typeof record.suggestion === 'string' ? record.suggestion : null;
  return { block, box, words, suggestion, checked: record.checked === true };
}

/**
 * Read the text of a page out of the JSON of its file.
 *
 * @param value The parsed JSON.
 * @returns The text with the lines and the words that are whole, or null when the JSON is not the text of a page.
 */
export function parsePageText(value: unknown): PageText | null {
  const lines = recordOf(value)?.lines;
  return Array.isArray(lines) ? { lines: lines.map(lineOf).filter((line) => line !== null) } : null;
}

/** Give the lines of a page in blocks of text, in reading order. */
export function blocksOf(lines: readonly ReadLine[]): TextBlock[] {
  const blocks: TextBlock[] = [];
  lines.forEach((line, index) => {
    const last = blocks.at(-1);
    if (last?.block === line.block) {
      last.lines.push({ line, index });
    } else {
      blocks.push({ block: line.block, lines: [{ line, index }] });
    }
  });
  return blocks;
}

/**
 * Give the words of a line with where each starts in the text of the line, which tells two equal words of a line apart.
 */
export function placedWords(line: ReadLine): { word: ReadWord; start: number }[] {
  let start = 0;
  return line.words.map((word) => {
    const placed = { word, start };
    start += word.text.length + WORD_SEPARATOR.length;
    return placed;
  });
}

/** Give the text of a line, its words as the backend joins them. */
export function lineTextOf(line: ReadLine): string {
  return line.words.map((word) => word.text).join(WORD_SEPARATOR);
}

/** Write a text as the server reads a text a person gave a line: its words one space apart, none for blank text. */
export function spacedOf(text: string): string {
  return text.split(/\s+/).filter(Boolean).join(WORD_SEPARATOR);
}

/**
 * Tell whether a line waits for a person: it is not checked, and the step doubts one of its words or a model suggests
 * another text for it, as `ReadLine.waits` of the backend decides.
 */
export function waitsOf(line: ReadLine): boolean {
  return (
    !line.checked &&
    (line.suggestion !== null || line.words.some((word) => word.doubt !== WordDoubt.Sure))
  );
}

/** Count the lines of a page and the words the step doubts. */
export function countsOf(lines: readonly ReadLine[]): TextCounts {
  const words = lines.flatMap((line) => line.words);
  return {
    lines: lines.length,
    doubtful: words.filter((word) => word.doubt === WordDoubt.Doubtful).length,
    likelyWrong: words.filter((word) => word.doubt === WordDoubt.LikelyWrong).length,
  };
}

function contains(box: RectShape, point: Point): boolean {
  return (
    point.x >= box.left &&
    point.x <= box.left + box.width &&
    point.y >= box.top &&
    point.y <= box.top + box.height
  );
}

/**
 * Find the line under a point of the page.
 *
 * @param lines The lines of the page.
 * @param point A point in the pixels of the full image of the version.
 * @returns The place of the smallest line whose frame holds the point, so a line inside a larger one is reachable, or
 *   null when no line does.
 */
export function lineAt(lines: readonly ReadLine[], point: Point): number | null {
  let found: number | null = null;
  let foundArea = Number.POSITIVE_INFINITY;
  lines.forEach((line, index) => {
    const area = line.box.width * line.box.height;
    if (contains(line.box, point) && area < foundArea) {
      found = index;
      foundArea = area;
    }
  });
  return found;
}

/**
 * Give the size of the full image of a version, which the frames of its lines are in.
 *
 * @returns The size the step recorded, or null when it recorded none, and the picture's own pixels are taken.
 */
export function textSizeOf(version: Pick<PageVersionSchema, 'data'>): Size | null {
  return sourceSize(readResult(version));
}

/**
 * Count the words Tesseract found on the page that the model of the step left out, which the text cannot show.
 *
 * @param version The result the text was read for.
 * @returns The words the step recorded as left out, or 0 when it recorded none, as a step reading alone does.
 */
export function leftOutOf(version: Pick<PageVersionSchema, 'data'>): number {
  const count = version.data.left_out_words;
  return typeof count === 'number' ? count : 0;
}
