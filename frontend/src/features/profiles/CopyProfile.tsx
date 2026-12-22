import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import type { BookSchema, RecipeProfileSchema } from '@/api';
import { listBooksApiV1BooksGetOptions } from '@/api/@tanstack/react-query.gen';
import { BOOKS_PAGE_SIZE } from '@/features/books/paging';
import { stepsLine } from '@/features/profiles/ProfileCard';
import { useExportProfile, useImportProfile, useProfiles } from '@/features/profiles/queries';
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
  onCopied: (profile: RecipeProfileSchema) => void;
  onBack: () => void;
}

export function CopyProfile(props: CopyProps): React.JSX.Element {
  const [page, setPage] = useState(1);
  const [source, choose] = useState<BookSchema | null>(null);
  const books = useQuery({
    ...listBooksApiV1BooksGetOptions({ query: { page, size: BOOKS_PAGE_SIZE } }),
    enabled: source === null,
  });
  if (source) {
    return <SourceProfiles {...props} source={source} onChangeBook={() => choose(null)} />;
  }

  const choices = books.data?.items.filter((book) => book.id !== props.destination) ?? [];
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
            <SelectField
              label={labels.source}
              hint={labels.hint}
              value=""
              onChange={(event) =>
                choose(choices.find((book) => book.id === event.target.value) ?? null)
              }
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
          <Pager page={page} pages={books.data.pages} onPageChange={setPage} />
        </>
      )}
    </section>
  );
}

/** Exchange an identifier-free snapshot through the same validation as a profile file. */
function SourceProfiles({
  source,
  destination,
  titles,
  onCopied,
  onChangeBook,
  onBack,
}: CopyProps & { source: BookSchema; onChangeBook: () => void }): React.JSX.Element {
  const profiles = useProfiles(source.id, undefined);
  const read = useExportProfile(source.id);
  const write = useImportProfile(destination);
  const busy = read.isPending || write.isPending;
  const error = read.error ?? write.error ?? profiles.error;

  function copy(profileId: string): void {
    write.reset();
    read.mutate(profileId, {
      onSuccess: (snapshot) =>
        write.mutate({ path: { book_id: destination }, body: snapshot }, { onSuccess: onCopied }),
    });
  }

  return (
    <section className="grid gap-3">
      <div className="flex flex-wrap gap-2">
        <Button variant="outline" size="sm" disabled={busy} onClick={onBack}>
          {labels.back}
        </Button>
        <Button variant="outline" size="sm" disabled={busy} onClick={onChangeBook}>
          {labels.change}
        </Button>
      </div>
      <h2 className="font-medium break-words">
        {labels.from(source.details.title || MESSAGES.books.untitled)}
      </h2>
      <p className="text-sm text-muted-foreground">{labels.hint}</p>
      {error ? <ErrorAlert message={describeError(error)} /> : null}
      {profiles.isPending ? <p role="status">{MESSAGES.profiles.page.loading}</p> : null}
      {profiles.data?.length === 0 ? <p>{MESSAGES.profiles.library.emptyAll}</p> : null}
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
              onClick={() => copy(profile.id)}
              data-testid="copy-profile"
            >
              {busy && read.variables === profile.id ? labels.copying : labels.action}
            </Button>
          </li>
        ))}
      </ul>
    </section>
  );
}
