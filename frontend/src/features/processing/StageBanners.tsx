import { LightbulbIcon, ScissorsIcon } from 'lucide-react';
import { useState } from 'react';
import { useAllScans, useRunInFlight, useRunStage } from '@/features/processing/queries';
import { cutterOf, offerFor, wideScanIds } from '@/features/processing/split';
import { useActiveJobs } from '@/features/processing/stageQueries';
import type { StripItem } from '@/features/processing/strip';
import type { Processing } from '@/features/processing/useProcessing';
import { describeError } from '@/shared/http/problem';
import { MESSAGES } from '@/shared/messages';
import { Button } from '@/shared/ui/button';
import { ErrorAlert } from '@/shared/ui/error-alert';

/**
 * The banners over the top edge of the canvas of a processing stage.
 *
 * They lie over the canvas instead of above it, so a banner that appears or goes away never changes the height of the
 * canvas, which would change its zoom and move the picture under the pointer. The strip holding them lets the pointer
 * through to the canvas, and each banner takes it back.
 *
 * The banner of the Split stage says that some scans are wider than tall and look like open books, and offers to cut
 * them all with one run, after which the cut is checked on each. A run of that banner that fails to start shows its
 * error here too. How many pages are out of date, and why, is said at the foot of the panel.
 */

const labels = MESSAGES.processing;

export function StageBanners({
  processing,
  items,
}: {
  processing: Processing;
  items: readonly StripItem[];
}): React.JSX.Element | null {
  const { bookId, stage } = processing;
  const run = useRunStage(bookId);
  const activeJobs = useActiveJobs(bookId);
  const scans = useAllScans(bookId, stage === 'page-split');

  const [dismissed, setDismissed] = useState(false);
  const runInFlight = useRunInFlight(bookId);
  const idle = (activeJobs.data?.length ?? 0) === 0 && !runInFlight && !processing.dirty;

  const offer = offerFor(
    items.map((item) => item.page),
    wideScanIds(scans.data ?? []),
  );
  const cutter = cutterOf(processing.recipes);
  const showSplit = stage === 'page-split' && offer.toCut > 0 && cutter !== undefined && !dismissed;
  if (!showSplit && run.error === null) {
    return null;
  }

  return (
    <div className="pointer-events-none absolute inset-x-0 top-0 z-10 grid gap-2 p-2">
      {showSplit ? (
        <div
          role="status"
          className="pointer-events-auto flex flex-wrap items-center gap-3 rounded-lg border border-blue-200 bg-blue-50 px-4 py-3 text-sm text-blue-950 shadow-sm"
          data-testid="split-banner"
        >
          <LightbulbIcon className="size-4 shrink-0" aria-hidden="true" />
          <p className="min-w-0 flex-1">
            {labels.split.banner(offer.wide, offer.split, offer.toCut)}
          </p>
          <Button
            size="sm"
            disabled={!idle}
            data-testid="split-banner-cut"
            onClick={() =>
              run.mutate({
                path: { book_id: bookId, stage },
                body: { page_ids: offer.pageIds },
              })
            }
          >
            <ScissorsIcon />
            {labels.split.cut(offer.toCut)}
          </Button>
          <Button variant="ghost" size="sm" onClick={() => setDismissed(true)}>
            {labels.split.notNow}
          </Button>
        </div>
      ) : null}
      {run.error === null ? null : (
        <div className="pointer-events-auto">
          <ErrorAlert message={describeError(run.error)} />
        </div>
      )}
    </div>
  );
}
