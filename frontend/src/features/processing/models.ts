import type { JobSchema, ModelChoiceSchema, ModelState } from '@/api';

/**
 * The models a step can read with, for a processor whose spec names a `model_parameter`: which one the settings of the
 * step choose, how each state of a model looks, and how far the job that installs one has come.
 *
 * The server names each model by the value the parameter of the step that chooses it takes.
 */

/** The colour of the state of a model in the list: green when ready, amber for what the server settings lack. */
export const MODEL_STATE_TONE: Readonly<Record<ModelState, string>> = {
  ready: 'text-status-done',
  missing: 'text-muted-foreground',
  'needs-key': 'text-status-attention',
  'no-server': 'text-status-attention',
};

/** The whole of a job's progress as a percentage. */
const FULL_PERCENT = 100;

/**
 * Find the model the settings of a step choose.
 *
 * @param models The models the processor of the step lists.
 * @param params The settings of the step.
 * @param parameter The name of the setting that chooses the model.
 * @returns The model whose name is the value of that setting, or undefined when none is.
 */
export function chosenModel(
  models: readonly ModelChoiceSchema[],
  params: Readonly<Record<string, unknown>>,
  parameter: string,
): ModelChoiceSchema | undefined {
  const value = params[parameter];
  return models.find((model) => model.name === value);
}

/** Give how far a job has come, as a whole percentage from 0 to 100. */
export function jobPercent(job: Pick<JobSchema, 'progress'> | undefined): number {
  const fraction = job?.progress.fraction ?? 0;
  return Math.round(Math.min(Math.max(fraction, 0), 1) * FULL_PERCENT);
}
