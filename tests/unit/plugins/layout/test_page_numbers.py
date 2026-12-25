"""Tests for the parts of the page numbers of a page that need no Tesseract: places and the cut of a number."""

import pytest

from bookreviver.domain.geometry import Rect
from bookreviver.domain.layout import BlockKind
from bookreviver.domain.sides import PageSide
from bookreviver.plugins.kit.heron import Block
from bookreviver.plugins.layout.page_numbers import NumberPlace, trimmed

# A page of 600 by 900 pixels and an ornament band across its foot
WIDTH, HEIGHT = 600, 900
BAND: Block = Block(BlockKind.ORNAMENT, Rect(left=50, top=780, width=500, height=50), 0.9)


def test_a_place_is_the_same_rectangle_on_a_page_of_its_size() -> None:
    """Give back the rectangle a place was taken from, on a page of the same size."""
    rect = Rect(left=290, top=840, width=20, height=15)

    place = NumberPlace.of(PageSide.RIGHT, rect, (WIDTH, HEIGHT))

    assert place.on(WIDTH, HEIGHT) == rect
    assert place.on(WIDTH * 2, HEIGHT * 2) == rect.scaled(2)


@pytest.mark.parametrize(
    ('second', 'shared'),
    [
        pytest.param(Rect(left=5, top=5, width=10, height=10), True, id='crossing'),
        pytest.param(Rect(left=10, top=0, width=10, height=10), False, id='touching'),
        pytest.param(Rect(left=30, top=30, width=5, height=5), False, id='apart'),
    ],
)
def test_two_rectangles_overlap_only_when_they_share_area(*, second: Rect, shared: bool) -> None:
    """Tell rectangles that share area from rectangles that touch or lie apart.

    :param second: The other rectangle.
    :type second: Rect
    :param shared: Whether they share area.
    :type shared: bool
    """
    assert Rect(left=0, top=0, width=10, height=10).intersects(second) is shared


@pytest.mark.parametrize(
    ('number', 'kept'),
    [
        pytest.param(
            Rect(left=280, top=780, width=40, height=15), Rect(left=50, top=795, width=500, height=35), id='at-the-top'
        ),
        pytest.param(
            Rect(left=280, top=815, width=40, height=15), Rect(left=50, top=780, width=500, height=35), id='at-the-foot'
        ),
        pytest.param(
            Rect(left=520, top=790, width=30, height=30), Rect(left=50, top=780, width=470, height=50), id='at-the-side'
        ),
    ],
)
def test_a_number_is_cut_out_of_the_side_of_a_block_that_keeps_most_of_it(number: Rect, kept: Rect) -> None:
    """Keep the largest part of a band beside the number joined to it, with the kind and the score of the band.

    :param number: The number, joined to the band.
    :type number: Rect
    :param kept: What is left of the band.
    :type kept: Rect
    """
    assert trimmed(BAND, number) == Block(BlockKind.ORNAMENT, kept, BAND.score)


def test_a_block_that_is_only_the_number_is_dropped() -> None:
    """Leave nothing of a block the number covers whole."""
    assert trimmed(BAND, Rect(left=40, top=770, width=520, height=70)) is None
