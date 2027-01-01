"""Tests for the parts of the page numbers of a page that need no Tesseract: places, reads and the cut of a number."""

import pytest

from bookreviver.domain.geometry import Rect
from bookreviver.domain.layout import BlockKind
from bookreviver.domain.sides import PageSide
from bookreviver.plugins.kit.heron import Block
from bookreviver.plugins.layout.page_numbers import MIN_CONFIDENCE, NumberPlace, NumberRead, trimmed

# A page of 600 by 900 pixels and an ornament band across its foot
WIDTH, HEIGHT = 600, 900
BAND: Block = Block(BlockKind.ORNAMENT, Rect(left=50, top=780, width=500, height=50), 0.9)
# The glyphs of a number of a preface 12 pixels high, and of «xxx», whose x is wider than it is high
GLYPH_HEIGHT: int = 12
SURE: float = 87.0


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
            Rect(left=280, top=780, width=40, height=15),
            [
                Rect(left=50, top=795, width=500, height=35),
                Rect(left=50, top=780, width=230, height=15),
                Rect(left=320, top=780, width=230, height=15),
            ],
            id='at-the-top',
        ),
        pytest.param(
            Rect(left=280, top=795, width=40, height=15),
            [
                Rect(left=50, top=780, width=500, height=15),
                Rect(left=50, top=810, width=500, height=20),
                Rect(left=50, top=795, width=230, height=15),
                Rect(left=320, top=795, width=230, height=15),
            ],
            id='in-the-middle',
        ),
        pytest.param(
            Rect(left=520, top=790, width=30, height=30),
            [
                Rect(left=50, top=780, width=500, height=10),
                Rect(left=50, top=820, width=500, height=10),
                Rect(left=50, top=790, width=470, height=30),
            ],
            id='at-the-side',
        ),
    ],
)
def test_a_number_is_cut_out_of_a_block_that_keeps_everything_round_it(number: Rect, kept: list[Rect]) -> None:
    """Keep every part of a band round the number joined to it, with the kind and the score of the band.

    The parts share no pixel, and with the number they cover the band whole.

    :param number: The number, joined to the band.
    :type number: Rect
    :param kept: What is left of the band.
    :type kept: list[Rect]
    """
    parts = trimmed(BAND, number)

    assert parts == [Block(BlockKind.ORNAMENT, rect, BAND.score) for rect in kept]
    assert sum(rect.width * rect.height for rect in kept) + number.width * number.height == (
        BAND.rect.width * BAND.rect.height
    )


def test_a_block_that_is_only_the_number_is_dropped() -> None:
    """Leave nothing of a block the number covers whole."""
    assert trimmed(BAND, Rect(left=40, top=770, width=520, height=70)) == []


@pytest.mark.parametrize(
    ('text', 'width', 'confidence', 'kept'),
    [
        pytest.param('X1V', 27, SURE, True, id='i-read-as-one'),
        pytest.param('xxx', 40, SURE, True, id='three-wide-glyphs'),
        pytest.param('62', 20, SURE, True, id='arabic'),
        pytest.param('1a', 20, SURE, False, id='a-letter-outside-roman-numbers'),
        pytest.param('X1V', 27, MIN_CONFIDENCE - 1, False, id='unsure'),
        pytest.param('xi', 60, SURE, False, id='glyphs-too-wide'),
    ],
)
def test_a_read_is_kept_only_when_it_is_a_number_that_fits_its_glyphs(
    text: str, width: int, confidence: float, *, kept: bool
) -> None:
    """Keep a sure read of digits or of Roman letters, the digit 1 among them, whose glyphs are not too wide for it.

    :param text: What Tesseract read.
    :type text: str
    :param width: Width of the frame of the glyphs.
    :type width: int
    :param confidence: The confidence of Tesseract.
    :type confidence: float
    :param kept: Whether the read is a number.
    :type kept: bool
    """
    frame = Rect(left=300, top=790, width=width, height=GLYPH_HEIGHT)

    assert (NumberRead.accepted(text, confidence, frame) is not None) is kept


def test_the_form_of_a_place_names_it_and_its_sides_in_words() -> None:
    """Verify the settings of a place read as a place with a left or a right page, not as names from the code."""
    schema = NumberPlace.model_json_schema()

    assert schema['title'] == 'Page number place'
    assert [choice['title'] for choice in schema['properties']['side']['oneOf']] == ['Left page', 'Right page']
