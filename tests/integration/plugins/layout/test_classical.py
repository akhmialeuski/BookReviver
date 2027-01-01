"""Tests for the classical method of ``layout.blocks``, which finds the blocks of a page with the analysis of Tesseract."""

import math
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

    from bookreviver.domain.metadata import MetadataMap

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

# A map under a paragraph, of roads that wind across it and down it and of place names cut from the lines of the
# reference page, which the analysis takes for running text
MAP_PAGE_SIZE: tuple[int, int] = (1240, 1500)
MAP: tuple[int, int, int, int] = (80, 500, 1160, 1440)
ROADS_ACROSS: int = 6
ROADS_DOWN: int = 4
ROAD_SWING: int = 60
ROAD_BEND: tuple[int, int] = (90, 110)
ROAD_STEP: int = 6
ROAD_WIDTH: int = 3
ROAD_TONE: int = 60
NAMES: int = 4
NAME_SIZE: tuple[int, int] = (110, 22)
NAME_SOURCE_STEP: tuple[int, int] = (90, 50)
NAME_STEP: tuple[int, int] = (260, 220)
NAME_INSET: tuple[int, int] = (60, 90)
# The share of the map the pictures must cover, which the frame of text it is taken for leaves to small pieces
MAP_COVERED: float = 0.4
# The page of two columns and a picture turned by a quarter, its text running down the page
TURN: int = 90
# A printed rule of four pixels in a scan of 300 dots per inch, which is a third of a millimetre
RULE_DPI: float = 300.0
RULE_TOP: int = 1000
RULE_THICKNESS: int = 4
RULE_SPAN: tuple[int, int] = (240, 2240)
# A framed page of two paragraphs and between them a wood engraving of level hatching crossed by upright strokes,
# which the analysis takes for rules and erases from the image it thresholds, at the full page alone, since a preview
# blurs the hatching to gray
ENGRAVED_PAGE_SIZE: tuple[int, int] = (1570, 2310)
ENGRAVED_FRAME_WIDTH: int = 5
PARAGRAPH: tuple[int, int, int, int] = (61, 81, 579, 281)
PARAGRAPHS_AT: tuple[tuple[int, int], ...] = ((267, 150), (267, 1450))
ENGRAVING: Rect = Rect(left=285, top=650, width=1000, height=700)
HATCH_WIDTH: int = 2
HATCH_STEP: tuple[int, int] = (40, 6)
# The share of the engraving its pictures must cover
ENGRAVING_COVERED: float = 0.8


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


def framed(page: Image.Image) -> Image.Image:
    """Draw a frame around a page enlarged, as a book printed with a frame around its type area has.

    :param page: The page.
    :type page: Image.Image
    :returns: The page at twice its size inside the frame.
    :rtype: Image.Image
    """
    page = enlarged(page)
    edges = (FRAME_MARGIN, FRAME_MARGIN, page.width - FRAME_MARGIN, page.height - FRAME_MARGIN)
    ImageDraw.Draw(page).rectangle(edges, outline=FRAME_TONE, width=FRAME_WIDTH)

    return page


def framed_spread_page() -> Image.Image:
    """Draw a frame around the right page of the spread, a page of several blocks and a footnote.

    :returns: The page inside the frame.
    :rtype: Image.Image
    """
    with Image.open(SPREAD) as source:
        spread = source.convert('L')

    return framed(spread.crop((spread.width // 2, 0, spread.width, spread.height)))


def framed_binding_page() -> Image.Image:
    """Draw a frame around the scan on the binding, whose head and foot carry an ornament each.

    :returns: The page inside the frame.
    :rtype: Image.Image
    """
    with Image.open(BINDING_PAGE) as source:
        return framed(source.convert('L'))


def map_page() -> Image.Image:
    """Draw a map of roads and place names under a paragraph of the reference page.

    :returns: The page.
    :rtype: Image.Image
    """
    with Image.open(CLEAN_PAGE) as source:
        reference = source.convert('L')

    page = Image.new('L', MAP_PAGE_SIZE, PAPER)
    page.paste(reference.crop(BODY), COLUMNS[0])
    left, top, right, bottom = MAP
    draw = ImageDraw.Draw(page)
    for road in range(ROADS_ACROSS):
        middle = top + (road + 0.5) * (bottom - top) / ROADS_ACROSS
        across = [
            (x, middle + ROAD_SWING * math.sin((x - left) / ROAD_BEND[0] + road)) for x in range(left, right, ROAD_STEP)
        ]
        draw.line(across, fill=ROAD_TONE, width=ROAD_WIDTH)

    for road in range(ROADS_DOWN):
        middle = left + (road + 0.5) * (right - left) / ROADS_DOWN
        down = [
            (middle + ROAD_SWING * math.sin((y - top) / ROAD_BEND[1] + road), y) for y in range(top, bottom, ROAD_STEP)
        ]
        draw.line(down, fill=ROAD_TONE, width=ROAD_WIDTH)

    for row in range(NAMES):
        for column in range(NAMES):
            x, y = BODY[0] + column * NAME_SOURCE_STEP[0], BODY[1] + row * NAME_SOURCE_STEP[1]
            name = reference.crop((x, y, x + NAME_SIZE[0], y + NAME_SIZE[1]))
            page.paste(name, (left + NAME_INSET[0] + column * NAME_STEP[0], top + NAME_INSET[1] + row * NAME_STEP[1]))

    return enlarged(page)


def engraved_page() -> Image.Image:
    """Draw a framed page of two paragraphs of the reference page with a hatched engraving between them.

    :returns: The page.
    :rtype: Image.Image
    """
    with Image.open(CLEAN_PAGE) as source:
        paragraph = enlarged(source.convert('L').crop(PARAGRAPH))

    page = Image.new('L', ENGRAVED_PAGE_SIZE, PAPER)
    for place in PARAGRAPHS_AT:
        page.paste(paragraph, place)

    draw = ImageDraw.Draw(page)
    left, top = int(ENGRAVING.left), int(ENGRAVING.top)
    right, bottom = left + int(ENGRAVING.width), top + int(ENGRAVING.height)
    for y in range(top, bottom, HATCH_STEP[1]):
        draw.rectangle((left, y, right - 1, y + HATCH_WIDTH - 1), fill=FRAME_TONE)
    for x in range(left, right, HATCH_STEP[0]):
        draw.rectangle((x, top, x + HATCH_WIDTH - 1, bottom - 1), fill=FRAME_TONE)

    edges = (FRAME_MARGIN, FRAME_MARGIN, page.width - FRAME_MARGIN, page.height - FRAME_MARGIN)
    draw.rectangle(edges, outline=FRAME_TONE, width=ENGRAVED_FRAME_WIDTH)

    return page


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


def on_scale(page: Image.Image, scale: float, tmp_path: Path, dpi: float | None = None) -> list[Block]:
    """Run the classical method on the page, or on a preview of it.

    :param page: The full page.
    :type page: Image.Image
    :param scale: Ratio of the image the step reads to the full page.
    :type scale: float
    :param tmp_path: Directory the step writes into.
    :type tmp_path: Path
    :param dpi: The resolution of the full page the scan gives, None for a scan that gives none.
    :type dpi: float | None
    :returns: The blocks the step recorded, in the pixels of the full page.
    :rtype: list[Block]
    """
    image = tmp_path / 'page.png'
    page.resize((round(page.width * scale), round(page.height * scale)), Image.Resampling.LANCZOS).save(image)
    facts: MetadataMap = {} if dpi is None else {VersionData.DPI: dpi}

    return blocks_of(dict(run_on(Layout(), image, tmp_path, CLASSICAL, scale=scale, facts=facts).data))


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
        assert [picture for picture in pictures if any(paragraph.holds(picture) for paragraph in text)] == []

    def test_a_frame_printed_around_the_page_is_no_picture(self, tmp_path: Path, scale: float) -> None:
        """Leave out the picture the analysis makes of a frame around a page of several blocks, and keep its text.

        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        :param scale: Ratio of the image the step reads to the full page.
        :type scale: float
        """
        found = on_scale(framed_spread_page(), scale, tmp_path)

        kinds = [block.kind for block in found]
        text = [block.rect for block in found if block.kind is BlockKind.TEXT]
        pictures = [block.rect for block in found if block.kind is BlockKind.PICTURE]

        expect([picture for picture in pictures if any(picture.holds(paragraph) for paragraph in text)] == [])
        expect(len(text) > 1)
        expect(BlockKind.FOOTNOTE in kinds)
        assert_expectations()

    def test_a_frame_around_a_page_with_ornaments_is_no_picture(self, tmp_path: Path, scale: float) -> None:
        """Keep the ornaments inside a frame printed around a page as pictures of their own, and no picture of the page.

        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        :param scale: Ratio of the image the step reads to the full page.
        :type scale: float
        """
        found = on_scale(framed_binding_page(), scale, tmp_path)

        text = [block.rect for block in found if block.kind in LINES_OF_TEXT]
        pictures = [block.rect for block in found if block.kind is BlockKind.PICTURE]
        assert [picture for picture in pictures if any(picture.holds(paragraph) for paragraph in text)] == []

    def test_a_map_with_place_names_stays_a_picture(self, tmp_path: Path, scale: float) -> None:
        """Keep the pictures of a map whose place names the analysis takes for running text, as no frame holds roads.

        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        :param scale: Ratio of the image the step reads to the full page.
        :type scale: float
        """
        left, top, right, bottom = (side * ENLARGED for side in MAP)
        drawn = Rect(left=left, top=top, width=right - left, height=bottom - top)
        found = on_scale(map_page(), scale, tmp_path)

        covered = sum(block.rect.shared_area(drawn) for block in found if block.kind is BlockKind.PICTURE)
        assert covered > MAP_COVERED * drawn.width * drawn.height

    def test_a_page_printed_sideways_keeps_its_picture(self, tmp_path: Path, scale: float) -> None:
        """Keep the picture of a page whose text runs down it, on which no body is measured across its lines.

        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        :param scale: Ratio of the image the step reads to the full page.
        :type scale: float
        """
        page = columns_page()
        turned = Rect(
            left=PICTURE.top * ENLARGED,
            top=page.width - (PICTURE.left + PICTURE.width) * ENLARGED,
            width=PICTURE.height * ENLARGED,
            height=PICTURE.width * ENLARGED,
        )
        found = on_scale(page.rotate(TURN, expand=True), scale, tmp_path)

        kinds = [block.kind for block in found]
        pictures = [block.rect for block in found if block.kind is BlockKind.PICTURE]

        expect([rect for rect in pictures if rect.union_share(turned) > OVERLAP] != [])
        expect(BlockKind.FOOTNOTE not in kinds)
        assert_expectations()

    def test_a_rule_of_a_few_pixels_is_found_at_the_resolution_of_the_scan(self, tmp_path: Path, scale: float) -> None:
        """Find a printed rule four pixels thick in a scan of 300 dots per inch, at the full page and in a preview.

        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        :param scale: Ratio of the image the step reads to the full page.
        :type scale: float
        """
        page = columns_page()
        ImageDraw.Draw(page).rectangle(
            (RULE_SPAN[0], RULE_TOP, RULE_SPAN[1], RULE_TOP + RULE_THICKNESS - 1), fill=FRAME_TONE
        )
        found = on_scale(page, scale, tmp_path, RULE_DPI)

        rules = [block.rect for block in found if block.kind is BlockKind.RULE]
        assert [rect for rect in rules if rect.top <= RULE_TOP <= rect.top + rect.height] != []

    def test_a_blank_page_has_no_blocks(self, tmp_path: Path, scale: float) -> None:
        """Find no block on a blank leaf, for which the analysis gives no layout at all.

        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        :param scale: Ratio of the image the step reads to the full page.
        :type scale: float
        """
        assert on_scale(Image.new('L', PAGE_SIZE, PAPER), scale, tmp_path) == []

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

        assert [(a.rect, b.rect) for a, b in combinations(found, 2) if a.rect.union_share(b.rect) > OVERLAP] == []


def test_a_hatched_engraving_inside_a_frame_stays_a_picture(tmp_path: Path) -> None:
    """Keep an engraving of hatched strokes on a framed page, whose strokes the analysis erases as rules it found.

    :param tmp_path: Temporary directory of the test.
    :type tmp_path: Path
    """
    found = on_scale(engraved_page(), FULL_SCALE, tmp_path)

    covered = sum(block.rect.shared_area(ENGRAVING) for block in found if block.kind is BlockKind.PICTURE)
    assert covered > ENGRAVING_COVERED * ENGRAVING.width * ENGRAVING.height
