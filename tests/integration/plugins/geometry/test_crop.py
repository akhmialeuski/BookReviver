"""Tests for the geometry.crop processor, on pages drawn for the tests and on two public-domain book scans."""

import math
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import patch

import numpy as np
import pytest
from delayed_assert import assert_expectations, expect
from PIL import Image, ImageDraw

from bookreviver.domain.errors import ConflictError, InvalidParametersError
from bookreviver.domain.geometry import EditorKind, Rect, TransformKind
from bookreviver.domain.images import ColorMode
from bookreviver.domain.layout import BlockKind
from bookreviver.domain.processors import ProcessorScope
from bookreviver.domain.sides import SheetEdge
from bookreviver.domain.stages import ReviewReason, Stage
from bookreviver.domain.step_settings import Binarization, CropMethod
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.geometry.crop import Crop, CropParams, FrameSearch
from bookreviver.plugins.kit.heron import Block
from bookreviver.ports.processing import ProcessorSettings, StepInput
from tests.harness.images.runner import run_on
from tests.harness.images.samples import INK, LINE_PITCH_PX, PAPER, WORD_HEIGHT_PX, save, text_page
from tests.harness.images.scans import SCANS_DIR
from tests.harness.images.synthetic import SHEET_SIZE_PX, draw_sheet
from tests.harness.models import HERON_MISSING, HERON_MODEL, MODELS_DIR

if TYPE_CHECKING:
    from collections.abc import Callable

    from numpy.typing import NDArray

    from bookreviver.core.plugins import Processor
    from bookreviver.domain.metadata import MetadataMap

SCAN_ON_BINDING: Path = SCANS_DIR / 'book_scan_on_binding.jpg'
CLEAN_PAGE: Path = SCANS_DIR / 'book_clean_page.jpg'
PAGE_NAME: str = 'page.png'
HALF_NAME: str = 'half.png'
KEY_PATTERN: str = r'geometry\.crop'
METHOD: str = 'method'
MARGIN: str = 'margin_percent'
BINARIZATION: str = 'binarization'
SPECK: str = 'noise_min_area'
# Samples at or below this are ink, on every page of the tests
INK_LIMIT: int = 100
# The band along each side of a warped sheet that is left out of the count, since the background bleeds into it
EDGE_INSET_PX: int = 10
# The share of the ink of a page that the frame has to hold: all of it, and most of it for a scan with marks beside the text
ALL_INK: float = 0.999
MOST_INK: float = 0.97
# The pages drawn with a sheet on a dark background: the turns and the slants the task asks for
SHEETS: list[tuple[float, float]] = [(0.0, 0.0), (4.0, 0.03), (-5.0, 0.05), (5.0, 0.05)]
SHEET_CASE: tuple[str, str] = ('rotation', 'slant')
FRAME_TOLERANCE_PX: float = 2.0
# The sizes the lines are drawn at, as the pages of a book scanned and photographed are, and how far the pitch may be off
LINE_SCALES: tuple[float, ...] = (0.8, 1.0, 1.2)
LINE_TOLERANCE: float = 0.02
EDIT_FRAME: Rect = Rect(left=100, top=150, width=300, height=420)
HALF_SCALE: float = 0.5
# The page drawn with the borders of a scan: its size, the tones of the paper, of the text and of the borders, and where
# the text, the header and the borders lie
EDGE_PAGE_PX: tuple[int, int] = (600, 1000)
EDGE_PAPER: int = 235
EDGE_TEXT: int = 25
EDGE_BORDER: int = 70
TEXT_LEFT_PX: int = 80
TEXT_RIGHT_PX: int = 520
TEXT_TOP_PX: int = 140
TEXT_PITCH_PX: int = 36
TEXT_LINES: int = 22
GLYPH_HEIGHT_PX: int = 14
HEADER_TOP_PX: int = 50
STRIP_WIDTH_PX: int = 25
BAND_WIDTH_PX: int = 10
SPECKS_LEFT_PX: int = 575
SPECKS_WIDTH_PX: int = 6
SPECK_HEIGHT_PX: int = 10
SPECK_PITCH_PX: int = 16
WORD_WIDTHS_PX: tuple[int, ...] = (30, 52, 41, 75, 36, 63)
WORD_GAP_PX: int = 10
FRAME_SLACK_PX: float = 5.0
ALL_SIDES: frozenset[SheetEdge] = frozenset(SheetEdge)
NO_SIDES: frozenset[SheetEdge] = frozenset[SheetEdge]()
# A page of body text with a stain beside it, as the Layout stage gives its regions
BODY_BOX = Rect(left=150, top=100, width=500, height=700)
SIDE_STAIN = Rect(left=45, top=400, width=18, height=18)
LAYOUT_SCAN = (800, 900)
LAYOUT_DETECT = 'bookreviver.plugins.geometry.crop.detect'
HEADER = (350, 30, 420, 48)
FOOTNOTE = (160, 835, 550, 848)
# A stroke of a pen that starts on the first word of a line of the body, loops out into the left margin and ends short
# of the edge of the page, as a reader marks a number they corrected
STROKE_POINTS: tuple[tuple[int, int], ...] = ((158, 407), (100, 420), (40, 470), (60, 520), (3, 560))
STROKE_WIDTH_PX: int = 2
# A cross a reader drew in the left margin beside the body, taller than a speck and as tall as two lines
PENCIL_CROSS = Rect(left=50, top=300, width=40, height=48)
PENCIL_WIDTH_PX: int = 1
# A tick in the left margin broken where the pencil was light, and a line that leads from the gap of the tick down to
# the first word of a line of the body, as a reader marks the line they comment on
BROKEN_TICK: tuple[tuple[tuple[int, int], ...], ...] = (((60, 300), (70, 324)), ((94, 300), (84, 324)))
TICK_LEADER: tuple[tuple[int, int], ...] = ((77, 323), (77, 380), (110, 405), (158, 410))
# How many glyphs a word printed in a margin has
WORD_GLYPHS: int = 3
# A note printed in the left margin, two words one under the other
MARGIN_NOTE: tuple[Rect, ...] = (
    Rect(left=60, top=300, width=60, height=12),
    Rect(left=60, top=328, width=60, height=12),
)


def ink_count(path: Path, inset: int = 0, frame: Rect | None = None) -> int:
    """Count the pixels of ink in an image.

    :param path: Image to read.
    :type path: Path
    :param inset: Width in pixels of the band along each side that is left out, where a warped sheet has the dark fringe
                  of the background that it was laid on.
    :type inset: int
    :param frame: The part of the image to count in, or None for all of it.
    :type frame: Rect | None
    :returns: The number of pixels at or below the limit of the ink.
    :rtype: int
    """
    with Image.open(path) as image:
        samples = np.asarray(image.convert('L'))
    inside = samples[inset : samples.shape[0] - inset, inset : samples.shape[1] - inset]
    if frame is not None:
        inside = samples[
            max(0, math.floor(frame.top)) : math.ceil(frame.top + frame.height),
            max(0, math.floor(frame.left)) : math.ceil(frame.left + frame.width),
        ]
    return int((inside <= INK_LIMIT).sum())


def pixels_of(path: Path) -> np.ndarray:
    """Read the samples of an image as they are stored.

    :param path: Image to read.
    :type path: Path
    :returns: The samples, one plane for a gray image.
    :rtype: np.ndarray
    """
    with Image.open(path) as image:
        return np.asarray(image)


def upright_sheet(perspective: Processor, workdir: Path, rotation: float, slant: float) -> Path:
    """Draw a sheet on a dark background and warp it upright with the perspective step.

    :param perspective: The perspective processor.
    :type perspective: Processor
    :param workdir: Directory the files are written into.
    :type workdir: Path
    :param rotation: Angle in degrees the drawn sheet is turned by.
    :type rotation: float
    :param slant: How much narrower the top of the drawn sheet is than its bottom.
    :type slant: float
    :returns: The path of the warped page.
    :rtype: Path
    """
    scan = save(draw_sheet(rotation_deg=rotation, perspective=slant).image, workdir / 'scan.png')
    warped = workdir / 'warped'
    warped.mkdir()
    output = run_on(perspective, scan, warped)
    assert output.image is not None
    return output.image


def edge_page(*, text_right: int = TEXT_RIGHT_PX, borders: bool = True) -> NDArray[np.uint8]:
    """Draw a page of lines of words under a header, with the dark strip, the shadow and the specks of a scan.

    The words are blocks one glyph high. The header is two dashes round a digit. The strip is a solid column along the
    whole left side, the shadow a solid band along the right side with a column of specks short of it.

    :param text_right: Column where the lines of text end, where a line that is longer is cut by the edge of the page.
    :type text_right: int
    :param borders: Whether the strip, the shadow and the specks are drawn.
    :type borders: bool
    :returns: The gray samples of the page.
    :rtype: NDArray[np.uint8]
    """
    width, height = EDGE_PAGE_PX
    page = np.full((height, width), EDGE_PAPER, dtype=np.uint8)
    for line in range(TEXT_LINES):
        top, left, word = TEXT_TOP_PX + line * TEXT_PITCH_PX, TEXT_LEFT_PX, line
        while left < text_right:
            right = min(left + WORD_WIDTHS_PX[word % len(WORD_WIDTHS_PX)], text_right)
            page[top : top + GLYPH_HEIGHT_PX, left:right] = EDGE_TEXT
            left, word = right + WORD_GAP_PX, word + 1
    header = HEADER_TOP_PX
    page[header + 5 : header + 9, 220:260] = EDGE_TEXT
    page[header : header + GLYPH_HEIGHT_PX, 290:302] = EDGE_TEXT
    page[header + 5 : header + 9, 340:380] = EDGE_TEXT
    if borders:
        page[:, :STRIP_WIDTH_PX] = EDGE_BORDER
        page[:, width - BAND_WIDTH_PX :] = EDGE_BORDER
        for top in range(0, height, SPECK_PITCH_PX):
            page[top : top + SPECK_HEIGHT_PX, SPECKS_LEFT_PX : SPECKS_LEFT_PX + SPECKS_WIDTH_PX] = EDGE_BORDER
    return page


def text_box() -> tuple[int, int, int, int]:
    """Give the box of the text and the header of the page that ``edge_page`` draws.

    :returns: Left, top, right and bottom in pixels.
    :rtype: tuple[int, int, int, int]
    """
    bottom = TEXT_TOP_PX + (TEXT_LINES - 1) * TEXT_PITCH_PX + GLYPH_HEIGHT_PX
    return TEXT_LEFT_PX, HEADER_TOP_PX, TEXT_RIGHT_PX, bottom


@pytest.fixture
def fx_frame_search() -> Callable[..., FrameSearch]:
    """Offer a builder of the search of the content frame.

    :returns: A function that builds a ``FrameSearch`` with the default parameters of the step, from the samples of a
              page and the sides of the sheet that lie on the edge of the scan.
    :rtype: Callable[..., FrameSearch]
    """

    def build(image: NDArray[np.uint8], cut_edges: frozenset[SheetEdge]) -> FrameSearch:
        """Build a search of the frame.

        :param image: The samples of the page.
        :type image: NDArray[np.uint8]
        :param cut_edges: Sides of the sheet that lie on the edge of the scan.
        :type cut_edges: frozenset[SheetEdge]
        :returns: The search.
        :rtype: FrameSearch
        """
        return FrameSearch(image, CropParams(), cut_edges)

    return build


def draw_word(pen: ImageDraw.ImageDraw, box: Rect) -> None:
    """Draw a short word of separate glyphs that fills a box, as a word printed in a margin is.

    :param pen: The pen of the page.
    :type pen: ImageDraw.ImageDraw
    :param box: Where the word lies.
    :type box: Rect
    """
    pitch = box.width / (2 * WORD_GLYPHS - 1)
    for glyph in range(WORD_GLYPHS):
        left = box.left + 2 * glyph * pitch
        pen.rectangle((left, box.top, left + pitch - 1, box.top + box.height - 1), fill=INK)


def body_page() -> tuple[Image.Image, ImageDraw.ImageDraw]:
    """Draw lines of separate words in the body box of a page of the size of the layout scans.

    :returns: The page and the pen that drew it, for the marks a test adds.
    :rtype: tuple[Image.Image, ImageDraw.ImageDraw]
    """
    page = Image.new('L', LAYOUT_SCAN, PAPER)
    pen = ImageDraw.Draw(page)
    right = BODY_BOX.left + BODY_BOX.width
    for line, top in enumerate(range(int(BODY_BOX.top), int(BODY_BOX.top + BODY_BOX.height), LINE_PITCH_PX)):
        left, word = BODY_BOX.left, line
        while left < right:
            end = min(left + WORD_WIDTHS_PX[word % len(WORD_WIDTHS_PX)], right)
            pen.rectangle((left, top, end, top + WORD_HEIGHT_PX), fill=INK)
            left, word = end + WORD_GAP_PX, word + 1
    return page, pen


def box_of(frame: Rect) -> tuple[float, float, float, float]:
    """Give the left, top, right and bottom of a frame.

    :param frame: The frame.
    :type frame: Rect
    :returns: The four sides.
    :rtype: tuple[float, float, float, float]
    """
    return frame.left, frame.top, frame.left + frame.width, frame.top + frame.height


class TestFrameSearchOnTheEdgesOfAScan:
    """Tests for the frame that FrameSearch finds on a page with the borders and the shadows of a scan."""

    @pytest.mark.parametrize('cut_edges', [ALL_SIDES, NO_SIDES], ids=['every-side-cut', 'no-side-cut'])
    def test_the_frame_holds_the_text_and_the_header_and_not_the_borders(
        self, fx_frame_search: Callable[..., FrameSearch], cut_edges: frozenset[SheetEdge]
    ) -> None:
        """Verify the strip, the shadow and the specks along the sides give no ink to the frame, cut sides or not.

        :param fx_frame_search: The builder of the search under test.
        :type fx_frame_search: Callable[..., FrameSearch]
        :param cut_edges: Sides of the sheet that lie on the edge of the scan.
        :type cut_edges: frozenset[SheetEdge]
        """
        found = fx_frame_search(edge_page(), cut_edges).find()
        assert found is not None
        for side, truth in zip(box_of(found.rect), text_box(), strict=True):
            expect(side == pytest.approx(truth, abs=FRAME_SLACK_PX))
        assert_expectations()

    def test_the_borders_are_cleaned_where_every_side_is_cut_as_where_none_is(
        self, fx_frame_search: Callable[..., FrameSearch]
    ) -> None:
        """Verify a page of a sheet that fills the scan gets the frame of the page that has no cut side.

        :param fx_frame_search: The builder of the search under test.
        :type fx_frame_search: Callable[..., FrameSearch]
        """
        cut = fx_frame_search(edge_page(), ALL_SIDES).find()
        uncut = fx_frame_search(edge_page(), NO_SIDES).find()
        assert cut is not None
        assert uncut is not None
        assert cut.rect == uncut.rect

    def test_text_that_the_scanner_cut_at_a_side_keeps_the_frame_at_the_edge(
        self, fx_frame_search: Callable[..., FrameSearch]
    ) -> None:
        """Verify lines that run on to the right edge, a side that was cut, are kept, and the frame comes to the edge.

        :param fx_frame_search: The builder of the search under test.
        :type fx_frame_search: Callable[..., FrameSearch]
        """
        found = fx_frame_search(
            edge_page(text_right=EDGE_PAGE_PX[0], borders=False), frozenset({SheetEdge.RIGHT})
        ).find()
        assert found is not None
        expect(found.rect.left + found.rect.width == pytest.approx(EDGE_PAGE_PX[0], abs=FRAME_SLACK_PX))
        expect(found.rect.left == pytest.approx(TEXT_LEFT_PX, abs=FRAME_SLACK_PX))
        assert_expectations()

    def test_a_page_with_no_ink_has_no_frame(self, fx_frame_search: Callable[..., FrameSearch]) -> None:
        """Verify a blank page and one with a few specks of dust give no frame, with every side cut or none.

        :param fx_frame_search: The builder of the search under test.
        :type fx_frame_search: Callable[..., FrameSearch]
        """
        blank = np.full((EDGE_PAGE_PX[1], EDGE_PAGE_PX[0]), EDGE_PAPER, dtype=np.uint8)
        dusty = blank.copy()
        dusty[200:202, 100:102] = EDGE_TEXT
        dusty[700:702, 400:402] = EDGE_TEXT
        for page in (blank, dusty):
            for cut_edges in (ALL_SIDES, NO_SIDES):
                expect(fx_frame_search(page, cut_edges).find() is None)
        assert_expectations()


class TestCropOnTheEdgesOfAScan:
    """Tests for the Crop step on a page with the borders and the shadows of a scan."""

    @pytest.mark.parametrize('cut_edges', [ALL_SIDES, NO_SIDES], ids=['every-side-cut', 'no-side-cut'])
    def test_the_page_is_cut_to_the_text_and_the_header_and_is_not_marked(
        self, fx_crop: Processor, tmp_path: Path, cut_edges: frozenset[SheetEdge]
    ) -> None:
        """Verify the frame holds the text and the header, leaves the borders out, and raises no review on cut sides.

        :param fx_crop: The processor under test.
        :type fx_crop: Processor
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        :param cut_edges: Sides of the sheet that lie on the edge of the scan.
        :type cut_edges: frozenset[SheetEdge]
        """
        image = save(Image.fromarray(edge_page()), tmp_path / PAGE_NAME)
        edges = sorted(edge.value for edge in cut_edges)
        output = run_on(fx_crop, image, tmp_path, facts={VersionData.CUT_EDGES: edges})
        frame = Rect.from_data(output.data[VersionData.FRAME])
        for side, truth in zip(box_of(frame), text_box(), strict=True):
            expect(side == pytest.approx(truth, abs=FRAME_SLACK_PX))
        expect(output.review is None)
        assert_expectations()

    def test_text_cut_at_a_cut_side_raises_the_review_and_keeps_the_edge(
        self, fx_crop: Processor, tmp_path: Path
    ) -> None:
        """Verify text that runs on to a cut right side keeps the frame at the edge and marks the page for review.

        :param fx_crop: The processor under test.
        :type fx_crop: Processor
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        page = edge_page(text_right=EDGE_PAGE_PX[0], borders=False)
        image = save(Image.fromarray(page), tmp_path / PAGE_NAME)
        output = run_on(fx_crop, image, tmp_path, facts={VersionData.CUT_EDGES: [SheetEdge.RIGHT.value]})
        frame = Rect.from_data(output.data[VersionData.FRAME])
        expect(frame.left + frame.width == pytest.approx(EDGE_PAGE_PX[0], abs=FRAME_SLACK_PX))
        expect(output.review is ReviewReason.CUT_BY_EDGE)
        assert_expectations()

    def test_a_page_with_no_ink_but_the_borders_of_the_scan_is_left_as_it_is(
        self, fx_crop: Processor, tmp_path: Path
    ) -> None:
        """Verify a page of dust is left as it is and marked, with every side cut.

        :param fx_crop: The processor under test.
        :type fx_crop: Processor
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        page = np.full((EDGE_PAGE_PX[1], EDGE_PAGE_PX[0]), EDGE_PAPER, dtype=np.uint8)
        page[300:302, 200:202] = EDGE_TEXT
        image = save(Image.fromarray(page), tmp_path / PAGE_NAME)
        output = run_on(fx_crop, image, tmp_path, facts={VersionData.CUT_EDGES: [edge.value for edge in SheetEdge]})
        expect(output.data[VersionData.SKIPPED] is True)
        expect(VersionData.FRAME not in output.data)
        expect(output.review is ReviewReason.NOT_APPLIED)
        assert_expectations()


class TestCrop:
    """Tests for Crop."""

    @pytest.mark.parametrize(SHEET_CASE, SHEETS)
    def test_the_frame_holds_all_the_ink_of_the_page(
        self, fx_perspective: Processor, fx_crop: Processor, tmp_path: Path, rotation: float, slant: float
    ) -> None:
        """Verify no ink is left out: the frame of the page holds the ink of the whole page.

        :param fx_perspective: The perspective processor that straightens the drawn sheet.
        :type fx_perspective: Processor
        :param fx_crop: The processor under test.
        :type fx_crop: Processor
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        :param rotation: Angle in degrees the drawn sheet is turned by.
        :type rotation: float
        :param slant: How much narrower the top of the drawn sheet is than its bottom.
        :type slant: float
        """
        page = upright_sheet(fx_perspective, tmp_path, rotation, slant)
        output = run_on(fx_crop, page, tmp_path)
        frame = Rect.from_data(output.data[VersionData.FRAME])
        expect(ink_count(page, frame=frame) >= ALL_INK * ink_count(page, EDGE_INSET_PX))
        expect(output.review is None)
        expect(output.data[VersionData.SKIPPED] is False)
        expect(output.transform.kind is TransformKind.IDENTITY)
        assert_expectations()

    def test_the_frame_hugs_the_text_of_a_page(self, fx_crop: Processor, tmp_path: Path) -> None:
        """Verify the frame of a page of words is the box of the words, within a few pixels.

        :param fx_crop: The processor under test.
        :type fx_crop: Processor
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        page = text_page(*SHEET_SIZE_PX)
        output = run_on(fx_crop, save(page, tmp_path / PAGE_NAME), tmp_path)
        left, top, right, bottom = Image.eval(page, lambda value: PAPER - value).getbbox() or (0, 0, 0, 0)
        frame = Rect.from_data(output.data[VersionData.FRAME])
        expect(0 <= left - frame.left <= FRAME_TOLERANCE_PX * 4)
        expect(0 <= top - frame.top <= FRAME_TOLERANCE_PX * 4)
        expect(0 <= frame.left + frame.width - right <= FRAME_TOLERANCE_PX * 4)
        expect(0 <= frame.top + frame.height - bottom <= FRAME_TOLERANCE_PX * 4)
        assert_expectations()

    def test_the_page_is_handed_on_as_it_is_with_the_frame_recorded(self, fx_crop: Processor, tmp_path: Path) -> None:
        """Verify nothing is cut: the output is the image of the input, and the size of the page is its size.

        The frame is recorded in the pixels of the page, both as the frame and as the content frame the steps after it
        carry on.

        :param fx_crop: The processor under test.
        :type fx_crop: Processor
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        page = text_page(*SHEET_SIZE_PX)
        image = save(page, tmp_path / PAGE_NAME)
        output = run_on(fx_crop, image, tmp_path)
        assert output.image is not None
        frame = Rect.from_data(output.data[VersionData.FRAME])
        expect(output.image == image)
        expect(np.array_equal(pixels_of(output.image), np.asarray(page)))
        expect((output.data[VersionData.WIDTH_PX], output.data[VersionData.HEIGHT_PX]) == SHEET_SIZE_PX)
        expect(output.transform.kind is TransformKind.IDENTITY)
        expect(output.data[VersionData.CONTENT_FRAME] == output.data[VersionData.FRAME])
        expect(frame.left >= 0 and frame.top >= 0)
        expect(frame.left + frame.width <= page.width and frame.top + frame.height <= page.height)
        expect((frame.width, frame.height) != SHEET_SIZE_PX)
        assert_expectations()

    def test_a_bilevel_page_stays_bilevel_and_is_not_touched(self, fx_crop: Processor, tmp_path: Path) -> None:
        """Verify the samples of a black-and-white page are not changed, so no gray appears.

        :param fx_crop: The processor under test.
        :type fx_crop: Processor
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        page = text_page(*SHEET_SIZE_PX).convert('1').convert('L')
        image = save(page, tmp_path / PAGE_NAME)
        output = run_on(fx_crop, image, tmp_path)
        expect(output.image == image)
        expect(np.array_equal(pixels_of(image), np.asarray(page)))
        expect(output.color_mode is ColorMode.BILEVEL)
        assert_expectations()

    def test_a_blank_page_is_left_as_it_is(self, fx_crop: Processor, tmp_path: Path) -> None:
        """Verify a page with nothing on it, or with a few specks of dust, gives its own image and the review mark.

        :param fx_crop: The processor under test.
        :type fx_crop: Processor
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        blank = Image.new('L', (700, 900), PAPER)
        dusty = blank.copy()
        ImageDraw.Draw(dusty).point([(100, 200), (101, 200), (400, 700)], fill=0)
        for name, page in (('blank', blank), ('dusty', dusty)):
            image = save(page, tmp_path / f'{name}.png')
            output = run_on(fx_crop, image, tmp_path)
            expect(output.image == image)
            expect(output.transform.kind is TransformKind.IDENTITY)
            expect(output.data[VersionData.SKIPPED] is True)
            expect(VersionData.FRAME not in output.data)
            expect(output.review is ReviewReason.NOT_APPLIED)
        assert_expectations()

    def test_text_on_a_side_the_scanner_cut_is_kept_and_marked(self, fx_crop: Processor, tmp_path: Path) -> None:
        """Verify lines that touch a cut side count as text and mark the page, while on an uncut side they are an edge.

        :param fx_crop: The processor under test.
        :type fx_crop: Processor
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        page = Image.new('L', (700, 900), PAPER)
        draw = ImageDraw.Draw(page)
        for top in range(100, 800, 28):
            draw.rectangle((0, top, 500, top + 12), fill=0)
        image = save(page, tmp_path / PAGE_NAME)
        cut = run_on(fx_crop, image, tmp_path, facts={VersionData.CUT_EDGES: [SheetEdge.LEFT.value]})
        uncut = run_on(fx_crop, image, tmp_path, facts={VersionData.CUT_EDGES: []})
        expect(Rect.from_data(cut.data[VersionData.FRAME]).left <= FRAME_TOLERANCE_PX * 4)
        expect(cut.review is ReviewReason.CUT_BY_EDGE)
        expect(cut.data[VersionData.CUT_EDGES] == [SheetEdge.LEFT.value])
        expect(uncut.review is ReviewReason.NOT_APPLIED)
        assert_expectations()

    def test_rect_edit_replaces_the_search(self, fx_crop: Processor, tmp_path: Path) -> None:
        """Verify the frame of the user is used as it is, with full confidence, even on a page with nothing on it.

        :param fx_crop: The processor under test.
        :type fx_crop: Processor
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        image = save(Image.new('L', (600, 800), PAPER), tmp_path / PAGE_NAME)
        output = run_on(fx_crop, image, tmp_path, edit=EDIT_FRAME)
        expect(Rect.from_data(output.data[VersionData.FRAME]) == EDIT_FRAME)
        expect(output.data[VersionData.CONFIDENCE] == pytest.approx(1.0))
        expect(output.data[VersionData.SKIPPED] is False)
        expect(output.review is None)
        expect(output.image == image)
        expect(output.data[VersionData.WIDTH_PX] == 600)
        expect(Rect.from_data(output.data[VersionData.CONTENT_FRAME]) == EDIT_FRAME)
        assert_expectations()

    def test_the_adaptive_threshold_finds_the_same_frame_on_a_page_lit_unevenly(
        self, fx_crop: Processor, tmp_path: Path
    ) -> None:
        """Verify both ways of making the page black and white find the frame of text, though the light falls off.

        :param fx_crop: The processor under test.
        :type fx_crop: Processor
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        page = np.asarray(text_page(*SHEET_SIZE_PX), dtype=np.float64)
        fade = np.linspace(1.0, 0.55, page.shape[1])
        image = save(Image.fromarray((page * fade).astype(np.uint8)), tmp_path / PAGE_NAME)
        otsu = run_on(fx_crop, image, tmp_path, params={BINARIZATION: Binarization.OTSU})
        adaptive = run_on(fx_crop, image, tmp_path, params={BINARIZATION: Binarization.ADAPTIVE})
        found = Rect.from_data(adaptive.data[VersionData.FRAME])
        reference = Rect.from_data(otsu.data[VersionData.FRAME])
        expect(abs(found.left - reference.left) < 10)
        expect(abs(found.width - reference.width) < 10)
        expect(abs(found.height - reference.height) < 10)
        assert_expectations()

    def test_a_preview_reports_the_frame_in_the_pixels_of_the_full_image(
        self, fx_crop: Processor, tmp_path: Path
    ) -> None:
        """Verify a page at half size gives the frame of the full one, which is what the editor of a page draws.

        :param fx_crop: The processor under test.
        :type fx_crop: Processor
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        page = text_page(*SHEET_SIZE_PX)
        full = run_on(fx_crop, save(page, tmp_path / PAGE_NAME), tmp_path)
        half_page = page.resize((page.width // 2, page.height // 2), Image.Resampling.LANCZOS)
        half = run_on(fx_crop, save(half_page, tmp_path / HALF_NAME), tmp_path, scale=HALF_SCALE)
        found, truth = Rect.from_data(half.data[VersionData.FRAME]), Rect.from_data(full.data[VersionData.FRAME])
        expect(found.left == pytest.approx(truth.left, abs=6))
        expect(found.width == pytest.approx(truth.width, abs=8))
        expect(found.height == pytest.approx(truth.height, abs=8))
        expect(half.data[VersionData.SOURCE_WIDTH_PX] == page.width)
        expect(half.data[VersionData.SOURCE_HEIGHT_PX] == page.height)
        expect(half.data[VersionData.CONTENT_FRAME] == half.data[VersionData.FRAME])
        assert_expectations()

    def test_a_scan_on_a_binding_is_cut_inside_the_sheet_with_all_its_text(
        self, fx_perspective: Processor, fx_crop: Processor, tmp_path: Path
    ) -> None:
        """Verify a public-domain page, once its sheet is straightened, is framed inside the sheet with the text whole.

        :param fx_perspective: The perspective processor that straightens the scan.
        :type fx_perspective: Processor
        :param fx_crop: The processor under test.
        :type fx_crop: Processor
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        sheet = run_on(fx_perspective, SCAN_ON_BINDING, tmp_path)
        assert sheet.image is not None
        output = run_on(fx_crop, sheet.image, tmp_path, facts=sheet.data)
        frame = Rect.from_data(output.data[VersionData.FRAME])
        width, height = sheet.data[VersionData.WIDTH_PX], sheet.data[VersionData.HEIGHT_PX]
        expect(frame.left >= 0)
        expect(frame.top >= 0)
        expect(frame.left + frame.width <= width)
        expect(frame.top + frame.height <= height)
        expect(ink_count(sheet.image, frame=frame) >= MOST_INK * ink_count(sheet.image, EDGE_INSET_PX))
        assert_expectations()

    def test_a_clean_page_keeps_all_its_text(
        self, fx_perspective: Processor, fx_crop: Processor, tmp_path: Path
    ) -> None:
        """Verify a public-domain page with no background is framed with its text whole.

        :param fx_perspective: The perspective processor that finds the page to be its own sheet.
        :type fx_perspective: Processor
        :param fx_crop: The processor under test.
        :type fx_crop: Processor
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        sheet = run_on(fx_perspective, CLEAN_PAGE, tmp_path)
        assert sheet.image is not None
        output = run_on(fx_crop, sheet.image, tmp_path, facts=sheet.data)
        frame = Rect.from_data(output.data[VersionData.FRAME])
        expect(ink_count(sheet.image, frame=frame) >= MOST_INK * ink_count(sheet.image, EDGE_INSET_PX))
        expect(output.data[VersionData.SKIPPED] is False)
        assert_expectations()

    def test_a_missing_image_is_refused(self, fx_crop: Processor, tmp_path: Path) -> None:
        """Verify a step with no image says so.

        :param fx_crop: The processor under test.
        :type fx_crop: Processor
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        with pytest.raises(ConflictError, match=KEY_PATTERN):
            fx_crop.run(StepInput(image=None, params=fx_crop.validate_params({}), workdir=tmp_path))

    def test_a_file_that_is_no_image_is_refused(self, fx_crop: Processor, tmp_path: Path) -> None:
        """Verify a file OpenCV cannot read fails the step with a message, not with a crash.

        :param fx_crop: The processor under test.
        :type fx_crop: Processor
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        broken = tmp_path / 'broken.png'
        broken.write_bytes(b'not an image')
        with pytest.raises(ConflictError, match='cannot be read'):
            fx_crop.run(StepInput(image=broken, params=fx_crop.validate_params({}), workdir=tmp_path))

    @pytest.mark.parametrize(
        'raw',
        [{BINARIZATION: 'sauvola'}, {SPECK: -3}, {'margin': 5}],
        ids=['unknown-method', 'negative-speck', 'unknown'],
    )
    def test_parameters_that_do_not_fit_the_schema_are_rejected(self, fx_crop: Processor, raw: MetadataMap) -> None:
        """Reject a method it lacks, a negative speck, and a parameter it lacks.

        :param fx_crop: The processor under test.
        :type fx_crop: Processor
        :param raw: Parameters under test.
        :type raw: MetadataMap
        """
        with pytest.raises(InvalidParametersError, match=KEY_PATTERN):
            fx_crop.validate_params(raw)

    def test_defaults_are_filled_in_and_the_spec_names_the_stage_and_the_editor(self, fx_crop: Processor) -> None:
        """Verify what the interface reads: the defaults of the parameters, the stage, the scope and the editor.

        :param fx_crop: The processor under test.
        :type fx_crop: Processor
        """
        spec = fx_crop.spec
        expect(
            fx_crop.validate_params({})
            == {METHOD: CropMethod.INK_BLOCKS, BINARIZATION: Binarization.OTSU.value, SPECK: 4}
        )
        expect((spec.key, spec.stage, spec.scope) == ('geometry.crop', Stage.GEOMETRY, ProcessorScope.PAGE))
        expect(spec.editor is EditorKind.RECT)
        expect(spec.version == '8')
        assert_expectations()

    def test_parameters_stored_before_the_methods_existed_keep_the_blocks_of_ink(self, fx_crop: Processor) -> None:
        """Verify parameters that name no method are read as the blocks of ink, so an old recipe behaves as it did.

        :param fx_crop: The processor under test.
        :type fx_crop: Processor
        """
        checked = fx_crop.validate_params({})
        assert checked[METHOD] == CropMethod.INK_BLOCKS

    @pytest.mark.parametrize('margin', [0.0, 3.0, 80.0])
    def test_the_margin_a_recipe_saved_while_the_step_cut_is_left_out(self, fx_crop: Processor, margin: float) -> None:
        """Verify a stored recipe that holds the margin still runs, and the margin changes nothing, since nothing is cut.

        :param fx_crop: The processor under test.
        :type fx_crop: Processor
        :param margin: The margin the stored recipe holds, in percent.
        :type margin: float
        """
        assert fx_crop.validate_params({MARGIN: margin}) == fx_crop.validate_params({})


class TestCropLineHeight:
    """Tests for the line height Crop records, which the normalization of the book reads."""

    @pytest.mark.parametrize('scale', LINE_SCALES)
    def test_the_distance_between_the_lines_is_recorded_for_the_page(
        self, fx_crop: Processor, tmp_path: Path, scale: float
    ) -> None:
        """Verify the line height in the data is the pitch of the lines drawn, within 2 percent, at any scale of the page.

        :param fx_crop: The processor under test.
        :type fx_crop: Processor
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        :param scale: Size of the page over the size it was drawn at.
        :type scale: float
        """
        page = text_page(*SHEET_SIZE_PX)
        scaled = page.resize((round(page.width * scale), round(page.height * scale)), Image.Resampling.LANCZOS)
        output = run_on(fx_crop, save(scaled, tmp_path / PAGE_NAME), tmp_path)
        expect(output.data[VersionData.LINE_HEIGHT_PX] == pytest.approx(LINE_PITCH_PX * scale, rel=LINE_TOLERANCE))
        assert_expectations()

    def test_a_preview_reports_the_line_height_in_the_pixels_of_the_full_image(
        self, fx_crop: Processor, tmp_path: Path
    ) -> None:
        """Verify a page at half size gives the line height of the full page, as it gives the frame.

        :param fx_crop: The processor under test.
        :type fx_crop: Processor
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        page = text_page(*SHEET_SIZE_PX)
        half_page = page.resize((page.width // 2, page.height // 2), Image.Resampling.LANCZOS)
        half = run_on(fx_crop, save(half_page, tmp_path / HALF_NAME), tmp_path, scale=HALF_SCALE)
        expect(half.data[VersionData.LINE_HEIGHT_PX] == pytest.approx(LINE_PITCH_PX, rel=LINE_TOLERANCE))
        assert_expectations()

    def test_a_page_with_fewer_than_three_lines_has_no_line_height(self, fx_crop: Processor, tmp_path: Path) -> None:
        """Verify a frame too short to hold the ripple of lines of text leaves the line height out.

        :param fx_crop: The processor under test.
        :type fx_crop: Processor
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        page = Image.new('L', (600, 800), PAPER)
        ImageDraw.Draw(page).rectangle((100, 300, 500, 340), fill=0)
        output = run_on(fx_crop, save(page, tmp_path / PAGE_NAME), tmp_path)
        expect(VersionData.LINE_HEIGHT_PX not in output.data)
        expect(output.data[VersionData.SKIPPED] is False)
        assert_expectations()


class TestCropMarksInTheMargins:
    """Tests for the marks in a side margin that Crop leaves out of the frame by the ink alone."""

    def test_a_speck_beside_the_lines_is_left_out_and_marked(self, fx_crop: Processor, tmp_path: Path) -> None:
        """Verify a speck in the margin beside the body gives the frame of the clean page and asks for review.

        :param fx_crop: The processor under test.
        :type fx_crop: Processor
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        page, pen = body_page()
        clean = run_on(fx_crop, save(image=page, path=tmp_path / PAGE_NAME), tmp_path)
        pen.rectangle(SIDE_STAIN.pixel_bounds(*LAYOUT_SCAN), fill=INK)
        marked = run_on(fx_crop, save(image=page, path=tmp_path / PAGE_NAME), tmp_path)

        assert clean.review is None
        assert marked.data[VersionData.FRAME] == clean.data[VersionData.FRAME]
        assert marked.review == ReviewReason.LOW_CONFIDENCE

    def test_a_stroke_from_a_word_out_into_the_margin_is_left_out_and_marked(
        self, fx_crop: Processor, tmp_path: Path
    ) -> None:
        """Verify a pen stroke joined to a word of the body and running to the edge of the page does not widen the frame.

        :param fx_crop: The processor under test.
        :type fx_crop: Processor
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        page, pen = body_page()
        clean = run_on(fx_crop, save(image=page, path=tmp_path / PAGE_NAME), tmp_path)
        pen.line(STROKE_POINTS, fill=INK, width=STROKE_WIDTH_PX)
        marked = run_on(fx_crop, save(image=page, path=tmp_path / PAGE_NAME), tmp_path)

        frame = Rect.from_data(marked.data[VersionData.FRAME])
        expect(frame == Rect.from_data(clean.data[VersionData.FRAME]))
        expect(frame.left == pytest.approx(BODY_BOX.left, abs=FRAME_SLACK_PX))
        expect(marked.review == ReviewReason.LOW_CONFIDENCE)
        assert_expectations()

    def test_a_cross_drawn_in_the_margin_is_left_out_and_marked(self, fx_crop: Processor, tmp_path: Path) -> None:
        """Verify a thin cross taller than a speck, drawn beside the body, gives the frame of the clean page.

        :param fx_crop: The processor under test.
        :type fx_crop: Processor
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        page, pen = body_page()
        clean = run_on(fx_crop, save(image=page, path=tmp_path / PAGE_NAME), tmp_path)

        left, top = PENCIL_CROSS.left, PENCIL_CROSS.top
        right, bottom = left + PENCIL_CROSS.width, top + PENCIL_CROSS.height
        pen.line(((left, top), (right, bottom)), fill=INK, width=PENCIL_WIDTH_PX)
        pen.line(((left, bottom), (right, top)), fill=INK, width=PENCIL_WIDTH_PX)

        marked = run_on(fx_crop, save(image=page, path=tmp_path / PAGE_NAME), tmp_path)

        expect(marked.data[VersionData.FRAME] == clean.data[VersionData.FRAME])
        expect(marked.review == ReviewReason.LOW_CONFIDENCE)
        assert_expectations()

    def test_a_stroke_that_ends_inside_a_broken_mark_is_left_out_with_the_mark(
        self, fx_crop: Processor, tmp_path: Path
    ) -> None:
        """Verify a line led from a broken tick to a word is taken out, and the tick is measured without it.

        The closing joins the upper end of the line with the parts of the tick, so the marks are measured on the ink
        without the stroke, of which the blocks are smeared.

        :param fx_crop: The processor under test.
        :type fx_crop: Processor
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        page, pen = body_page()
        clean = run_on(fx_crop, save(image=page, path=tmp_path / PAGE_NAME), tmp_path)

        for arm in BROKEN_TICK:
            pen.line(arm, fill=INK, width=STROKE_WIDTH_PX)
        pen.line(TICK_LEADER, fill=INK, width=STROKE_WIDTH_PX)
        marked = run_on(fx_crop, save(image=page, path=tmp_path / PAGE_NAME), tmp_path)

        expect(marked.data[VersionData.FRAME] == clean.data[VersionData.FRAME])
        expect(marked.review == ReviewReason.LOW_CONFIDENCE)
        assert_expectations()

    def test_a_note_printed_in_the_margin_stays_in_the_frame(self, fx_crop: Processor, tmp_path: Path) -> None:
        """Verify words printed in the margin beside the body are text, which the frame holds without a review.

        :param fx_crop: The processor under test.
        :type fx_crop: Processor
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        page, pen = body_page()
        for word in MARGIN_NOTE:
            draw_word(pen, word)
        result = run_on(fx_crop, save(image=page, path=tmp_path / PAGE_NAME), tmp_path)

        frame = Rect.from_data(result.data[VersionData.FRAME])
        expect(frame.left <= min(word.left for word in MARGIN_NOTE))
        expect(result.review is None)
        assert_expectations()


class TestCropByLayout:
    """Tests for Crop.run with the method that reads the regions of the Layout stage."""

    @pytest.mark.parametrize('separation', [-SIDE_STAIN.height / 2, 0.0, SIDE_STAIN.height])
    def test_layout_side_mark_at_paragraph_boundary(
        self, fx_crop: Processor, tmp_path: Path, separation: float
    ) -> None:
        """Distinguish continuous body coverage from an actual gap between detected paragraphs.

        The ink beside the paragraphs is a short printed word, which the ink alone keeps as text, so the layout decides.

        :param fx_crop: Content frame processor.
        :type fx_crop: Processor
        :param tmp_path: Directory for the generated scan.
        :type tmp_path: Path
        :param separation: Positive for a gap, negative for overlap.
        :type separation: float
        """
        page = Image.new('L', LAYOUT_SCAN, PAPER)
        pen = ImageDraw.Draw(page)
        for y in range(int(BODY_BOX.top), int(BODY_BOX.top + BODY_BOX.height), LINE_PITCH_PX):
            pen.rectangle((BODY_BOX.left, y, BODY_BOX.left + BODY_BOX.width, y + WORD_HEIGHT_PX), fill=INK)
        draw_word(pen, SIDE_STAIN)

        scan = save(image=page, path=tmp_path / PAGE_NAME)

        middle = SIDE_STAIN.top + SIDE_STAIN.height / 2
        start = middle + separation / 2
        upper = Rect(
            left=BODY_BOX.left, top=BODY_BOX.top, width=BODY_BOX.width, height=middle - separation / 2 - BODY_BOX.top
        )
        lower = Rect(left=BODY_BOX.left, top=start, width=BODY_BOX.width, height=BODY_BOX.top + BODY_BOX.height - start)
        regions = [Block(BlockKind.LIST_ITEM, lower, None), Block(BlockKind.TEXT, upper, None)]

        with patch(LAYOUT_DETECT, return_value=regions):
            result = run_on(fx_crop, scan, tmp_path, {METHOD: CropMethod.LAYOUT})

        frame = Rect.from_data(result.data[VersionData.FRAME])
        if separation > 0:
            assert frame.left <= SIDE_STAIN.left
        else:
            assert SIDE_STAIN.left + SIDE_STAIN.width < frame.left <= BODY_BOX.left
            assert result.review == ReviewReason.LOW_CONFIDENCE

    def test_a_lone_speck_in_a_gap_between_paragraphs_is_left_out_by_the_ink(
        self, fx_crop: Processor, tmp_path: Path
    ) -> None:
        """Verify a speck that no region covers is a mark of the ink even where the layout leaves a gap round it.

        :param fx_crop: Content frame processor.
        :type fx_crop: Processor
        :param tmp_path: Directory for the generated scan.
        :type tmp_path: Path
        """
        page, pen = body_page()
        pen.rectangle(SIDE_STAIN.pixel_bounds(*LAYOUT_SCAN), fill=INK)
        scan = save(image=page, path=tmp_path / PAGE_NAME)

        upper = Rect(
            left=BODY_BOX.left, top=BODY_BOX.top, width=BODY_BOX.width, height=SIDE_STAIN.top - 1 - BODY_BOX.top
        )
        start = SIDE_STAIN.top + SIDE_STAIN.height + 1
        lower = Rect(left=BODY_BOX.left, top=start, width=BODY_BOX.width, height=BODY_BOX.top + BODY_BOX.height - start)
        regions = [Block(BlockKind.TEXT, upper, None), Block(BlockKind.TEXT, lower, None)]

        with patch(LAYOUT_DETECT, return_value=regions):
            result = run_on(fx_crop, scan, tmp_path, {METHOD: CropMethod.LAYOUT})

        frame = Rect.from_data(result.data[VersionData.FRAME])
        expect(SIDE_STAIN.left + SIDE_STAIN.width < frame.left <= BODY_BOX.left)
        expect(result.review == ReviewReason.LOW_CONFIDENCE)
        assert_expectations()

    def test_layout_checks_side_ink_without_clipping_the_print(self, fx_crop: Processor, tmp_path: Path) -> None:
        """Check the actual morphology and the layout decision independently of model installation.

        :param fx_crop: Processor under test.
        :type fx_crop: Processor
        :param tmp_path: Directory for the generated scan.
        :type tmp_path: Path
        """
        page = Image.new('L', LAYOUT_SCAN, PAPER)
        pen = ImageDraw.Draw(page)
        for top in range(int(BODY_BOX.top), int(BODY_BOX.top + BODY_BOX.height), LINE_PITCH_PX):
            pen.rectangle((BODY_BOX.left, top, BODY_BOX.left + BODY_BOX.width, top + WORD_HEIGHT_PX), fill=INK)
        for bounds in (HEADER, FOOTNOTE, SIDE_STAIN.pixel_bounds(*LAYOUT_SCAN)):
            pen.rectangle(bounds, fill=INK)

        scan = save(image=page, path=tmp_path / PAGE_NAME)

        params = {METHOD: CropMethod.LAYOUT}
        body = Block(kind=BlockKind.TEXT, rect=BODY_BOX, score=None)
        note = Block(kind=BlockKind.CAPTION, rect=SIDE_STAIN, score=None)
        # A header or illustration aligned with a stain horizontally cannot vouch
        # for a component half a page below it.
        remote = Block(
            kind=BlockKind.PICTURE,
            rect=Rect(left=SIDE_STAIN.left, top=HEADER[1], width=SIDE_STAIN.width, height=SIDE_STAIN.height),
            score=None,
        )

        cases: tuple[list[Block], ...] = ([body], [body, note], [], [body, remote])

        with patch(LAYOUT_DETECT, side_effect=cases) as detector:
            results = [run_on(fx_crop, scan, tmp_path, params) for _ in cases]
            run_on(fx_crop, scan, tmp_path, params, edit=BODY_BOX)
            assert detector.call_count == len(results)

        # With no region at all the ink decides alone, and a lone stain beside the lines is a mark it drops
        assert [result.review for result in results] == [
            ReviewReason.LOW_CONFIDENCE,
            None,
            ReviewReason.LOW_CONFIDENCE,
            ReviewReason.LOW_CONFIDENCE,
        ]

        cleaned, protected, unvouched, disjoint = (Rect.from_data(result.data[VersionData.FRAME]) for result in results)
        assert disjoint == cleaned
        assert unvouched == cleaned
        assert SIDE_STAIN.left + SIDE_STAIN.width < cleaned.left <= BODY_BOX.left
        assert cleaned.top <= HEADER[1]
        assert cleaned.top + cleaned.height >= FOOTNOTE[-1]

        assert protected.left <= SIDE_STAIN.left

    @pytest.mark.parametrize('side', [SheetEdge.LEFT, SheetEdge.RIGHT])
    @pytest.mark.parametrize('binarization', [Binarization.OTSU, Binarization.ADAPTIVE])
    def test_a_stain_joined_by_closing_does_not_move_the_frame(
        self, fx_crop: Processor, tmp_path: Path, side: SheetEdge, binarization: Binarization
    ) -> None:
        """Compare the frame before and after a mark across a white gutter narrower than the closing kernel.

        :param fx_crop: Content frame processor.
        :type fx_crop: Processor
        :param tmp_path: Directory for the generated scans.
        :type tmp_path: Path
        :param side: Edge carrying a stain.
        :type side: SheetEdge
        :param binarization: Method used to segment the ink.
        :type binarization: Binarization
        """
        page = Image.new('L', LAYOUT_SCAN, PAPER)
        pen = ImageDraw.Draw(page)
        right = BODY_BOX.left + BODY_BOX.width
        for top in range(int(BODY_BOX.top), int(BODY_BOX.top + BODY_BOX.height), LINE_PITCH_PX):
            pen.rectangle((BODY_BOX.left, top, right, top + WORD_HEIGHT_PX), fill=INK)
        body = Block(kind=BlockKind.TEXT, rect=BODY_BOX, score=None)
        params = {METHOD: CropMethod.LAYOUT, BINARIZATION: binarization}
        gap = WORD_HEIGHT_PX // 2
        left = BODY_BOX.left - gap - SIDE_STAIN.width if side is SheetEdge.LEFT else right + gap
        stain = Rect(left=left, top=SIDE_STAIN.top, width=SIDE_STAIN.width, height=SIDE_STAIN.height)
        protected = Block(kind=BlockKind.PICTURE, rect=stain, score=None)
        with patch(LAYOUT_DETECT, side_effect=([body], [body], [body, protected])):
            clean = run_on(fx_crop, save(image=page, path=tmp_path / PAGE_NAME), tmp_path, params)
            pen.rectangle(stain.pixel_bounds(*LAYOUT_SCAN), fill=INK)
            scan = save(image=page, path=tmp_path / PAGE_NAME)
            marked = run_on(fx_crop, scan, tmp_path, params)
            picture = run_on(fx_crop, scan, tmp_path, params)
        assert marked.data[VersionData.FRAME] == clean.data[VersionData.FRAME]
        assert marked.review == ReviewReason.LOW_CONFIDENCE
        assert picture.data[VersionData.FRAME] != clean.data[VersionData.FRAME]
        assert picture.review is None

    @pytest.mark.skipif(not HERON_MODEL.is_file(), reason=HERON_MISSING)
    def test_a_stain_beside_real_type_leaves_the_placed_page_unchanged(
        self, fx_normalize: Processor, tmp_path: Path
    ) -> None:
        """Run Heron, Select content and Margins on the same scan with and without a simulated binding stain.

        :param fx_normalize: Margins processor.
        :type fx_normalize: Processor
        :param tmp_path: Output directory for the processed pages.
        :type tmp_path: Path
        """
        crop = Crop()
        crop.configure(ProcessorSettings(models_dir=MODELS_DIR))
        params = {METHOD: CropMethod.LAYOUT}
        # Fixture coordinates on book_clean_page.jpg. The dot is separated from the print by white
        # paper, but the horizontal closing used to group the words bridges that gap.
        binding_stain = (42, 697, 54, 709)
        with Image.open(CLEAN_PAGE) as scan:
            page = scan.convert('RGB')
        ImageDraw.Draw(page).ellipse(binding_stain, fill='black')
        marked = save(image=page, path=tmp_path / PAGE_NAME)
        placed = []
        for path in (CLEAN_PAGE, marked):
            selected = run_on(crop, path, tmp_path, params)
            assert selected.image == path
            result = run_on(fx_normalize, path, tmp_path, {}, facts=selected.data)
            assert result.image is not None
            with Image.open(result.image) as rendered:
                placed.append((selected.data[VersionData.FRAME], rendered.size, rendered.convert('RGB').tobytes()))
        assert placed[0] == placed[1]

    def test_a_stroke_outside_a_tight_layout_box_keeps_its_detached_dot(
        self, fx_crop: Processor, tmp_path: Path
    ) -> None:
        """A narrow detection must not clip an overhanging letter or its disconnected mark.

        :param fx_crop: Content frame processor.
        :type fx_crop: Processor
        :param tmp_path: Directory for the scan.
        :type tmp_path: Path
        """
        page = Image.new('L', LAYOUT_SCAN, PAPER)
        pen = ImageDraw.Draw(page)
        baseline = SIDE_STAIN.top
        overhang = BODY_BOX.left - WORD_HEIGHT_PX
        pen.rectangle((overhang, baseline, BODY_BOX.left + BODY_BOX.width, baseline + WORD_HEIGHT_PX), fill=INK)
        dot_top = baseline - WORD_HEIGHT_PX
        pen.rectangle((overhang, dot_top, BODY_BOX.left - 1, baseline - WORD_HEIGHT_PX // 2), fill=INK)
        scan = save(image=page, path=tmp_path / PAGE_NAME)
        with patch(LAYOUT_DETECT, return_value=[Block(kind=BlockKind.TEXT, rect=BODY_BOX, score=None)]):
            result = run_on(fx_crop, scan, tmp_path, {METHOD: CropMethod.LAYOUT})
        frame = Rect.from_data(result.data[VersionData.FRAME])
        assert frame.left <= overhang
        assert frame.top <= dot_top
        assert result.review is None
