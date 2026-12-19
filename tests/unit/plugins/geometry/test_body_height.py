"""Separate peripheral print only when a horizontal cut is possible."""

import pytest
from attrs import evolve

from bookreviver.domain.geometry import Rect
from bookreviver.domain.layout import BlockKind
from bookreviver.domain.margins import NormalizeParam
from bookreviver.plugins.geometry.body_height import body_height
from bookreviver.plugins.geometry.normalize_book import BlockMeasure, BookSize
from bookreviver.plugins.kit.heron import Block

FRAME = Rect(left=0, top=0, width=600, height=900)
BODY = Rect(left=0, top=100, width=300, height=600)
NOTE = Rect(left=0, top=750, width=600, height=150)
HEADER = Rect(left=0, top=0, width=300, height=50)
PARAGRAPH = Block(BlockKind.TEXT, BODY, None)
FOOTNOTE = Block(BlockKind.FOOTNOTE, NOTE, None)
RUNNING_HEAD = Block(BlockKind.PAGE_HEADER, HEADER, None)
ORDINARY = BlockMeasure(width=FRAME.width, height=BODY.height, line_height=20)
ANNOTATED = evolve(ORDINARY, height=FRAME.height, body_height=BODY.height)
FULL = evolve(ANNOTATED, body_height=None)
BOOK_LENGTH = 24
ANNOTATED_COUNT = 7
NARROW = 400
SHORT = 500


@pytest.mark.parametrize('kind', [BlockKind.FOOTNOTE, BlockKind.PAGE_FOOTER])
def test_peripheral_bands(kind: BlockKind) -> None:
    """Keep the selected edges unless an external band justifies replacing them.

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
def test_adjacent_column_protects_the_band(kind: BlockKind) -> None:
    """A note cannot hide another column or an illustration.

    :param kind: Protected class in another column.
    :type kind: BlockKind
    """
    second = Block(kind, evolve(BODY, left=BODY.width, height=FRAME.height), None)
    assert body_height([PARAGRAPH, FOOTNOTE, second], FRAME) is None
    outside = evolve(second, rect=evolve(second.rect, left=FRAME.width))
    assert body_height([PARAGRAPH, FOOTNOTE, outside], FRAME) == BODY.top + BODY.height


@pytest.mark.parametrize('minimum_area', [True, False])
@pytest.mark.parametrize('width', [0, NARROW])
def test_repeated_footnotes_leave_book_height_alone(width: int, *, minimum_area: bool) -> None:
    """Compare a mixed book with identical body print before and after classification.

    :param width: Optional fixed sheet width.
    :type width: int
    :param minimum_area: Request joint coverage.
    :type minimum_area: bool
    """
    params: dict[str, object] = {'page_width': width, 'minimum_area': minimum_area}
    regular = [ORDINARY] * (BOOK_LENGTH - ANNOTATED_COUNT)
    expected = BookSize(regular).by_the_book(params)
    before = BookSize(regular + [FULL] * ANNOTATED_COUNT).by_the_book(params)
    after = BookSize(regular + [ANNOTATED] * ANNOTATED_COUNT)
    assert before[NormalizeParam.PAGE_HEIGHT] > expected[NormalizeParam.PAGE_HEIGHT]
    assert after.by_the_book(params) == expected
    assert after.measured(params) == BookSize(regular).measured(params)


def test_preserve_complete_frame_without_a_peer_or_with_explicit_template() -> None:
    """A selection remains authoritative when a separate body estimate is unsuitable."""
    expected = BookSize([FULL]).by_the_book({})
    assert BookSize([ANNOTATED]).by_the_book({}) == expected
    assert BookSize([ANNOTATED, evolve(ORDINARY, keep_type=True)]).by_the_book({}) == expected
    assert BookSize([ORDINARY, ANNOTATED], reference=ANNOTATED).by_the_book({}) == expected
    fixed: dict[str, object] = {'page_height': SHORT}
    assert BookSize([ORDINARY, ANNOTATED]).by_the_book(fixed) == BookSize([ORDINARY, FULL]).by_the_book(fixed)


RETAINED = 0.92


@pytest.mark.parametrize('count', [1, ANNOTATED_COUNT])
@pytest.mark.parametrize('minimum_area', [False, True])
def test_rare_notes_keep_their_reserve_after_statistical_selection(count: int, *, minimum_area: bool) -> None:
    """An excluded outlier still sets a lower bound when the reader limits reduction.

    :param count: Number of tall pages.
    :type count: int
    :param minimum_area: Whether joint area optimisation runs.
    :type minimum_area: bool
    """
    protected = evolve(ANNOTATED, note_min_scale=RETAINED)
    ordinary = [ORDINARY] * (BOOK_LENGTH - count)
    book = BookSize(ordinary + [protected] * count)
    params: dict[str, object] = {'minimum_area': minimum_area, 'margin_top': 0, 'margin_bottom': 0}
    assert book.by_the_book(params)[NormalizeParam.PAGE_HEIGHT] == FRAME.height * RETAINED
    assert BookSize([protected]).by_the_book(params)[NormalizeParam.PAGE_HEIGHT] == FRAME.height
    template = BookSize([*ordinary, protected], reference=ORDINARY)
    assert template.by_the_book(params)[NormalizeParam.PAGE_HEIGHT] == BODY.height
