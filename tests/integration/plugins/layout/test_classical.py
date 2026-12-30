"""Tests for the classical method of ``layout.blocks``, which finds the blocks of a page with the analysis of Tesseract."""

from itertools import combinations
from typing import TYPE_CHECKING

import numpy as np
import pytest
from delayed_assert import assert_expectations, expect
from PIL import Image, ImageDraw

from bookreviver.domain.geometry import Rect
from bookreviver.domain.layout import BlockKind, LayoutMethod
from bookreviver.domain.step_settings import LayoutParam
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.kit.heron import OVERLAP, Block
from bookreviver.plugins.layout.blocks import Layout
from bookreviver.ports.processing import FULL_SCALE
from tests.harness.images.runner import run_on
from tests.harness.images.scans import SCANS_DIR

if TYPE_CHECKING:
    from pathlib import Path

CLEAN_PAGE: Path = SCANS_DIR / 'book_clean_page.jpg'
# A page whose paragraphs end in the middle of the page, one of them on a baseline the analysis fits high
BINDING_PAGE: Path = SCANS_DIR / 'book_scan_on_binding.jpg'
# The page numbers are read with trained data and have tests of their own, so the blocks are found here without them
CLASSICAL = {'method': LayoutMethod.CLASSICAL, LayoutParam.BOOK_PAGE_NUMBERS: False}
# The kinds of block that hold lines of a paragraph, which the analysis may name a table
LINES_OF_TEXT: frozenset[BlockKind] = frozenset({BlockKind.TEXT, BlockKind.TABLE})
# A preview is half the page, so the page itself is the reference page drawn at twice its size
PREVIEW: float = 0.5
ENLARGED: int = 2
# Where the reference page has its body and its footnote
BODY: tuple[int, int, int, int] = (61, 81, 579, 481)
NOTE: tuple[int, int, int, int] = (61, 858, 579, 948)
NOTE_TOP: int = 858
# A page of two columns above a picture across them, with a footnote at its foot
PAGE_SIZE: tuple[int, int] = (1240, 1300)
PAPER: int = 245
COLUMNS: tuple[tuple[int, int], ...] = ((60, 60), (660, 60))
NOTE_AT: tuple[int, int] = (60, 1150)
PICTURE: Rect = Rect(left=120, top=520, width=1000, height=360)
TONES: tuple[int, int] = (40, 120)
FIGURE: tuple[int, int, int, int] = (300, 40, 700, 320)
FIGURE_TONE: int = 10
# The middle of the page, between its columns
GUTTER: float = 620.0
# A page of the two columns with the footnote running across both of them directly below
ACROSS_SIZE: tuple[int, int] = (1240, 700)
ACROSS_WIDTH: int = 1118
ACROSS_AT: tuple[int, int] = (60, 480)

# A spread of an old book of headings, paragraphs and footnotes, whose right page gets a frame printed around it, a
# line of three pixels in the preview
SPREAD: Path = SCANS_DIR / 'spread_1880s.jpg'
FRAME_MARGIN: int = 40
FRAME_WIDTH: int = 6
FRAME_TONE: int = 0


def enlarged(image: Image.Image) -> Image.Image:
    """Draw a page at twice its size, as a scan at twice the resolution would give it.

    :param image: The page.
    :type image: Image.Image
    :returns: The page with every side doubled.
    :rtype: Image.Image
    """
    return image.resize((image.width * ENLARGED, image.height * ENLARGED), Image.Resampling.LANCZOS)


def columns_page() -> Image.Image:
    """Lay out two columns of the reference page above a picture across them, and its footnote at the foot.

    :returns: The page.
    :rtype: Image.Image
    """
    with Image.open(CLEAN_PAGE) as source:
        reference = source.convert('L')

    page = Image.new('L', PAGE_SIZE, PAPER)
    for place in COLUMNS:
        page.paste(reference.crop(BODY), place)

    tones = np.tile(np.linspace(*TONES, int(PICTURE.width), dtype=np.uint8), (int(PICTURE.height), 1))
    picture = Image.fromarray(tones)
    ImageDraw.Draw(picture).ellipse(FIGURE, fill=FIGURE_TONE)
    page.paste(picture, (int(PICTURE.left), int(PICTURE.top)))
    page.paste(reference.crop(NOTE), NOTE_AT)

    return enlarged(page)


def across_page() -> Image.Image:
    """Lay out two columns of the reference page and its footnote below them, its lines running across the gutter.

    :returns: The page.
    :rtype: Image.Image
    """
    with Image.open(CLEAN_PAGE) as source:
        reference = source.convert('L')

    page = Image.new('L', ACROSS_SIZE, PAPER)
    for place in COLUMNS:
        page.paste(reference.crop(BODY), place)

    note = reference.crop(NOTE)
    page.paste(note.resize((ACROSS_WIDTH, note.height), Image.Resampling.LANCZOS), ACROSS_AT)

    return enlarged(page)


def framed_page() -> Image.Image:
    """Draw a frame around the right page of the spread, as a book printed with a frame around its type area has.

    :returns: The page of several blocks inside the frame.
    :rtype: Image.Image
    """
    with Image.open(SPREAD) as source:
        spread = source.convert('L')

    page = enlarged(spread.crop((spread.width // 2, 0, spread.width, spread.height)))
    edges = (FRAME_MARGIN, FRAME_MARGIN, page.width - FRAME_MARGIN, page.height - FRAME_MARGIN)
    ImageDraw.Draw(page).rectangle(edges, outline=FRAME_TONE, width=FRAME_WIDTH)

    return page


def holds(outer: Rect, inner: Rect) -> bool:
    """Tell whether one block lies wholly inside another.

    :param outer: The block around.
    :type outer: Rect
    :param inner: The block inside.
    :type inner: Rect
    :returns: Whether every edge of the inner block lies within the outer one.
    :rtype: bool
    """
    return (
        outer.left <= inner.left
        and outer.top <= inner.top
        and inner.left + inner.width <= outer.left + outer.width
        and inner.top + inner.height <= outer.top + outer.height
    )


def shared(rect: Rect, other: Rect) -> float:
    """Give the share of their union two blocks have in common.

    :param rect: One block.
    :type rect: Rect
    :param other: The other block.
    :type other: Rect
    :returns: The area of their intersection over the area of their union.
    :rtype: float
    """
    width = min(rect.left + rect.width, other.left + other.width) - max(rect.left, other.left)
    height = min(rect.top + rect.height, other.top + other.height) - max(rect.top, other.top)
    common = max(width, 0) * max(height, 0)
    return common / (rect.width * rect.height + other.width * other.height - common)


def blocks_of(output_data: dict[str, object]) -> list[Block]:
    """Read the blocks a run recorded, in reading order.

    :param output_data: The data of the output of the run.
    :type output_data: dict[str, object]
    :returns: The blocks in the pixels of the full page.
    :rtype: list[Block]
    """
    records = output_data[VersionData.BLOCKS]
    assert isinstance(records, list)
    return [Block.from_data(record) for record in records]


def on_scale(page: Image.Image, scale: float, tmp_path: Path) -> list[Block]:
    """Run the classical method on the page, or on a preview of it.

    :param page: The full page.
    :type page: Image.Image
    :param scale: Ratio of the image the step reads to the full page.
    :type scale: float
    :param tmp_path: Directory the step writes into.
    :type tmp_path: Path
    :returns: The blocks the step recorded, in the pixels of the full page.
    :rtype: list[Block]
    """
    image = tmp_path / 'page.png'
    page.resize((round(page.width * scale), round(page.height * scale)), Image.Resampling.LANCZOS).save(image)

    return blocks_of(dict(run_on(Layout(), image, tmp_path, CLASSICAL, scale=scale).data))


@pytest.mark.parametrize('scale', [FULL_SCALE, PREVIEW], ids=['full-page', 'preview'])
class TestClassicalLayout:
    """Tests for Layout.run with the classical method."""

    def test_real_page_ends_with_its_footnote(self, tmp_path: Path, scale: float) -> None:
        """Find the body of the reference page and the footnote below it without a neural model.

        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        :param scale: Ratio of the image the step reads to the full page.
        :type scale: float
        """
        with Image.open(CLEAN_PAGE) as source:
            page = enlarged(source.convert('L'))

        found = on_scale(page, scale, tmp_path)

        kinds = [block.kind for block in found]
        first = kinds.index(BlockKind.FOOTNOTE)
        assert found[first].rect.top == pytest.approx(NOTE_TOP * ENLARGED, abs=ENLARGED * 4)
        assert set(kinds[first:]) == {BlockKind.FOOTNOTE}
        assert BlockKind.TEXT in kinds[:first]
        assert BlockKind.PICTURE not in kinds

    def test_columns_are_read_before_the_picture_below_them(self, tmp_path: Path, scale: float) -> None:
        """Read the left column, then the right one, then the picture across them, and the footnote last.

        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        :param scale: Ratio of the image the step reads to the full page.
        :type scale: float
        """
        found = on_scale(columns_page(), scale, tmp_path)

        kinds = [block.kind for block in found]
        assert kinds.count(BlockKind.PICTURE) == 1
        assert kinds[-1] is BlockKind.FOOTNOTE

        text = [block.rect.left < GUTTER * ENLARGED for block in found if block.kind is BlockKind.TEXT]
        assert text == sorted(text, reverse=True)
        assert set(text) == {True, False}
        assert kinds.index(BlockKind.PICTURE) == len(text)

        picture = found[kinds.index(BlockKind.PICTURE)].rect
        figure_left, figure_top = (PICTURE.left + FIGURE[0]) * ENLARGED, (PICTURE.top + FIGURE[1]) * ENLARGED
        assert picture.left <= figure_left
        assert picture.top <= figure_top

    def test_a_footnote_across_both_columns_is_a_footnote(self, tmp_path: Path, scale: float) -> None:
        """Name the closely set lines that run across the gutter below both columns a footnote, not a heading.

        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        :param scale: Ratio of the image the step reads to the full page.
        :type scale: float
        """
        found = on_scale(across_page(), scale, tmp_path)

        note = found[-1]
        expect(BlockKind.SECTION_HEADER not in [block.kind for block in found])
        expect(note.kind is BlockKind.FOOTNOTE)
        expect(note.rect.left < GUTTER * ENLARGED < note.rect.left + note.rect.width)
        assert_expectations()

    def test_a_paragraph_that_ends_mid_page_is_no_footnote(self, tmp_path: Path, scale: float) -> None:
        """Keep the end of a paragraph as text where running text set at the pitch of the body stands below it.

        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        :param scale: Ratio of the image the step reads to the full page.
        :type scale: float
        """
        with Image.open(BINDING_PAGE) as source:
            page = source.convert('L')

        assert BlockKind.FOOTNOTE not in [block.kind for block in on_scale(page, scale, tmp_path)]

    def test_no_picture_lies_inside_a_paragraph(self, tmp_path: Path, scale: float) -> None:
        """Leave out the smudges between the letters the analysis takes for pictures inside a paragraph.

        The analysis names a few lines of a paragraph of this scan a table, whose smudges are left out too.

        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        :param scale: Ratio of the image the step reads to the full page.
        :type scale: float
        """
        with Image.open(BINDING_PAGE) as source:
            page = source.convert('L')

        found = on_scale(page, scale, tmp_path)

        text = [block.rect for block in found if block.kind in LINES_OF_TEXT]
        pictures = [block.rect for block in found if block.kind is BlockKind.PICTURE]
        assert [picture for picture in pictures if any(holds(paragraph, picture) for paragraph in text)] == []

    def test_a_frame_printed_around_the_page_is_no_picture(self, tmp_path: Path, scale: float) -> None:
        """Leave out the picture the analysis makes of a frame around a page of several blocks, and keep its text.

        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        :param scale: Ratio of the image the step reads to the full page.
        :type scale: float
        """
        found = on_scale(framed_page(), scale, tmp_path)

        kinds = [block.kind for block in found]
        text = [block.rect for block in found if block.kind is BlockKind.TEXT]
        pictures = [block.rect for block in found if block.kind is BlockKind.PICTURE]

        expect([picture for picture in pictures if any(holds(picture, paragraph) for paragraph in text)] == [])
        expect(len(text) > 1)
        expect(BlockKind.FOOTNOTE in kinds)
        assert_expectations()

    def test_a_printed_rule_is_recorded_once(self, tmp_path: Path, scale: float) -> None:
        """Keep one block of a tilted rule the analysis reports several times, as Docling Heron keeps one detection.

        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        :param scale: Ratio of the image the step reads to the full page.
        :type scale: float
        """
        with Image.open(BINDING_PAGE) as source:
            page = source.convert('L')

        found = on_scale(page, scale, tmp_path)

        assert [(a.rect, b.rect) for a, b in combinations(found, 2) if shared(a.rect, b.rect) > OVERLAP] == []
