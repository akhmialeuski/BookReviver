import { ChevronDownIcon, ChevronUpIcon } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import {
  nextWaiting,
  type ProofLine,
  type ProofState,
  proofCountsOf,
  proofTextOf,
  selectionKeyOf,
  shownLineOf,
  suggestedWords,
  useSelectedLine,
  withCorrection,
  withoutCorrection,
  withoutStale,
} from '@/features/editors/proof';
import type { PanelProps } from '@/features/editors/types';
import type { TextCorrectionsShape } from '@/features/processing/shapes';
import { DOUBT_CLASS, placedWords, WORD_SEPARATOR } from '@/features/processing/text';
import { useInputText } from '@/features/processing/textQueries';
import { cn } from '@/shared/lib/utils';
import { MESSAGES } from '@/shared/messages';
import { Button } from '@/shared/ui/button';
import { ErrorAlert } from '@/shared/ui/error-alert';
import { Input } from '@/shared/ui/input';

/**
 * The part of the editor of Proofreading in the panel: how many lines wait, the line being checked with the text it was
 * read as and what a model suggests, the ways to give it its text, and the lines of the page to pick another from.
 *
 * Only a person makes the text of a line: accepting the suggestion, keeping the line as read and typing a text each
 * save a correction of the line, which the step of the corrections writes into the text, and the next line that waits
 * is selected. A correction that no line is read as any more, since the page was read again, is shown so the person can
 * drop it.
 */

const labels = MESSAGES.editors.proof;

/** The keys that, with Alt, go to the line that waits above or below. */
const MOVE_KEYS = { up: 'ArrowUp', down: 'ArrowDown' } as const;

/** How a line of the list is marked by where it stands. */
const STATE_CLASS: Readonly<Record<ProofState, string>> = {
  checked: 'text-muted-foreground',
  waiting: 'border-l-2 border-status-attention',
  sure: '',
};

function LineCheck({
  line,
  focused,
  onGive,
  onTakeBack,
  onMove,
}: {
  line: ProofLine;
  /** Whether the field of the text takes the focus, which it does once the person picked or saved a line. */
  focused: boolean;
  onGive: (text: string) => void;
  onTakeBack: () => void;
  onMove: (step: 1 | -1) => void;
}): React.JSX.Element {
  const { suggestion } = line.line;
  const [value, setValue] = useState(line.correction?.text ?? suggestion ?? line.read);
  const field = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (focused) {
      field.current?.focus();
    }
  }, [focused]);

  return (
    <section
      className="grid gap-2 rounded-md border p-2"
      aria-label={labels.line(line.index + 1)}
      data-testid="proof-line"
      data-index={line.index}
      data-state={line.state}
    >
      <h3 className="text-xs font-medium text-muted-foreground">
        {labels.line(line.index + 1)} · {labels.states[line.state]}
      </h3>
      <div className="grid gap-0.5">
        <span className="text-xs text-muted-foreground">{labels.read}</span>
        <p className="font-serif" data-testid="proof-read">
          {placedWords(line.line).map(({ word, start }) => (
            <span key={start}>
              {start === 0 ? null : WORD_SEPARATOR}
              <span className={DOUBT_CLASS[word.doubt]} data-doubt={word.doubt}>
                {word.text}
              </span>
            </span>
          ))}
        </p>
      </div>
      {suggestion === null ? null : (
        <div className="grid gap-0.5">
          <span className="text-xs text-muted-foreground">{labels.suggested}</span>
          <p className="font-serif" data-testid="proof-suggestion">
            {suggestedWords(line.read, suggestion).map(({ text, changed, start }) => (
              <span key={start}>
                {start === 0 ? null : WORD_SEPARATOR}
                {changed ? (
                  <mark
                    className="rounded-sm bg-status-attention/20 px-0.5"
                    data-testid="proof-changed"
                  >
                    {text}
                  </mark>
                ) : (
                  text
                )}
              </span>
            ))}
          </p>
        </div>
      )}
      {line.correction === null ? null : (
        <div className="grid gap-0.5">
          <span className="text-xs text-muted-foreground">{labels.given}</span>
          <p className="font-serif" data-testid="proof-given">
            {line.correction.text === '' ? labels.removed : line.correction.text}
          </p>
        </div>
      )}
      <form
        className="flex gap-2"
        onSubmit={(event) => {
          event.preventDefault();
          onGive(value);
        }}
      >
        <Input
          ref={field}
          className="font-serif"
          value={value}
          aria-label={labels.text}
          title={labels.textHint}
          data-testid="proof-text"
          onChange={(event) => setValue(event.target.value)}
          onKeyDown={(event) => {
            // Alt and an arrow go to the line that waits above or below, as the buttons of the panel do
            if (event.altKey && (event.key === MOVE_KEYS.up || event.key === MOVE_KEYS.down)) {
              event.preventDefault();
              onMove(event.key === MOVE_KEYS.up ? -1 : 1);
            }
          }}
        />
        <Button type="submit" size="sm" data-testid="proof-save">
          {labels.save}
        </Button>
      </form>
      <div className="flex flex-wrap gap-2">
        {suggestion === null ? null : (
          <Button size="sm" data-testid="proof-accept" onClick={() => onGive(suggestion)}>
            {labels.accept}
          </Button>
        )}
        <Button
          variant="outline"
          size="sm"
          data-testid="proof-keep"
          onClick={() => onGive(line.read)}
        >
          {labels.keep}
        </Button>
        {line.correction === null ? null : (
          <Button variant="ghost" size="sm" data-testid="proof-take-back" onClick={onTakeBack}>
            {labels.takeBack}
          </Button>
        )}
      </div>
    </section>
  );
}

export function ProofPanel({
  shape,
  context,
  onCommit,
}: PanelProps<TextCorrectionsShape>): React.JSX.Element {
  const { text, failed, missing } = useInputText(context.bookId, context.made);
  const [stored, choose] = useSelectedLine(selectionKeyOf(context));
  // The field of the text takes the focus once the person works in the panel, and not when the stage opens, so the keys
  // of the page still turn it until then
  const [working, setWorking] = useState(false);

  if (failed) {
    return <ErrorAlert message={labels.failed} />;
  }
  if (missing) {
    return <p className="text-sm text-muted-foreground">{labels.noText}</p>;
  }
  if (text.data === undefined) {
    return <p className="text-sm text-muted-foreground">{labels.loading}</p>;
  }

  const read = text.data;
  const proof = proofTextOf(read, shape);
  const counts = proofCountsOf(proof.lines);
  const selected = shownLineOf(proof.lines, stored);
  const line = selected === null ? undefined : proof.lines[selected];

  const select = (index: number): void => {
    setWorking(true);
    choose(index);
  };

  // The corrections are saved, and the next line that waits is the one to check, or the same line when none waits
  const give = (from: ProofLine, given: string): void => {
    const next = withCorrection(proof, from, given);
    onCommit(next);
    select(nextWaiting(proofTextOf(read, next).lines, from.index, 1) ?? from.index);
  };

  // A line taken back stays selected, so the person can give it another text
  const takeBack = (from: ProofLine): void => {
    onCommit(withoutCorrection(proof, from));
    select(from.index);
  };

  const move = (step: 1 | -1): void => {
    const found = nextWaiting(proof.lines, selected, step);
    if (found !== null) {
      select(found);
    }
  };

  return (
    <div className="grid basis-full gap-2" data-testid="proof-panel">
      <div className="flex items-center justify-between gap-2">
        <p className="text-sm" data-testid="proof-counts">
          {labels.counts(counts.waiting, counts.checked, counts.lines)}
        </p>
        <div className="flex gap-1">
          <Button
            variant="ghost"
            size="icon-sm"
            aria-label={labels.previous}
            disabled={counts.waiting === 0}
            data-testid="proof-previous"
            onClick={() => move(-1)}
          >
            <ChevronUpIcon />
          </Button>
          <Button
            variant="ghost"
            size="icon-sm"
            aria-label={labels.next}
            disabled={counts.waiting === 0}
            data-testid="proof-next"
            onClick={() => move(1)}
          >
            <ChevronDownIcon />
          </Button>
        </div>
      </div>
      {proof.stale.length === 0 ? null : (
        <div className="grid gap-1 text-sm" data-testid="proof-stale">
          <div className="flex items-center justify-between gap-2">
            <span>{labels.stale(proof.stale.length)}</span>
            <Button variant="outline" size="sm" onClick={() => onCommit(withoutStale(proof))}>
              {labels.dropStale}
            </Button>
          </div>
          <ul className="grid gap-1 font-serif" data-testid="proof-lost">
            {proof.stale.map(({ line: place, read: was, text: given }) => (
              <li key={`${place}|${was}`}>{labels.lost(place + 1, was, given)}</li>
            ))}
          </ul>
        </div>
      )}
      {line === undefined ? (
        <p className="text-sm text-muted-foreground">
          {proof.lines.length === 0 ? labels.empty : labels.allChecked}
        </p>
      ) : (
        <LineCheck
          key={[line.index, line.read, line.line.suggestion, line.correction?.text].join('|')}
          line={line}
          focused={working}
          onGive={(given) => give(line, given)}
          onTakeBack={() => takeBack(line)}
          onMove={move}
        />
      )}
      <ol
        className="grid max-h-80 gap-0.5 overflow-y-auto text-sm"
        aria-label={labels.lines}
        data-testid="proof-lines"
      >
        {proof.lines.map((entry) => (
          <li key={entry.index}>
            <button
              type="button"
              className={cn(
                'block w-full rounded-sm px-1.5 py-0.5 text-left font-serif hover:bg-muted',
                STATE_CLASS[entry.state],
                entry.index === selected && 'bg-primary/10 ring-1 ring-primary hover:bg-primary/10',
              )}
              aria-pressed={entry.index === selected}
              data-testid="proof-entry"
              data-state={entry.state}
              onClick={() => select(entry.index)}
            >
              {entry.correction === null
                ? entry.read
                : entry.correction.text === ''
                  ? labels.removed
                  : entry.correction.text}
            </button>
          </li>
        ))}
      </ol>
    </div>
  );
}
