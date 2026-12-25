"""One reading of a page by Tesseract: the frame of each line in reading order and its words with how sure it is.

Every step of Recognition reads the page with Tesseract first. Its page layout analysis finds the blocks and the lines
of the page in the order they are read, which gives the frame each line lights up on the page. A step that reads with
Tesseract keeps its words, and a step that asks a vision model keeps the frames and compares the words of the model
with these to judge how sure it may be of them.
"""

from typing import TYPE_CHECKING, cast

from attrs import field, frozen
from tesserocr import PSM, iterate_level

from bookreviver.domain.geometry import Rect
from bookreviver.domain.text import FULL_CONFIDENCE, NO_CONFIDENCE, WORD_SEPARATOR
from bookreviver.plugins.kit import tess
from bookreviver.plugins.kit.tess import BLOCK_LEVEL, LINE_LEVEL, WORD_LEVEL

if TYPE_CHECKING:
    from PIL import Image
    from tesserocr import PyTessBaseAPI

# The full page layout analysis with recognition, which finds columns and blocks by the white space between them
AUTOMATIC = cast('PSM', PSM.AUTO)


@frozen(kw_only=True)
class SeenWord:
    """A word as Tesseract read it.

    :ivar text: The word with the punctuation that touches it.
    :ivar confidence: How sure Tesseract is of the word, from 0 to 1.
    """

    text: str
    confidence: float


@frozen(kw_only=True)
class SeenLine:
    """A line of a page as Tesseract read it.

    :ivar block: Number of the block of the line, from 0 in reading order.
    :ivar box: Frame of the line in the pixels of the image Tesseract read.
    :ivar words: The words of the line, left to right.
    """

    block: int
    box: Rect
    words: tuple[SeenWord, ...] = field(converter=tuple)

    @property
    def text(self) -> str:
        """The words of the line, one space apart."""
        return WORD_SEPARATOR.join(word.text for word in self.words)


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
    """Read a page with Tesseract and give its lines that hold words, in reading order.

    :param engine: The engine, with the trained data of the language of the page.
    :type engine: PyTessBaseAPI
    :param page: The image of the page, in shades of gray.
    :type page: Image.Image
    :param dpi: Resolution of the image, or None when unknown, which Tesseract then guesses from the size of the type.
    :type dpi: float | None
    :returns: The lines, each with at least one word.
    :rtype: list[SeenLine]
    """
    engine.SetPageSegMode(AUTOMATIC)
    engine.SetImage(page)
    if dpi is not None:
        engine.SetSourceResolution(round(dpi))

    if not engine.Recognize() or not (iterator := engine.GetIterator()):
        return []

    lines: list[_OpenLine] = []
    block = -1
    for item in iterate_level(iterator, WORD_LEVEL):
        # Recognition may reach a block that holds no word, whose text cannot be asked for
        if item.Empty(WORD_LEVEL):
            continue
        if item.IsAtBeginningOf(BLOCK_LEVEL) or block < 0:
            block += 1
        if item.IsAtBeginningOf(LINE_LEVEL) or not lines or lines[-1].block != block:
            left, top, right, bottom = item.BoundingBox(LINE_LEVEL)
            lines.append(_OpenLine(block=block, box=Rect(left=left, top=top, width=right - left, height=bottom - top)))
        text = (item.GetUTF8Text(WORD_LEVEL) or '').strip()
        if text:
            share = item.Confidence(WORD_LEVEL) / tess.FULL_CONFIDENCE
            confidence = min(max(share, NO_CONFIDENCE), FULL_CONFIDENCE)
            lines[-1].words.append(SeenWord(text=text, confidence=confidence))

    return [line.closed() for line in lines if line.words]
