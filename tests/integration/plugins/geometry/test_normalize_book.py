"""Tests for the measure of a book that gives all its pages one resolution and one size of type, then their placing."""

from typing import TYPE_CHECKING
from uuid import uuid4

import pytest
from attrs import evolve
from PIL import Image

from bookreviver.core.content import BookContent
from bookreviver.domain.geometry import Rect
from bookreviver.domain.ids import PageId
from bookreviver.domain.margins import MM_PER_INCH, NormalizeParam
from bookreviver.domain.stages import Stage
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.geometry.normalize import Normalize
from bookreviver.plugins.geometry.normalize_book import BlockMeasure, BookSize, NormalizeBook, wants_the_book
from bookreviver.plugins.geometry.text_size import TextSize
from bookreviver.ports.processing import ProcessorSettings
from tests.harness.builders.domain import make_page_version
from tests.harness.builders.geometry_books import NORMALIZE
from tests.harness.images.runner import run_on
from tests.harness.images.scans import SCANS_DIR
from tests.harness.models import MODELS_DIR, RUSSIAN_MISSING, RUSSIAN_MODEL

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

    @pytest.mark.skipif(not RUSSIAN_MODEL.is_file(), reason=RUSSIAN_MISSING)
    def test_corrected_scan_anchors_book(self, tmp_path: Path) -> None:
        """Match two copies with incorrect scanner tags using one explicit physical reference.

        :param tmp_path: Page versions and rendered output.
        :type tmp_path: Path
        """
        processor = TextSize()
        processor.configure(ProcessorSettings(models_dir=MODELS_DIR))

        pages = []
        measures = []
        for factor, override in ((ORIGINAL, REFERENCE_DPI), (DOUBLED, NO_OVERRIDE)):
            path = tmp_path / f'scan-{factor}.png'
            with Image.open(SCAN) as page:
                page.resize((page.width * factor, page.height * factor), Image.Resampling.NEAREST).save(path)

            facts: MetadataMap = {
                VersionData.CONTENT_FRAME: BODY.scaled(factor).to_data(),
                VersionData.DPI: SCANNER_TAG,
            }
            measured = run_on(processor, path, tmp_path, {SOURCE_DPI: override, TRUST_LETTER: True}, facts=facts)
            pages.append((path, measured.data))

            result = run_on(Normalize(), path, tmp_path, facts=measured.data)
            version = evolve(make_page_version(page_id=PageId(uuid4())), data=result.data)
            block = BlockMeasure.of(version)

            assert block is not None
            assert block.match
            assert block.calibrated_dpi == (override or None)

            measures.append(block)

        settings = BookSize(measures).by_the_book({})
        assert settings[NormalizeParam.BOOK_DPI] == REFERENCE_DPI
        assert settings[NormalizeParam.LETTER_HEIGHT] == REFERENCE_HEIGHT

        outputs = []
        for path, facts in pages:
            placed = run_on(Normalize(), path, tmp_path, settings, facts=facts)
            assert placed.image is not None
            with Image.open(placed.image) as image:
                for dpi in image.info['dpi']:
                    assert dpi == pytest.approx(REFERENCE_DPI, abs=DPI_TOLERANCE)
                outputs.append((image.size, image.tobytes(), placed.data[VersionData.CONTENT_FRAME]))

        assert outputs[0] == outputs[1]

    def test_fixed_sheet_and_pitch_still_normalise_dpi(self, tmp_path: Path) -> None:
        """Use one physical frame and one text scale for both copies once the measure gives the book its resolution.

        The sheet and the pitch settle the book, so a run asks it nothing, and the resolution comes from the measure.

        :param tmp_path: Raster and output directory.
        :type tmp_path: Path
        """
        params: dict[str, object] = {
            NormalizeParam.PAGE_WIDTH: SHEET[0],
            NormalizeParam.PAGE_HEIGHT: SHEET[1],
            NormalizeParam.LINE_HEIGHT: TARGET_PITCH,
        }
        measures = [
            BlockMeasure(width=BODY.width * n, height=BODY.height * n, line_height=BASE_PITCH * n, dpi=BASE_DPI * n)
            for n in SCALES
        ]

        assert not wants_the_book(params)
        recipe = {**params, **BookSize(measures).by_the_book(params)}

        frames = []
        for n in SCALES:
            source = tmp_path / 'copy.png'
            with Image.open(SCAN) as page:
                page.resize((page.width * n, page.height * n), Image.Resampling.NEAREST).save(source)

            facts: dict[str, object] = {
                VersionData.DPI: BASE_DPI * n,
                VersionData.CONTENT_FRAME: BODY.scaled(n).to_data(),
                VersionData.LINE_HEIGHT_PX: BASE_PITCH * n,
            }
            placed = run_on(Normalize(), source, tmp_path, recipe, facts=facts)

            assert placed.review is None
            assert placed.data[VersionData.DPI] == BOOK_DPI
            assert placed.data[VersionData.LINE_HEIGHT_PX] == TARGET_PITCH
            frames.append((placed.data[VersionData.CONTENT_FRAME], placed.data[VersionData.SCAN_FRAME]))

        assert frames[0] == frames[1]

    def test_uncalibrated_fixed_width_does_not_shrink_the_text(self, tmp_path: Path) -> None:
        """Use the final width for both horizontal and vertical margins.

        :param tmp_path: Raster output directory.
        :type tmp_path: Path
        """
        measure = BlockMeasure(width=BODY.width, height=BODY.height, line_height=BASE_PITCH)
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
                NormalizeParam.BOOK_DPI: BASE_DPI,
                NormalizeParam.LINE_HEIGHT: BASE_PITCH,
            }
            if manual
            else {}
        )

        plugin = NormalizeBook(NORMALIZE)

        fields = await fx_kit.databases.open(book_id).read(
            lambda repos: plugin.from_book(BookContent(repos), Stage.GEOMETRY, params, {})
        )

        assert fields == {}
