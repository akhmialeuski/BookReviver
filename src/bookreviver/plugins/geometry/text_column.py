"""The column of the lines of text of a page, told from its ink alone, and the marks that lie beside it.

The ink of a page is smeared with a small rectangle so the glyphs of a line join into one block (``Smear``). The lines
of text are rows of glyphs, every piece of ink about as tall as a glyph and no lower than half of one, so a row of
specks of dust makes no line, and their column is where they lie (``TextColumn``). Two kinds of ink are no content of
the page.

A mark is a lone small block in a side margin beside the lines, between the first and the last of them: a speck of dirt,
one or two pieces of ink no larger than a glyph or two, or a cross or a tick a reader drew, which spans a line or two
and is drawn with a line so thin that its ink fills little of its box. The first and the last line are often the running
head and the foot of the page, whose number stands on their row past the column, so nothing on those rows is a mark,
even where the lines join in the smear into one block. A single line set apart from every other line keeps its row as
well, since it is a running head or a foot under a stamp or an inscription. A small cross about a line tall may fill a
little more of its box than a larger one, since the pencil line keeps its width. A pencil line breaks where the pencil
was light, so a drawn mark may come in more pieces than a speck, but they follow one another along the line drawn, while
a short note printed in the margin sets its glyphs side by side on a row. Printed numbers in a margin, as the line
numbers of a poem or the page numbers of a table of contents, come in a series one above the other with the other small
print beside the lines, and a word or a note printed in the margin is wider, so both stay. The letters of a title set
with wide spacing are each as small as a speck, but they stand side by side on one row, so they stay too. A large
initial is taller than a speck and printed solid, so it stays as well.

A stroke is a line a reader drew from the text out into a margin: a piece of ink taller than a glyph with an ascender
and a descender, which starts on a line of text and reaches out of the column, with too little ink to be a picture and
too little to fill a fifth of its own box as a printed letter does, and which encloses no other ink. A figure set above
or below the lines touches no line of them. A frame printed round the text or a circle round a caption encloses the
print it frames, so it is no stroke either, while a loop of a pen in an empty margin encloses nothing. A line of a pen
drawn almost level is no taller than a glyph, but as wide as a line of text with far less ink than print, so it is a
stroke too.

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
# The most a mark drawn by a reader may measure either way, in glyph heights: about two lines of text, as a cross or a
# tick spans
DRAWN_MARK_HEIGHTS: float = 5.0
# The largest share of its box the ink of a drawn mark fills. A line of a pen or a pencil leaves most of the box of a
# cross or a tick empty, a tenth or so, while a glyph of print fills about half of its box and a short printed word
# with the space between its glyphs a quarter or more
DRAWN_MARK_MAX_FILL: float = 0.2
# A smaller mark, about a line tall as a reader's cross often is, may fill a little more of its box, since a pencil line
# keeps its width as the cross shrinks. The lightest capitals of a serif face fill a fifth to a quarter of their box, so
# a lone capital of that height may be taken for such a mark, while a hanging initial is taller
SMALL_MARK_HEIGHTS: float = 3.5
SMALL_MARK_MAX_FILL: float = 0.26
# How many glyph heights wide a joined block is to be a line of text, which a word or two of a margin is not
LINE_MIN_HEIGHTS: float = 10.0
# The least height of a piece of ink that makes part of a line, as a share of the height of a glyph. A row of specks
# of dust that the smear joins is as wide as a line, but its pieces are lower than any glyph
GLYPH_MIN_SHARE: float = 0.5
# The most ink a piece as wide as a line of text may hold, as a share of the area of a band one glyph high along it.
# A line of a pen drawn almost level is that wide, but thin, while a word of print fills about half of such a band
LEVEL_STROKE_MAX_INK: float = 0.35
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
    :ivar ink: How many pixels of ink every block holds, the background first. Without an image of the ink apart the
               background counts its own area, and counted from the ink it holds none, so only the blocks are read.
    """

    labels: NDArray[np.intp]
    stats: Indices
    ink: Indices

    @classmethod
    def of(cls, image: Samples, ink: Samples | None = None) -> InkBlocks:
        """Label the connected blocks of an image and count the ink each one holds.

        :param image: The image as 255 on 0.
        :type image: Samples
        :param ink: The ink the image was made of, as 255 on 0, when it is not the image itself.
        :type ink: Samples | None
        :returns: The blocks.
        :rtype: InkBlocks
        """
        found, measured = cv2.connectedComponentsWithStats(image, connectivity=8)[1:3]
        labels = np.asarray(found, dtype=np.intp)
        stats = np.asarray(measured, dtype=np.int_)
        if ink is None:
            return cls(labels=labels, stats=stats, ink=stats[:, cv2.CC_STAT_AREA])

        counted = np.bincount(labels.ravel(), weights=(ink > 0).ravel(), minlength=len(stats))
        return cls(labels=labels, stats=stats, ink=counted.astype(np.int_))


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
        return InkBlocks.of(np.asarray(smeared, dtype=np.uint8), ink=ink)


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

        stats = self._pieces.stats
        wide, area = stats[:, cv2.CC_STAT_WIDTH], stats[:, cv2.CC_STAT_AREA]
        # A pen line drawn almost level is no taller than a glyph, but as wide as a line of text and far lighter
        self._level = (wide >= LINE_MIN_HEIGHTS * glyph_height) & (area < LEVEL_STROKE_MAX_INK * glyph_height * wide)
        self._tall = (stats[:, cv2.CC_STAT_HEIGHT] > STROKE_HEIGHTS * glyph_height) | self._level
        self._tall[0] = False  # Label 0 is the background

        # The lines are made of glyphs alone, so neither a stroke nor a row of specks lengthens or adds one
        grains = stats[:, cv2.CC_STAT_HEIGHT] < GLYPH_MIN_SHARE * glyph_height
        grains[0] = False  # Label 0 is the background
        lines = smear.blocks(self.without(self._tall | grains)).stats[1:]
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

        area = self._pieces.stats[:, cv2.CC_STAT_AREA]
        box = self._pieces.stats[:, cv2.CC_STAT_WIDTH] * self._pieces.stats[:, cv2.CC_STAT_HEIGHT]
        # A line drawn by hand leaves most of its box empty, while a printed letter, such as an initial that hangs in
        # the margin, fills about half of it
        light = (area < STROKE_MAX_INK_SHARE * self._ink.size) & ((area < DRAWN_MARK_MAX_FILL * box) | self._level)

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

    def marks(self, blocks: InkBlocks, kept: NDArray[np.bool_]) -> NDArray[np.bool_]:
        """Tell which blocks are lone marks in a side margin beside the lines of text.

        :param blocks: The smeared blocks of the same image as the ink.
        :type blocks: InkBlocks
        :param kept: Which blocks hold enough ink to be content at all. A speck too faint for that is no print, so it
                     forms no series with a mark.
        :type kept: NDArray[np.bool_]
        :returns: One flag for each block, set for a mark that is no content.
        :rtype: NDArray[np.bool_]
        """
        if not self.found:
            return np.zeros(len(blocks.stats), dtype=np.bool_)

        stats = blocks.stats
        width, height = stats[:, cv2.CC_STAT_WIDTH], stats[:, cv2.CC_STAT_HEIGHT]
        beside = self._beside(stats)
        candidates = beside & kept

        owners = self._owners(blocks)
        speck = self._within(stats, STROKE_HEIGHTS) & (np.bincount(owners, minlength=len(stats)) < MIN_TEXT_PIECES)
        fill = np.where(self._within(stats, SMALL_MARK_HEIGHTS), SMALL_MARK_MAX_FILL, DRAWN_MARK_MAX_FILL)
        thin = self._within(stats, DRAWN_MARK_HEIGHTS) & (blocks.ink < fill * width * height)
        thin[0] = False  # Label 0 is the background
        drawn = thin & ~self._rows_of_text(blocks, owners, candidates & thin)

        candidates &= speck | drawn
        candidates[0] = False  # Label 0 is the background

        # The small print beside the lines that a series of numbers is set with: every block a glyph may be, but for a
        # mark drawn by hand, which a reader repeats at no common edge of the print
        numbers = beside & kept & (height <= STROKE_HEIGHTS * self._glyph_height) & ~(drawn & ~speck)
        numbers[0] = False  # Label 0 is the background
        printed = self._in_series(stats, numbers) | self._in_spaced_row(stats, speck & kept)

        return candidates & ~(speck & printed)

    def _beside(self, stats: Indices) -> NDArray[np.bool_]:
        """Tell which blocks lie in a side margin, between the first and the last line of text.

        :param stats: The statistics of every block.
        :type stats: Indices
        :returns: One flag for each block, set for one wholly outside the column and on no row of the first or the last
                  line.
        :rtype: NDArray[np.bool_]
        """
        left, right = self._column()
        tops = self._lines[:, cv2.CC_STAT_TOP]
        bottoms = tops + self._lines[:, cv2.CC_STAT_HEIGHT]
        # The bottom of the first line and the top of the last, between which a block lies on no row of either. Lines
        # set close may join in the smear into one block, whose rows of the first and the last line are as tall as a
        # glyph with an ascender and a descender
        reach = STROKE_HEIGHTS * self._glyph_height
        first = min(bottoms[tops.argmin()], tops.min() + reach)
        last = max(tops[bottoms.argmax()], bottoms.max() - reach)

        start, rise = stats[:, cv2.CC_STAT_LEFT], stats[:, cv2.CC_STAT_TOP]
        end, fall = start + stats[:, cv2.CC_STAT_WIDTH], rise + stats[:, cv2.CC_STAT_HEIGHT]
        beside = ((end <= left) | (start >= right)) & (rise >= first) & (fall <= last)

        # A single line that stands apart from every other line is a running head or a foot under a stamp or an
        # inscription that the page holds beyond it, so the number on its row is no mark either
        single = bottoms - tops <= reach
        for top, bottom in zip(tops[single], bottoms[single], strict=True):
            near = (bottoms > top - reach) & (tops < bottom + reach) & ((tops >= bottom) | (bottoms <= top))
            if not near.any():
                beside &= (rise >= bottom) | (fall <= top)

        return beside

    def _within(self, stats: Indices, heights: float) -> NDArray[np.bool_]:
        """Tell which blocks measure no more than some glyph heights either way.

        :param stats: The statistics of every block.
        :type stats: Indices
        :param heights: The most glyph heights a block may measure.
        :type heights: float
        :returns: One flag for each block, set for one that small.
        :rtype: NDArray[np.bool_]
        """
        size = heights * self._glyph_height
        return (stats[:, cv2.CC_STAT_WIDTH] <= size) & (stats[:, cv2.CC_STAT_HEIGHT] <= size)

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

    def _owners(self, blocks: InkBlocks) -> Indices:
        """Tell the smeared block each piece of ink lies in.

        Every piece lies in one smeared block, which the closing only ever grows, so one pixel of each piece names it.

        :param blocks: The smeared blocks.
        :type blocks: InkBlocks
        :returns: The label of the block of every piece, the background left out.
        :rtype: Indices
        """
        firsts = np.unique(self._pieces.labels.ravel(), return_index=True)[1][1:]
        return blocks.labels.ravel()[firsts]

    def _rows_of_text(self, blocks: InkBlocks, owners: Indices, among: NDArray[np.bool_]) -> NDArray[np.bool_]:
        """Tell which blocks hold a row of text: as many pieces side by side as the shortest word has glyphs.

        A row of the page that crosses that many pieces of one block crosses glyphs set on a line, while the pieces of
        a line drawn in pencil follow one another along it.

        :param blocks: The smeared blocks.
        :type blocks: InkBlocks
        :param owners: The label of the block of every piece.
        :type owners: Indices
        :param among: Which blocks to look at.
        :type among: NDArray[np.bool_]
        :returns: One flag for each block, set for one that holds a row of text.
        :rtype: NDArray[np.bool_]
        """
        tops = self._pieces.stats[1:, cv2.CC_STAT_TOP]
        bottoms = tops + self._pieces.stats[1:, cv2.CC_STAT_HEIGHT]
        rows = np.zeros(len(blocks.stats), dtype=np.bool_)

        for label in np.flatnonzero(among):
            mine = owners == label
            if np.count_nonzero(mine) < MIN_TEXT_PIECES:
                continue

            # Each piece adds one to the rows it covers, so the running sum is how many pieces a row crosses
            start = blocks.stats[label, cv2.CC_STAT_TOP]
            crossed = np.zeros(blocks.stats[label, cv2.CC_STAT_HEIGHT] + 1, dtype=np.int_)
            np.add.at(crossed, tops[mine] - start, 1)
            np.add.at(crossed, bottoms[mine] - start, -1)
            rows[label] = np.cumsum(crossed).max() >= MIN_TEXT_PIECES

        return rows

    def _in_series(self, stats: Indices, members: NDArray[np.bool_]) -> NDArray[np.bool_]:
        """Tell which blocks stand in a series of two or more one above the other in the same margin.

        Printed numbers in a margin are set to a common left or right edge, which a lone speck shares with nothing.

        :param stats: The statistics of every block.
        :type stats: Indices
        :param members: Which blocks may form a series: the small print beside the lines.
        :type members: NDArray[np.bool_]
        :returns: One flag for each block, set for a member that shares an edge with another member.
        :rtype: NDArray[np.bool_]
        """
        start = stats[:, cv2.CC_STAT_LEFT]
        end = start + stats[:, cv2.CC_STAT_WIDTH]
        series = np.zeros(len(stats), dtype=np.bool_)

        for label in np.flatnonzero(members):
            others = members.copy()
            others[label] = False
            same_left = np.abs(start[others] - start[label]) <= self._glyph_height
            same_right = np.abs(end[others] - end[label]) <= self._glyph_height
            series[label] = bool((same_left | same_right).any())

        return series

    @staticmethod
    def _in_spaced_row(stats: Indices, specks: NDArray[np.bool_]) -> NDArray[np.bool_]:
        """Tell which specks stand on a row with as many specks as the shortest word has glyphs.

        The letters of a title set with wide spacing do not join in the smear, so each is a block as small as a speck,
        but they stand side by side on one row, which lone specks do not.

        :param stats: The statistics of every block.
        :type stats: Indices
        :param specks: Which blocks are as small as a speck and hold enough ink to be content.
        :type specks: NDArray[np.bool_]
        :returns: One flag for each block, set for a speck on such a row.
        :rtype: NDArray[np.bool_]
        """
        tops = stats[:, cv2.CC_STAT_TOP]
        bottoms = tops + stats[:, cv2.CC_STAT_HEIGHT]
        spaced = np.zeros(len(stats), dtype=np.bool_)

        for label in np.flatnonzero(specks):
            row = specks & (np.minimum(bottoms, bottoms[label]) > np.maximum(tops, tops[label]))
            spaced[label] = np.count_nonzero(row) >= MIN_TEXT_PIECES

        return spaced
