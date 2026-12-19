"""Tests for what the steps share about a raster: the frames they cut out of it and the pitch of its lines."""

from typing import TYPE_CHECKING

import numpy as np
import pytest
from delayed_assert import assert_expectations, expect

from bookreviver.domain.errors import ConflictError
from bookreviver.domain.geometry import Rect
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.kit.cv_image import WHITE, frame_slices, line_pitch, scan_area

if TYPE_CHECKING:
    from bookreviver.domain.metadata import MetadataMap

# A raster of 100 rows and 80 columns with three planes of colour
SHAPE: tuple[int, int, int] = (100, 80, 3)


class TestFrameSlices:
    """Tests for frame_slices."""

    def test_the_edges_of_a_fractional_frame_are_rounded_and_kept_inside_the_raster(self) -> None:
        """Verify each edge is rounded to the nearest cell, and one before the raster starts at its first cell."""
        rows, columns = frame_slices(Rect(left=-3.2, top=10.4, width=20.0, height=30.6))

        expect(rows == slice(10, 41))
        expect(columns == slice(0, 17))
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


class TestLinePitch:
    """Tests for line_pitch."""

    def test_isolated_rule_has_no_pitch(self) -> None:
        """The only local maximum after the zero crossing is negative."""
        page = np.full((120, 100), WHITE, dtype=np.uint8)
        page[38:53, 10:90] = 0
        assert line_pitch(page) is None

    def test_periodic_rules_recover_their_spacing(self) -> None:
        """The subpixel fit still identifies the nearest raster row."""
        spacing = 20
        page = np.full((240, 100), WHITE, dtype=np.uint8)
        page[10::spacing, 10:90] = 0
        pitch = line_pitch(page)
        assert pitch is not None
        assert round(pitch) == spacing
