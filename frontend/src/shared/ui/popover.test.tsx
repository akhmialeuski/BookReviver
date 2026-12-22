import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { OverlayPage } from '@/shared/ui/fixtures';
import { Popover, PopoverContent, PopoverTrigger } from '@/shared/ui/popover';

/**
 * The popover around Radix: once it closes, the focus goes back to its trigger only when the reader has not moved it
 * elsewhere.
 */

function popover(open: boolean): React.JSX.Element {
  return (
    <Popover open={open}>
      <PopoverTrigger data-testid="trigger">Open</PopoverTrigger>
      <PopoverContent>
        <button type="button">Apply</button>
      </PopoverContent>
    </Popover>
  );
}

describe('Popover', () => {
  describe('focus after the popover closes', () => {
    let page: OverlayPage;

    beforeEach(() => {
      vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
      page = new OverlayPage(popover);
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
