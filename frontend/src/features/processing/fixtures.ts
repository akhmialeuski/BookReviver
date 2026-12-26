import type {
  PageStepSettingsSchema,
  PageVersionSchema,
  ProcessorSchema,
  RecipeSchema,
  ScanSchema,
  StepSchema,
} from '@/api';
import { images } from '@/features/pages/fixtures';
import type { PageValues } from '@/features/processing/pageSettings';
import { draftOf } from '@/features/processing/recipe';
import type { Processing } from '@/features/processing/useProcessing';

/**
 * Processors, recipes and versions as the tests of the processing workspace build them: the parameter schemas are the
 * ones the real plugins give, so the forms are tested on what they will draw.
 */

/** The JSON Schema of `geometry.deskew`, as its parameter model writes it. */
export const DESKEW_PARAMETERS = {
  additionalProperties: false,
  description: 'How far and how surely the page is turned.\n\n:ivar max_angle: Largest angle.',
  properties: {
    max_angle: {
      default: 5.0,
      description: 'Largest angle in degrees to look for, each way',
      exclusiveMinimum: 0,
      maximum: 45,
      title: 'Largest slant',
      type: 'number',
    },
    min_confidence: {
      default: 0.3,
      description: 'Confidence below which the page is left as it is',
      maximum: 1,
      minimum: 0,
      title: 'Least confidence',
      type: 'number',
    },
  },
  title: 'DeskewParams',
  type: 'object',
};

const MAX_ANGLE_FIELD = {
  default: 5.0,
  description: 'Largest angle in degrees to look for, each way',
  exclusiveMinimum: 0,
  maximum: 45,
  title: 'Largest slant',
  type: 'number',
};

const MIN_CONFIDENCE_FIELD = {
  default: 0.3,
  description: 'Confidence below which the page is left as it is',
  maximum: 1,
  minimum: 0,
  title: 'Least confidence',
  type: 'number',
};

/**
 * The JSON Schema of `geometry.deskew` with its methods, as its parameter model writes it: a `oneOf` of one schema for
 * each method, which the form draws as a choice of the method and the fields of the chosen one.
 */
export const DESKEW_METHODS_PARAMETERS = {
  $defs: {
    BaselinesParams: {
      additionalProperties: false,
      properties: {
        max_angle: MAX_ANGLE_FIELD,
        min_confidence: MIN_CONFIDENCE_FIELD,
        method: {
          const: 'baselines',
          default: 'baselines',
          description: 'The median slope of the lines of text',
          title: 'Method',
          type: 'string',
        },
        min_lines: {
          default: 3,
          description: 'Fewest lines of text the angle is taken from, or the page is left as it is',
          maximum: 100,
          minimum: 1,
          title: 'Fewest lines',
          type: 'integer',
        },
      },
      title: 'Baselines of the text',
      type: 'object',
    },
    HoughParams: {
      additionalProperties: false,
      properties: {
        max_angle: MAX_ANGLE_FIELD,
        min_confidence: MIN_CONFIDENCE_FIELD,
        method: {
          const: 'hough',
          default: 'hough',
          description:
            'The slope of the long straight lines, such as the rules and the frames of tables',
          title: 'Method',
          type: 'string',
        },
        min_line_share: {
          default: 0.3,
          description: 'Shortest line that counts, as a share of the width of the page',
          exclusiveMinimum: 0,
          maximum: 1,
          title: 'Shortest line',
          type: 'number',
        },
      },
      title: 'Long straight lines',
      type: 'object',
    },
    ProjectionParams: {
      additionalProperties: false,
      properties: {
        max_angle: MAX_ANGLE_FIELD,
        min_confidence: MIN_CONFIDENCE_FIELD,
        method: {
          const: 'projection',
          default: 'projection',
          description: 'The angle that piles the ink of the lines into the fewest rows',
          title: 'Method',
          type: 'string',
        },
      },
      title: 'Projection of the ink',
      type: 'object',
    },
  },
  description:
    'The method of the search and its parameters, the projection of the ink when none is named.',
  oneOf: [
    { $ref: '#/$defs/ProjectionParams' },
    { $ref: '#/$defs/HoughParams' },
    { $ref: '#/$defs/BaselinesParams' },
  ],
  title: 'DeskewParams',
};

/** The JSON Schema of `split.spread`, as its parameter model writes it. */
export const SPREAD_PARAMETERS = {
  additionalProperties: false,
  description: 'Where the gutter is looked for.',
  properties: {
    search_band: {
      default: 0.3,
      description: 'Fraction of the width, in the middle, to search',
      exclusiveMinimum: 0,
      maximum: 1,
      title: 'Search width',
      type: 'number',
    },
    overlap_px: {
      default: 0,
      description: 'Pixels each half reaches over the cut',
      minimum: 0,
      title: 'Overlap',
      type: 'integer',
    },
    min_confidence: {
      default: 0.1,
      description: 'Confidence of the found gutter below which the cut is marked for a check',
      maximum: 1,
      minimum: 0,
      title: 'Least confidence',
      type: 'number',
    },
  },
  title: 'SpreadParams',
  type: 'object',
};

const BINARIZE_COMMON = {
  mode: {
    default: 'bw',
    description: 'What the page is made into',
    enum: ['bw', 'gray', 'color', 'mixed'],
    title: 'Output',
    type: 'string',
  },
  thickness: {
    default: 0,
    description: 'Thinner strokes below zero, thicker above',
    maximum: 50,
    minimum: -50,
    title: 'Stroke thickness',
    type: 'integer',
  },
  smooth: {
    default: false,
    description: 'Round the staircase of the edges of letters',
    title: 'Smooth edges',
    type: 'boolean',
  },
};

const BINARIZE_WINDOW = {
  default: 41,
  description: 'Side of the neighbourhood the threshold is worked out in, in pixels of the scan',
  maximum: 301,
  minimum: 3,
  title: 'Window, px',
  type: 'integer',
};

/**
 * The JSON Schema of `cleanup.binarize` as its parameter model writes it, cut to three of its eight methods: a `oneOf` over
 * the method, with the fields of each method in its own definition.
 */
export const BINARIZE_PARAMETERS = {
  $defs: {
    OtsuParams: {
      additionalProperties: false,
      properties: {
        ...BINARIZE_COMMON,
        method: { const: 'otsu', default: 'otsu', title: 'Method', type: 'string' },
      },
      title: 'Otsu',
      type: 'object',
    },
    SauvolaParams: {
      additionalProperties: false,
      properties: {
        ...BINARIZE_COMMON,
        window: BINARIZE_WINDOW,
        k: {
          default: 0.2,
          description: 'How far under the mean of the neighbourhood the threshold lies',
          maximum: 1,
          minimum: -1,
          title: 'Coefficient k',
          type: 'number',
        },
        method: { const: 'sauvola', default: 'sauvola', title: 'Method', type: 'string' },
      },
      title: 'Sauvola',
      type: 'object',
    },
    SuParams: {
      additionalProperties: false,
      properties: {
        ...BINARIZE_COMMON,
        window: BINARIZE_WINDOW,
        method: { const: 'su', default: 'su', title: 'Method', type: 'string' },
      },
      title: 'Su',
      type: 'object',
    },
  },
  description: 'The method of the binarization and its parameters, Sauvola when none is named.',
  oneOf: [
    { $ref: '#/$defs/OtsuParams' },
    { $ref: '#/$defs/SauvolaParams' },
    { $ref: '#/$defs/SuParams' },
  ],
  title: 'BinarizeParams',
};

/** The margin fields of `geometry.normalize`, which the server counts in millimetres. */
const MARGINS_PARAMETERS = {
  additionalProperties: false,
  properties: {
    margin_top: {
      default: 10,
      description: 'Margin at the top, in millimetres of the paper',
      maximum: 50,
      minimum: 0,
      title: 'Top margin, mm',
      type: 'number',
    },
    margin_inner: {
      default: 15,
      description:
        'Margin at the gutter, in millimetres of the paper; the left margin when the margins are by left and right',
      maximum: 50,
      minimum: 0,
      title: 'Inner margin, mm',
      type: 'number',
    },
  },
  title: 'NormalizeParams',
  type: 'object',
};

/** A processor of the catalogue. */
export function processor(key: string, overrides: Partial<ProcessorSchema> = {}): ProcessorSchema {
  return {
    key,
    version: '1',
    title: key,
    summary: '',
    stage: 'geometry',
    scope: 'page',
    outputs: ['image'],
    parameters: {},
    editor: 'none',
    pool: 'cpu',
    after: [],
    before: [],
    requires_after: [],
    required_in_recipe: '',
    book_fields: [],
    paper_tools: false,
    reading_order: false,
    model_parameter: '',
    ...overrides,
  };
}

/** `geometry.normalize`, with its margin fields alone. */
export function margins(overrides: Partial<ProcessorSchema> = {}): ProcessorSchema {
  return processor('geometry.normalize', {
    title: 'Margins',
    parameters: MARGINS_PARAMETERS,
    editor: 'content-box',
    book_fields: ['page_width', 'page_height'],
    ...overrides,
  });
}

/** `geometry.deskew`. */
export function deskew(overrides: Partial<ProcessorSchema> = {}): ProcessorSchema {
  return processor('geometry.deskew', {
    title: 'Deskew',
    parameters: DESKEW_PARAMETERS,
    editor: 'rotation',
    ...overrides,
  });
}

/** `geometry.deskew` with the methods the processor offers. */
export function deskewMethods(overrides: Partial<ProcessorSchema> = {}): ProcessorSchema {
  return deskew({ parameters: DESKEW_METHODS_PARAMETERS, ...overrides });
}

/** `cleanup.binarize`, whose form shows the fields of the method that is chosen. */
export function binarize(overrides: Partial<ProcessorSchema> = {}): ProcessorSchema {
  return processor('cleanup.binarize', {
    title: 'Binarize',
    stage: 'cleanup',
    parameters: BINARIZE_PARAMETERS,
    editor: 'regions',
    ...overrides,
  });
}

/**
 * The JSON Schema of `layout.blocks`, as its parameter model writes it: a `oneOf` of the Heron model and the classical
 * analysis of Tesseract, and the places of the page numbers as a list the book fills in.
 */
export const LAYOUT_PARAMETERS = {
  $defs: {
    ClassicalParams: {
      additionalProperties: false,
      properties: {
        language: {
          default: 'rus',
          description: 'Local Tesseract model. Downloaded once on first use.',
          oneOf: [
            {
              const: 'rus',
              title: 'Russian',
            },
            {
              const: 'eng',
              title: 'English',
            },
            {
              const: 'bel',
              title: 'Belarusian',
            },
            {
              const: 'ukr',
              title: 'Ukrainian',
            },
          ],
          title: 'Language',
          type: 'string',
        },
        overlap: {
          default: 0.5,
          description:
            'Drop a found block when a pinned block holds more than this share of it. Docling Heron also drops the weaker of two blocks that share more than this share of their union.',
          maximum: 1,
          minimum: 0,
          title: 'Maximum shared area',
          type: 'number',
        },
        protect_blocks: {
          default: true,
          description:
            'Keep the original pixels inside the pictures found on the page during paper correction.',
          title: 'Protect detected pictures',
          type: 'boolean',
        },
        trace_pictures: {
          default: false,
          description:
            'Trace artwork contours and leave enclosed paper available for text processing.',
          title: 'Trace continuous tones inside pictures',
          type: 'boolean',
        },
        book_page_numbers: {
          default: true,
          description:
            'Read the numbers at the head and the foot of the page, find where the book prints its numbers from the pages numbered in Order, and name the number in that place on every page, cutting it out of an ornament it touches. Until the book is measured, a run goes over the pages twice when they print numbers.',
          title: 'Page numbers by the book',
          type: 'boolean',
        },
        page_number_places: {
          description:
            'Where the pages print their number, as shares of the page. Leave empty to find them by the book.',
          items: {
            $ref: '#/$defs/NumberPlace',
          },
          title: 'Page number places',
          type: 'array',
        },
        method: {
          const: 'classical',
          default: 'classical',
          description:
            'Tesseract finds the columns, the pictures and the rules by the white space between them, without a neural model. It tells footnotes apart by the size of their type only.',
          title: 'Method',
          type: 'string',
        },
        footnote_share: {
          default: 0.9,
          description:
            'Lines at the foot of a text block in the lower half of the page set closer together than this share of the lines of the body are a footnote.',
          exclusiveMinimum: 0,
          maximum: 1,
          title: 'Footnote line pitch, share of the body',
          type: 'number',
        },
        fragment_lines: {
          default: 3.0,
          description:
            'A picture or a rule smaller than this many lines of the body on both sides is left out as a fragment of ink.',
          minimum: 0,
          title: 'Smallest picture, lines',
          type: 'number',
        },
      },
      title: 'Classical',
      type: 'object',
    },
    HeronParams: {
      additionalProperties: false,
      properties: {
        overlap: {
          default: 0.5,
          description:
            'Drop a found block when a pinned block holds more than this share of it. Docling Heron also drops the weaker of two blocks that share more than this share of their union.',
          maximum: 1,
          minimum: 0,
          title: 'Maximum shared area',
          type: 'number',
        },
        protect_blocks: {
          default: true,
          description:
            'Keep the original pixels inside the pictures found on the page during paper correction.',
          title: 'Protect detected pictures',
          type: 'boolean',
        },
        trace_pictures: {
          default: false,
          description:
            'Trace artwork contours and leave enclosed paper available for text processing.',
          title: 'Trace continuous tones inside pictures',
          type: 'boolean',
        },
        book_page_numbers: {
          default: true,
          description:
            'Read the numbers at the head and the foot of the page, find where the book prints its numbers from the pages numbered in Order, and name the number in that place on every page, cutting it out of an ornament it touches. Until the book is measured, a run goes over the pages twice when they print numbers.',
          title: 'Page numbers by the book',
          type: 'boolean',
        },
        page_number_places: {
          description:
            'Where the pages print their number, as shares of the page. Leave empty to find them by the book.',
          items: {
            $ref: '#/$defs/NumberPlace',
          },
          title: 'Page number places',
          type: 'array',
        },
        method: {
          const: 'heron',
          default: 'heron',
          description:
            'A neural model finds and names every block. It is downloaded once. Without it, choose the classical method.',
          title: 'Method',
          type: 'string',
        },
        confidence: {
          default: 0.6,
          description: 'Drop a block the model is less sure of than this, from 0 to 1.',
          exclusiveMinimum: 0,
          maximum: 1,
          title: 'Minimum model confidence',
          type: 'number',
        },
      },
      title: 'Docling Heron',
      type: 'object',
    },
    NumberPlace: {
      additionalProperties: false,
      properties: {
        side: {
          $ref: '#/$defs/PageSide',
          title: 'Side',
        },
        left: {
          maximum: 1,
          minimum: 0,
          title: 'Left',
          type: 'number',
        },
        top: {
          maximum: 1,
          minimum: 0,
          title: 'Top',
          type: 'number',
        },
        width: {
          exclusiveMinimum: 0,
          maximum: 1,
          title: 'Width',
          type: 'number',
        },
        height: {
          exclusiveMinimum: 0,
          maximum: 1,
          title: 'Height',
          type: 'number',
        },
      },
      required: ['side', 'left', 'top', 'width', 'height'],
      title: 'Page number place',
      type: 'object',
    },
    PageSide: {
      description:
        'Which side of an open book a page lies on, which its place in the book decides.',
      enum: ['left', 'right'],
      title: 'PageSide',
      type: 'string',
    },
  },
  description:
    'The method that finds the blocks and its parameters, Docling Heron when none is named.',
  oneOf: [
    {
      $ref: '#/$defs/HeronParams',
    },
    {
      $ref: '#/$defs/ClassicalParams',
    },
  ],
  title: 'LayoutParams',
};

/** `layout.blocks`, whose form shows the fields of the method that is chosen and leaves the number places to the book. */
export function layout(overrides: Partial<ProcessorSchema> = {}): ProcessorSchema {
  return processor('layout.blocks', {
    title: 'Layout',
    stage: 'layout',
    parameters: LAYOUT_PARAMETERS,
    editor: 'regions',
    book_fields: ['page_number_places'],
    reading_order: true,
    ...overrides,
  });
}

/** `split.spread`. */
export function spread(overrides: Partial<ProcessorSchema> = {}): ProcessorSchema {
  return processor('split.spread', {
    title: 'Spread',
    stage: 'page-split',
    scope: 'split',
    parameters: SPREAD_PARAMETERS,
    editor: 'line',
    ...overrides,
  });
}

/** `split.auto`, which decides for each scan and reads the choice a reader made for it. */
export function autoSplit(overrides: Partial<ProcessorSchema> = {}): ProcessorSchema {
  return processor('split.auto', {
    title: 'Automatic split',
    stage: 'page-split',
    scope: 'split',
    editor: 'split',
    ...overrides,
  });
}

/** `split.none`. */
export function whole(overrides: Partial<ProcessorSchema> = {}): ProcessorSchema {
  return processor('split.none', { title: 'Whole scan', stage: 'page-split', ...overrides });
}

/** A step of a recipe, whose identifier is named by its processor unless a test gives another. */
export function step(processorKey: string, overrides: Partial<StepSchema> = {}): StepSchema {
  return {
    processor_key: processorKey,
    params: {},
    enabled: true,
    step_id: `id-${processorKey}`,
    ...overrides,
  };
}

/** A recipe of a stage. */
export function recipe(id: string, overrides: Partial<RecipeSchema> = {}): RecipeSchema {
  return {
    id,
    stage: 'geometry',
    kind: 'text',
    steps: [step('geometry.deskew', { params: { max_angle: 5, min_confidence: 0.3 } })],
    profile_id: null,
    created_at: '2026-10-01T00:00:00Z',
    updated_at: '2026-10-01T00:00:00Z',
    ...overrides,
  };
}

/** A version of a page, which names the step the fixture of a step of its processor has, unless told otherwise. */
export function version(id: string, overrides: Partial<PageVersionSchema> = {}): PageVersionSchema {
  const processor = overrides.processor ?? { key: 'geometry.deskew', version: '1' };
  return {
    id,
    page_id: 'page',
    stage: 'geometry',
    processor,
    step_id: `id-${processor.key}`,
    input_id: null,
    params: { max_angle: 5, min_confidence: 0.3 },
    transform: { kind: 'rotate', angle: 0, matrix: null, quad: null, mesh_key: null },
    data: {},
    review: null,
    state: 'ready',
    scale: 'full',
    edit_hash: '',
    origin: 'auto',
    tiles_ready: true,
    error: '',
    images: images(`version-${id}`),
    preview: null,
    text: null,
    created_at: '2026-10-01T00:00:00Z',
    mark: null,
    comment: '',
    ...overrides,
  };
}

/** A scan of a source with the size of its image. */
export function scan(id: string, widthPx: number, heightPx: number): ScanSchema {
  return {
    id,
    source_id: 'source',
    number: 0,
    source_label: '',
    facts: {
      width_px: widthPx,
      height_px: heightPx,
      color_mode: 'gray',
      dpi_x: null,
      dpi_y: null,
      bits_per_component: 8,
      image_format: 'PNG',
      width_mm: null,
      height_mm: null,
      has_text_layer: false,
      extra: {},
    },
    images: images(`scan-${id}`),
  };
}

/** The processing state of a screen, idle and clean, with any part of it changed. */
export function processing(overrides: Partial<Processing> = {}): Processing {
  const saved = recipe('r1');
  return {
    bookId: 'book',
    stage: 'geometry',
    available: true,
    ready: true,
    failed: false,
    catalogue: [deskew()],
    recipes: [saved],
    recipe: saved,
    chooseRecipe: () => undefined,
    steps: draftOf(saved),
    openId: undefined,
    open: () => undefined,
    dirty: false,
    valid: true,
    invalidSteps: new Set(),
    orderMode: 'usual',
    setOrderMode: () => undefined,
    orderIssues: new Map(),
    refused: [],
    missing: [],
    savable: true,
    refusalOf: () => undefined,
    restoreOrder: () => undefined,
    loadSteps: () => undefined,
    move: () => undefined,
    toggle: () => undefined,
    remove: () => undefined,
    change: () => undefined,
    reset: () => undefined,
    discard: () => undefined,
    ...overrides,
  };
}

/**
 * The open page of a book of a hundred text pages, with what it and the parts of the pages have for the steps.
 *
 * @param overrides What a test changes of the values.
 */
export function pageValues(overrides: Partial<PageValues> = {}): PageValues {
  return {
    bookId: 'book',
    stage: 'geometry',
    page: { id: 'page-143', name: 'p. 143' },
    settings: [],
    selected: [],
    sides: { odd: 50, even: 50 },
    groups: [],
    ...overrides,
  };
}

/**
 * The settings of one step as the server lists them for a page.
 *
 * @param stepId The step.
 * @param overrides What a test changes of the entry.
 */
export function stepSettings(
  stepId: string,
  overrides: Partial<PageStepSettingsSchema> = {},
): PageStepSettingsSchema {
  return {
    step_id: stepId,
    params: {},
    parts: [],
    effective: {},
    updated_at: null,
    ...overrides,
  };
}
