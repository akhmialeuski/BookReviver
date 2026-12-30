import { useQuery } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { DownloadIcon } from 'lucide-react';
import { useState } from 'react';
import type { ProcessorSchema } from '@/api';
import { readJobApiV1BooksBookIdJobsJobIdGetOptions } from '@/api/@tanstack/react-query.gen';
import { isActiveJob } from '@/features/books/events';
import { chosenModel, jobPercent, MODEL_STATE_TONE } from '@/features/processing/models';
import { useInstallModel, useModels } from '@/features/processing/queries';
import type { StepDraft } from '@/features/processing/recipe';
import { useActiveJobs } from '@/features/processing/stageQueries';
import type { Processing } from '@/features/processing/useProcessing';
import { describeError } from '@/shared/http/problem';
import { cn } from '@/shared/lib/utils';
import { MESSAGES } from '@/shared/messages';
import { Button } from '@/shared/ui/button';
import { ErrorAlert } from '@/shared/ui/error-alert';
import { Progress } from '@/shared/ui/progress';

/**
 * The models the open step can read with, in the panel of a step whose processor names a `model_parameter` in its spec: each
 * with whether it is ready on this machine, the one the settings choose marked, and a button that installs that one
 * when the server can.
 *
 * A cloud model is ready once the signed-in account saved the key of its provider, so a list with a model that needs
 * one links to the settings of the account, where the key is saved.
 *
 * The job installs the model the saved recipe chooses, so the button waits for the draft to be saved. A running install
 * is found among the active jobs of the book, which the events of the book keep current, so it is shown again when the
 * panel is drawn anew, and the end of the job reads the list again through the same events. The job this panel started
 * is read on its own only to tell why it failed.
 */

const labels = MESSAGES.processing.steps.models;

export function ModelChoice({
  processing,
  step,
  processor,
}: {
  processing: Processing;
  step: StepDraft;
  processor: ProcessorSchema;
}): React.JSX.Element {
  const { bookId, dirty } = processing;
  const models = useModels(processor.key, processor.model_parameter !== '');
  const install = useInstallModel(bookId);
  const [jobId, setJobId] = useState<string | null>(null);
  const job = useQuery({
    ...readJobApiV1BooksBookIdJobsJobIdGetOptions({
      path: { book_id: bookId, job_id: jobId ?? '' },
    }),
    enabled: jobId !== null,
  });
  const activeJobs = useActiveJobs(bookId);

  const list = models.data ?? [];
  const chosen = chosenModel(list, step.params, processor.model_parameter);

  // A job of the book installs the model of one step, so only the install of the model this step chose is its own
  const running =
    activeJobs.data?.find(
      (entry) => entry.kind === 'install-model' && entry.model === chosen?.name,
    ) ?? (isActiveJob(job.data) ? job.data : undefined);
  const installing = install.isPending || running !== undefined;
  const failure = job.data?.state === 'failed' ? job.data.error : '';
  const waiting = running?.state === 'queued';
  const unsaved = dirty || step.stepId === null;

  return (
    <div className="grid gap-2" data-testid="model-choice">
      <p className="text-xs font-medium">{labels.title}</p>
      <p className="text-xs text-muted-foreground">{labels.hint}</p>
      {models.isPending ? (
        <p className="text-xs text-muted-foreground">{labels.loading}</p>
      ) : (
        <ul className="grid gap-1" data-testid="model-list">
          {list.map((model) => (
            <li
              key={model.name}
              className={cn(
                'flex items-baseline justify-between gap-2 rounded-md border px-2 py-1 text-xs',
                model === chosen && 'border-primary bg-primary/5',
              )}
              data-testid="model-row"
              data-model={model.name}
              data-state={model.state}
              data-chosen={model === chosen}
            >
              <span className="min-w-0 break-words">
                {model.title}
                {model === chosen ? (
                  <span className="ml-1.5 text-muted-foreground">· {labels.chosen}</span>
                ) : null}
              </span>
              <span className={cn('shrink-0 text-right', MODEL_STATE_TONE[model.state])}>
                {labels.states[model.state]}
              </span>
            </li>
          ))}
        </ul>
      )}
      {list.some((model) => model.state === 'needs-key') ? (
        <p className="text-xs text-muted-foreground" data-testid="model-needs-key">
          {labels.addKey}{' '}
          {unsaved ? (
            labels.saveBeforeSettings
          ) : (
            <Link to="/settings" className="underline underline-offset-2">
              {labels.openSettings}
            </Link>
          )}
        </p>
      ) : null}
      {chosen?.installable === true || installing ? (
        <div className="grid gap-1.5">
          <Button
            variant="outline"
            size="sm"
            className="w-fit"
            disabled={unsaved || installing}
            title={unsaved ? labels.saveFirst : labels.installHint}
            data-testid="model-install"
            onClick={() => {
              if (step.stepId === null) {
                return;
              }
              install.mutate(
                { path: { book_id: bookId, step_id: step.stepId } },
                { onSuccess: (started) => setJobId(started.id) },
              );
            }}
          >
            <DownloadIcon />
            {installing
              ? labels.installing(jobPercent(running))
              : labels.install(chosen?.title ?? '')}
          </Button>
          {installing ? (
            <Progress value={jobPercent(running)} data-testid="model-install-progress" />
          ) : null}
          {waiting ? (
            <p className="text-xs text-muted-foreground" data-testid="model-install-waiting">
              {labels.waiting}
            </p>
          ) : null}
          {unsaved ? <p className="text-xs text-muted-foreground">{labels.saveFirst}</p> : null}
        </div>
      ) : null}
      {failure === '' ? null : <ErrorAlert message={labels.failed(failure)} />}
      {models.error === null ? null : <ErrorAlert message={describeError(models.error)} />}
      {install.error === null ? null : <ErrorAlert message={describeError(install.error)} />}
    </div>
  );
}
