"""Tests for the book over autospec mocks of its repositories, which the unit tests of the use cases take."""

from typing import TYPE_CHECKING

import pytest
from delayed_assert import assert_expectations, expect

from bookreviver.core.book import Book
from tests.harness.builders.book_mocks import DIR_NAME, MockedBook
from tests.harness.builders.domain import make_page, make_record

if TYPE_CHECKING:
    from bookreviver.domain.books import BookRecord
    from bookreviver.ports.persistence import BookRepositories

pytestmark = pytest.mark.anyio

RECORD_TITLE: str = 'Mocked'
# A name that no repository of a book has
UNKNOWN_REPOSITORY: str = 'page_titles'


class TestTransactions:
    """Tests for MockedBook.book.read() and change()."""

    async def test_a_read_runs_its_work_on_the_repositories_and_returns_its_value(self) -> None:
        """Verify the work of a read gets the repositories of the mock and its result comes back."""
        mocked = MockedBook()
        page = make_page()
        mocked.mocks.pages.list_all.return_value = [page]

        found = await mocked.book.read(lambda repos: list(repos.pages.list_all()))

        assert found == [page]

    async def test_a_change_runs_its_work_on_the_repositories_and_the_record(self) -> None:
        """Verify the work of a change gets the repositories and the record the mock was built with."""
        record = make_record(title=RECORD_TITLE)
        mocked = MockedBook(record)

        def work(repos: BookRepositories, book_record: BookRecord) -> str:
            """Write a page and return the title of the record.

            :param repos: Repositories of the transaction.
            :type repos: BookRepositories
            :param book_record: Record of the book.
            :type book_record: BookRecord
            :returns: The title of the record.
            :rtype: str
            """
            repos.pages.update_many([])
            return book_record.details.title

        title = await mocked.book.change(work)

        expect(title == RECORD_TITLE)
        mocked.mocks.pages.update_many.assert_called_once_with([])
        assert_expectations()


class TestSignatures:
    """Tests for the specs of the repositories, which make a use case fail on a call its port does not declare."""

    def test_the_repositories_of_the_work_are_the_mocks_of_the_test(self) -> None:
        """Verify every repository the work gets is the mock the test stubs, and no other repository is there."""
        mocked = MockedBook()

        expect(mocked.repos.pages is mocked.mocks.pages)
        expect(mocked.repos.pagination_sections is mocked.mocks.pagination_sections)
        expect(not hasattr(mocked.mocks, UNKNOWN_REPOSITORY))
        assert_expectations()

    def test_a_repository_method_called_with_other_arguments_than_its_port_declares_fails(self) -> None:
        """Verify a call that passes an argument ``list_all`` does not take raises ``TypeError``."""
        with pytest.raises(TypeError):
            MockedBook().mocks.pages.list_all(make_page())

    def test_a_method_the_port_does_not_declare_fails(self) -> None:
        """Verify a call of a method no repository port has raises ``AttributeError``."""
        with pytest.raises(AttributeError):
            MockedBook().mocks.pages.find_by_title(RECORD_TITLE)


class TestRealBook:
    """Tests for the guard of the plugin, which leaves a unit test no opener of the parts of a book."""

    def test_a_real_book_built_in_a_unit_test_raises(self) -> None:
        """Verify building a ``Book`` finds no opener, whatever an earlier test of the worker registered."""
        with pytest.raises(RuntimeError):
            Book(DIR_NAME)
