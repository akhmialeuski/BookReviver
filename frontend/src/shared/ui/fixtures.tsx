import { act, type ReactNode } from 'react';
import { createRoot, type Root } from 'react-dom/client';

/**
 * A page for the tests of the shared overlays: an overlay with its trigger, and a picture outside it that the reader
 * may focus while the overlay closes. Radix returns the focus to the trigger on a timer after the overlay unmounts, so
 * a test closes the overlay, moves the focus or leaves it, and then lets that timer run.
 */

/** An overlay of the shared wrappers, drawn open or closed, whose trigger has the test id `trigger`. */
export type Overlay = (open: boolean) => ReactNode;

export class OverlayPage {
  private readonly container = document.createElement('div');
  private readonly root: Root;
  private readonly overlay: Overlay;

  constructor(overlay: Overlay) {
    this.overlay = overlay;
    document.body.append(this.container);
    this.root = createRoot(this.container);
  }

  /** Opens the overlay from its focused trigger and closes it, before Radix has returned the focus. */
  async close(): Promise<void> {
    this.draw(false);
    this.trigger.focus();

    this.draw(true);
    await this.settle();

    this.draw(false);
  }

  /** Runs the timers Radix has scheduled, the return of the focus among them. */
  async settle(): Promise<void> {
    await act(async () => new Promise((resolve) => setTimeout(resolve)));
  }

  get trigger(): HTMLElement {
    return this.element('trigger');
  }

  get picture(): HTMLElement {
    return this.element('picture');
  }

  remove(): void {
    act(() => this.root.unmount());
    this.container.remove();
  }

  private draw(open: boolean): void {
    act(() =>
      this.root.render(
        <>
          {this.overlay(open)}
          <div tabIndex={-1} data-testid="picture" />
        </>,
      ),
    );
  }

  private element(id: string): HTMLElement {
    const found = document.querySelector<HTMLElement>(`[data-testid="${id}"]`);
    if (!found) throw new Error(`Missing ${id}`);
    return found;
  }
}
