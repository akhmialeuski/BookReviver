import { CheckIcon, SparklesIcon } from 'lucide-react';
import { useEffect, useRef } from 'react';
import {
  blocksOf,
  countsOf,
  DOUBT_CLASS,
  type PageText,
  placedWords,
  type ReadLine,
  WORD_SEPARATOR,
} from '@/features/processing/text';
import { cn } from '@/shared/lib/utils';
import { MESSAGES } from '@/shared/messages';
import { ErrorAlert } from '@/shared/ui/error-alert';

/**
 * The text a step of Recognition read on the open page, beside the page on the canvas: its lines in reading order, a
 * gap between two blocks, each word marked by how much the step doubts it, and the counts of the lines and the doubted
 * words at the top.
 *
 * A line is a button, so a click or the keyboard selects it, and the line selected on the page is scrolled into view. A
 * line a person checked in Proofreading is marked so, and one a model suggests another text for is marked with it.
 */

const labels = MESSAGES.recognition;
const PERCENT = 100;

function LineButton({
  line,
  index,
  selected,
  onSelect,
}: {
  line: ReadLine;
  index: number;
  selected: boolean;
  onSelect: (index: number) => void;
}): React.JSX.Element {
  const ref = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (selected) {
      ref.current?.scrollIntoView?.({ block: 'nearest' });
    }
  }, [selected]);

  return (
    <button
      ref={ref}
      type="button"
      className={cn(
        'block w-full rounded-sm px-1.5 py-0.5 text-left font-serif leading-relaxed hover:bg-muted',
        selected && 'bg-primary/10 ring-1 ring-primary hover:bg-primary/10',
      )}
      aria-pressed={selected}
      data-testid="text-line"
      data-index={index}
      data-selected={selected}
      data-checked={line.checked}
      data-suggested={line.suggestion !== null}
      onClick={() => onSelect(index)}
    >
      {line.checked ? (
        <CheckIcon className="mr-1 inline size-3 text-status-done" aria-label={labels.checked} />
      ) : line.suggestion === null ? null : (
        <SparklesIcon
          className="mr-1 inline size-3 text-status-attention"
          aria-label={labels.suggested(line.suggestion)}
        />
      )}
      {placedWords(line).map(({ word, start }) => (
        <span key={start}>
          {start === 0 ? null : WORD_SEPARATOR}
          <span
            className={DOUBT_CLASS[word.doubt]}
            title={labels.confidence(Math.round(word.confidence * PERCENT))}
            data-testid="text-word"
            data-doubt={word.doubt}
          >
            {word.text}
          </span>
        </span>
      ))}
    </button>
  );
}

export function TextPanel({
  text,
  leftOut,
  failed,
  selected,
  onSelect,
}: {
  /** The text of the page, or undefined while it is read. */
  text: PageText | undefined;
  /** How many words found on the page the model of the step left out, which the lines do not show. */
  leftOut: number;
  /** Whether the text could not be read. */
  failed: boolean;
  /** The place of the selected line, or null when none is. */
  selected: number | null;
  onSelect: (index: number) => void;
}): React.JSX.Element {
  if (failed) {
    return (
      <div className="p-3">
        <ErrorAlert message={labels.failed} />
      </div>
    );
  }
  if (text === undefined) {
    return <p className="p-3 text-sm text-muted-foreground">{labels.loading}</p>;
  }
  const counts = countsOf(text.lines);

  return (
    <section
      className="flex size-full flex-col"
      aria-label={labels.region}
      data-testid="text-panel"
    >
      <header className="grid gap-0.5 border-b px-3 py-2">
        <h2 className="text-sm font-medium">{labels.title}</h2>
        <p className="text-xs text-muted-foreground" data-testid="text-counts">
          {labels.counts(counts.lines, counts.doubtful, counts.likelyWrong)}
        </p>
        {leftOut > 0 ? (
          <p className="text-xs text-status-attention" data-testid="text-left-out">
            {labels.leftOut(leftOut)}
          </p>
        ) : null}
      </header>
      {text.lines.length === 0 ? (
        <p className="p-3 text-sm text-muted-foreground">{labels.empty}</p>
      ) : (
        <div className="min-h-0 flex-1 overflow-y-auto p-2" title={labels.hint}>
          <div className="grid gap-3 text-sm">
            {blocksOf(text.lines).map((block) => (
              <div key={block.lines[0]?.index} className="grid gap-0.5" data-testid="text-block">
                {block.lines.map(({ line, index }) => (
                  <LineButton
                    key={index}
                    line={line}
                    index={index}
                    selected={index === selected}
                    onSelect={onSelect}
                  />
                ))}
              </div>
            ))}
          </div>
        </div>
      )}
    </section>
  );
}
