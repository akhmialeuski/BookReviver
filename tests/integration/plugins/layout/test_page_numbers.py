"""Tests for the page numbers of ``layout.blocks``: the reads of Tesseract and a number joined to an ornament.

The pages are the body of the reference page above a number at the foot, drawn in the font Pillow ships so the test
needs no font of the system. On one page an ornament band stands right under the number, and the classical method
finds the two as one block, as it did with the number «62» of a book of the 1920s. On another the number stands
between two dashes, as in «— 61 —». The classical method reads no trained data, so only the English model the numbers
are read with is needed.
"""

from typing import TYPE_CHECKING

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

from bookreviver.domain.geometry import Rect
from bookreviver.domain.layout import BlockKind, LayoutMethod
from bookreviver.domain.sides import PageSide
from bookreviver.domain.step_settings import LayoutParam
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.kit.heron import Block
from bookreviver.plugins.layout.blocks import Layout
from bookreviver.plugins.layout.page_numbers import MIN_INK_SHARE, NumberPlace, PageNumbers
from bookreviver.ports.processing import FULL_SCALE, ProcessorSettings
from tests.harness.images.runner import run_on
from tests.harness.images.scans import HEAD_NUMBER, PAGE_HEAD, PRINTED_NUMBER, SCANS_DIR
from tests.harness.models import MODELS_DIR, NUMBER_MISSING, NUMBER_MODEL

if TYPE_CHECKING:
    from pathlib import Path

PAGE_SIZE: tuple[int, int] = (640, 900)
PAPER, INK, WHITE = 245, 20, 255
BODY_FRAME: tuple[int, int, int, int] = (40, 60, 600, 500)
BODY_AT: tuple[int, int] = (40, 80)
FONT_SIZE: int = 22
# Where a number set at the outer edge of a right page ends
OUTER_EDGE: int = 580
NUMBER_TOP: int = 780
# How far the frame of the ink may lie inside the ink the font says it draws, by the antialiased pixels at its ends
GLYPH_SLACK: int = 1
# The ornament under the number: a row of diamonds above a rule, from left to right across the page
BAND_TOP: int = 812
DIAMOND: int = 10
DIAMONDS: range = range(60, 600, 24)
RULE: tuple[int, int, int, int] = (50, 838, 590, 842)
# A dash on each side of the number: its length, its thickness and its gap to the ink of the number, set apart as in
# «— 61 —» or close as in «—61—»
DASH_LENGTH: int = 14
DASH_THICKNESS: int = 2
DASH_GAP: int = 6
CLOSE_DASH_GAP: int = 2
# A picture the detector draws round the number and the ornament under it, and the frame it gives the number apart
ARTWORK_LEFT, ARTWORK_RIGHT = 50, 590
# A pixel darker than the middle of the paper and the ink is ink
INK_LEVEL: int = (PAPER + INK) // 2
CLASSICAL = {'method': LayoutMethod.CLASSICAL}
SETTINGS: ProcessorSettings = ProcessorSettings(models_dir=MODELS_DIR)
# The pages are right pages, and a preview is half the page
SIDE: PageSide = PageSide.RIGHT
PREVIEW: float = 0.5
# The number of the page the place is learnt on, and the numbers of pages joined to their ornament read in that place:
# a number that follows it, and odd numbers ending in 1, 3, 7 and 9 that Tesseract was unsure of at the size of the scan
PLACE_NUMBER: str = '61'
JOINED_NUMBERS: tuple[str, ...] = ('62', '41', '43', '47', '49', '89')

pytestmark = pytest.mark.skipif(not NUMBER_MODEL.is_file(), reason=NUMBER_MISSING)


def number_start(number: str, *, outer: bool) -> float:
    """Give where a number is drawn from across the page.

    :param number: The number the page prints.
    :type number: str
    :param outer: Whether the number ends at the outer edge of the body of a right page instead of the middle.
    :type outer: bool
    :returns: The left end of the advance of the number.
    :rtype: float
    """
    length = ImageFont.load_default(size=FONT_SIZE).getlength(number)
    return OUTER_EDGE - length if outer else (PAGE_SIZE[0] - length) / 2


def number_box(number: str, *, outer: bool) -> tuple[int, int, int, int]:
    """Give where the ink of a number lies on the page, drawing it alone to find it.

    :param number: The number the page prints.
    :type number: str
    :param outer: Whether the number ends at the outer edge of the body of a right page instead of the middle.
    :type outer: bool
    :returns: The left, top, right and bottom end of its ink.
    :rtype: tuple[int, int, int, int]
    """
    alone = Image.new('L', PAGE_SIZE, 0)
    ImageDraw.Draw(alone).text(
        (number_start(number, outer=outer), NUMBER_TOP), number, fill=WHITE, font=ImageFont.load_default(size=FONT_SIZE)
    )
    ink = alone.getbbox()
    assert ink is not None
    return ink


def number_ink(number: str, *, outer: bool) -> tuple[int, int]:
    """Give where the ink of a number lies across the page.

    :param number: The number the page prints.
    :type number: str
    :param outer: Whether the number ends at the outer edge of the body of a right page instead of the middle.
    :type outer: bool
    :returns: The left and the right end of its ink.
    :rtype: tuple[int, int]
    """
    left, _, right, _ = number_box(number, outer=outer)
    return left, right


def dashes(number: str, gap: int = DASH_GAP) -> list[tuple[int, int, int, int]]:
    """Give the dash on each side of a number in the middle of the foot, half way up its digits.

    :param number: The number the page prints.
    :type number: str
    :param gap: The gap between each dash and the ink of the number.
    :type gap: int
    :returns: The left, top, right and bottom end of each dash.
    :rtype: list[tuple[int, int, int, int]]
    """
    left, top, right, bottom = number_box(number, outer=False)
    middle = (top + bottom) // 2
    return [
        (left - gap - DASH_LENGTH, middle, left - gap, middle + DASH_THICKNESS),
        (right + gap, middle, right + gap + DASH_LENGTH, middle + DASH_THICKNESS),
    ]


def numbered_page(
    number: str, *, ornament: bool, outer: bool = False, dashed: bool = False, gap: int = DASH_GAP
) -> Image.Image:
    """Draw a page of the body of the reference page with its number in the middle of the foot.

    :param number: The number the page prints.
    :type number: str
    :param ornament: Whether an ornament band stands right under the number.
    :type ornament: bool
    :param outer: Whether the number ends at the outer edge of the body of a right page instead of the middle.
    :type outer: bool
    :param dashed: Whether a dash stands on each side of the number.
    :type dashed: bool
    :param gap: The gap between each dash and the ink of the number.
    :type gap: int
    :returns: The page.
    :rtype: Image.Image
    """
    with Image.open(SCANS_DIR / 'book_clean_page.jpg') as source:
        body = source.convert('L').crop(BODY_FRAME)
    page = Image.new('L', PAGE_SIZE, PAPER)
    page.paste(body, BODY_AT)
    draw = ImageDraw.Draw(page)
    draw.text(
        (number_start(number, outer=outer), NUMBER_TOP), number, fill=INK, font=ImageFont.load_default(size=FONT_SIZE)
    )

    if ornament:
        for x in DIAMONDS:
            middle = BAND_TOP + DIAMOND
            draw.polygon([(x, BAND_TOP), (x + DIAMOND, middle), (x, middle + DIAMOND), (x - DIAMOND, middle)], fill=INK)
        draw.rectangle(RULE, fill=INK)

    if dashed:
        for dash in dashes(number, gap):
            draw.rectangle(dash, fill=INK)
    return page


def blank_blocks(page: Image.Image, blocks: list[Block]) -> list[Block]:
    """Give the blocks of a page whose share of ink is below the least the step keeps a part of a block with.

    :param page: The full page.
    :type page: Image.Image
    :param blocks: The blocks of the page, in its pixels.
    :type blocks: list[Block]
    :returns: The blocks of blank paper.
    :rtype: list[Block]
    """
    ink = np.asarray(page) < INK_LEVEL
    blank: list[Block] = []

    for block in blocks:
        left, top, right, bottom = block.rect.pixel_bounds(*page.size)
        if ink[top:bottom, left:right].mean() < MIN_INK_SHARE:
            blank.append(block)

    return blank


def run_layout(
    page: Image.Image, tmp_path: Path, places: list[NumberPlace], scale: float = FULL_SCALE
) -> dict[str, object]:
    """Run the classical method on a right page with the places of the numbers of the book.

    :param page: The full page.
    :type page: Image.Image
    :param tmp_path: Directory the step writes into.
    :type tmp_path: Path
    :param places: Where the book prints its numbers, none while the book has given none.
    :type places: list[NumberPlace]
    :param scale: Ratio of the image the step reads to the full page.
    :type scale: float
    :returns: The data of the output, in the pixels of the full page.
    :rtype: dict[str, object]
    """
    image = tmp_path / 'page.png'
    page.resize((round(page.width * scale), round(page.height * scale)), Image.Resampling.LANCZOS).save(image)
    processor = Layout()
    processor.configure(SETTINGS)
    params = {**CLASSICAL, LayoutParam.PAGE_NUMBER_PLACES: [place.model_dump(mode='json') for place in places]}
    return dict(run_on(processor, image, tmp_path, params, scale=scale, side=SIDE).data)


def blocks_of(data: dict[str, object]) -> list[Block]:
    """Read the blocks of the output.

    :param data: The data of the output.
    :type data: dict[str, object]
    :returns: The blocks in reading order.
    :rtype: list[Block]
    """
    records = data[VersionData.BLOCKS]
    assert isinstance(records, list)
    return [Block.from_data(record) for record in records]


def reads_of(data: dict[str, object]) -> list[dict[str, object]]:
    """Read the numbers the output read.

    :param data: The data of the output.
    :type data: dict[str, object]
    :returns: The reads.
    :rtype: list[dict[str, object]]
    """
    reads = data[VersionData.NUMBER_READS]
    assert isinstance(reads, list)
    return [dict(read) for read in reads]


def place_of(number: str, tmp_path: Path, side: PageSide = SIDE, *, outer: bool = False) -> NumberPlace:
    """Read the number of a page where it stands apart and give its place, as the book would learn it.

    :param number: The number the page prints.
    :type number: str
    :param tmp_path: Directory the step writes into.
    :type tmp_path: Path
    :param side: The side the place is given for.
    :type side: PageSide
    :param outer: Whether the number ends at the outer edge of the body.
    :type outer: bool
    :returns: The place of the number.
    :rtype: NumberPlace
    """
    reads = reads_of(run_layout(numbered_page(number, ornament=False, outer=outer), tmp_path, []))
    assert [read[PageNumbers.READ_KEY] for read in reads] == [number]
    rect = reads[0][PageNumbers.RECT_KEY]
    assert isinstance(rect, dict)
    return NumberPlace.of(side, Rect.from_data(rect), PAGE_SIZE)


def page_number(data: dict[str, object]) -> Block:
    """Give the one page number of an output.

    :param data: The data of the output.
    :type data: dict[str, object]
    :returns: The block of the page number.
    :rtype: Block
    """
    numbers = [block for block in blocks_of(data) if block.kind is BlockKind.PAGE_NUMBER]
    assert len(numbers) == 1
    return numbers[0]


class TestPageNumbers:
    """Tests for the page numbers of Layout.run, with the classical method and Tesseract."""

    @pytest.mark.parametrize('number', JOINED_NUMBERS)
    @pytest.mark.parametrize('scale', [FULL_SCALE, PREVIEW], ids=['full-page', 'preview'])
    def test_a_number_joined_to_an_ornament_is_cut_out_in_the_place_of_the_book(
        self, tmp_path: Path, scale: float, number: str
    ) -> None:
        """Read the number of a page where it stands apart, then cut the number of another page out of its ornament.

        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        :param scale: Ratio of the image the step reads to the full page.
        :type scale: float
        :param number: The number the page joined to its ornament prints.
        :type number: str
        """
        place = place_of(PLACE_NUMBER, tmp_path)
        joined = numbered_page(number, ornament=True)

        before = run_layout(joined, tmp_path, [], scale)
        after = run_layout(joined, tmp_path, [place], scale)

        assert BlockKind.PAGE_NUMBER not in [block.kind for block in blocks_of(before)]

        cut = page_number(after)
        assert cut.rect.top == pytest.approx(NUMBER_TOP, abs=8)
        assert cut.rect.top + cut.rect.height <= BAND_TOP + 2
        assert [read[PageNumbers.READ_KEY] for read in reads_of(after)] == [number]

        band = [b for b in blocks_of(after) if b.rect.top < BAND_TOP + DIAMOND < b.rect.top + b.rect.height]
        assert band
        assert all(block.rect.top >= cut.rect.top + cut.rect.height for block in band)
        assert blank_blocks(joined, blocks_of(after)) == []

    def test_a_number_alone_in_its_place_is_named_a_page_number(self, tmp_path: Path) -> None:
        """Rename the block of a number that stands apart in the place of the book.

        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        place = place_of('61', tmp_path)

        after = run_layout(numbered_page('63', ornament=False), tmp_path, [place])

        assert page_number(after).rect.top == pytest.approx(NUMBER_TOP, abs=8)

    def test_a_small_roman_number_whose_l_may_be_an_i_is_named_a_page_number(self, tmp_path: Path) -> None:
        """Rename the block of xlii, whose l Tesseract may read for an i, as the number of a page of a preface.

        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        place = place_of('xli', tmp_path)

        after = run_layout(numbered_page('xlii', ornament=False), tmp_path, [place])

        assert page_number(after).rect.top == pytest.approx(NUMBER_TOP, abs=8)

    @pytest.mark.parametrize('outer', [False, True], ids=['in-the-middle', 'at-the-outer-edge'])
    def test_a_number_longer_than_its_place_is_cut_out_whole(self, tmp_path: Path, *, outer: bool) -> None:
        """Cut out every digit of a number of three digits from the place of the numbers of two.

        At the outer edge the first digit lies wholly outside the place, and joins the number by standing on its line.

        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        :param outer: Whether the numbers end at the outer edge of the body.
        :type outer: bool
        """
        place = place_of('99', tmp_path, outer=outer)

        after = run_layout(numbered_page('100', ornament=True, outer=outer), tmp_path, [place])

        assert [read[PageNumbers.READ_KEY] for read in reads_of(after)] == ['100']

        number = page_number(after).rect
        left, right = number_ink('100', outer=outer)
        assert number.left <= left + GLYPH_SLACK
        assert number.left + number.width >= right - GLYPH_SLACK

        others = [block for block in blocks_of(after) if block.kind is not BlockKind.PAGE_NUMBER]
        assert not [block for block in others if block.rect.intersects(number)]

    def test_the_place_of_the_other_side_is_not_looked_at(self, tmp_path: Path) -> None:
        """Leave a right page as it was found when the book gives a place for left pages only.

        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        place = place_of('61', tmp_path, PageSide.LEFT)

        after = run_layout(numbered_page('62', ornament=True), tmp_path, [place])

        assert BlockKind.PAGE_NUMBER not in [block.kind for block in blocks_of(after)]

    def test_a_place_a_pinned_block_covers_is_left_to_the_person(self, tmp_path: Path) -> None:
        """Leave the blocks as they were found when a block the person pinned covers the place.

        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        place = place_of('61', tmp_path)
        page = numbered_page('62', ornament=True)
        found = blocks_of(run_layout(page, tmp_path, []))
        pinned = Block(BlockKind.PAGE_FOOTER, place.on(*PAGE_SIZE), None)

        assert PageNumbers(page, [place], SIDE, SETTINGS).named(found, [pinned]) == found

    def test_the_number_of_a_scanned_page_is_read_between_its_dashes(self) -> None:
        """Read the 29 at the head of a scanned page, which a margin of a quarter of its height reads as 99."""
        with Image.open(PAGE_HEAD) as page, PageNumbers(page, [], SIDE, SETTINGS) as numbers:
            read = numbers.read(HEAD_NUMBER)

        assert read is not None
        assert read.text == PRINTED_NUMBER

    def test_a_word_is_not_read_as_a_number(self) -> None:
        """Refuse a word at the head of a page, which Tesseract would squeeze into Roman letters."""
        page = Image.new('L', PAGE_SIZE, PAPER)
        draw = ImageDraw.Draw(page)
        draw.text((100, 40), 'ГЛАВА ПЕРВАЯ', fill=INK, font=ImageFont.load_default(size=FONT_SIZE))
        numbers = PageNumbers(page, [], SIDE, SETTINGS)

        assert numbers.read(Rect(left=96, top=38, width=200, height=28)) is None

    def test_a_frame_wider_than_its_number_reads_the_glyphs_in_it_and_one_off_the_page_reads_none(self) -> None:
        """Read the number in a frame far wider than it, with the frame of its glyphs, and nothing off the page."""
        numbers = PageNumbers(numbered_page('62', ornament=False), [], SIDE, SETTINGS)
        left, right = number_ink('62', outer=False)

        wide = numbers.read(Rect(left=200, top=NUMBER_TOP - 2, width=240, height=24))

        assert wide is not None
        assert wide.text == '62'
        assert wide.rect.left == pytest.approx(left, abs=GLYPH_SLACK)
        assert wide.rect.left + wide.rect.width == pytest.approx(right, abs=GLYPH_SLACK)
        assert numbers.read(Rect(left=-60, top=-60, width=20, height=20)) is None

    @pytest.mark.parametrize(
        ('number', 'gap'),
        [
            pytest.param('61', DASH_GAP, id='set-apart'),
            pytest.param('350', CLOSE_DASH_GAP, id='set-close'),
        ],
    )
    def test_a_number_between_dashes_is_read_without_them(self, tmp_path: Path, number: str, gap: int) -> None:
        """Read the number of a page printed between dashes, and give the frame of its digits alone.

        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        :param number: The number the page prints.
        :type number: str
        :param gap: The gap between each dash and the ink of the number.
        :type gap: int
        """
        left, right = number_ink(number, outer=False)

        reads = reads_of(run_layout(numbered_page(number, ornament=False, dashed=True, gap=gap), tmp_path, []))

        assert [read[PageNumbers.READ_KEY] for read in reads] == [number]
        rect = reads[0][PageNumbers.RECT_KEY]
        assert isinstance(rect, dict)
        assert Rect.from_data(rect).left == pytest.approx(left, abs=GLYPH_SLACK)
        assert Rect.from_data(rect).left + Rect.from_data(rect).width == pytest.approx(right, abs=GLYPH_SLACK)

    def test_a_number_between_dashes_in_its_place_is_named_with_its_dashes(self, tmp_path: Path) -> None:
        """Rename the block of a number printed between dashes in the place of the book, whole and with no other block.

        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        place = place_of('61', tmp_path)
        page = numbered_page('62', ornament=False, dashed=True)
        first, last = dashes('62')

        after = run_layout(page, tmp_path, [place])

        number = page_number(after).rect
        assert number.left <= first[0] + GLYPH_SLACK
        assert number.left + number.width >= last[2] - GLYPH_SLACK
        others = [block for block in blocks_of(after) if block.kind is not BlockKind.PAGE_NUMBER]
        assert not [block for block in others if block.rect.intersects(number)]
        assert blank_blocks(page, blocks_of(after)) == []

    def test_a_number_the_detector_found_inside_an_ornament_is_cut_out_of_it(self, tmp_path: Path) -> None:
        """Name a number found apart and also inside a picture of its ornament, and leave no picture over the number.

        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        place = place_of('61', tmp_path)
        page = numbered_page('62', ornament=True)
        left, top, right, bottom = number_box('62', outer=False)
        artwork = Rect(left=ARTWORK_LEFT, top=top, width=ARTWORK_RIGHT - ARTWORK_LEFT, height=RULE[3] - top)
        footer = Rect(left=left, top=top, width=right - left, height=bottom - top)
        found = [Block(BlockKind.PICTURE, artwork, None), Block(BlockKind.PAGE_FOOTER, footer, None)]

        named = PageNumbers(page, [place], SIDE, SETTINGS).named(found, [])

        numbers = [block.rect for block in named if block.kind is BlockKind.PAGE_NUMBER]
        assert numbers == [footer]
        assert not [block for block in named if block.kind is BlockKind.PICTURE and block.rect.intersects(footer)]
        assert [block for block in named if block.kind is BlockKind.PICTURE]

    def test_a_place_without_ink_or_off_the_page_leaves_the_blocks_as_they_were(self) -> None:
        """Leave the blocks as they were when the place of the book holds no ink, or lies off the page."""
        page = numbered_page('62', ornament=False)
        empty = NumberPlace(side=SIDE, left=0.1, top=0.95, width=0.03, height=0.02)
        off = NumberPlace(side=SIDE, left=1.0, top=1.0, width=0.03, height=0.02)
        found = [Block(BlockKind.TEXT, Rect(left=61, top=101, width=518, height=383), None)]

        assert PageNumbers(page, [empty, off], SIDE, SETTINGS).named(found, []) == found
