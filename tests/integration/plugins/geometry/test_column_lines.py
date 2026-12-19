"""Tests for verifying text warps with the known displacement of each raster column."""

import numpy as np
from delayed_assert import assert_expectations, expect

from bookreviver.domain.stages import ReviewReason
from bookreviver.plugins.geometry.column_lines import ColumnLines
from bookreviver.plugins.geometry.mesh_warp import FlatteningField
from tests.harness.images.samples import text_page
from tests.harness.images.synthetic import GUTTER_BEND_PX, bend_columns


class TestColumnLinesScore:
    """Tests for ColumnLines.score."""

    def test_verification_requires_straighter_rows_and_corresponding_rows(self) -> None:
        """Verify the optional text check in both directions, including equal error and a missing page."""
        straight = np.asarray(text_page(1000, 1200), dtype=np.uint8)
        bent, shifts = bend_columns(straight, GUTTER_BEND_PX)
        blank = np.full_like(straight, np.max(straight))

        offsets = np.zeros((2, straight.shape[1], 2))
        offsets[:, :, 1] = shifts
        heights = np.array([0.0, straight.shape[0] - 1.0])

        correction = FlatteningField(heights, offsets)
        reverse = FlatteningField(heights, -offsets)
        identity = FlatteningField(heights, np.zeros_like(offsets))

        original = ColumnLines.measure(bent, 1, 0)
        flat = ColumnLines.measure(straight, 1, 0)
        missing = ColumnLines.measure(blank, 1, 0)

        expect(isinstance(original.score(flat, correction), float))
        expect(flat.score(original, reverse) is ReviewReason.NOT_APPLIED)
        expect(flat.score(flat, identity) is ReviewReason.NOT_APPLIED)
        expect(flat.score(missing, correction) is ReviewReason.LOW_CONFIDENCE)
        expect(missing.score(flat, correction) is ReviewReason.FEW_LINES)
        assert_expectations()
