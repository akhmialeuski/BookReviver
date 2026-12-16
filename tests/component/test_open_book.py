"""Tests for the one book an account works on: opening another book or going back to the library lets go of it.

What lets go of a book is the registry of the databases of the books, so the tests record the books it is asked to
release, and leave the release itself to its own tests.
"""

from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, patch

import pytest

from bookreviver.adapters.persistence.sqlalchemy.books import BookRegistry
from bookreviver.api.routing import API_PREFIX
from tests.harness.builders.domain import directory_of, make_record
from tests.harness.builders.seeding import store_book

if TYPE_CHECKING:
    from collections.abc import Iterator

    import httpx

    from bookreviver.domain.accounts import Actor
    from bookreviver.domain.ids import BookDirectoryName, BookId
    from tests.harness.adapters.database import BookDatabasesFactory, CatalogueDatabaseFactory

pytestmark = pytest.mark.anyio

BOOKS_PATH: str = f'{API_PREFIX}/books'
BOOK_PATH: str = f'{API_PREFIX}/books/{{book_id}}'
BOOK_COUNT: int = 2


@pytest.fixture
async def fx_two_books(
    fx_catalogue: CatalogueDatabaseFactory, fx_databases: BookDatabasesFactory, fx_actor: Actor
) -> list[BookId]:
    """Store two books of the account.

    :param fx_catalogue: Function opening a new catalogue database over the database of the test.
    :type fx_catalogue: CatalogueDatabaseFactory
    :param fx_databases: Function opening a new opener of the databases of the books of the test.
    :type fx_databases: BookDatabasesFactory
    :param fx_actor: Account that owns the books, which every request acts as.
    :type fx_actor: Actor
    :returns: The identifiers of the books.
    :rtype: list[BookId]
    """
    return [
        await store_book(fx_catalogue(), make_record(), owner=fx_actor.account_id, databases=fx_databases())
        for _ in range(BOOK_COUNT)
    ]


@pytest.fixture
def fx_release() -> Iterator[AsyncMock]:
    """Record the books the registry is asked to release, which it then releases as it does.

    :returns: Iterator yielding the mock behind ``BookRegistry.release``, whose calls name the registry and the book.
    :rtype: Iterator[AsyncMock]
    """
    # An autospecced method is a function that checks the signature and hands the call to the mock it keeps
    with patch.object(BookRegistry, 'release', autospec=True, side_effect=BookRegistry.release) as release:
        assert isinstance(release.mock, AsyncMock)
        yield release.mock


def released(release: AsyncMock) -> list[BookDirectoryName]:
    """Name the books the registry was asked to release, in the order asked.

    :param release: The mock of ``BookRegistry.release``.
    :type release: AsyncMock
    :returns: The directory names of the books.
    :rtype: list[BookDirectoryName]
    """
    return [call.args[1] for call in release.await_args_list]


class TestOneOpenBook:
    """Tests for the book the account works on, which is let go of when the account leaves it."""

    async def test_opening_another_book_lets_go_of_the_first(
        self, fx_client: httpx.AsyncClient, fx_two_books: list[BookId], fx_release: AsyncMock
    ) -> None:
        """Verify the first book is released when the second is opened, and reading the open book releases nothing.

        :param fx_client: Client of the running application.
        :type fx_client: httpx.AsyncClient
        :param fx_two_books: The two books of the account.
        :type fx_two_books: list[BookId]
        :param fx_release: The mock of the release of the registry, which records the books asked.
        :type fx_release: AsyncMock
        """
        first, second = fx_two_books
        for book_id in (first, first, second, second):
            (await fx_client.get(BOOK_PATH.format(book_id=book_id))).raise_for_status()

        assert released(fx_release) == [directory_of(first)]

    async def test_going_back_to_the_library_lets_go_of_the_book_and_of_the_books_it_shows(
        self, fx_client: httpx.AsyncClient, fx_two_books: list[BookId], fx_release: AsyncMock
    ) -> None:
        """Verify the library releases the book the account left and each book it read to show, each one once.

        The book the account left is on the page of the library, so it is released once, after it is read to show.

        :param fx_client: Client of the running application.
        :type fx_client: httpx.AsyncClient
        :param fx_two_books: The two books of the account.
        :type fx_two_books: list[BookId]
        :param fx_release: The mock of the release of the registry, which records the books asked.
        :type fx_release: AsyncMock
        """
        (await fx_client.get(BOOK_PATH.format(book_id=fx_two_books[0]))).raise_for_status()

        (await fx_client.get(BOOKS_PATH)).raise_for_status()

        assert sorted(released(fx_release)) == sorted(map(directory_of, fx_two_books))
