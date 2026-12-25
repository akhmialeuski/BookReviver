"""The blocks Layout found on a page, which put the lines Tesseract read in the reading order of the book.

Layout finds the blocks of a page with a model of documents, or with Tesseract alone, records them in reading order with
what each holds, and the stages after it carry them on in the pixels of their own pages. Tesseract finds blocks of its
own by the white space between them, which can join two columns or a heading and its paragraph. Where the input of a
step holds the blocks of Layout, each line Tesseract read goes into the block that holds the most of it, the smallest of
two that hold as much, so a caption inside a picture stays a caption. The blocks are read in the order of Layout, and a
vision model is shown the frame of a block, which is what Layout saw of it. A line Tesseract joined across two columns
lies mostly inside blocks and goes to the one that holds the most of it, so no crop of its own reads it a second time.

A line in a picture or an ornament is a misreading of the drawing and is left out. A line that lies mostly outside every
block, such as a note in the margin Layout did not frame, keeps its place after the blocks, with the lines of its block
of Tesseract, so no text is lost. A block of Layout that holds no line of Tesseract is not read.
"""

from itertools import groupby
from typing import TYPE_CHECKING, Self

import attrs
from attrs import field, frozen

from bookreviver.domain.geometry import LayoutRegion, Rect
from bookreviver.domain.layout import BlockKind
from bookreviver.domain.versions import VersionData

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from bookreviver.domain.metadata import MetadataMap
    from bookreviver.plugins.recognition.seen import SeenLine

# The share of the area of a line the blocks of Layout must hold together for the line to belong to one of them
LINE_SHARE: float = 0.5
# The kinds of block a release knows, which a block of a newer release may not be
KNOWN_KINDS: frozenset[str] = frozenset(BlockKind)


@frozen(kw_only=True)
class PageBlock:
    """A block of Layout in the pixels of the page a step reads.

    :ivar kind: What the block holds.
    :ivar frame: Frame of the block.
    """

    kind: BlockKind
    frame: Rect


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

    def __init__(self, blocks: Sequence[PageBlock]) -> None:
        """Keep the blocks.

        :param blocks: The blocks, in reading order.
        :type blocks: Sequence[PageBlock]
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
        return cls(
            [
                PageBlock(
                    kind=BlockKind(block[LayoutRegion.KIND_KEY]),
                    frame=Rect.from_data(block[LayoutRegion.RECT_KEY]).scaled(scale),
                )
                for block in stored
                if isinstance(block, dict)
                and block.get(LayoutRegion.KIND_KEY) in KNOWN_KINDS
                and LayoutRegion.RECT_KEY in block
            ]
        )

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
        loose: list[SeenLine] = []
        for line in seen:
            index = self._holder(line.box)
            if index is None:
                loose.append(line)
            elif self._blocks[index].kind not in BlockKind.artwork():
                held.setdefault(index, []).append(line)

        lines: list[SeenLine] = []
        frames: dict[int, Rect] = {}
        for index in sorted(held):
            number = len(frames)
            block = self._blocks[index]
            frames[number] = block.frame
            lines.extend(attrs.evolve(line, block=number) for line in held[index])
        for number, (_, group) in enumerate(groupby(loose, key=lambda line: line.block), start=len(frames)):
            lines.extend(attrs.evolve(line, block=number) for line in group)
        return SeenPage(lines=tuple(lines), frames=frames)

    def _holder(self, box: Rect) -> int | None:
        """Find the block that holds the most of a line, the smaller of two that hold as much.

        :param box: Frame of the line.
        :type box: Rect
        :returns: The index of the block, or None when the blocks hold less than ``LINE_SHARE`` of the line together.
        :rtype: int | None
        """
        if box.area <= 0:
            return None
        shares = [block.frame.shared_area(box) / box.area for block in self._blocks]
        if sum(shares) < LINE_SHARE:
            return None
        return max(range(len(shares)), key=lambda index: (shares[index], -self._blocks[index].frame.area))
