"""Tests for matching the printed lines of a page across its deformation and fitting a mesh through them."""

import numpy as np
import pytest

from bookreviver.domain.stages import ReviewReason
from bookreviver.plugins.geometry.dewarp_methods import CurveSet, matched_lines
from bookreviver.plugins.geometry.mesh_warp import FlatteningField, Unfound
from bookreviver.plugins.geometry.text_lines import LineSample
from tests.harness.images.synthetic import horizontal_line


class TestMatchedLines:
    """Tests for matched_lines."""

    def test_newly_detected_rows_do_not_change_the_scored_sample(self) -> None:
        """A translation maps the original baselines even with extra corrected rows."""
        offsets = np.zeros((2, 10, 2))
        offsets[:, :, 1] = 10
        field = FlatteningField(np.array([0.0, 100.0]), offsets)

        before = [horizontal_line(30), horizontal_line(80)]
        after = [horizontal_line(20), horizontal_line(30), horizontal_line(70)]

        matched = matched_lines(before, after, field)

        assert len(matched) == len(before)
        assert matched[0] is after[0]
        assert matched[1] is after[-1]

    @pytest.mark.parametrize('rows', [(20,), (20, 20, 70), (20, 120), (70, 20), (19, 21, 70)])
    def test_lost_ambiguous_or_reordered_lines_fail_verification(self, rows: tuple[int, ...]) -> None:
        """Reject an apparent improvement when a source row lacks a distinct counterpart.

        :param rows: Corrected row ordinates.
        :type rows: tuple[int, ...]
        """
        field = FlatteningField(np.array([0.0, 100.0]), np.zeros((2, 10, 2)))
        assert not matched_lines([horizontal_line(20), horizontal_line(70)], [horizontal_line(y) for y in rows], field)

    def test_half_a_line_cannot_replace_the_wholehorizontal_line(self) -> None:
        """A surviving fragment must cover a strict majority of the source anchors."""
        field = FlatteningField(np.array([0.0, 100.0]), np.zeros((2, 10, 2)))
        assert not matched_lines(
            [horizontal_line(20), horizontal_line(70)], [horizontal_line(20, 5), horizontal_line(70)], field
        )


class TestCurveSetFlattening:
    """Tests for CurveSet.flattening."""

    def test_automatic_crossing_declines_the_candidate(self) -> None:
        """An automatic fold must remain reviewable without rendering or aborting a batch."""
        x = np.linspace(0, 390, 40)
        rows = [LineSample(x=x, y=200 + slope * x) for slope in (0.25, -0.25)]

        found = CurveSet(rows, 391).flattening(max_residual=3)

        assert isinstance(found, Unfound)
        assert found.reason is ReviewReason.LOW_CONFIDENCE
        assert found.mesh is not None
