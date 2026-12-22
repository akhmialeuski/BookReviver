import { Dialog as SheetPrimitive } from 'radix-ui';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { OverlayPage } from '@/shared/ui/fixtures';
import { Sheet, SheetContent, SheetTitle } from '@/shared/ui/sheet';

/**
 * The sheet around Radix: once it closes, the focus goes back to its trigger only when the reader has not moved it
 * elsewhere.
 */

function sheet(open: boolean): React.JSX.Element {
  return (
    <Sheet open={open}>
      <SheetPrimitive.Trigger data-testid="trigger">Open</SheetPrimitive.Trigger>
      <SheetContent aria-describedby={undefined}>
        <SheetTitle>Pages</SheetTitle>
      </SheetContent>
    </Sheet>
  );
}

describe('Sheet', () => {
  describe('focus after the sheet closes', () => {
    let page: OverlayPage;

    beforeEach(() => {
      vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
      page = new OverlayPage(sheet);
    });

    afterEach(() => {
      page.remove();
      vi.unstubAllGlobals();
    });

    it('keeps the focus the reader moved to the picture before it returns', async () => {
      await page.close();
      page.picture.focus();

      await page.settle();

      expect(document.activeElement).toBe(page.picture);
    });

    it('returns the focus to the trigger when no other element holds it', async () => {
      await page.close();

      await page.settle();

      expect(document.activeElement).toBe(page.trigger);
    });
  });
});
