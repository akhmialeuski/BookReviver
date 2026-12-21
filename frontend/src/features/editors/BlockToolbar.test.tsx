import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { BlockToolbar, NEW_BLOCK_KIND } from '@/features/editors/BlockToolbar';
import { boundsOf, newZone } from '@/features/editors/regions';
import { type LayoutBlock, type Size, ZoneMode } from '@/features/processing/shapes';
import { MESSAGES } from '@/shared/messages';

/**
 * The toolbar of the blocks of a page in reading order, which saves the whole list on every change, so each test reads
 * the list it saved and the block it selected after.
 */

const labels = MESSAGES.editors.regions;
const SIZE: Size = { width: 800, height: 1200 };
const TITLE: LayoutBlock = { kind: 'title', rect: { left: 100, top: 50, width: 600, height: 80 } };
const TEXT: LayoutBlock = { kind: 'text', rect: { left: 100, top: 200, width: 600, height: 700 } };
const NUMBER: LayoutBlock = {
  kind: 'page_number',
  rect: { left: 380, top: 1100, width: 40, height: 30 },
};
const BLOCKS: LayoutBlock[] = [TITLE, TEXT, NUMBER];
const FOOTNOTE: LayoutBlock = {
  kind: 'footnote',
  rect: { left: 100, top: 950, width: 600, height: 100 },
};
// What the step found on the page, each with its confidence, which a pinned list offers to pin beside the blocks it
// holds: one block already pinned and one that is not
const SCORE = 0.9;
const DETECTED: LayoutBlock[] = [
  { ...TEXT, score: SCORE },
  { ...FOOTNOTE, score: SCORE },
];

describe('BlockToolbar', () => {
  let container: HTMLDivElement;
  let root: Root;
  const select = vi.fn();
  const save = vi.fn();
  const pin = vi.fn();

  function render(selected: number | null, pinned = false): void {
    act(() =>
      root.render(
        <BlockToolbar
          blocks={BLOCKS}
          pinned={pinned}
          pin={pin}
          detected={DETECTED}
          selected={selected}
          select={select}
          size={SIZE}
          save={save}
        />,
      ),
    );
  }

  const button = (label: string): HTMLButtonElement | null =>
    container.querySelector(`button[aria-label="${label}"]`);

  beforeEach(() => {
    vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
    select.mockReset();
    save.mockReset();
    pin.mockReset();

    container = document.createElement('div');
    document.body.append(container);
    root = createRoot(container);
  });

  afterEach(() => {
    act(() => root.unmount());
    container.remove();
    vi.unstubAllGlobals();
  });

  it('moves the selected block earlier and later in the reading order and follows it', () => {
    render(1);

    act(() => button(labels.earlier)?.click());
    expect(save).toHaveBeenLastCalledWith([TEXT, TITLE, NUMBER]);
    expect(select).toHaveBeenLastCalledWith(0);

    act(() => button(labels.later)?.click());
    expect(save).toHaveBeenLastCalledWith([TITLE, NUMBER, TEXT]);
    expect(select).toHaveBeenLastCalledWith(2);
  });

  it('cannot move the first block earlier nor the last one later', () => {
    render(0);
    expect(button(labels.earlier)?.disabled).toBe(true);

    render(BLOCKS.length - 1);
    expect(button(labels.later)?.disabled).toBe(true);
  });

  it('changes the kind of the selected block and keeps its frame', () => {
    render(1);
    const kind = container.querySelector<HTMLSelectElement>(
      `select[aria-label="${labels.blockType}"]`,
    );

    act(() => {
      if (kind) kind.value = 'footnote';
      kind?.dispatchEvent(new Event('change', { bubbles: true }));
    });

    expect(save).toHaveBeenLastCalledWith([TITLE, { ...TEXT, kind: 'footnote' }, NUMBER]);
  });

  it('adds a block of the new kind at the end of the order and selects it', () => {
    render(null);
    const [left, top, width, height] = boundsOf(newZone(ZoneMode.Add, SIZE).points);

    act(() => button(labels.create)?.click());

    expect(save).toHaveBeenLastCalledWith([
      ...BLOCKS,
      { kind: NEW_BLOCK_KIND, rect: { left, top, width, height } },
    ]);
    expect(select).toHaveBeenLastCalledWith(BLOCKS.length);
  });

  it('removes the selected block and leaves none selected', () => {
    render(0);

    act(() => button(labels.remove)?.click());

    expect(save).toHaveBeenLastCalledWith([TEXT, NUMBER]);
    expect(select).toHaveBeenLastCalledWith(null);
  });

  it('pins the selected block of the automatic order', () => {
    render(1);
    const button = Array.from(container.querySelectorAll('button')).find(
      (item) => item.textContent === labels.pinBlock,
    );

    act(() => button?.click());

    expect(pin).toHaveBeenLastCalledWith(TEXT);
  });

  it('offers only the blocks the step found that are not pinned yet', () => {
    render(null, true);

    const more = container.querySelector<HTMLSelectElement>(
      `select[aria-label="${labels.pinMore}"]`,
    );

    expect([more?.options[1]?.disabled, more?.options[2]?.disabled]).toEqual([true, false]);
  });

  it('pins a block the step found from the list a pinned page offers', () => {
    render(null, true);
    const more = container.querySelector<HTMLSelectElement>(
      `select[aria-label="${labels.pinMore}"]`,
    );

    act(() => {
      if (more) more.value = '1';
      more?.dispatchEvent(new Event('change', { bubbles: true }));
    });

    expect(pin).toHaveBeenLastCalledWith(DETECTED[1]);
  });

  it('numbers the pinned blocks by their place in the reading order of the result', () => {
    const order = [TITLE, TEXT, NUMBER].map((block) => ({ ...block, score: SCORE }));
    act(() =>
      root.render(
        <BlockToolbar
          blocks={[NUMBER, TITLE]}
          pinned
          pin={pin}
          detected={order}
          selected={null}
          select={select}
          size={SIZE}
          save={save}
        />,
      ),
    );

    const list = container.querySelector<HTMLSelectElement>(
      `select[aria-label="${labels.pinned}"]`,
    );

    expect(Array.from(list?.options ?? [], (option) => option.text).slice(1)).toEqual([
      `3. ${labels.blockNames.page_number}`,
      `1. ${labels.blockNames.title}`,
    ]);
  });

  it('releases a pinned block instead of deleting it, and keeps no order of its own', () => {
    render(0, true);
    expect(button(labels.earlier)).toBeNull();

    act(() => button(labels.unpin)?.click());

    expect(save).toHaveBeenLastCalledWith([TEXT, NUMBER]);
    expect(select).toHaveBeenLastCalledWith(null);
  });
});
