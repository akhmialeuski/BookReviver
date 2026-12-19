"""Tests for the reading order of the blocks Docling Heron finds."""

from bookreviver.domain.geometry import Rect
from bookreviver.domain.layout import BlockKind
from bookreviver.plugins.kit.heron import Block, reading_order


def test_spanning_heading_precedes_whole_columns() -> None:
    """Read all of the first column before moving right."""
    heading = Block(BlockKind.TITLE, Rect(left=0, top=0, width=100, height=10), 1)
    left = Block(BlockKind.TEXT, Rect(left=0, top=15, width=40, height=20), 1)
    foot = Block(BlockKind.FOOTNOTE, Rect(left=0, top=50, width=40, height=10), 1)
    right = Block(BlockKind.TEXT, Rect(left=55, top=13, width=40, height=25), 1)

    assert reading_order([right, foot, heading, left]) == [heading, left, foot, right]
