"""Tests for the kinds of the blocks of a page."""

from bookreviver.domain.layout import BlockKind


class TestBlockKindPrinted:
    """Tests for BlockKind.printed."""

    def test_the_page_number_is_printed_and_the_artwork_is_not(self) -> None:
        """Verify the kind a reader gives a page number is print, and the two kinds of artwork are not."""
        printed = BlockKind.printed()

        assert BlockKind.PAGE_NUMBER in printed
        assert printed.isdisjoint(BlockKind.artwork())
        assert printed | BlockKind.artwork() == frozenset(BlockKind)
