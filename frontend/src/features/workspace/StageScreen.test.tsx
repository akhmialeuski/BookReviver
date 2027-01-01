import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, type ReactNode } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { EditorSession } from '@/features/editors/session';
import { images, page, row } from '@/features/pages/fixtures';
import { type BarStep, barStepsOf } from '@/features/processing/barSteps';
import { type ImageSource, SourceKind } from '@/features/processing/compare';
import { processing, recipe, version } from '@/features/processing/fixtures';
import { CompareMode } from '@/features/processing/stageParams';
import type { StripItem } from '@/features/processing/strip';
import type { Processing } from '@/features/processing/useProcessing';
import type { StepWorkspace } from '@/features/processing/useStepWorkspace';
import { StageScreen } from '@/features/workspace/StageScreen';

/**
 * What the screen of a stage tells the compare canvas: the canvas waits for the place of the two pictures only while the
 * rows of the open step are read, and draws them without a place once the read of the rows has failed, and it reads the
 * pictures the pages around the open one are drawn with.
 *
 * The compare canvas, the layout and the page editor are replaced by stand-ins, and the workspace of the step by the
 * state the test gives it, so the test reads the props the screen hands to the canvas. The pages, the rows and the
 * summaries are read from the generated client, which the test replaces by functions that answer at once.
 */

/** The props of the compare canvas that the screen decides. */
interface CanvasProps {
  mode: CompareMode;
  placementPending?: boolean;
  around?: readonly ImageSource[];
}

const mocks = vi.hoisted(() => ({
  compareCanvas: vi.fn<(props: CanvasProps) => void>(),
  workspace: undefined as StepWorkspace | undefined,
  processing: undefined as Processing | undefined,
  editor: null as EditorSession | null,
}));
const sdk = vi.hoisted(() => ({
  book: vi.fn(),
  pages: vi.fn(),
  rows: vi.fn(),
  stages: vi.fn(),
}));

vi.mock('@/api/sdk.gen', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/sdk.gen')>()),
  bookApiV1BooksBookIdGet: sdk.book,
  listPagesApiV1BooksBookIdPagesGet: sdk.pages,
  listStagePagesApiV1BooksBookIdStagesStagePagesGet: sdk.rows,
  listStagesApiV1BooksBookIdStagesGet: sdk.stages,
}));
vi.mock('@/features/editors/CompareCanvas', () => ({
  CompareCanvas: (props: CanvasProps) => {
    mocks.compareCanvas(props);
    return null;
  },
}));
vi.mock('@/features/processing/StageBanners', () => ({ StageBanners: () => null }));
vi.mock('@/features/workspace/CanvasToolbar', () => ({ CanvasToolbar: () => null }));
vi.mock('@/features/workspace/StageWorkspace', () => ({
  StageWorkspace: ({ canvas }: { canvas: ReactNode }) => <>{canvas}</>,
}));
vi.mock('@/features/processing/useProcessing', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/processing/useProcessing')>()),
  useProcessing: () => mocks.processing,
}));
vi.mock('@/features/processing/useStepWorkspace', () => ({
  useStepWorkspace: () => mocks.workspace,
}));
vi.mock('@/features/editors/useEditorSession', () => ({ useEditorSession: () => mocks.editor }));

const BOOK_ID = 'book';
const LIST = { total: 1, page: 1, size: 1000, pages: 1 };
const SAVED = recipe('r1');
const BAR = barStepsOf(SAVED, []);
// The page has a picture before the step and a result of the step, which are two images
const ROW = row('p1', { picture: version('before'), version: version('after') });

/** The state of the rows of the open step that the workspace reports, and what the canvas is told of it. */
interface RowsCase {
  title: string;
  rowsPending: boolean;
  placementPending: boolean;
}

/** The pages of a book of three, which the screen opens on the second. */
const BOOK_PAGES = ['p1', 'p2', 'p3'];
const BOOK_LIST = { ...LIST, total: BOOK_PAGES.length };

/** The picture the open step reads on a page of the book, and the result the step made on it. */
const beforeOf = (id: string): ImageSource => ({
  kind: SourceKind.Iiif,
  url: images(`version-before-${id}`).iiif_info,
});
const afterOf = (id: string): ImageSource => ({
  kind: SourceKind.Iiif,
  url: images(`version-after-${id}`).iiif_info,
});

/** The scan of a page, which the editor of the test lies on. */
const scanOf = (id: string): ImageSource => ({
  kind: SourceKind.Iiif,
  url: images(`scan-${id}`).iiif_info,
});

/** What the screen has open, and the pictures of the next page and of the page before that the canvas is to read. */
interface AroundCase {
  title: string;
  stepOpen: boolean;
  editorOnScan: boolean;
  /** The compare the reader chose, none unless given. */
  compare?: CompareMode;
  /** The page the step has not run on, which has no result, or none. */
  resultless?: string;
  around: readonly ImageSource[];
}

const AROUND_CASES: readonly AroundCase[] = [
  {
    title: 'the picture each step reads while a step is open',
    stepOpen: true,
    editorOnScan: false,
    around: [beforeOf('p3'), beforeOf('p1')],
  },
  {
    title: 'the result of the stage and the picture before it while no step is open',
    stepOpen: false,
    editorOnScan: false,
    around: [beforeOf('p3'), afterOf('p3'), beforeOf('p1'), afterOf('p1')],
  },
  {
    title: 'the scan while an editor on the scan is open',
    stepOpen: true,
    editorOnScan: true,
    around: [scanOf('p3'), scanOf('p1')],
  },
  {
    title: 'the pair of each page that has a result while the open one has none to compare',
    stepOpen: true,
    editorOnScan: false,
    compare: CompareMode.Swipe,
    resultless: 'p2',
    around: [beforeOf('p3'), afterOf('p3'), beforeOf('p1'), afterOf('p1')],
  },
];

const ROWS_CASES: readonly RowsCase[] = [
  {
    title: 'waits for the place while the rows are read',
    rowsPending: true,
    placementPending: true,
  },
  {
    title: 'stops waiting once the read of the rows has failed',
    rowsPending: false,
    placementPending: false,
  },
];

describe('StageScreen', () => {
  let container: HTMLDivElement;
  let root: Root;
  let client: QueryClient;

  /** Read the props the screen handed to the compare canvas the last time it drew it. */
  const lastProps = (): CanvasProps | undefined => mocks.compareCanvas.mock.lastCall?.[0];

  /**
   * Give the workspace of a step of the bar, whose rows are null and are read or not as the case says.
   *
   * @param open - The step the workspace has open.
   * @param rowsPending - Whether the rows of the open step are still read.
   * @returns The workspace the screen gets from its hook.
   */
  function workspaceOf(open: BarStep, rowsPending: boolean): StepWorkspace {
    return {
      steps: BAR,
      open,
      states: new Map(),
      page: null,
      // The rows stay null in both cases: they are not read yet, or their read failed and they never come
      rows: null,
      rowsPending,
      carried: null,
      setCarried: () => undefined,
    };
  }

  /**
   * Give an editor that is open and lies on the scan of each page.
   *
   * @returns The session the screen gets from its hook.
   */
  function editorOnScan(): EditorSession {
    return {
      picture: scanOf('p2'),
      pictureFor: (item: StripItem) => scanOf(item.page.id),
      alwaysOn: true,
      focused: false,
      figure: 'default',
      active: true,
      steps: [],
      choose: vi.fn(),
      hasEdit: false,
      busy: false,
      error: null,
      open: vi.fn(),
      close: vi.fn(),
      auto: vi.fn(),
      reach: null,
      renderCanvas: () => null,
      renderPanel: () => null,
    };
  }

  /**
   * Draw the screen of the Geometry stage.
   *
   * @param stepId - The step the screen has open, if any.
   * @param search - The compare and the page the address names.
   */
  async function render(
    stepId: string | undefined,
    search: { compare?: CompareMode; page?: string } = { compare: CompareMode.Swipe },
  ): Promise<void> {
    await act(async () => {
      root.render(
        <QueryClientProvider client={client}>
          <StageScreen
            bookId={BOOK_ID}
            stage="geometry"
            search={search}
            stepId={stepId}
            onSearchChange={() => undefined}
            onStepChange={() => undefined}
          />
        </QueryClientProvider>,
      );
    });
  }

  beforeEach(() => {
    vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);

    mocks.compareCanvas.mockReset();
    mocks.processing = processing({ bookId: BOOK_ID, recipes: [SAVED], recipe: SAVED });
    mocks.editor = null;

    sdk.book.mockReset().mockResolvedValue({ data: { id: BOOK_ID } });
    sdk.pages.mockReset().mockResolvedValue({ data: { ...LIST, items: [page('p1')] } });
    sdk.rows.mockReset().mockResolvedValue({ data: { ...LIST, items: [ROW] } });
    sdk.stages.mockReset().mockResolvedValue({ data: { ...LIST, items: [] } });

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

  it.each(ROWS_CASES)('$title', async ({ rowsPending, placementPending }) => {
    const open = BAR[0];
    if (open === undefined) {
      throw new Error('The recipe of the test has no step.');
    }
    mocks.workspace = workspaceOf(open, rowsPending);

    await render(open.stepId);

    // The canvas compares the two pictures once the page and its row are read, and only then does the screen decide
    await vi.waitFor(() => expect(lastProps()?.mode).toBe(CompareMode.Swipe));
    expect(lastProps()?.placementPending).toBe(placementPending);
  });

  it.each(AROUND_CASES)(
    'reads before a turn $title',
    async ({ stepOpen, editorOnScan: editorOpen, compare, resultless, around }) => {
      const open = BAR[0];
      if (open === undefined) {
        throw new Error('The recipe of the test has no step.');
      }
      mocks.workspace = { ...workspaceOf(open, false), open: stepOpen ? open : null };
      mocks.editor = editorOpen ? editorOnScan() : null;

      sdk.pages.mockResolvedValue({
        data: {
          ...BOOK_LIST,
          items: BOOK_PAGES.map((id, position) => page(id, { position })),
        },
      });
      sdk.rows.mockResolvedValue({
        data: {
          ...BOOK_LIST,
          items: BOOK_PAGES.map((id) =>
            row(id, {
              picture: version(`before-${id}`),
              version: id === resultless ? null : version(`after-${id}`),
            }),
          ),
        },
      });

      await render(stepOpen ? open.stepId : undefined, { compare, page: 'p2' });

      // The pages around are known once the pages and their rows are read
      await vi.waitFor(() => expect(lastProps()?.around).toEqual(around));
    },
  );
});
