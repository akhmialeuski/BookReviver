"""A book over autospec mocks of its repositories and its other parts, for the unit tests of the use cases.

``MockedBook`` gives a use case a ``Book`` whose ``read`` and ``change`` run the work of the use case on a real
``BookRepositories`` object whose every repository is an autospec mock of its port. A test reaches the same mocks
through ``MockedBook.mocks``, sets what the reads return, with ``hold_pages`` for the pages, and checks what the use case
returned and what ``writes`` lists, so a call with other arguments than a port declares fails the test.

Three rules keep these tests from acting out the database:

- A test stubs the reads and asserts only the writes, the value returned and the error raised, never which reads ran
  or in which order.
- A stub returns only what the docstring of its port promises, such as an order, which the tests of the adapter prove.
- A rule that shows only when a later read sees an earlier write of the same transaction is a scenario of the database,
  and stays in ``tests/integration``.
"""

from functools import partial
from typing import TYPE_CHECKING, get_type_hints
from unittest.mock import Mock, create_autospec

from bookreviver.core.book import Book
from bookreviver.domain.errors import NotFoundError
from bookreviver.domain.ids import BookDirectoryName
from bookreviver.domain.sides import Side
from bookreviver.ports.persistence import BookRepositories, NoChangeOpenError
from bookreviver.ports.runtime import BookEvents, BookJobs
from bookreviver.ports.storage import AssetStore, SourceStore
from tests.harness.builders.domain import make_record

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Mapping, Sequence

    from bookreviver.domain.books import BookRecord
    from bookreviver.domain.ids import PageId
    from bookreviver.domain.pages import Page

DIR_NAME: BookDirectoryName = BookDirectoryName('mocked-book')
# The words a method of a repository port that writes begins with, as the ports name them
WRITE_VERBS: tuple[str, ...] = ('add', 'update', 'save', 'delete', 'replace')


def found[IdT, EntityT](stored: Mapping[IdT, EntityT], entity_id: IdT) -> EntityT:
    """Answer a read of one entity by its identifier as a repository port promises.

    :param stored: The entities of the book by identifier.
    :type stored: Mapping[IdT, EntityT]
    :param entity_id: Identifier asked for.
    :type entity_id: IdT
    :returns: The entity.
    :rtype: EntityT
    :raises NotFoundError: If the book has no entity of the identifier.
    """
    if entity_id not in stored:
        raise NotFoundError(entity_id)
    return stored[entity_id]


class MockedBook:
    """A book whose transactions run on autospec mocks of the repositories, with mocks of its events, jobs and stores.

    :ivar repos: The repositories every ``read`` and ``change`` of the book runs its work on.
    :ivar mocks: The same repositories as mocks, one attribute each, for the test to stub and check.
    :ivar record: The record of the book a ``change`` hands its work.
    :ivar events: Mock of the event channel of the book.
    :ivar jobs: Mock of the job queue of the book.
    :ivar sources: Mock of the store of the uploads and sources.
    :ivar assets: Mock of the store of the derived files.
    :ivar book: The book to hand the use case under test.
    """

    def __init__(self, record: BookRecord | None = None) -> None:
        """Build the mocks and the book over them.

        :param record: The record of the book, or None for a book with no source.
        :type record: BookRecord | None
        """
        ports = {
            name: create_autospec(port, spec_set=True, instance=True)
            for name, port in get_type_hints(BookRepositories).items()
        }

        self.repos = BookRepositories()
        for name, port in ports.items():
            setattr(self.repos, name, port)
        self.mocks: Mock = Mock(spec_set=sorted(ports), **ports)

        self.record = make_record() if record is None else record
        self.events: Mock = create_autospec(BookEvents, spec_set=True, instance=True)
        self.jobs: Mock = create_autospec(BookJobs, spec_set=True, instance=True)
        self.sources: Mock = create_autospec(SourceStore, spec_set=True, instance=True)
        self.assets: Mock = create_autospec(AssetStore, spec_set=True, instance=True)

        book = create_autospec(Book, instance=True)
        # The attributes of an attrs class and its properties lose their spec under autospec, so they are set here
        book.dir_name = DIR_NAME
        book.events = self.events
        book.jobs = self.jobs
        book.sources = self.sources
        book.assets = self.assets

        book.read.side_effect = self._read
        book.change.side_effect = self._change
        self.book: Book = book

    def hold_pages(self, pages: Sequence[Page]) -> None:
        """Make the reads of the pages answer with the given pages, as the page port promises.

        :param pages: The pages of the book in book order.
        :type pages: Sequence[Page]
        """
        by_id = {page.id: page for page in pages}

        def by_ids(page_ids: Collection[PageId]) -> list[Page]:
            """Answer a read of some pages in book order.

            :param page_ids: Identifiers asked for.
            :type page_ids: Collection[PageId]
            :returns: The pages, in book order.
            :rtype: list[Page]
            :raises NotFoundError: If an identifier names no page.
            """
            for page_id in page_ids:
                found(by_id, page_id)
            return [page for page in pages if page.id in page_ids]

        def neighbour(key: str, side: Side, *, excluding: Collection[PageId] = ()) -> str | None:
            """Answer the key of the nearest page on one side of a key, some pages left out.

            :param key: The order key to look beside.
            :type key: str
            :param side: The side to look on.
            :type side: Side
            :param excluding: Pages that do not count as neighbours.
            :type excluding: Collection[PageId]
            :returns: The nearest key on that side, or None at the start or the end of the book.
            :rtype: str | None
            """
            keys = [page.order_key for page in pages if page.id not in excluding]
            if side is Side.BEFORE:
                return max((other for other in keys if other < key), default=None)
            return min((other for other in keys if other > key), default=None)

        self.mocks.pages.list_all.return_value = list(pages)
        self.mocks.pages.neighbour_key.side_effect = neighbour
        self.mocks.pages.list_by_ids.side_effect = by_ids
        self.mocks.pages.get.side_effect = partial(found, by_id)

    def writes(self) -> list[str]:
        """Name the methods of the repositories that wrote, in the order of their calls.

        :returns: Each write as the repository and the method, such as ``pages.update_many``.
        :rtype: list[str]
        """
        names = (call[0] for call in self.mocks.method_calls)
        return [name for name in names if name.rpartition('.')[2].startswith(WRITE_VERBS)]

    def _read[T](self, work: Callable[[BookRepositories], T]) -> T:
        """Run the work of a read on the repositories, refusing a write as the database of a book does.

        :param work: Function over the repositories of the transaction.
        :type work: Callable[[BookRepositories], T]
        :returns: What the work returns.
        :rtype: T
        :raises NoChangeOpenError: If the work writes.
        """
        written = len(self.writes())
        result = work(self.repos)
        if len(self.writes()) > written:
            raise NoChangeOpenError

        return result

    def _change[T](self, work: Callable[[BookRepositories, BookRecord], T]) -> T:
        """Run the work of a change on the repositories and the record of the book.

        :param work: Function over the repositories of the transaction and the record of the book.
        :type work: Callable[[BookRepositories, BookRecord], T]
        :returns: What the work returns.
        :rtype: T
        """
        return work(self.repos, self.record)
