import { describe, expect, it } from 'vitest';
import {
  nextWaiting,
  ProofState,
  proofCountsOf,
  proofTextOf,
  suggestedWords,
  withCorrection,
  withoutCorrection,
  withoutStale,
} from '@/features/editors/proof';
import type { TextCorrectionsShape } from '@/features/processing/shapes';
import { type PageText, type ReadLine, WordDoubt } from '@/features/processing/text';

/**
 * The corrections of a person laid over the text the step reads as the server lays them, the lines that wait, and the
 * words a suggestion changes.
 */

function line(
  text: string,
  doubt: WordDoubt = WordDoubt.Sure,
  suggestion: string | null = null,
): ReadLine {
  return {
    block: 0,
    box: { left: 0, top: 0, width: 100, height: 20 },
    words: text.split(' ').map((word) => ({ text: word, confidence: 1, doubt })),
    suggestion,
    checked: false,
  };
}

const TEXT: PageText = {
  lines: [
    line('Въ городѣ'),
    line('жилъ былъ', WordDoubt.Doubtful),
    line('купецъ', WordDoubt.Sure, 'купецъ.'),
    line('жилъ былъ', WordDoubt.Doubtful),
  ],
};

const NONE: TextCorrectionsShape = { corrections: [] };

describe('proofTextOf', () => {
  it('marks a doubted line and a suggested one as waiting and a sure one as sure', () => {
    const { lines, stale } = proofTextOf(TEXT, NONE);

    expect(lines.map((entry) => entry.state)).toEqual([
      ProofState.Sure,
      ProofState.Waiting,
      ProofState.Waiting,
      ProofState.Waiting,
    ]);
    expect(lines[1]?.read).toBe('жилъ былъ');
    expect(stale).toEqual([]);
  });

  it('gives a correction to the nearest free line read as the text it corrected', () => {
    const correction = { line: 3, read: 'жилъ былъ', text: 'жилъ-былъ' };

    const { lines } = proofTextOf(TEXT, { corrections: [correction] });

    expect(lines[3]?.correction).toBe(correction);
    expect(lines[3]?.state).toBe(ProofState.Checked);
    expect(lines[1]?.correction).toBeNull();
  });

  it('keeps a correction no line is read as any more apart as stale', () => {
    const correction = { line: 0, read: 'Во городе', text: 'Во градѣ' };

    const { lines, stale } = proofTextOf(TEXT, { corrections: [correction] });

    expect(stale).toEqual([correction]);
    expect(lines.every((entry) => entry.correction === null)).toBe(true);
  });

  it('gives a correction to a free line a new reading reads as the text it gave', () => {
    const correction = { line: 2, read: 'купець', text: 'купецъ' };

    const { lines, stale } = proofTextOf(TEXT, { corrections: [correction] });

    expect(stale).toEqual([]);
    expect(lines[2]?.correction).toBe(correction);
    expect(lines[2]?.state).toBe(ProofState.Checked);
  });
});

describe('proofCountsOf', () => {
  it('counts the lines, those that wait and those a person checked', () => {
    const shape = { corrections: [{ line: 1, read: 'жилъ былъ', text: 'жилъ-былъ' }] };

    expect(proofCountsOf(proofTextOf(TEXT, shape).lines)).toEqual({
      lines: 4,
      waiting: 2,
      checked: 1,
    });
  });
});

describe('withCorrection', () => {
  it('adds the text a person gave a line under its place and the text it was read as', () => {
    const proof = proofTextOf(TEXT, NONE);
    const second = proof.lines[1];

    expect(second === undefined ? null : withCorrection(proof, second, 'жилъ-былъ')).toEqual({
      corrections: [{ line: 1, read: 'жилъ былъ', text: 'жилъ-былъ' }],
    });
  });

  it.each([
    { name: 'a text of spaces', given: '  ', stored: '' },
    { name: 'words spaced apart', given: ' жилъ   былъ ', stored: 'жилъ былъ' },
  ])('stores $name as the server reads it', ({ given, stored }) => {
    const proof = proofTextOf(TEXT, NONE);
    const second = proof.lines[1];

    expect(second === undefined ? null : withCorrection(proof, second, given)).toEqual({
      corrections: [{ line: 1, read: 'жилъ былъ', text: stored }],
    });
  });

  it('replaces the correction that held for the line and leaves the others', () => {
    const other = { line: 2, read: 'купецъ', text: 'купецъ.' };
    const proof = proofTextOf(TEXT, {
      corrections: [{ line: 1, read: 'жилъ былъ', text: 'жилъ' }, other],
    });
    const second = proof.lines[1];

    expect(second === undefined ? null : withCorrection(proof, second, '')).toEqual({
      corrections: [other, { line: 1, read: 'жилъ былъ', text: '' }],
    });
  });

  it.each([
    { name: 'a line lost above', reread: ['да', 'да', 'нѣтъ'] },
    { name: 'a line gained above', reread: ['Глава', 'Глава', 'да', 'да', 'нѣтъ'] },
  ])('keeps the order of corrections of lines that read the same after $name', ({ reread }) => {
    const first = { line: 1, read: 'да', text: 'да,' };
    const second = { line: 2, read: 'да', text: 'да!' };

    const proof = proofTextOf(
      { lines: reread.map((text) => line(text)) },
      { corrections: [first, second] },
    );

    const corrected = proof.lines.filter((each) => each.correction !== null);
    expect(corrected.map((each) => each.correction)).toEqual([first, second]);
    expect(proof.stale).toEqual([]);
  });

  it('keeps a correction whose line moved, under the place the line has now', () => {
    // The page was read again with a line more at the top, so the line corrected as the third is the fourth now
    const moved = { line: 2, read: 'купецъ', text: 'купецъ.' };
    const reread: PageText = { lines: [line('Глава'), ...TEXT.lines] };
    const proof = proofTextOf(reread, { corrections: [moved] });
    const third = proof.lines[2];

    expect(third === undefined ? null : withCorrection(proof, third, 'жилъ-былъ')).toEqual({
      corrections: [
        { line: 3, read: 'купецъ', text: 'купецъ.' },
        { line: 2, read: 'жилъ былъ', text: 'жилъ-былъ' },
      ],
    });
  });
});

describe('withoutCorrection and withoutStale', () => {
  it('takes back the correction of a line, and the corrections that hold for no line', () => {
    const held = { line: 1, read: 'жилъ былъ', text: 'жилъ' };
    const lost = { line: 0, read: 'Во городе', text: 'Во градѣ' };
    const proof = proofTextOf(TEXT, { corrections: [held, lost] });
    const second = proof.lines[1];

    expect(second === undefined ? null : withoutCorrection(proof, second)).toEqual({
      corrections: [lost],
    });
    expect(withoutStale(proof)).toEqual({ corrections: [held] });
  });
});

describe('nextWaiting', () => {
  const lines = proofTextOf(TEXT, NONE).lines;

  it('finds the next line that waits, going round the page either way', () => {
    expect(nextWaiting(lines, null, 1)).toBe(1);
    expect(nextWaiting(lines, 1, 1)).toBe(2);
    expect(nextWaiting(lines, 3, 1)).toBe(1);
    expect(nextWaiting(lines, 1, -1)).toBe(3);
    expect(nextWaiting(lines, null, -1)).toBe(3);
  });

  it('gives null when no other line waits', () => {
    const shape = {
      corrections: [
        { line: 1, read: 'жилъ былъ', text: 'жилъ' },
        { line: 2, read: 'купецъ', text: 'купецъ' },
      ],
    };
    const checked = proofTextOf(TEXT, shape).lines;

    expect(nextWaiting(checked, 3, 1)).toBeNull();
    expect(nextWaiting(checked, null, 1)).toBe(3);
  });
});

describe('suggestedWords', () => {
  it('marks the words the suggestion changes and leaves the words it keeps', () => {
    expect(
      suggestedWords('Въ городе жилъ', 'Въ городѣ жилъ').map(({ text, changed }) => [
        text,
        changed,
      ]),
    ).toEqual([
      ['Въ', false],
      ['городѣ', true],
      ['жилъ', false],
    ]);
  });

  it('marks a word the suggestion adds and tells two equal words apart by where they start', () => {
    const words = suggestedWords('да да', 'да нѣтъ да');

    expect(words.map(({ changed }) => changed)).toEqual([false, true, false]);
    expect(words.map(({ start }) => start)).toEqual([0, 3, 8]);
  });
});
