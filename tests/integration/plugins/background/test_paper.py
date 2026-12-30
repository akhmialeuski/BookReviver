"""Tests for the background.paper processor, on a gray page of a dark square drawn on paper lit unevenly."""

from typing import TYPE_CHECKING

import numpy as np
import pytest
from attrs import evolve
from delayed_assert import assert_expectations, expect
from PIL import Image

from bookreviver.domain.errors import ConflictError
from bookreviver.domain.geometry import LayoutRegion, Point, Rect, Regions, Zone, ZoneMode
from bookreviver.domain.images import ColorMode
from bookreviver.domain.layout import BlockKind
from bookreviver.domain.margins import NormalizeParam
from bookreviver.domain.step_settings import BinarizationMethod, OutputMode, PaperParam, PaperSurface, VerticalAlign
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.background.paper import Paper
from bookreviver.plugins.cleanup.binarize import Binarize
from bookreviver.plugins.geometry.normalize import Normalize
from bookreviver.plugins.kit.cv_image import BLACK, WHITE
from bookreviver.plugins.kit.heron import Block
from bookreviver.plugins.layout.blocks import Layout
from bookreviver.ports.processing import FULL_SCALE, StepInput
from tests.harness.images.runner import run_on
from tests.harness.images.samples import framed_scan, save

if TYPE_CHECKING:
    from pathlib import Path

    from bookreviver.domain.metadata import MetadataMap

PAGE_SIZE_PX: tuple[int, int] = (200, 160)
# The paper is lit from the left, so its tone falls from the first column to the last
LIT_PAPER: int = 230
# A tone of a picture that is neither ink nor paper
MID_TONE: int = 120
SHADED_PAPER: int = 170
INK: int = 20
PICTURE: tuple[slice, slice] = (slice(40, 80), slice(40, 80))
FRAME: Rect = Rect(left=20, top=20, width=160, height=120)
SAMPLE_COLOUR: str = '#e0d0c0'
SAMPLE_BGR: tuple[int, int, int] = (0xC0, 0xD0, 0xE0)
BLOCKS: list[dict[str, object]] = [
    Block(BlockKind.TEXT, Rect(left=40, top=40, width=100, height=60), 1.0).to_data(FULL_SCALE)
]
# The one colour of a book whose paper the step brings a page to
BOOK_COLOUR: str = '#f0e0c8'
# The paper inside the frame of a page whose margins are white
MARGINED_PAPER: str = '#d0b090'
SPAN: str = 'span'
EDGE_INK: str = 'edge_ink'
CLEAR_MARGINS: str = 'clear_margins'
COLOUR: str = 'colour'
# A page with a picture at its left edge, in three colours, and a stroke of ink on the paper beside it
ARTWORK_PAPER: str = '#f7dda4'
ARTWORK_STROKE: str = '#59462a'
ARTWORK_COLOURS: tuple[str, ...] = ('black', 'white', '#fa1270')
ARTWORK_WIDTH: int = 90
ARTWORK_STROKE_BOX: tuple[int, int, int, int] = (90, 60, 95, 120)
ARTWORK_SPAN: int = 31
# A frame with fractional edges, and strokes that straddle its left and right edges
FRACTIONAL_FRAME: Rect = Rect(left=10.75, top=20, width=78.5, height=60)
STRADDLING_STROKES: tuple[tuple[int, int, int, int], ...] = ((9, 40, 12, 60), (88, 40, 91, 60))
KEPT_STROKES: tuple[tuple[int, int, int, int], ...] = ((10, 40, 12, 60), (88, 40, 90, 60))
FRACTIONAL_PAGE_SIZE: tuple[int, int] = (100, 100)
# A page with a printed header and footer outside the frame of its text, and a speck of dust the size of a rule
MARGIN_PAGE_SIZE: tuple[int, int] = (390, 524)
MARGIN_PAPER: str = '#EBD9BA'
EDGE_STROKE: str = '#715035'
EDGE_WIDTH: int = 6
TEXT_FRAME: Rect = Rect(left=46, top=86, width=300, height=360)
HEADER: LayoutRegion = LayoutRegion(kind=BlockKind.PAGE_HEADER, rect=Rect(left=52, top=24, width=210, height=38))
FOOTER: LayoutRegion = LayoutRegion(kind=BlockKind.PAGE_FOOTER, rect=Rect(left=166, top=462, width=60, height=42))
MARKS: tuple[Rect, ...] = (Rect(left=54, top=34, width=150, height=6), Rect(left=176, top=472, width=30, height=6))
DUST: Rect = Rect(left=10, top=30, width=6, height=6)
# A line engraving in the top margin of the page, outside the frame of its text, drawn as rules a few pixels apart
ENGRAVING: Rect = Rect(left=120, top=16, width=120, height=56)
ENGRAVING_PITCH: int = 4
GUTTER_FILLS: tuple[str, ...] = (MARGIN_PAPER, 'black', 'white')
PREVIEW_SCALE: float = 0.5
KEEP_MARGIN_TEXT: str = 'keep_margin_text'
MODE: str = 'mode'
# The parameters of Binarize that clean the same page after the paper
METHOD: str = 'method'
ILLUMINATION_SPAN: str = 'illumination_span'
SMOOTH: str = 'smooth'
# The parameter of Normalize that places a block shorter than its sheet
ALIGN_VERTICAL: str = 'align_vertical'


@pytest.fixture
def fx_page(tmp_path: Path) -> Path:
    """Draw a gray page whose paper darkens to the right, with a dark square in it.

    :param tmp_path: Temporary directory of the test.
    :type tmp_path: Path
    :returns: The path of the page.
    :rtype: Path
    """
    width, height = PAGE_SIZE_PX
    falloff = np.linspace(LIT_PAPER, SHADED_PAPER, width)
    page = np.repeat(falloff[None, :], height, axis=0).astype(np.uint8)
    page[PICTURE] = INK
    return save(Image.fromarray(page), tmp_path / 'page.png')


class TestPaper:
    """Tests for Paper.run."""

    def test_a_step_without_an_image_is_refused(self, tmp_path: Path) -> None:
        """Verify the step names its key when it is given no image.

        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        processor = Paper()
        with pytest.raises(ConflictError, match=processor.spec.key):
            processor.run(StepInput(image=None, params=processor.validate_params({}), workdir=tmp_path))

    def test_a_gray_page_gets_the_sample_paper_with_its_margins_cleared(self, fx_page: Path, tmp_path: Path) -> None:
        """Verify a gray page comes out in colour, its margins in the chosen paper and its frame and blocks carried on.

        :param fx_page: The page.
        :type fx_page: Path
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        output = run_on(
            Paper(),
            fx_page,
            tmp_path,
            {PaperParam.SURFACE: PaperSurface.SAMPLE, COLOUR: SAMPLE_COLOUR, CLEAR_MARGINS: True},
            facts={VersionData.CONTENT_FRAME: FRAME.to_data(), VersionData.BLOCKS: BLOCKS},
        )

        assert output.image is not None
        with Image.open(output.image) as image:
            samples = np.asarray(image.convert('RGB'))[:, :, ::-1]

        expect(output.color_mode is ColorMode.COLOR)
        expect(bool(np.all(samples[: FRAME.top] == SAMPLE_BGR)))
        expect(bool(np.all(samples[:, round(FRAME.left + FRAME.width) :] == SAMPLE_BGR)))
        expect(output.data[VersionData.CONTENT_FRAME] == FRAME.to_data())
        expect(output.data[VersionData.BLOCKS] == BLOCKS)
        assert_expectations()

    def test_a_drawn_picture_zone_keeps_the_pixels_of_the_scan(self, fx_page: Path, tmp_path: Path) -> None:
        """Verify a picture zone of the edit is kept as it was scanned and recorded among the regions of the page.

        :param fx_page: The page.
        :type fx_page: Path
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        rows, columns = PICTURE
        corners = ((columns.start, rows.start), (columns.stop, rows.start), (columns.stop, rows.stop))
        zone = Zone(
            mode=ZoneMode.ADD, points=(*(Point(x=x, y=y) for x, y in corners), Point(x=columns.start, y=rows.stop))
        )
        output = run_on(
            Paper(), fx_page, tmp_path, {PaperParam.SURFACE: PaperSurface.WHITE}, edit=Regions(zones=(zone,))
        )

        assert output.image is not None
        with Image.open(output.image) as image:
            samples = np.asarray(image.convert('L'))

        expect(int(samples[rows.start + 1, columns.start + 1]) == INK)
        expect(Regions.from_data(output.data[VersionData.PICTURE_REGIONS]).zones == (zone,))
        assert_expectations()

    def test_common_paper_excludes_artwork_and_retains_ink(self, tmp_path: Path) -> None:
        """A dark stroke survives both shading removal and a book-wide change of paper.

        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        image = np.full((80, 100, 3), (240, 220, 200), dtype=np.uint8)
        image[:, :50] //= 2
        image[10:40, 20:23] = 0
        image[15:55, 60:90] = [200, 20, 130]

        source = save(Image.fromarray(image), tmp_path / 'scan.png')

        picture = Zone(
            mode=ZoneMode.ADD, points=(Point(x=60, y=15), Point(x=89, y=15), Point(x=89, y=54), Point(x=60, y=54))
        )
        facts: MetadataMap = {VersionData.PICTURE_REGIONS: Regions(zones=(picture,)).to_data()}

        expected = np.full_like(image, (240, 224, 200))
        expected[10:40, 20:23] = 0
        expected[15:55, 60:90] = image[15:55, 60:90]

        output = run_on(
            Paper(),
            source,
            tmp_path,
            {PaperParam.SURFACE: PaperSurface.BOOK, PaperParam.BOOK_COLOUR: BOOK_COLOUR, SPAN: 7},
            facts=facts,
        )

        assert output.image is not None
        with Image.open(output.image) as page:
            np.testing.assert_array_equal(np.asarray(page), expected)

    def test_wide_white_margins_do_not_vote_for_paper_colour(self, tmp_path: Path) -> None:
        """Measure paper inside the text frame even when white padding covers most of the page.

        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        image = Image.new('RGB', (160, 220), 'white')
        image.paste(MARGINED_PAPER, (50, 50, 110, 170))
        source = save(image, tmp_path / 'wide.png')

        output = run_on(
            Paper(),
            source,
            tmp_path,
            {PaperParam.SURFACE: PaperSurface.BOOK},
            facts={VersionData.CONTENT_FRAME: Rect(left=50, top=50, width=60, height=120).to_data()},
        )

        assert output.data[VersionData.PAPER_SAMPLE] == MARGINED_PAPER

    @pytest.mark.parametrize('reverse', [False, True])
    @pytest.mark.parametrize('colour', [True, False])
    def test_monotone_gutter_shadow_reaches_the_sheet_edge(
        self, tmp_path: Path, *, reverse: bool, colour: bool
    ) -> None:
        """A monotone illumination ramp is exactly invariant under closing at either edge.

        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        :param reverse: Whether the shadow is on the right instead of the left.
        :type reverse: bool
        :param colour: Whether the page is in colour.
        :type colour: bool
        """
        gray = np.broadcast_to(np.arange(64, 240, dtype=np.uint8), (192, 176)).copy()
        gray[20:150, 45:48] = 0
        gray[40:160, 120:123] = 0
        if reverse:
            gray = np.fliplr(gray)

        samples = np.stack((gray, gray, gray // 2), axis=2) if colour else gray
        source = save(Image.fromarray(samples), tmp_path / 'gutter.png')
        expected = np.where(gray == 0, 0, 255).astype(np.uint8)

        paper = run_on(Paper(), source, tmp_path, {PaperParam.SURFACE: PaperSurface.WHITE, SPAN: 31})

        assert paper.image is not None
        with Image.open(paper.image) as restored:
            np.testing.assert_array_equal(np.asarray(restored), np.repeat(expected[:, :, None], 3, axis=2))

        cleaned = run_on(
            Binarize(), source, tmp_path, {METHOD: BinarizationMethod.OTSU, ILLUMINATION_SPAN: 31, SMOOTH: False}
        )

        assert cleaned.image is not None
        with Image.open(cleaned.image) as bw:
            np.testing.assert_array_equal(np.asarray(bw.convert('L')), expected)

    @pytest.mark.parametrize('surface', list(PaperSurface))
    @pytest.mark.parametrize('edge', [True, False])
    def test_artwork_cannot_change_surrounding_paper(
        self, tmp_path: Path, surface: PaperSurface, *, edge: bool
    ) -> None:
        """Compare the entire exposed paper as the artwork changes from black to white.

        :param tmp_path: Directory for files.
        :type tmp_path: Path
        :param surface: Target paper mode.
        :type surface: PaperSurface
        :param edge: Use finite-domain closing at the scan boundary.
        :type edge: bool
        """
        source = tmp_path / 'page.png'
        zone = Block(BlockKind.PICTURE, Rect(left=0, top=0, width=ARTWORK_WIDTH, height=PAGE_SIZE_PX[1]), None).zone()
        facts = {VersionData.PICTURE_REGIONS.value: Regions(zones=(zone,)).to_data()}
        params = {PaperParam.SURFACE: surface, SPAN: ARTWORK_SPAN, EDGE_INK: edge}

        results = []
        for colour in ARTWORK_COLOURS:
            scan = Image.new('RGB', PAGE_SIZE_PX, ARTWORK_PAPER)
            scan.paste(colour, (0, 0, ARTWORK_WIDTH, PAGE_SIZE_PX[1]))
            scan.paste(ARTWORK_STROKE, ARTWORK_STROKE_BOX)
            scan.save(source)

            output = run_on(Paper(), source, tmp_path, params, facts=facts)

            assert output.image is not None
            with Image.open(output.image) as page:
                pixels = np.asarray(page)
                np.testing.assert_array_equal(pixels[:, :ARTWORK_WIDTH], np.asarray(scan)[:, :ARTWORK_WIDTH])
                results.append(pixels[:, ARTWORK_WIDTH:])
                if surface in PaperSurface.measured():
                    assert output.data[VersionData.PAPER_SAMPLE] == ARTWORK_PAPER
                    np.testing.assert_array_equal(page, scan)

        for candidate in results[1:]:
            np.testing.assert_array_equal(candidate, results[0])

    def test_cleared_margins_keep_fractional_frame(self, tmp_path: Path) -> None:
        """Keep a stroke on both edges of a fractional manual frame.

        :param tmp_path: Directory for files.
        :type tmp_path: Path
        """
        source = tmp_path / 'fractional.png'
        scan = Image.new('RGB', FRACTIONAL_PAGE_SIZE, 'white')
        for stroke in STRADDLING_STROKES:
            scan.paste('black', stroke)
        scan.save(source)

        facts: MetadataMap = {VersionData.CONTENT_FRAME: FRACTIONAL_FRAME.to_data()}
        output = run_on(Paper(), source, tmp_path, {CLEAR_MARGINS: True}, facts=facts)

        assert output.image is not None
        expected = Image.new('RGB', scan.size, 'white')
        for stroke in KEPT_STROKES:
            expected.paste('black', stroke)
        with Image.open(output.image) as result:
            np.testing.assert_array_equal(result, expected)


class TestPlacedScan:
    """Tests for a scan placed on a larger sheet, whose paper is measured on the scan alone."""

    @pytest.mark.parametrize('scale', [1.0, 0.5])
    def test_short_page_tone(self, tmp_path: Path, scale: float) -> None:
        """Measure the original rather than the much larger text frame.

        :param tmp_path: Work directory.
        :type tmp_path: Path
        :param scale: Full size or preview.
        :type scale: float
        """
        source = tmp_path / 'short.png'
        colour = '#d0b090'
        width, height = 180, 120
        image = Image.new('RGB', (round(width * scale), round(height * scale)), colour)
        image.save(source)

        params = {
            NormalizeParam.PAGE_WIDTH: 390,
            NormalizeParam.PAGE_HEIGHT: 525,
            NormalizeParam.MARGIN_TOP: 0,
            NormalizeParam.MARGIN_BOTTOM: 0,
            NormalizeParam.MARGIN_OUTER: 0,
            NormalizeParam.MARGIN_INNER: 0,
            ALIGN_VERTICAL: VerticalAlign.CENTER,
        }
        facts: MetadataMap = {VersionData.CONTENT_FRAME: Rect(left=0, top=0, width=width, height=height).to_data()}
        placed = run_on(Normalize(), source, tmp_path, params, facts=facts, scale=scale)

        assert placed.image is not None
        extent = Rect.from_data(placed.data[VersionData.SCAN_FRAME]).scaled(scale)
        with Image.open(placed.image) as page:
            expected = Image.new('RGB', page.size, 'white')
            expected.paste(image, (round(extent.left), round(extent.top)))
            np.testing.assert_array_equal(page, expected)

        layout = run_on(
            Layout(), placed.image, tmp_path, edit=Regions(blocks=(), zones=()), facts=placed.data, scale=scale
        )
        assert layout.image is not None

        output = run_on(
            Paper(), layout.image, tmp_path, {PaperParam.SURFACE: PaperSurface.BOOK}, facts=layout.data, scale=scale
        )

        assert output.data[VersionData.PAPER_SAMPLE] == colour
        assert output.data[VersionData.CONTENT_FRAME] == placed.data[VersionData.CONTENT_FRAME]
        assert output.data[VersionData.SCAN_FRAME] == placed.data[VersionData.SCAN_FRAME]
        assert output.image is not None
        with Image.open(output.image) as corrected:
            np.testing.assert_array_equal(corrected, Image.new('RGB', corrected.size, colour))

    @pytest.mark.parametrize('surface', [PaperSurface.BOOK, PaperSurface.WHITE, PaperSurface.TEXTURE])
    def test_padding_cannot_change_edge_illumination(self, tmp_path: Path, surface: PaperSurface) -> None:
        """Placing a scan must leave the restored part identical to processing it alone.

        :param tmp_path: Work directory.
        :type tmp_path: Path
        :param surface: Illumination method.
        :type surface: PaperSurface
        """
        source = tmp_path / 'input.png'
        scan = Image.new('RGB', (100, 120), '#d0b090')
        scan.paste('#685848', (0, 0, 9, 120))
        scan.paste('black', (5, 60, 60, 62))
        scan.save(source)
        params = {PaperParam.SURFACE: surface, SPAN: 31}

        reference = run_on(Paper(), source, tmp_path, params)
        assert reference.image is not None
        with Image.open(reference.image) as image:
            restored = image.copy()

        sheet = Image.new('RGB', (200, 240), 'white')
        sheet.paste(scan, (50, 60))
        sheet.save(source)
        facts: MetadataMap = {
            VersionData.SCAN_FRAME: Rect(left=50, top=60, width=100, height=120).to_data(),
            VersionData.CONTENT_FRAME: Rect(left=20, top=20, width=160, height=200).to_data(),
        }

        output = run_on(Paper(), source, tmp_path, params, facts=facts)

        assert output.image is not None
        with Image.open(output.image) as page:
            np.testing.assert_array_equal(page.crop((50, 60, 150, 180)), restored)
            np.testing.assert_array_equal(page.crop((0, 0, 200, 20)), sheet.crop((0, 0, 200, 20)))

    @pytest.mark.parametrize('scale', [1.0, 0.5])
    def test_edge_strokes_survive_tight_crops(self, tmp_path: Path, scale: float) -> None:
        """Keep the four edges of a printed frame on a page placed within white padding.

        :param tmp_path: Work directory.
        :type tmp_path: Path
        :param scale: Full or preview scale.
        :type scale: float
        """
        source, facts, expected = framed_scan(tmp_path, scale)
        params: MetadataMap = {PaperParam.SURFACE: PaperSurface.WHITE, SPAN: 21, EDGE_INK: True}

        output = run_on(Paper(), source, tmp_path, params, facts=facts, scale=scale)

        assert output.image is not None
        with Image.open(output.image) as page:
            np.testing.assert_array_equal(page.convert('RGB'), expected)


class TestPaperPrintedMargins:
    """Tests for Paper.run with the margins round the text cleared and their print kept."""

    @pytest.mark.parametrize('scale', [FULL_SCALE, PREVIEW_SCALE])
    @pytest.mark.parametrize('keep', [True, False])
    @pytest.mark.parametrize('kind', [BlockKind.PAGE_FOOTER, BlockKind.PAGE_NUMBER])
    def test_printed_margins(self, tmp_path: Path, scale: float, kind: BlockKind, *, keep: bool) -> None:
        """Keep printed rules without admitting a same-size speck to the paper estimate.

        :param tmp_path: Files of the three processors.
        :type tmp_path: Path
        :param scale: Preview or full output.
        :type scale: float
        :param kind: Footer or a hand-labelled page number.
        :type kind: BlockKind
        :param keep: Retain explicitly classified print outside the content frame.
        :type keep: bool
        """
        source = tmp_path / 'margins.png'
        width, height = MARGIN_PAGE_SIZE
        scan = Image.new('RGB', (round(width * scale), round(height * scale)), MARGIN_PAPER)
        for mark in (*MARKS, DUST):
            scan.paste('black', mark.scaled(scale).pixel_bounds(*scan.size))
        scan.save(source)

        facts = {VersionData.CONTENT_FRAME.value: TEXT_FRAME.to_data()}
        edit = Regions(blocks=(HEADER, evolve(FOOTER, kind=kind)))
        layout = run_on(Layout(), source, tmp_path, facts=facts, edit=edit, scale=scale)

        params = {CLEAR_MARGINS: True, KEEP_MARGIN_TEXT: keep}
        paper = run_on(Paper(), source, tmp_path, params, facts=layout.data, scale=scale)
        assert paper.image is not None
        assert paper.data[VersionData.CONTENT_FRAME] == TEXT_FRAME.to_data()
        assert paper.data[VersionData.PAPER_SAMPLE] == MARGIN_PAPER.lower()

        binary = {METHOD: BinarizationMethod.SAUVOLA, MODE: OutputMode.MIXED, SMOOTH: True}
        result = run_on(Binarize(), paper.image, tmp_path, binary, facts=paper.data, scale=scale)
        assert result.image is not None
        with Image.open(result.image) as output:
            gray = output.convert('L')
            np.testing.assert_array_equal(gray.crop(DUST.scaled(scale).pixel_bounds(*scan.size)), WHITE)
            for mark in MARKS:
                patch = gray.crop(mark.scaled(scale).pixel_bounds(*scan.size))
                assert patch.getpixel((patch.width // 2, patch.height // 2)) == (BLACK if keep else WHITE)

    @pytest.mark.parametrize('surface', list(PaperSurface))
    @pytest.mark.parametrize('scale', [FULL_SCALE, PREVIEW_SCALE])
    def test_cleared_gutter_cannot_tint_print(self, tmp_path: Path, surface: PaperSurface, scale: float) -> None:
        """Vary discarded pixels at the text boundary and around a printed header.

        :param tmp_path: Temporary scan and processor output.
        :type tmp_path: Path
        :param surface: Paper rendering mode.
        :type surface: PaperSurface
        :param scale: Preview or full resolution.
        :type scale: float
        """
        source = tmp_path / 'gutter.png'
        size = round(MARGIN_PAGE_SIZE[0] * scale), round(MARGIN_PAGE_SIZE[1] * scale)
        frame = TEXT_FRAME.scaled(scale).pixel_bounds(*size)
        header = HEADER.rect.scaled(scale).pixel_bounds(*size)
        facts = {VersionData.CONTENT_FRAME.value: TEXT_FRAME.to_data(), VersionData.BLOCKS.value: [HEADER.to_data()]}
        params = {CLEAR_MARGINS: True, PaperParam.SURFACE: surface}

        reference = Image.new('RGB', size, MARGIN_PAPER)
        for left, top, _, bottom in (frame, header):
            stroke_width = round(EDGE_WIDTH * scale)
            reference.paste(EDGE_STROKE, (left, top, left + stroke_width, bottom))

        results = []
        for gutter in GUTTER_FILLS:
            scan = Image.new('RGB', size, gutter)
            for box in (frame, header):
                scan.paste(reference.crop(box), box)
            scan.save(source)

            output = run_on(Paper(), source, tmp_path, params, facts=facts, scale=scale)

            assert output.image is not None
            with Image.open(output.image) as page:
                if surface in PaperSurface.measured():
                    np.testing.assert_array_equal(page, reference)
                results.append(np.asarray(page))

        for result in results[1:]:
            np.testing.assert_array_equal(result, results[0])


class TestPaperAfterCleanup:
    """Tests for Paper.run on a page Cleanup made after Layout, which reads what Layout found through Cleanup."""

    def test_the_header_layout_marked_outside_the_frame_is_kept(self, tmp_path: Path) -> None:
        """Verify a printed header outside the frame of the text stays when Cleanup stands between Layout and Paper.

        :param tmp_path: Files of the three processors.
        :type tmp_path: Path
        """
        source = tmp_path / 'margins.png'
        scan = Image.new('RGB', MARGIN_PAGE_SIZE, MARGIN_PAPER)
        header = MARKS[0].pixel_bounds(*scan.size)
        scan.paste('black', header)
        scan.save(source)

        facts = {VersionData.CONTENT_FRAME.value: TEXT_FRAME.to_data()}
        layout = run_on(Layout(), source, tmp_path, facts=facts, edit=Regions(blocks=(HEADER,)))
        assert layout.image is not None

        cleanup = run_on(Binarize(), layout.image, tmp_path, facts=layout.data)
        assert cleanup.image is not None

        paper = run_on(
            Paper(), cleanup.image, tmp_path, {CLEAR_MARGINS: True, KEEP_MARGIN_TEXT: True}, facts=cleanup.data
        )
        assert paper.image is not None

        with Image.open(paper.image) as page:
            ink = page.convert('L').crop(header)
            assert ink.getpixel((ink.width // 2, ink.height // 2)) == BLACK

    def test_a_picture_of_a_gray_page_is_kept_as_cleanup_made_it(self, tmp_path: Path) -> None:
        """Verify the picture Layout found on a page Cleanup made gray is not evened as paper by Paper.

        :param tmp_path: Files of the three processors.
        :type tmp_path: Path
        """
        source = tmp_path / 'picture.png'
        scan = np.full((*PAGE_SIZE_PX[::-1], 3), LIT_PAPER, dtype=np.uint8)
        scan[PICTURE] = MID_TONE
        save(Image.fromarray(scan), source)

        rows, columns = PICTURE
        drawn = Rect(
            left=columns.start, top=rows.start, width=columns.stop - columns.start, height=rows.stop - rows.start
        )
        edit = Regions(blocks=(LayoutRegion(kind=BlockKind.PICTURE, rect=drawn),))
        layout = run_on(Layout(), source, tmp_path, edit=edit)
        assert layout.image is not None

        cleanup = run_on(Binarize(), layout.image, tmp_path, {MODE: OutputMode.GRAY.value}, facts=layout.data)
        assert cleanup.image is not None

        paper = run_on(Paper(), cleanup.image, tmp_path, facts=cleanup.data)
        assert paper.image is not None

        with Image.open(cleanup.image) as made, Image.open(paper.image) as page:
            np.testing.assert_array_equal(
                np.asarray(page.convert('L'))[PICTURE], np.asarray(made.convert('L'))[PICTURE]
            )

    def test_a_picture_in_the_margin_of_a_black_and_white_page_is_not_cleared(self, tmp_path: Path) -> None:
        """Verify the zone of a picture Layout found reaches Paper through a black and white Cleanup, which keeps it.

        Paper clears the margins and protects the pictures by their zones, so a page that lost them would be cleared
        of an engraving outside the frame of the text.

        :param tmp_path: Files of the three processors.
        :type tmp_path: Path
        """
        source = tmp_path / 'engraving.png'
        scan = Image.new('RGB', MARGIN_PAGE_SIZE, MARGIN_PAPER)
        left, top, right, bottom = ENGRAVING.pixel_bounds(*scan.size)
        for row in range(top, bottom, ENGRAVING_PITCH):
            scan.paste('black', (left, row, right, row + 1))
        scan.save(source)

        facts = {VersionData.CONTENT_FRAME.value: TEXT_FRAME.to_data()}
        edit = Regions(blocks=(LayoutRegion(kind=BlockKind.PICTURE, rect=ENGRAVING),))
        layout = run_on(Layout(), source, tmp_path, facts=facts, edit=edit)
        assert layout.image is not None

        cleanup = run_on(Binarize(), layout.image, tmp_path, {MODE: OutputMode.BW.value}, facts=layout.data)
        assert cleanup.image is not None

        paper = run_on(Paper(), cleanup.image, tmp_path, {CLEAR_MARGINS: True}, facts=cleanup.data)
        assert paper.image is not None

        with Image.open(cleanup.image) as made, Image.open(paper.image) as page:
            engraving = np.asarray(made.convert('L'))[top:bottom, left:right]
            kept = np.asarray(page.convert('L'))[top:bottom, left:right]
            expect(bool((engraving == BLACK).any()))
            expect(np.array_equal(kept, engraving))
        assert_expectations()
