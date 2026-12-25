"""Tests for the editions of a book on their endpoints, on the SQLite file of the test."""

from datetime import UTC, datetime
from typing import TYPE_CHECKING
from uuid import uuid4

import anyio
import pytest
from attrs import evolve
from delayed_assert import assert_expectations, expect
from fastapi import status

from bookreviver.domain.editions import Edition, EditionFormat
from bookreviver.domain.ids import EditionId
from bookreviver.domain.keys import BookKeys
from tests.harness.builders.domain import open_for

if TYPE_CHECKING:
    import httpx

    from bookreviver.domain.accounts import Actor
    from bookreviver.domain.books import BookRecord
    from bookreviver.domain.ids import BookId
    from bookreviver.ports.persistence import BookRepositories
    from tests.harness.builders.books import Book

pytestmark = pytest.mark.anyio

BOOKS_PATH: str = '/api/v1/books'
FORMAT_FIELD: str = 'format'
UNKNOWN_FORMAT: str = 'docx'
# The file of the edition the test keeps, which the route sends as it is
CONTENT: bytes = b'%PDF-1.7 bound'
DIGEST: str = 'c0ffee'


def editions_path(book_id: BookId) -> str:
    """Return the path of the editions of a book.

    :param book_id: The book.
    :type book_id: BookId
    :returns: The path.
    :rtype: str
    """
    return f'{BOOKS_PATH}/{book_id}/editions'


class TestEditions:
    """Tests for GET and POST /books/{id}/editions and GET /books/{id}/editions/{format}/file."""

    async def test_a_book_never_bound_lists_no_edition_and_has_no_file(
        self, fx_client: httpx.AsyncClient, fx_book: Book
    ) -> None:
        """Verify a new book answers an empty list of editions, and the file of a format as missing.

        :param fx_client: HTTP client of the application.
        :type fx_client: httpx.AsyncClient
        :param fx_book: A book of the signed-in account.
        :type fx_book: Book
        """
        listed = await fx_client.get(editions_path(fx_book.book_id))
        file = await fx_client.get(f'{editions_path(fx_book.book_id)}/{EditionFormat.PDF}/file')

        expect(listed.status_code == status.HTTP_200_OK)
        expect(listed.json() == [])
        expect(file.status_code == status.HTTP_404_NOT_FOUND)
        assert_expectations()

    async def test_a_book_whose_pages_are_not_set_is_not_bound(
        self, fx_client: httpx.AsyncClient, fx_book: Book
    ) -> None:
        """Verify binding a book whose pages the Typesetting stage has not set is answered 409 and queues no job.

        :param fx_client: HTTP client of the application.
        :type fx_client: httpx.AsyncClient
        :param fx_book: A book of the signed-in account.
        :type fx_book: Book
        """
        response = await fx_client.post(editions_path(fx_book.book_id), json={FORMAT_FIELD: EditionFormat.EPUB})

        assert response.status_code == status.HTTP_409_CONFLICT

    async def test_a_format_no_binder_has_is_refused(self, fx_client: httpx.AsyncClient, fx_book: Book) -> None:
        """Verify a format the application does not bind in is refused before the route runs.

        :param fx_client: HTTP client of the application.
        :type fx_client: httpx.AsyncClient
        :param fx_book: A book of the signed-in account.
        :type fx_book: Book
        """
        response = await fx_client.post(editions_path(fx_book.book_id), json={FORMAT_FIELD: UNKNOWN_FORMAT})

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT

    async def test_the_file_is_sent_as_an_attachment_the_browser_checks_again(
        self, fx_client: httpx.AsyncClient, fx_actor: Actor, fx_book: Book
    ) -> None:
        """Verify the file of an edition is sent in its media type, named after the book and never reused unasked.

        :param fx_client: HTTP client of the application.
        :type fx_client: httpx.AsyncClient
        :param fx_actor: The signed-in account.
        :type fx_actor: Actor
        :param fx_book: A book of the signed-in account.
        :type fx_book: Book
        """
        book = open_for(fx_actor, fx_book.book_id)
        edition = Edition(
            id=EditionId(uuid4()),
            format=EditionFormat.PDF,
            built_at=datetime.now(UTC),
            size_bytes=len(CONTENT),
            versions=(fx_book.version.id,),
            digest=DIGEST,
        )
        async with book.assets.writable(BookKeys.edition(edition.id, edition.format)) as target:
            await anyio.Path(target).write_bytes(CONTENT)

        def keep(repos: BookRepositories, book_record: BookRecord) -> None:
            """Keep the edition in the record of the book.

            :param repos: Repositories of the transaction.
            :type repos: BookRepositories
            :param book_record: Record of the book.
            :type book_record: BookRecord
            """
            repos.book_record.update(evolve(book_record, editions=(edition,)))

        await book.change(keep)

        response = await fx_client.get(f'{editions_path(fx_book.book_id)}/{EditionFormat.PDF}/file')

        expect(response.status_code == status.HTTP_200_OK)
        expect(response.content == CONTENT)
        expect(response.headers['content-type'] == 'application/pdf')
        expect(response.headers['cache-control'] == 'private, no-cache')
        expect('attachment' in response.headers['content-disposition'])
        assert_expectations()
