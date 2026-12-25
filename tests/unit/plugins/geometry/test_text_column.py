"""Tests for the column of the lines of text of a page and the marks that lie beside it, on ink drawn for the tests."""

from typing import TYPE_CHECKING

import cv2
import numpy as np
import pytest
from delayed_assert import assert_expectations, expect

from bookreviver.plugins.geometry.text_column import Smear, TextColumn

if TYPE_CHECKING:
    from collections.abc import Callable

    from numpy.typing import NDArray

type Box = tuple[int, int, int, int]

INK: int = 255
PAGE_PX: tuple[int, int] = (600, 800)
GLYPH_HEIGHT_PX: int = 12
# How many glyphs a word printed in the margin has
WORD_GLYPHS: int = 3
BODY_LEFT_PX: int = 120
BODY_RIGHT_PX: int = 520
BODY_TOP_PX: int = 150
LINE_PITCH_PX: int = 28
LINES: int = 20
WORD_WIDTHS_PX: tuple[int, ...] = (30, 52, 41, 75, 36, 63)
WORD_GAP_PX: int = 10
SPECK: Box = (50, 400, 14, 14)
SPECK_BELOW: Box = (50, 760, 14, 14)
PAGE_NUMBER: Box = (300, 100, 24, 12)
WORD_IN_MARGIN: Box = (40, 300, 60, 12)
PICTURE: Box = (10, 500, 100, 100)
# A stroke drawn from the first word of the line at 402 out into the left margin, and a rule as tall inside the column
STROKE_POINTS: NDArray[np.int32] = np.array([[125, 405], [60, 430], [30, 480], [8, 540]], dtype=np.int32)
STROKE_WIDTH_PX: int = 2
RULE: Box = (300, 200, 2, 120)
# A frame of a thin rule printed round the text, a circle printed round a caption that runs out of the column, and a
# large initial that hangs in the margin beside the first lines
FRAME: Box = (100, 130, 440, 580)
RULE_WIDTH_PX: int = 1
CIRCLE_CENTRE: tuple[int, int] = (320, 420)
CIRCLE_RADIUS_PX: int = 230
INITIAL: Box = (60, 150, 45, 50)
# A figure under three lines of text: an empty ring wider than their column
FIGURE_LINES: int = 3
RING_CENTRE: tuple[int, int] = (320, 520)
RING_RADIUS_PX: int = 250
# Line numbers of a poem set in the right margin every fifth line, each one or two digits
LINE_NUMBERS: tuple[Box, ...] = ((540, 262, 8, 12), (536, 402, 16, 12), (536, 542, 16, 12))
# A cross a reader drew in pencil in the left margin, over four glyphs tall
CROSS: Box = (40, 300, 54, 56)
PENCIL_WIDTH_PX: int = 2
# The width of the strokes of a glyph printed in light type, so thin that a short word fills as little of its box as
# a drawn mark
LIGHT_STROKE_PX: int = 1
# A tick a reader drew in the left margin, broken into three strokes where the pencil was light
TICK_STROKES: tuple[NDArray[np.int32], ...] = (
    np.array([[40, 450], [48, 462]], dtype=np.int32),
    np.array([[51, 465], [60, 474]], dtype=np.int32),
    np.array([[63, 470], [90, 430]], dtype=np.int32),
)
# A faint speck in the margin set to the same left edge as the speck beside the lines, too light to be print
FAINT_SPECK: Box = (50, 600, 3, 3)


def body() -> NDArray[np.uint8]:
    """Draw the ink of lines of separate words in the body of a page.

    :returns: The ink as 255 on 0.
    :rtype: NDArray[np.uint8]
    """
    width, height = PAGE_PX
    ink = np.zeros((height, width), dtype=np.uint8)
    for line in range(LINES):
        top, left, word = BODY_TOP_PX + line * LINE_PITCH_PX, BODY_LEFT_PX, line
        while left < BODY_RIGHT_PX:
            right = min(left + WORD_WIDTHS_PX[word % len(WORD_WIDTHS_PX)], BODY_RIGHT_PX)
            ink[top : top + GLYPH_HEIGHT_PX, left:right] = INK
            left, word = right + WORD_GAP_PX, word + 1
    return ink


def fill(ink: NDArray[np.uint8], box: Box) -> None:
    """Fill a box of the page with ink.

    :param ink: The ink of the page.
    :type ink: NDArray[np.uint8]
    :param box: Left, top, width and height of the box.
    :type box: Box
    """
    left, top, width, height = box
    ink[top : top + height, left : left + width] = INK


def word(ink: NDArray[np.uint8], box: Box) -> None:
    """Draw a short word of separate glyphs that fills a box.

    :param ink: The ink of the page.
    :type ink: NDArray[np.uint8]
    :param box: Left, top, width and height of the word.
    :type box: Box
    """
    left, top, width, height = box
    pitch = width // (2 * WORD_GLYPHS - 1)
    for glyph in range(WORD_GLYPHS):
        fill(ink, (left + 2 * glyph * pitch, top, pitch, height))


def light_word(ink: NDArray[np.uint8], box: Box) -> None:
    """Draw a short word of glyphs printed in thin outline that fills a box.

    :param ink: The ink of the page.
    :type ink: NDArray[np.uint8]
    :param box: Left, top, width and height of the word.
    :type box: Box
    """
    left, top, width, height = box
    pitch = width // (2 * WORD_GLYPHS - 1)
    for glyph in range(WORD_GLYPHS):
        start = left + 2 * glyph * pitch
        cv2.rectangle(ink, (start, top), (start + pitch - 1, top + height - 1), INK, LIGHT_STROKE_PX)


def column_of(ink: NDArray[np.uint8]) -> TextColumn:
    """Find the lines of text of the ink.

    :param ink: The ink of the page.
    :type ink: NDArray[np.uint8]
    :returns: The column.
    :rtype: TextColumn
    """
    return TextColumn(ink=ink, glyph_height=GLYPH_HEIGHT_PX, smear=Smear.of(ink.shape))


def marked_boxes(ink: NDArray[np.uint8], faint: frozenset[Box] = frozenset()) -> set[Box]:
    """Smear the ink into blocks and give the boxes of the blocks the column tells to be marks.

    :param ink: The ink of the page.
    :type ink: NDArray[np.uint8]
    :param faint: The boxes of the blocks too light to be content.
    :type faint: frozenset[Box]
    :returns: Left, top, width and height of every block that is a mark.
    :rtype: set[Box]
    """
    blocks = Smear.of(ink.shape).blocks(ink)
    boxes = [(int(row[0]), int(row[1]), int(row[2]), int(row[3])) for row in blocks.stats]
    kept = np.array([box not in faint for box in boxes], dtype=np.bool_)
    marks = column_of(ink).marks(blocks, kept)
    return {box for box, marked in zip(boxes, marks, strict=True) if marked}


def drawn_on_body(draw: Callable[[NDArray[np.uint8]], None]) -> tuple[NDArray[np.uint8], Box]:
    """Draw a mark on the body of a page and measure the box of the ink drawn.

    :param draw: How the mark is drawn.
    :type draw: Callable[[NDArray[np.uint8]], None]
    :returns: The ink of the page and left, top, width and height of the mark.
    :rtype: tuple[NDArray[np.uint8], Box]
    """
    width, height = PAGE_PX
    mark = np.zeros((height, width), dtype=np.uint8)
    draw(mark)
    left, top, wide, tall = cv2.boundingRect(mark)
    return body() | mark, (left, top, wide, tall)


def tick(ink: NDArray[np.uint8]) -> None:
    """Draw the thin tick broken into strokes.

    :param ink: The ink of the page.
    :type ink: NDArray[np.uint8]
    """
    cv2.polylines(ink, list(TICK_STROKES), isClosed=False, color=INK, thickness=PENCIL_WIDTH_PX)


def cross(ink: NDArray[np.uint8], box: Box) -> None:
    """Draw a cross of two thin lines from corner to corner of a box.

    :param ink: The ink of the page.
    :type ink: NDArray[np.uint8]
    :param box: Left, top, width and height of the cross.
    :type box: Box
    """
    left, top, width, height = box
    right, bottom = left + width - 1, top + height - 1
    cv2.line(ink, (left, top), (right, bottom), INK, PENCIL_WIDTH_PX)
    cv2.line(ink, (left, bottom), (right, top), INK, PENCIL_WIDTH_PX)


def stroke_pixels(column: TextColumn, ink: NDArray[np.uint8]) -> int:
    """Count the pixels of ink that the column takes out as strokes.

    :param column: The column of the page.
    :type column: TextColumn
    :param ink: The ink of the page.
    :type ink: NDArray[np.uint8]
    :returns: How many pixels of ink are gone once the strokes are out.
    :rtype: int
    """
    return int(np.count_nonzero(ink) - np.count_nonzero(column.without(column.strokes())))


class TestTextColumnMarks:
    """Tests for the blocks TextColumn tells to be marks beside the lines of text."""

    def test_a_speck_beside_the_lines_is_a_mark(self) -> None:
        """Verify a speck in the margin at the height of the lines is the one block told."""
        ink = body()
        fill(ink, SPECK)
        assert marked_boxes(ink) == {SPECK}

    @pytest.mark.parametrize(
        ('draw', 'box'),
        [
            (word, WORD_IN_MARGIN),
            (light_word, WORD_IN_MARGIN),
            (fill, PAGE_NUMBER),
            (fill, SPECK_BELOW),
            (fill, INITIAL),
        ],
        ids=[
            'word-in-the-margin',
            'light-word-in-the-margin',
            'page-number-above',
            'speck-below-the-lines',
            'initial-in-the-margin',
        ],
    )
    def test_text_beside_the_lines_and_ink_above_or_below_them_are_no_marks(
        self, draw: Callable[[NDArray[np.uint8], Box], None], box: Box
    ) -> None:
        """Verify a word of several glyphs beside the lines, and ink above or below the lines, are left as they are.

        :param draw: How the ink is drawn.
        :type draw: Callable[[NDArray[np.uint8], Box], None]
        :param box: Where it is drawn.
        :type box: Box
        """
        ink = body()
        draw(ink, box)
        assert marked_boxes(ink) == set()

    def test_numbers_in_a_series_in_the_margin_are_no_marks(self) -> None:
        """Verify the line numbers of a poem, one or two digits set to a common edge, are left as they are."""
        ink = body()
        for number in LINE_NUMBERS:
            fill(ink, number)
        assert marked_boxes(ink) == set()

    def test_a_cross_drawn_beside_the_lines_is_a_mark(self) -> None:
        """Verify a thin cross a few glyphs tall in the margin is told, though it is taller than a speck."""
        ink, box = drawn_on_body(lambda mark: cross(mark, CROSS))
        assert marked_boxes(ink) == {box}

    def test_a_drawn_mark_broken_into_strokes_is_a_mark(self) -> None:
        """Verify a thin tick the smear joins from three strokes is told, though it has as many pieces as a word."""
        ink, box = drawn_on_body(tick)
        assert marked_boxes(ink) == {box}

    def test_a_speck_too_faint_for_content_makes_no_series_with_a_mark(self) -> None:
        """Verify a speck left out as no content does not make the mark it shares an edge with a number of a series."""
        ink = body()
        fill(ink, SPECK)
        fill(ink, FAINT_SPECK)
        expect(marked_boxes(ink) == set())
        expect(marked_boxes(ink, faint=frozenset({FAINT_SPECK})) == {SPECK})
        assert_expectations()

    def test_a_page_without_lines_has_no_column_and_no_marks(self) -> None:
        """Verify specks alone make no line, so nothing is measured against a column."""
        width, height = PAGE_PX
        ink = np.zeros((height, width), dtype=np.uint8)
        fill(ink, SPECK)
        column = column_of(ink)

        expect(not column.found)
        expect(not column.strokes().any())
        expect(marked_boxes(ink) == set())
        assert_expectations()


class TestTextColumnStrokes:
    """Tests for the pieces of ink TextColumn tells to be strokes of a pen."""

    def test_a_stroke_joined_to_a_word_and_running_into_the_margin_is_taken_out(self) -> None:
        """Verify the stroke and the word it touches are taken out, and the rest of the text stays."""
        ink = body()
        clean = np.count_nonzero(ink)
        cv2.polylines(ink, [STROKE_POINTS], isClosed=False, color=INK, thickness=STROKE_WIDTH_PX)

        gone = stroke_pixels(column_of(ink), ink)
        line = (int(STROKE_POINTS[0][1]) - BODY_TOP_PX) // LINE_PITCH_PX
        first_word = WORD_WIDTHS_PX[line % len(WORD_WIDTHS_PX)] * GLYPH_HEIGHT_PX

        expect(gone > np.count_nonzero(ink) - clean)
        expect(gone <= np.count_nonzero(ink) - clean + first_word)
        assert_expectations()

    @pytest.mark.parametrize(
        'box',
        [PICTURE, RULE, INITIAL],
        ids=['picture-in-the-margin', 'rule-inside-the-column', 'initial-in-the-margin'],
    )
    def test_a_picture_a_rule_and_an_initial_are_no_strokes(self, box: Box) -> None:
        """Verify a dense picture reaching into the margin, a thin rule inside the column and an initial beside it stay.

        :param box: Left, top, width and height of the ink drawn.
        :type box: Box
        """
        ink = body()
        fill(ink, box)
        assert stroke_pixels(column_of(ink), ink) == 0

    def test_a_frame_round_the_text_and_a_circle_round_a_caption_are_no_strokes(self) -> None:
        """Verify a thin closed line that runs out of the column but encloses print is kept."""
        framed = body()
        left, top, width, height = FRAME
        cv2.rectangle(framed, (left, top), (left + width, top + height), INK, RULE_WIDTH_PX)
        circled = body()
        cv2.circle(circled, CIRCLE_CENTRE, CIRCLE_RADIUS_PX, INK, RULE_WIDTH_PX)

        expect(stroke_pixels(column_of(framed), framed) == 0)
        expect(stroke_pixels(column_of(circled), circled) == 0)
        assert_expectations()

    def test_a_figure_that_touches_no_line_is_no_stroke(self) -> None:
        """Verify a thin empty ring of a figure under the lines, reaching out of their column, is kept."""
        ink = body()
        ink[BODY_TOP_PX + FIGURE_LINES * LINE_PITCH_PX :] = 0
        cv2.circle(ink, RING_CENTRE, RING_RADIUS_PX, INK, RULE_WIDTH_PX)
        assert stroke_pixels(column_of(ink), ink) == 0
