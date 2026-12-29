"""The reading of a page number in a rectangle of a page, with Tesseract set to read one line of digits.

A page number is a few digits or Roman letters on a line of its own. The reader first finds the glyphs of the number
in the rectangle, the ink of its height and the glyphs on their line, so the dashes and the rules printed beside a
number fall out. It crops them with some white round them, reads them with the English fast model limited to those
symbols, and keeps the read only when Tesseract is sure of it and the glyphs fit the number, so a word squeezed into
digits reads none. Layout reads the small blocks at the head and the foot of a page with it, and Recognition the blocks
Layout named page numbers, whose dashes and specks Tesseract would read as letters.
"""

import re
from typing import TYPE_CHECKING, Self, cast

import cv2
import numpy as np
from attrs import frozen
from tesserocr import PSM

from bookreviver.domain.geometry import Rect
from bookreviver.domain.step_settings import OcrLanguage
from bookreviver.plugins.kit.cv_image import WHITE
from bookreviver.plugins.kit.tess import FULL_CONFIDENCE, fast, tesseract, trained_folder

if TYPE_CHECKING:
    from collections.abc import Sequence
    from types import TracebackType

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
# A component of ink is a glyph of the number when its height is this close to the height of the rectangle, and the
# glyphs of one number lie no farther apart than the height of the rectangle, which a number of more digits than the
# rectangle runs on
MIN_GLYPH_SHARE: float = 0.5
MAX_GLYPH_SHARE: float = 1.5
# How many heights of the rectangle the glyphs of its number are looked for round it, across and up and down
ACROSS_REACH: float = 2.0
UPRIGHT_REACH: float = 1.0


@frozen(kw_only=True)
class ReadNumber:
    """A number read in a rectangle of a page.

    A word of Recognition has the same shape, but the kit imports no group of plugins, so the reader gives its own read,
    which Layout keeps the text of and Recognition makes a word of.

    :ivar text: The digits or the Roman letters.
    :ivar confidence: The mean confidence of Tesseract in the read, from 0 to 1.
    :ivar rect: The frame of the glyphs of the number, in the pixels of the page.
    """

    text: str
    confidence: float
    rect: Rect


def install_number_reader(settings: ProcessorSettings | None) -> None:
    """Download the trained data the number reader reads with, so a step later reads numbers without the network.

    :param settings: Processor installation settings.
    :type settings: ProcessorSettings | None
    :raises ConflictError: If no model directory was configured, or the file cannot be downloaded or verified.
    """
    trained_folder(settings, [fast(NUMBER_LANGUAGE)])


def _union(rects: Sequence[Rect]) -> Rect:
    """Give the frame of some rectangles.

    :param rects: The rectangles, at least one.
    :type rects: Sequence[Rect]
    :returns: The smallest rectangle holding them all.
    :rtype: Rect
    """
    left, top = min(r.left for r in rects), min(r.top for r in rects)
    right, bottom = max(r.left + r.width for r in rects), max(r.top + r.height for r in rects)
    return Rect(left=left, top=top, width=right - left, height=bottom - top)


def _beside(glyph: Rect, number: Rect, gap: float) -> bool:
    """Tell whether a glyph stands on the line of a number, no farther from it than a gap.

    :param glyph: The glyph.
    :type glyph: Rect
    :param number: The frame of the glyphs of the number so far.
    :type number: Rect
    :param gap: The widest gap between two glyphs of one number.
    :type gap: float
    :returns: Whether the glyph belongs to the number.
    :rtype: bool
    """
    on_line = glyph.top < number.top + number.height and number.top < glyph.top + glyph.height
    apart = max(glyph.left - (number.left + number.width), number.left - (glyph.left + glyph.width))
    return on_line and apart <= gap


class NumberReader:
    """Read rectangles of one page as page numbers, each rectangle once, opening Tesseract for the first of them."""

    def __init__(self, page: Image.Image, settings: ProcessorSettings | None) -> None:
        """Work on one page.

        :param page: The page.
        :type page: Image.Image
        :param settings: Where the trained data of Tesseract is kept.
        :type settings: ProcessorSettings | None
        """
        self._page = page.convert('L')
        self._settings = settings
        self._read: dict[tuple[int, int, int, int], ReadNumber | None] = {}
        self._opened: PyTessBaseAPI | None = None

    def __enter__(self) -> Self:
        """Begin the work on the page.

        :returns: The reader.
        :rtype: Self
        """
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc_value: BaseException | None, traceback: TracebackType | None
    ) -> None:
        """End the work on the page.

        :param exc_type: Type of the exception leaving the context, or None.
        :type exc_type: type[BaseException] | None
        :param exc_value: Exception leaving the context, or None.
        :type exc_value: BaseException | None
        :param traceback: Traceback of the exception leaving the context, or None.
        :type traceback: TracebackType | None
        """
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
        """Read the glyphs of a number in a rectangle of the page, once for each rectangle.

        :param rect: The rectangle, in the pixels of the page.
        :type rect: Rect
        :returns: The number and the frame of its glyphs, or None when no glyphs stand there, Tesseract is not sure of
                  a number, or the glyphs are too wide for it.
        :rtype: ReadNumber | None
        """
        bounds = rect.pixel_bounds(*self._page.size)

        if bounds not in self._read:
            glyphs = self._glyphs(rect)
            self._read[bounds] = None if glyphs is None else self._number(glyphs)
        return self._read[bounds]

    def _number(self, glyphs: Rect) -> ReadNumber | None:
        """Read the glyphs of a number with Tesseract and keep the read only when it is a number.

        :param glyphs: The frame of the glyphs, whose shape tells whether the number read fits them.
        :type glyphs: Rect
        :returns: The number, or None.
        :rtype: ReadNumber | None
        """
        margin = glyphs.height * READ_MARGIN
        bounds = Rect(
            left=glyphs.left - margin,
            top=glyphs.top - margin,
            width=glyphs.width + 2 * margin,
            height=glyphs.height + 2 * margin,
        ).pixel_bounds(*self._page.size)

        self._engine.SetImage(self._page.crop(bounds))
        text, confidence = self._engine.GetUTF8Text().strip(), self._engine.MeanTextConf()

        if confidence < MIN_CONFIDENCE or not NUMBER_TEXT.fullmatch(text):
            return None
        if glyphs.width > glyphs.height * (MAX_GLYPH_RATIO * len(text) + GLYPH_GAP):
            return None
        return ReadNumber(text=text, confidence=confidence / FULL_CONFIDENCE, rect=glyphs)

    def _glyphs(self, rect: Rect) -> Rect | None:
        """Find the glyphs of a number: the ink of the height of the rectangle in it, and the glyphs on their line.

        :param rect: The rectangle, in the pixels of the page.
        :type rect: Rect
        :returns: The frame of the glyphs, or None when no ink of their height stands in the rectangle or it misses the
                  page.
        :rtype: Rect | None
        """
        across, upright = rect.height * ACROSS_REACH, rect.height * UPRIGHT_REACH
        left, top, right, bottom = Rect(
            left=rect.left - across,
            top=rect.top - upright,
            width=rect.width + 2 * across,
            height=rect.height + 2 * upright,
        ).pixel_bounds(*self._page.size)
        if left >= right or top >= bottom:
            return None

        window = np.asarray(self._page, dtype=np.uint8)[top:bottom, left:right]
        _, ink = cv2.threshold(window, 0, WHITE, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)
        _, _, stats, _ = cv2.connectedComponentsWithStats(ink)

        glyphs = [
            Rect(left=left + int(x), top=top + int(y), width=int(w), height=int(h))
            for x, y, w, h, _ in stats[1:]
            if rect.height * MIN_GLYPH_SHARE <= h <= rect.height * MAX_GLYPH_SHARE
            and x > 0
            and x + w < right - left
            and y > 0
            and y + h < bottom - top
        ]

        number = [glyph for glyph in glyphs if glyph.intersects(rect)]
        while number:
            frame = _union(number)
            more = [g for g in glyphs if g not in number and _beside(g, frame, rect.height)]
            if not more:
                return frame
            number.extend(more)

        return None
