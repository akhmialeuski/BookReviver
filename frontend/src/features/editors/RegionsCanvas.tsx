import { useState } from 'react';
import { Line, Rect } from 'react-konva';
import { BlockToolbar } from '@/features/editors/BlockToolbar';
import { EditorLayer } from '@/features/editors/EditorLayer';
import { SQUARE_HANDLE } from '@/features/editors/handles';
import { PaperLayer } from '@/features/editors/PaperTools';
import { layoutOf } from '@/features/editors/RectFrame';
import { HANDLE_ORDER, handlePoint, moveHandle, nudgeRect } from '@/features/editors/rect';
import { boundsOf, isDetection, moveCorner, readingNumberOf } from '@/features/editors/regions';
import { useSceneFrame } from '@/features/editors/scene';
import { useShapeEditing } from '@/features/editors/shapeEditing';
import type { CanvasProps } from '@/features/editors/types';
import {
  type LayoutBlock,
  type Point,
  pairOf,
  type RectShape,
  type RegionsShape,
  ZoneMode,
  type ZoneShape,
} from '@/features/processing/shapes';
import { MESSAGES } from '@/shared/messages';

/**
 * The picture zones over the page: the zones the step found outlined in blue, and the zones the reader drew filled in
 * green where they add a picture and in red where they remove one, each with a handle on every corner to drag.
 *
 * A corner is saved when it is let go, and the page is made again with the new zones.
 */

const labels = MESSAGES.editors.regions;

const FOUND_COLOR = '#2563eb';
const BLOCK_COLOR = '#64748b';
const SELECTED_BLOCK_COLOR = '#0f766e';
const FOUND_DASH = [8, 6];
const ADD_COLOR = '#16a34a';
const REMOVE_COLOR = '#dc2626';
const FILL_ALPHA = '33';
const OUTLINE_WIDTH_PX = 2;

function colorOf(zone: ZoneShape): string {
  return zone.mode === ZoneMode.Add ? ADD_COLOR : REMOVE_COLOR;
}

export function RegionsCanvas({
  scene,
  shape,
  size,
  context,
  onChange,
  onCommit,
  onCommitLater,
}: CanvasProps<RegionsShape>): React.JSX.Element | null {
  const frame = useSceneFrame(scene, size);
  const editing = useShapeEditing(frame, shape, onChange, onCommit, onCommitLater);

  const { mapping } = frame;
  const [focus, setFocus] = useState<{ page: string; place: number } | null>(null);
  const page = context.current.page.id;
  const select = (place: number | null) => setFocus(place === null ? null : { page, place });
  const selected = focus?.page === page ? focus.place : null;

  const blocks = context.readingOrder ? (shape.blocks ?? context.result?.blocks) : null;
  const pin = (block: LayoutBlock) => {
    const pinned = shape.refreshBlocks ? (shape.blocks ?? []) : [];
    select(pinned.length);
    onCommit({
      ...shape,
      refreshBlocks: true,
      blocks: [...pinned, { kind: block.kind, rect: block.rect, source: block.rect }],
    });
  };
  const active = selected === null ? undefined : blocks?.[selected];

  const replaceRect = (
    current: RegionsShape,
    change: (rect: RectShape) => RectShape,
  ): RegionsShape => ({
    ...current,
    blocks: (current.blocks ?? blocks ?? []).map((block, i) =>
      i === selected ? { ...block, rect: change(block.rect) } : block,
    ),
  });

  const automatic = shape.refreshBlocks
    ? context.result?.blocks?.flatMap((block, index) =>
        isDetection(block, blocks ?? [])
          ? [{ block, index, ...layoutOf(mapping, block.rect) }]
          : [],
      )
    : [];

  const order = context.result?.blocks ?? [];
  const pinned = shape.refreshBlocks === true;
  const frames = blocks?.map((block, place) => ({
    kind: block.kind,
    place,
    label: readingNumberOf(block, place, { order, pinned }),
    ...layoutOf(mapping, block.rect),
  }));

  const flat = (points: readonly Point[]): number[] =>
    points.flatMap((point) => {
      const at = mapping.toScreen(point);
      return [at.x, at.y];
    });
  // The zones are named by their place in the list, which a drag never changes
  const entries = shape.zones.map((zone, place) => ({ id: `zone-${place}`, zone, place }));
  const foundEntries = (context.result?.zones ?? []).map((zone, place) => ({
    id: `found-${place}`,
    zone,
  }));

  // A handle is named by the zone and the corner it moves, and its place on the screen is what the scenarios read
  const handles: { key: string; zone: ZoneShape; place: number; corner: number; at: Point }[] = [];
  const data: Record<string, string> = { zones: String(shape.zones.length) };
  for (const { id, zone, place } of entries) {
    data[id] = boundsOf(zone.points).map(Math.round).join(',');
    for (const [corner, point] of zone.points.entries()) {
      const at = mapping.toScreen(point);
      handles.push({ key: `${id}-handle-${corner}`, zone, place, corner, at });
      data[`handle-${place}-${corner}`] = pairOf(at);
    }
  }

  return (
    <>
      <EditorLayer
        scene={scene}
        frame={frame}
        label={blocks ? labels.readingOrder : labels.name}
        onKeyDown={editing.onKeyDown((current, step) =>
          active
            ? replaceRect(current, (rect) => nudgeRect(rect, step.x, step.y, frame.size))
            : null,
        )}
        overlay={
          <>
            {automatic?.map(({ block, index, box }) => (
              <button
                type="button"
                key={index + 1}
                style={{ left: box.x, top: box.y }}
                title={labels.pinMore}
                className="pointer-events-auto absolute -translate-x-full rounded-l bg-blue-700 px-1 text-xs text-white hover:bg-teal-700"
                aria-label={`${labels.pinBlock} ${index + 1}. ${labels.blockNames[block.kind] ?? block.kind}`}
                onPointerDown={(event) => event.stopPropagation()}
                onClick={() => pin(block)}
              >
                +{index + 1}
              </button>
            ))}
            {frames?.map(({ kind, place, label, box }) => (
              <button
                type="button"
                key={place + 1}
                style={{ left: box.x, top: box.y }}
                title={labels.blockNames[kind] ?? kind}
                className="pointer-events-auto absolute -translate-x-full rounded-l bg-slate-800 px-1 text-xs tabular-nums text-white hover:bg-teal-700 aria-pressed:bg-teal-700"
                aria-label={`${label}. ${labels.blockNames[kind] ?? kind}`}
                aria-pressed={selected === place}
                onPointerDown={(event) => event.stopPropagation()}
                onClick={() => select(place === selected ? null : place)}
              >
                {label}
              </button>
            ))}
          </>
        }
        value={{
          min: 0,
          max: shape.zones.length,
          now: shape.zones.length,
          text: labels.zones,
        }}
        data={data}
      >
        {automatic?.map(({ index, box }) => (
          <Rect
            key={index + 1}
            {...box}
            stroke={FOUND_COLOR}
            strokeWidth={1}
            dash={FOUND_DASH}
            listening={false}
          />
        ))}
        {frames?.map(({ place, box }) => (
          <Rect
            key={place + 1}
            {...box}
            stroke={selected === place ? SELECTED_BLOCK_COLOR : BLOCK_COLOR}
            strokeWidth={selected === place ? OUTLINE_WIDTH_PX : 1}
            listening={false}
          />
        ))}
        {active &&
          selected !== null &&
          HANDLE_ORDER.map((handle) => (
            <Rect
              key={handle}
              {...mapping.toScreen(handlePoint(active.rect, handle))}
              {...SQUARE_HANDLE}
              fill={SELECTED_BLOCK_COLOR}
              onDragMove={editing.drag(
                (current, to) =>
                  replaceRect(current, (rect) => moveHandle(rect, handle, to, frame.size)),
                (next) => {
                  const block = next.blocks?.[selected];
                  return block ? handlePoint(block.rect, handle) : undefined;
                },
              )}
              onDragEnd={editing.release}
            />
          ))}
        {foundEntries.map(({ id, zone }) => (
          <Line
            key={id}
            points={flat(zone.points)}
            closed
            stroke={FOUND_COLOR}
            strokeWidth={OUTLINE_WIDTH_PX}
            dash={FOUND_DASH}
            listening={false}
          />
        ))}
        {entries.map(({ id, zone }) => (
          <Line
            key={id}
            points={flat(zone.points)}
            closed
            stroke={colorOf(zone)}
            fill={`${colorOf(zone)}${FILL_ALPHA}`}
            strokeWidth={OUTLINE_WIDTH_PX}
            listening={false}
          />
        ))}
        {handles.map(({ key, zone, place, corner, at }) => (
          <Rect
            key={key}
            x={at.x}
            y={at.y}
            {...SQUARE_HANDLE}
            fill={colorOf(zone)}
            name={labels.handle(place + 1, corner + 1)}
            onDragMove={editing.drag(
              (current, to) => moveCorner(current, place, corner, to, frame.size),
              (next) => next.zones[place]?.points[corner],
            )}
            onDragEnd={editing.release}
          />
        ))}
        <PaperLayer frame={frame} image={scene.image} shape={shape} editing={editing} />
      </EditorLayer>
      {blocks && (
        <BlockToolbar
          blocks={blocks}
          selected={selected}
          select={select}
          size={frame.size}
          pinned={pinned}
          pin={shape.blocks === undefined || shape.refreshBlocks ? pin : undefined}
          detected={context.result?.blocks ?? []}
          save={(next) =>
            onCommit(
              shape.refreshBlocks && !next.length
                ? { zones: shape.zones }
                : { ...shape, blocks: next },
            )
          }
        />
      )}
    </>
  );
}
