import { describe, expect, it } from 'vitest';
import type { Stage } from '@/api';
import { MESSAGES } from '@/shared/messages';
import { Phase, STAGES, stageBefore, stageNumber, stagesInOrder } from './stages';

// A book that puts Cleanup right after Geometry and Layout last of the image stages
const CLEANUP_FIRST: Stage[] = [
  'import',
  'page-split',
  'page-order',
  'geometry',
  'cleanup',
  'background',
  'layout',
  'recognition',
  'proofreading',
  'typesetting',
];

describe('STAGES', () => {
  it('lists the ten stages once each, in the order of the pipeline the API uses', () => {
    expect(STAGES.map((entry) => entry.stage)).toEqual([
      'import',
      'page-split',
      'page-order',
      'geometry',
      'layout',
      'background',
      'cleanup',
      'recognition',
      'proofreading',
      'typesetting',
    ]);
  });

  it('keeps the stages of one phase together, so a phase is one group of the stage bar', () => {
    const phases = STAGES.map((entry) => entry.phase);
    const groups = phases.filter((phase, index) => index === 0 || phases[index - 1] !== phase);
    expect(groups).toEqual(Object.values(Phase));
  });

  it('has a name and a summary for every stage', () => {
    for (const { stage } of STAGES) {
      expect(MESSAGES.stages.names[stage]).not.toBe('');
      expect(MESSAGES.stages.summaries[stage]).not.toBe('');
    }
  });
});

describe('stagesInOrder', () => {
  it('gives the entries in the order of the book, each with its phase', () => {
    const entries = stagesInOrder(CLEANUP_FIRST);
    expect(entries.map((entry) => entry.stage)).toEqual(CLEANUP_FIRST);
    expect(entries.find((entry) => entry.stage === 'cleanup')?.phase).toBe(Phase.Image);
  });

  it.each([
    ['misses a stage', CLEANUP_FIRST.slice(1)],
    ['names a stage twice', [...CLEANUP_FIRST.slice(1), 'layout' as Stage]],
  ])('falls back to the default order when the list %s', (_case, stages) => {
    expect(stagesInOrder(stages)).toBe(STAGES);
  });
});

describe('stageNumber', () => {
  it('counts the stages from one', () => {
    expect(stageNumber('import')).toBe(1);
    expect(stageNumber('typesetting')).toBe(10);
  });

  it('counts in the order of the book', () => {
    const order = stagesInOrder(CLEANUP_FIRST);
    expect(stageNumber('cleanup', order)).toBe(5);
    expect(stageNumber('layout', order)).toBe(7);
  });
});

describe('stageBefore', () => {
  it('is the stage right before in the pipeline', () => {
    expect(stageBefore('geometry')).toBe('page-order');
    expect(stageBefore('page-split')).toBe('import');
  });

  it('is nothing for the first stage', () => {
    expect(stageBefore('import')).toBeNull();
  });

  it('is the stage the book puts before, which a moved stage reads', () => {
    const order = stagesInOrder(CLEANUP_FIRST);
    expect(stageBefore('cleanup', order)).toBe('geometry');
    expect(stageBefore('layout', order)).toBe('background');
  });
});
