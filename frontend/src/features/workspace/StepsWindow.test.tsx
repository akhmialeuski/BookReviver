import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { row } from '@/features/pages/fixtures';
import { deskew, processing, processor, recipe, step } from '@/features/processing/fixtures';
import { draftOf } from '@/features/processing/recipe';
import { profilePage } from '@/features/profiles/fixtures';
import { StepsWindow } from '@/features/workspace/StepsWindow';

/**
 * The window of the gear: the recipe bar the panel shows, the list of the steps of the recipe, which `StepList` tests, and
 * the buttons for profiles. What the bar does is tested in `RecipeBar`, so the window is tested for drawing it, and only it,
 * to save the draft.
 *
 * Radix measures a switch, which jsdom cannot, so the observer it asks for is given a stand-in.
 */

const sdk = vi.hoisted(() => ({
  stages: vi.fn(),
  profiles: vi.fn(),
}));

vi.mock('@/api/sdk.gen', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/sdk.gen')>()),
  listStagesApiV1BooksBookIdStagesGet: sdk.stages,
  listProfilesApiV1BooksBookIdRecipeProfilesGet: sdk.profiles,
}));
vi.mock('@/features/profiles/ProfileLibraryPanel', () => ({ ProfileLibraryPanel: () => null }));

class SizeObserverStandIn {
  observe(): void {}
  unobserve(): void {}
  disconnect(): void {}
}

const SAVED = recipe('r1', {
  steps: [
    step('geometry.perspective', { step_id: 'a' }),
    step('geometry.deskew', { step_id: 'b' }),
    step('geometry.deskew', { step_id: 'c', enabled: false }),
  ],
});
const CATALOGUE = [
  processor('geometry.perspective', {
    title: 'Perspective',
    summary: 'Makes the sheet a rectangle',
  }),
  deskew({ title: 'Deskew' }),
];

describe('StepsWindow', () => {
  let container: HTMLDivElement;
  let root: Root;
  let client: QueryClient;

  function render(overrides: Parameters<typeof processing>[0] = {}): void {
    act(() =>
      root.render(
        <QueryClientProvider client={client}>
          <StepsWindow
            processing={processing({
              catalogue: CATALOGUE,
              recipe: SAVED,
              recipes: [SAVED],
              steps: draftOf(SAVED),
              ...overrides,
            })}
            rows={[row('a', { recipe_id: 'r1', status: 'fresh' })]}
          />
        </QueryClientProvider>,
      ),
    );
  }

  const byId = (id: string): HTMLElement | null =>
    document.body.querySelector<HTMLElement>(`[data-testid="${id}"]`);
  const rowsOf = (): HTMLElement[] => [
    ...document.body.querySelectorAll<HTMLElement>('[data-testid="recipe-step"]'),
  ];

  async function open(): Promise<void> {
    await act(async () => {
      byId('steps-gear')?.click();
    });
  }

  beforeEach(() => {
    vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
    vi.stubGlobal('ResizeObserver', SizeObserverStandIn);
    sdk.profiles.mockResolvedValue(profilePage([]));
    sdk.stages.mockResolvedValue({ data: { items: [], total: 0, page: 1, size: 50, pages: 1 } });
    container = document.createElement('div');
    document.body.append(container);
    root = createRoot(container);
    client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  });

  afterEach(() => {
    act(() => root.unmount());
    container.remove();
    client.clear();
    vi.unstubAllGlobals();
  });

  describe('focus after closing the steps window', () => {
    async function closeBeforeFocusReturns(): Promise<void> {
      vi.useFakeTimers();
      render();
      await open();
      await act(async () => vi.runOnlyPendingTimersAsync());
      act(() => byId('steps-gear')?.click());
      expect(byId('steps-window')).toBeNull();
    }

    afterEach(() => {
      vi.useRealTimers();
    });

    it('keeps focus in the profile menu if it has already opened', async () => {
      await closeBeforeFocusReturns();
      const item = document.createElement('button');
      container.append(item);
      item.focus();
      await act(async () => vi.runOnlyPendingTimersAsync());
      expect(document.activeElement).toBe(item);
    });

    it('returns to the gear when focus is free', async () => {
      await closeBeforeFocusReturns();
      await act(async () => vi.runOnlyPendingTimersAsync());
      expect(document.activeElement).toBe(byId('steps-gear'));
    });
  });

  it('is closed until the gear is pressed, and then names the stage and lists the steps in order, with no form of settings', async () => {
    render();
    expect(byId('steps-window')).toBeNull();

    await open();

    expect(byId('steps-window')?.textContent).toContain('Steps of Geometry');
    expect(rowsOf().map((entry) => entry.getAttribute('data-processor'))).toEqual([
      'geometry.perspective',
      'geometry.deskew',
      'geometry.deskew',
    ]);
    expect(byId('steps-window')?.querySelector('form')).toBeNull();
    expect(byId('steps-window')?.querySelector('[data-testid="field-values"]')).toBeNull();
  });

  it('draws the recipe bar of the panel above the list of the steps, and no bar of its own to save', async () => {
    render();
    await open();

    const dialog = byId('steps-window');
    const bar = dialog?.querySelector('[data-testid="recipe-bar"]');
    expect(bar).not.toBeNull();
    expect(bar?.querySelector('[data-testid="profile-button"]')).not.toBeNull();
    expect(
      bar?.compareDocumentPosition(rowsOf()[0] as Node) === Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBe(true);
    expect(dialog?.querySelectorAll('[data-testid="recipe-bar"]')).toHaveLength(1);
  });

  it('shows the amber row that saves only while the draft differs from the saved recipe, inside the bar', async () => {
    render();
    await open();
    expect(byId('recipe-save-bar')).toBeNull();

    render({ dirty: true });
    expect(byId('recipe-bar')?.contains(byId('recipe-save-bar'))).toBe(true);
    expect(byId('recipe-save-bar')?.textContent).toContain('not saved');
    expect(byId('recipe-stale-warning')?.textContent).toContain('1 page');
  });

  it('offers to keep the steps as a profile and to reset them', async () => {
    render();
    await open();

    expect(byId('steps-window')?.textContent).toContain('Save as profile');
    expect(byId('steps-window')?.textContent).not.toContain('Apply profile');
    expect(byId('steps-reset')?.textContent).toContain('Reset to the default steps');
  });

  // A draft that could not be saved opens no dialog whose button stays disabled with no word why
  it.each([
    { savable: true, disabled: false },
    { savable: false, disabled: true },
  ])(
    'offers to keep the steps as a profile only while the recipe could be saved: $savable',
    async ({ savable, disabled }) => {
      render({ savable });
      await open();

      expect(byId('profile-save-open')).toHaveProperty('disabled', disabled);
    },
  );
});
