"""Tests for matching printed lines across page deformation."""

import numpy as np
import pytest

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


def test_bilinear_displacement_at_fractional_positions() -> None:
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


def test_newly_detected_rows_do_not_change_the_scored_sample() -> None:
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
def test_lost_ambiguous_or_reordered_lines_fail_verification(rows: tuple[int, ...]) -> None:
    """Reject an apparent improvement when a source row lacks a distinct counterpart.

    :param rows: Corrected row ordinates.
    :type rows: tuple[int, ...]
    """
    field = FlatteningField(np.array([0.0, 100.0]), np.zeros((2, 10, 2)))
    assert not matched_lines([_line(20), _line(70)], [_line(y) for y in rows], field)


def test_half_a_line_cannot_replace_the_whole_line() -> None:
    """A surviving fragment must cover a strict majority of the source anchors."""
    field = FlatteningField(np.array([0.0, 100.0]), np.zeros((2, 10, 2)))
    assert not matched_lines([_line(20), _line(70)], [_line(20, 5), _line(70)], field)
