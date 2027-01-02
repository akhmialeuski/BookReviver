"""Where each line of a page stands and the size of its type, worked out from the frames the lines have on the page.

A page is set line for line, so a line is set in its own frame, and what is left to choose is its alignment and its
size. A block of text, such as a paragraph or a column, has the left and right edges of its lines. A line that reaches
the right edge of its block was justified by the printer, so it is justified to its frame. A line that stops short of
it, such as the last line of a paragraph, is set flush left in its frame, and a line alone in its block, such as a
heading or a page number, is centred in its frame, as is a line that stands as far from both edges of its block, so a
face a little narrower than the one printed leaves it where it was.

The size of the body type is the size at which the lines of the page fill their frames. Each line of a few words is
measured: its frame over its width at one point is the largest size it fits at. A justified line had its spaces
stretched, so it fits a size a little larger than it was printed in, while a line set flush left fits the size it was
printed in. The sizes are grouped by the share of one another a block snaps within, and the low quantile of the group
most lines fall into is the body type of the page, so notes in smaller type below the text, or caught in the same block
as it, leave the body type as it is. A block of lines, such as a paragraph or a note, is measured the same way, and is
set in the body type when it fits within that share of it and in its own size otherwise, which keeps a heading large and
a note small. No line is set larger than it fits, so no line runs out of its frame, and a line given a text of another
spelling, which is wider when it spells the old i with the wider modern letter, is set no larger than its new text fits.
A justified line that fits a size much larger than its block lacks some of the words printed in its frame, since the
spaces between its words would have to be wider than a printer sets them, so it is set flush left and counted, and the
page is marked for a look.
"""

from bisect import bisect_right
from statistics import median, quantiles
from typing import TYPE_CHECKING

from attrs import evolve, frozen

from bookreviver.domain.typesetting import LineAlign, SetLine

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from bookreviver.domain.text import ReadLine

# A line reaches an edge of its block when it ends within this share of the height of a line of the page from it
EDGE_REACH: float = 0.5
# The fewest words a line has for its size to measure the body type, since a line of one or two words is set loose
MIN_BODY_WORDS: int = 3
# The share of the sizes of the measured lines below which the body type lies, and the number of shares it is one of
BODY_QUANTILE: int = 1
BODY_QUANTILES: int = 4
# A block is set in the body type when the size its lines fit is within this share of it, and the lines whose sizes lie
# within this share of the smallest of them are one group of the same type
BODY_SNAP: float = 0.12
# A justified line that fits a size larger than its block by more than this share has gaps too wide for spaces between
# its words, so its text lacks some of the words printed in its frame, and it is set flush left and marked
LOOSE_SHARE: float = 0.3
# The ink of a line is at least as tall as its capitals, this share of the size of its type, which bounds the size of a
# line of few letters, such as a Roman numeral
MIN_INK_SHARE: float = 0.6


@frozen(kw_only=True)
class SetLines:
    """The lines of a page as set, and how many of them were too loose to justify.

    :ivar lines: The set lines in reading order.
    :ivar loose: Number of lines whose text fills their frame only with gaps too wide, which lack some words.
    """

    lines: tuple[SetLine, ...]
    loose: int


class PageSetter:
    """Sets the lines of one page, from their frames on the image and their widths in the typeface.

    :ivar lines: The lines of the page in reading order.
    :ivar fits: For each line, the size in points at which it fills the width of its frame.
    :ivar points_per_pixel: Points of the paper in a pixel of the image.
    """

    def __init__(self, lines: Sequence[ReadLine], *, widths: Sequence[float], points_per_pixel: float) -> None:
        """Measure what each line fits.

        :param lines: The lines of the page in reading order, their frames in the pixels of the image.
        :type lines: Sequence[ReadLine]
        :param widths: The width of each line set in the typeface at one point, in points.
        :type widths: Sequence[float]
        :param points_per_pixel: Points of the paper in a pixel of the image.
        :type points_per_pixel: float
        """
        self.lines = tuple(lines)
        self.points_per_pixel = points_per_pixel
        self.fits = [
            min(line.box.width * points_per_pixel / width, line.box.height * points_per_pixel / MIN_INK_SHARE)
            for line, width in zip(self.lines, widths, strict=True)
        ]
        self._reach = EDGE_REACH * median(line.box.height for line in self.lines) if self.lines else 0.0

    def body_size(self) -> float | None:
        """Measure the body type of the page.

        :returns: The size in points, or None for a page without a line of a few words.
        :rtype: float | None
        """
        return self._low_size(range(len(self.lines)))

    def set(self, body_size: float) -> SetLines:
        """Set every line of the page with the body type of the book.

        Each block is set in one size: the body type, unless the lines of the block fit another size, such as the
        smaller type of notes. A line of a block in smaller type that fits the body type and is taller than the lines of
        its block is a line of the text read into the block of its notes, and is set in the body type. A note that fits
        the body type only because it lacks words is as low as the notes round it, so it keeps their size and is set
        loose. A line alone in its block, such as a heading, is set
        in the size it fits.

        :param body_size: Size of the body type in points.
        :type body_size: float
        :returns: The set lines in reading order, and how many were too loose to justify.
        :rtype: SetLines
        """
        aligns = self._aligns()
        blocks: dict[int, list[int]] = {}
        for index, line in enumerate(self.lines):
            blocks.setdefault(line.block, []).append(index)
        sizes = {block: self._snapped(self._low_size(members), body_size) for block, members in blocks.items()}
        heights = {
            block: median(self.lines[index].box.height for index in members) for block, members in blocks.items()
        }

        set_lines: list[SetLine] = []
        loose = 0

        for line, fit, found in zip(self.lines, self.fits, aligns, strict=True):
            size = sizes[line.block]
            taller = line.box.height > heights[line.block] * (1 + BODY_SNAP)
            if len(blocks[line.block]) == 1:
                size = self._snapped(fit, body_size)
            elif size < body_size and taller and fit >= body_size * (1 - BODY_SNAP):
                size = body_size

            align = found
            if found is LineAlign.JUSTIFY and fit > size * (1 + LOOSE_SHARE):
                align = LineAlign.LEFT
                loose += 1

            set_lines.append(SetLine(text=line.text, box=line.box, size=min(size, fit), align=align, block=line.block))

        return SetLines(lines=tuple(set_lines), loose=loose)

    def respelled(self, set_lines: SetLines, texts: Sequence[str], widths: Sequence[float]) -> SetLines:
        """Give the set lines their text in another spelling, each no larger than the new text fits in its frame.

        The sizes stay those the text as printed fits, so the body type is the same in either spelling, and only a
        line whose new text is wider is set smaller.

        :param set_lines: The lines as set from the text as printed.
        :type set_lines: SetLines
        :param texts: The text of each line in the new spelling, in the order of the lines.
        :type texts: Sequence[str]
        :param widths: The width of each new text set in the typeface at one point, in points.
        :type widths: Sequence[float]
        :returns: The lines in the new spelling.
        :rtype: SetLines
        """
        lines = tuple(
            evolve(line, text=text, size=min(line.size, line.box.width * self.points_per_pixel / width))
            for line, text, width in zip(set_lines.lines, texts, widths, strict=True)
        )
        return evolve(set_lines, lines=lines)

    def _low_size(self, members: Iterable[int]) -> float | None:
        """Take the size most of some lines of a few words are printed in.

        The sizes are taken in groups that each start at one of them and reach a ``BODY_SNAP`` share above it, and the
        group with the most lines is the type most lines are printed in. Of a tie the group of the larger type is
        taken, since a page holds as many lines of notes as of text only where the text runs short, as at the end of a
        chapter, and the text is still its body. The low quantile of the group is the size, since a justified line fits
        a little more than it was printed in.

        :param members: Positions of the lines among the lines of the page.
        :type members: Iterable[int]
        :returns: The size in points, or None when none of the lines has a few words.
        :rtype: float | None
        """
        sizes = sorted(self.fits[index] for index in members if len(self.lines[index].words) >= MIN_BODY_WORDS)
        if not sizes:
            return None
        groups = [sizes[start : bisect_right(sizes, size * (1 + BODY_SNAP))] for start, size in enumerate(sizes)]
        group = max(groups, key=lambda each: (len(each), each[0]))
        if len(group) == 1:
            return group[0]
        return quantiles(group, n=BODY_QUANTILES, method='inclusive')[BODY_QUANTILE - 1]

    @staticmethod
    def _snapped(size: float | None, body_size: float) -> float:
        """Take the body type for a size near it, and for no size at all.

        :param size: A size in points, or None.
        :type size: float | None
        :param body_size: Size of the body type in points.
        :type body_size: float
        :returns: The body type, or the size when it is far from it.
        :rtype: float
        """
        if size is None or abs(size / body_size - 1) <= BODY_SNAP:
            return body_size
        return size

    def _aligns(self) -> list[LineAlign]:
        """Choose where each line stands in its frame, from the edges of its block.

        :returns: The alignment of each line, in the order of the lines.
        :rtype: list[LineAlign]
        """
        lefts: dict[int, float] = {}
        rights: dict[int, float] = {}
        counts: dict[int, int] = {}
        for line in self.lines:
            left, right = line.box.left, line.box.left + line.box.width
            lefts[line.block] = min(lefts.get(line.block, left), left)
            rights[line.block] = max(rights.get(line.block, right), right)
            counts[line.block] = counts.get(line.block, 0) + 1

        aligns: list[LineAlign] = []
        for line in self.lines:
            before = line.box.left - lefts[line.block]
            after = rights[line.block] - line.box.left - line.box.width
            if counts[line.block] == 1 or (before > self._reach and abs(before - after) <= self._reach):
                aligns.append(LineAlign.CENTRE)
            elif after <= self._reach:
                aligns.append(LineAlign.JUSTIFY)
            else:
                aligns.append(LineAlign.LEFT)

        return aligns
