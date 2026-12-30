import { useSyncExternalStore } from 'react';
import type { PageContext } from '@/features/editors/types';
import type { LineCorrectionShape, TextCorrectionsShape } from '@/features/processing/shapes';
import {
  lineTextOf,
  type PageText,
  type ReadLine,
  spacedOf,
  waitsOf,
} from '@/features/processing/text';

/**
 * The arithmetic of the editor of Proofreading: which correction of a person holds for which line of the text the step
 * reads, what a line waits for, the corrections after a person accepts, types or takes back the text of a line, and the
 * words a suggestion changes.
 *
 * A correction is matched to a line the way the server matches it, by the text the line was read as and then by the
 * nearest place, so the editor shows what the step will make. The line selected belongs to the page and the step, and the
 * canvas and the panel read it from one store.
 */

/** Where a line of the page stands in Proofreading. */
export const ProofState = {
  /** A person gave the line its text or confirmed it. */
  Checked: 'checked',
  /** The step doubts a word of the line, or a model suggests another text, and no person has looked. */
  Waiting: 'waiting',
  /** The step is sure of every word and no model suggests otherwise. */
  Sure: 'sure',
} as const;

/** One state of a line (derived from {@link ProofState}). */
export type ProofState = (typeof ProofState)[keyof typeof ProofState];

/** One line of the text the step reads, with the correction of a person that holds for it. */
export interface ProofLine {
  /** The place of the line among the lines of the page, from 0. */
  index: number;
  line: ReadLine;
  /** The text of the line as the step before read it. */
  read: string;
  /** The correction that holds for the line, or null when none does. */
  correction: LineCorrectionShape | null;
  state: ProofState;
}

/** The lines of the page with their corrections, and the corrections that no line reads as any more. */
export interface ProofText {
  lines: ProofLine[];
  /** The corrections whose line was read otherwise when the page was read again, which the step leaves out. */
  stale: LineCorrectionShape[];
}

/** How many lines wait for a person and how many a person has checked. */
export interface ProofCounts {
  lines: number;
  waiting: number;
  checked: number;
}

/**
 * Lay the corrections of a person over the text the step reads, as the server does: a correction holds for a free line
 * read as the text it corrected, the nearest one to the place it names, and a correction no line reads so any more holds
 * for a free line that already reads as the text it gave, since a new reading agrees with the person there.
 *
 * @param text The text the step reads.
 * @param shape The corrections of the person.
 * @returns Each line with its correction, and the corrections that hold for no line.
 */
export function proofTextOf(text: PageText, shape: TextCorrectionsShape): ProofText {
  const reads = text.lines.map(lineTextOf);
  const given = new Map<number, LineCorrectionShape>();
  const lost = placed(reads, shape.corrections, given, (correction) => correction.read);
  const stale = placed(reads, lost, given, (correction) => spacedOf(correction.text));

  const lines = text.lines.map((line, index): ProofLine => {
    const correction = given.get(index) ?? null;
    const state =
      correction !== null || line.checked
        ? ProofState.Checked
        : waitsOf(line)
          ? ProofState.Waiting
          : ProofState.Sure;
    return { index, line, read: reads[index] ?? '', correction, state };
  });

  return { lines, stale };
}

/**
 * Place corrections on the free lines read as the text the key gives of each. The corrections of one text take its
 * lines in the order of their places, each leaving enough lines after it for the ones after it, so a line more or less
 * before them never swaps two of them.
 *
 * @param reads The text of each line of the page as read.
 * @param corrections The corrections to place.
 * @param given The corrections already placed by the place of their line, which the ones placed here join.
 * @param keyOf Gives the text a line must read as to take a correction.
 * @returns The corrections no free line reads as.
 */
function placed(
  reads: readonly string[],
  corrections: readonly LineCorrectionShape[],
  given: Map<number, LineCorrectionShape>,
  keyOf: (correction: LineCorrectionShape) => string,
): LineCorrectionShape[] {
  const lost: LineCorrectionShape[] = [];
  const byKey = new Map<string, LineCorrectionShape[]>();
  for (const correction of corrections) {
    byKey.set(keyOf(correction), [...(byKey.get(keyOf(correction)) ?? []), correction]);
  }

  for (const [key, group] of byKey) {
    const ordered = [...group].sort((a, b) => a.line - b.line);
    let places = reads.flatMap((each, index) => (each === key && !given.has(index) ? [index] : []));
    const held = ordered.slice(0, places.length);
    lost.push(...ordered.slice(places.length));

    held.forEach((correction, position) => {
      const free = places.slice(0, places.length - (held.length - 1 - position));
      const taken = free.reduce((best, index) =>
        Math.abs(index - correction.line) < Math.abs(best - correction.line) ? index : best,
      );
      given.set(taken, correction);
      places = places.slice(places.indexOf(taken) + 1);
    });
  }

  return lost;
}

/** Count the lines that wait for a person and those a person has checked. */
export function proofCountsOf(lines: readonly ProofLine[]): ProofCounts {
  return {
    lines: lines.length,
    waiting: lines.filter((line) => line.state === ProofState.Waiting).length,
    checked: lines.filter((line) => line.state === ProofState.Checked).length,
  };
}

/**
 * Give the corrections that hold, each under the place its line has now, which keeps the edit in step with the text
 * after the page was read again with a line more or less.
 */
function heldOf(proof: ProofText, except: ProofLine | null): LineCorrectionShape[] {
  return proof.lines.flatMap((entry) =>
    entry.correction === null || entry.index === except?.index
      ? []
      : [{ line: entry.index, read: entry.read, text: entry.correction.text }],
  );
}

/**
 * Give the corrections after a person gives a line its text, which replaces the correction that held for the line.
 *
 * @param proof The lines with the corrections before.
 * @param line The line.
 * @param text The text the person gave it: the read text to confirm it, or an empty text to remove the line. It is
 *   stored as the server reads it, so a text of spaces is the empty text that removes the line.
 * @returns The corrections after, the stale ones kept so the person still sees them.
 */
export function withCorrection(
  proof: ProofText,
  line: ProofLine,
  text: string,
): TextCorrectionsShape {
  return {
    corrections: [
      ...heldOf(proof, line),
      ...proof.stale,
      { line: line.index, read: line.read, text: spacedOf(text) },
    ],
  };
}

/** Give the corrections after a person takes back the one that held for a line. */
export function withoutCorrection(proof: ProofText, line: ProofLine): TextCorrectionsShape {
  return { corrections: [...heldOf(proof, line), ...proof.stale] };
}

/** Give the corrections without those that hold for no line. */
export function withoutStale(proof: ProofText): TextCorrectionsShape {
  return { corrections: heldOf(proof, null) };
}

/**
 * Find the next line that waits for a person, going one way from a line and round the page.
 *
 * @param lines The lines of the page.
 * @param from The place to start after, or null to start at the first line.
 * @param step 1 to go down the page and -1 to go up.
 * @returns The place of the line, or null when no other line waits.
 */
export function nextWaiting(
  lines: readonly ProofLine[],
  from: number | null,
  step: 1 | -1,
): number | null {
  const count = lines.length;
  const start = from ?? (step === 1 ? -1 : count);
  for (let offset = 1; offset <= count; offset += 1) {
    const index = (((start + step * offset) % count) + count) % count;
    if (index !== from && lines[index]?.state === ProofState.Waiting) {
      return index;
    }
  }
  return null;
}

/**
 * Give the line on show: the one selected while the page still has it, or else the first line that waits, since a line
 * selected before the page was read again with fewer lines is gone.
 *
 * @param lines The lines of the page.
 * @param selected The place of the line selected, or null when none is.
 * @returns The place of the line on show, or null when none is selected and no line waits.
 */
export function shownLineOf(lines: readonly ProofLine[], selected: number | null): number | null {
  return selected !== null && selected < lines.length ? selected : nextWaiting(lines, null, 1);
}

/** One word of a suggestion, and whether the suggestion changed it from the line as read. */
export interface SuggestedWord {
  text: string;
  changed: boolean;
  /** Where the word starts in the text of the suggestion, which tells two equal words apart. */
  start: number;
}

/**
 * Mark the words a suggestion changes: the words of the suggestion outside the longest run of words it shares with the
 * line as read, in order.
 *
 * @param read The line as read.
 * @param suggestion The suggestion.
 * @returns The words of the suggestion, each marked.
 */
export function suggestedWords(read: string, suggestion: string): SuggestedWord[] {
  const before = read.split(/\s+/).filter(Boolean);
  const after = suggestion.split(/\s+/).filter(Boolean);

  // The length of the longest common run of words of the two ends of the lines, filled from the last words back, in one
  // row of the words of the suggestion for each word as read
  const width = after.length + 1;
  const common = new Array<number>((before.length + 1) * width).fill(0);
  const at = (i: number, j: number): number => common[i * width + j] ?? 0;

  for (let i = before.length - 1; i >= 0; i -= 1) {
    for (let j = after.length - 1; j >= 0; j -= 1) {
      common[i * width + j] =
        before[i] === after[j] ? at(i + 1, j + 1) + 1 : Math.max(at(i + 1, j), at(i, j + 1));
    }
  }

  const kept = new Set<number>();
  let i = 0;
  let j = 0;

  while (i < before.length && j < after.length) {
    if (before[i] === after[j]) {
      kept.add(j);
      i += 1;
      j += 1;
    } else if (at(i + 1, j) >= at(i, j + 1)) {
      i += 1;
    } else {
      j += 1;
    }
  }

  let start = 0;
  return after.map((text, index) => {
    const word = { text, changed: !kept.has(index), start };
    start += text.length + 1;
    return word;
  });
}

/** The line selected in the editor, with the page and step it was selected on. */
interface Selection {
  key: string;
  index: number | null;
}

let selection: Selection = { key: '', index: null };
const listeners = new Set<() => void>();

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** Give the key a line is selected by: the open page and the processor of the step. */
export function selectionKeyOf(context: Pick<PageContext, 'current' | 'processorKey'>): string {
  return `${context.current.page.id}|${context.processorKey}`;
}

/**
 * Read the line selected on a page for a step, and select another, which the canvas and the panel share.
 *
 * @param key The open page and the step; a line selected for another key is not selected here.
 * @returns The place of the selected line, or null when none is, and the way to select one.
 */
export function useSelectedLine(key: string): [number | null, (index: number | null) => void] {
  const current = useSyncExternalStore(
    subscribe,
    () => (selection.key === key ? selection.index : null),
    () => null,
  );
  const select = (index: number | null): void => {
    selection = { key, index };
    for (const listener of listeners) {
      listener();
    }
  };
  return [current, select];
}
