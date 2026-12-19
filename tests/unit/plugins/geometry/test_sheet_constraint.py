"""Check partial sheet constraints against the actual physical frame equations."""

from itertools import product

import pytest
from attrs import evolve

from bookreviver.domain.errors import ConflictError
from bookreviver.domain.margins import MarginScale, NormalizeParam
from bookreviver.plugins.geometry.block_fit import SheetConstraint
from bookreviver.plugins.geometry.normalize_book import BlockMeasure, BookSize, PageSetting
from tests.harness.builders.domain import make_page, make_page_version

PRINT_DPI = 254
WIDTH = 500
HEIGHT = 700
SIDES = 20.0
VERTICAL = 30.0
EXTENTS = (160, 520, 1100)
PITCH = 24.0
ALTERNATE_PITCH = 32.0
BODY = (WIDTH, HEIGHT)
LANDSCAPE = (HEIGHT, WIDTH)


@pytest.mark.parametrize('dpi', [0, PRINT_DPI])
@pytest.mark.parametrize('fixed_width', [False, True])
def test_largest_uniform_fit(dpi: int, *, fixed_width: bool) -> None:
    """A reduced block fills its constrained axis and keeps the original aspect ratio.

    :param dpi: Calibrated or nominal print scale.
    :type dpi: int
    :param fixed_width: Constrain horizontal extent instead of vertical.
    :type fixed_width: bool
    """
    rule = SheetConstraint(
        width=WIDTH if fixed_width else 0, height=0 if fixed_width else HEIGHT, sides=SIDES, vertical=VERTICAL, dpi=dpi
    )
    for width, height in product(EXTENTS, repeat=2):
        wide, tall = rule.fit((width, height))
        assert wide / tall == pytest.approx(width / height)
        assert wide <= width
        assert tall <= height
        scale = MarginScale.from_dpi(dpi) if dpi else MarginScale.from_block(wide)
        if fixed_width:
            occupied, limit = wide + scale.pixels(SIDES), WIDTH
        else:
            occupied, limit = tall + scale.pixels(VERTICAL), HEIGHT
        if wide < width:
            assert occupied == pytest.approx(limit)
        else:
            assert occupied <= limit


@pytest.mark.parametrize(('width', 'height'), [(WIDTH, 0), (0, HEIGHT)])
def test_fixed_sheet_needs_positive_printable_area(width: int, height: int) -> None:
    """A fixed dimension consumed by margins has no feasible solution.

    :param width: Fixed width or zero.
    :type width: int
    :param height: Fixed height or zero.
    :type height: int
    """
    scale = MarginScale.from_dpi(PRINT_DPI)
    rule = SheetConstraint(
        width=width, height=height, sides=scale.millimetres(WIDTH), vertical=scale.millimetres(HEIGHT), dpi=PRINT_DPI
    )
    with pytest.raises(ConflictError, match='margins'):
        rule.fit(BODY)


def test_illustration_only_book_fits_the_projected_block() -> None:
    """Preserve every box when no page supplies a body font, fitting before adding margins."""
    plate = BlockMeasure(width=WIDTH, height=HEIGHT, line_height=None, keep_type=True, dpi=PRINT_DPI)
    book = BookSize([plate])
    fitted = book.by_the_book(
        {
            NormalizeParam.PAGE_WIDTH: WIDTH,
            NormalizeParam.MARGIN_INNER: SIDES,
            NormalizeParam.MARGIN_OUTER: 0,
            NormalizeParam.MARGIN_TOP: VERTICAL,
            NormalizeParam.MARGIN_BOTTOM: 0,
        }
    )
    scale = MarginScale.from_dpi(PRINT_DPI)
    expected = HEIGHT * (WIDTH - scale.pixels(SIDES)) / WIDTH + scale.pixels(VERTICAL)
    assert fitted[NormalizeParam.PAGE_HEIGHT] == expected


def test_fonts_do_not_split_votes_for_the_existing_sheet() -> None:
    """Choose the majority sheet before comparing line pitches among its ordinary pages."""
    version = make_page_version(page_id=make_page().id)
    placed = [
        evolve(version, params={'page_width': width, 'page_height': height, 'line_height': pitch, 'keep_type': keep})
        for (width, height), pitch, keep in (
            (LANDSCAPE, ALTERNATE_PITCH, False),
            (LANDSCAPE, ALTERNATE_PITCH, False),
            (BODY, PITCH, False),
            (BODY, ALTERNATE_PITCH, True),
            (BODY, ALTERNATE_PITCH, True),
        )
    ]
    assert PageSetting.retained([version, *placed]) == PageSetting(width=WIDTH, height=HEIGHT, line_height=PITCH)
    assert PageSetting.retained([version]) is None
