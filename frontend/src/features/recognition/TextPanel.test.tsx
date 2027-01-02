import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { type PageText, WordDoubt } from '@/features/processing/text';
import { TextPanel } from '@/features/recognition/TextPanel';

/**
 * The text of the open page beside the page: the lines in blocks, each word underlined by how much the step doubts it,
 * the counts at the top, and a click on a line that selects it.
 */

const BOX = { left: 0, top: 0, width: 100, height: 20 };

const TEXT: PageText = {
  lines: [
    {
      block: 0,
      suggestion: null,
      checked: false,
      box: BOX,
      words: [
        { text: 'Въ', confidence: 0.95, doubt: WordDoubt.Sure },
        { text: 'городѣ', confidence: 0.5, doubt: WordDoubt.Doubtful },
      ],
    },
    {
      block: 0,
      suggestion: null,
      checked: false,
      box: { ...BOX, top: 30 },
      words: [{ text: 'жилъ', confidence: 0.1, doubt: WordDoubt.LikelyWrong }],
    },
    {
      block: 1,
      suggestion: null,
      checked: false,
      box: { ...BOX, top: 80 },
      words: [{ text: 'Конецъ', confidence: 1, doubt: WordDoubt.Sure }],
    },
  ],
};

describe('TextPanel', () => {
  let container: HTMLDivElement;
  let root: Root;

  function render(props: Partial<React.ComponentProps<typeof TextPanel>> = {}): void {
    act(() =>
      root.render(
        <TextPanel
          text={TEXT}
          leftOut={0}
          failed={false}
          selected={null}
          onSelect={() => undefined}
          {...props}
        />,
      ),
    );
  }

  const lines = (): HTMLButtonElement[] => [
    ...container.querySelectorAll<HTMLButtonElement>('[data-testid="text-line"]'),
  ];

  beforeEach(() => {
    vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
    container = document.createElement('div');
    document.body.append(container);
    root = createRoot(container);
  });

  afterEach(() => {
    act(() => root.unmount());
    container.remove();
    vi.unstubAllGlobals();
  });

  it('lists the lines in reading order, a block apart from the next', () => {
    render();

    expect(lines().map((line) => line.textContent)).toEqual(['Въ городѣ', 'жилъ', 'Конецъ']);
    expect(container.querySelectorAll('[data-testid="text-block"]')).toHaveLength(2);
  });

  it('names each line by the words read on it, so a screen reader reads the text', () => {
    render();

    // A label of its own would take the place of the words of the line in the name a screen reader reads
    expect(lines().map((line) => line.getAttribute('aria-label'))).toEqual([null, null, null]);
    expect(lines().map((line) => line.textContent)).toEqual(['Въ городѣ', 'жилъ', 'Конецъ']);
  });

  it('underlines a doubtful word in amber and a likely wrong one in red', () => {
    render();

    const word = (doubt: WordDoubt): Element | null =>
      container.querySelector(`[data-testid="text-word"][data-doubt="${doubt}"]`);
    expect(word(WordDoubt.Doubtful)?.className).toContain('decoration-status-attention');
    expect(word(WordDoubt.LikelyWrong)?.className).toContain('decoration-status-failed');
    expect(word(WordDoubt.Sure)?.className).toBe('');
  });

  it('counts the lines and the doubted words', () => {
    render();

    expect(container.querySelector('[data-testid="text-counts"]')?.textContent).toBe(
      '3 lines · 1 doubtful · 1 likely wrong',
    );
  });

  it('says how many words the model left out, and says nothing when it left out none', () => {
    render({ leftOut: 3 });
    expect(container.querySelector('[data-testid="text-left-out"]')?.textContent).toBe(
      '3 words on the page left out by the model. Compare the text with the page.',
    );

    render({ leftOut: 0 });
    expect(container.querySelector('[data-testid="text-left-out"]')).toBeNull();
  });

  it('selects the line that is clicked, and marks the one selected', () => {
    const onSelect = vi.fn();
    render({ onSelect, selected: 2 });

    act(() => lines()[1]?.click());

    expect(onSelect).toHaveBeenCalledWith(1);
    expect(lines().map((line) => line.dataset.selected)).toEqual(['false', 'false', 'true']);
    expect(lines()[2]?.getAttribute('aria-pressed')).toBe('true');
  });

  it('says so while the text is read, when it could not be, and when the page has none', () => {
    render({ text: undefined });
    expect(container.textContent).toContain('Reading the text…');

    render({ failed: true });
    expect(container.textContent).toContain('The text of this page could not be read.');

    render({ text: { lines: [] } });
    expect(container.textContent).toContain('No text was read on this page.');
  });
});
