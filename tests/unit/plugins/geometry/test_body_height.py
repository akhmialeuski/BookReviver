"""Tests for the height of the running text of a page, which sets aside only bands a horizontal cut separates."""

import pytest
from attrs import evolve

from bookreviver.domain.geometry import Rect
from bookreviver.domain.layout import BlockKind
from bookreviver.plugins.geometry.body_height import body_height
from bookreviver.plugins.kit.heron import Block

FRAME = Rect(left=0, top=0, width=600, height=900)
BODY = Rect(left=0, top=100, width=300, height=600)
NOTE = Rect(left=0, top=750, width=600, height=150)
HEADER = Rect(left=0, top=0, width=300, height=50)
PARAGRAPH = Block(BlockKind.TEXT, BODY, None)
FOOTNOTE = Block(BlockKind.FOOTNOTE, NOTE, None)
RUNNING_HEAD = Block(BlockKind.PAGE_HEADER, HEADER, None)


class TestBodyHeight:
    """Tests for body_height."""

    @pytest.mark.parametrize('kind', [BlockKind.FOOTNOTE, BlockKind.PAGE_FOOTER])
    def test_peripheral_bands(self, kind: BlockKind) -> None:
        """Verify the selected edges are kept unless an external band justifies replacing them.

        :param kind: Label of the lowest band.
        :type kind: BlockKind
        """
        bottom = Block(kind, NOTE, None)

        assert body_height([bottom, RUNNING_HEAD, PARAGRAPH], FRAME) == BODY.height
        assert body_height([PARAGRAPH, bottom], FRAME) == BODY.top + BODY.height
        assert body_height([PARAGRAPH, RUNNING_HEAD], FRAME) == FRAME.height - BODY.top
        assert body_height([bottom, RUNNING_HEAD], FRAME) is None
        assert body_height([PARAGRAPH, bottom], BODY) is None

    @pytest.mark.parametrize(
        'kind', [BlockKind.TEXT, BlockKind.LIST_ITEM, BlockKind.PICTURE, BlockKind.TABLE, BlockKind.SECTION_HEADER]
    )
    def test_adjacent_column_protects_the_band(self, kind: BlockKind) -> None:
        """Verify a note cannot hide another column or an illustration.

        :param kind: Protected class in another column.
        :type kind: BlockKind
        """
        second = Block(kind, evolve(BODY, left=BODY.width, height=FRAME.height), None)
        assert body_height([PARAGRAPH, FOOTNOTE, second], FRAME) is None

        outside = evolve(second, rect=evolve(second.rect, left=FRAME.width))
        assert body_height([PARAGRAPH, FOOTNOTE, outside], FRAME) == BODY.top + BODY.height
