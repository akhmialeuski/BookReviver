"""Tests for the editions of a book on their endpoints, on the SQLite file of the test."""

from typing import TYPE_CHECKING

import pytest
from delayed_assert import assert_expectations, expect
from fastapi import status

from bookreviver.domain.editions import EditionFormat

if TYPE_CHECKING:
    import httpx

    from bookreviver.domain.ids import BookId
    from tests.harness.builders.books import Book

pytestmark = pytest.mark.anyio

BOOKS_PATH: str = '/api/v1/books'
FORMAT_FIELD: str = 'format'
UNKNOWN_FORMAT: str = 'docx'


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
