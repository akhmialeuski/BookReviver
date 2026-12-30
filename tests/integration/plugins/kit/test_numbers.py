"""Tests for the number reader of the kit, which reads a page number with Tesseract.

The numbers are drawn in the font Pillow ships, or in a face of a book the typesetting plugin ships, so the tests need no
font of the system. The capital I of the font of Pillow has no serifs and is read as a small L, so the Roman numbers
drawn in it are ones Tesseract can tell apart in it.
"""

import pytest
from PIL import Image, ImageDraw, ImageFont

from bookreviver.domain.geometry import Rect
from bookreviver.plugins.kit.numbers import NumberReader, settled_number
from bookreviver.plugins.typesetting.faces import FACES, FONTS_DIR, Typeface
from bookreviver.ports.processing import ProcessorSettings
from tests.harness.images.scans import HEAD_NUMBER, PAGE_HEAD, PRINTED_NUMBER
from tests.harness.models import MODELS_DIR, NUMBER_MISSING, NUMBER_MODEL

PAGE_SIZE: tuple[int, int] = (400, 200)
PAPER, INK = 245, 20
FONT_SIZE: int = 22
# Where the number is drawn from
NUMBER_AT: tuple[int, int] = (150, 80)
# A dash on each side of a number: its length, its thickness and its gap to the frame of the number
DASH_LENGTH: int = 14
DASH_THICKNESS: int = 2
DASH_GAP: int = 6
SETTINGS: ProcessorSettings = ProcessorSettings(models_dir=MODELS_DIR)
# A face with serifs and the size its numbers are drawn at, whose capitals are 26 px high, about as at the head of a
# page scanned at 200 dpi
BOOK_FONT: ImageFont.FreeTypeFont = ImageFont.truetype(FONTS_DIR / FACES[Typeface.PT_SERIF].file, size=37)
# How many times the scanned head of a page is drawn larger or smaller than it was scanned
SCALES: tuple[float, ...] = (0.5, 0.75, 1.0, 1.5, 2.0, 3.0)
# How many pixels a frame drawn by hand lies inside the digits on each side, a quarter of a millimetre at 200 dpi
CUT_PX: int = 2

pytestmark = pytest.mark.skipif(not NUMBER_MODEL.is_file(), reason=NUMBER_MISSING)


def drawn(number: str, font: ImageFont.FreeTypeFont | None = None) -> tuple[Image.Image, Rect]:
    """Draw a number on a page of its own.

    :param number: The number.
    :type number: str
    :param font: The font, the one Pillow ships when omitted.
    :type font: ImageFont.FreeTypeFont | None
    :returns: The page and the frame of the number on it.
    :rtype: tuple[Image.Image, Rect]
    """
    page = Image.new('L', PAGE_SIZE, PAPER)
    draw = ImageDraw.Draw(page)
    face = font or ImageFont.load_default(size=FONT_SIZE)
    draw.text(NUMBER_AT, number, fill=INK, font=face)
    left, top, right, bottom = draw.textbbox(NUMBER_AT, number, font=face)
    return page, Rect(left=left, top=top, width=right - left, height=bottom - top)


class TestNumberReader:
    """Tests for NumberReader.read."""

    @pytest.mark.parametrize('number', ['XIV', 'LXV', 'xii', 'xiv'])
    def test_a_roman_page_number_is_read(self, number: str) -> None:
        """Read a page number in Roman letters, capital or small, whose spelling settles to the number printed.

        :param number: The number.
        :type number: str
        """
        page, frame = drawn(number)

        with NumberReader(page, SETTINGS) as numbers:
            read = numbers.read(frame)

        assert read is not None
        assert settled_number(read.text) == number

    @pytest.mark.parametrize('number', ['VIII', 'III', 'iii'])
    def test_a_roman_page_number_in_a_book_face_is_read_as_printed(self, number: str) -> None:
        """Read a Roman page number in a face with serifs, though Tesseract reads an i as an l in it and mixes its case.

        The reader gives the letters as Tesseract read them, and their spelling settles to the number printed.

        :param number: The number.
        :type number: str
        """
        page, frame = drawn(number, BOOK_FONT)

        with NumberReader(page, SETTINGS) as numbers:
            read = numbers.read(frame)

        assert read is not None
        assert settled_number(read.text) == number

    @pytest.mark.parametrize('scale', SCALES)
    def test_the_number_of_a_scanned_page_is_read_at_every_size(self, scale: float) -> None:
        """Read the number of the head of a scanned page drawn larger or smaller, as at another resolution of the scan.

        :param scale: How many times the page is drawn larger than it was scanned.
        :type scale: float
        """
        with Image.open(PAGE_HEAD) as scanned:
            page = scanned.resize(
                (round(scanned.width * scale), round(scanned.height * scale)), Image.Resampling.LANCZOS
            )

        with NumberReader(page, SETTINGS) as numbers:
            read = numbers.read(HEAD_NUMBER.scaled(scale))

        assert read is not None
        assert read.text == PRINTED_NUMBER

    def test_a_frame_drawn_loosely_round_a_number_reads_it(self) -> None:
        """Read the number in a frame twice as high as its digits and wider than its dashes, as a person may draw it."""
        loose = Rect(
            left=HEAD_NUMBER.left - HEAD_NUMBER.width * 2,
            top=HEAD_NUMBER.top - HEAD_NUMBER.height / 2,
            width=HEAD_NUMBER.width * 5,
            height=HEAD_NUMBER.height * 2,
        )

        with Image.open(PAGE_HEAD) as page, NumberReader(page, SETTINGS) as numbers:
            read = numbers.read_in(loose)

        assert read is not None
        assert read.text == PRINTED_NUMBER

    def test_a_frame_drawn_inside_the_digits_reads_the_number(self) -> None:
        """Read the number in a frame two pixels inside its digits on every side, as a hand may draw it."""
        tight = Rect(
            left=HEAD_NUMBER.left + CUT_PX,
            top=HEAD_NUMBER.top + CUT_PX,
            width=HEAD_NUMBER.width - 2 * CUT_PX,
            height=HEAD_NUMBER.height - 2 * CUT_PX,
        )

        with Image.open(PAGE_HEAD) as page, NumberReader(page, SETTINGS) as numbers:
            read = numbers.read_in(tight)

        assert read is not None
        assert read.text == PRINTED_NUMBER

    def test_a_number_between_dashes_is_read_with_the_frame_of_its_digits(self) -> None:
        """Read a number printed between dashes in the frame of its whole line, giving the frame of its digits alone."""
        page, frame = drawn('62')
        draw = ImageDraw.Draw(page)
        middle = int(frame.top + frame.height / 2)
        first = int(frame.left) - DASH_GAP - DASH_LENGTH
        last = int(frame.left + frame.width) + DASH_GAP

        for left in (first, last):
            draw.rectangle((left, middle, left + DASH_LENGTH, middle + DASH_THICKNESS), fill=INK)

        line = Rect(left=first, top=frame.top, width=last + DASH_LENGTH - first, height=frame.height)
        with NumberReader(page, SETTINGS) as numbers:
            read = numbers.read(line)

        assert read is not None
        assert read.text == '62'
        assert read.rect.left >= frame.left
        assert read.rect.left + read.rect.width <= frame.left + frame.width
