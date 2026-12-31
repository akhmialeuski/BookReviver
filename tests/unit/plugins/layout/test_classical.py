"""Tests for the rules the classical method of ``layout.blocks`` applies to the blocks Tesseract finds on a page."""

import numpy as np
import pytest
from attrs import evolve

from bookreviver.domain.geometry import Rect
from bookreviver.domain.layout import BlockKind, LayoutMethod
from bookreviver.plugins.kit.heron import Block
from bookreviver.plugins.layout.blocks import LayoutParams
from bookreviver.plugins.layout.classical import (
    ANALYSIS_SCORE,
    ClassicalParams,
    FoundBlock,
    FoundLayout,
    Line,
    PageInk,
)
from bookreviver.plugins.layout.layout_params import HeronParams

# A page of one column of running text, set at the pitch of the body, with its footnotes set closer
PAGE_HEIGHT: int = 1000
PAGE_WIDTH: int = 700
COLUMN_LEFT: float = 60.0
COLUMN_WIDTH: float = 500.0
BODY_PITCH: float = 21.5
LINE_HEIGHT: float = 17.0
NOTE_PITCH: float = 17.5
NOTE_HEIGHT: float = 14.0
BODY_TOP: float = 80.0
BODY_LINES: int = 30
NOTE_LINES: int = 3
# Where the merged footnote begins, below the gap after the last line of the body
NOTE_GAP: float = 12.0
NOTE_TOP: float = BODY_TOP + BODY_LINES * BODY_PITCH + NOTE_GAP
# The lines of a paragraph of the lower half of the page that running text follows
PARAGRAPH_LINES: int = 6
# A picture of the size of a speck, a stroke the analysis took for a picture, and a rule under a heading
SPECK: Rect = Rect(left=300, top=200, width=20, height=20)
STROKE: Rect = Rect(left=100, top=300, width=400, height=3)
RULE: Rect = Rect(left=100, top=700, width=200, height=2)
PLATE: Rect = Rect(left=100, top=100, width=400, height=300)
# A smudge between the letters of a line of the body, a little taller than the line, which the analysis takes for a
# picture inside the column
STRIP: Rect = Rect(left=100, top=300, width=300, height=20)
# Where a few lines of a paragraph below the column stand, which the analysis takes for a table
TABLE_TOP: float = 400.0
# A long footnote under a column that ends above it, the footnote beginning a little above the middle of the page
LONG_NOTE_LINES: int = 12
LONG_NOTE_TOP: float = PAGE_HEIGHT / 2 - 2 * NOTE_PITCH
COLUMN_LINES: int = 20
# The lines of a long footnote whose baselines the analysis fitted as far from a neighbour as those of the body
MISFITTED_LINES: tuple[int, ...] = (3, 8)
CLASSICAL = ClassicalParams()

# The box of a frame printed around the column and its footnote, which the analysis takes for one picture
FRAME_MARGIN: float = 10.0
FRAME: Rect = Rect(
    left=COLUMN_LEFT - FRAME_MARGIN,
    top=BODY_TOP - FRAME_MARGIN,
    width=COLUMN_WIDTH + 2 * FRAME_MARGIN,
    height=NOTE_TOP + NOTE_LINES * NOTE_PITCH - BODY_TOP + 2 * FRAME_MARGIN,
)

# A road of a map drawn inside the box of the frame, wider than a few lines of the body both ways, as the analysis
# thresholds it
ROAD: tuple[slice, slice] = (slice(300, 380), slice(150, 450))
INK: int = 1

# The slope of the lines of a page tilted by 0.65 degrees, the right side lower, and the width of a short last line
TILT: float = 0.01135
SHORT_LINE_WIDTH: float = 60.0
# The distance between the headings of a title page inside a printed frame
HEADING_GAP: float = 120.0

# A short column in the upper half of the page above a footnote of more lines, from the middle of the page down
SHORT_COLUMN_LINES: int = 14
LONGER_NOTE_LINES: int = 20
LONGER_NOTE_TOP: float = PAGE_HEIGHT * 0.6

# A heading of two lines alone in the upper half of a first page of a chapter, set wider apart than the body
HEADING_PITCH: float = 40.0
HEADING_HEIGHT: float = 30.0
HEADING_LINES: int = 2
CHAPTER_LINES: int = 12


def lines(top: float, count: int, pitch: float, height: float) -> list[Line]:
    """Set lines of text one under another, each standing on its baseline.

    :param top: The top of the first line.
    :type top: float
    :param count: How many lines there are.
    :type count: int
    :param pitch: The distance from one baseline to the next.
    :type pitch: float
    :param height: The height of each line.
    :type height: float
    :returns: The lines from the top down.
    :rtype: list[Line]
    """
    rects = [Rect(left=COLUMN_LEFT, top=top + i * pitch, width=COLUMN_WIDTH, height=height) for i in range(count)]
    return [Line(rect, rect.top + rect.height) for rect in rects]


def text(found: list[Line]) -> FoundBlock:
    """Make the block the analysis finds around lines of running text.

    :param found: The lines of the block from the top down.
    :type found: list[Line]
    :returns: The block, as wide as the column and as tall as its lines.
    :rtype: FoundBlock
    """
    top, last = found[0].rect.top, found[-1].rect
    rect = Rect(left=COLUMN_LEFT, top=top, width=COLUMN_WIDTH, height=last.top + last.height - top)
    return FoundBlock(BlockKind.TEXT, rect, tuple(found), body=True)


def drawn(kind: BlockKind, rect: Rect) -> FoundBlock:
    """Make a picture or a rule the analysis found, whose one line is the whole block.

    :param kind: The picture or the rule.
    :type kind: BlockKind
    :param rect: Where it lies.
    :type rect: Rect
    :returns: The block.
    :rtype: FoundBlock
    """
    return FoundBlock(kind, rect, (Line(rect, rect.top + rect.height),), body=False)


def body() -> FoundBlock:
    """Make the column of running text at the top of the page.

    :returns: The block of the body.
    :rtype: FoundBlock
    """
    return text(lines(BODY_TOP, BODY_LINES, BODY_PITCH, LINE_HEIGHT))


def blank() -> PageInk:
    """Give the ink of a page whose blocks hold no drawing, as the letters of a frame of text are.

    :returns: A page without ink.
    :rtype: PageInk
    """
    return PageInk(np.zeros((PAGE_HEIGHT, PAGE_WIDTH), dtype=np.uint8))


def kinds(found: list[FoundBlock], ink: PageInk | None = None) -> list[BlockKind]:
    """Name what the step makes of the blocks of a page.

    :param found: The blocks the analysis found.
    :type found: list[FoundBlock]
    :param ink: The ink of the page, none where the page holds no drawing.
    :type ink: PageInk | None
    :returns: The kind of every block the step records, in order.
    :rtype: list[BlockKind]
    """
    return [block.kind for block in FoundLayout(tuple(found), ink or blank(), CLASSICAL).blocks()]


class TestFoundLayout:
    """Tests for FoundLayout.blocks."""

    def test_a_footnote_merged_into_the_column_is_split_off(self) -> None:
        """Split the closer set lines at the foot of the column off as a footnote, at the top of its first line."""
        merged = text(
            lines(BODY_TOP, BODY_LINES, BODY_PITCH, LINE_HEIGHT) + lines(NOTE_TOP, NOTE_LINES, NOTE_PITCH, NOTE_HEIGHT)
        )

        above, below = FoundLayout((merged,), blank(), CLASSICAL).blocks()

        last = merged.lines[BODY_LINES - 1].rect
        assert above == Block(
            BlockKind.TEXT,
            Rect(left=COLUMN_LEFT, top=BODY_TOP, width=COLUMN_WIDTH, height=last.top + last.height - BODY_TOP),
            ANALYSIS_SCORE,
        )
        assert below.kind is BlockKind.FOOTNOTE
        assert below.rect.top == NOTE_TOP
        assert below.rect.top + below.rect.height == merged.rect.top + merged.rect.height

    @pytest.mark.parametrize(('line', 'shift'), [(0, -1), (NOTE_LINES, 1)], ids=['first', 'last'])
    def test_one_badly_fitted_baseline_keeps_the_footnote(self, line: int, shift: int) -> None:
        """Name a footnote whose first or last baseline the analysis fitted as far from its neighbour as the body.

        :param line: The line of the footnote whose baseline is off.
        :type line: int
        :param shift: Whether the baseline lies above its place or below it.
        :type shift: int
        """
        found = lines(NOTE_TOP, NOTE_LINES + 1, NOTE_PITCH, NOTE_HEIGHT)
        found[line] = evolve(found[line], baseline=found[line].baseline + shift * (BODY_PITCH - NOTE_PITCH))

        made = FoundLayout((body(), text(found)), blank(), CLASSICAL).blocks()

        assert [block.kind for block in made] == [BlockKind.TEXT, BlockKind.FOOTNOTE]
        assert made[-1].rect.top == NOTE_TOP

    def test_a_footnote_that_begins_above_the_middle_is_split_off_at_its_first_line(self) -> None:
        """Split a long footnote merged into the column off at its first line, which stands above the middle."""
        column_top = LONG_NOTE_TOP - NOTE_GAP - COLUMN_LINES * BODY_PITCH
        merged = text(
            lines(column_top, COLUMN_LINES, BODY_PITCH, LINE_HEIGHT)
            + lines(LONG_NOTE_TOP, LONG_NOTE_LINES, NOTE_PITCH, NOTE_HEIGHT)
        )

        made = FoundLayout((merged,), blank(), CLASSICAL).blocks()

        assert [block.kind for block in made] == [BlockKind.TEXT, BlockKind.FOOTNOTE]
        assert made[-1].rect.top == LONG_NOTE_TOP

    def test_a_long_footnote_keeps_every_baseline_the_analysis_misfitted(self) -> None:
        """Name a footnote of twelve lines a footnote from its first line though two of its baselines are fitted low."""
        found = lines(NOTE_TOP, LONG_NOTE_LINES, NOTE_PITCH, NOTE_HEIGHT)
        for line in MISFITTED_LINES:
            found[line] = evolve(found[line], baseline=found[line].baseline + BODY_PITCH - NOTE_PITCH)

        made = FoundLayout((body(), text(found)), blank(), CLASSICAL).blocks()

        assert [block.kind for block in made] == [BlockKind.TEXT, BlockKind.FOOTNOTE]
        assert made[-1].rect.top == NOTE_TOP

    def test_a_badly_fitted_line_of_the_body_stays_out_of_the_footnote(self) -> None:
        """Begin a merged footnote at its own first line though a baseline of the body above it is fitted low."""
        found = lines(BODY_TOP, BODY_LINES, BODY_PITCH, LINE_HEIGHT) + lines(
            NOTE_TOP, NOTE_LINES + 2, NOTE_PITCH, NOTE_HEIGHT
        )
        misfit = BODY_LINES - 3
        found[misfit] = evolve(found[misfit], baseline=found[misfit].baseline + BODY_PITCH - NOTE_PITCH + 1)

        made = FoundLayout((text(found),), blank(), CLASSICAL).blocks()

        assert [block.kind for block in made] == [BlockKind.TEXT, BlockKind.FOOTNOTE]
        assert made[-1].rect.top == NOTE_TOP

    def test_the_first_line_of_a_footnote_at_the_end_of_the_column_joins_the_footnote(self) -> None:
        """Split the first line of a footnote off the column the analysis ended with it, the rest set apart below."""
        column = text(
            lines(BODY_TOP, BODY_LINES, BODY_PITCH, LINE_HEIGHT) + lines(NOTE_TOP, 1, NOTE_PITCH, NOTE_HEIGHT)
        )
        rest = text(lines(NOTE_TOP + NOTE_PITCH, NOTE_LINES - 1, NOTE_PITCH, NOTE_HEIGHT))

        made = FoundLayout((column, rest), blank(), CLASSICAL).blocks()

        assert [block.kind for block in made] == [BlockKind.TEXT, BlockKind.FOOTNOTE, BlockKind.FOOTNOTE]
        assert made[1].rect.top == NOTE_TOP

    def test_a_footnote_longer_than_the_column_is_a_footnote(self) -> None:
        """Name a footnote of more lines than the column above it a footnote, the body measured in the upper half."""
        column = text(lines(BODY_TOP, SHORT_COLUMN_LINES, BODY_PITCH, LINE_HEIGHT))
        notes = text(lines(LONGER_NOTE_TOP, LONGER_NOTE_LINES, NOTE_PITCH, NOTE_HEIGHT))

        assert kinds([column, notes]) == [BlockKind.TEXT, BlockKind.FOOTNOTE]

    def test_a_heading_alone_in_the_upper_half_leaves_the_body_measured_on_every_line(self) -> None:
        """Measure the body on every line where the upper half of the page holds only a heading of two lines."""
        heading = text(lines(BODY_TOP, HEADING_LINES, HEADING_PITCH, HEADING_HEIGHT))
        column = text(lines(PAGE_HEIGHT / 2, CHAPTER_LINES, BODY_PITCH, LINE_HEIGHT))
        last = column.rect.top + column.rect.height
        notes = text(lines(last + NOTE_GAP, NOTE_LINES, NOTE_PITCH, NOTE_HEIGHT))

        assert kinds([heading, column, notes]) == [BlockKind.TEXT, BlockKind.TEXT, BlockKind.FOOTNOTE]

    def test_a_short_last_line_on_a_tilted_page_stays_text(self) -> None:
        """Measure a short last line of the column under the line above it, the baselines sloping with the page."""
        found = [
            evolve(line, baseline=line.baseline + TILT * i * BODY_PITCH, slope=TILT)
            for i, line in enumerate(body().lines)
        ]
        last = found[-1]
        rect = evolve(last.rect, width=SHORT_LINE_WIDTH)
        found[-1] = evolve(last, rect=rect, baseline=last.baseline + TILT * (rect.width - last.rect.width) / 2)

        assert kinds([text(found)]) == [BlockKind.TEXT]

    def test_vertical_text_is_never_a_footnote(self) -> None:
        """Leave a block of vertical text as text, whose baselines stand side by side rather than one under another."""
        side = [
            Line(
                Rect(left=COLUMN_LEFT + i * NOTE_HEIGHT, top=NOTE_TOP, width=NOTE_HEIGHT, height=COLUMN_WIDTH / 2),
                NOTE_TOP + COLUMN_WIDTH / 2,
            )
            for i in range(NOTE_LINES)
        ]
        vertical = FoundBlock(BlockKind.TEXT, text(side).rect, tuple(side), body=False)

        assert kinds([body(), vertical]) == [BlockKind.TEXT, BlockKind.TEXT]

    def test_a_block_of_footnotes_is_named_a_footnote(self) -> None:
        """Name a block of closer set lines in the lower half of the page a footnote."""
        assert kinds([body(), text(lines(NOTE_TOP, NOTE_LINES, NOTE_PITCH, NOTE_HEIGHT))]) == [
            BlockKind.TEXT,
            BlockKind.FOOTNOTE,
        ]

    def test_close_lines_in_the_upper_half_stay_text(self) -> None:
        """Keep closer set lines above the middle of the page as text, since a footnote stands at its foot."""
        epigraph = text(lines(BODY_TOP, NOTE_LINES, NOTE_PITCH, NOTE_HEIGHT))
        column = text(lines(PAGE_HEIGHT / 2, BODY_LINES // 2, BODY_PITCH, LINE_HEIGHT))

        assert kinds([epigraph, column]) == [BlockKind.TEXT, BlockKind.TEXT]

    def test_a_line_the_analysis_set_apart_joins_the_footnote(self) -> None:
        """Name a lone line of small type right above a footnote a footnote, and leave a lone line of the body."""
        first = text(lines(NOTE_TOP, 1, NOTE_PITCH, NOTE_HEIGHT))
        rest = text(lines(NOTE_TOP + NOTE_PITCH, NOTE_LINES, NOTE_PITCH, NOTE_HEIGHT))
        tall = text(lines(NOTE_TOP - BODY_PITCH, 1, BODY_PITCH, LINE_HEIGHT))

        assert kinds([body(), first, rest]) == [BlockKind.TEXT, BlockKind.FOOTNOTE, BlockKind.FOOTNOTE]
        assert kinds([body(), tall, rest]) == [BlockKind.TEXT, BlockKind.TEXT, BlockKind.FOOTNOTE]

    def test_the_last_line_of_a_footnote_joined_with_the_signature_mark_is_a_footnote(self) -> None:
        """Name a block of the last line of a footnote and a mark a line of the body below it a footnote."""
        notes = text(lines(NOTE_TOP, NOTE_LINES - 1, NOTE_PITCH, NOTE_HEIGHT))
        last = NOTE_TOP + (NOTE_LINES - 1) * NOTE_PITCH
        tail = text(lines(last, 1, NOTE_PITCH, NOTE_HEIGHT) + lines(last + BODY_PITCH, 1, BODY_PITCH, NOTE_HEIGHT))

        assert kinds([body(), notes, tail]) == [BlockKind.TEXT, BlockKind.FOOTNOTE, BlockKind.FOOTNOTE]

    @pytest.mark.parametrize('gap', [12.0, LINE_HEIGHT], ids=['closer-than-a-line', 'a-line-apart'])
    def test_a_page_number_right_under_the_footnote_stays_text(self, gap: float) -> None:
        """Leave a page number of digits, lower than a line of the body, as text however close under the footnote.

        :param gap: The white space between the footnote and the page number.
        :type gap: float
        """
        notes = text(lines(NOTE_TOP, NOTE_LINES, NOTE_PITCH, NOTE_HEIGHT))
        bottom = notes.rect.top + notes.rect.height
        number = text(lines(bottom + gap, 1, NOTE_PITCH, LINE_HEIGHT - 1))

        assert kinds([body(), notes, number]) == [BlockKind.TEXT, BlockKind.FOOTNOTE, BlockKind.TEXT]

    def test_a_line_of_the_body_merged_above_a_footnote_stays_text(self) -> None:
        """Split a line of the body a pixel lower than the others off a footnote the analysis merged it with."""
        above = NOTE_TOP - NOTE_GAP - BODY_PITCH
        merged = text(
            lines(above, 1, BODY_PITCH, LINE_HEIGHT - 1) + lines(NOTE_TOP, NOTE_LINES, NOTE_PITCH, NOTE_HEIGHT)
        )

        made = FoundLayout((body(), merged), blank(), CLASSICAL).blocks()

        assert [block.kind for block in made] == [BlockKind.TEXT, BlockKind.TEXT, BlockKind.FOOTNOTE]
        assert made[-1].rect.top == NOTE_TOP

    def test_a_misfitted_end_of_a_paragraph_above_running_text_stays_text(self) -> None:
        """Keep the last two lines of a paragraph as text when their baseline is fitted high and the body runs below."""
        paragraph = lines(PAGE_HEIGHT / 2, PARAGRAPH_LINES, BODY_PITCH, LINE_HEIGHT)
        paragraph[-1] = evolve(paragraph[-1], baseline=paragraph[-1].baseline - (BODY_PITCH - NOTE_PITCH))
        below = text(
            lines(PAGE_HEIGHT / 2 + (PARAGRAPH_LINES + 1) * BODY_PITCH, PARAGRAPH_LINES, BODY_PITCH, LINE_HEIGHT)
        )
        top = text(lines(BODY_TOP, PARAGRAPH_LINES, BODY_PITCH, LINE_HEIGHT))

        assert kinds([top, text(paragraph), below]) == [BlockKind.TEXT] * 3

    def test_a_page_number_apart_from_the_footnote_stays_text(self) -> None:
        """Leave a page number more than a line of the body below the footnote as text."""
        notes = text(lines(NOTE_TOP, NOTE_LINES, NOTE_PITCH, NOTE_HEIGHT))
        bottom = notes.rect.top + notes.rect.height
        number = text(lines(bottom + LINE_HEIGHT + 1, 1, NOTE_PITCH, NOTE_HEIGHT))

        assert kinds([body(), notes, number]) == [BlockKind.TEXT, BlockKind.FOOTNOTE, BlockKind.TEXT]

    def test_a_caption_keeps_its_kind(self) -> None:
        """Leave a caption as it is, which is no running text, even closer set at the foot of the page."""
        found = text(lines(NOTE_TOP, NOTE_LINES, NOTE_PITCH, NOTE_HEIGHT))
        caption = evolve(found, kind=BlockKind.CAPTION, body=False)

        assert kinds([body(), caption]) == [BlockKind.TEXT, BlockKind.CAPTION]


class TestDrawnBlocks:
    """Tests for FoundLayout.blocks on the pictures and the rules of a page."""

    @pytest.mark.parametrize(
        ('kind', 'rect', 'kept'),
        [
            (BlockKind.PICTURE, SPECK, False),
            (BlockKind.PICTURE, STROKE, False),
            (BlockKind.PICTURE, PLATE, True),
            (BlockKind.PICTURE, STRIP, False),
            (BlockKind.RULE, RULE, True),
            (BlockKind.RULE, SPECK, False),
        ],
        ids=['speck', 'stroke', 'plate', 'strip-in-the-text', 'rule', 'short-rule'],
    )
    def test_fragments_of_ink_are_left_out(self, kind: BlockKind, rect: Rect, *, kept: bool) -> None:
        """Leave out a picture or a rule smaller than a few lines of the body, and a picture thinner than one.

        Inside the column a picture lower than a few lines is a smudge on a line of the body and is left out too.

        :param kind: What the analysis took the block for.
        :type kind: BlockKind
        :param rect: Where it lies.
        :type rect: Rect
        :param kept: Whether the step records it.
        :type kept: bool
        """
        assert kinds([body(), drawn(kind, rect)]) == [BlockKind.TEXT, *([kind] if kept else [])]

    def test_a_strip_inside_lines_the_analysis_took_for_a_table_is_left_out(self) -> None:
        """Leave out a strip over lines of a paragraph the analysis named a table, as one inside running text."""
        column = text(lines(BODY_TOP, PARAGRAPH_LINES, BODY_PITCH, LINE_HEIGHT))
        found = text(lines(TABLE_TOP, NOTE_LINES, BODY_PITCH, LINE_HEIGHT))
        table = evolve(found, kind=BlockKind.TABLE, body=False)
        strip = evolve(STRIP, top=TABLE_TOP)

        assert kinds([column, table, drawn(BlockKind.PICTURE, strip)]) == [BlockKind.TEXT, BlockKind.TABLE]

    @pytest.mark.parametrize('counts', [(1, 1, 1), (1, 2)], ids=['three-single-lines', 'one-and-two-lines'])
    def test_a_frame_around_short_blocks_is_left_out(self, counts: tuple[int, ...]) -> None:
        """Leave out the picture of a frame around a title page, whose headings are blocks of one or two lines.

        :param counts: How many lines each heading inside the frame has.
        :type counts: tuple[int, ...]
        """
        tops = [BODY_TOP + i * HEADING_GAP for i in range(len(counts))]
        headings = [text(lines(top, count, BODY_PITCH, LINE_HEIGHT)) for top, count in zip(tops, counts, strict=True)]

        assert kinds([*headings, drawn(BlockKind.PICTURE, FRAME)]) == [BlockKind.TEXT] * len(counts)

    def test_a_stroke_inside_the_column_is_left_out_at_no_fragment_size(self) -> None:
        """Leave out a stroke thinner than a line inside the column though fragments of every size are kept."""
        params = ClassicalParams(fragment_lines=0)
        found = (body(), drawn(BlockKind.PICTURE, STROKE))

        assert [block.kind for block in FoundLayout(found, blank(), params).blocks()] == [BlockKind.TEXT]

    def test_a_picture_around_the_column_is_left_out(self) -> None:
        """Leave out the picture the analysis makes of a frame printed around the column, which holds the text."""
        notes = text(lines(NOTE_TOP, NOTE_LINES, NOTE_PITCH, NOTE_HEIGHT))

        assert kinds([body(), notes, drawn(BlockKind.PICTURE, FRAME)]) == [BlockKind.TEXT, BlockKind.FOOTNOTE]

    def test_a_drawing_around_lines_of_text_stays_a_picture(self) -> None:
        """Keep a map whose place names the analysis takes for running text, as its roads are no letters."""
        pixels = np.zeros((PAGE_HEIGHT, PAGE_WIDTH), dtype=np.uint8)
        pixels[ROAD] = INK

        assert kinds([body(), drawn(BlockKind.PICTURE, FRAME)], PageInk(pixels)) == [BlockKind.TEXT, BlockKind.PICTURE]

    def test_a_page_without_running_text_keeps_every_block(self) -> None:
        """Keep every block of a page whose text gives no pitch to measure a fragment or a footnote by."""
        assert kinds([drawn(BlockKind.PICTURE, SPECK), drawn(BlockKind.PICTURE, PLATE)]) == [
            BlockKind.PICTURE,
            BlockKind.PICTURE,
        ]


class TestLayoutParams:
    """Tests for LayoutParams."""

    def test_parameters_without_a_method_are_those_of_heron(self) -> None:
        """Read the parameters a recipe saved before the classical method as those of Docling Heron."""
        params = LayoutParams.model_validate({'confidence': 0.7}).root

        assert isinstance(params, HeronParams)
        assert params.confidence == pytest.approx(0.7)

    def test_the_classical_method_is_chosen_by_name(self) -> None:
        """Read the parameters of the classical method, which need no model of Heron."""
        params = LayoutParams.model_validate({'method': LayoutMethod.CLASSICAL, 'overlap': 0.3}).root

        assert isinstance(params, ClassicalParams)
        assert params.overlap == pytest.approx(0.3)
