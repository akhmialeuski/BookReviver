"""The editions of a book: the pages the Typesetting stage set, bound into one file of a format a reader opens.

An edition is bound from the current version of Typesetting of every page kept in the book, in book order, and only
while each of them is up to date, so the file shows the book as it is set now. A leaf the program drew was never set,
and it is bound as an empty page of the paper of the set page before it, or after it for the leaves that open the book.
Binding is a job, which writes the file under a key of its own, writes the numbering of the book into it, keeps the
edition in the record of the book in place of the last one of its format and then removes the file of that one. The
book tells an edition that still shows its pages from one bound before they were set again by the versions it keeps.
"""

import contextlib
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
from bookreviver.domain.pagination import Pagination
from bookreviver.domain.stages import Stage, StageState
from bookreviver.domain.versions import VersionData, VersionScale, VersionState
from bookreviver.ports.imaging import BoundPage

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Mapping
    from pathlib import Path

    from bookreviver.core.book import Book
    from bookreviver.core.pages import BookPage
    from bookreviver.domain.books import BookDetails, BookRecord
    from bookreviver.domain.editions import EditionFormat
    from bookreviver.domain.ids import PageVersionId
    from bookreviver.domain.jobs import Job
    from bookreviver.domain.page_label_rules import BookLabeling
    from bookreviver.domain.versions import PageVersion
    from bookreviver.ports.imaging import BookBinder, PageLabelWriter
    from bookreviver.ports.persistence import BookRepositories
    from bookreviver.ports.runtime import JobControl
    from bookreviver.services.job_starter import JobStarter

NO_PAGES: str = 'The book keeps no page to bind.'
NOT_SET: str = 'The page {position} is not set in type yet. Run the Typesetting stage on it first.'
# Why the setting a page holds is not bound, by the state of its stage
NOT_BOUND: dict[StageState, str] = {
    StageState.STALE: 'The setting of the page {position} no longer matches the page. Run the Typesetting stage again.',
    StageState.FAILED: 'The last run of the Typesetting stage on the page {position} failed. Run it on the page again.',
}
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
    """The current versions of Typesetting of the pages kept in a book, in book order, which an edition is bound from.

    :ivar versions: The version of every page.
    :ivar leaves: The positions among the versions of the leaves the program drew, which carry no setting of their own.
    """

    versions: tuple[PageVersion, ...]
    leaves: frozenset[int]

    @classmethod
    def read(cls, content: BookContent) -> SetPages:
        """Read the versions of the pages kept in the book.

        :param content: The book of the transaction.
        :type content: BookContent
        :returns: The versions.
        :rtype: SetPages
        :raises ConflictError: If the book keeps no page, or a page it keeps is not set, or its setting is out of date
                               or failed.
        """
        versions: list[PageVersion] = []
        leaves: set[int] = set()
        for position, page in enumerate(content.pages.all(), 1):
            if not page.page.included:
                continue
            if page.page.is_leaf:
                leaves.add(len(versions))
            versions.append(cls._version(page, position))
        if len(leaves) == len(versions):
            raise ConflictError(NO_PAGES)
        return cls(versions=tuple(versions), leaves=frozenset(leaves))

    @property
    def ids(self) -> tuple[PageVersionId, ...]:
        """The identifiers of the versions, in book order."""
        return tuple(version.id for version in self.versions)

    def bound(self, opened: Mapping[PageVersionId, Path]) -> list[BoundPage]:
        """Name the files each page is bound from.

        :param opened: The local path of the directory of every version that is not a leaf.
        :type opened: Mapping[PageVersionId, Path]
        :returns: The pages in book order.
        :rtype: list[BoundPage]
        """
        settings = [None if index in self.leaves else opened[version.id] for index, version in enumerate(self.versions)]
        pages: list[BoundPage] = []
        for index, directory in enumerate(settings):
            if directory is not None:
                image = directory / (self.versions[index].renditions or Renditions()).full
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
    def _version(page: BookPage, position: int) -> PageVersion:
        """Read the current version of Typesetting of a page, which an edition binds while it is up to date.

        :param page: The page.
        :type page: BookPage
        :param position: The position of the page in the book, from 1, which the reason of a refusal names.
        :type position: int
        :returns: The version.
        :rtype: PageVersion
        :raises ConflictError: If the page is not set, or its setting is out of date or failed.
        """
        record = page.stage(Stage.TYPESETTING)
        if record is not None and record.state in NOT_BOUND:
            raise ConflictError(NOT_BOUND[record.state].format(position=position))
        head = page.head(Stage.TYPESETTING)
        if head is None or head.state is not VersionState.READY or head.scale is not VersionScale.FULL:
            raise ConflictError(NOT_SET.format(position=position))
        if not page.page.is_leaf and VersionData.SET_LINES not in head.data:
            raise ConflictError(NOT_SET.format(position=position))
        return head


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
        :raises ConflictError: If the book keeps no page, or a page it keeps is not set, or its setting is out of date
                               or failed.
        """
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
        :returns: How the job ended: failed with the reason when a page is not set, else succeeded.
        :rtype: JobEnd
        :raises JobCancelledError: If the job was cancelled.
        """
        edition_format = job.asked(EditionBinding).format
        control.plan(1)
        try:
            pages, details, labeling = await book.read(_binding)
        except DomainError as error:
            return JobEnd(state=JobState.FAILED, error=str(error))

        edition_id = EditionId(uuid4())
        async with contextlib.AsyncExitStack() as stack:
            opened = {
                version.id: await stack.enter_async_context(book.assets.readable(BookKeys.version_directory(version)))
                for index, version in enumerate(pages.versions)
                if index not in pages.leaves
            }
            async with book.assets.writable(BookKeys.edition(edition_id, edition_format)) as target:
                identifier = IDENTIFIER.format(name=book.dir_name)
                await self._binders[edition_format].bind(pages.bound(opened), details, identifier, target)
                await self._label_writers[edition_format].write(target, labeling)
                size = (await anyio.Path(target).stat()).st_size

        edition = Edition(
            id=edition_id, format=edition_format, built_at=datetime.now(UTC), size_bytes=size, versions=pages.ids
        )
        replaced = await book.change(partial(_keep, edition))
        if replaced is not None:
            await book.assets.delete_prefix(BookKeys.edition_directory(replaced.id))
        await control.task_done()
        return JobEnd(state=JobState.SUCCEEDED)


def _binding(repos: BookRepositories) -> tuple[SetPages, BookDetails, BookLabeling]:
    """Read what an edition is bound from: the set pages, the description of the book and its numbering.

    :param repos: Repositories of the transaction.
    :type repos: BookRepositories
    :returns: The set pages, the description and the numbering of the pages kept in the book.
    :rtype: tuple[SetPages, BookDetails, BookLabeling]
    :raises ConflictError: If the book keeps no page, or a page it keeps is not set, or its setting is out of date or
                           failed.
    """
    pages = SetPages.read(BookContent(repos))
    labeling = Pagination(repos.pagination_sections.list_all(), repos.pages.list_all()).labeling()
    return pages, repos.book_record.get().details, labeling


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
        current = SetPages.read(BookContent(repos)).ids
    except ConflictError:
        current = ()
    return [EditionStatus(edition=edition, current=edition.versions == current) for edition in editions]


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
