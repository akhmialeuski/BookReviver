/**
 * Radix schedules the return of focus to the trigger after an overlay unmounts. A menu or a panel fades out first, so
 * by then the reader may have focused the canvas or opened another menu, and the trigger would take the next key
 * press from it. The shared overlays use this as the default of `onCloseAutoFocus`: focus returns to the trigger only
 * when no other element holds it.
 */
export function preserveNewFocus(event: Event): void {
  const focused = document.activeElement;
  if (focused && focused !== document.body) event.preventDefault();
}
