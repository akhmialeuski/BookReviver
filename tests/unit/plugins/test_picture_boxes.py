"""Verify the pixel coverage of automatic picture boxes."""

import cv2
import numpy as np
import pytest

from bookreviver.plugins.kit.pictures import PICTURE_LONG_SIDE_PX, PictureZones, fitted_light


def test_box_matches_extrema_of_detected_contour() -> None:
    """The inclusive polygon must stop at the final detected row and column."""
    scan = np.full((525, 390), 255, dtype=np.uint8)
    scan[100:400, 60:330] = np.random.default_rng(238).integers(40, 190, (300, 270), dtype=np.uint8)
    search = PictureZones(scan)
    contour = search.mask(search.find(contours=True), None)
    rows, cols = np.nonzero(contour)
    expected = np.zeros_like(scan)
    expected[rows.min() : rows.max() + 1, cols.min() : cols.max() + 1] = 1
    np.testing.assert_array_equal(search.mask(search.find(), None), expected)


@pytest.mark.parametrize('shape', [(1, 5000), (5000, 1)])
def test_narrow_scan(shape: tuple[int, int]) -> None:
    """Keep a valid sample grid even for a single row or column.

    :param shape: Visible portion of a scan.
    :type shape: tuple[int, int]
    """
    scan = np.full(shape, 190, dtype=np.uint8)
    np.testing.assert_allclose(fitted_light(scan), 190)
    assert PictureZones(scan).find() == []


def test_reduced_box_maps_by_pixel_centres() -> None:
    """Compare a noninteger scale with direct sampling of the detector grid."""
    height, width = 711, 2337
    scan = np.full((height, width), 255, dtype=np.uint8)
    scan[100:600, 200:2100] = np.random.default_rng(238).integers(40, 190, (500, 1900), dtype=np.uint8)
    cols = PICTURE_LONG_SIDE_PX
    rows = round(height * cols / width)
    small = PictureZones(np.asarray(cv2.resize(scan, (cols, rows), interpolation=cv2.INTER_AREA), dtype=np.uint8))
    labels = small.mask(small.find(), None)
    assert labels.any()
    y = ((np.arange(height) + 0.5) * rows / height).astype(int)
    x = ((np.arange(width) + 0.5) * cols / width).astype(int)
    full = PictureZones(scan)
    np.testing.assert_array_equal(full.mask(full.find(), None), labels[np.ix_(y, x)])
