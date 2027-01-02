"""Tests for the tables the parts of a book written by a transaction are found from."""

from delayed_assert import assert_expectations, expect

from bookreviver.adapters.persistence.sqlalchemy.changes import (
    BOOK_TABLES,
    NO_PART_TABLES,
    PAGE_OF_TABLE,
    PART_OF_TABLE,
    UNREAD_TABLES,
)
from bookreviver.adapters.persistence.sqlalchemy.tables import BookTable


class TestPartOfTable:
    """Tests for PART_OF_TABLE, NO_PART_TABLES, PAGE_OF_TABLE, BOOK_TABLES and UNREAD_TABLES."""

    def test_every_table_of_a_book_holds_a_part_or_is_named_as_one_that_holds_none(self) -> None:
        """Verify a new table of a book cannot be left out of the parts a change names without a test failing."""
        tables = set(BookTable.metadata.tables)
        expect(set(PART_OF_TABLE) | NO_PART_TABLES == tables)
        expect(not set(PART_OF_TABLE) & NO_PART_TABLES)
        assert_expectations()

    def test_every_table_of_a_book_is_read_by_the_stages_or_is_named_as_one_none_reads(self) -> None:
        """Verify a new table of a book cannot be left out of what the stages read without a test failing."""
        read = set(PAGE_OF_TABLE) | BOOK_TABLES
        expect(read | UNREAD_TABLES == set(BookTable.metadata.tables))
        expect(not read & UNREAD_TABLES)
        expect(not set(PAGE_OF_TABLE) & BOOK_TABLES)
        assert_expectations()
