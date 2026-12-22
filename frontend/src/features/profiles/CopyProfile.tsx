import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { useEffect, useState } from 'react';
import type { BookSchema, RecipeProfileSchema } from '@/api';
import { listBooksApiV1BooksGetOptions } from '@/api/@tanstack/react-query.gen';
import { BOOKS_PAGE_SIZE, pageToShow } from '@/features/books/paging';
import { stepsLine } from '@/features/profiles/ProfileCard';
import { type useCopyProfile, useProfiles } from '@/features/profiles/queries';
import { describeError } from '@/shared/http/problem';
import { MESSAGES } from '@/shared/messages';
import { Button } from '@/shared/ui/button';
import { ErrorAlert } from '@/shared/ui/error-alert';
import { Pager } from '@/shared/ui/pager';
import { SelectField } from '@/shared/ui/select-field';

/**
 * The picker that copies a profile of another book of the account into the open book.
 *
 * It lists the books a page at a time, as the library does, and reads the profiles of the chosen book alone. The copy
 * goes through the export and the import of a profile, so the server checks it as it checks a file.
 */

const labels = MESSAGES.profiles.library.copy;

interface CopyProps {
  destination: string;
  titles: ReadonlyMap<string, string>;
  /** The copy, which the library holds, so its result and its error outlive the picker. */
  copy: ReturnType<typeof useCopyProfile>;
  onCopied: (profile: RecipeProfileSchema) => void;
  onBack: () => void;
}

export function CopyProfile(props: CopyProps): React.JSX.Element {
  const [page, setPage] = useState(1);
  const [sourceId, setSourceId] = useState<string | null>(null);
  // The page being left stays on the screen while the next one loads, so the list and the pager keep their place and
  // the focus of the button that was pressed
  const books = useQuery({
    ...listBooksApiV1BooksGetOptions({ query: { page, size: BOOKS_PAGE_SIZE } }),
    placeholderData: keepPreviousData,
  });

  // A page can be gone by the time it is asked for, for instance after its only book was deleted in another tab, and
  // the server answers it with no books, which would read as an empty library. Only an answer for this page says so
  const pages = books.isPlaceholderData ? undefined : books.data?.pages;
  const target = pages === undefined ? page : pageToShow(page, pages);
  useEffect(() => {
    if (target !== page) {
      setPage(target);
    }
  }, [target, page]);

  // The chosen book is looked up in the books the server answered last, so a book that has left the page, deleted or
  // moved by a new book in another tab, clears the choice and its profiles together
  const choices = books.data?.items.filter((book) => book.id !== props.destination) ?? [];
  const source = choices.find((book) => book.id === sourceId) ?? null;

  return (
    <section className="grid gap-3">
      <Button variant="outline" size="sm" onClick={props.onBack}>
        {labels.back}
      </Button>
      {books.isError ? (
        <ErrorAlert message={describeError(books.error)} />
      ) : books.data === undefined ? (
        <p role="status">{labels.loading}</p>
      ) : (
        <>
          {choices.length === 0 ? (
            <p className="text-sm text-muted-foreground">
              {books.data.pages > 1 ? labels.nextPage : labels.empty}
            </p>
          ) : (
            // The list stays on the screen with the chosen book as its value, so an arrow key on it moves from book to
            // book, as Chromium changes the value of a closed list at once
            <SelectField
              label={labels.source}
              hint={labels.hint}
              disabled={books.isPlaceholderData}
              value={source?.id ?? ''}
              onChange={(event) => {
                // A copy that failed belongs to the book being left
                if (props.copy.isError) {
                  props.copy.reset();
                }

                setSourceId(event.target.value);
              }}
            >
              <option value="" disabled>
                {labels.choose}
              </option>
              {choices.map((book) => (
                <option key={book.id} value={book.id}>
                  {[
                    book.details.title || MESSAGES.books.untitled,
                    book.details.primary_author,
                    book.details.publication_year,
                    MESSAGES.books.counts.pages(book.page_count),
                  ]
                    .filter(Boolean)
                    .join(' · ')}
                </option>
              ))}
            </SelectField>
          )}
          <Pager
            page={page}
            pages={books.data.pages}
            onPageChange={(next) => {
              setSourceId(null);
              setPage(next);
            }}
          />
        </>
      )}
      {source === null ? null : <SourceProfiles key={source.id} {...props} source={source} />}
    </section>
  );
}

/** The profiles of the chosen book, each with the button that copies it into the open book. */
function SourceProfiles({
  source,
  titles,
  copy,
  onCopied,
}: CopyProps & { source: BookSchema }): React.JSX.Element {
  const profiles = useProfiles(source.id, undefined);
  const busy = copy.isPending;
  const error = copy.error ?? profiles.error;

  return (
    <section className="grid gap-3">
      <h2 className="font-medium break-words">
        {labels.from(source.details.title || MESSAGES.books.untitled)}
      </h2>
      {error ? <ErrorAlert message={describeError(error)} /> : null}
      {profiles.isPending ? <p role="status">{MESSAGES.profiles.page.loading}</p> : null}
      {profiles.data?.length === 0 ? (
        <p className="text-sm text-muted-foreground">{labels.emptySource}</p>
      ) : null}
      <ul className="grid gap-2">
        {profiles.data?.map((profile) => (
          <li
            key={profile.id}
            data-testid="source-profile"
            className="grid gap-2 rounded-lg border p-3"
          >
            <h3 className="font-medium break-words">{profile.name}</h3>
            <p className="text-sm text-muted-foreground">
              {MESSAGES.stages.names[profile.stage]} · {stepsLine(profile, titles)}
            </p>
            <Button
              size="sm"
              disabled={busy}
              onClick={() =>
                copy.mutate({ sourceId: source.id, profileId: profile.id }, { onSuccess: onCopied })
              }
              data-testid="copy-profile"
            >
              {busy && copy.variables?.profileId === profile.id ? labels.copying : labels.action}
            </Button>
          </li>
        ))}
      </ul>
    </section>
  );
}
