"""Tests for the boxes of the pictures of a scan and the light of the paper around them."""

import cv2
import numpy as np
import pytest

from bookreviver.plugins.kit.cv_image import BLACK, WHITE
from bookreviver.plugins.kit.pictures import LIGHT_LONG_SIDE_PX, PICTURE_LONG_SIDE_PX, PictureZones, fitted_light

PAPER = (243, 229, 194)
EDGE = 143
FULL_SCAN = (525, LIGHT_LONG_SIDE_PX + EDGE)
PLATE_REGION = np.s_[30:420, 91:651]
SAMPLE_TOLERANCE = 1 / WHITE


class TestPictureZonesMask:
    """Tests for PictureZones.find and PictureZones.mask."""

    def test_box_matches_extrema_of_detected_contour(self) -> None:
        """The inclusive polygon must stop at the final detected row and column."""
        scan = np.full((525, 390), 255, dtype=np.uint8)
        scan[100:400, 60:330] = np.random.default_rng(238).integers(40, 190, (300, 270), dtype=np.uint8)
        search = PictureZones(scan)

        contour = search.mask(search.find(contours=True), None)
        rows, cols = np.nonzero(contour)
        expected = np.zeros_like(scan)
        expected[rows.min() : rows.max() + 1, cols.min() : cols.max() + 1] = 1

        np.testing.assert_array_equal(search.mask(search.find(), None), expected)

    def test_reduced_box_maps_by_pixel_centres(self) -> None:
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


class TestFittedLight:
    """Tests for fitted_light."""

    @pytest.mark.parametrize('shape', [(1, 5000), (5000, 1)])
    def test_narrow_scan(self, shape: tuple[int, int]) -> None:
        """Keep a valid sample grid even for a single row or column.

        :param shape: Visible portion of a scan.
        :type shape: tuple[int, int]
        """
        scan = np.full(shape, 190, dtype=np.uint8)
        np.testing.assert_allclose(fitted_light(scan), 190)
        assert PictureZones(scan).find() == []

    @pytest.mark.parametrize('colour', [False, True])
    def test_masked_reduction(self, *, colour: bool) -> None:
        """A partial detector cell must include only the exposed substrate.

        :param colour: Exercise both scan formats.
        :type colour: bool
        """
        shape = (*FULL_SCAN, len(PAPER)) if colour else FULL_SCAN
        paper = np.empty(shape, dtype=np.uint8)
        paper[...] = PAPER if colour else PAPER[0]
        excluded = np.zeros(FULL_SCAN, dtype=np.uint8)
        np.testing.assert_array_equal(fitted_light(paper), fitted_light(paper, protected=excluded))

        excluded[PLATE_REGION] = WHITE
        dark, light = paper.copy(), paper.copy()
        dark[PLATE_REGION] = BLACK
        light[PLATE_REGION] = WHITE
        field = fitted_light(dark, protected=excluded)

        np.testing.assert_array_equal(field, fitted_light(light, protected=excluded))
        np.testing.assert_allclose(field, paper, atol=SAMPLE_TOLERANCE)

    def test_sparse_paper_support(self) -> None:
        """A single observed column supports a constant fit and no paper leaves identity gain."""
        scan = np.full(FULL_SCAN, PAPER[0], dtype=np.uint8)
        excluded = np.full(FULL_SCAN, WHITE, dtype=np.uint8)
        np.testing.assert_array_equal(fitted_light(scan, protected=excluded), WHITE)

        excluded[:, EDGE] = BLACK
        np.testing.assert_allclose(fitted_light(scan, protected=excluded), scan, atol=SAMPLE_TOLERANCE)
