/**
 * Radix schedules focus restoration after an overlay unmounts. By then the
 * reader may have focused the canvas or opened another menu. Let Radix
 * return to the trigger only when the document has no other focus target.
 */
export function preserveNewFocus(event: Event): void {
  const focused = document.activeElement;
  if (focused && focused !== document.body) event.preventDefault();
}
