"""The blocks of a page found by the page layout analysis of Tesseract, which needs no neural model.

Tesseract finds the columns, the pictures and the rules by the white space between them and names a text block only
by its shape. A footnote is told apart only by how close its lines are set: the lines at the foot of a block that ends
in the lower half of the page, whose baselines stand closer than those of the body, are split off as a footnote, which
also frees a footnote merged into the column above it.
"""

from itertools import pairwise
from statistics import median
from typing import TYPE_CHECKING, Literal, cast

import cv2
import numpy as np
from attrs import evolve, frozen
from pydantic import ConfigDict, Field
from tesserocr import PSM, PT, iterate_level

from bookreviver.domain.geometry import Rect
from bookreviver.domain.layout import BlockKind, LayoutMethod
from bookreviver.plugins.kit.base import METHOD_TITLE
from bookreviver.plugins.kit.heron import Block, distinct
from bookreviver.plugins.kit.tess import BLOCK_LEVEL, LINE_LEVEL, layout_engine
from bookreviver.plugins.layout.layout_params import BlocksParams

if TYPE_CHECKING:
    from collections.abc import Iterator

    from numpy.typing import NDArray
    from PIL import Image
    from tesserocr import PyPageIterator

    from bookreviver.ports.processing import ProcessorSettings

# The stubs of tesserocr give the members of its enumerations no value, so the type checkers are told what they are

# The analysis of the layout alone, which finds the blocks and their lines without recognising the text
LAYOUT_ONLY = cast('PSM', PSM.AUTO_ONLY)

# The kind of block each type of the analysis stands for. Noise and the types it cannot name are left out.
KINDS = cast(
    'dict[int, BlockKind]',
    {
        PT.FLOWING_TEXT: BlockKind.TEXT,
        # Tesseract names so running text wider than a column, whatever it is, so it is measured as the rest
        PT.HEADING_TEXT: BlockKind.TEXT,
        PT.PULLOUT_TEXT: BlockKind.TEXT,
        PT.EQUATION: BlockKind.FORMULA,
        PT.INLINE_EQUATION: BlockKind.FORMULA,
        PT.TABLE: BlockKind.TABLE,
        PT.VERTICAL_TEXT: BlockKind.TEXT,
        PT.CAPTION_TEXT: BlockKind.CAPTION,
        PT.FLOWING_IMAGE: BlockKind.PICTURE,
        PT.HEADING_IMAGE: BlockKind.PICTURE,
        PT.PULLOUT_IMAGE: BlockKind.PICTURE,
        PT.HORZ_LINE: BlockKind.RULE,
        PT.VERT_LINE: BlockKind.RULE,
    },
)

# The types whose lines are the running text the body is measured on
BODY_TYPES = cast('frozenset[int]', frozenset({PT.FLOWING_TEXT, PT.HEADING_TEXT, PT.PULLOUT_TEXT}))

# The kinds whose small blocks are fragments of ink rather than pictures or rules
DRAWN_KINDS: frozenset[BlockKind] = BlockKind.artwork() | {BlockKind.RULE}

# The analysis gives no confidence, and the editor offers to pin only a block that carries a score
ANALYSIS_SCORE: float = 1.0

# The fewest lines at the foot of a block that make a footnote, since a line is set close only to another line
FOOTNOTE_LINES: int = 2

# The share of the line pitch of the body below which the lines at the foot of a block are a footnote
FOOTNOTE_SHARE: float = 0.9

# The size, in lines of the body, below which a picture or a rule is a fragment of ink on both sides
FRAGMENT_LINES: float = 3.0

# The fewest pitches that measure the body, above the middle of the page where a heading alone has fewer, and on the
# whole page where the headings of a title page have fewer
BODY_PITCHES: int = 5

# The slope of a line the analysis gives no baseline for, which stands level on the bottom of its box
LEVEL: float = 0.0

# The value the analysis gives the ink in the page it thresholds, black on white paper
INK: int = 0

# The size, in lines of the body, from which a stroke of connected ink is drawn, since a letter is about one line
STROKE_LINES: float = 3.0

# The size, in lines of the body, that a printed frame exceeds both ways, since its text stands inside its edge
FRAME_ROOM_LINES: float = 2.0

# The share of each side of the box of a stroke that the edge of a frame takes, with its ornaments
EDGE_SHARE: float = 1 / 16

# The share of the box of a stroke that lines of text cover from which the stroke runs around a page of text
TEXT_COVER: float = 0.3

# The share of a picture that its drawn strokes cover from which they are one drawing, as the roads of a map are
DRAWN_COVER: float = 0.5


class ClassicalParams(BlocksParams):
    """The blocks found by the page layout analysis of Tesseract.

    :ivar method: The page layout analysis of Tesseract.
    :ivar footnote_share: Share of the line pitch of the body below which the lines at the foot of a block that ends
                          in the lower half of the page are a footnote.
    :ivar fragment_lines: Size, in lines of the body, below which a picture or a rule is left out as a fragment.
    """

    model_config = ConfigDict(title='Classical')

    method: Literal[LayoutMethod.CLASSICAL] = Field(
        default=LayoutMethod.CLASSICAL,
        title=METHOD_TITLE,
        description='Tesseract finds the columns, the pictures and the rules by the white space between them, '
        'without a neural model. It tells footnotes apart only by how close their lines are set.',
    )
    footnote_share: float = Field(
        default=FOOTNOTE_SHARE,
        gt=0,
        le=1,
        title='Footnote line pitch, share of the body',
        description='Lines at the foot of a text block that ends in the lower half of the page, set closer together '
        'than this share of the lines of the body, are a footnote.',
    )
    fragment_lines: float = Field(
        default=FRAGMENT_LINES,
        ge=0,
        title='Smallest picture, lines',
        description='A picture or a rule smaller than this many lines of the body on both sides is left out as a '
        'fragment of ink, and inside a paragraph so is a picture smaller than this on one side. A picture thinner '
        'than one line, or a printed frame around lines of text, is always left out, and each drawing inside such a '
        'frame is a picture of its own.',
    )

    def detect(self, page: Image.Image, _settings: ProcessorSettings | None, dpi: float | None) -> list[Block]:
        """Find the blocks of a page with the layout analysis of Tesseract.

        :param page: The page, at the scale of the run.
        :type page: Image.Image
        :param _settings: Where the models of the processors are kept, which the analysis does not read.
        :type _settings: ProcessorSettings | None
        :param dpi: The resolution of the page at the scale of the run, None when the scan does not give it.
        :type dpi: float | None
        :returns: The blocks, footnotes named by how close their lines are set and fragments left out.
        :rtype: list[Block]
        """
        return ClassicalPage(page, self, dpi).blocks()


def _overlap(rect: Rect, other: Rect) -> bool:
    """Tell two blocks that share a column, whatever their heights.

    :param rect: One block.
    :type rect: Rect
    :param other: The other block.
    :type other: Rect
    :returns: Whether some of the width of each lies over the width of the other.
    :rtype: bool
    """
    return min(rect.left + rect.width, other.left + other.width) > max(rect.left, other.left)


def _rect(box: tuple[int, int, int, int] | None) -> Rect | None:
    """Read a box of Tesseract, whose right and bottom bounds are exclusive.

    :param box: The left, top, right and bottom bounds, or None for an empty element.
    :type box: tuple[int, int, int, int] | None
    :returns: The frame, or None when the box holds no pixel.
    :rtype: Rect | None
    """
    if box is None or box[2] <= box[0] or box[3] <= box[1]:
        return None

    left, top, right, bottom = box
    return Rect(left=left, top=top, width=right - left, height=bottom - top)


@frozen
class Line:
    """A line of text the analysis found.

    :ivar rect: Where the line lies on the page.
    :ivar baseline: How far down the page the letters of the line stand, in the middle of the line.
    :ivar slope: How far the baseline falls for every pixel to the right, which a tilted page gives every line.
    """

    rect: Rect
    baseline: float
    slope: float = LEVEL

    def below(self, other: Line) -> float:
        """Measure how far this line stands below another, where the two stand one above the other.

        The baselines are compared in the middle of the width the lines share, so a short line at the end of a
        paragraph on a tilted page is measured where it stands under the line above and not at its own middle.

        :param other: The line above.
        :type other: Line
        :returns: The distance from the baseline of the other line down to the baseline of this one.
        :rtype: float
        """
        left = max(self.rect.left, other.rect.left)
        right = min(self.rect.left + self.rect.width, other.rect.left + other.rect.width)
        middle = (left + right) / 2
        return self._at(middle) - other._at(middle)

    def _at(self, x: float) -> float:
        """Give the height of the baseline at a point across the page.

        :param x: The distance from the left edge of the page.
        :type x: float
        :returns: How far down the page the baseline stands there.
        :rtype: float
        """
        return self.baseline + self.slope * (x - self.rect.left - self.rect.width / 2)


@frozen
class FoundBlock:
    """A block the analysis found, with the lines of text it holds.

    :ivar kind: What the block holds.
    :ivar rect: Where the block lies on the page.
    :ivar lines: Its lines from the top down, one over the whole block for a picture or a rule.
    :ivar body: Whether its lines are running text, which the body is measured on.
    """

    kind: BlockKind
    rect: Rect
    lines: tuple[Line, ...]
    body: bool

    def pitches(self) -> list[float]:
        """Measure how far apart its lines are set.

        :returns: The distance from the baseline of each line to the baseline of the next one.
        :rtype: list[float]
        """
        return [below.below(above) for above, below in pairwise(self.lines)]

    def block(self, kind: BlockKind | None = None) -> Block:
        """Give the block the step records, of its own kind or of the one named.

        :param kind: The kind to name it by instead of its own.
        :type kind: BlockKind | None
        :returns: The block with the score of the analysis.
        :rtype: Block
        """
        return Block(kind or self.kind, self.rect, ANALYSIS_SCORE)

    def split(self, start: int) -> list[Block]:
        """Give the block the step records, the lines from ``start`` on a footnote.

        :param start: The first line of the footnote, the number of lines of the block when it holds none.
        :type start: int
        :returns: The block itself, the block as a footnote, or the text above and the footnote below, each as wide as
                  the block.
        :rtype: list[Block]
        """
        if start == len(self.lines):
            return [self.block()]

        if start == 0:
            return [self.block(BlockKind.FOOTNOTE)]

        rect, last = self.rect, self.lines[start - 1].rect
        top = self.lines[start].rect.top
        above = evolve(rect, height=last.top + last.height - rect.top)
        below = evolve(rect, top=top, height=rect.top + rect.height - top)
        return [Block(self.kind, above, ANALYSIS_SCORE), Block(BlockKind.FOOTNOTE, below, ANALYSIS_SCORE)]


@frozen
class Note:
    """A footnote of the page, which a line the analysis set apart may belong to.

    :ivar rect: The block the footnote was found in, as wide as its column.
    :ivar lines: The lines of the footnote from the top down.
    """

    rect: Rect
    lines: tuple[Line, ...]


@frozen
class Body:
    """The running text of a page, which footnotes are measured against.

    :ivar pitch: The median distance from the baseline of a line to the baseline of the next one.
    """

    pitch: float


@frozen
class Drawings:
    """The drawings inside a box that the analysis took for one picture.

    :ivar rects: The box itself, the box of each drawing inside it, or none when it holds only a frame and text.
    :ivar framed: Whether a stroke inside the box is a frame printed around its lines of text.
    """

    rects: tuple[Rect, ...]
    framed: bool


@frozen(eq=False)
class PageInk:
    """The ink of a page as the analysis thresholded it.

    :ivar pixels: Nonzero where the page holds ink, one row for every row of pixels of the page.
    """

    pixels: NDArray[np.uint8]

    @property
    def height(self) -> int:
        """Give the height of the page.

        :returns: The number of rows of pixels of the page.
        :rtype: int
        """
        return int(self.pixels.shape[0])

    def drawings(self, rect: Rect, lines: list[Rect], line: float) -> Drawings:
        """Find the drawings inside a box a frame may be printed around, each stroke larger than letters on its own.

        When the drawn strokes cover most of the box, as the roads of a map do, the box is one drawing, and otherwise
        each group of them is one.

        :param rect: The box.
        :type rect: Rect
        :param lines: The lines of text inside the box.
        :type lines: list[Rect]
        :param line: The height of a line of the body.
        :type line: float
        :returns: The drawings, and whether a frame runs around the lines.
        :rtype: Drawings
        """
        left, top, right, bottom = rect.pixel_bounds(self.pixels.shape[1], self.pixels.shape[0])
        inside = self.pixels[top:bottom, left:right]
        if not inside.size:
            return Drawings((), framed=False)

        box = Rect(left=left, top=top, width=right - left, height=bottom - top)
        drawn, framed = _drawn(inside, box, lines, line)
        if drawn.mean() >= DRAWN_COVER:
            return Drawings((rect,), framed)

        groups = cv2.connectedComponentsWithStats(drawn, connectivity=8)[2][1:]
        rects = tuple(
            Rect(left=left + int(x), top=top + int(y), width=int(width), height=int(height))
            for x, y, width, height in groups[:, :4]
        )
        return Drawings(rects, framed)


def _drawn(ink: NDArray[np.uint8], box: Rect, lines: list[Rect], line: float) -> tuple[NDArray[np.uint8], bool]:
    """Mark the boxes of the drawn strokes in the ink of a box, those larger than letters that no frame or line is.

    A stroke that runs around lines of text and leaves nothing larger than letters inside its edge is a frame, and a
    stroke that lies inside a line is a letter, as those of a large title are.

    :param ink: The ink of the box, nonzero where it holds ink.
    :type ink: NDArray[np.uint8]
    :param box: Where the box lies on the page.
    :type box: Rect
    :param lines: The lines of text inside the box.
    :type lines: list[Rect]
    :param line: The height of a line of the body.
    :type line: float
    :returns: Nonzero over the box of every drawn stroke, in the pixels of the box, and whether a stroke is a frame.
    :rtype: tuple[NDArray[np.uint8], bool]
    """
    labels, stats = cv2.connectedComponentsWithStats(ink, connectivity=8)[1:3]
    sides = np.minimum(stats[:, cv2.CC_STAT_WIDTH], stats[:, cv2.CC_STAT_HEIGHT])
    drawn = np.zeros(labels.shape, np.uint8)
    framed = False

    # The first part of the labelling is the paper around the ink
    for part in np.flatnonzero(sides[1:] > STROKE_LINES * line) + 1:
        x, y, width, height = (int(value) for value in stats[part, :4])
        stroke = Rect(left=box.left + x, top=box.top + y, width=width, height=height)
        stroke_ink = (labels[y : y + height, x : x + width] == part).astype(np.uint8)
        frame = _around_text(stroke_ink, stroke, lines, line)
        framed = framed or frame
        if not frame and not any(text.holds(stroke) for text in lines):
            drawn[y : y + height, x : x + width] = 1

    return drawn, framed


def _around_text(stroke_ink: NDArray[np.uint8], stroke: Rect, lines: list[Rect], line: float) -> bool:
    """Tell the stroke of a frame printed around lines of text from a drawing whose box holds text, as a map does.

    A stroke whose box lines of text mostly cover runs around a page of text, whatever rules cross it. Otherwise the
    edge of the box is cut off: a frame leaves nothing or single straight rules inside it, while the coast or the
    border of a map leaves long arcs.

    :param stroke_ink: The ink of the stroke in its box, nonzero where it holds ink.
    :type stroke_ink: NDArray[np.uint8]
    :param stroke: Where the box of the stroke lies on the page.
    :type stroke: Rect
    :param lines: The lines of text inside the box of the picture.
    :type lines: list[Rect]
    :param line: The height of a line of the body.
    :type line: float
    :returns: Whether the stroke is a frame around lines of text.
    :rtype: bool
    """
    held = [text for text in lines if stroke.holds(text)]
    covered = sum(text.width * text.height for text in held)
    if not held or covered >= TEXT_COVER * stroke.width * stroke.height:
        return bool(held)

    height, width = stroke_ink.shape
    down, across = round(height * EDGE_SHARE), round(width * EDGE_SHARE)
    inner = stroke_ink[down : height - down, across : width - across]
    stats = cv2.connectedComponentsWithStats(inner, connectivity=8)[2][1:]
    sides = np.minimum(stats[:, cv2.CC_STAT_WIDTH], stats[:, cv2.CC_STAT_HEIGHT])
    return not (sides > STROKE_LINES * line).any()


@frozen
class FoundLayout:
    """The blocks the analysis found on a page.

    :ivar found: The blocks in the order the analysis found them.
    :ivar ink: The ink of the page, whose lower half a footnote stands in.
    :ivar params: The share of the footnote pitch and the size of a fragment.
    """

    found: tuple[FoundBlock, ...]
    ink: PageInk
    params: ClassicalParams

    def blocks(self) -> list[Block]:
        """Split the footnotes off and leave the fragments out, measured on the running text of the page.

        The picture the analysis makes of a frame printed around the text is replaced first by the drawings inside it,
        and the fragments are left out, both measured on the height of the lines alone. Without two lines of running
        text in one block there is no pitch to measure a footnote by, so every other block is kept as it is. The pitch
        of the body is measured on the lines above the middle of the page, where no footnote stands, so a footnote
        longer than the body does not set it, and on all the lines when too few stand there, as on the first page of a
        chapter whose upper half holds a heading alone. A page with too few pitches that are not close themselves has
        no body, as a title page of headings alone, so no footnote is split off there: the lines of a footnote do not
        stand for the body they are compared with.

        :returns: The blocks in the order the analysis found them.
        :rtype: list[Block]
        """
        body = [item for item in self.found if item.body]
        heights = [line.rect.height for item in body for line in item.lines]
        if not heights:
            return [item.block() for item in self.found]

        line = median(heights)
        found = tuple(
            part for item in self.found for part in self._unframed(item, line) if not self._fragment(part, line)
        )
        pitches = [pitch for item in body for pitch in item.pitches()]
        if not pitches:
            return [item.block() for item in found]

        upper = [
            pitch
            for item in body
            for pitch, below in zip(item.pitches(), item.lines[1:], strict=True)
            if below.baseline < self.ink.height / 2
        ]
        pitch = median(upper if len(upper) >= BODY_PITCHES else pitches)

        # The headings of a title page are too few to be a body, and the imprint below them is no footnote
        wide = [apart for apart in pitches if apart >= self.params.footnote_share * pitch]
        if len(wide) < BODY_PITCHES:
            return [item.block() for item in found]

        return MeasuredLayout(evolve(self, found=found), Body(pitch)).blocks()

    def _unframed(self, item: FoundBlock, line: float) -> tuple[FoundBlock, ...]:
        """Replace the picture the analysis makes of a frame printed around the text by the drawings inside it.

        A picture that holds lines of text and has room for them inside its edge may be a frame, as on a page or a
        title page. It is one when a stroke inside it runs around the lines, however few headings they are, or when its
        box holds blocks of running text of more lines, together, than a footnote. A picture that holds a label or two
        and no frame stays whole. The analysis names the place names of a map running text as well, so the frame gives
        way to the drawings inside it, a map whole and an ornament on its own.

        :param item: The block the analysis found.
        :type item: FoundBlock
        :param line: The height of a line of the running text.
        :type line: float
        :returns: The block itself, or a picture for each drawing inside the frame it is.
        :rtype: tuple[FoundBlock, ...]
        """
        room = min(item.rect.width, item.rect.height) > FRAME_ROOM_LINES * round(line)
        if item.kind not in BlockKind.artwork() or not room:
            return (item,)

        inside = [other for other in self.found if other is not item and item.rect.holds(other.rect)]

        # The analysis names a title in large letters a caption, so the lines of every block of text count
        lines = [text.rect for other in inside if other.kind not in DRAWN_KINDS for text in other.lines]
        if not lines:
            return (item,)

        drawings = self.ink.drawings(item.rect, lines, line)
        few = sum(len(other.lines) for other in inside if other.body) <= FOOTNOTE_LINES
        if few and not drawings.framed:
            return (item,)

        return tuple(
            FoundBlock(item.kind, rect, (Line(rect, rect.top + rect.height),), body=False) for rect in drawings.rects
        )

    def _fragment(self, item: FoundBlock, line: float) -> bool:
        """Tell a speck or a stroke the analysis took for a picture or a rule.

        :param item: The block the analysis found.
        :type item: FoundBlock
        :param line: The height of a line of the running text.
        :type line: float
        :returns: Whether the block is drawn and smaller than the fragment size on both sides, or a picture thinner
                  than one line of the body, or than the fragment size inside a block of running text, since a picture
                  the text runs around is taller than that. Inside the paragraph the limit is never less than a line.
        :rtype: bool
        """
        if item.kind not in DRAWN_KINDS:
            return False

        short, long = sorted((item.rect.width, item.rect.height))
        size = self.params.fragment_lines * line
        if long < size:
            return True

        return item.kind is not BlockKind.RULE and short < (max(size, line) if self._in_text(item.rect) else line)

    def _in_text(self, rect: Rect) -> bool:
        """Tell a block that lies wholly inside a block of lines of text, as a smudge between its letters does.

        The analysis may take a few lines of a paragraph for a table, so the lines of a table hold a smudge as well.

        :param rect: The block.
        :type rect: Rect
        :returns: Whether a block of running text or a table, of more lines than a footnote, holds the whole of it.
        :rtype: bool
        """
        return any(
            (other.body or other.kind is BlockKind.TABLE)
            and len(other.lines) > FOOTNOTE_LINES
            and other.rect.holds(rect)
            for other in self.found
        )


@frozen
class MeasuredLayout:
    """The blocks of a page measured against its running text.

    :ivar layout: The blocks the analysis found.
    :ivar body: The running text of the page.
    """

    layout: FoundLayout
    body: Body

    def blocks(self) -> list[Block]:
        """Split the footnotes off.

        :returns: The blocks in the order the analysis found them.
        :rtype: list[Block]
        """
        found = self.layout.found
        starts = [self._note_start(item) if self._may_hold_note(item) else len(item.lines) for item in found]
        notes = [
            Note(item.rect, item.lines[start:]) for item, start in zip(found, starts, strict=True) if item.lines[start:]
        ]

        # The analysis may end the column with the first line of a footnote and set the other lines apart
        starts = [
            len(item.lines) - 1 if start == len(item.lines) and self._ends_in_note(item, notes) else start
            for item, start in zip(found, starts, strict=True)
        ]

        # The analysis may set a line of a footnote apart, which has no pitch of its own to be measured by
        return [
            evolve(block, kind=BlockKind.FOOTNOTE) if self._beside(item, block, notes) else block
            for item, start in zip(found, starts, strict=True)
            for block in item.split(start)
        ]

    @property
    def _close(self) -> float:
        """Give the pitch below which lines are set closer than the body, as the lines of a footnote are.

        :returns: The share of the footnote pitch of the pitch of the body.
        :rtype: float
        """
        return self.layout.params.footnote_share * self.body.pitch

    def _may_hold_note(self, item: FoundBlock) -> bool:
        """Tell a block of running text at the foot of its column, which a footnote may end.

        :param item: The block the analysis found.
        :type item: FoundBlock
        :returns: Whether the block is running text and no running text set at the pitch of the body stands below it
                  in its column, as it does below a paragraph whose last baseline the analysis fitted high.
        :rtype: bool
        """
        if not item.body:
            return False

        rect = item.rect
        return not any(
            other.body
            and len(other.lines) > FOOTNOTE_LINES
            and median(other.pitches()) >= self._close
            and other.rect.top >= rect.top + rect.height
            and _overlap(rect, other.rect)
            for other in self.layout.found
        )

    def _note_start(self, item: FoundBlock) -> int:
        """Find the first line of the footnote at the foot of a block.

        A block that ends in the lower half of the page may end in a footnote, which may begin above the middle. The
        footnote is the longest run of lines at the foot of the block whose first two lines are set closer than the
        body, whose pitches are too in the median, and which has no two wide pitches in a row. A baseline the analysis
        fitted badly makes one wide pitch beside a close one, while two wide pitches in a row are lines of the body,
        so a footnote keeps every misfitted baseline and leaves the body out. The first pitch keeps the gap above a
        footnote out of it. The first line of the block, when it stands no further from the run than a line of the
        body, is the first line of the footnote whose baseline the analysis misfitted, since a line of the body above a
        footnote is set apart by a wider gap.

        :param item: A text block of running text the analysis found.
        :type item: FoundBlock
        :returns: The index of that line, or the number of lines of the block when it holds no footnote.
        :rtype: int
        """
        lines, pitches = item.lines, item.pitches()
        if lines[-1].rect.top < self.layout.ink.height / 2:
            return len(lines)

        close = self._close
        for start in range(len(lines) - FOOTNOTE_LINES + 1):
            run = pitches[start:]
            wide = [pitch >= close for pitch in run]
            if not wide[0] and median(run) < close and not any(above and below for above, below in pairwise(wide)):
                return 0 if start == 1 and pitches[0] <= self.body.pitch else start

        return len(lines)

    def _ends_in_note(self, item: FoundBlock, notes: list[Note]) -> bool:
        """Tell a block of the body whose last line is the first line of the footnote below it.

        :param item: The block the analysis found.
        :type item: FoundBlock
        :param notes: The footnotes of the page with their lines.
        :type notes: list[Note]
        :returns: Whether the block is running text longer than a footnote and its last baseline stands above the
                  first baseline of a footnote in its column as close as the lines of a footnote stand to each other.
        :rtype: bool
        """
        if not item.body or len(item.lines) <= FOOTNOTE_LINES:
            return False

        close, last = self._close, item.lines[-1]
        return any(_overlap(item.rect, note.rect) and 0 < note.lines[0].below(last) < close for note in notes)

    def _beside(self, item: FoundBlock, block: Block, notes: list[Note]) -> bool:
        """Tell the lines of a footnote the analysis set apart as a text block of their own.

        A block of one or two lines has one pitch at most, too few to measure it by, as when the analysis puts the last
        line of a footnote and the signature mark below it into one block, so it is judged by its baselines.

        :param item: The block the analysis found.
        :type item: FoundBlock
        :param block: What the step made of it.
        :type block: Block
        :param notes: The footnotes of the page with their lines.
        :type notes: list[Note]
        :returns: Whether the block is too short to be measured and a baseline of it stands closer to a baseline of a
                  footnote in its column than the lines of the body stand to each other.
        :rtype: bool
        """
        if block.kind is not BlockKind.TEXT or len(item.lines) > FOOTNOTE_LINES:
            return False

        close = self._close
        return any(
            _overlap(block.rect, note.rect)
            and any(abs(line.below(other)) < close for line in item.lines for other in note.lines)
            for note in notes
        )


class ClassicalPage:
    """The layout analysis of Tesseract on one page."""

    def __init__(self, page: Image.Image, params: ClassicalParams, dpi: float | None) -> None:
        """Hold the page and how it is analysed.

        :param page: The page, at the scale of the run.
        :type page: Image.Image
        :param params: The share of the footnote pitch and the size of a fragment.
        :type params: ClassicalParams
        :param dpi: The resolution of the page at the scale of the run, None when the scan does not give it.
        :type dpi: float | None
        """
        self._page = page
        self._params = params
        self._dpi = dpi

    def blocks(self) -> list[Block]:
        """Find the blocks of the page, without recognising its text.

        :returns: The blocks in the order the analysis found them, footnotes split off, fragments left out and the
                  weaker of two blocks that share more than the allowed share of their union dropped, as Docling Heron
                  drops them.
        :rtype: list[Block]
        """
        with layout_engine() as engine:
            engine.SetPageSegMode(LAYOUT_ONLY)
            engine.SetImage(self._page)

            # The image tesserocr hands over carries no resolution, so the analysis would take the lowest it credits
            # and find no rule thicker than a twentieth of it. It must follow the image, which resets it.
            if self._dpi is not None:
                engine.SetSourceResolution(round(self._dpi))

            # The analysis erases from this image every stroke it takes for a rule, so the ink is read before it
            ink = PageInk((np.asarray(engine.GetThresholdedImage()) == INK).astype(np.uint8))

            # The analysis gives no iterator for an empty page, though its stubs promise one
            iterator = engine.AnalyseLayout()
            found = tuple(_found(iterator)) if iterator else ()

        return distinct(FoundLayout(found, ink, self._params).blocks(), self._params.overlap)


def _line(rect: Rect, baseline: tuple[tuple[int, int], tuple[int, int]] | None) -> Line:
    """Read a line of the analysis with the height and the slope of its baseline in its middle.

    :param rect: Where the line lies on the page.
    :type rect: Rect
    :param baseline: The left and the right end of the baseline, or None for an element without one.
    :type baseline: tuple[tuple[int, int], tuple[int, int]] | None
    :returns: The line, standing level on the bottom of its box when it has no baseline.
    :rtype: Line
    """
    if baseline is None:
        return Line(rect, rect.top + rect.height)

    (left, left_y), (right, right_y) = baseline
    if right <= left:
        return Line(rect, (left_y + right_y) / 2)

    slope = (right_y - left_y) / (right - left)
    return Line(rect, left_y + slope * (rect.left + rect.width / 2 - left), slope)


def _across(baseline: tuple[tuple[int, int], tuple[int, int]] | None) -> bool:
    """Tell a line that runs across the page from one printed sideways, whose baseline runs down it.

    :param baseline: The left and the right end of the baseline, or None for an element without one.
    :type baseline: tuple[tuple[int, int], tuple[int, int]] | None
    :returns: Whether the baseline runs more across the page than down it, or the line has none.
    :rtype: bool
    """
    if baseline is None:
        return True

    (left, left_y), (right, right_y) = baseline
    return right - left > abs(right_y - left_y)


def _found(iterator: PyPageIterator) -> Iterator[FoundBlock]:
    """Group the lines the analysis found by the block they begin, the kinds the step records alone.

    The analysis names a block of text printed sideways as it names running text, and only its baselines run down the
    page, so the body is measured only on blocks whose every line runs across it.

    :param iterator: The layout of the page, at its first block.
    :type iterator: PyPageIterator
    :returns: The blocks, each with its lines from the top down.
    :rtype: Iterator[FoundBlock]
    """
    blocks: list[tuple[int, Rect | None, list[tuple[Line, bool]]]] = []
    for item in iterate_level(iterator, LINE_LEVEL):
        if item.IsAtBeginningOf(BLOCK_LEVEL):
            blocks.append((item.BlockType(), _rect(item.BoundingBox(BLOCK_LEVEL)), []))

        if blocks and (rect := _rect(item.BoundingBox(LINE_LEVEL))):
            baseline = item.Baseline(LINE_LEVEL)
            blocks[-1][2].append((_line(rect, baseline), _across(baseline)))

    for kind, rect, lines in blocks:
        if kind in KINDS and rect is not None and lines:
            ordered = tuple(sorted((line for line, _ in lines), key=lambda line: line.baseline))
            body = kind in BODY_TYPES and all(across for _, across in lines)
            yield FoundBlock(KINDS[kind], rect, ordered, body)
