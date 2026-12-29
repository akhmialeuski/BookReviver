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
from bookreviver.domain.text_scale import (
    DEFAULT_MAX_SCALE_CHANGE,
    BookType,
    TypeMethod,
    TypeParam,
    TypeSample,
    TypeTarget,
)
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.geometry.normalize import Normalize
from bookreviver.plugins.geometry.text_size import TEXT_SIZE_KEY, TextSize
from bookreviver.plugins.geometry.text_size_book import TextSizeBook, sample_of, wants_the_book
from bookreviver.ports.processing import ProcessorSettings
from tests.harness.builders.domain import make_page_version
from tests.harness.images.runner import run_on
from tests.harness.images.scans import SCANS_DIR
from tests.harness.models import MODELS_DIR, RUSSIAN_MISSING, RUSSIAN_MODEL

if TYPE_CHECKING:
    from pathlib import Path

    from bookreviver.domain.metadata import MetadataMap
    from bookreviver.domain.versions import PageVersion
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
PAGE: dict[str, int] = {NormalizeParam.PAGE_WIDTH: SHEET[0], NormalizeParam.PAGE_HEIGHT: SHEET[1]}
# A book of two scans at its resolution and one at twice it, and the letter height a user sets for it by hand
MIXED_SCALES: tuple[int, ...] = (ORIGINAL, ORIGINAL, DOUBLED)
HAND_LETTER_PX: float = 20.0


def scanned(factor: int, params: MetadataMap) -> PageVersion:
    """Make the version Text size made of a scan at a multiple of the resolution of the book, its letter as large.

    :param factor: How many times the resolution of the book the scan has.
    :type factor: int
    :param params: The parameters the step ran with.
    :type params: MetadataMap
    :returns: The version, whose page is a new one.
    :rtype: PageVersion
    """
    data: MetadataMap = {VersionData.SCAN_DPI: BASE_DPI * factor, VersionData.GLYPH_HEIGHT: HAND_LETTER_PX * factor}
    return evolve(make_page_version(page_id=PageId(uuid4())), params=params, data=data)


def copy_of(path: Path, factor: int) -> Path:
    """Save the clean page at a multiple of its size, as a scan at a multiple of its resolution.

    :param path: Where to save the copy.
    :type path: Path
    :param factor: How many times the size of the page the copy is.
    :type factor: int
    :returns: The path of the copy.
    :rtype: Path
    """
    with Image.open(SCAN) as page:
        page.resize((page.width * factor, page.height * factor), Image.Resampling.NEAREST).save(path)
    return path


class TestBookType:
    """Tests for the type BookType gives the pages Text size measured, and the pages Margins places by it."""

    @pytest.mark.skipif(not RUSSIAN_MODEL.is_file(), reason=RUSSIAN_MISSING)
    def test_corrected_scan_anchors_book(self, tmp_path: Path) -> None:
        """Match two copies with incorrect scanner tags using one explicit physical reference.

        :param tmp_path: Page versions and rendered output.
        :type tmp_path: Path
        """
        processor = TextSize()
        processor.configure(ProcessorSettings(models_dir=MODELS_DIR))

        pages: list[tuple[Path, MetadataMap, MetadataMap]] = []
        samples: list[TypeSample] = []
        for factor, override in ((ORIGINAL, REFERENCE_DPI), (DOUBLED, NO_OVERRIDE)):
            path = copy_of(tmp_path / f'scan-{factor}.png', factor)
            facts: MetadataMap = {
                VersionData.CONTENT_FRAME: BODY.scaled(factor).to_data(),
                VersionData.DPI: SCANNER_TAG,
            }
            params: MetadataMap = {SOURCE_DPI: override, TRUST_LETTER: True}
            measured = run_on(processor, path, tmp_path, params, facts=facts)
            pages.append((path, params, facts))

            sample = sample_of(evolve(make_page_version(page_id=PageId(uuid4())), data=measured.data, params=params))
            assert sample is not None
            assert sample.match
            assert sample.calibrated_dpi == (override or None)
            samples.append(sample)

        settings = BookType(samples).settings({})
        assert settings[TypeParam.BOOK_DPI] == REFERENCE_DPI
        assert settings[TypeParam.LETTER_HEIGHT] == REFERENCE_HEIGHT

        outputs = []
        for path, params, facts in pages:
            measured = run_on(processor, path, tmp_path, {**params, **settings}, facts=facts)
            placed = run_on(Normalize(), path, tmp_path, facts=measured.data)
            assert placed.image is not None
            with Image.open(placed.image) as image:
                for dpi in image.info['dpi']:
                    assert dpi == pytest.approx(REFERENCE_DPI, abs=DPI_TOLERANCE)
                outputs.append((image.size, image.tobytes(), placed.data[VersionData.CONTENT_FRAME]))

        assert outputs[0] == outputs[1]

    def test_fixed_pitch_still_normalises_dpi(self, tmp_path: Path) -> None:
        """Use one physical frame and one text scale for both copies once the measure gives the book its resolution.

        The pitch settles the type of the book, and the resolution is left to the book until the measure gives it one.

        :param tmp_path: Raster and output directory.
        :type tmp_path: Path
        """
        params: MetadataMap = {TypeParam.METHOD: TypeMethod.LINES, TypeParam.LINE_HEIGHT: TARGET_PITCH}
        samples = [TypeSample(line_height=BASE_PITCH * n, dpi=BASE_DPI * n) for n in SCALES]

        assert wants_the_book(params)
        recipe = {**params, **BookType(samples).settings(params)}
        assert not wants_the_book(recipe)

        frames = []
        for n in SCALES:
            source = copy_of(tmp_path / 'copy.png', n)
            facts: MetadataMap = {
                VersionData.DPI: BASE_DPI * n,
                VersionData.CONTENT_FRAME: BODY.scaled(n).to_data(),
                VersionData.LINE_HEIGHT_PX: BASE_PITCH * n,
            }
            measured = run_on(TextSize(), source, tmp_path, recipe, facts=facts)
            placed = run_on(Normalize(), source, tmp_path, PAGE, facts=measured.data)

            assert placed.review is None
            assert placed.data[VersionData.DPI] == BOOK_DPI
            assert placed.data[VersionData.LINE_HEIGHT_PX] == pytest.approx(TARGET_PITCH)
            frames.append((placed.data[VersionData.CONTENT_FRAME], placed.data[VersionData.SCAN_FRAME]))

        assert frames[0] == frames[1]


@pytest.mark.anyio
class TestFromBook:
    """Tests for TextSizeBook.from_book."""

    @pytest.mark.parametrize('manual', [False, True])
    async def test_preview_without_measured_pages(self, fx_kit: ProcessingKit, *, manual: bool) -> None:
        """Verify an empty preview gets no invented type and an explicit one is not replaced.

        :param fx_kit: Test book repositories.
        :type fx_kit: ProcessingKit
        :param manual: Whether the recipe already contains a complete type.
        :type manual: bool
        """
        _, book_id = await fx_kit.seed_book()
        params: MetadataMap = {TypeParam.BOOK_DPI: BASE_DPI, TypeParam.LINE_HEIGHT: BASE_PITCH} if manual else {}

        plugin = TextSizeBook(TEXT_SIZE_KEY)

        fields = await fx_kit.databases.open(book_id).read(
            lambda repos: plugin.from_book(BookContent(repos), Stage.GEOMETRY, params, {})
        )

        assert fields == {}

    async def test_a_height_set_by_hand_takes_the_resolution_of_the_book(self, fx_kit: ProcessingKit) -> None:
        """Verify the median resolution of the scans reaches a step whose letter height is set by hand.

        The scan at twice the resolution is then brought to the letter by half, as it is when no height is set.

        :param fx_kit: Test book repositories.
        :type fx_kit: ProcessingKit
        """
        _, book_id = await fx_kit.seed_book()
        params: MetadataMap = {TypeParam.LETTER_HEIGHT: HAND_LETTER_PX}
        fresh = {version.page_id: version for version in (scanned(factor, params) for factor in MIXED_SCALES)}
        plugin = TextSizeBook(TEXT_SIZE_KEY)

        fields = await fx_kit.databases.open(book_id).read(
            lambda repos: plugin.from_book(BookContent(repos), Stage.GEOMETRY, params, fresh)
        )

        target = TypeTarget(
            dpi=float(fields.get(TypeParam.BOOK_DPI, 0)),
            letters=HAND_LETTER_PX,
            pitch=0.0,
            limit=DEFAULT_MAX_SCALE_CHANGE,
        )
        assert fields == {TypeParam.BOOK_DPI.value: BASE_DPI}
        assert target.factor(source=BASE_DPI * DOUBLED, letters=HAND_LETTER_PX * DOUBLED, pitch=0.0, keep=False) == (
            1 / DOUBLED,
            None,
        )
