"""Check the common type size and work area on the raster a reader receives."""

from typing import TYPE_CHECKING

import numpy as np
import pytest
from PIL import Image

from bookreviver.domain.geometry import Rect
from bookreviver.domain.margins import NormalizeParam
from bookreviver.domain.sides import PageSide
from bookreviver.domain.stages import ReviewReason
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.geometry.normalize_book import BlockMeasure, BookSize, PageSetting
from tests.harness.images.runner import run_on
from tests.harness.images.samples import INK, PAPER, save

if TYPE_CHECKING:
    from pathlib import Path

    from bookreviver.core.plugins import Processor
    from bookreviver.domain.metadata import MetadataMap
    from bookreviver.ports.processing import StepOutput

BOOK_DPI: int = 300
BODY_PX: int = 20
SHEET: tuple[int, int] = (600, 800)
FORMAT: dict[str, object] = {
    'page_width': SHEET[0],
    'page_height': SHEET[1],
    'book_dpi': BOOK_DPI,
    'letter_height': BODY_PX,
    'margin_top': 12.7,
    'margin_bottom': 12.7,
    'margin_inner': 12.7,
    'margin_outer': 6.35,
}
WORK_AREA = Rect(left=150, top=150, width=375, height=500)


def stems(height: int, spacing: int, lines: int) -> Image.Image:
    """Draw regularly spaced black stems at a known glyph height and line pitch.

    :param height: Stem height in pixels.
    :type height: int
    :param spacing: Distance between lines.
    :type spacing: int
    :param lines: Count of lines on the page.
    :type lines: int
    :returns: A tightly selected block.
    :rtype: Image.Image
    """
    samples = np.full(((lines - 1) * spacing + height, 15 * height), PAPER, dtype=np.uint8)
    for top in range(0, samples.shape[0], spacing):
        for left in range(0, samples.shape[1], height):
            samples[top : top + height, left : left + height // 4] = INK
    return Image.fromarray(samples)


def place(processor: Processor, path: Path, block: Image.Image, dpi: int, params: MetadataMap) -> StepOutput:
    """Run the real processor with the input frame of Select content.

    :param processor: Margins plugin.
    :type processor: Processor
    :param path: Working directory.
    :type path: Path
    :param block: Text of a test page.
    :type block: Image.Image
    :param dpi: Source resolution.
    :type dpi: int
    :param params: Page or book settings.
    :type params: MetadataMap
    :returns: Placed page and measurements.
    :rtype: StepOutput
    """
    frame = Rect(left=0, top=0, width=block.width, height=block.height)
    return run_on(
        processor=processor,
        image=save(image=block, path=path / 'input.png'),
        workdir=path,
        params=params,
        facts={VersionData.DPI: dpi, VersionData.CONTENT_FRAME: frame.to_data()},
        side=PageSide.RIGHT,
    )


class TestBookFormat:
    """Check full, short and blank pages, outliers and physical type exceptions."""

    @pytest.mark.parametrize(('dpi', 'height', 'pitch'), [(300, 20, 36), (600, 40, 96), (300, 16, 30), (300, 24, 48)])
    def test_body_size_is_independent_of_resolution_and_leading(
        self, fx_normalize: Processor, tmp_path: Path, dpi: int, height: int, pitch: int
    ) -> None:
        """Place the block, measure a printed stem, and check the common frame and resolution.

        :param fx_normalize: Processor under test.
        :type fx_normalize: Processor
        :param tmp_path: Work directory.
        :type tmp_path: Path
        :param dpi: Scan resolution.
        :type dpi: int
        :param height: Printed height in the scan.
        :type height: int
        :param pitch: Vertical spacing.
        :type pitch: int
        """
        block = stems(height=height, spacing=pitch, lines=5)
        result = place(processor=fx_normalize, path=tmp_path, block=block, dpi=dpi, params=FORMAT)
        assert result.image is not None
        with Image.open(result.image) as page:
            assert page.size == SHEET
            assert page.info['dpi'] == pytest.approx((BOOK_DPI, BOOK_DPI), abs=0.02)
            occupied = np.flatnonzero((np.asarray(page) < 128).any(axis=1))
        assert occupied[0] == WORK_AREA.top
        assert np.flatnonzero(np.diff(occupied) > 1)[0] + 1 == BODY_PX
        assert result.data[VersionData.DPI] == BOOK_DPI
        assert result.data[VersionData.CONTENT_FRAME] == WORK_AREA.to_data()
        assert result.review is None

    def test_short_and_blank_pages_keep_the_reserved_area(self, fx_normalize: Processor, tmp_path: Path) -> None:
        """Place one line and a blank scan and compare their reserved areas.

        :param fx_normalize: Processor under test.
        :type fx_normalize: Processor
        :param tmp_path: Work directory.
        :type tmp_path: Path
        """
        short = place(
            processor=fx_normalize,
            path=tmp_path,
            block=stems(height=20, spacing=40, lines=1),
            dpi=BOOK_DPI,
            params=FORMAT,
        )
        blank = run_on(
            processor=fx_normalize,
            image=save(image=Image.new('L', SHEET, PAPER), path=tmp_path / 'blank.png'),
            workdir=tmp_path,
            params=FORMAT,
        )
        assert short.data[VersionData.CONTENT_FRAME] == blank.data[VersionData.CONTENT_FRAME] == WORK_AREA.to_data()
        assert Rect.from_data(short.data[VersionData.FRAME]).height == BODY_PX
        assert blank.image is not None
        with Image.open(blank.image) as image:
            assert image.size == SHEET
            assert image.getextrema() == (PAPER, PAPER)

    def test_many_tiny_specks_do_not_outvote_the_ink_of_one_line(self, fx_normalize: Processor, tmp_path: Path) -> None:
        """Mix dust with one line and verify the measured ink height.

        :param fx_normalize: Processor under test.
        :type fx_normalize: Processor
        :param tmp_path: Work directory.
        :type tmp_path: Path
        """
        line = stems(height=BODY_PX, spacing=BODY_PX, lines=1)
        page = Image.new('L', (line.width, line.height * 2), PAPER)
        page.paste(line)
        for x in range(0, line.width, 3):
            page.putpixel((x, page.height - 1), INK)
        output = place(processor=fx_normalize, path=tmp_path, block=page, dpi=BOOK_DPI, params=FORMAT)
        assert output.data[VersionData.GLYPH_HEIGHT] == BODY_PX

    def test_special_chapter_only_converts_dpi(self, fx_normalize: Processor, tmp_path: Path) -> None:
        """Keep small type while converting 600 dpi to 300 dpi.

        :param fx_normalize: Processor under test.
        :type fx_normalize: Processor
        :param tmp_path: Work directory.
        :type tmp_path: Path
        """
        block = stems(height=32, spacing=60, lines=4)
        result = place(
            processor=fx_normalize, path=tmp_path, block=block, dpi=600, params={**FORMAT, 'keep_type': True}
        )
        assert result.data[VersionData.BLOCK_SCALE] == pytest.approx(0.5)
        assert result.data[VersionData.CONTENT_FRAME] == WORK_AREA.to_data()
        assert result.review is None

    def test_excess_height_is_contained_without_losing_first_or_last_line(
        self, fx_normalize: Processor, tmp_path: Path
    ) -> None:
        """Fit an oversized block and count all lines on the actual output.

        :param fx_normalize: Processor under test.
        :type fx_normalize: Processor
        :param tmp_path: Work directory.
        :type tmp_path: Path
        """
        count = 20
        block = stems(height=BODY_PX, spacing=40, lines=count)
        result = place(processor=fx_normalize, path=tmp_path, block=block, dpi=BOOK_DPI, params=FORMAT)
        assert result.review is ReviewReason.TEXT_SIZE
        assert result.image is not None
        with Image.open(result.image) as page:
            occupied = np.flatnonzero((np.asarray(page) < 128).any(axis=1))
        assert occupied[0] == WORK_AREA.top
        assert occupied[-1] == WORK_AREA.top + WORK_AREA.height - 1
        assert np.count_nonzero(np.diff(occupied) > 1) + 1 == count

    def test_a_block_shrunk_to_fit_records_the_resolution_it_is_painted_at(
        self, fx_normalize: Processor, tmp_path: Path
    ) -> None:
        """Fit an oversized block of a book with no resolution of its own and read the resolution of the page.

        :param fx_normalize: Processor under test.
        :type fx_normalize: Processor
        :param tmp_path: Work directory.
        :type tmp_path: Path
        """
        block = stems(height=BODY_PX, spacing=40, lines=20)
        params = {name: value for name, value in FORMAT.items() if name != 'book_dpi'}

        result = place(processor=fx_normalize, path=tmp_path, block=block, dpi=BOOK_DPI, params=params)

        scale = result.data[VersionData.BLOCK_SCALE]
        assert isinstance(scale, float)
        assert scale < 1
        assert result.data[VersionData.DPI] == pytest.approx(BOOK_DPI * scale)

    def test_measure_normalises_before_median_and_partial_run_holds_the_sheet(self) -> None:
        """Measure two resolutions, exclude special type, and keep the established sheet during a partial run."""
        measures = [
            BlockMeasure(width=300, height=500, line_height=36, dpi=300, letters=20),
            BlockMeasure(width=600, height=1000, line_height=96, dpi=600, letters=40),
            BlockMeasure(width=100, height=120, line_height=16, dpi=300, letters=9, keep_type=True),
        ]
        params = BookSize(measures=measures).by_the_book(current={})
        assert params[NormalizeParam.BOOK_DPI] == BOOK_DPI
        assert params[NormalizeParam.LETTER_HEIGHT] == BODY_PX
        assert params[NormalizeParam.LINE_HEIGHT] == 42
        held = PageSetting(line_height=42, width=600, height=800, dpi=300, letters=20)
        single = BookSize(measures=[BlockMeasure(width=1500, height=2000, line_height=96, dpi=600, letters=40)])
        repeated = single.by_the_book(current={}, held=held)
        assert repeated[NormalizeParam.PAGE_WIDTH] == SHEET[0]
        assert repeated[NormalizeParam.PAGE_HEIGHT] == SHEET[1]
        assert repeated[NormalizeParam.BOOK_DPI] == BOOK_DPI
