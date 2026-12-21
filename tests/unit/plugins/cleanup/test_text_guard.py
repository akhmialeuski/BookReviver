"""Tests for the recovery of the print of a text block that the separation of the stains erased."""

from unittest.mock import Mock

import numpy as np
import pytest

from bookreviver.domain.geometry import LayoutRegion, Rect
from bookreviver.domain.layout import BlockKind
from bookreviver.plugins.cleanup.output_raster import OutputRaster
from bookreviver.plugins.cleanup.text_guard import recover_print

SHEET = (240, 240)
BACK = (116, 40, 122, 160)
BACK_POINT = (119, 70)
PARTIAL_TEXT = LayoutRegion(kind=BlockKind.TEXT, rect=Rect(left=100, top=60, width=40, height=40))
# The raster of the output is the scan itself, at the same scale and with no shift
SAME_SCALE = 1.0
NO_SHIFT = 0.0


class TestRecoverPrint:
    """Tests for recover_print."""

    def test_recovered_ink_cannot_cross_artwork(self) -> None:
        """An illustration must not bridge the missing print to a second component."""
        baseline = np.zeros(SHEET, dtype=np.bool_)
        baseline[BACK[1] : BACK[3], BACK[0] : BACK[2]] = True

        picture = np.zeros_like(baseline)
        barrier = SHEET[0] // 2
        picture[barrier] = True

        ink = np.zeros_like(baseline)
        raster = Mock(spec=OutputRaster, ratio=SAME_SCALE, dx=NO_SHIFT, dy=NO_SHIFT)

        recovered = recover_print(ink, [PARTIAL_TEXT.to_data()], raster, picture, lambda: baseline)

        assert recovered == [0]
        assert np.array_equal(ink[:barrier], baseline[:barrier])
        assert not ink[barrier:].any()
        assert baseline[barrier].any()

    @pytest.mark.parametrize('mixed', [False, True])
    def test_existing_print_never_requests_another_pass(self, *, mixed: bool) -> None:
        """Leave surviving print untouched, even in a mixed output with protected artwork.

        :param mixed: Include the artwork mask in the print coverage check.
        :type mixed: bool
        """
        ink = np.zeros(SHEET, dtype=np.bool_)
        ink[BACK_POINT[::-1]] = True
        raster = Mock(spec=OutputRaster, ratio=SAME_SCALE, dx=NO_SHIFT, dy=NO_SHIFT)
        baseline = Mock()
        picture = np.zeros_like(ink) if mixed else None

        assert not recover_print(ink, [PARTIAL_TEXT.to_data()], raster, picture, baseline)
        baseline.assert_not_called()
