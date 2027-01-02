import type { UseQueryResult } from '@tanstack/react-query';
import { useCallback, useState } from 'react';
import type { PageVersionSchema } from '@/api';
import type { EditorScene } from '@/features/editors/scene';
import { LineHighlight } from '@/features/recognition/LineHighlight';
import { usePageText } from '@/features/recognition/queries';
import { TextPanel } from '@/features/recognition/TextPanel';
import { leftOutOf, type PageText, textSizeOf } from '@/features/recognition/text';

/**
 * The text of the open page beside the page, for a result that holds the text a step read.
 *
 * Any step whose result points at a file of text gets it, so the screen asks the version and names no step. The
 * selected line belongs to the version it was picked on, so another page or another result starts with none, and the
 * text and the page select it alike.
 */

/** The text of the result on show and the line selected in it. */
export interface PageReading {
  version: PageVersionSchema;
  text: UseQueryResult<PageText>;
  /** The place of the selected line, or null when none is. */
  selected: number | null;
  select: (index: number) => void;
}

/**
 * Follow the text of the result on show.
 *
 * @param version The result the canvas shows the page of, or null or undefined when there is none.
 * @returns The reading, or null for a result that holds no text.
 */
export function usePageReading(version: PageVersionSchema | null | undefined): PageReading | null {
  const path = version?.text ?? null;
  const text = usePageText(path);
  const versionId = version?.id ?? null;

  const [picked, setPicked] = useState<{ versionId: string | null; index: number | null }>({
    versionId: null,
    index: null,
  });
  const select = useCallback((index: number) => setPicked({ versionId, index }), [versionId]);

  if (version === null || version === undefined || path === null) {
    return null;
  }

  return {
    version,
    text,
    selected: picked.versionId === versionId ? picked.index : null,
    select,
  };
}

/** The selected line lit up on the page, for the overlay of the canvas. */
export function ReadingOverlay({
  reading,
  scene,
}: {
  reading: PageReading;
  scene: EditorScene;
}): React.JSX.Element | null {
  const lines = reading.text.data?.lines;
  return lines === undefined ? null : (
    <LineHighlight
      scene={scene}
      size={textSizeOf(reading.version)}
      lines={lines}
      selected={reading.selected}
      onSelect={reading.select}
    />
  );
}

/** The page on the left and its text on the right, or the text under the page in a narrow window. */
export function ReadingSplit({
  reading,
  children,
}: {
  reading: PageReading;
  /** The canvas of the page. */
  children: React.ReactNode;
}): React.JSX.Element {
  return (
    <div className="flex size-full flex-col md:flex-row" data-testid="reading-split">
      <div className="relative min-h-0 min-w-0 flex-1">{children}</div>
      <div className="h-2/5 min-h-0 shrink-0 border-t bg-background md:h-auto md:w-2/5 md:border-t-0 md:border-l">
        <TextPanel
          text={reading.text.data}
          leftOut={leftOutOf(reading.version)}
          failed={reading.text.isError}
          selected={reading.selected}
          onSelect={reading.select}
        />
      </div>
    </div>
  );
}
