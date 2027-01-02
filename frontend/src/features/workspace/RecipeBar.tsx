import { useState } from 'react';
import type { StagePageSchema } from '@/api';
import { RecipePicker } from '@/features/processing/RecipePicker';
import { RecipeSaveBar } from '@/features/processing/RecipeSaveBar';
import type { Processing } from '@/features/processing/useProcessing';
import { ProfileLibraryPanel } from '@/features/profiles/ProfileLibraryPanel';
import { ProfileMenu } from '@/features/profiles/ProfileMenu';
import { cn } from '@/shared/lib/utils';
import { MESSAGES } from '@/shared/messages';

/**
 * The bar that holds the profile and the recipe of a stage, which is one component for every stage and for both places
 * that show it: the top of the panel, above the open step, and the window of the gear.
 *
 * The first row is the button of the profile the recipe was made from, whose menu also opens the library of profiles,
 * and the choice of the recipe of the stage, which is left out while the stage has one recipe. A narrow amber row with
 * Save and Discard stands right under it while the draft differs from the saved recipe, so the bar is one row normally
 * and two with changes. Nothing is saved while a step is edited: the draft lives in the state of the screen, so a
 * preview can use it, and the recipe is written only by the button, which says first how many pages the save makes out
 * of date.
 *
 * Under them the bar names each step every recipe of the stage keeps that the draft goes without. The bar is drawn in
 * both places, so the warning stands on the screen where the stage is run as well as in the window of the gear.
 *
 * A stage whose recipe has not been read yet has no bar.
 */

const order = MESSAGES.processing.steps.order;

export function RecipeBar({
  processing,
  rows,
  picker = true,
}: {
  processing: Processing;
  /** The rows of the stage, which the number of pages a save makes out of date is counted from. */
  rows: readonly StagePageSchema[];
  /**
   * Whether the bar draws the choice of the recipe. The bar of the steps above the canvas draws the same choice while a
   * step is open, so the panel leaves it out then and the recipe is chosen in one place.
   */
  picker?: boolean;
}): React.JSX.Element | null {
  const [libraryOpen, setLibraryOpen] = useState(false);
  if (processing.recipe === undefined) {
    return null;
  }

  const free = processing.orderMode === 'free';
  // No step can be added while the draft has changes, so a changed draft gets a text of its own
  const textOf = free ? order.missingFree : processing.dirty ? order.missingInDraft : order.missing;

  return (
    <div className="grid gap-2" data-testid="recipe-bar">
      <div className="flex items-start gap-2">
        <div className="min-w-0 flex-1">
          <ProfileMenu processing={processing} onManage={() => setLibraryOpen(true)} />
        </div>
        {/* The choice of the recipe is as wide as its label, so the name of the profile takes the rest of the row */}
        {picker ? (
          <RecipePicker
            processing={processing}
            testId="recipe-bar-select"
            className="h-8 w-auto max-w-1/2 shrink-0 px-2"
          />
        ) : null}
      </div>
      <RecipeSaveBar processing={processing} rows={rows} />
      {processing.missing.map((step) => (
        <p
          key={step.processor_key}
          className={cn('text-sm', free ? 'text-status-attention' : 'text-destructive')}
          data-testid={free ? 'recipe-step-missing-free' : 'recipe-step-missing'}
        >
          {textOf(step.reason)}
        </p>
      ))}
      <ProfileLibraryPanel open={libraryOpen} onOpenChange={setLibraryOpen} book={{ processing }} />
    </div>
  );
}
