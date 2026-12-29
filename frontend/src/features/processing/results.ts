import type { RJSFSchema } from '@rjsf/utils';
import type { PageVersionSchema } from '@/api';
import { methodsOf } from '@/features/processing/schema';
import {
  type LayoutBlock,
  type MeshShape,
  type QuadShape,
  type RectShape,
  readBlocks,
  readMesh,
  readQuad,
  readRect,
  readZone,
  type Size,
  type ZoneShape,
} from '@/features/processing/shapes';

/**
 * What a step did to a page, read from the data of its version, and the history of the results a stage has made on a
 * page.
 *
 * The data of a version is a map the processor fills, so each value is read as the number or the flag it should be and
 * is left out when it is not, rather than shown as it came.
 */

/** What the step of a version found on its page; a fact the step did not report is null. */
export interface PageResult {
  /** The angle in degrees the page was turned by. */
  angle: number | null;
  /** How sure the step is of what it found, from 0 to 1. */
  confidence: number | null;
  /** Whether the step left the image as it was. */
  skipped: boolean;
  /** The distance in pixels of the cut from the left edge of the scan. */
  cutX: number | null;
  /** The distance in pixels of the cut from the left edge at the top row, which is not the bottom one for a slanted cut. */
  cutTopX: number | null;
  /** The distance in pixels of the cut from the left edge at the bottom row of the scan. */
  cutBottomX: number | null;
  /** The pixels each half reaches over the cut. */
  overlapPx: number | null;
  /** How many pages the scan was split into, one or two. */
  pages: number | null;
  /** The angle of the cut from the vertical in degrees, positive when it leans right going down. */
  slantDeg: number | null;
  /** The corners of the sheet the step found, in the pixels of the full image it read. */
  quad: QuadShape | null;
  /** The frame of the content the step found, in the pixels of the full image it read. */
  frame: RectShape | null;
  /** The curves along the first and the last lines the dewarping followed, in the pixels of the full image it read. */
  mesh: MeshShape | null;
  /** How far the lines were bent, in pixels for each thousand of the width of the page. */
  bend: number | null;
  /** How many lines of text or edges of the sheet the dewarping followed. */
  lines: number | null;
  /** The width in pixels of the full image the step read, which its edit is drawn on. */
  sourceWidthPx: number | null;
  /** The height in pixels of the full image the step read. */
  sourceHeightPx: number | null;
  /** The method that parted the ink from the paper, as the server names it. */
  method: string | null;
  /** The threshold of the page, for a method that has one for the whole page. */
  threshold: number | null;
  /** The picture zones the step found, in the pixels of the full image it read, or null when it did not look for any. */
  zones: ZoneShape[] | null;
  /** The blocks of the page in reading order, in the pixels of the full image the step read, or null when it records none. */
  blocks: LayoutBlock[] | null;
  /** How many specks the step removed. */
  specks: number | null;
  /** The box of the content the step placed on the page, in the pixels of the full image it read. */
  contentBox: RectShape | null;
  /** The box of the content grown by the margins of the page, in the pixels of the full image the step read. */
  marginBox: RectShape | null;
  /** The page of the book the step made, round the box where it placed it, in the pixels of the full image it read. */
  sheetBox: RectShape | null;
  /** Where the alignment laid the box in the room the margins leave, across and down the page. */
  sheetAnchors: SheetAnchors | null;
  /** The pixels of the full image the step read in a millimetre of the margins, which a distance on it is divided by. */
  marginPixelsPerMm: number | null;
  /** The setting that holds the margin of each side of the page, which depends on the side of the book. */
  marginSettings: MarginSettings | null;
}

/** The sides of a page that have a margin. */
export const MARGIN_SIDES = ['left', 'top', 'right', 'bottom'] as const;

/** One side of a page that has a margin (derived from {@link MARGIN_SIDES}). */
export type MarginSide = (typeof MARGIN_SIDES)[number];

/** The name of the setting that holds the margin of each side of the page. */
export type MarginSettings = Readonly<Record<MarginSide, string>>;

/** Where the alignment laid a box in the room along one axis: against the margin before it, in the middle, or after. */
export const SHEET_ANCHORS = ['start', 'center', 'end'] as const;

/** One place of a box in the room along an axis (derived from {@link SHEET_ANCHORS}). */
export type SheetAnchor = (typeof SHEET_ANCHORS)[number];

/** Where the alignment laid the box, across the page and down it. */
export interface SheetAnchors {
  across: SheetAnchor;
  down: SheetAnchor;
}

function isSheetAnchor(value: unknown): value is SheetAnchor {
  return SHEET_ANCHORS.some((anchor) => anchor === value);
}

/** Read the anchors the step records across then down, or null when it recorded none. */
function sheetAnchorsOf(value: unknown): SheetAnchors | null {
  if (!Array.isArray(value)) {
    return null;
  }

  const [across, down] = value;
  return isSheetAnchor(across) && isSheetAnchor(down) ? { across, down } : null;
}

function marginSettingsOf(value: unknown): MarginSettings | null {
  const record = recordOf(value);
  const names = MARGIN_SIDES.map((side) => record?.[side]);
  return names.every((name) => typeof name === 'string')
    ? (Object.fromEntries(
        MARGIN_SIDES.map((side, index) => [side, names[index]]),
      ) as MarginSettings)
    : null;
}

function numberOf(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

function recordOf(value: unknown): Record<string, unknown> | null {
  return typeof value === 'object' && value !== null ? (value as Record<string, unknown>) : null;
}

/** The slant of a cut that runs from the top to the bottom row of an image, or null when a number is missing. */
function slantOf(top: number | null, bottom: number | null, height: number | null): number | null {
  if (top === null || bottom === null || height === null) {
    return null;
  }
  return (Math.atan2(bottom - top, Math.max(height - 1, 1)) * 180) / Math.PI;
}

/** Read what the step of a version found. */
export function readResult(version: Pick<PageVersionSchema, 'data'>): PageResult {
  const { data } = version;
  return {
    angle: numberOf(data.angle),
    confidence: numberOf(data.confidence),
    skipped: data.skipped === true,
    cutX: numberOf(data.cut_x),
    cutTopX: numberOf(data.cut_top_x),
    cutBottomX: numberOf(data.cut_bottom_x),
    overlapPx: numberOf(data.overlap_px),
    pages: numberOf(data.pages),
    slantDeg: slantOf(
      numberOf(data.cut_top_x),
      numberOf(data.cut_bottom_x),
      numberOf(data.height_px),
    ),
    quad: readQuad(recordOf(data.quad)),
    frame: readRect(recordOf(data.frame)),
    mesh: readMesh(recordOf(data.mesh)),
    bend: numberOf(data.bend),
    lines: numberOf(data.lines),
    sourceWidthPx: numberOf(data.source_width_px),
    sourceHeightPx: numberOf(data.source_height_px),
    method: typeof data.method === 'string' ? data.method : null,
    threshold: numberOf(data.threshold),
    blocks: readBlocks(data.layout_blocks),
    zones: Array.isArray(data.zones)
      ? data.zones.map(readZone).filter((zone) => zone !== null)
      : null,
    specks: numberOf(data.specks),
    contentBox: readRect(recordOf(data.content_box)),
    marginBox: readRect(recordOf(data.margin_box)),
    sheetBox: readRect(recordOf(data.sheet_box)),
    sheetAnchors: sheetAnchorsOf(data.sheet_anchors),
    marginPixelsPerMm: numberOf(data.margin_pixels_per_mm),
    marginSettings: marginSettingsOf(data.margin_params),
  };
}

/** Give the size of the full image a step read, or null when the step did not say. */
export function sourceSize(result: PageResult | null): Size | null {
  return result === null || result.sourceWidthPx === null || result.sourceHeightPx === null
    ? null
    : { width: result.sourceWidthPx, height: result.sourceHeightPx };
}

/**
 * Read what the steps of a stage found on a page, put together: each fact is the one the last step that reports it found.
 *
 * A stage of several steps keeps the version of each, and the version the stage stands on is the last. What the first
 * steps found, such as the angle the deskew turned the page by, is not in it, so the facts a step does not report are
 * taken from the nearest step before it that does. The confidence is the last step's, and the page is left as it was only
 * when every step left it.
 *
 * @param chain The versions that made the current one, the first step first.
 * @returns What the steps found, or null for no versions.
 */
export function readChainResult(
  chain: readonly Pick<PageVersionSchema, 'data'>[],
): PageResult | null {
  const results = chain.map(readResult);
  const last = results.at(-1);
  if (last === undefined) {
    return null;
  }

  const nearest = <K extends keyof PageResult>(key: K): PageResult[K] =>
    results.findLast((result) => result[key] !== null)?.[key] ?? last[key];

  return {
    angle: nearest('angle'),
    confidence: last.confidence,
    skipped: results.every((result) => result.skipped),
    cutX: nearest('cutX'),
    cutTopX: nearest('cutTopX'),
    cutBottomX: nearest('cutBottomX'),
    overlapPx: nearest('overlapPx'),
    pages: nearest('pages'),
    slantDeg: nearest('slantDeg'),
    quad: nearest('quad'),
    frame: nearest('frame'),
    mesh: nearest('mesh'),
    bend: nearest('bend'),
    lines: nearest('lines'),
    sourceWidthPx: last.sourceWidthPx,
    sourceHeightPx: last.sourceHeightPx,
    method: nearest('method'),
    threshold: nearest('threshold'),
    blocks: nearest('blocks'),
    zones: nearest('zones'),
    specks: nearest('specks'),
    contentBox: nearest('contentBox'),
    marginBox: nearest('marginBox'),
    sheetBox: nearest('sheetBox'),
    sheetAnchors: nearest('sheetAnchors'),
    marginPixelsPerMm: nearest('marginPixelsPerMm'),
    marginSettings: nearest('marginSettings'),
  };
}

/** One result of a stage on a page, and whether it is the one the stage stands on now. */
export interface HistoryEntry {
  version: PageVersionSchema;
  current: boolean;
}

/**
 * List the results of a page that a reader may go back to, the newest first.
 *
 * Only a ready result of a full run can be made the current one, which is what the server accepts, so a preview and a
 * failed run are left out.
 *
 * @param versions The versions of the page in the stage or in one step of it, in any order.
 * @param standing The identifiers of the versions the page stands on, which are the ones that are current.
 */
export function historyOf(
  versions: readonly PageVersionSchema[],
  standing: ReadonlySet<string>,
): HistoryEntry[] {
  // A step of a recipe that reads the one before leaves a version of its own, and only the last step makes a result
  const read = new Set(versions.map((version) => version.input_id));
  return versions
    .filter(
      (version) => version.state === 'ready' && version.scale === 'full' && !read.has(version.id),
    )
    .toSorted((a, b) => b.created_at.localeCompare(a.created_at))
    .map((version) => ({ version, current: standing.has(version.id) }));
}

/** Write a field name the way a reader would, when the schema gives it no title: `max_angle` as `Max angle`. */
function humanised(name: string): string {
  const words = name.replaceAll('_', ' ');
  return words.charAt(0).toUpperCase() + words.slice(1);
}

/**
 * Give the label of one parameter: the title of its field in the schema.
 *
 * @param name The name of the parameter.
 * @param parameters The JSON Schema of the processor.
 */
export function parameterLabel(
  name: string,
  parameters: Readonly<Record<string, unknown>>,
): string {
  const properties = parameters.properties;
  const property =
    typeof properties === 'object' && properties !== null
      ? (properties as Record<string, unknown>)[name]
      : undefined;
  const title =
    typeof property === 'object' && property !== null
      ? (property as Record<string, unknown>).title
      : undefined;
  return typeof title === 'string' && title !== '' ? title : humanised(name);
}

/**
 * Write the parameters of a result as a line a reader can compare with another, with the titles of the schema.
 *
 * @param params The parameters the version recorded.
 * @param parameters The JSON Schema of the processor that made it.
 * @returns The parts of the line, one for each parameter, in the order the schema lists the fields.
 */
export function describeParams(
  params: Readonly<Record<string, unknown>>,
  parameters: Readonly<Record<string, unknown>>,
): { label: string; value: string }[] {
  // A processor with methods lists the fields of each method, and the parameters are described by the chosen one
  const methods = methodsOf(parameters as RJSFSchema);
  const chosen = methods.find((method) => {
    const field = method.properties?.method;
    return (
      typeof field === 'object' &&
      field !== null &&
      'const' in field &&
      field.const === params.method
    );
  });
  const schema: Readonly<Record<string, unknown>> = chosen ?? methods[0] ?? parameters;
  const properties = schema.properties;
  const order =
    typeof properties === 'object' && properties !== null ? Object.keys(properties) : [];
  const names = [...Object.keys(params)].sort((a, b) => {
    const rank = (name: string): number => {
      const index = order.indexOf(name);
      return index < 0 ? order.length : index;
    };
    return rank(a) - rank(b);
  });
  return names.map((name) => ({
    label: parameterLabel(name, schema),
    // The method is told by the name of its schema, and not by the word the code calls it
    value:
      name === 'method' && typeof schema.title === 'string' ? schema.title : String(params[name]),
  }));
}
