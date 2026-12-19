"""Check row autocorrelation on isolated and periodic horizontal rules."""

import numpy as np

from bookreviver.plugins.kit.cv_image import WHITE, line_pitch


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
