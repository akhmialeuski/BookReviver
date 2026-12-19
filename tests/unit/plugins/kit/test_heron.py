"""Tests for the reading order of the blocks Docling Heron finds."""

import pytest

from bookreviver.domain.geometry import Rect
from bookreviver.domain.layout import BlockKind
from bookreviver.plugins.kit.heron import Block, reading_order


class TestReadingOrder:
    """Tests for reading_order."""

    def test_spanning_heading_precedes_whole_columns(self) -> None:
        """Read all of the first column before moving right."""
        heading = Block(BlockKind.TITLE, Rect(left=0, top=0, width=100, height=10), 1)
        left = Block(BlockKind.TEXT, Rect(left=0, top=15, width=40, height=20), 1)
        foot = Block(BlockKind.FOOTNOTE, Rect(left=0, top=50, width=40, height=10), 1)
        right = Block(BlockKind.TEXT, Rect(left=55, top=13, width=40, height=25), 1)

        assert reading_order([right, foot, heading, left]) == [heading, left, foot, right]

    @pytest.mark.parametrize('columns', [2, 3])
    def test_spanning_footnote_preserves_the_columns_above_it(self, columns: int) -> None:
        """Read each column before the next across two sections interrupted by a plate.

        :param columns: Number of aligned columns.
        :type columns: int
        """
        width = 100
        heading = Block(BlockKind.TITLE, Rect(left=0, top=0, width=columns * width, height=10), 1)
        plate = Block(BlockKind.PICTURE, Rect(left=0, top=60, width=columns * width, height=10), 1)
        foot = Block(BlockKind.FOOTNOTE, Rect(left=0, top=120, width=columns * width, height=10), 1)

        above, below = (
            [
                Block(BlockKind.TEXT, Rect(left=c * width, top=y + offset, width=width - 10, height=10), 1)
                for c in range(columns)
                for y in (20, 40)
            ]
            for offset in (0, 60)
        )

        expected = [heading, *above, plate, *below, foot]

        assert reading_order(expected[::-1]) == expected
