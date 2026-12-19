"""Tests for the output raster of the cleanup, which maps the cells of the scan and the pictures onto the sheet."""

import numpy as np

from bookreviver.domain.geometry import Rect, Regions, Zone, ZoneMode
from bookreviver.domain.layout import BlockKind
from bookreviver.plugins.cleanup.output_raster import PictureGrid
from bookreviver.plugins.kit.heron import Block


class TestPictureGrid:
    """Tests for PictureGrid."""

    def test_enlarged_exclusion_over_native_picture(self) -> None:
        """Retain the native mask outside the correction and restore a nested inclusion."""
        native = Block(BlockKind.PICTURE, Rect(left=1, top=3, width=18, height=15), 1).zone()
        hole = Block(BlockKind.PICTURE, Rect(left=2, top=3, width=5, height=4), 1).zone()
        patch = Block(BlockKind.PICTURE, Rect(left=3, top=4, width=1, height=1), 1).zone()
        zones = (native, Zone(mode=ZoneMode.REMOVE, points=hole.scaled(2).points), patch.scaled(2))

        output = PictureGrid(2, 0, 0, 1).paint((20, 20), Regions(zones=zones))

        expected = np.zeros_like(output)
        expected[3:18, 1:19] = 1
        expected[6:14, 4:14] = 0
        expected[8:10, 6:8] = 1
        np.testing.assert_array_equal(output, expected)
