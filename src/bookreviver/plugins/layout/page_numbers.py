"""The page numbers of a page: the numbers read in its top and bottom bands, and the places the book prints them in.

A detector names a page number a running head, a footer or a line of text, and on a page of an old book it often joins
the number with the ornament it stands against. The step therefore reads the glyphs in the small blocks at the head and
the foot of the page as numbers with Tesseract, leaving out the dashes and the rules beside them, and keeps what it read
and where its glyphs stand in the data of the version. The book learns from those reads where its numbers stand
(``LayoutBook``), and hands the places back to the step, which then names the block it finds in a place a page number
and cuts a number joined to another block out of it, keeping only the parts of the block that hold ink. A number is
joined to a block when the detector drew one frame round both; ink of the number that touches the ink of the ornament
is not told apart.
"""

import re
from functools import cached_property
from typing import TYPE_CHECKING, Annotated, ClassVar, Final, Self, cast

import cv2
import numpy as np
from attrs import frozen
from PIL import Image, ImageOps
from pydantic import ConfigDict, Field
from tesserocr import PSM

from bookreviver.domain.geometry import Rect
from bookreviver.domain.layout import BlockKind
from bookreviver.domain.sides import PageSide
from bookreviver.domain.step_settings import OcrLanguage
from bookreviver.plugins.kit.base import Params, labelled
from bookreviver.plugins.kit.cv_image import WHITE
from bookreviver.plugins.kit.heron import Block
from bookreviver.plugins.kit.tess import tesseract

if TYPE_CHECKING:
    from collections.abc import Sequence
    from types import TracebackType

    from tesserocr import PyTessBaseAPI

    from bookreviver.ports.processing import ProcessorSettings

# Whether the step names page numbers by the book when its parameters do not say, which is the default of the step
DEFAULT_BOOK_PAGE_NUMBERS: Final[bool] = True
# Digits and Roman numerals are read alike in every language, and English knows the letters of the Roman ones
NUMBER_LANGUAGE: OcrLanguage = OcrLanguage.ENG
NUMBER_SYMBOLS: str = '0123456789IVXLCivxlc'
# Tesseract takes the i and the l of a Roman number for the digit 1, so a Roman number may hold one
NUMBER_TEXT: re.Pattern[str] = re.compile(r'\d{1,4}|[1ivxlc]{1,8}', re.IGNORECASE)
# Tesseract takes the i and the l of a Roman number for each other and for the digit 1, so the three are one glyph
# when a read is compared with the number a page prints
ALIKE: Final[dict[int, str]] = str.maketrans({'1': 'i', 'l': 'i'})
WHITELIST_VARIABLE: str = 'tessedit_char_whitelist'
# A number is read as one line of text
ONE_LINE = cast('PSM', PSM.SINGLE_LINE)
# The least mean confidence of Tesseract, from 0 to 100, at which a read is a number and not a word squeezed into digits
MIN_CONFIDENCE: float = 60.0
# A glyph of a number, the x of a Roman one included, is at most this many times as wide as it is high, and the glyphs
# of a number may be wider than that by this share of their height, the slack of a frame round them
MAX_GLYPH_RATIO: float = 1.1
READ_MARGIN: float = 0.25
# The heights in pixels the glyphs are read at, the next when one gives no number, and the blank paper left round them.
# Tesseract is unsure of digits much larger than a line of text at 300 dpi and of glyphs close to the edge of the image
READ_HEIGHTS: Final[tuple[int, ...]] = (32, 24)
READ_BORDER: Final[int] = 16
# Where a page number may stand: within this share of the height of the page from its top or its bottom, no higher
# than this share of the height of the page and no wider than this share of its width
EDGE_SHARE: float = 0.15
MAX_HEIGHT_SHARE: float = 0.05
MAX_WIDTH_SHARE: float = 0.25
# The kinds a detector gives a page number
NUMBER_KINDS: frozenset[BlockKind] = frozenset(
    {BlockKind.PAGE_NUMBER, BlockKind.PAGE_HEADER, BlockKind.PAGE_FOOTER, BlockKind.TEXT}
)
# A component of ink is a glyph of the number when its height is this close to the height of the place, and the glyphs
# of one number lie no farther apart than the height of the place, which a number of more digits than the place runs on
MIN_GLYPH_SHARE: float = 0.5
MAX_GLYPH_SHARE: float = 1.5
# How many heights of the place the glyphs of its number are looked for round it, across and up and down
ACROSS_REACH: float = 2.0
UPRIGHT_REACH: float = 1.0
# The score of a number the book pass named, which the editor needs to offer to pin it
BOOK_SCORE: float = 1.0
# The least share of the pixels of a part of a block cut round a number that is ink, below which the part is blank paper
MIN_INK_SHARE: float = 0.01


@frozen
class NumberRead:
    """A number read on a page.

    :ivar text: The number, as Tesseract read it.
    :ivar rect: The frame of its glyphs, in the pixels of the run.
    """

    text: str
    rect: Rect

    @classmethod
    def accepted(cls, text: str, confidence: float, rect: Rect) -> Self | None:
        """Keep what Tesseract read in the frame of some glyphs only when it is a number that fits them.

        :param text: What Tesseract read.
        :type text: str
        :param confidence: The mean confidence of Tesseract in it, from 0 to 100.
        :type confidence: float
        :param rect: The frame of the glyphs, whose shape tells whether the number read fits them.
        :type rect: Rect
        :returns: The read, or None when Tesseract is not sure of it, it is not a number or the glyphs are too wide
                  for it.
        :rtype: Self | None
        """
        if confidence < MIN_CONFIDENCE or not NUMBER_TEXT.fullmatch(text):
            return None
        if rect.width > rect.height * (MAX_GLYPH_RATIO * len(text) + READ_MARGIN):
            return None
        return cls(text, rect)


class NumberPlace(Params):
    """Where the pages of one side of a book print their number, as shares of the width and the height of a page.

    :ivar side: The side of the book the pages lie on.
    :ivar left: Left edge, as a share of the width.
    :ivar top: Top edge, as a share of the height.
    :ivar width: Width, as a share of the width.
    :ivar height: Height, as a share of the height.
    """

    model_config = ConfigDict(title='Page number place')

    side: Annotated[PageSide, labelled(PageSide)] = Field(title='Side')
    left: float = Field(ge=0, le=1, title='Left')
    top: float = Field(ge=0, le=1, title='Top')
    width: float = Field(gt=0, le=1, title='Width')
    height: float = Field(gt=0, le=1, title='Height')

    @classmethod
    def of(cls, side: PageSide, rect: Rect, size: tuple[float, float]) -> Self:
        """Give the place of a rectangle on a page of one side and of a size.

        :param side: The side of the book the page lies on.
        :type side: PageSide
        :param rect: The rectangle, in the pixels of the page.
        :type rect: Rect
        :param size: Width and height of the page.
        :type size: tuple[float, float]
        :returns: The place.
        :rtype: Self
        """
        width, height = size
        return cls(
            side=side,
            left=rect.left / width,
            top=rect.top / height,
            width=rect.width / width,
            height=rect.height / height,
        )

    def on(self, width: float, height: float) -> Rect:
        """Give the rectangle of the place on a page of a size.

        :param width: Width of the page.
        :type width: float
        :param height: Height of the page.
        :type height: float
        :returns: The rectangle, in the pixels of the page.
        :rtype: Rect
        """
        return Rect(
            left=self.left * width, top=self.top * height, width=self.width * width, height=self.height * height
        )


def same_number(read: str, label: str) -> bool:
    """Tell whether a number read is the number a page prints, whatever its case and with i, l and 1 taken as one.

    :param read: The number as Tesseract read it.
    :type read: str
    :param label: The number the page prints.
    :type label: str
    :returns: Whether the two are the same number.
    :rtype: bool
    """
    return read.casefold().translate(ALIKE) == label.casefold().translate(ALIKE)


def _covers(pinned: Rect, place: Rect) -> bool:
    """Tell whether a pinned block covers the middle of a place, which makes the place the person's to name.

    :param pinned: The pinned block.
    :type pinned: Rect
    :param place: The place.
    :type place: Rect
    :returns: Whether the block holds the middle of the place.
    :rtype: bool
    """
    middle_x, middle_y = place.left + place.width / 2, place.top + place.height / 2
    return (
        pinned.left <= middle_x <= pinned.left + pinned.width and pinned.top <= middle_y <= pinned.top + pinned.height
    )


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


def trimmed(block: Block, number: Rect) -> list[Block]:
    """Cut a number out of a block, keeping every part of the block round it.

    :param block: The block the number is joined to.
    :type block: Block
    :param number: The number, in the pixels of the block.
    :type number: Rect
    :returns: The parts of the block above the number, below it, and left and right of it on its rows, without the
              ones nothing is left of.
    :rtype: list[Block]
    """
    rect = block.rect
    right, bottom = rect.left + rect.width, rect.top + rect.height
    number_right, number_bottom = number.left + number.width, number.top + number.height
    rows_top, rows_bottom = max(number.top, rect.top), min(number_bottom, bottom)

    # Each part as its left, top, right and bottom, so that the parts share no pixel
    parts = [
        (rect.left, rect.top, right, min(number.top, bottom)),
        (rect.left, max(number_bottom, rect.top), right, bottom),
        (rect.left, rows_top, min(number.left, right), rows_bottom),
        (max(number_right, rect.left), rows_top, right, rows_bottom),
    ]

    return [
        Block(block.kind, Rect(left=left, top=top, width=last_x - left, height=last_y - top), block.score)
        for left, top, last_x, last_y in parts
        if last_x > left and last_y > top
    ]


class PageNumbers:
    """The numbers at the head and the foot of one page, read with Tesseract, and the places the book gave the step.

    :cvar READ_KEY: Key of the number of a read in the data of the version.
    :cvar RECT_KEY: Key of the frame of a read in the data of the version.
    """

    READ_KEY: ClassVar[str] = 'text'
    RECT_KEY: ClassVar[str] = 'rect'

    def __init__(
        self,
        page: Image.Image,
        places: Sequence[NumberPlace],
        side: PageSide | None,
        settings: ProcessorSettings | None,
    ) -> None:
        """Work on one page.

        :param page: The page, at the scale of the run.
        :type page: Image.Image
        :param places: Where the book prints its numbers, none while the book has not given them.
        :type places: Sequence[NumberPlace]
        :param side: The side of the book the page lies on, whose places are the ones of the page.
        :type side: PageSide | None
        :param settings: Where the trained data of Tesseract is kept.
        :type settings: ProcessorSettings | None
        """
        self._page = page.convert('L')
        self._places = [place.on(*page.size) for place in places if place.side is side]
        self._settings = settings
        self._read: dict[tuple[int, int, int, int], NumberRead | None] = {}
        self._opened: PyTessBaseAPI | None = None

    def __enter__(self) -> Self:
        """Begin the work on the page.

        :returns: The page numbers.
        :rtype: Self
        """
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc_value: BaseException | None, traceback: TracebackType | None
    ) -> None:
        """End Tesseract when the page read a number with it.

        :param exc_type: Type of the exception leaving the context, or None.
        :type exc_type: type[BaseException] | None
        :param exc_value: Exception leaving the context, or None.
        :type exc_value: BaseException | None
        :param traceback: Traceback of the exception leaving the context, or None.
        :type traceback: TracebackType | None
        """
        if self._opened is not None:
            self._opened.End()

    @property
    def _engine(self) -> PyTessBaseAPI:
        """Open Tesseract the first time the page reads a number, to read every number of it.

        :returns: The engine, set to read one line of digits and Roman letters.
        :rtype: PyTessBaseAPI
        """
        if self._opened is None:
            self._opened = tesseract(self._settings, NUMBER_LANGUAGE)
            self._opened.SetPageSegMode(ONE_LINE)
            self._opened.SetVariable(WHITELIST_VARIABLE, NUMBER_SYMBOLS)
        return self._opened

    @cached_property
    def _dark(self) -> np.ndarray:
        """Find the ink of the whole page once, whose threshold a blank part of it cannot shift.

        :returns: The ink of the page, white on black.
        :rtype: np.ndarray
        """
        _, ink = cv2.threshold(
            np.asarray(self._page, dtype=np.uint8), 0, WHITE, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU
        )
        return ink

    def named(self, found: list[Block], pinned: Sequence[Block]) -> list[Block]:
        """Name the block in each place of the book a page number, cutting the number out of a block it is joined to.

        A place whose middle a pinned block covers is the person's to name and is left as it is.

        :param found: The blocks found on the page, in the pixels of the run.
        :type found: list[Block]
        :param pinned: The blocks a person placed, in the same pixels.
        :type pinned: Sequence[Block]
        :returns: The found blocks with the numbers of the places named.
        :rtype: list[Block]
        """
        blocks = list(found)
        for place in self._places:
            if not any(_covers(block.rect, place) for block in pinned):
                blocks = self._in_place(blocks, place)
        return blocks

    def reads(self, blocks: Sequence[Block], scale: float) -> list[dict[str, object]]:
        """Read every block that may be a page number, as the data of the version keeps it.

        :param blocks: The blocks of the page, in the pixels of the run.
        :type blocks: Sequence[Block]
        :param scale: Ratio of the pixels of the version to the pixels of the run.
        :type scale: float
        :returns: The frame of the glyphs in the pixels of the version and the number of each block read as one.
        :rtype: list[dict[str, object]]
        """
        found = (self.read(block.rect) for block in blocks if self._candidate(block))
        return [
            {self.RECT_KEY: number.rect.scaled(scale).to_data(), self.READ_KEY: number.text}
            for number in found
            if number is not None
        ]

    def read(self, rect: Rect) -> NumberRead | None:
        """Read the glyphs of a number in a rectangle of the page, once for each rectangle.

        The glyphs are the ink of the height of the rectangle, so a dash or a rule beside a number is not read with
        it.

        :param rect: The rectangle, in the pixels of the run.
        :type rect: Rect
        :returns: The number and the frame of its glyphs, or None when no glyphs stand there, Tesseract is not sure of
                  a number, or the glyphs are too wide for it.
        :rtype: NumberRead | None
        """
        bounds = rect.pixel_bounds(*self._page.size)

        if bounds not in self._read:
            number = self._ink(rect)
            self._read[bounds] = None if number is None else self._text(number)
        return self._read[bounds]

    def _text(self, number: Rect) -> NumberRead | None:
        """Read the glyphs of a number with Tesseract and keep the read only when it is a number.

        The glyphs are scaled to each of the heights in turn and framed in the same blank paper, since Tesseract is
        unsure of digits far larger or smaller than a line of text and of glyphs close to the edge of the image.

        :param number: The frame of the glyphs, whose shape tells whether the number read fits them.
        :type number: Rect
        :returns: The number, or None.
        :rtype: NumberRead | None
        """
        # Only the glyphs are cropped and the margin is of blank paper, so a dash or a frame close to them is not read
        glyphs = self._page.crop(number.pixel_bounds(*self._page.size))
        paper = int(np.asarray(glyphs, dtype=np.uint8).max())

        # The glyphs are read at a height of their own, whatever the size of the scan
        for height in READ_HEIGHTS:
            width = max(1, round(glyphs.width * height / glyphs.height))
            sized = glyphs.resize((width, height), Image.Resampling.LANCZOS)
            self._engine.SetImage(ImageOps.expand(sized, border=READ_BORDER, fill=paper))
            read = NumberRead.accepted(self._engine.GetUTF8Text().strip(), self._engine.MeanTextConf(), number)
            if read is not None:
                return read

        return None

    def _candidate(self, block: Block) -> bool:
        """Tell whether a block is small enough and close enough to the head or the foot of the page to be its number.

        :param block: The block.
        :type block: Block
        :returns: Whether it may be the page number.
        :rtype: bool
        """
        width, height = self._page.size
        rect = block.rect
        middle = rect.top + rect.height / 2
        return (
            block.kind in NUMBER_KINDS
            and rect.height <= height * MAX_HEIGHT_SHARE
            and rect.width <= width * MAX_WIDTH_SHARE
            and (middle <= height * EDGE_SHARE or middle >= height * (1 - EDGE_SHARE))
        )

    def _in_place(self, blocks: list[Block], place: Rect) -> list[Block]:
        """Name the number in one place, renaming the block that holds it alone or cutting it out of a larger one.

        The glyphs of the number are cut out of every other block they meet, since a detector may find a number apart
        and also inside the ornament it stands against.

        :param blocks: The blocks of the page.
        :type blocks: list[Block]
        :param place: The place, in the pixels of the run.
        :type place: Rect
        :returns: The blocks with the number of the place named, or unchanged when no number stands there.
        :rtype: list[Block]
        """
        inside = [block for block in blocks if block.rect.intersects(place)]
        alone = next((b for b in inside if self._candidate(b) and self.read(b.rect) is not None), None)
        found = self.read(place if alone is None else alone.rect)
        if found is None:
            return blocks

        number = found.rect
        others = [b for b in blocks if b is not alone]
        kept = [b for b in others if not b.rect.intersects(number)]
        kept.extend(
            part for b in others if b.rect.intersects(number) for part in trimmed(b, number) if self._printed(part.rect)
        )
        return [*kept, Block(BlockKind.PAGE_NUMBER, number if alone is None else alone.rect, BOOK_SCORE)]

    def _printed(self, rect: Rect) -> bool:
        """Tell whether a part of a block holds ink, so a part of blank paper round a number is not kept as a block.

        :param rect: The part, in the pixels of the run.
        :type rect: Rect
        :returns: Whether at least the least share of its pixels is ink.
        :rtype: bool
        """
        left, top, right, bottom = rect.pixel_bounds(*self._page.size)
        area = (right - left) * (bottom - top)
        return area > 0 and int(np.count_nonzero(self._dark[top:bottom, left:right])) >= MIN_INK_SHARE * area

    def _ink(self, place: Rect) -> Rect | None:
        """Find the glyphs of a number in a place: ink of the height of the place in it, and the glyphs on its line.

        :param place: The place, in the pixels of the run.
        :type place: Rect
        :returns: The frame of the glyphs, or None when no ink of their height stands in the place or it misses the
                  page.
        :rtype: Rect | None
        """
        across, upright = place.height * ACROSS_REACH, place.height * UPRIGHT_REACH
        left, top, right, bottom = Rect(
            left=place.left - across,
            top=place.top - upright,
            width=place.width + 2 * across,
            height=place.height + 2 * upright,
        ).pixel_bounds(*self._page.size)
        if left >= right or top >= bottom:
            return None

        window = np.asarray(self._page, dtype=np.uint8)[top:bottom, left:right]
        _, ink = cv2.threshold(window, 0, WHITE, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)
        _, _, stats, _ = cv2.connectedComponentsWithStats(ink)

        glyphs = [
            Rect(left=left + int(x), top=top + int(y), width=int(w), height=int(h))
            for x, y, w, h, _ in stats[1:]
            if place.height * MIN_GLYPH_SHARE <= h <= place.height * MAX_GLYPH_SHARE
            and x > 0
            and x + w < right - left
            and y > 0
            and y + h < bottom - top
        ]

        number = [glyph for glyph in glyphs if glyph.intersects(place)]
        while number:
            frame = _union(number)
            more = [g for g in glyphs if g not in number and _beside(g, frame, place.height)]
            if not more:
                return frame
            number.extend(more)

        return None
