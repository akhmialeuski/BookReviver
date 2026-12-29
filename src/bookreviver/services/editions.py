"""The editions of a book: the pages the Typesetting stage set, bound into one file of a format a reader opens.

An edition is bound from the pages kept in the book, in book order, so the file shows the book as it is set now, and
it can be bound as soon as one page is set, to look at part of the book. A page is bound from its current version of
Typesetting while that version is up to date. A page not set yet, set before it changed, or whose setting failed is
bound as an empty page, as is a leaf the program drew, which is never set: the paper of the set page before it, or
after it for the pages that open the book. So the file has a page for every page of the book and the numbering of the
book names them all. Binding is a job, which writes the file under a key of its own, writes the numbering of the book
into it, keeps the edition in the record of the book in place of the last one of its format and then removes the file
of that one. The book tells an edition that still shows its pages from one bound before they were set again by the
versions it keeps.
"""

import contextlib
import hashlib
from datetime import UTC, datetime
from functools import partial
from typing import TYPE_CHECKING
from uuid import uuid4

import anyio
from attrs import evolve, frozen

from bookreviver.core.content import BookContent
from bookreviver.domain.editions import Edition, EditionStatus
from bookreviver.domain.errors import ConflictError, DomainError, NotFoundError
from bookreviver.domain.ids import EditionId
from bookreviver.domain.images import Rendition, Renditions
from bookreviver.domain.jobs import EditionBinding, JobEnd, JobKind, JobState
from bookreviver.domain.keys import BookKeys
from bookreviver.domain.stages import Stage, StageState
from bookreviver.domain.versions import VersionData, VersionScale, VersionState
from bookreviver.ports.imaging import BoundPage

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Mapping
    from pathlib import Path

    from bookreviver.core.book import Book
    from bookreviver.domain.books import BookDetails, BookRecord
    from bookreviver.domain.editions import EditionFormat
    from bookreviver.domain.ids import PageVersionId, StorageKey
    from bookreviver.domain.jobs import Job
    from bookreviver.domain.page_label_rules import BookLabeling
    from bookreviver.domain.pages import Page
    from bookreviver.domain.stages import PageStage
    from bookreviver.domain.versions import PageVersion
    from bookreviver.ports.imaging import BookBinder, PageLabelWriter
    from bookreviver.ports.persistence import BookRepositories
    from bookreviver.ports.runtime import JobControl
    from bookreviver.services.job_starter import JobStarter

# The states of the Typesetting stage of a page whose setting does not show the page as it is now
UNBOUND_STATES: frozenset[StageState] = frozenset({StageState.STALE, StageState.FAILED})
NO_SET: str = 'No page kept in the book is set in type yet. Run the Typesetting stage first.'
# The tools of a format, such as those of DjVu, may be missing on a server, which then binds no file of it
NO_BINDER: str = 'This server cannot bind a .{format} file, since its tools are not installed. Ask its administrator.'
NO_EDITION: str = 'The book has no {format} edition yet.'
FILE_NAME: str = '{title}.{format}'
# The name every edition of a book carries, from the name of the directory of the book
IDENTIFIER: str = 'urn:bookreviver:{name}'


@frozen(kw_only=True)
class EditionFile:
    """The file of an edition, as a reader downloads it.

    :ivar path: Local path of the file.
    :ivar name: The name to save it under: the title of the book with the extension of its format.
    """

    path: Path
    name: str


@frozen(kw_only=True)
class SetPages:
    """The pages kept in a book, in book order, with the current version of Typesetting each is bound from.

    :ivar versions: The version every page is bound from, or None for a page bound as an empty page.
    """

    versions: tuple[PageVersion | None, ...]

    @classmethod
    def read(cls, content: BookContent) -> SetPages:
        """Read the versions of the pages kept in the book.

        :param content: The book of the transaction.
        :type content: BookContent
        :returns: The versions.
        :rtype: SetPages
        :raises ConflictError: If no page the book keeps is set as it is now.
        """
        records = content.pages.stages(Stage.TYPESETTING)
        heads = {head.page_id: head for head in content.pages.heads(Stage.TYPESETTING)}
        versions = tuple(
            cls._version(page.page, records.get(page.id), heads.get(page.id))
            for page in content.pages.all()
            if page.page.included
        )
        if all(version is None for version in versions):
            raise ConflictError(NO_SET)
        return cls(versions=versions)

    @property
    def ids(self) -> tuple[PageVersionId | None, ...]:
        """The identifiers of the versions in book order, None for an empty page."""
        return tuple(None if version is None else version.id for version in self.versions)

    def bound(self, opened: Mapping[PageVersionId, Path]) -> list[BoundPage]:
        """Name the files each page is bound from.

        :param opened: The local path of the directory of every version a page is bound from.
        :type opened: Mapping[PageVersionId, Path]
        :returns: The pages in book order.
        :rtype: list[BoundPage]
        """
        settings = [None if version is None else opened[version.id] for version in self.versions]
        pages: list[BoundPage] = []

        for index, (version, directory) in enumerate(zip(self.versions, settings, strict=True)):
            if version is not None and directory is not None:
                image = directory / (version.renditions or Renditions()).full
                pages.append(
                    BoundPage(
                        setting=directory / Rendition.SETTING, image=image, document=directory / Rendition.DOCUMENT
                    )
                )
                continue

            nearest = next(path for path in [*reversed(settings[:index]), *settings[index:]] if path is not None)
            pages.append(BoundPage(setting=nearest / Rendition.SETTING))

        return pages

    @staticmethod
    def _version(page: Page, record: PageStage | None, head: PageVersion | None) -> PageVersion | None:
        """Take the current version of Typesetting of a page while it is up to date, which the page is bound from.

        :param page: The page.
        :type page: Page
        :param record: Where the page stands in the Typesetting stage, or None for a page the stage has not run on.
        :type record: PageStage | None
        :param head: The current version of Typesetting of the page, or None for a page the stage has no result of.
        :type head: PageVersion | None
        :returns: The version, or None for a leaf and a page that is not set, or whose setting is out of date or
                  failed, which are bound as empty pages.
        :rtype: PageVersion | None
        """
        if page.is_leaf or head is None or (record is not None and record.state in UNBOUND_STATES):
            return None
        if head.state is not VersionState.READY or head.scale is not VersionScale.FULL:
            return None
        return head if VersionData.SET_LINES in head.data else None


@frozen(kw_only=True)
class Binding:
    """What an edition is bound from: the set pages, the description of the book and the numbering of its pages.

    :ivar pages: The set pages.
    :ivar details: The description of the book, which the file names its title, authors and language by.
    :ivar labeling: The numbering of the pages kept in the book.
    """

    pages: SetPages
    details: BookDetails
    labeling: BookLabeling

    @classmethod
    def read(cls, repos: BookRepositories) -> Binding:
        """Read what an edition of the book is bound from.

        :param repos: Repositories of the transaction.
        :type repos: BookRepositories
        :returns: The set pages, the description and the numbering.
        :rtype: Binding
        :raises ConflictError: If no page the book keeps is set as it is now.
        """
        content = BookContent(repos)
        return cls(pages=SetPages.read(content), details=content.record.details, labeling=content.pages.labeling())

    @property
    def digest(self) -> str:
        """Digest of the description and the numbering, which an edition keeps to tell a change of either since.

        Both are frozen values whose representation lists every field in a fixed order, so equal values give equal
        digests in any process.
        """
        return hashlib.sha256(repr((self.details, self.labeling)).encode()).hexdigest()

    def holds(self, edition: Edition) -> bool:
        """Tell whether an edition was bound from the pages, the description and the numbering of the book as they are.

        :param edition: The edition.
        :type edition: Edition
        :returns: Whether the edition shows the book as it is now.
        :rtype: bool
        """
        return edition.versions == self.pages.ids and edition.digest == self.digest


class Editions:
    """Binds the editions of the books it is given, lists the editions a book keeps and opens the file of one."""

    def __init__(
        self,
        *,
        binders: Mapping[EditionFormat, BookBinder],
        label_writers: Mapping[EditionFormat, PageLabelWriter],
        starter: JobStarter,
    ) -> None:
        """Keep the binder and the writer of the numbering of every format, and the starter of the binding jobs.

        :param binders: The binder of each format.
        :type binders: Mapping[EditionFormat, BookBinder]
        :param label_writers: The writer of the numbering of the book of each format.
        :type label_writers: Mapping[EditionFormat, PageLabelWriter]
        :param starter: The starter of jobs.
        :type starter: JobStarter
        """
        self._binders = binders
        self._label_writers = label_writers
        self._starter = starter

    async def start(self, book: Book, edition_format: EditionFormat) -> Job:
        """Put on the queue of the book a job that binds an edition of a format.

        :param book: The open book.
        :type book: Book
        :param edition_format: The format.
        :type edition_format: EditionFormat
        :returns: The queued job, which waits behind the jobs of the book that are queued or running.
        :rtype: Job
        :raises ConflictError: If the server binds no file of the format, or no page the book keeps is set as it is
                               now.
        """
        if edition_format not in self._binders:
            raise ConflictError(NO_BINDER.format(format=edition_format))
        await book.read(lambda repos: SetPages.read(BookContent(repos)))
        return await self._starter.enqueue(book, JobKind.BIND_EDITION, EditionBinding(format=edition_format))

    async def editions(self, book: Book) -> list[EditionStatus]:
        """List the editions the book keeps, the last of each format, with whether each shows the pages as set now.

        :param book: The open book.
        :type book: Book
        :returns: The editions, in the order they were bound.
        :rtype: list[EditionStatus]
        """
        return await book.read(_statuses)

    @contextlib.asynccontextmanager
    async def opened(self, book: Book, edition_format: EditionFormat) -> AsyncIterator[EditionFile]:
        """Give the file of the edition of a format, valid while the context is open.

        :param book: The open book.
        :type book: Book
        :param edition_format: The format.
        :type edition_format: EditionFormat
        :returns: Context manager yielding the local path of the file and the name to save it under.
        :rtype: AsyncIterator[EditionFile]
        :raises NotFoundError: If the book has no edition of the format.
        """
        record = await book.read(lambda repos: repos.book_record.get())
        edition = next((edition for edition in record.editions if edition.format is edition_format), None)
        if edition is None:
            raise NotFoundError(NO_EDITION.format(format=edition_format.label))
        async with book.assets.readable(BookKeys.edition(edition.id, edition.format)) as path:
            yield EditionFile(path=path, name=FILE_NAME.format(title=record.details.title, format=edition.format))

    async def bind(self, book: Book, job: Job, control: JobControl) -> JobEnd:
        """Run a ``bind-edition`` job: bind the set pages into a file, number its pages and keep it as the edition.

        :param book: The book of the queue the job was taken from.
        :type book: Book
        :param job: The running job, which names the format.
        :type job: Job
        :param control: What the job reports through.
        :type control: JobControl
        :returns: How the job ended: failed with the reason when no page is set, else succeeded.
        :rtype: JobEnd
        :raises JobCancelledError: If the job was cancelled.
        """
        edition_format = job.asked(EditionBinding).format
        control.plan(1)
        try:
            binding = await book.read(Binding.read)
        except DomainError as error:
            return JobEnd(state=JobState.FAILED, error=str(error))

        edition_id = EditionId(uuid4())
        try:
            size = await self._write(book, binding, BookKeys.edition(edition_id, edition_format), edition_format)
            edition = Edition(
                id=edition_id,
                format=edition_format,
                built_at=datetime.now(UTC),
                size_bytes=size,
                versions=binding.pages.ids,
                digest=binding.digest,
            )

            # A cancel while the file was written stops the job before the book keeps it in place of the last edition
            await control.report(done=0, total=1)
            replaced = await book.change(partial(_keep, edition))
        except BaseException:
            # The file of an edition the book does not keep is of no use, whatever stopped the job
            with anyio.CancelScope(shield=True):
                await book.assets.delete_prefix(BookKeys.edition_directory(edition_id))
            raise

        if replaced is not None:
            await book.assets.delete_prefix(BookKeys.edition_directory(replaced.id))

        await control.task_done()
        return JobEnd(state=JobState.SUCCEEDED)

    async def _write(self, book: Book, binding: Binding, key: StorageKey, edition_format: EditionFormat) -> int:
        """Bind the set pages into the file of an edition and write the numbering of the book into it.

        :param book: The book.
        :type book: Book
        :param binding: What the edition is bound from.
        :type binding: Binding
        :param key: Storage key of the file.
        :type key: StorageKey
        :param edition_format: The format of the file.
        :type edition_format: EditionFormat
        :returns: Size of the file in bytes.
        :rtype: int
        """
        pages = binding.pages
        async with contextlib.AsyncExitStack() as stack:
            opened = {
                version.id: await stack.enter_async_context(book.assets.readable(BookKeys.version_directory(version)))
                for version in pages.versions
                if version is not None
            }
            async with book.assets.writable(key) as target:
                identifier = IDENTIFIER.format(name=book.dir_name)
                await self._binders[edition_format].bind(pages.bound(opened), binding.details, identifier, target)
                await self._label_writers[edition_format].write(target, binding.labeling)
                return (await anyio.Path(target).stat()).st_size


def _statuses(repos: BookRepositories) -> list[EditionStatus]:
    """Tell of every edition the book keeps whether it was bound from the versions its pages are set in now.

    :param repos: Repositories of the transaction.
    :type repos: BookRepositories
    :returns: The editions with their state.
    :rtype: list[EditionStatus]
    """
    editions = repos.book_record.get().editions
    if not editions:
        return []
    try:
        binding = Binding.read(repos)
    except ConflictError:
        return [EditionStatus(edition=edition, current=False) for edition in editions]
    return [EditionStatus(edition=edition, current=binding.holds(edition)) for edition in editions]


def _keep(edition: Edition, repos: BookRepositories, book_record: BookRecord) -> Edition | None:
    """Keep an edition in the record of the book in place of the last one of its format.

    :param edition: The edition just bound.
    :type edition: Edition
    :param repos: Repositories of the transaction.
    :type repos: BookRepositories
    :param book_record: The record of the book as the change finds it.
    :type book_record: BookRecord
    :returns: The edition it replaces, or None for the first edition of its format.
    :rtype: Edition | None
    """
    replaced = next((kept for kept in book_record.editions if kept.format is edition.format), None)
    editions = (*(kept for kept in book_record.editions if kept is not replaced), edition)
    repos.book_record.update(evolve(book_record, editions=editions))
    return replaced
