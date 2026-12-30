import { ArrowDownIcon, ArrowUpIcon, PinOffIcon, PlusIcon, Trash2Icon } from 'lucide-react';
import { boundsOf, isDetection, newZone, readingNumberOf } from '@/features/editors/regions';
import { type LayoutBlock, type Size, ZoneMode } from '@/features/processing/shapes';
import { MESSAGES } from '@/shared/messages';
import { Button } from '@/shared/ui/button';

/**
 * The toolbar of the blocks of a page: the list to pick a block from, its kind, its place in the list, and the buttons
 * that add a block and take one away.
 *
 * Every change saves the whole list. Without pins the list is the whole page, so the order the reader leaves is the
 * order the page is read in. With pins the list holds only the pinned corrections, the step orders them with the
 * blocks it finds again, and releasing the last pin leaves no list at all.
 */

const labels = MESSAGES.editors.regions;
/** The kind of a block the reader adds, which they change in the toolbar once it stands on the page. */
export const NEW_BLOCK_KIND = 'text';
const field = 'h-8 max-w-40 rounded-md border border-input bg-background px-2 text-sm';

/**
 * Without pins the list is the reading order itself, with pins the order the step reads the pinned blocks among the
 * rest. Reordering never sorts the frames by position again.
 */
export function BlockToolbar({
  blocks,
  pinned,
  pin,
  detected,
  selected,
  select,
  size,
  save,
}: {
  blocks: LayoutBlock[];
  pinned: boolean;
  pin: ((block: LayoutBlock) => void) | undefined;
  detected: LayoutBlock[];
  selected: number | null;
  select: (place: number | null) => void;
  size: Size;
  save: (blocks: LayoutBlock[]) => void;
}): React.JSX.Element {
  const removeLabel = pinned ? labels.unpin : labels.remove;
  const active = selected === null ? undefined : blocks[selected];

  const move = (offset: number) => {
    if (selected === null || !active) return;
    const next = blocks.slice();
    next.splice(selected, 1);
    next.splice(selected + offset, 0, active);
    select(selected + offset);
    save(next);
  };

  const add = () => {
    const [left, top, width, height] = boundsOf(newZone(ZoneMode.Add, size).points);
    select(blocks.length);
    save([...blocks, { kind: NEW_BLOCK_KIND, rect: { left, top, width, height } }]);
  };

  return (
    <div
      className="absolute top-2 left-1/2 flex max-w-full -translate-x-1/2 flex-wrap items-center gap-1 rounded-lg border bg-background p-1 shadow-sm"
      data-testid="layout-toolbar"
    >
      <select
        className={field}
        aria-label={pinned ? labels.pinned : labels.readingOrder}
        value={active ? String(selected) : ''}
        onChange={(e) => select(e.target.value === '' ? null : Number(e.target.value))}
      >
        <option value="">
          {pinned ? labels.pinned : labels.overview} ({blocks.length})
        </option>
        {blocks.map((block, index) => (
          <option key={String(index + 1)} value={index}>
            {labels.numbered(
              readingNumberOf(block, index, { order: detected, pinned }),
              labels.blockNames[block.kind] ?? block.kind,
            )}
          </option>
        ))}
      </select>
      {pinned && pin && (
        <select
          className={field}
          aria-label={labels.pinMore}
          value=""
          onChange={(event) => {
            const choice = detected[Number(event.target.value)];
            if (event.target.value && choice) pin(choice);
          }}
        >
          <option value="">{labels.pinMore}</option>
          {detected.map((block, i) => (
            <option key={String(i + 1)} value={i} disabled={!isDetection(block, blocks)}>
              {labels.numbered(i + 1, labels.blockNames[block.kind] ?? block.kind)}
            </option>
          ))}
        </select>
      )}
      {active && !pinned && pin && (
        <Button size="sm" variant="outline" title={labels.pinHelp} onClick={() => pin(active)}>
          {labels.pinBlock}
        </Button>
      )}
      {active && (
        <>
          <select
            className={field}
            aria-label={labels.blockType}
            value={active.kind}
            onChange={(e) =>
              save(
                blocks.map((block, i) =>
                  i === selected ? { ...block, kind: e.target.value } : block,
                ),
              )
            }
          >
            {Object.entries(labels.blockNames).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
          {!pinned && (
            <>
              {' '}
              <Button
                size="icon-sm"
                variant="ghost"
                aria-label={labels.earlier}
                title={labels.earlier}
                disabled={selected === 0}
                onClick={() => move(-1)}
              >
                <ArrowUpIcon />
              </Button>
              <Button
                size="icon-sm"
                variant="ghost"
                aria-label={labels.later}
                title={labels.later}
                disabled={selected === blocks.length - 1}
                onClick={() => move(1)}
              >
                <ArrowDownIcon />
              </Button>
            </>
          )}
          <Button
            size="icon-sm"
            variant="ghost"
            aria-label={removeLabel}
            title={removeLabel}
            onClick={() => {
              select(null);
              save(blocks.filter((_, i) => i !== selected));
            }}
          >
            {pinned ? <PinOffIcon /> : <Trash2Icon />}
          </Button>
        </>
      )}
      <Button
        size="icon-sm"
        variant="ghost"
        aria-label={labels.create}
        title={labels.create}
        onClick={add}
      >
        <PlusIcon />
      </Button>
    </div>
  );
}
