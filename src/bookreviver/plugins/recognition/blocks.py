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
from typing import TYPE_CHECKING, Self

import attrs
from attrs import field, frozen

from bookreviver.domain.geometry import LayoutRegion, Rect
from bookreviver.domain.layout import BlockKind
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.kit.numbers import READ_MARGIN
from bookreviver.plugins.recognition.seen import SeenLine, SeenWord

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from bookreviver.domain.metadata import MetadataMap
    from bookreviver.plugins.kit.numbers import NumberReader

# The share of the area of a line the blocks of Layout must hold together for the line to belong to one of them
LINE_SHARE: float = 0.5
# How far left and right of a page number a line of Tesseract may reach and still be the line of the number, as a share
# of the height of the number, which it may pass up and down by the margin the number reader reads. The line of a
# number between two dashes, such as "- 29 -", lies mostly inside the number grown so, and a line of a running head
# beside the number reaches farther.
NUMBER_REACH: float = 1.5
# The kinds of block a release knows, which a block of a newer release may not be
KNOWN_KINDS: frozenset[str] = frozenset(BlockKind)


@frozen(kw_only=True)
class PageBlock:
    """A block of Layout in the pixels of the page a step reads.

    :ivar kind: What the block holds.
    :ivar frame: Frame of the block.
    :ivar number: The number the number reader read in a page number, or None for another block and for a page number
                  it read none in.
    """

    kind: BlockKind
    frame: Rect
    number: SeenWord | None = None

    @property
    def keeps_lines(self) -> bool:
        """Whether the lines Tesseract read in the block are kept, which those in a drawing or a page number are not."""
        return self.kind is not BlockKind.PAGE_NUMBER and self.kind not in BlockKind.artwork()

    def is_number_line(self, box: Rect) -> bool:
        """Tell whether a line is the line of the page number, lying mostly inside the number and the dashes round it.

        :param box: Frame of the line.
        :type box: Rect
        :returns: Whether the block is a page number and holds ``LINE_SHARE`` of the line once grown by
                  ``NUMBER_REACH`` of its height left and right and by ``READ_MARGIN`` of it up and down.
        :rtype: bool
        """
        if self.kind is not BlockKind.PAGE_NUMBER:
            return False
        across, upright = self.frame.height * NUMBER_REACH, self.frame.height * READ_MARGIN
        grown = Rect(
            left=self.frame.left - across,
            top=self.frame.top - upright,
            width=self.frame.width + 2 * across,
            height=self.frame.height + 2 * upright,
        )
        return grown.shared_area(box) >= box.area * LINE_SHARE

    def number_line(self, kept: Sequence[SeenLine]) -> SeenLine | None:
        """Give the line of the number read in a page number, unless a line kept with its words already holds it.

        :param kept: The lines of Tesseract kept with their words, in other blocks or in none.
        :type kept: Sequence[SeenLine]
        :returns: The line whose one word is the number, framed by the block, or None for a block with no number read
                  and for a number that holds ``LINE_SHARE`` of its frame in a kept line.
        :rtype: SeenLine | None
        """
        if self.number is None:
            return None
        if any(self.frame.shared_area(line.box) >= self.frame.area * LINE_SHARE for line in kept):
            return None
        return SeenLine(block=0, box=self.frame, words=[self.number])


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

    def numbered(self, numbers: NumberReader) -> Self:
        """Read the number of every block that is a page number.

        :param numbers: The number reader of the page the step reads, whose pixels the blocks are in.
        :type numbers: NumberReader
        :returns: The blocks, each page number with the number read in it, or with none when the reader read none.
        :rtype: Self
        """
        return type(self)([self._numbered(block, numbers) for block in self._blocks])

    @staticmethod
    def _numbered(block: PageBlock, numbers: NumberReader) -> PageBlock:
        """Read the number of a block when it is a page number.

        :param block: The block.
        :type block: PageBlock
        :param numbers: The number reader of the page.
        :type numbers: NumberReader
        :returns: The block, with the number read in it when it is a page number and holds one.
        :rtype: PageBlock
        """
        if block.kind is not BlockKind.PAGE_NUMBER or (read := numbers.read(block.frame)) is None:
            return block
        return attrs.evolve(block, number=SeenWord(text=read.text, confidence=read.confidence))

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
            block = self._blocks[index]
            frames[number] = block.frame
            if block.kind is BlockKind.PAGE_NUMBER:
                numbers.add(number)
            lines.extend(attrs.evolve(line, block=number) for line in held[index])
        for number, (_, group) in enumerate(groupby(loose, key=lambda line: line.block), start=len(frames)):
            lines.extend(attrs.evolve(line, block=number) for line in group)
        return SeenPage(lines=tuple(lines), frames=frames, numbers=frozenset(numbers))

    def _held(self, seen: Sequence[SeenLine]) -> tuple[dict[int, list[SeenLine]], list[SeenLine]]:
        """Put each line in the block that holds it, and the line of the number read in each page number.

        :param seen: The lines in the order Tesseract read them.
        :type seen: Sequence[SeenLine]
        :returns: The lines kept in each block by its index, with the line of the number of a page number that no kept
                  line holds, and the lines no block holds, in the order Tesseract read them.
        :rtype: tuple[dict[int, list[SeenLine]], list[SeenLine]]
        """
        held: dict[int, list[SeenLine]] = {}
        loose: list[SeenLine] = []
        for line in seen:
            index = self._holder(line.box)
            if index is None:
                loose.append(line)
            elif self._blocks[index].keeps_lines:
                held.setdefault(index, []).append(line)
        kept = [*loose, *chain.from_iterable(held.values())]
        for index, block in enumerate(self._blocks):
            if (number_line := block.number_line(kept)) is not None:
                held[index] = [number_line]
        return held, loose

    def _holder(self, box: Rect) -> int | None:
        """Find the block that holds a line: a page number whose line it is, else the block that holds the most of it.

        A line that lies mostly inside a page number grown by ``NUMBER_REACH`` across is the number with the dashes
        and the specks Tesseract read round it, and belongs to the page number even where the parts of a block the
        number was cut out of hold more of it. Of two blocks that hold as much of another line, the smaller holds it.

        :param box: Frame of the line.
        :type box: Rect
        :returns: The index of the block, or None when the line is no line of a page number and the blocks hold less
                  than ``LINE_SHARE`` of it together.
        :rtype: int | None
        """
        if box.area <= 0:
            return None
        number = next((index for index, block in enumerate(self._blocks) if block.is_number_line(box)), None)
        if number is not None:
            return number
        shares = [block.frame.shared_area(box) / box.area for block in self._blocks]
        if sum(shares) < LINE_SHARE:
            return None
        return max(range(len(shares)), key=lambda index: (shares[index], -self._blocks[index].frame.area))
