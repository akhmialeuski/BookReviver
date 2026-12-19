"""Compare the ordered sweep to exact enumeration of coverage subsets."""

from itertools import combinations, combinations_with_replacement

import pytest

from bookreviver.domain.margins import NormalizeParam
from bookreviver.plugins.geometry.block_fit import smallest_block
from bookreviver.plugins.geometry.normalize_book import BlockMeasure, BookSize, NormalizeBook

PORTRAIT = (400, 800)
SQUARE = (600, 600)
LANDSCAPE = (800, 400)
SHORT = (400, 200)
WIDE = (900, 600)
SHAPES = (SHORT, PORTRAIT, SQUARE, LANDSCAPE, WIDE)
BOOK_LENGTH = 5
COVERAGE = 80.0
LINE_PITCH = 30
TARGET_DPI = 254
AUTO = {NormalizeParam.HEIGHT_COVERAGE.value: COVERAGE, NormalizeParam.MINIMUM_AREA.value: True}


@pytest.mark.parametrize(('percentage', 'required'), [(50, 3), (COVERAGE, 4), (100, BOOK_LENGTH)])
def test_exact_minimum_for_every_small_book(percentage: float, required: int) -> None:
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


def test_both_passes_apply_the_same_joint_constraint() -> None:
    """Verify shared recipe inputs, template priority and manual dimension precedence."""
    plugin = NormalizeBook(key='geometry.normalize')
    assert plugin.common_inputs([{}, AUTO]) == AUTO
    pages = [
        BlockMeasure(width=width, height=height, line_height=LINE_PITCH, dpi=TARGET_DPI) for width, height in SHAPES
    ]
    book = BookSize(pages)
    ordinary = book.by_the_book(current=AUTO)
    template = BookSize(pages, reference=pages[-1])
    assert template.by_the_book(current=AUTO) == template.by_the_book(current={})
    assert NormalizeParam.PAGE_WIDTH not in book.by_the_book(current={**AUTO, NormalizeParam.PAGE_WIDTH: WIDE[0]})
    width, height = smallest_block(SHAPES, COVERAGE)
    matching = BookSize([BlockMeasure(width=width, height=height, line_height=LINE_PITCH, dpi=TARGET_DPI)])
    assert ordinary == matching.by_the_book(current={})
    assert book.measured(current=AUTO) == matching.measured(current={})
