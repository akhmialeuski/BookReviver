"""Tests for the setting of a page, which the version of the Typesetting stage keeps as JSON."""

import pytest

from bookreviver.domain.geometry import Rect
from bookreviver.domain.typesetting import POINTS_PER_INCH, LineAlign, PageSetting, SetLine

LINE: SetLine = SetLine(
    text='Ѣ съ ѳитою', box=Rect(left=10, top=20, width=300, height=30), size=11.5, align='justify', block=0
)
SETTING: PageSetting = PageSetting(
    width_px=600,
    height_px=900,
    dpi=150.0,
    family='Old Standard TT',
    font_file='OldStandard-Regular.ttf',
    body_size=11.5,
    lines=(LINE,),
    pictures=(Rect(left=50, top=400, width=200, height=100),),
)


class TestPageSetting:
    """Tests for SetLine and PageSetting."""

    def test_the_setting_reads_back_what_it_wrote(self) -> None:
        """Read the setting back from its JSON data as it was, the alignment as its enum."""
        assert PageSetting.from_data(SETTING.to_data()) == SETTING
        assert LINE.align is LineAlign.JUSTIFY

    def test_the_paper_is_measured_in_points(self) -> None:
        """Turn the pixels of the image into points by its resolution."""
        assert SETTING.points_per_pixel == POINTS_PER_INCH / SETTING.dpi
        assert SETTING.size_in_points == (288.0, 432.0)

    @pytest.mark.parametrize('size', [0.0, -1.0])
    def test_a_line_needs_a_size(self, size: float) -> None:
        """Refuse a line set in no size.

        :param size: The size refused.
        :type size: float
        """
        with pytest.raises(ValueError, match='size'):
            SetLine(text='a', box=LINE.box, size=size, align=LineAlign.LEFT, block=0)
