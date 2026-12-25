"""The column of the lines of text of a page, told from its ink alone, and the marks that lie beside it.

The ink of a page is smeared with a small rectangle so the glyphs of a line join into one block (``Smear``). The lines
of text are rows of glyphs, every piece of ink about as tall as a glyph, and their column is where they lie
(``TextColumn``). Two kinds of ink are no content of the page.

A mark is a lone small block in a side margin beside the lines: a speck of dirt or a pencil cross, one or two pieces of
ink no larger than a glyph or two. Printed numbers in a margin, as the line numbers of a poem or the page numbers of a
table of contents, come in a series one above the other, and a word or a note printed in the margin is wider, so both
stay. A large initial is taller than a mark and stays as well.

A stroke is a line a reader drew from the text out into a margin: a piece of ink taller than a glyph with an ascender
and a descender, which starts on a line of text and reaches out of the column, with too little ink to be a picture, and
which encloses no other ink. A figure set above or below the lines touches no line of them. A frame printed round the
text or a circle round a caption encloses the print it frames, so it is no stroke either, while a loop of a pen in an
empty margin encloses nothing.

How tall a glyph is the page tells by the median height of its pieces of ink, so the rules follow the size of the print
and hold at any resolution of the scan.
"""

from typing import TYPE_CHECKING

import cv2
import numpy as np
from attrs import frozen

from bookreviver.plugins.kit.cv_image import odd_size

if TYPE_CHECKING:
    from numpy.typing import NDArray

    from bookreviver.plugins.kit.cv_image import Indices, Samples

# Size of the rectangle that smears the ink into blocks, as shares of the width and of the height of the page, and how
# many times it is applied
SMEAR_WIDTH_SHARE: float = 0.015
SMEAR_HEIGHT_SHARE: float = 0.006
SMEAR_ITERATIONS: int = 2
# How many glyph heights a piece of ink may measure from top to bottom and still be a glyph, and the most a mark may
# measure either way. A letter with an ascender and a descender, as ``ф``, is about twice the median height, while a
# stroke drawn across lines is many times it
STROKE_HEIGHTS: float = 2.5
# How many glyph heights wide a joined block is to be a line of text, which a word or two of a margin is not
LINE_MIN_HEIGHTS: float = 10.0
# The most ink a stroke holds, as a share of the area of the page, with the glyph it touches. A stroke drawn across a
# few lines holds a few tenths of a percent, while a picture, which a book sets inside the column anyway, holds more
STROKE_MAX_INK_SHARE: float = 0.005
# The fewest pieces of ink a block beside the column holds to be text: a word printed in the margin has several glyphs,
# a speck or a cross one or two
MIN_TEXT_PIECES: int = 3
# The value a flood fill of the outside of a piece leaves, which no pixel of the piece holds
OUTSIDE: int = 2


@frozen
class InkBlocks:
    """The connected blocks of a black and white image.

    :ivar labels: The label of the block of every pixel, 0 for the background.
    :ivar stats: The statistics of every block, one row each as OpenCV gives them, the background first.
    """

    labels: NDArray[np.intp]
    stats: Indices

    @classmethod
    def of(cls, ink: Samples) -> InkBlocks:
        """Label the connected blocks of an image.

        :param ink: The image as 255 on 0.
        :type ink: Samples
        :returns: The blocks.
        :rtype: InkBlocks
        """
        found, measured = cv2.connectedComponentsWithStats(ink, connectivity=8)[1:3]
        return cls(labels=np.asarray(found, dtype=np.intp), stats=np.asarray(measured, dtype=np.int_))


@frozen
class Smear:
    """The rectangle that smears the ink of a page into blocks, its sides shares of the page.

    :ivar kernel: The rectangle.
    """

    kernel: Samples

    @classmethod
    def of(cls, shape: tuple[int, ...]) -> Smear:
        """Size the rectangle for a page.

        :param shape: The shape of the image of the page, its height first.
        :type shape: tuple[int, ...]
        :returns: The smear.
        :rtype: Smear
        """
        size = (odd_size(SMEAR_WIDTH_SHARE * shape[1]), odd_size(SMEAR_HEIGHT_SHARE * shape[0]))
        return cls(kernel=np.asarray(cv2.getStructuringElement(cv2.MORPH_RECT, size), dtype=np.uint8))

    def blocks(self, ink: Samples) -> InkBlocks:
        """Smear the ink and label the blocks that come of it.

        :param ink: The ink as 255 on 0.
        :type ink: Samples
        :returns: The blocks.
        :rtype: InkBlocks
        """
        smeared = cv2.morphologyEx(ink, cv2.MORPH_CLOSE, self.kernel, iterations=SMEAR_ITERATIONS)
        return InkBlocks.of(np.asarray(smeared, dtype=np.uint8))


class TextColumn:
    """The lines of text of a page and their column, found on the ink of the page shrunk for the search of its frame."""

    def __init__(self, ink: Samples, glyph_height: float, smear: Smear) -> None:
        """Find the pieces of ink and join the ones of a glyph's height into lines, whose extent is the column.

        :param ink: The ink of the page as 255 on 0, cleaned of dust and of the edges of the sheet.
        :type ink: Samples
        :param glyph_height: The median height of a glyph in pixels of the same image.
        :type glyph_height: float
        :param smear: The rectangle that smears the glyphs into lines.
        :type smear: Smear
        """
        self._ink = ink
        self._pieces = InkBlocks.of(ink)
        self._glyph_height = glyph_height

        self._tall = self._pieces.stats[:, cv2.CC_STAT_HEIGHT] > STROKE_HEIGHTS * glyph_height
        self._tall[0] = False  # Label 0 is the background
        glyphs = np.where(self._tall[self._pieces.labels], 0, ink).astype(np.uint8)

        lines = smear.blocks(glyphs).stats[1:]
        self._lines = lines[lines[:, cv2.CC_STAT_WIDTH] >= LINE_MIN_HEIGHTS * glyph_height]

        # The rows of the page a line of text takes
        self._line_rows = np.zeros(ink.shape[0], dtype=np.bool_)
        for top, height in self._lines[:, [cv2.CC_STAT_TOP, cv2.CC_STAT_HEIGHT]]:
            self._line_rows[top : top + height] = True

    @property
    def found(self) -> bool:
        """Tell whether the page holds a line of text, without which there is no column to measure marks against.

        :returns: Whether a line was found.
        :rtype: bool
        """
        return len(self._lines) > 0

    def strokes(self) -> NDArray[np.bool_]:
        """Tell which pieces of ink are strokes of a pen that run from the column out into a margin.

        :returns: One flag for each piece, in the order of the labels of the ink, set for a stroke.
        :rtype: NDArray[np.bool_]
        """
        if not self.found:
            return np.zeros(len(self._pieces.stats), dtype=np.bool_)

        left, right = self._column()
        start = self._pieces.stats[:, cv2.CC_STAT_LEFT]
        end = start + self._pieces.stats[:, cv2.CC_STAT_WIDTH]
        reach = self._glyph_height
        crosses = ((start < left - reach) & (end > left)) | ((end > right + reach) & (start < right))
        light = self._pieces.stats[:, cv2.CC_STAT_AREA] < STROKE_MAX_INK_SHARE * self._ink.size

        strokes = crosses & self._tall & light
        for label in np.flatnonzero(strokes):
            strokes[label] = self._starts_on_a_line(int(label)) and not self._encloses_ink(int(label))
        return strokes

    def without(self, pieces: NDArray[np.bool_]) -> Samples:
        """Give the ink of the page with some of its pieces taken out.

        :param pieces: One flag for each piece, set for one to take out.
        :type pieces: NDArray[np.bool_]
        :returns: The ink as 255 on 0.
        :rtype: Samples
        """
        return np.where(pieces[self._pieces.labels], 0, self._ink).astype(np.uint8)

    def marks(self, blocks: InkBlocks) -> NDArray[np.bool_]:
        """Tell which blocks are lone small marks in a side margin beside the lines of text.

        :param blocks: The smeared blocks of the same image as the ink.
        :type blocks: InkBlocks
        :returns: One flag for each block, set for a mark that is no content.
        :rtype: NDArray[np.bool_]
        """
        if not self.found:
            return np.zeros(len(blocks.stats), dtype=np.bool_)

        left, right = self._column()
        top = self._lines[:, cv2.CC_STAT_TOP].min()
        bottom = (self._lines[:, cv2.CC_STAT_TOP] + self._lines[:, cv2.CC_STAT_HEIGHT]).max()

        stats = blocks.stats
        start, rise = stats[:, cv2.CC_STAT_LEFT], stats[:, cv2.CC_STAT_TOP]
        end, fall = start + stats[:, cv2.CC_STAT_WIDTH], rise + stats[:, cv2.CC_STAT_HEIGHT]
        beside = ((end <= left) | (start >= right)) & (fall > top) & (rise < bottom)

        size = STROKE_HEIGHTS * self._glyph_height
        small = (stats[:, cv2.CC_STAT_WIDTH] <= size) & (stats[:, cv2.CC_STAT_HEIGHT] <= size)
        candidates = beside & small & (self._pieces_in(blocks) < MIN_TEXT_PIECES)
        candidates[0] = False  # Label 0 is the background

        return candidates & ~self._in_series(stats, candidates)

    def _column(self) -> tuple[int, int]:
        """Give the first and the last column of pixels the lines of text take.

        :returns: The left of the leftmost line and the right of the rightmost one.
        :rtype: tuple[int, int]
        """
        start = self._lines[:, cv2.CC_STAT_LEFT]
        return int(start.min()), int((start + self._lines[:, cv2.CC_STAT_WIDTH]).max())

    def _starts_on_a_line(self, label: int) -> bool:
        """Tell whether a piece of ink has ink inside the column in the rows of a line of text.

        :param label: The label of the piece.
        :type label: int
        :returns: Whether the piece touches a line of text.
        :rtype: bool
        """
        left, right = self._column()
        rows, columns = np.nonzero(self._pieces.labels == label)
        return bool((self._line_rows[rows] & (columns >= left) & (columns < right)).any())

    def _encloses_ink(self, label: int) -> bool:
        """Tell whether a piece of ink closes round other ink, as a frame round the text or a circle round a caption.

        :param label: The label of the piece.
        :type label: int
        :returns: Whether another piece lies in a hole of this one.
        :rtype: bool
        """
        left, top, width, height = (int(value) for value in self._pieces.stats[label, :4])
        labels = self._pieces.labels[top : top + height, left : left + width]

        # The paper outside the piece is filled from a border of one pixel round its box, so what stays unfilled and is
        # not the piece lies in a hole of it
        own = np.pad((labels == label).astype(np.uint8), 1)
        cv2.floodFill(own, None, (0, 0), OUTSIDE)
        holes = own[1:-1, 1:-1] == 0

        return bool((holes & (labels > 0)).any())

    def _pieces_in(self, blocks: InkBlocks) -> Indices:
        """Count the pieces of ink each block holds.

        Every piece lies in one smeared block, which the closing only ever grows, so one pixel of each piece names it.

        :param blocks: The smeared blocks.
        :type blocks: InkBlocks
        :returns: The number of pieces in each block.
        :rtype: Indices
        """
        firsts = np.unique(self._pieces.labels.ravel(), return_index=True)[1][1:]
        return np.bincount(blocks.labels.ravel()[firsts], minlength=len(blocks.stats))

    def _in_series(self, stats: Indices, candidates: NDArray[np.bool_]) -> NDArray[np.bool_]:
        """Tell which candidate blocks stand in a series of two or more one above the other in the same margin.

        Printed numbers in a margin are set to a common left or right edge, which a lone speck shares with nothing.

        :param stats: The statistics of every block.
        :type stats: Indices
        :param candidates: Which blocks are small and beside the lines.
        :type candidates: NDArray[np.bool_]
        :returns: One flag for each block, set for one that shares an edge with another candidate.
        :rtype: NDArray[np.bool_]
        """
        start = stats[:, cv2.CC_STAT_LEFT]
        end = start + stats[:, cv2.CC_STAT_WIDTH]
        series = np.zeros(len(stats), dtype=np.bool_)

        for label in np.flatnonzero(candidates):
            others = candidates.copy()
            others[label] = False
            same_left = np.abs(start[others] - start[label]) <= self._glyph_height
            same_right = np.abs(end[others] - end[label]) <= self._glyph_height
            series[label] = bool((same_left | same_right).any())

        return series
