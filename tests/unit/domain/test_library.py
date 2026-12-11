"""Tests for the library, which says which account owns which book."""

from bookreviver.domain.library import LibraryEntry
from tests.harness.builders.domain import (
    EPOCH,
    directory_of,
    new_account_id,
    new_book_id,
)


class TestLibraryEntry:
    """Tests for LibraryEntry, which says whose book a book is."""

    def test_the_entry_is_stored_under_the_identifier_of_its_book(self) -> None:
        """Verify a book is in one library, so the identifier of the entry is the identifier of the book."""
        entry = LibraryEntry(
            book_id=new_book_id(), owner_id=new_account_id(), directory=directory_of(new_book_id()), added_at=EPOCH
        )
        assert entry.id == entry.book_id
