import { useQuery } from '@tanstack/react-query';
import { useCallback, useMemo, useState } from 'react';
import type { CarryOverSchema, FigureState, StagePageSchema, StepPageSchema } from '@/api';
import {
  type BarStep,
  barStepsOf,
  hasStepBar,
  openStepOf,
  type StepStates,
} from '@/features/processing/barSteps';
import { pageStepsOptions, useStepRows } from '@/features/processing/stageQueries';
import type { StripItem } from '@/features/processing/strip';
import type { Processing } from '@/features/processing/useProcessing';

/**
 * The workspace of one step of the open stage: the steps of the recipe for the bar, the step the address names, what that
 * step did on every page of the book, and the state of each step on the open page.
 *
 * The step is the one the address names, so the bar, the canvas and the panel all follow the link. The pages of the book
 * are read once for the open step, which gives the flags of the strip and the open page's input and result, and every
 * step is read for the open page alone in one request, since the dots of the bar show every step on that one page.
 *
 * What the last carry-over of a step did is kept here, by book, stage and step, because the menu that made it is drawn
 * only for a page whose shape was set by hand and goes away with the page, while its result and undo stay the step's.
 */

/** What the screen reads of the workspace of the open step. */
export interface StepWorkspace {
  /** The saved steps of the recipe shown. */
  steps: readonly BarStep[];
  /** The step the address names, or null when it names none or the recipe shown has no such step. */
  open: BarStep | null;
  /** The state of the shape of each step on the open page; a step still being read is null. */
  states: StepStates;
  /** What the open step read and made on the open page, or null while it is read or when there is no open step. */
  page: StepPageSchema | null;
  /** The rows of every page of the book at the open step, with the flags the server put on them, or null while read. */
  rows: readonly StagePageSchema[] | null;
  /**
   * Whether the rows of the step the address names are still on their way: the recipe that holds the step is not read
   * yet, or the rows of the open step are being read. It is false once they are read or the read has failed, when the
   * address names no step, and when the recipe is read and has no such step, so a screen that waits for the rows stops
   * waiting when they are never coming.
   */
  rowsPending: boolean;
  /** What the last carry-over of the open step did, or null when there is none, it was taken back, or no step is open. */
  carried: CarryOverSchema | null;
  /** Record what a carry-over of the open step did, or null once it was taken back; it does nothing with no step open. */
  setCarried: (result: CarryOverSchema | null) => void;
}

/**
 * Read the workspace of the open step.
 *
 * @param processing The state of the stage panel, whose recipe is the one shown.
 * @param stepId The identifier of the step the address names, or undefined for a stage with no step open.
 * @param current The page open on the canvas.
 */
export function useStepWorkspace(
  processing: Processing,
  stepId: string | undefined,
  current: StripItem | undefined,
): StepWorkspace {
  const { bookId, stage, recipe, catalogue, ready } = processing;
  // A stage that has no bar reads no row of any step
  const steps = useMemo(
    () => (hasStepBar(stage) ? barStepsOf(recipe, catalogue) : []),
    [stage, recipe, catalogue],
  );
  const open = openStepOf(steps, stepId);
  const rows = useStepRows(bookId, stage, open?.stepId);
  const pageId = current?.page.id;

  const [carriedResults, setCarriedResults] = useState<ReadonlyMap<string, CarryOverSchema>>(
    new Map(),
  );
  const carryKey = open === null ? null : `${bookId}|${stage}|${open.stepId}`;
  const setCarried = useCallback(
    (result: CarryOverSchema | null) => {
      if (carryKey === null) {
        return;
      }
      setCarriedResults((before) => {
        const after = new Map(before);
        if (result === null) {
          after.delete(carryKey);
        } else {
          after.set(carryKey, result);
        }
        return after;
      });
    },
    [carryKey],
  );

  // Every step is read for the open page in one request, which a move to another step of the bar finds read already
  const stepIds = useMemo(() => steps.map((step) => step.stepId), [steps]);
  const onPage = useQuery({
    ...pageStepsOptions(bookId, stage, pageId ?? '', stepIds),
    enabled: pageId !== undefined && stepIds.length > 0,
  });

  const rowOfPage: StagePageSchema | undefined = rows.data?.find((row) => row.page_id === pageId);
  const states = useMemo(() => {
    const read = new Map((onPage.data ?? []).map((row) => [row.step_id, row.state]));
    const byStep = new Map<string, FigureState | null>();
    for (const step of steps) {
      // The open step takes its state from the rows of the whole book, which the strip and the canvas draw too
      const state = step.stepId === open?.stepId ? rowOfPage?.step?.state : read.get(step.stepId);
      byStep.set(step.stepId, state ?? null);
    }
    return byStep;
  }, [steps, open, rowOfPage, onPage.data]);

  return {
    steps,
    open,
    states,
    page: rowOfPage?.step ?? null,
    rows: open === null ? null : (rows.data ?? null),
    // An address may name a step before the recipe that holds it is read, and the step is then not open yet
    rowsPending: open === null ? stepId !== undefined && !ready : rows.isPending,
    carried: carryKey === null ? null : (carriedResults.get(carryKey) ?? null),
    setCarried,
  };
}
