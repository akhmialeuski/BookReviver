"""Tests for the smallest block that holds a share of the pages, checked against every subset of a small book."""

from itertools import combinations, combinations_with_replacement

import pytest

from bookreviver.plugins.geometry.block_fit import smallest_block

PORTRAIT = (400, 800)
SQUARE = (600, 600)
LANDSCAPE = (800, 400)
SHORT = (400, 200)
WIDE = (900, 600)
SHAPES = (SHORT, PORTRAIT, SQUARE, LANDSCAPE, WIDE)
BOOK_LENGTH = 5
COVERAGE = 80.0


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
