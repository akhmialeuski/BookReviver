"""The reading of a page number in a rectangle of a page, with Tesseract set to read one line of digits.

A page number is a few digits or Roman letters on a line of its own. The reader crops the rectangle with some white
round it, reads it with the English fast model limited to those symbols, and keeps the read only when Tesseract is sure
of it and its glyphs fit the rectangle, so a word squeezed into digits or a frame far wider than its number reads none.
Layout reads the small blocks at the head and the foot of a page with it, and Recognition the blocks Layout named page
numbers, whose dashes and specks Tesseract would read as letters.
"""

import re
from typing import TYPE_CHECKING, Self, cast

from attrs import frozen
from tesserocr import PSM

from bookreviver.domain.geometry import Rect
from bookreviver.domain.step_settings import OcrLanguage
from bookreviver.plugins.kit.tess import FULL_CONFIDENCE, fast, tesseract, trained_folder

if TYPE_CHECKING:
    from PIL import Image
    from tesserocr import PyTessBaseAPI

    from bookreviver.ports.processing import ProcessorSettings

# Digits and Roman numerals are read alike in every language, and English knows the letters of the Roman ones
NUMBER_LANGUAGE: OcrLanguage = OcrLanguage.ENG
NUMBER_SYMBOLS: str = '0123456789IVXLCivxlc'
NUMBER_TEXT: re.Pattern[str] = re.compile(r'\d{1,4}|[ivxlc]{1,8}', re.IGNORECASE)
WHITELIST_VARIABLE: str = 'tessedit_char_whitelist'
# A number is read as one line of text
ONE_LINE = cast('PSM', PSM.SINGLE_LINE)
# The least mean confidence of Tesseract, from 0 to 100, at which a read is a number and not a word squeezed into digits
MIN_CONFIDENCE: float = 60.0
# A glyph of a number is at most this many times as wide as it is high, and a gap of this share of the height is left
MAX_GLYPH_RATIO: float = 1.0
GLYPH_GAP: float = 0.25
# The white read round the frame of a number, as a share of its height. Tesseract misreads a number cut closer or
# farther: with a quarter of its height round it, it reads the 29 at the head of a page scanned at 200 dpi as 99, and
# with 0.4 of it, it reads no 62 cut out of an ornament on a page drawn at half its size. This margin alone reads every
# number of the tests and of six pages of that book.
READ_MARGIN: float = 0.35


@frozen(kw_only=True)
class ReadNumber:
    """A number read in a rectangle of a page.

    A word of Recognition has the same shape, but the kit imports no group of plugins, so the reader gives its own read,
    which Layout keeps the text of and Recognition makes a word of.

    :ivar text: The digits or the Roman letters.
    :ivar confidence: The mean confidence of Tesseract in the read, from 0 to 1.
    """

    text: str
    confidence: float


def install_number_reader(settings: ProcessorSettings | None) -> None:
    """Download the trained data the number reader reads with, so a step later reads numbers without the network.

    :param settings: Processor installation settings.
    :type settings: ProcessorSettings | None
    :raises ConflictError: If no model directory was configured, or the file cannot be downloaded or verified.
    """
    trained_folder(settings, [fast(NUMBER_LANGUAGE)])


class NumberReader:
    """Read rectangles of one page as page numbers, each rectangle once, opening Tesseract for the first of them."""

    def __init__(self, page: Image.Image, settings: ProcessorSettings | None) -> None:
        """Work on one page.

        :param page: The page, in shades of gray.
        :type page: Image.Image
        :param settings: Where the trained data of Tesseract is kept.
        :type settings: ProcessorSettings | None
        """
        self._page = page
        self._settings = settings
        self._read: dict[tuple[int, int, int, int], ReadNumber | None] = {}
        self._opened: PyTessBaseAPI | None = None

    def __enter__(self) -> Self:
        """Begin the work on the page.

        :returns: The reader.
        :rtype: Self
        """
        return self

    def __exit__(self, *_: object) -> None:
        """End the work on the page."""
        self.close()

    def close(self) -> None:
        """End Tesseract when the reader read a number with it."""
        if self._opened is not None:
            self._opened.End()
            self._opened = None

    @property
    def _engine(self) -> PyTessBaseAPI:
        """Open Tesseract the first time the reader reads a number, to read every number of the page.

        :returns: The engine, set to read one line of digits and Roman letters.
        :rtype: PyTessBaseAPI
        """
        if self._opened is None:
            self._opened = tesseract(self._settings, NUMBER_LANGUAGE)
            self._opened.SetPageSegMode(ONE_LINE)
            self._opened.SetVariable(WHITELIST_VARIABLE, NUMBER_SYMBOLS)
        return self._opened

    def read(self, rect: Rect) -> ReadNumber | None:
        """Read a rectangle of the page as a page number, once for each rectangle.

        :param rect: The rectangle, in the pixels of the page.
        :type rect: Rect
        :returns: The number, or None when Tesseract is not sure of one or the ink is too wide for its glyphs.
        :rtype: ReadNumber | None
        """
        margin = rect.height * READ_MARGIN
        bounds = Rect(
            left=rect.left - margin,
            top=rect.top - margin,
            width=rect.width + 2 * margin,
            height=rect.height + 2 * margin,
        ).pixel_bounds(*self._page.size)

        if bounds not in self._read:
            self._read[bounds] = self._number(bounds, rect)
        return self._read[bounds]

    def _number(self, bounds: tuple[int, int, int, int], rect: Rect) -> ReadNumber | None:
        """Read the pixels of a rectangle with Tesseract and keep the read only when it is a number.

        :param bounds: The pixels to read, the rectangle with a margin round it.
        :type bounds: tuple[int, int, int, int]
        :param rect: The rectangle, whose shape tells whether the glyphs read fit it.
        :type rect: Rect
        :returns: The number, or None.
        :rtype: ReadNumber | None
        """
        left, top, right, bottom = bounds
        if left >= right or top >= bottom:
            return None

        self._engine.SetImage(self._page.crop(bounds))
        text, confidence = self._engine.GetUTF8Text().strip(), self._engine.MeanTextConf()

        if confidence < MIN_CONFIDENCE or not NUMBER_TEXT.fullmatch(text):
            return None
        if rect.width > rect.height * (MAX_GLYPH_RATIO * len(text) + GLYPH_GAP):
            return None
        return ReadNumber(text=text, confidence=confidence / FULL_CONFIDENCE)
