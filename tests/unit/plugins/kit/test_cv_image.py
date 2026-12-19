"""Tests for the frames the steps cut out of a raster, which every step bounds the same way."""

from typing import TYPE_CHECKING

import pytest
from delayed_assert import assert_expectations, expect

from bookreviver.domain.errors import ConflictError
from bookreviver.domain.geometry import Rect
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.kit.cv_image import frame_slices, scan_area

if TYPE_CHECKING:
    from bookreviver.domain.metadata import MetadataMap

# A raster of 100 rows and 80 columns with three planes of colour
SHAPE: tuple[int, int, int] = (100, 80, 3)


class TestFrameSlices:
    """Tests for frame_slices."""

    def test_a_fractional_frame_covers_every_pixel_it_touches_inside_the_raster(self) -> None:
        """Verify each edge takes the whole cell it falls in, and the frame stops at the edges of the raster."""
        rows, columns = frame_slices(Rect(left=-3.2, top=10.4, width=90.0, height=30.6), SHAPE)

        expect(rows == slice(10, 41))
        expect(columns == slice(0, 80))
        assert_expectations()


class TestScanArea:
    """Tests for scan_area."""

    def test_a_page_with_no_placed_scan_is_the_scan_itself(self) -> None:
        """Verify a page whose steps placed no scan gives the whole raster."""
        assert scan_area({}, SHAPE, 1.0) == (slice(None), slice(None))

    def test_the_placed_scan_is_scaled_and_cut_at_the_edges_of_the_raster(self) -> None:
        """Verify the frame of the scan is scaled to the raster and ends at its last row and column."""
        facts: MetadataMap = {VersionData.SCAN_FRAME.value: Rect(left=10, top=20, width=200, height=40).to_data()}

        assert scan_area(facts, SHAPE, 0.5) == (slice(10, 30), slice(5, 80))

    def test_a_scan_placed_outside_the_raster_is_refused(self) -> None:
        """Verify a frame that covers no cell of the raster is a conflict, never an empty picture."""
        facts: MetadataMap = {VersionData.SCAN_FRAME.value: Rect(left=100, top=0, width=10, height=10).to_data()}

        with pytest.raises(ConflictError):
            scan_area(facts, SHAPE, 1.0)
