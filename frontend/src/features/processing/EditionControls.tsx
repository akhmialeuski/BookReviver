import { BookDownIcon, DownloadIcon, LoaderCircleIcon, TriangleAlertIcon } from 'lucide-react';
import {
  EDITION_FORMATS,
  editionOf,
  editionUrl,
  isBinding,
  useBindEdition,
  useEditions,
} from '@/features/processing/editions';
import { useActiveJobs } from '@/features/processing/stageQueries';
import { describeError } from '@/shared/http/problem';
import { formatBytes, formatDateTime } from '@/shared/lib/format';
import { MESSAGES } from '@/shared/messages';
import { Button } from '@/shared/ui/button';
import { ErrorAlert } from '@/shared/ui/error-alert';

/**
 * The edition of the book under the run of the Typesetting stage: a button for each format that binds the pages kept in
 * the book, as they are set now, into one file, and the link that downloads the last edition of that format.
 *
 * A page not set yet, or whose setting is out of date, is bound as an empty page, so part of the book can be looked at,
 * and the details say how many pages were set. The server refuses to bind until one page is set, and the reason is
 * shown under the buttons, as is the reason the editions could not be read, so a failed read never looks like a book
 * never bound. An edition bound before its pages, the description of the book or its numbering changed stays
 * downloadable and says it is behind. The buttons wait while a binding is queued or running, and the list follows the end of the job through the
 * change of the book it makes.
 */

const labels = MESSAGES.processing.editions;

export function EditionControls({ bookId }: { bookId: string }): React.JSX.Element {
  const editions = useEditions(bookId);
  const bind = useBindEdition(bookId);
  const activeJobs = useActiveJobs(bookId);
  const busy = bind.isPending || isBinding(activeJobs.data);
  const failure = editions.isError ? editions.error : bind.error;

  return (
    <section
      className="mt-3 grid gap-2 border-t pt-3"
      aria-label={labels.title}
      data-testid="editions"
    >
      <h3 className="text-sm font-medium">{labels.title}</h3>
      <p className="text-xs text-muted-foreground">{labels.hint}</p>
      <div className="grid gap-2">
        {EDITION_FORMATS.map((format) => {
          const name = labels.formats[format];
          const edition = editionOf(editions.data, format);

          return (
            <div key={format} className="grid gap-1" data-testid={`edition-${format}`}>
              <div className="flex flex-wrap items-center gap-2">
                <Button
                  variant="outline"
                  size="sm"
                  disabled={busy}
                  data-testid={`bind-${format}`}
                  onClick={() => bind.mutate({ path: { book_id: bookId }, body: { format } })}
                >
                  {busy ? <LoaderCircleIcon className="animate-spin" /> : <BookDownIcon />}
                  {busy
                    ? labels.binding
                    : edition === undefined
                      ? labels.bind(name)
                      : labels.bindAgain(name)}
                </Button>
                {edition === undefined ? null : (
                  <Button asChild variant="link" size="sm" className="px-0">
                    <a
                      href={editionUrl(bookId, format)}
                      download
                      data-testid={`download-${format}`}
                    >
                      <DownloadIcon />
                      {labels.download(name)}
                    </a>
                  </Button>
                )}
              </div>
              {edition === undefined ? null : (
                <p
                  className="text-xs text-muted-foreground"
                  data-testid={`edition-details-${format}`}
                >
                  {labels.details(
                    edition.pages,
                    edition.set_pages,
                    formatBytes(edition.size_bytes),
                    formatDateTime(edition.built_at),
                  )}
                </p>
              )}
              {edition === undefined || edition.current ? null : (
                <p
                  className="flex items-center gap-1.5 text-xs text-amber-700 dark:text-amber-400"
                  data-testid={`edition-outdated-${format}`}
                >
                  <TriangleAlertIcon className="size-3.5" />
                  {labels.outdated}
                </p>
              )}
            </div>
          );
        })}
      </div>
      {failure === null ? null : <ErrorAlert message={describeError(failure)} />}
    </section>
  );
}
