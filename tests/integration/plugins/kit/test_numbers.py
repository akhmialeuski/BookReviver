"""Tests for the number reader of the kit, which reads a page number with Tesseract.

The numbers are drawn in the font Pillow ships so the tests need no font of the system. Its capital I has no serifs and
is read as a small L, so the Roman numbers drawn are ones Tesseract can tell apart in it.
"""

import pytest
from PIL import Image, ImageDraw, ImageFont

from bookreviver.domain.geometry import Rect
from bookreviver.plugins.kit.numbers import NumberReader
from bookreviver.ports.processing import ProcessorSettings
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

pytestmark = pytest.mark.skipif(not NUMBER_MODEL.is_file(), reason=NUMBER_MISSING)


def drawn(number: str) -> tuple[Image.Image, Rect]:
    """Draw a number on a page of its own.

    :param number: The number.
    :type number: str
    :returns: The page and the frame of the number on it.
    :rtype: tuple[Image.Image, Rect]
    """
    page = Image.new('L', PAGE_SIZE, PAPER)
    draw = ImageDraw.Draw(page)
    font = ImageFont.load_default(size=FONT_SIZE)
    draw.text(NUMBER_AT, number, fill=INK, font=font)
    left, top, right, bottom = draw.textbbox(NUMBER_AT, number, font=font)
    return page, Rect(left=left, top=top, width=right - left, height=bottom - top)


class TestNumberReader:
    """Tests for NumberReader.read."""

    @pytest.mark.parametrize('number', ['XIV', 'LXV', 'xii', 'xiv'])
    def test_a_roman_page_number_is_read(self, number: str) -> None:
        """Read a page number in Roman letters, capital or small, as it is printed.

        :param number: The number.
        :type number: str
        """
        page, frame = drawn(number)

        with NumberReader(page, SETTINGS) as numbers:
            read = numbers.read(frame)

        assert read is not None
        assert read.text == number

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
