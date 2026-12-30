import { describe, expect, it } from 'vitest';
import { version } from '@/features/processing/fixtures';
import {
  blocksOf,
  countsOf,
  DOUBT_CLASS,
  leftOutOf,
  lineAt,
  parsePageText,
  placedWords,
  type ReadLine,
  textSizeOf,
  WordDoubt,
} from '@/features/processing/text';

/**
 * The text of a page as its file holds it: read from the JSON with what is broken left out, put in blocks, counted, and
 * the line found under a point of the page.
 */

function line(block: number, left: number, top: number, words: string[]): ReadLine {
  return {
    block,
    box: { left, top, width: 100, height: 20 },
    words: words.map((text) => ({ text, confidence: 0.9, doubt: WordDoubt.Sure })),
    suggestion: null,
    checked: false,
  };
}

describe('parsePageText', () => {
  it('reads the lines with their frames and their words', () => {
    const text = parsePageText({
      lines: [
        {
          block: 0,
          box: { left: 10, top: 20, width: 300, height: 40 },
          words: [
            { text: 'Въ', confidence: 0.95, doubt: 'sure' },
            { text: 'городѣ', confidence: 0.4, doubt: 'doubtful' },
          ],
        },
      ],
    });

    expect(text).toEqual({
      lines: [
        {
          block: 0,
          box: { left: 10, top: 20, width: 300, height: 40 },
          words: [
            { text: 'Въ', confidence: 0.95, doubt: 'sure' },
            { text: 'городѣ', confidence: 0.4, doubt: 'doubtful' },
          ],
          suggestion: null,
          checked: false,
        },
      ],
    });
  });

  it('reads what a model suggests for a line and whether a person checked it', () => {
    const text = parsePageText({
      lines: [
        {
          block: 0,
          box: { left: 0, top: 0, width: 10, height: 10 },
          words: [{ text: 'городе', confidence: 1, doubt: 'sure' }],
          suggestion: 'городѣ',
          checked: true,
        },
      ],
    });

    expect(text?.lines[0]?.suggestion).toBe('городѣ');
    expect(text?.lines[0]?.checked).toBe(true);
  });

  it('leaves out a line without a frame and a word of an unknown doubt', () => {
    const text = parsePageText({
      lines: [
        { block: 0, box: null, words: [] },
        {
          block: 1,
          box: { left: 0, top: 0, width: 10, height: 10 },
          words: [
            { text: 'a', confidence: 1, doubt: 'unsure' },
            { text: 'b', confidence: 1, doubt: 'likely-wrong' },
          ],
        },
      ],
    });

    expect(text?.lines).toHaveLength(1);
    expect(text?.lines[0]?.words.map((word) => word.text)).toEqual(['b']);
  });

  it('gives null for JSON that is not the text of a page', () => {
    expect(parsePageText(null)).toBeNull();
    expect(parsePageText({ lines: 'none' })).toBeNull();
  });
});

describe('blocksOf', () => {
  it('puts the lines of one block together, in reading order, with the place of each line', () => {
    const lines = [line(0, 0, 0, ['a']), line(0, 0, 30, ['b']), line(1, 0, 60, ['c'])];

    expect(
      blocksOf(lines).map((block) => [block.block, block.lines.map(({ index }) => index)]),
    ).toEqual([
      [0, [0, 1]],
      [1, [2]],
    ]);
  });
});

describe('countsOf', () => {
  it('counts the lines and the words of each doubt', () => {
    const doubted: ReadLine = {
      suggestion: null,
      checked: false,
      block: 0,
      box: { left: 0, top: 0, width: 10, height: 10 },
      words: [
        { text: 'a', confidence: 0.5, doubt: WordDoubt.Doubtful },
        { text: 'b', confidence: 0.1, doubt: WordDoubt.LikelyWrong },
        { text: 'c', confidence: 0.4, doubt: WordDoubt.Doubtful },
      ],
    };

    expect(countsOf([doubted, line(0, 0, 20, ['d'])])).toEqual({
      lines: 2,
      doubtful: 2,
      likelyWrong: 1,
    });
  });
});

describe('lineAt', () => {
  const lines = [line(0, 0, 0, ['a']), line(0, 0, 30, ['b'])];

  it('finds the line whose frame holds the point', () => {
    expect(lineAt(lines, { x: 50, y: 35 })).toBe(1);
  });

  it('finds none between the lines', () => {
    expect(lineAt(lines, { x: 50, y: 25 })).toBeNull();
  });

  it('prefers the smaller of two frames that hold the point', () => {
    const wide: ReadLine = {
      ...line(0, 0, 0, ['wide']),
      box: { left: 0, top: 0, width: 500, height: 100 },
    };

    expect(lineAt([wide, lines[1] as ReadLine], { x: 50, y: 35 })).toBe(1);
  });
});

describe('placedWords', () => {
  it('tells two equal words of a line apart by where each starts', () => {
    expect(placedWords(line(0, 0, 0, ['и', 'и', 'онъ'])).map(({ start }) => start)).toEqual([
      0, 2, 4,
    ]);
  });
});

describe('DOUBT_CLASS', () => {
  it('underlines a doubtful word in amber and a likely wrong one in red, and leaves a sure one plain', () => {
    expect(DOUBT_CLASS.sure).toBe('');
    expect(DOUBT_CLASS.doubtful).toContain('decoration-status-attention');
    expect(DOUBT_CLASS['likely-wrong']).toContain('decoration-status-failed');
  });
});

describe('leftOutOf', () => {
  it('gives the words the step recorded as left out, and 0 when it recorded none', () => {
    expect(leftOutOf(version('v', { data: { left_out_words: 24 } }))).toBe(24);
    expect(leftOutOf(version('v'))).toBe(0);
  });
});

describe('textSizeOf', () => {
  it('gives the size of the full image the step read, which the frames are in', () => {
    expect(
      textSizeOf(version('v', { data: { source_width_px: 2400, source_height_px: 3600 } })),
    ).toEqual({ width: 2400, height: 3600 });
  });

  it('gives null when the step recorded no size', () => {
    expect(textSizeOf(version('v'))).toBeNull();
  });
});
