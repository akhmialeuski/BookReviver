import { createContext, useContext, useState } from 'react';
import type { PaperAction } from '@/features/processing/shapes';

/**
 * The settings of the step of the open editor on the open page, which an editor that sets more than its shape reads and
 * changes: the Margins editor moves the sides of the border of the page and picks the alignment, and both are settings of
 * the page for the step and not a part of the edit.
 */

/** What an editor reads and sets of the settings the open page has for its step. */
export interface StepSettings {
  /** The tool of the paper tools chosen on the open page, given only for a step whose spec offers them. */
  paper?: PaperTools;
  /** The settings the step runs with on the open page: those of the recipe, with the fields the page changes on top. */
  values: Readonly<Record<string, unknown>>;
  /** The fields the open page changes for itself, each with the value it uses. */
  own: Readonly<Record<string, unknown>>;
  /**
   * Set the values fields have on the open page, one after another in the order given, which runs the stage on the page
   * again once they are all written. The first that fails stops the rest.
   */
  set: (values: Readonly<Record<string, unknown>>) => void;
  /** Take back the values the open page has of its own for fields, in the same way as `set`. */
  clear: (names: readonly string[]) => void;
  /** Whether a change is being saved or the page is waiting to be run again. */
  busy: boolean;
}

export const StepSettingsContext = createContext<StepSettings | null>(null);

/** Read the settings of the open step on the open page, or none outside an editor that gives them. */
export function useStepSettings(): StepSettings | null {
  return useContext(StepSettingsContext);
}

/** The pipette of the paper tools, which picks the colour of the paper of the open page. */
export const PICK_PAPER = 'pick';

/** A tool of the paper tools: the pipette, a brush of one action, or none. */
export type PaperTool = PaperAction | typeof PICK_PAPER | null;

/** The tool of the paper tools chosen on the open page, and the way to choose another. */
export interface PaperTools {
  active: PaperTool;
  /** Whether the last pick of the colour of the paper on the open page could not read the picture. */
  failed: boolean;
  select: (tool: PaperTool) => void;
  /** Say that a pick of the colour of the paper could not read the picture. */
  fail: () => void;
}

/**
 * Keep the tool of the paper tools chosen on one page, so a brush chosen on one page never paints another.
 *
 * @param key The open page and step; the tool is dropped when it changes.
 * @returns The tool chosen for that key, and the way to choose another.
 */
export function usePaperTools(key: string): PaperTools {
  const [selection, set] = useState<{ key: string; tool: PaperTool; failed: boolean } | null>(null);
  const current = selection?.key === key ? selection : null;

  return {
    active: current?.tool ?? null,
    failed: current?.failed ?? false,
    select: (tool) => set({ key, tool, failed: false }),
    fail: () => set({ key, tool: null, failed: true }),
  };
}
