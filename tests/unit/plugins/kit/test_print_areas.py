"""Tests for the pixels of the printed blocks of a page, which no cleanup may lose."""

import pytest

from bookreviver.domain.geometry import LayoutRegion, Rect
from bookreviver.domain.layout import BlockKind
from bookreviver.plugins.kit.print_areas import print_areas
from bookreviver.ports.processing import FULL_SCALE

# A sheet with one block near its foot, at the scale of the page
SHEET: tuple[int, int] = (1000, 800)
FOOT: Rect = Rect(left=10, top=900, width=40, height=20)


class TestPrintAreas:
    """Tests for print_areas."""

    @pytest.mark.parametrize('kind', sorted(BlockKind.printed()))
    def test_every_printed_kind_is_kept(self, kind: BlockKind) -> None:
        """Verify a hand-labelled page number is print as much as a footer Heron finds.

        :param kind: The kind of the block.
        :type kind: BlockKind
        """
        blocks = [LayoutRegion(kind=kind, rect=FOOT).to_data()]

        areas = print_areas(blocks, SHEET, FULL_SCALE)

        assert areas == {0: (slice(900, 920), slice(10, 50))}

    @pytest.mark.parametrize('kind', sorted(BlockKind.artwork()))
    def test_artwork_is_no_print(self, kind: BlockKind) -> None:
        """Verify a picture or an ornament gives no area of print.

        :param kind: The kind of the block.
        :type kind: BlockKind
        """
        assert print_areas([LayoutRegion(kind=kind, rect=FOOT).to_data()], SHEET, FULL_SCALE) == {}
