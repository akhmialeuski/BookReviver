import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { Dialog, DialogContent, DialogTitle, DialogTrigger } from '@/shared/ui/dialog';
import { OverlayPage } from '@/shared/ui/fixtures';

/**
 * The dialog around Radix: once it closes, the focus goes back to its trigger only when the reader has not moved it
 * elsewhere.
 */

function dialog(open: boolean): React.JSX.Element {
  return (
    <Dialog open={open}>
      <DialogTrigger data-testid="trigger">Open</DialogTrigger>
      <DialogContent aria-describedby={undefined}>
        <DialogTitle>Steps</DialogTitle>
      </DialogContent>
    </Dialog>
  );
}

describe('Dialog', () => {
  describe('focus after the dialog closes', () => {
    let page: OverlayPage;

    beforeEach(() => {
      vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
      page = new OverlayPage(dialog);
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
