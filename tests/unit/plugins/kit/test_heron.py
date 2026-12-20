"""Tests for the reading order of the blocks Docling Heron finds."""

import pytest

from bookreviver.domain.geometry import Rect
from bookreviver.domain.layout import BlockKind
from bookreviver.plugins.kit.heron import Block, body_mask, reading_order


# A paragraph with a footnote nested in its foot, on a page of 100 by 80 pixels
PAGE_SIZE: tuple[int, int] = (100, 80)
PARAGRAPH: Rect = Rect(left=10, top=10, width=80, height=60)
NESTED_NOTE: Rect = Rect(left=10, top=50, width=80, height=20)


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


class TestBodyMask:
    """Tests for body_mask."""

    @pytest.mark.parametrize('note_first', [False, True])
    def test_a_nested_note_is_cleared_whatever_the_order(self, *, note_first: bool) -> None:
        """Verify the pixels of a footnote inside a paragraph are no running text, before or after the paragraph.

        :param note_first: Whether the model lists the note before the paragraph.
        :type note_first: bool
        """
        paragraph = Block(BlockKind.TEXT, PARAGRAPH, 1)
        note = Block(BlockKind.FOOTNOTE, NESTED_NOTE, 1)

        mask = body_mask([note, paragraph] if note_first else [paragraph, note], PAGE_SIZE)

        assert mask[10:50, 10:90].all()
        assert not mask[50:70, 10:90].any()
        assert mask.sum() == PARAGRAPH.width * (PARAGRAPH.height - NESTED_NOTE.height)
