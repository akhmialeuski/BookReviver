"""One reading of a page by Tesseract: the frame of each line in reading order and its words with how sure it is.

Every step of Recognition reads the page with Tesseract first. Its page layout analysis finds the blocks and the lines
of the page in the order they are read, which gives the frame each line lights up on the page. A step that reads with
Tesseract keeps its words, and a step that asks a vision model keeps the frames and compares the words of the model
with these to judge how sure it may be of them.
"""

import statistics
from typing import TYPE_CHECKING, cast

import attrs
from attrs import field, frozen
from PIL import Image
from tesserocr import PSM, iterate_level

from bookreviver.domain.geometry import Rect
from bookreviver.domain.text import FULL_CONFIDENCE, NO_CONFIDENCE, WORD_SEPARATOR
from bookreviver.plugins.kit import tess
from bookreviver.plugins.kit.tess import BLOCK_LEVEL, LINE_LEVEL, WORD_LEVEL

if TYPE_CHECKING:
    from tesserocr import PyResultIterator, PyTessBaseAPI

# The full page layout analysis with recognition, which finds columns and blocks by the white space between them
AUTOMATIC = cast('PSM', PSM.AUTO)
# The median x-height in pixels below which a page is read again enlarged, the one it is enlarged to, the most it is
# enlarged, and the least x-height the enlargement is measured from, so a page of specks is not blown up without end
SHARP_X_HEIGHT: float = 20.0
TARGET_X_HEIGHT: float = 26.0
MAX_ENLARGEMENT: float = 4.0
MIN_X_HEIGHT: float = 1.0
# The keys of the measures of a line that ``RowAttributes`` of tesserocr gives
ROW_HEIGHT: str = 'row_height'
ASCENDERS: str = 'ascenders'
DESCENDERS: str = 'descenders'


@frozen(kw_only=True)
class SeenWord:
    """A word as Tesseract read it.

    :ivar text: The word with the punctuation that touches it.
    :ivar confidence: How sure Tesseract is of the word, from 0 to 1.
    :ivar box: Frame of the word in the pixels of the image Tesseract read.
    """

    text: str
    confidence: float
    box: Rect


def _words_tuple(words: list[SeenWord] | tuple[SeenWord, ...]) -> tuple[SeenWord, ...]:
    """Keep the words of a line as a tuple, whatever sequence they were given in.

    attrs reads the signature of a converter when it builds the class, so the annotation names only types that exist
    at runtime.

    :param words: The words.
    :type words: list[SeenWord] | tuple[SeenWord, ...]
    :returns: The words as a tuple.
    :rtype: tuple[SeenWord, ...]
    """
    return tuple(words)


@frozen(kw_only=True)
class SeenLine:
    """A line of a page as Tesseract read it.

    :ivar block: Number of the block of the line, from 0 in reading order.
    :ivar box: Frame of the line in the pixels of the image Tesseract read.
    :ivar words: The words of the line, left to right.
    """

    block: int
    box: Rect
    words: tuple[SeenWord, ...] = field(converter=_words_tuple)

    @property
    def text(self) -> str:
        """The words of the line, one space apart."""
        return WORD_SEPARATOR.join(word.text for word in self.words)

    def scaled(self, factor: float) -> SeenLine:
        """Give the line with its frame and the frames of its words in the pixels of an image of another size.

        :param factor: Size of the other image over the size of the image Tesseract read.
        :type factor: float
        :returns: The line in the pixels of the other image.
        :rtype: SeenLine
        """
        words = [attrs.evolve(word, box=word.box.scaled(factor)) for word in self.words]
        return attrs.evolve(self, box=self.box.scaled(factor), words=words)


@frozen(kw_only=True)
class _OpenLine:
    """A line whose words are still being read.

    :ivar block: Number of the block of the line.
    :ivar box: Frame of the line.
    :ivar words: The words read so far, which the reading appends to.
    """

    block: int
    box: Rect
    words: list[SeenWord] = field(factory=list)

    def closed(self) -> SeenLine:
        """Give the line once its words are read.

        :returns: The line.
        :rtype: SeenLine
        """
        return SeenLine(block=self.block, box=self.box, words=self.words)


def read_page(engine: PyTessBaseAPI, page: Image.Image, dpi: float | None) -> list[SeenLine]:
    """Read a page with Tesseract, enlarged first when its letters are too small, and give its lines that hold words.

    The FAQ of Tesseract puts the x-height of a well read page at about 20 pixels, the height of a small x at 10 points
    and 300 dots per inch, and finds the LSTM engine inaccurate above about 30. A page whose median x-height is below
    ``SHARP_X_HEIGHT``, such as a small scan of a small type, is read again enlarged so that its x-height is
    ``TARGET_X_HEIGHT``, at most ``MAX_ENLARGEMENT`` times, and the frames are given back in the pixels of the page.

    :param engine: The engine, with the trained data of the language of the page.
    :type engine: PyTessBaseAPI
    :param page: The image of the page, in shades of gray.
    :type page: Image.Image
    :param dpi: Resolution of the image, or None when unknown, which Tesseract then guesses from the size of the type.
    :type dpi: float | None
    :returns: The lines in reading order, each with at least one word, framed in the pixels of ``page``.
    :rtype: list[SeenLine]
    """
    lines, x_heights = _read(engine, page, dpi)
    if not x_heights or (x_height := statistics.median(x_heights)) >= SHARP_X_HEIGHT:
        return lines

    factor = min(TARGET_X_HEIGHT / max(x_height, MIN_X_HEIGHT), MAX_ENLARGEMENT)
    size = (round(page.width * factor), round(page.height * factor))
    enlarged = page.resize(size, Image.Resampling.LANCZOS)
    sharp, _ = _read(engine, enlarged, None if dpi is None else dpi * factor)
    return [line.scaled(1 / factor) for line in sharp]


def _read(engine: PyTessBaseAPI, page: Image.Image, dpi: float | None) -> tuple[list[SeenLine], list[float]]:
    """Read a page with Tesseract as it is.

    :param engine: The engine, with the trained data of the language of the page.
    :type engine: PyTessBaseAPI
    :param page: The image of the page, in shades of gray.
    :type page: Image.Image
    :param dpi: Resolution of the image, or None when unknown.
    :type dpi: float | None
    :returns: The lines that hold words, in reading order, and the x-height Tesseract measured on each line it found.
    :rtype: tuple[list[SeenLine], list[float]]
    """
    engine.SetPageSegMode(AUTOMATIC)
    engine.SetImage(page)
    if dpi is not None:
        engine.SetSourceResolution(round(dpi))

    if not engine.Recognize() or not (iterator := engine.GetIterator()):
        return [], []

    found = _PageLines()
    for item in iterate_level(iterator, WORD_LEVEL):
        found.take(item)
    return found.lines(), found.x_heights


class _PageLines:
    """The lines of a page as the words of Tesseract come, in reading order.

    :ivar x_heights: The x-height Tesseract measured on each line it found.
    """

    def __init__(self) -> None:
        """Start a page with no line."""
        self.x_heights: list[float] = []
        self._lines: list[_OpenLine] = []
        self._block = -1

    def take(self, item: PyResultIterator) -> None:
        """Put the word an iterator of Tesseract stands on into its line, opening the line where it starts one.

        :param item: The iterator, at a word.
        :type item: PyResultIterator
        """
        # Recognition may reach a block that holds no word, whose text cannot be asked for
        if item.Empty(WORD_LEVEL):
            return

        if item.IsAtBeginningOf(BLOCK_LEVEL) or self._block < 0:
            self._block += 1

        if item.IsAtBeginningOf(LINE_LEVEL) or not self._lines or self._lines[-1].block != self._block:
            left, top, right, bottom = item.BoundingBox(LINE_LEVEL)
            box = Rect(left=left, top=top, width=right - left, height=bottom - top)
            self._lines.append(_OpenLine(block=self._block, box=box))
            row = item.RowAttributes()
            # The row height spans the ascenders and the descenders, whose depth Tesseract gives as a negative number
            self.x_heights.append(row[ROW_HEIGHT] - row[ASCENDERS] + row[DESCENDERS])

        if text := (item.GetUTF8Text(WORD_LEVEL) or '').strip():
            share = item.Confidence(WORD_LEVEL) / tess.FULL_CONFIDENCE
            confidence = min(max(share, NO_CONFIDENCE), FULL_CONFIDENCE)
            left, top, right, bottom = item.BoundingBox(WORD_LEVEL)
            box = Rect(left=left, top=top, width=right - left, height=bottom - top)
            self._lines[-1].words.append(SeenWord(text=text, confidence=confidence, box=box))

    def lines(self) -> list[SeenLine]:
        """Give the lines that hold words.

        :returns: The lines, in reading order.
        :rtype: list[SeenLine]
        """
        return [line.closed() for line in self._lines if line.words]
