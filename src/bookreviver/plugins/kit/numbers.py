"""The reading of a page number in a rectangle of a page, with Tesseract set to read one line of digits.

A page number is a few digits or Roman letters on a line of its own. The reader first finds the glyphs of the number
in the rectangle, the ink of its height and the glyphs on their line, so the dashes and the rules printed beside a
number fall out. It crops them with some white round them, brings the crop to one height of the glyphs, since what
Tesseract reads in a crop changes with its size, reads it with the English fast model limited to those symbols, and
keeps the read only when Tesseract is sure of it, the read is a well formed number and the glyphs fit it, so a word
squeezed into digits reads none. A Roman number is given in one case, as the domain writes it. Layout reads the small
blocks at the head and the foot of a page with it, and Recognition the blocks Layout named page numbers, whose dashes
and specks Tesseract would read as letters, in a frame a person may have drawn loosely round the number.
"""

import re
from typing import TYPE_CHECKING, Self, cast

import cv2
import numpy as np
from attrs import frozen
from PIL import Image
from tesserocr import PSM

from bookreviver.domain.geometry import Rect
from bookreviver.domain.page_label_rules import ROMAN_MAX, LabelStyle
from bookreviver.domain.step_settings import OcrLanguage
from bookreviver.plugins.kit.cv_image import WHITE
from bookreviver.plugins.kit.tess import FULL_CONFIDENCE, fast, tesseract, trained_folder

if TYPE_CHECKING:
    from types import TracebackType

    from tesserocr import PyTessBaseAPI

    from bookreviver.ports.processing import ProcessorSettings

# Digits and Roman numerals are read alike in every language, and English knows the letters of the Roman ones
NUMBER_LANGUAGE: OcrLanguage = OcrLanguage.ENG
NUMBER_SYMBOLS: str = '0123456789IVXLCivxlc'
# Tesseract takes the i and the l of a Roman number for the digit 1, so a Roman number may hold one
NUMBER_TEXT: re.Pattern[str] = re.compile(r'\d{1,4}|[1ivxlc]{1,8}', re.IGNORECASE)
# Every Roman number, in small letters, a read in Roman letters must spell
NUMERALS: frozenset[str] = frozenset(LabelStyle.ROMAN_LOWER.write(number) for number in range(1, ROMAN_MAX + 1))
# The small letter Tesseract reads for a capital I without serifs, the digit it reads for an i, and the letter both
# stand for
LOOKALIKE_L: str = 'l'
LOOKALIKE_ONE: str = '1'
ROMAN_ONE: str = 'i'
# The letters whose small and capital shapes differ, which tell the case of a Roman number. V, X and C look alike in
# both cases, and a small l stands for an i of either case, so without these the first letter gives the case.
SMALL_LETTERS: frozenset[str] = frozenset('i')
CAPITAL_LETTERS: frozenset[str] = frozenset('IL')
WHITELIST_VARIABLE: str = 'tessedit_char_whitelist'
# A number is read as one line of text
ONE_LINE = cast('PSM', PSM.SINGLE_LINE)
# The least mean confidence of Tesseract, from 0 to 100, at which a read is a number and not a word squeezed into digits
MIN_CONFIDENCE: float = 60.0
# A glyph of a number, the x of a Roman one included, is at most this many times as wide as it is high, and a gap of
# this share of the height is left
MAX_GLYPH_RATIO: float = 1.1
GLYPH_GAP: float = 0.25
# The white read round the frame of a number, as a share of its height, with the ink beside the glyphs made white and
# the crop brought to READ_HEIGHT. With a quarter of the height round it, Tesseract reads the 29 at the head of a page
# scanned at 200 dpi as 99 at five of eight scales from a half to three times its size, and with 0.35 it reads 29 at
# all of them, and every number of the tests.
READ_MARGIN: float = 0.35
# The height in pixels the glyphs of a number are brought to before the read, whatever the resolution of the scan
READ_HEIGHT: int = 30
# A component of ink is a glyph of the number when its height is this close to the height of the rectangle, and the
# glyphs of one number lie no farther apart than the height of the rectangle, which a number of more digits than the
# rectangle runs on
MIN_GLYPH_SHARE: float = 0.5
MAX_GLYPH_SHARE: float = 1.5
# How many heights of a frame drawn round a number its ink is looked for round it, so a frame drawn a little inside the
# digits still finds them, and the least share of a piece of that ink that lies in the frame for it to be the number's
INK_REACH: float = 1.0
MIN_INSIDE_SHARE: float = 0.5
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

    @classmethod
    def accepted(cls, text: str, confidence: float, rect: Rect) -> Self | None:
        """Keep what Tesseract read in the frame of some glyphs only when it is a number that fits them.

        The read keeps the letters Tesseract gave. Layout compares it with the numbers of the pages around, taking the
        letters that look alike as one, and Recognition settles its spelling with ``settled_number`` before it writes
        it into the text, so a small Roman number whose l may be an i, such as xl, is still a number here.

        :param text: What Tesseract read.
        :type text: str
        :param confidence: The mean confidence of Tesseract in it, from 0 to 100.
        :type confidence: float
        :param rect: The frame of the glyphs, whose shape tells whether the number read fits them.
        :type rect: Rect
        :returns: The number, or None when Tesseract is not sure of it, it is made of no digits or Roman letters, or
                  the glyphs are too wide for it.
        :rtype: Self | None
        """
        if confidence < MIN_CONFIDENCE or not NUMBER_TEXT.fullmatch(text):
            return None
        if rect.width > rect.height * (MAX_GLYPH_RATIO * len(text) + GLYPH_GAP):
            return None
        return cls(text=text, confidence=confidence / FULL_CONFIDENCE, rect=rect)


def install_number_reader(settings: ProcessorSettings | None) -> None:
    """Download the trained data the number reader reads with, so a step later reads numbers without the network.

    :param settings: Processor installation settings.
    :type settings: ProcessorSettings | None
    :raises ConflictError: If no model directory was configured, or the file cannot be downloaded or verified.
    """
    trained_folder(settings, [fast(NUMBER_LANGUAGE)])


def settled_number(text: str) -> str | None:
    """Take a read for a number only when it spells one, giving a Roman number in one case.

    :param text: The read, digits or Roman letters.
    :type text: str
    :returns: The digits as read, the Roman number in the case its letters of two shapes tell, else in the case of its
              first letter, or None when the letters spell no Roman number, or spell one only with a letter in both
              cases, which is a letter read twice such as xX for X.
    :rtype: str | None
    """
    if text.isdigit():
        return text

    spellings = {
        text.replace(LOOKALIKE_ONE, ROMAN_ONE).casefold(),
        text.replace(LOOKALIKE_L, ROMAN_ONE).replace(LOOKALIKE_ONE, ROMAN_ONE).casefold(),
    }
    found = [spelt for spelt in spellings if spelt in NUMERALS]
    if len(found) != 1 or any(letter.swapcase() != letter and letter.swapcase() in text for letter in text):
        return None

    [numeral] = found
    if SMALL_LETTERS.intersection(text):
        return numeral
    if CAPITAL_LETTERS.intersection(text) or text[0].isupper():
        return numeral.upper()

    return numeral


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

    def read_in(self, frame: Rect) -> ReadNumber | None:
        """Read the number in a frame drawn round it however loosely, measured by the ink that lies mostly in the frame.

        The ink is looked for ``INK_REACH`` heights of the frame round it, so a frame drawn a little inside the digits
        still finds them whole. The tallest piece of ink that lies at least ``MIN_INSIDE_SHARE`` in the frame is a glyph
        of the number, since the dashes and the specks round a number are lower than its glyphs, and the number is
        read from it as from a tight frame.

        :param frame: The frame, in the pixels of the page.
        :type frame: Rect
        :returns: The number and the frame of its glyphs, or None when no ink lies mostly in the frame or no number is
                  read from the tallest piece of it.
        :rtype: ReadNumber | None
        """
        reach = frame.height * INK_REACH
        window = Rect(
            left=frame.left - reach,
            top=frame.top - reach,
            width=frame.width + 2 * reach,
            height=frame.height + 2 * reach,
        )
        inside = [ink for ink in self._ink(window) if frame.shared_area(ink) >= ink.area * MIN_INSIDE_SHARE]
        tallest = max(inside, key=lambda ink: ink.height, default=None)
        return None if tallest is None else self.read(tallest)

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

        crop = self._cleaned(bounds, glyphs)
        factor = READ_HEIGHT / glyphs.height
        size = (max(1, round(crop.width * factor)), max(1, round(crop.height * factor)))

        self._engine.SetImage(crop.resize(size, Image.Resampling.LANCZOS))
        return ReadNumber.accepted(self._engine.GetUTF8Text().strip(), self._engine.MeanTextConf(), glyphs)

    def _glyphs(self, rect: Rect) -> Rect | None:
        """Find the glyphs of a number: the ink of the height of the rectangle in it, and the glyphs on their line.

        :param rect: The rectangle, in the pixels of the page.
        :type rect: Rect
        :returns: The frame of the glyphs, or None when no ink of their height stands in the rectangle or it misses the
                  page.
        :rtype: Rect | None
        """
        across, upright = rect.height * ACROSS_REACH, rect.height * UPRIGHT_REACH
        reach = Rect(
            left=rect.left - across,
            top=rect.top - upright,
            width=rect.width + 2 * across,
            height=rect.height + 2 * upright,
        )
        glyphs = [
            ink
            for ink in self._ink(reach)
            if rect.height * MIN_GLYPH_SHARE <= ink.height <= rect.height * MAX_GLYPH_SHARE
        ]

        number = [glyph for glyph in glyphs if glyph.intersects(rect)]
        while number:
            frame = Rect.enclosing(number)
            more = [g for g in glyphs if g not in number and _beside(g, frame, rect.height)]
            if not more:
                return frame
            number.extend(more)

        return None

    def _cleaned(self, bounds: tuple[int, int, int, int], glyphs: Rect) -> Image.Image:
        """Crop the glyphs of a number with the white round them, the ink beside the glyphs made white.

        The white round the glyphs reaches the dashes or the specks printed close beside a number, which Tesseract
        would read with it. Ink above and below the glyphs stays, since the dot of a small i lies there.

        :param bounds: The bounds of the crop in the pixels of the page, left, top, right and bottom.
        :type bounds: tuple[int, int, int, int]
        :param glyphs: The frame of the glyphs, in the pixels of the page.
        :type glyphs: Rect
        :returns: The crop, with no ink beside the glyphs of the number.
        :rtype: Image.Image
        """
        left, top, _, _ = bounds
        pixels = np.asarray(self._page.crop(bounds), dtype=np.uint8).copy()
        _, ink = cv2.threshold(pixels, 0, WHITE, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)
        count, labels, stats, _ = cv2.connectedComponentsWithStats(ink)

        for label in range(1, count):
            x, y, w, h, _ = stats[label]
            piece = Rect(left=left + int(x), top=top + int(y), width=int(w), height=int(h))
            if piece.left < glyphs.left or piece.left + piece.width > glyphs.left + glyphs.width:
                pixels[labels == label] = WHITE

        return Image.fromarray(pixels)

    def _ink(self, window: Rect) -> list[Rect]:
        """Find the pieces of ink that lie whole in a window of the page.

        :param window: The window, in the pixels of the page.
        :type window: Rect
        :returns: The frame of each piece of ink that touches no edge of the window, none when it misses the page.
        :rtype: list[Rect]
        """
        left, top, right, bottom = window.pixel_bounds(*self._page.size)
        if left >= right or top >= bottom:
            return []

        pixels = np.asarray(self._page, dtype=np.uint8)[top:bottom, left:right]
        _, ink = cv2.threshold(pixels, 0, WHITE, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)
        _, _, stats, _ = cv2.connectedComponentsWithStats(ink)

        return [
            Rect(left=left + int(x), top=top + int(y), width=int(w), height=int(h))
            for x, y, w, h, _ in stats[1:]
            if x > 0 and x + w < right - left and y > 0 and y + h < bottom - top
        ]
