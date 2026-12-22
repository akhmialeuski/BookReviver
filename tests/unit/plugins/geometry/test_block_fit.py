"""Tests for the smallest block that holds a share of the pages, checked against every subset of a small book."""

from itertools import combinations, combinations_with_replacement, product

import pytest

from bookreviver.domain.errors import ConflictError
from bookreviver.domain.margins import MarginScale
from bookreviver.plugins.geometry.block_fit import (
    ORDINARY_REACH,
    SheetConstraint,
    representative_block,
    representative_frame,
    smallest_block,
)

PORTRAIT = (400, 800)
SQUARE = (600, 600)
LANDSCAPE = (800, 400)
SHORT = (400, 200)
WIDE = (900, 600)
SHAPES = (SHORT, PORTRAIT, SQUARE, LANDSCAPE, WIDE)
BOOK_LENGTH = 5
COVERAGE = 80.0
PRINT_DPI = 254
SHEET_WIDTH = 500
SHEET_HEIGHT = 700
SIDES_MM = 20.0
VERTICAL_MM = 30.0
EXTENTS = (160, 520, 1100)


class TestSmallestBlock:
    """Tests for smallest_block."""

    @pytest.mark.parametrize(('percentage', 'required'), [(50, 3), (COVERAGE, 4), (100, BOOK_LENGTH)])
    def test_exact_minimum_for_every_small_book(self, percentage: float, required: int) -> None:
        """Compare with every subset including duplicate boxes and ties on one axis.

        :param percentage: Percentage of text pages to fit without shrinking.
        :type percentage: float
        :param required: Corresponding minimum page count.
        :type required: int
        """
        for book in combinations_with_replacement(SHAPES, BOOK_LENGTH):
            candidates = []
            for subset in combinations(book, required):
                width = max(w for w, _ in subset)
                height = max(h for _, h in subset)
                candidates.append((width * height, width, height))
            _, width, height = min(candidates)
            assert smallest_block(book, percentage) == (width, height)
            assert smallest_block(book[::-1], percentage) == (width, height)


class TestSheetConstraint:
    """Tests for SheetConstraint.fit."""

    @pytest.mark.parametrize('dpi', [0, PRINT_DPI])
    @pytest.mark.parametrize('fixed_width', [False, True])
    def test_largest_uniform_fit(self, dpi: int, *, fixed_width: bool) -> None:
        """Verify a reduced block fills its constrained axis and keeps the original aspect ratio.

        :param dpi: Calibrated or nominal print scale.
        :type dpi: int
        :param fixed_width: Constrain horizontal extent instead of vertical.
        :type fixed_width: bool
        """
        rule = SheetConstraint(
            width=SHEET_WIDTH if fixed_width else 0,
            height=0 if fixed_width else SHEET_HEIGHT,
            sides=SIDES_MM,
            vertical=VERTICAL_MM,
            dpi=dpi,
        )

        for width, height in product(EXTENTS, repeat=2):
            wide, tall = rule.fit((width, height))

            assert wide / tall == pytest.approx(width / height)
            assert wide <= width
            assert tall <= height

            scale = MarginScale.from_dpi(dpi) if dpi else MarginScale.from_block(wide)
            if fixed_width:
                occupied, limit = wide + scale.pixels(SIDES_MM), SHEET_WIDTH
            else:
                occupied, limit = tall + scale.pixels(VERTICAL_MM), SHEET_HEIGHT

            if wide < width:
                assert occupied == pytest.approx(limit)
            else:
                assert occupied <= limit

    @pytest.mark.parametrize(('width', 'height'), [(SHEET_WIDTH, 0), (0, SHEET_HEIGHT)])
    def test_fixed_sheet_needs_positive_printable_area(self, width: int, height: int) -> None:
        """Verify a fixed dimension the margins consume is refused with the side and the margins named.

        :param width: Fixed width or zero.
        :type width: int
        :param height: Fixed height or zero.
        :type height: int
        """
        scale = MarginScale.from_dpi(PRINT_DPI)
        rule = SheetConstraint(
            width=width,
            height=height,
            sides=scale.millimetres(SHEET_WIDTH),
            vertical=scale.millimetres(SHEET_HEIGHT),
            dpi=PRINT_DPI,
        )

        with pytest.raises(ConflictError, match=f'of {width or height} px .* mm of margins'):
            rule.fit((SHEET_WIDTH, SHEET_HEIGHT))


class TestRepresentativeBlock:
    """Check the sorted medoid against an independent exhaustive search."""

    def test_all_small_books(self) -> None:
        """Check repeated pages, ties, reversed order and mixed aspect ratios."""
        for pages in combinations_with_replacement(SHAPES, BOOK_LENGTH):
            candidates = []
            for width, height in pages:
                cost = sum(abs(width - w) + abs(height - h) for w, h in pages)
                candidates.append((cost, -width * height, -width, (width, height)))

            expected = min(candidates)[-1]
            assert representative_block(boxes=pages) == expected
            assert representative_block(boxes=pages[::-1]) == expected

    def test_ties_keep_the_original_dimensions(self) -> None:
        """Compare on the pixel grid while retaining the winning fractional frame."""
        subpixel = 0.25
        larger = (SQUARE[0] + subpixel, SQUARE[1] + subpixel)
        assert representative_block(boxes=[SQUARE, larger]) == larger
        assert representative_block(boxes=[PORTRAIT, LANDSCAPE]) == LANDSCAPE


class TestRepresentativeFrame:
    """Tests for representative_frame."""

    def test_frame_holds_the_pages_within_reach(self) -> None:
        """Hold a page close to the medoid whole and leave out a page past the reach on either axis."""
        width, height = SQUARE
        reach = ORDINARY_REACH * width
        near = (width, height + reach / 2)
        taller = (width, height + 2 * reach)
        wider = (width + 2 * reach, height)

        assert representative_frame(boxes=[SQUARE, SQUARE, near, taller, wider]) == near
