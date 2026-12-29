import type { BookSchema, Stage, StageStatus } from '@/api';
import { stagesInOrder } from '@/features/stages/stages';

/**
 * The progress of a book over the ten stages as the library draws it, one segment per stage.
 *
 * The list of books carries a status for every stage, in the order of the stages the book keeps, and the stage the book
 * goes to next by that order. The segments keep the order of the list, so the card reads like the stage bar of the
 * book, and a list that does not hold every stage once falls back to the default order, so a card always draws ten.
 */

/** One stage of a book and where it stands. */
export interface StageSegment {
  readonly stage: Stage;
  readonly status: StageStatus;
}

/**
 * Give the ten segments of a book in the order of its stages.
 *
 * @param progress The status of each stage, as the book carries it.
 * @returns One segment per stage, where a stage the book has no entry for counts as not available.
 */
export function progressSegments(progress: BookSchema['progress']): StageSegment[] {
  const statuses = new Map(progress.map((entry) => [entry.stage, entry.status]));
  return stagesInOrder(progress.map((entry) => entry.stage)).map(({ stage }) => ({
    stage,
    status: statuses.get(stage) ?? 'unavailable',
  }));
}

/**
 * Give the stage a book goes to next with its status, which is the reason it is next.
 *
 * @param book The book.
 * @returns The next stage, or null when everything that can be done is done.
 */
export function nextStageOf(
  book: Pick<BookSchema, 'progress' | 'next_stage'>,
): StageSegment | null {
  const { next_stage: stage } = book;
  if (stage === null) {
    return null;
  }
  const segment = progressSegments(book.progress).find((entry) => entry.stage === stage);
  return segment ?? { stage, status: 'unavailable' };
}
