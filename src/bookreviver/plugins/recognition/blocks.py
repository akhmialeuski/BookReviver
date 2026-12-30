"""The blocks Layout found on a page, which put the lines Tesseract read in the reading order of the book.

Layout finds the blocks of a page with a model of documents, or with Tesseract alone, records them in reading order with
what each holds, and the stages after it carry them on in the pixels of their own pages. Tesseract finds blocks of its
own by the white space between them, which can join two columns or a heading and its paragraph. Where the input of a
step holds the blocks of Layout, each line Tesseract read goes into the block that holds the most of it, the smallest of
those that hold nearly as much, so a caption inside a picture stays a caption even when its line reaches a pixel past
its frame. The blocks are read in the order of Layout, and a vision model is shown the frame of a block, which is what
Layout saw of it, widened to the lines it holds while it reaches into no other printed block by a line. A line
Tesseract joined across two columns is cut by its words, each part going to the block that holds it, so every column
keeps its own part of the line.

A line a picture or an ornament holds nearly whole is a misreading of the drawing and is left out, while a line that
only reaches into one goes to the printed block beside it. A line that lies mostly outside every block, such as a note
in the margin Layout did not frame, keeps its place after the blocks, with the neighbouring lines of its block of
Tesseract, so no text is lost. A block of Layout that holds no line of Tesseract is not read.

A block Layout named a page number is read with the number reader of the kit, since Tesseract reads the dashes and the
specks round a number as letters. The lines Tesseract found in it give way to one line whose one word is the number,
framed by the block, and so does a line of Tesseract that lies mostly inside the number grown by ``NUMBER_REACH``
across, which is the number with the dashes round it. A line that holds more than the number, such as a running head
Layout joined the number to or did not frame at all, keeps its words, and then the page number gives no line of its
own, so the number is not read twice. A block in which the number reader reads no number gives no line: what Tesseract
read there is the dashes and the specks round a number it could not read either, and the book takes the label of the
page from its pagination.
"""

from itertools import chain, groupby
from math import ceil
from typing import TYPE_CHECKING, Self

import attrs
import numpy as np
from attrs import field, frozen

from bookreviver.domain.geometry import LayoutRegion, Rect
from bookreviver.domain.layout import BlockKind
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.kit.numbers import READ_MARGIN, settled_number
from bookreviver.plugins.recognition.seen import SeenLine, SeenWord

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from bookreviver.domain.metadata import MetadataMap
    from bookreviver.plugins.kit.numbers import NumberReader, ReadNumber

# The share of the area of a line the blocks of Layout must hold together for the line to belong to one of them
LINE_SHARE: float = 0.5
# How far left and right of a page number a line of Tesseract may reach and still be the line of the number, as a share
# of the height of the number, which it may pass up and down by the margin the number reader reads. The line of a
# number between two dashes, such as "- 29 -", lies mostly inside the number grown so, and a line of a running head
# beside the number reaches farther.
NUMBER_REACH: float = 1.5
# The part of the largest share of a line another block must hold to count as holding as much, which a line a pixel or
# two past the frame of a caption keeps
SAME_SHARE: float = 0.8
# The share of a line a picture or an ornament must hold for the line to be a misreading of the drawing
ARTWORK_SHARE: float = 0.9
# The kinds of block a release knows, which a block of a newer release may not be
KNOWN_KINDS: frozenset[str] = frozenset(BlockKind)
# The part of the height of a line a frame may reach into another block without holding a line of it
REACH_LINES: float = 0.5


@frozen(kw_only=True)
class SeenPage:
    """The lines of a page in reading order, grouped into the blocks a reader reads one at a time.

    :ivar lines: The lines, numbered by their block from 0 in reading order.
    :ivar frames: The frame of each block of Layout by its number, which a block of Tesseract has none of.
    :ivar numbers: The numbers of the blocks that are page numbers, whose one line the number reader read.
    """

    lines: tuple[SeenLine, ...]
    frames: Mapping[int, Rect] = field(factory=dict)
    numbers: frozenset[int] = frozenset()


class PageBlocks:
    """The blocks of Layout of a page, in reading order, with the number read in each page number.

    :ivar _blocks: The blocks, in the pixels of the image the step reads.
    :ivar _numbers: The number the number reader read in a page number, its spelling settled, by the index of the block.
    """

    def __init__(self, blocks: Sequence[LayoutRegion], numbers: Mapping[int, ReadNumber] | None = None) -> None:
        """Keep the blocks.

        :param blocks: The blocks, in reading order, in the pixels of the image the step reads.
        :type blocks: Sequence[LayoutRegion]
        :param numbers: The number read in each page number by the index of its block, none before they are read.
        :type numbers: Mapping[int, ReadNumber] | None
        """
        self._blocks = tuple(blocks)
        self._numbers = dict(numbers or {})

    @classmethod
    def of(cls, facts: MetadataMap, scale: float) -> Self:
        """Read the blocks the data of the input of a step carries, in the pixels of the image the step reads.

        :param facts: Data of the input version, whose blocks are in the pixels of the full image.
        :type facts: MetadataMap
        :param scale: Size of the image read over the size of the full image.
        :type scale: float
        :returns: The blocks, none for an input that carries none.
        :rtype: Self
        """
        stored = facts.get(VersionData.BLOCKS)
        if not isinstance(stored, list):
            return cls(())

        regions = [
            LayoutRegion.from_data(block)
            for block in stored
            if isinstance(block, dict)
            and block.get(LayoutRegion.KIND_KEY) in KNOWN_KINDS
            and LayoutRegion.RECT_KEY in block
        ]
        return cls([attrs.evolve(region, rect=region.rect.scaled(scale)) for region in regions])

    def numbered(self, numbers: NumberReader) -> Self:
        """Read the number of every block that is a page number, spelt as the text of the book writes it.

        :param numbers: The number reader of the page the step reads, whose pixels the blocks are in. A page number may
                        be framed by hand however loosely, so the number is measured by the ink in its frame.
        :type numbers: NumberReader
        :returns: The blocks, each page number with the number read in it, or with none when the reader read none or
                  its letters spell no one number.
        :rtype: Self
        """
        read = {
            index: numbers.read_in(block.rect)
            for index, block in enumerate(self._blocks)
            if block.kind is BlockKind.PAGE_NUMBER
        }
        settled = {
            index: attrs.evolve(number, text=spelt)
            for index, number in read.items()
            if number is not None and (spelt := settled_number(number.text)) is not None
        }
        return type(self)(self._blocks, settled)

    def arranged(self, seen: Sequence[SeenLine]) -> SeenPage:
        """Put the lines Tesseract read into the blocks of Layout, in the reading order of Layout.

        :param seen: The lines in the order Tesseract read them, numbered by its own blocks.
        :type seen: Sequence[SeenLine]
        :returns: The lines grouped by block, the blocks of Layout first and then the lines no block holds by their
                  blocks of Tesseract, with the lines in drawings and in page numbers left out and the line of each
                  number read in a page number in its place, unless a line kept with its words holds the number. A
                  page without blocks of Layout keeps the lines as Tesseract read them.
        :rtype: SeenPage
        """
        if not self._blocks:
            return SeenPage(lines=tuple(seen))

        held, loose = self._held(seen)
        lines: list[SeenLine] = []
        frames: dict[int, Rect] = {}
        numbers: set[int] = set()

        for index in sorted(held):
            number = len(frames)
            frames[number] = self._frame(index, held)
            if self._blocks[index].kind is BlockKind.PAGE_NUMBER:
                numbers.add(number)
            lines.extend(attrs.evolve(line, block=number) for line in held[index])

        runs = groupby(loose, key=lambda item: (item[0], item[1].block))
        for number, (_, group) in enumerate(runs, start=len(frames)):
            lines.extend(attrs.evolve(line, block=number) for _, line in group)

        return SeenPage(lines=tuple(lines), frames=frames, numbers=frozenset(numbers))

    def _held(self, seen: Sequence[SeenLine]) -> tuple[dict[int, list[SeenLine]], list[tuple[int, SeenLine]]]:
        """Put each line in the block that holds it, and the line of the number read in each page number.

        :param seen: The lines in the order Tesseract read them.
        :type seen: Sequence[SeenLine]
        :returns: The lines kept in each block by its index, with the line of the number of a page number that no kept
                  line holds, and the lines no block holds, in the order Tesseract read them, each with the run of
                  loose lines it stands in.
        :rtype: tuple[dict[int, list[SeenLine]], list[tuple[int, SeenLine]]]
        """
        held: dict[int, list[SeenLine]] = {}
        # A loose line keeps the run of loose lines it stands in, so the lines a block of Tesseract has above and below
        # a block of Layout are two blocks, and the crop of neither holds the lines of Layout between them
        loose: list[tuple[int, SeenLine]] = []
        run = 0

        for line in (part for whole in seen for part in self._parts(whole)):
            index = self._holder(line.box)
            if index is None:
                loose.append((run, line))
                continue

            run += 1
            if self._keeps_lines(self._blocks[index]):
                held.setdefault(index, []).append(line)

        kept = [*(line for _, line in loose), *chain.from_iterable(held.values())]

        for index in range(len(self._blocks)):
            if (number_line := self._number_line(index, kept)) is not None:
                held[index] = [number_line]

        return held, loose

    @staticmethod
    def _keeps_lines(block: LayoutRegion) -> bool:
        """Tell whether the lines Tesseract read in a block are kept, which those in a drawing or a page number are not.

        :param block: The block.
        :type block: LayoutRegion
        :returns: Whether the block keeps its lines.
        :rtype: bool
        """
        return block.kind is not BlockKind.PAGE_NUMBER and block.kind not in BlockKind.artwork()

    def _is_number_line(self, index: int, box: Rect) -> bool:
        """Tell whether a line is the line of a page number, lying mostly inside the number and the dashes round it.

        The reach is measured by the glyphs of the number read, so a frame drawn loosely round it reaches no farther,
        and by the frame of the block where no number was read.

        :param index: The index of the block.
        :type index: int
        :param box: Frame of the line.
        :type box: Rect
        :returns: Whether the block is a page number and holds ``LINE_SHARE`` of the line, or the glyphs of its number
                  do once grown by ``NUMBER_REACH`` of their height left and right and by ``READ_MARGIN`` of it up and
                  down.
        :rtype: bool
        """
        block = self._blocks[index]
        if block.kind is not BlockKind.PAGE_NUMBER:
            return False

        number = self._numbers.get(index)
        frame = block.rect if number is None else number.rect
        across, upright = frame.height * NUMBER_REACH, frame.height * READ_MARGIN
        grown = Rect(
            left=frame.left - across,
            top=frame.top - upright,
            width=frame.width + 2 * across,
            height=frame.height + 2 * upright,
        )
        return max(grown.shared_area(box), block.rect.shared_area(box)) >= box.area * LINE_SHARE

    def _number_line(self, index: int, kept: Sequence[SeenLine]) -> SeenLine | None:
        """Give the line of the number read in a page number, unless a line kept with its words already holds it.

        :param index: The index of the block.
        :type index: int
        :param kept: The lines of Tesseract kept with their words, in other blocks or in none.
        :type kept: Sequence[SeenLine]
        :returns: The line whose one word is the number, framed by the block, or None for a block with no number read
                  and for a number whose glyphs lie ``LINE_SHARE`` in a kept line.
        :rtype: SeenLine | None
        """
        number = self._numbers.get(index)
        if number is None:
            return None

        if any(number.rect.shared_area(line.box) >= number.rect.area * LINE_SHARE for line in kept):
            return None

        word = SeenWord(text=number.text, confidence=number.confidence, box=number.rect)
        return SeenLine(block=0, box=self._blocks[index].rect, words=[word])

    def _parts(self, line: SeenLine) -> list[SeenLine]:
        """Cut a line Tesseract joined across printed blocks into the runs of its words each block holds.

        A word no block holds stays with the run before it, so a word between two columns is read with the first.

        :param line: The line as Tesseract read it.
        :type line: SeenLine
        :returns: The line whole when its words lie in fewer than two printed blocks, or else one line for each run.
        :rtype: list[SeenLine]
        """
        holders = [self._holder(word.box) for word in line.words]
        printed = {
            holder for holder in holders if holder is not None and self._blocks[holder].kind in BlockKind.printed()
        }
        if len(printed) <= 1:
            return [line]

        parts: list[tuple[int | None, list[SeenWord]]] = []
        for holder, word in zip(holders, line.words, strict=True):
            if parts and holder in {None, parts[-1][0]}:
                parts[-1][1].append(word)
            else:
                parts.append((holder, [word]))

        return [attrs.evolve(line, box=Rect.enclosing([word.box for word in words]), words=words) for _, words in parts]

    def _frame(self, index: int, held: Mapping[int, Sequence[SeenLine]]) -> Rect:
        """Widen the frame of a block to each line it holds that reaches past it, while it reaches into no other block.

        A frame drawn a little too narrow would otherwise cut the end of its lines out of the crop. A frame may reach
        into another printed block by less than ``REACH_LINES`` of the line either way, which holds no line of it, so a
        frame that overlaps its neighbour by a pixel or two is still widened. A page number that gives no line of its
        own, such as the number at the end of a running head, may be widened over, since nothing else reads it.

        :param index: The index of the block.
        :type index: int
        :param held: The lines each block holds by its index.
        :type held: Mapping[int, Sequence[SeenLine]]
        :returns: The frame a vision model is shown.
        :rtype: Rect
        """
        others = [
            block.rect
            for other, block in enumerate(self._blocks)
            if other != index
            and block.kind not in BlockKind.artwork()
            and (block.kind is not BlockKind.PAGE_NUMBER or other in held)
        ]

        frame = self._blocks[index].rect
        for line in held[index]:
            wider = Rect.enclosing([frame, line.box])
            slack = line.box.height * REACH_LINES
            if not any(_reaches(wider, other, slack) for other in others):
                frame = wider
        return frame

    def _holder(self, box: Rect) -> int | None:
        """Find the block that holds a line: a page number whose line it is, else the block that holds the most of it.

        A line that lies mostly inside a page number grown by ``NUMBER_REACH`` across is the number with the dashes
        and the specks Tesseract read round it, and belongs to the page number even where the parts of a block the
        number was cut out of hold more of it. Of the blocks that hold nearly as much of another line, the smallest
        holds it. A picture or an ornament takes a line only when it holds nearly all of it, so a line that reaches
        into one goes to the printed block beside it.

        :param box: Frame of the line.
        :type box: Rect
        :returns: The index of the block, or None when the line is no line of a page number and the blocks hold less
                  than ``LINE_SHARE`` of it together, or only a part of it lies in artwork.
        :rtype: int | None
        """
        if box.area <= 0:
            return None

        number = next((index for index in range(len(self._blocks)) if self._is_number_line(index, box)), None)
        if number is not None:
            return number

        if self._covered(box) < LINE_SHARE:
            return None

        shares = [block.rect.shared_area(box) / box.area for block in self._blocks]

        # A page number holds only its own line, which the check above found, so a line that holds more than the number
        # goes to the block beside it with all its words
        for index, block in enumerate(self._blocks):
            if block.kind is BlockKind.PAGE_NUMBER or (
                block.kind in BlockKind.artwork() and shares[index] < ARTWORK_SHARE
            ):
                shares[index] = 0.0
        if not any(shares):
            return None

        best = max(shares)
        near = [index for index, share in enumerate(shares) if share >= SAME_SHARE * best]
        return min(near, key=lambda index: self._blocks[index].rect.area)

    def _covered(self, box: Rect) -> float:
        """Measure the share of a line the blocks cover together, the ground two of them share counted once.

        :param box: Frame of the line.
        :type box: Rect
        :returns: The share of the pixels of the line inside some block.
        :rtype: float
        """
        width, height = ceil(box.width), ceil(box.height)
        held = np.zeros((height, width), dtype=np.bool_)

        for block in self._blocks:
            moved = attrs.evolve(block.rect, left=block.rect.left - box.left, top=block.rect.top - box.top)
            left, top, right, bottom = moved.pixel_bounds(width, height)
            held[top:bottom, left:right] = True

        return float(held.mean())


def _reaches(frame: Rect, other: Rect, slack: float) -> bool:
    """Tell whether a frame reaches into another block by more than a slack both across and down.

    :param frame: The frame.
    :type frame: Rect
    :param other: The frame of the other block.
    :type other: Rect
    :param slack: The depth a frame may reach into the other block, in pixels.
    :type slack: float
    :returns: Whether the two frames share a strip deeper than the slack in both directions.
    :rtype: bool
    """
    across = min(frame.left + frame.width, other.left + other.width) - max(frame.left, other.left)
    down = min(frame.top + frame.height, other.top + other.height) - max(frame.top, other.top)
    return min(across, down) > slack
