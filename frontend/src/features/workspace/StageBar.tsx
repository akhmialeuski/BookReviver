import { useQuery } from '@tanstack/react-query';
import { Link, useMatch, useParams, useSearch } from '@tanstack/react-router';
import { ArrowUpDownIcon, CheckCircle2Icon, InfoIcon, ListIcon, Loader2Icon } from 'lucide-react';
import { useState } from 'react';
import type { Stage, StageStatus, StageSummarySchema } from '@/api';
import { bookApiV1BooksBookIdGetOptions } from '@/api/@tanstack/react-query.gen';
import { useStageEntries, useStageSummaries } from '@/features/processing/stageQueries';
import { parseStage } from '@/features/stages/parse';
import { Phase, STAGES, type StageEntry, stageNumber } from '@/features/stages/stages';
import { parseIdentifier } from '@/features/viewer/params';
import { StageOrderDialog } from '@/features/workspace/StageOrderDialog';
import { useIsNarrow } from '@/shared/hooks/useMediaQuery';
import { cn } from '@/shared/lib/utils';
import { MESSAGES } from '@/shared/messages';
import { Button } from '@/shared/ui/button';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/shared/ui/dropdown-menu';

/**
 * The bar of the ten stages above every screen of a book: four phases, and for each stage its number or state mark and
 * its name. The counts of the pages live in the strip and the panel of the open stage, not here.
 *
 * What is drawn comes from the status of each stage in the book and from the summary of the stages. A stage that
 * cannot be worked in yet says "Soon" but still opens, with its panel and an empty canvas. The state of a stage is
 * never carried by colour alone: it has a mark, and the word is read out. The "About the book" tab ends the bar.
 *
 * The stages stand and are numbered in the order of the book, whose image stages after Geometry the button beside the
 * name of their phase, or an item of the menu on a narrow screen, puts in another order.
 */

const PHASES = [...new Set(STAGES.map((entry) => entry.phase))];

function StageMark({ number, status }: { number: number; status: StageStatus }): React.JSX.Element {
  if (status === 'done') {
    return <CheckCircle2Icon className="size-5 shrink-0 text-status-done" aria-hidden="true" />;
  }
  if (status === 'running') {
    return (
      <Loader2Icon
        className="size-5 shrink-0 text-status-running motion-safe:animate-spin"
        aria-hidden="true"
      />
    );
  }
  return (
    <span
      className={cn(
        'flex size-5 shrink-0 items-center justify-center rounded-full border text-xs',
        status === 'attention' && 'border-status-attention text-status-attention',
      )}
      aria-hidden="true"
    >
      {number}
    </span>
  );
}

/** A stage as the bar writes it: its mark, its name, the word for its state read out, and "Soon" for a stage not open yet. */
function StageBody({
  entry,
  number,
  status,
  summary,
}: {
  entry: StageEntry;
  /** Place of the stage in the order of the book, from one. */
  number: number;
  status: StageStatus;
  summary: StageSummarySchema | undefined;
}): React.JSX.Element {
  return (
    <>
      <StageMark number={number} status={status} />
      <span className="grid text-left">
        <span className="text-sm leading-tight font-medium">
          {MESSAGES.stages.names[entry.stage]}
        </span>
        {status === 'unavailable' ? null : (
          <span className="sr-only">{MESSAGES.stages.status[status]}</span>
        )}
        {summary?.available === false ? (
          <span className="text-xs text-muted-foreground">
            {MESSAGES.stages.status.unavailable}
          </span>
        ) : null}
      </span>
    </>
  );
}

export function StageBar({ bookId }: { bookId: string }): React.JSX.Element {
  const book = useQuery(bookApiV1BooksBookIdGetOptions({ path: { book_id: bookId } }));
  const summaries = useStageSummaries(bookId);

  const stages = useStageEntries(bookId);
  const [ordering, setOrdering] = useState(false);

  const narrow = useIsNarrow();
  const { stage } = useParams({ strict: false });
  const page = parseIdentifier(useSearch({ strict: false }).page);
  const current = parseStage(stage);
  const onAbout =
    useMatch({ from: '/_authenticated/books/$bookId/about', shouldThrow: false }) !== undefined;

  const summaryOf = (key: Stage): StageSummarySchema | undefined =>
    summaries.data?.find((summary) => summary.stage === key);
  const statusOf = (key: Stage): StageStatus =>
    book.data?.progress.find((entry) => entry.stage === key)?.status ?? 'waiting';

  if (narrow) {
    const currentEntry = onAbout ? undefined : stages.find((entry) => entry.stage === current);
    const itemClass =
      'flex items-center gap-2 outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50';

    return (
      <nav
        aria-label={MESSAGES.workspace.bar.label}
        className="flex shrink-0 items-center justify-between gap-2 border-b px-3 py-1.5"
        data-testid="stage-bar"
      >
        {currentEntry === undefined ? (
          <span className={cn(itemClass, 'text-sm font-medium')}>
            {onAbout ? MESSAGES.workspace.bar.about : null}
          </span>
        ) : (
          <Link
            to="/books/$bookId/stages/$stage"
            params={{ bookId, stage: currentEntry.stage }}
            search={page === undefined ? {} : { page }}
            aria-current="page"
            data-testid={`stage-${currentEntry.stage}`}
            data-status={statusOf(currentEntry.stage)}
            className={cn(itemClass, 'min-w-0 rounded-md px-1')}
          >
            <StageBody
              entry={currentEntry}
              number={stageNumber(currentEntry.stage, stages)}
              status={statusOf(currentEntry.stage)}
              summary={summaryOf(currentEntry.stage)}
            />
          </Link>
        )}
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button variant="outline" size="sm" data-testid="stage-menu">
              <ListIcon aria-hidden="true" />
              {MESSAGES.workspace.bar.otherStages}
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" data-testid="stage-menu-list">
            {stages
              .filter((entry) => entry.stage !== currentEntry?.stage)
              .map((entry) => {
                const status = statusOf(entry.stage);
                return (
                  <DropdownMenuItem key={entry.stage} asChild>
                    <Link
                      to="/books/$bookId/stages/$stage"
                      params={{ bookId, stage: entry.stage }}
                      search={page === undefined ? {} : { page }}
                      data-testid={`stage-${entry.stage}`}
                      data-status={status}
                      className={cn(status === 'unavailable' && 'text-muted-foreground')}
                    >
                      <StageBody
                        entry={entry}
                        number={stageNumber(entry.stage, stages)}
                        status={status}
                        summary={summaryOf(entry.stage)}
                      />
                    </Link>
                  </DropdownMenuItem>
                );
              })}
            <DropdownMenuSeparator />
            <DropdownMenuItem onSelect={() => setOrdering(true)} data-testid="stage-order-open">
              <ArrowUpDownIcon aria-hidden="true" />
              {MESSAGES.workspace.bar.stageOrder}
            </DropdownMenuItem>
            {onAbout ? null : (
              <>
                <DropdownMenuSeparator />
                <DropdownMenuItem asChild>
                  <Link to="/books/$bookId/about" params={{ bookId }} data-testid="stage-about">
                    <InfoIcon aria-hidden="true" />
                    {MESSAGES.workspace.bar.about}
                  </Link>
                </DropdownMenuItem>
              </>
            )}
          </DropdownMenuContent>
        </DropdownMenu>
        <StageOrderDialog bookId={bookId} open={ordering} onOpenChange={setOrdering} />
      </nav>
    );
  }

  return (
    <nav
      aria-label={MESSAGES.workspace.bar.label}
      className="flex shrink-0 items-stretch overflow-x-auto border-b"
      data-testid="stage-bar"
    >
      {PHASES.map((phase) => (
        <div key={phase} className="flex shrink-0 flex-col border-r px-1 pt-1.5 first:pl-3">
          <span className="flex items-center gap-1 px-2 text-[0.65rem] font-medium tracking-wider text-muted-foreground uppercase">
            {MESSAGES.stages.phases[phase]}
            {phase === Phase.Image ? (
              <button
                type="button"
                className="rounded-sm p-0.5 outline-none hover:bg-accent/40 hover:text-foreground focus-visible:ring-[3px] focus-visible:ring-ring/50"
                aria-label={MESSAGES.workspace.bar.stageOrder}
                title={MESSAGES.workspace.bar.stageOrder}
                data-testid="stage-order-open"
                onClick={() => setOrdering(true)}
              >
                <ArrowUpDownIcon className="size-3" aria-hidden="true" />
              </button>
            ) : null}
          </span>
          <div className="flex">
            {stages
              .filter((entry) => entry.phase === phase)
              .map((entry) => {
                const status = statusOf(entry.stage);
                const isCurrent = current === entry.stage && !onAbout;

                return (
                  <Link
                    key={entry.stage}
                    to="/books/$bookId/stages/$stage"
                    params={{ bookId, stage: entry.stage }}
                    search={page === undefined ? {} : { page }}
                    aria-current={isCurrent ? 'page' : undefined}
                    data-testid={`stage-${entry.stage}`}
                    data-status={status}
                    className={cn(
                      'flex min-w-28 items-center gap-2 border-b-2 px-2 py-1.5 outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50',
                      isCurrent
                        ? 'border-primary bg-accent/50'
                        : 'border-transparent hover:bg-accent/40',
                      status === 'unavailable' && 'text-muted-foreground',
                    )}
                  >
                    <StageBody
                      entry={entry}
                      number={stageNumber(entry.stage, stages)}
                      status={status}
                      summary={summaryOf(entry.stage)}
                    />
                  </Link>
                );
              })}
          </div>
        </div>
      ))}
      <Link
        to="/books/$bookId/about"
        params={{ bookId }}
        aria-current={onAbout ? 'page' : undefined}
        data-testid="stage-about"
        className={cn(
          'ml-auto flex shrink-0 items-center gap-2 self-end border-b-2 px-4 py-2.5 text-sm font-medium outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50',
          onAbout ? 'border-primary bg-accent/50' : 'border-transparent hover:bg-accent/40',
        )}
      >
        <InfoIcon className="size-4" aria-hidden="true" />
        {MESSAGES.workspace.bar.about}
      </Link>
      <StageOrderDialog bookId={bookId} open={ordering} onOpenChange={setOrdering} />
    </nav>
  );
}
