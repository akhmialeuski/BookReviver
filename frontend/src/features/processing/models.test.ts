import { describe, expect, it } from 'vitest';
import type { ModelChoiceSchema } from '@/api';
import { chosenModel, jobPercent } from '@/features/processing/models';

/** The model the setting the spec names chooses, and how far the job that installs it has come. */

const MODELS: ModelChoiceSchema[] = [
  { name: 'rus-old', title: 'Russian before 1918', state: 'missing', installable: true },
  { name: 'cloud:fast', title: 'Fast', state: 'needs-key', installable: false },
];

describe('chosenModel', () => {
  it('finds the model whose name is the value of the setting that chooses it', () => {
    expect(
      chosenModel(MODELS, { language: 'rus-old', doubtful_below: 0.6 }, 'language')?.title,
    ).toBe('Russian before 1918');
    expect(chosenModel(MODELS, { language: 'rus-old', model: 'cloud:fast' }, 'model')?.name).toBe(
      'cloud:fast',
    );
  });

  it('finds none when the setting names no model of the list', () => {
    expect(chosenModel(MODELS, { language: 'bel' }, 'language')).toBeUndefined();
    expect(chosenModel(MODELS, { language: 'rus-old' }, 'model')).toBeUndefined();
  });
});

describe('jobPercent', () => {
  it('gives the share of the job that is done as a whole percentage', () => {
    expect(jobPercent({ progress: { done: 1, total: 3, fraction: 1 / 3 } })).toBe(33);
  });

  it('gives 0 before the job is known', () => {
    expect(jobPercent(undefined)).toBe(0);
  });
});
