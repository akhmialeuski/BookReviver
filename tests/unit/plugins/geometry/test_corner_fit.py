"""Tests for the search of the widths of independent corner curls, against a direct least-squares oracle."""

from itertools import product

import numpy as np
import pytest

from bookreviver.plugins.geometry.corner_fit import (
    FLAT_WIDTH,
    MAX_GUTTER_PERCENT,
    MIN_GUTTER_PERCENT,
    PERCENT,
    corner_widths,
)

PIXEL_CENTRE: float = 0.5
NOISE_SEED: int = 254
# Exactly one column per percent makes the oracle cover both knot grids.
SAMPLE_COUNT: int = PERCENT


class TestCornerWidths:
    """Tests for corner_widths."""

    def test_joint_search_matches_exhaustive_svd(self) -> None:
        """A noisy edge must select the same pair as independent full design solves."""
        x = (np.arange(SAMPLE_COUNT) + PIXEL_CENTRE) / SAMPLE_COUNT
        y = np.random.default_rng(NOISE_SEED).normal(size=SAMPLE_COUNT)
        widths = range(MIN_GUTTER_PERCENT, MAX_GUTTER_PERCENT + 1)
        errors = {}

        for left, right in product(widths, repeat=2):
            first = np.maximum(0, left / PERCENT - x) ** 2
            last = np.maximum(0, x - (1 - right / PERCENT)) ** 2
            design = np.column_stack((np.ones_like(x), x, first, last))
            fit = np.linalg.lstsq(design, y, rcond=None)[0]
            errors[left, right] = np.linalg.norm(design @ fit - y)

        assert corner_widths(x, y) == pytest.approx(min(errors, key=errors.__getitem__))
        assert corner_widths(x, np.arange(SAMPLE_COUNT, dtype=float)) == (FLAT_WIDTH, FLAT_WIDTH)
