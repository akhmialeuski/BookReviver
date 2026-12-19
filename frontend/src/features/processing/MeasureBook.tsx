import { RulerIcon, UndoIcon } from 'lucide-react';
import { hasManualMargins, MARGINS_SOURCE, MarginsSource } from '@/features/processing/margins';
import { useMeasureBook, useRunInFlight } from '@/features/processing/queries';
import type { StepDraft } from '@/features/processing/recipe';
import { useActiveJobs } from '@/features/processing/stageQueries';
import type { Processing } from '@/features/processing/useProcessing';
import { describeError } from '@/shared/http/problem';
import { MESSAGES } from '@/shared/messages';
import { Button } from '@/shared/ui/button';
import { ErrorAlert } from '@/shared/ui/error-alert';

/**
 * The button in the panel of a step that reads the whole book, which measures the book for the stage of the step and
 * writes what it found into the settings of the step: on the normalize step, the median line height of the pages and a
 * page size that holds the median block with margins.
 *
 * The job writes the saved recipe, so a draft that was changed and not saved would be overwritten and out of step with what
 * the server holds, and the button waits for the draft to be saved. The server measures only while the book is not
 * processing something else, and the button is disabled while a job of the book is going.
 */

const labels = MESSAGES.processing.steps.measure;

export function MeasureBook({
  processing,
  step,
}: {
  processing: Processing;
  step: StepDraft;
}): React.JSX.Element {
  const { bookId, stage, dirty } = processing;
  const measure = useMeasureBook(bookId);
  const activeJobs = useActiveJobs(bookId);
  const runInFlight = useRunInFlight(bookId);
  const busy = measure.isPending || runInFlight || (activeJobs.data?.length ?? 0) > 0;

  return (
    <div className="grid gap-2" data-testid="measure-book">
      <Button
        variant="outline"
        size="sm"
        className="w-fit"
        disabled={dirty || busy}
        title={dirty ? labels.saveFirst : labels.hint}
        data-testid="measure-book-button"
        onClick={() => measure.mutate({ path: { book_id: bookId, stage } })}
      >
        <RulerIcon />
        {busy ? labels.working : labels.button}
      </Button>
      <p className="text-xs text-muted-foreground">{dirty ? labels.saveFirst : labels.hint}</p>
      {hasManualMargins(step.params) ? (
        <div className="grid gap-2" data-testid="manual-margins">
          <p className="text-xs text-muted-foreground">{labels.manualMargins}</p>
          <Button
            variant="outline"
            size="sm"
            className="w-fit"
            title={labels.useMeasuredHint}
            data-testid="use-measured-margins"
            onClick={() =>
              processing.change(step.id, {
                ...step.params,
                [MARGINS_SOURCE]: MarginsSource.Measured,
              })
            }
          >
            <UndoIcon />
            {labels.useMeasured}
          </Button>
        </div>
      ) : null}
      {measure.error === null ? null : <ErrorAlert message={describeError(measure.error)} />}
    </div>
  );
}
