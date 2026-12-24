"""Tests for the size of the page of a book the measure gives the Margins step, then the placing of its pages."""

from typing import TYPE_CHECKING

import pytest

from bookreviver.core.content import BookContent
from bookreviver.domain.geometry import Rect
from bookreviver.domain.margins import MM_PER_INCH, NormalizeParam
from bookreviver.domain.stages import Stage
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.geometry.normalize import Normalize
from bookreviver.plugins.geometry.normalize_book import BlockMeasure, BookSize, NormalizeBook
from tests.harness.builders.geometry_books import NORMALIZE
from tests.harness.images.runner import run_on
from tests.harness.images.scans import SCANS_DIR

if TYPE_CHECKING:
    from pathlib import Path

    from bookreviver.domain.metadata import MetadataMap
    from tests.harness.builders.processing import ProcessingKit

SCAN: Path = SCANS_DIR / 'book_clean_page.jpg'
BODY: Rect = Rect(left=61, top=81, width=518, height=728)
# The parameters of the text size step that give it the resolution of a scan and trust the letter it measures
SOURCE_DPI: str = 'source_dpi'
TRUST_LETTER: str = 'trust_letter'
# A copy of the page at its own size, calibrated by hand, and one at twice the size, whose scanner wrote a wrong tag
REFERENCE_DPI: int = 300
SCANNER_TAG: int = 72
REFERENCE_HEIGHT: int = 9
ORIGINAL: int = 1
DOUBLED: int = 2
NO_OVERRIDE: int = 0
MM_PER_METRE: int = 1000
# PNG stores integral pixels per metre. Rounding loses at most half a unit.
DPI_TOLERANCE: float = MM_PER_INCH / MM_PER_METRE / 2
# Two copies of the page, one at twice the resolution of the other, and the book they make together
BASE_DPI: int = 300
BASE_PITCH: int = 20
SCALES: tuple[int, ...] = (ORIGINAL, DOUBLED)
BOOK_DPI: float = sum(SCALES) * BASE_DPI / len(SCALES)
TARGET_PITCH: float = BASE_PITCH * BOOK_DPI / BASE_DPI
SHEET: tuple[int, int] = (1300, 1700)
UNCALIBRATED_WIDTH: int = 900


class TestBookSizeByTheBook:
    """Tests for BookSize.by_the_book and the pages Normalize places by what it gives."""

    def test_uncalibrated_fixed_width_does_not_shrink_the_text(self, tmp_path: Path) -> None:
        """Use the final width for both horizontal and vertical margins.

        :param tmp_path: Raster output directory.
        :type tmp_path: Path
        """
        measure = BlockMeasure(width=BODY.width, height=BODY.height, text=True)
        params: dict[str, object] = {NormalizeParam.PAGE_WIDTH: UNCALIBRATED_WIDTH}
        recipe = {**params, **BookSize([measure]).by_the_book(params)}
        facts: dict[str, object] = {VersionData.CONTENT_FRAME: BODY.to_data(), VersionData.LINE_HEIGHT_PX: BASE_PITCH}

        output = run_on(Normalize(), SCAN, tmp_path, recipe, facts=facts)

        assert output.review is None
        assert output.data[VersionData.BLOCK_SCALE] == 1
        assert Rect.from_data(output.data[VersionData.SCAN_FRAME]).height == BODY.height


@pytest.mark.anyio
class TestFromBook:
    """Tests for NormalizeBook.from_book."""

    @pytest.mark.parametrize('manual', [False, True])
    async def test_preview_without_measured_pages(self, fx_kit: ProcessingKit, *, manual: bool) -> None:
        """Verify an empty preview gets no invented format and an explicit one is not replaced.

        :param fx_kit: Test book repositories.
        :type fx_kit: ProcessingKit
        :param manual: Whether the recipe already contains a complete format.
        :type manual: bool
        """
        _, book_id = await fx_kit.seed_book()

        width, height = SHEET
        params: MetadataMap = (
            {
                NormalizeParam.PAGE_WIDTH: width,
                NormalizeParam.PAGE_HEIGHT: height,
            }
            if manual
            else {}
        )

        plugin = NormalizeBook(NORMALIZE)

        fields = await fx_kit.databases.open(book_id).read(
            lambda repos: plugin.from_book(BookContent(repos), Stage.GEOMETRY, params, {})
        )

        assert fields == {}
