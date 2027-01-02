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
"""

from itertools import groupby
from math import ceil
from typing import TYPE_CHECKING, Self

import attrs
import numpy as np
from attrs import field, frozen

from bookreviver.domain.geometry import LayoutRegion, Rect
from bookreviver.domain.layout import BlockKind
from bookreviver.domain.versions import VersionData

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from bookreviver.domain.metadata import MetadataMap
    from bookreviver.plugins.recognition.seen import SeenLine, SeenWord

# The share of the area of a line the blocks of Layout must hold together for the line to belong to one of them
LINE_SHARE: float = 0.5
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
    """

    lines: tuple[SeenLine, ...]
    frames: Mapping[int, Rect] = field(factory=dict)


class PageBlocks:
    """The blocks of Layout of a page, in reading order."""

    def __init__(self, blocks: Sequence[LayoutRegion]) -> None:
        """Keep the blocks.

        :param blocks: The blocks, in reading order, in the pixels of the image the step reads.
        :type blocks: Sequence[LayoutRegion]
        """
        self._blocks = tuple(blocks)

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

    def arranged(self, seen: Sequence[SeenLine]) -> SeenPage:
        """Put the lines Tesseract read into the blocks of Layout, in the reading order of Layout.

        :param seen: The lines in the order Tesseract read them, numbered by its own blocks.
        :type seen: Sequence[SeenLine]
        :returns: The lines grouped by block, the blocks of Layout first and then the lines no block holds by their
                  blocks of Tesseract, with the lines in drawings left out. A page without blocks of Layout keeps the
                  lines as Tesseract read them.
        :rtype: SeenPage
        """
        if not self._blocks:
            return SeenPage(lines=tuple(seen))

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
            if self._blocks[index].kind not in BlockKind.artwork():
                held.setdefault(index, []).append(line)

        lines: list[SeenLine] = []
        frames: dict[int, Rect] = {}
        for index in sorted(held):
            number = len(frames)
            frames[number] = self._frame(index, held[index])
            lines.extend(attrs.evolve(line, block=number) for line in held[index])

        runs = groupby(loose, key=lambda item: (item[0], item[1].block))
        for number, (_, group) in enumerate(runs, start=len(frames)):
            lines.extend(attrs.evolve(line, block=number) for _, line in group)
        return SeenPage(lines=tuple(lines), frames=frames)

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

    def _frame(self, index: int, held: Sequence[SeenLine]) -> Rect:
        """Widen the frame of a block to each line it holds that reaches past it, while it reaches into no other block.

        A frame drawn a little too narrow would otherwise cut the end of its lines out of the crop. A frame may reach
        into another printed block by less than ``REACH_LINES`` of the line either way, which holds no line of it, so a
        frame that overlaps its neighbour by a pixel or two is still widened.

        :param index: The index of the block.
        :type index: int
        :param held: The lines the block holds.
        :type held: Sequence[SeenLine]
        :returns: The frame a vision model is shown.
        :rtype: Rect
        """
        others = [
            block.rect
            for other, block in enumerate(self._blocks)
            if other != index and block.kind not in BlockKind.artwork()
        ]

        frame = self._blocks[index].rect
        for line in held:
            wider = Rect.enclosing([frame, line.box])
            slack = line.box.height * REACH_LINES
            if not any(_reaches(wider, other, slack) for other in others):
                frame = wider
        return frame

    def _holder(self, box: Rect) -> int | None:
        """Find the block that holds the most of a line, the smallest of those that hold nearly as much.

        A picture or an ornament takes a line only when it holds nearly all of it, so a line that reaches into one
        goes to the printed block beside it.

        :param box: Frame of the line.
        :type box: Rect
        :returns: The index of the block, or None when the blocks hold less than ``LINE_SHARE`` of the line together,
                  or only a part of it lies in artwork.
        :rtype: int | None
        """
        if self._covered(box) < LINE_SHARE:
            return None

        shares = [block.rect.shared_area(box) / box.area for block in self._blocks]
        for index, block in enumerate(self._blocks):
            if block.kind in BlockKind.artwork() and shares[index] < ARTWORK_SHARE:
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
