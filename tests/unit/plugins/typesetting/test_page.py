"""Tests for the choice of the body type of a page and for the regions a page prints apart from its lines."""

import numpy as np
import pytest

from bookreviver.domain.geometry import Point, Rect, Regions, Zone, ZoneMode
from bookreviver.plugins.typesetting.page import FALLBACK_BODY_SIZE, TypesetPage
from bookreviver.plugins.typesetting.pictures import cut, leftover_regions

BOOK_SIZE: float = 10.0
PAPER: int = 255
INK: int = 0
# The sky of a photograph, lighter than the threshold of Otsu of a page of black text
LIGHT_TONE: int = 200


class TestBody:
    """Tests for TypesetPage.body."""

    @pytest.mark.parametrize(
        ('measured', 'given', 'body'),
        [
            pytest.param(10.4, BOOK_SIZE, BOOK_SIZE, id='near the book takes the book'),
            pytest.param(12.0, BOOK_SIZE, BOOK_SIZE, id='a page far from the book takes the book'),
            pytest.param(None, BOOK_SIZE, BOOK_SIZE, id='nothing measured takes the book'),
            pytest.param(9.0, 0.0, 9.0, id='no book takes the page'),
            pytest.param(None, 0.0, FALLBACK_BODY_SIZE, id='nothing at all takes the fallback'),
        ],
    )
    def test_the_body_type_of_a_page(self, measured: float | None, given: float, body: float) -> None:
        """Choose between the size the page measured, the size given and the fallback.

        :param measured: The size the page measured.
        :type measured: float | None
        :param given: The size the step or the book gives.
        :type given: float
        :param body: The body type expected.
        :type body: float
        """
        assert TypesetPage.body(measured, given) == body


class TestLeftoverRegions:
    """Tests for leftover_regions and cut."""

    def test_ink_beside_the_lines_is_a_region(self) -> None:
        """Find a picture under the lines and leave out the ink of the lines themselves."""
        page = np.full((400, 300), PAPER, dtype=np.uint8)
        line = Rect(left=20, top=20, width=260, height=20)
        page[25:35, 25:275] = INK
        page[200:300, 50:250] = INK

        regions = leftover_regions(page, [line], None)

        assert len(regions) == 1
        region = regions[0]
        assert (region.left, region.top) == (50, 200)
        assert (region.width, region.height) == (200, 100)

    def test_a_picture_light_in_one_half_is_kept_whole_where_layout_found_it(self) -> None:
        """Keep the light half of a picture, which counts as paper on a page of black text, inside its picture zone."""
        page = np.full((400, 300), PAPER, dtype=np.uint8)
        line = Rect(left=20, top=20, width=260, height=20)
        page[25:35, 25:275] = INK
        page[100:200, 50:250] = LIGHT_TONE
        page[200:300, 50:250] = INK

        corners = ((50, 100), (250, 100), (250, 300), (50, 300))
        zones = Regions(zones=(Zone(mode=ZoneMode.ADD, points=tuple(Point(x=x, y=y) for x, y in corners)),))

        found = leftover_regions(page, [line], None)
        [region] = leftover_regions(page, [line], zones)

        assert [(each.top, each.height) for each in found] == [(200, 100)]
        assert (region.left, region.top) == (50, 100)
        assert region.left + region.width >= 250
        assert region.top + region.height >= 300

    def test_specks_are_no_region(self) -> None:
        """Leave out ink far smaller than a line."""
        page = np.full((400, 300), PAPER, dtype=np.uint8)
        page[25:35, 25:275] = INK
        page[200:203, 50:53] = INK

        assert leftover_regions(page, [Rect(left=20, top=20, width=260, height=20)], None) == []

    def test_a_cut_region_paints_the_lines_it_crosses_white(self) -> None:
        """Cut a region with the part of a line inside it blanked, since the line is set in type."""
        page = np.full((100, 100), INK, dtype=np.uint8)
        region = Rect(left=0, top=0, width=100, height=100)

        piece = cut(page, region, [Rect(left=0, top=0, width=100, height=10)])

        assert piece.shape == (100, 100)
        assert int(piece[:10].min()) == PAPER
        assert int(piece[50:].max()) == INK

    def test_a_cut_region_paints_the_margin_of_a_line_white(self) -> None:
        """Blank the accents and descenders beside a line in the piece, as the regions leave them out."""
        page = np.full((200, 200), PAPER, dtype=np.uint8)
        page[0:2, :] = INK
        page[:, 0:2] = INK

        line = Rect(left=40, top=80, width=120, height=20)
        page[85:95, 45:155] = INK
        page[76:79, 60:63] = INK
        page[101:104, 100:103] = INK
        [region] = leftover_regions(page, [line], None)

        piece = cut(page, region, [line])

        assert int(piece[74:106, 38:162].min()) == PAPER
