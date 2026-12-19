"""Tests for matching printed lines across page deformation."""

import numpy as np
import pytest

from bookreviver.domain.stages import ReviewReason
from bookreviver.plugins.geometry.column_lines import ColumnLines
from bookreviver.plugins.geometry.dewarp_methods import matched_lines
from bookreviver.plugins.geometry.mesh_warp import FlatteningField
from bookreviver.plugins.geometry.text_lines import LineSample


def _line(y: float, width: int = 10) -> LineSample:
    """Make a horizontal baseline with one sample per column.

    :param y: Baseline ordinate.
    :type y: float
    :param width: Number of anchors.
    :type width: int
    :returns: Equally spaced samples.
    :rtype: LineSample
    """
    return LineSample(x=np.arange(width, dtype=np.float64), y=np.full(width, y, dtype=np.float64))


class TestSourcePoints:
    """Tests for FlatteningField.source_points."""

    def test_bilinear_displacement_at_fractional_positions(self) -> None:
        """Check both offset channels against an analytic bilinear map."""
        x = np.array([0.0, 1.25, 4.5, 9.0])
        y = np.array([0.0, 3.0, 7.0, 10.0])
        offsets = np.zeros((2, 10, 2))
        offsets[1, :, 0] = np.arange(10)
        offsets[0, :, 1] = np.arange(10)
        field = FlatteningField(np.array([0.0, 10.0]), offsets)

        u, v = field.source_points(x, y)

        np.testing.assert_allclose(u, x + x * y / 10)
        np.testing.assert_allclose(v, y + x * (1 - y / 10))


class TestMatchedLines:
    """Tests for matched_lines."""

    def test_newly_detected_rows_do_not_change_the_scored_sample(self) -> None:
        """A translation maps the original baselines even with extra corrected rows."""
        offsets = np.zeros((2, 10, 2))
        offsets[:, :, 1] = 10
        field = FlatteningField(np.array([0.0, 100.0]), offsets)

        before = [_line(30), _line(80)]
        after = [_line(20), _line(30), _line(70)]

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
        assert not matched_lines([_line(20), _line(70)], [_line(y) for y in rows], field)

    def test_half_a_line_cannot_replace_the_whole_line(self) -> None:
        """A surviving fragment must cover a strict majority of the source anchors."""
        field = FlatteningField(np.array([0.0, 100.0]), np.zeros((2, 10, 2)))
        assert not matched_lines([_line(20), _line(70)], [_line(20, 5), _line(70)], field)


class TestColumnLinesMeasure:
    """Tests for ColumnLines.measure and ColumnLines.match."""

    def test_equal_height_columns_are_verified_independently(self) -> None:
        """Align baselines without conflating rows on opposite sides of an odd-width page."""
        height, width = 400, 801
        scan = np.full((height, width), 255, dtype=np.uint8)
        for top in (60, 120, 180):
            scan[top : top + 5, 40:360] = 0
            scan[top : top + 5, 440:760] = 0

        original = ColumnLines.measure(scan, count=2, span=0)
        corrected = ColumnLines.measure(scan, count=2, span=21)
        field = FlatteningField(np.array([0.0, height - 1.0]), np.zeros((2, width, 2)))

        assert [len(lines) for lines in original.columns] == [3, 3]
        assert original.columns[1][0].left > width // 2
        assert len(original.match(corrected, field)) == len(original.rows)

        scan[:, width // 2 :] = 255
        missing = ColumnLines.measure(scan, count=2, span=0)
        assert not missing.rows
        assert not original.match(missing, field)

    def test_insufficient_column_width_is_rejected_before_splitting(self) -> None:
        """A preview with fewer samples than a line needs cannot establish a comparison."""
        scan = np.zeros((30, 40), dtype=np.uint8)
        assert not ColumnLines.measure(scan, count=2, span=0).rows


class TestColumnLinesScore:
    """Tests for ColumnLines.score."""

    def test_equal_count_cannot_substitute_a_different_row(self) -> None:
        """A straight but unrelated row must not replace a curved source row."""
        field = FlatteningField(np.array([0.0, 100.0]), np.zeros((2, 10, 2)))
        original = ColumnLines([[_line(20), _line(70)]])
        wrong = ColumnLines([[_line(20), _line(30)]])
        assert original.score(wrong, field) is ReviewReason.LOW_CONFIDENCE

    def test_long_column_cannot_hide_distortion_of_short_column(self) -> None:
        """A lower page median cannot compensate for increased curvature in the second column."""
        field = FlatteningField(np.array([0.0, 200.0]), np.zeros((2, 20, 2)))
        first = [_line(y) for y in (20, 50, 80, 110, 140)]
        second = [_line(y) for y in (20, 50)]

        left = [LineSample(x=row.x, y=row.y + np.sin(row.x)) for row in first]
        right = [LineSample(x=row.x + 10, y=row.y) for row in second]
        warped = [LineSample(x=row.x, y=row.y + np.sin(row.x)) for row in right]
        source = ColumnLines([left, right])

        assert source.score(ColumnLines([first, right]), field) == 0
        assert source.score(ColumnLines([first, warped]), field) is ReviewReason.NOT_APPLIED

    @pytest.mark.parametrize('ranking', [False, True])
    @pytest.mark.parametrize('gutter_on_left', [False, True])
    def test_losing_only_the_bent_end_cannot_win(self, *, ranking: bool, gutter_on_left: bool) -> None:
        """A truncated baseline must improve on columns shared with the original.

        :param ranking: Compare several methods or check one candidate.
        :type ranking: bool
        :param gutter_on_left: Place the missing part at the left binding.
        :type gutter_on_left: bool
        """
        rows = [_line(y) for y in (20, 70)]
        x = rows[0].x

        # Keep a strict majority of the row, with curvature only in the lost end.
        straight_end = x.size * 2 // 3
        distance = x[::-1] if gutter_on_left else x
        bend = np.maximum(distance - straight_end, 0) ** 2
        visible = bend == 0

        original = ColumnLines([[LineSample(x=x, y=row.y + bend) for row in rows]])
        shortened = ColumnLines([[LineSample(x=x[visible], y=row.y[visible]) for row in rows]])

        offsets = np.zeros((2, x.size, 2))
        heights = np.array([0.0, 100.0])
        identity = FlatteningField(heights, offsets)
        assert original.score(shortened, identity, require_improvement=not ranking) is ReviewReason.NOT_APPLIED

        offsets[:, :, 1] = bend
        correction = FlatteningField(heights, offsets)
        assert original.score(ColumnLines([rows]), correction, require_improvement=not ranking) == 0
