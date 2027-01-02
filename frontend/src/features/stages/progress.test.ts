import { describe, expect, it } from 'vitest';
import type { BookSchema, Stage, StageStatus } from '@/api';
import { nextStageOf, progressSegments } from './progress';
import { STAGES } from './stages';

/**
 * The ten segments of a book and its next stage, as the library card reads them.
 */

/** The stages of a book that runs Cleanup before Background, as the API lists them. */
const CLEANUP_BEFORE_BACKGROUND: readonly Stage[] = [
  'import',
  'page-split',
  'page-order',
  'geometry',
  'layout',
  'cleanup',
  'background',
  'recognition',
  'proofreading',
  'typesetting',
];

function progressOf(statuses: Partial<Record<string, StageStatus>>): BookSchema['progress'] {
  return STAGES.map(({ stage }) => ({ stage, status: statuses[stage] ?? 'waiting' }));
}

describe('progressSegments', () => {
  it('gives ten segments in the default order with the status of each stage', () => {
    const segments = progressSegments(progressOf({ import: 'done', 'page-split': 'attention' }));

    expect(segments.map((segment) => segment.stage)).toEqual(STAGES.map((entry) => entry.stage));
    expect(segments.slice(0, 3).map((segment) => segment.status)).toEqual([
      'done',
      'attention',
      'waiting',
    ]);
  });

  it('keeps the order of the stages the book lists, as its stage bar draws them', () => {
    const reversed = [...progressOf({ typesetting: 'done' })].reverse();

    const segments = progressSegments(reversed);

    expect(segments.map((segment) => segment.stage)).toEqual(reversed.map((entry) => entry.stage));
    expect(segments[0]).toEqual({ stage: 'typesetting', status: 'done' });
  });

  it('draws the image stages in the order the book keeps them', () => {
    const progress = CLEANUP_BEFORE_BACKGROUND.map((stage) => ({
      stage,
      status: stage === 'layout' || stage === 'cleanup' ? ('done' as const) : ('waiting' as const),
    }));

    const segments = progressSegments(progress);

    expect(segments.slice(4, 7)).toEqual([
      { stage: 'layout', status: 'done' },
      { stage: 'cleanup', status: 'done' },
      { stage: 'background', status: 'waiting' },
    ]);
  });

  it('draws a stage the book has no entry for as not available, in the default order', () => {
    const segments = progressSegments([{ stage: 'import', status: 'done' }]);

    expect(segments).toHaveLength(10);
    expect(segments[1]).toEqual({ stage: 'page-split', status: 'unavailable' });
  });
});

describe('nextStageOf', () => {
  it('gives the next stage with its status', () => {
    const progress = progressOf({ import: 'done', 'page-split': 'done', 'page-order': 'done' });

    expect(nextStageOf({ progress, next_stage: 'geometry' })).toEqual({
      stage: 'geometry',
      status: 'waiting',
    });
  });

  it('gives the status the stage has when it needs a look', () => {
    const progress = progressOf({ import: 'done', 'page-split': 'attention' });

    expect(nextStageOf({ progress, next_stage: 'page-split' })).toEqual({
      stage: 'page-split',
      status: 'attention',
    });
  });

  it('gives nothing when everything that can be done is done', () => {
    expect(nextStageOf({ progress: progressOf({}), next_stage: null })).toBeNull();
  });
});
