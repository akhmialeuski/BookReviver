import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { PaperPanel } from '@/features/editors/PaperTools';
import { PAPER_COLOUR, PAPER_SURFACE, PICKED_SURFACE } from '@/features/editors/paperColour';
import {
  type PaperTools,
  type StepSettings,
  StepSettingsContext,
  usePaperTools,
} from '@/features/editors/stepSettings';
import { PaperAction, type RegionsShape } from '@/features/processing/shapes';
import { MESSAGES } from '@/shared/messages';

/** The panel of the paper tools and the tool it keeps for the open page. */

const labels = MESSAGES.editors.paper;
const FIRST_PAGE = 'page-1|step';
const SECOND_PAGE = 'page-2|step';
const PICKED = '#b09070';
const RECIPE_SURFACE = 'book';
const MARK = { points: [{ x: 20, y: 40 }], radius: 5, mode: PaperAction.Protect };

class SizeObserverStandIn {
  observe(): void {}
  unobserve(): void {}
  disconnect(): void {}
}

describe('the paper tools', () => {
  let container: HTMLDivElement;
  let root: Root;
  let tools: PaperTools | null;

  /** The settings of the open page with the paper tools the harness keeps for a key. */
  function Harness({
    pageKey,
    settings,
    shape,
    commit,
  }: {
    pageKey: string;
    settings: Omit<StepSettings, 'paper'>;
    shape: RegionsShape;
    commit: (next: RegionsShape) => void;
  }): React.JSX.Element {
    const paper = usePaperTools(pageKey);
    tools = paper;

    return (
      <StepSettingsContext.Provider value={{ ...settings, paper }}>
        <PaperPanel shape={shape} commit={commit} />
      </StepSettingsContext.Provider>
    );
  }

  function render(
    pageKey: string,
    own: Record<string, unknown> = {},
    shape: RegionsShape = { zones: [] },
    values: Record<string, unknown> = own,
  ) {
    const settings = { values, own, set: vi.fn(), clear: vi.fn(), busy: false };
    const commit = vi.fn();
    act(() =>
      root.render(<Harness pageKey={pageKey} settings={settings} shape={shape} commit={commit} />),
    );
    return { settings, commit };
  }

  const button = (text: string): HTMLButtonElement | undefined =>
    [...container.querySelectorAll('button')].find((candidate) => candidate.textContent === text);

  beforeEach(() => {
    vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
    vi.stubGlobal('ResizeObserver', SizeObserverStandIn);
    container = document.createElement('div');
    document.body.append(container);
    root = createRoot(container);
    tools = null;
  });

  afterEach(() => {
    act(() => root.unmount());
    container.remove();
    vi.unstubAllGlobals();
  });

  it('shows no panel for a step without the paper tools', () => {
    const settings: StepSettings = {
      values: {},
      own: {},
      set: vi.fn(),
      clear: vi.fn(),
      busy: false,
    };

    act(() =>
      root.render(
        <StepSettingsContext.Provider value={settings}>
          <PaperPanel shape={{ zones: [] }} commit={vi.fn()} />
        </StepSettingsContext.Provider>,
      ),
    );

    expect(container.querySelector('[data-testid="paper-tools"]')).toBeNull();
  });

  it('turns the active tool off on a second click', () => {
    render(FIRST_PAGE);

    act(() => button(labels.protect)?.click());
    expect(tools?.active).toBe(PaperAction.Protect);

    act(() => button(labels.protect)?.click());
    expect(tools?.active).toBeNull();
  });

  it('drops the tool when the page changes', () => {
    render(FIRST_PAGE);
    act(() => button(labels.clear)?.click());

    render(SECOND_PAGE);
    expect(tools?.active).toBeNull();
  });

  it('takes back the colour the page picked', () => {
    const { settings } = render(FIRST_PAGE, {
      [PAPER_SURFACE]: PICKED_SURFACE,
      [PAPER_COLOUR]: PICKED,
    });
    expect(container.querySelector('[data-testid="paper-sample"]')?.textContent).toBe(
      labels.sampled(PICKED),
    );

    act(() => button(labels.reset)?.click());
    expect(settings.clear.mock.calls).toEqual([[[PAPER_SURFACE, PAPER_COLOUR]]]);
  });

  it('names no picked colour once the page runs with another paper', () => {
    // One undo took the sampled surface back and left the colour the page picked
    const own = { [PAPER_COLOUR]: PICKED };
    render(FIRST_PAGE, own, { zones: [] }, { ...own, [PAPER_SURFACE]: RECIPE_SURFACE });

    expect(container.querySelector('[data-testid="paper-sample"]')).toBeNull();
    expect(button(labels.reset)).toBeDefined();
  });

  it('takes back the last stroke and counts the strokes', () => {
    const shape = { zones: [], paperMarks: [MARK, { ...MARK, mode: PaperAction.Clean }] };
    const { commit } = render(FIRST_PAGE, {}, shape);

    act(() => button(labels.undo(shape.paperMarks.length))?.click());
    expect(commit).toHaveBeenCalledWith({ zones: [], paperMarks: [MARK] });
  });
});
