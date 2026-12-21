"""Tests for the height of the running text of a page, which sets aside only bands a horizontal cut separates."""

from typing import NamedTuple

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


class BandCase(NamedTuple):
    """Which blocks a page holds beside its lowest band, the selection, and the height expected for it.

    :ivar head: Whether the page holds the running head.
    :ivar body: Whether the page holds the paragraph.
    :ivar frame: The selection.
    :ivar height: The expected body height, or None to keep the selection.
    """

    head: bool
    body: bool
    frame: Rect
    height: float | None


LOWEST_BAND_CASES: dict[str, BandCase] = {
    'both-edges-set-aside': BandCase(head=True, body=True, frame=FRAME, height=BODY.height),
    'bottom-band-set-aside': BandCase(head=False, body=True, frame=FRAME, height=BODY.top + BODY.height),
    'no-body-keeps-the-selection': BandCase(head=True, body=False, frame=FRAME, height=None),
    'band-outside-the-selection': BandCase(head=False, body=True, frame=BODY, height=None),
}


class TestBodyHeight:
    """Tests for body_height."""

    @pytest.mark.parametrize('kind', [BlockKind.FOOTNOTE, BlockKind.PAGE_FOOTER])
    @pytest.mark.parametrize('case', LOWEST_BAND_CASES.values(), ids=LOWEST_BAND_CASES.keys())
    def test_lowest_band_is_set_aside_only_beside_body_text(self, kind: BlockKind, case: BandCase) -> None:
        """Verify an outer band of notes or a page footer is set aside only when body text stays in the selection.

        :param kind: Label of the lowest band.
        :type kind: BlockKind
        :param case: The other blocks of the page, its selection and the expected height.
        :type case: BandCase
        """
        regions = [Block(kind, NOTE, None), *([RUNNING_HEAD] if case.head else []), *([PARAGRAPH] if case.body else [])]

        assert body_height(regions, case.frame) == case.height

    def test_running_head_alone_is_set_aside(self) -> None:
        """Verify a running head over the body text is set aside while the selected bottom edge stays."""
        assert body_height([PARAGRAPH, RUNNING_HEAD], FRAME) == FRAME.height - BODY.top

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
