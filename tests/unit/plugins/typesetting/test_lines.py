"""Tests for PageSetter, which chooses the alignment and the size of each line of a page from its frame."""

import pytest
from attrs import evolve
from delayed_assert import assert_expectations, expect

from bookreviver.domain.geometry import Rect
from bookreviver.domain.text import ReadLine, ReadWord, WordDoubt
from bookreviver.domain.typesetting import LineAlign
from bookreviver.plugins.typesetting.lines import PageSetter

# A point a pixel, so the size a line fits is the width of its frame over its width at one point
POINT: float = 1.0
LEFT_EDGE: int = 100
RIGHT_EDGE: int = 500
LINE_HEIGHT: int = 20
# Notes are printed in smaller type, so their lines are lower than those of the text
NOTE_HEIGHT: int = 14
# Every line is 40 points wide at one point, so a frame as wide as the block fits 10 points
WIDTH_AT_ONE_POINT: float = 40.0
BODY: float = 10.0


def _line(left: int, right: int, top: int, *, block: int = 0, words: int = 4) -> ReadLine:
    """Build a read line of some words in a frame.

    :param left: Left edge of the frame.
    :type left: int
    :param right: Right edge of the frame.
    :type right: int
    :param top: Top of the frame.
    :type top: int
    :param block: Block of the line.
    :type block: int
    :param words: How many words the line has.
    :type words: int
    :returns: The line.
    :rtype: ReadLine
    """
    read = [ReadWord(text='слово', confidence=1.0, doubt=WordDoubt.SURE) for _ in range(words)]
    return ReadLine(block=block, box=Rect(left=left, top=top, width=right - left, height=LINE_HEIGHT), words=read)


def _note(line: ReadLine) -> ReadLine:
    """Make a line as low as a line of notes, which are printed in smaller type.

    :param line: The line.
    :type line: ReadLine
    :returns: The line with a lower frame.
    :rtype: ReadLine
    """
    return evolve(line, box=evolve(line.box, height=NOTE_HEIGHT))


def _setter(lines: list[ReadLine], widths: list[float] | None = None) -> PageSetter:
    """Build the setter of some lines, each as wide as ``WIDTH_AT_ONE_POINT`` unless told.

    :param lines: The lines.
    :type lines: list[ReadLine]
    :param widths: The width of each line at one point.
    :type widths: list[float] | None
    :returns: The setter.
    :rtype: PageSetter
    """
    return PageSetter(lines, widths=widths or [WIDTH_AT_ONE_POINT] * len(lines), points_per_pixel=POINT)


class TestPageSetter:
    """Tests for PageSetter.body_size and PageSetter.set."""

    def test_a_paragraph_is_justified_and_its_last_line_set_left(self) -> None:
        """Justify the lines that reach the right edge of the block and set flush left the one that stops short."""
        lines = [
            _line(LEFT_EDGE, RIGHT_EDGE, 0),
            _line(LEFT_EDGE, RIGHT_EDGE, 30),
            _line(LEFT_EDGE, 300, 60),
        ]

        set_lines = _setter(lines, [WIDTH_AT_ONE_POINT, WIDTH_AT_ONE_POINT, 20.0]).set(BODY)

        assert [line.align for line in set_lines.lines] == [LineAlign.JUSTIFY, LineAlign.JUSTIFY, LineAlign.LEFT]
        assert [line.size for line in set_lines.lines] == [BODY, BODY, BODY]
        assert set_lines.loose == 0

    def test_a_heading_and_a_line_amid_its_block_are_centred(self) -> None:
        """Centre a line alone in its block and a line as far from both edges of its block."""
        lines = [
            _line(250, 350, 0, block=0, words=1),
            _line(LEFT_EDGE, RIGHT_EDGE, 30, block=1),
            _line(200, 400, 60, block=1),
        ]

        set_lines = _setter(lines, [10.0, WIDTH_AT_ONE_POINT, 20.0]).set(BODY)

        assert [line.align for line in set_lines.lines] == [LineAlign.CENTRE, LineAlign.JUSTIFY, LineAlign.CENTRE]

    def test_the_body_is_the_size_most_lines_fit(self) -> None:
        """Measure the body type from the lines of a few words, leaving out a short one."""
        lines = [_line(LEFT_EDGE, RIGHT_EDGE, top) for top in (0, 30, 60)] + [_line(LEFT_EDGE, 200, 90, words=1)]

        assert _setter(lines).body_size() == pytest.approx(BODY)

    def test_notes_below_the_text_leave_the_body_type_as_it_is(self) -> None:
        """Measure the body type from the text when the notes below it have nearly as many lines."""
        text = [_line(LEFT_EDGE, RIGHT_EDGE, top) for top in (0, 30, 60)]
        notes = [_line(LEFT_EDGE, 340, top, block=1) for top in (90, 120)]

        assert _setter(text + notes).body_size() == pytest.approx(BODY)

    def test_notes_caught_in_the_block_of_the_text_are_set_in_their_own_type(self) -> None:
        """Set the text of a block in the body type and the notes read into the same block no larger than they fit."""
        text = [_line(LEFT_EDGE, RIGHT_EDGE, top) for top in (0, 30, 60)]
        notes = [_note(_line(LEFT_EDGE, 340, top)) for top in (90, 120)]

        set_lines = _setter(text + notes).set(BODY)

        assert [line.size for line in set_lines.lines] == pytest.approx([BODY, BODY, BODY, 6.0, 6.0])
        assert set_lines.loose == 0

    def test_as_many_notes_as_lines_of_the_text_leave_the_body_type_as_it_is(self) -> None:
        """Measure the body type from the text when the notes below it have as many lines."""
        text = [_line(LEFT_EDGE, RIGHT_EDGE, top) for top in (0, 30)]
        notes = [_line(LEFT_EDGE, 340, top, block=1) for top in (60, 90)]

        assert _setter(text + notes).body_size() == pytest.approx(BODY)

    def test_text_outnumbered_by_the_notes_of_its_block_keeps_the_body_type(self) -> None:
        """Set the lines of the text in the body type in a block whose notes have more lines than the text."""
        text = [_line(LEFT_EDGE, RIGHT_EDGE, top) for top in (0, 30)]
        notes = [_note(_line(LEFT_EDGE, 340, top)) for top in (60, 90, 120)]

        set_lines = _setter(text + notes).set(BODY)

        assert [line.size for line in set_lines.lines] == pytest.approx([BODY, BODY, 6.0, 6.0, 6.0])
        assert set_lines.loose == 0

    def test_a_note_that_lacks_words_keeps_the_type_of_its_block_and_is_set_loose(self) -> None:
        """Set a note as low as the others in their size, flush left and counted, though it fits the body type."""
        text = [_line(LEFT_EDGE, RIGHT_EDGE, top) for top in (0, 30)]
        notes = [_note(_line(LEFT_EDGE, 340, top, block=1)) for top in (60, 90, 120, 150)]

        set_lines = _setter(text + notes, [WIDTH_AT_ONE_POINT] * 5 + [23.0]).set(BODY)

        expect(set_lines.lines[5].size == pytest.approx(6.0))
        expect(set_lines.lines[5].align is LineAlign.LEFT)
        expect(set_lines.loose == 1)
        assert_expectations()

    def test_a_page_without_a_line_of_a_few_words_measures_nothing(self) -> None:
        """Measure no body type on a page whose lines have a word or two."""
        assert _setter([_line(LEFT_EDGE, RIGHT_EDGE, 0, words=2)]).body_size() is None

    def test_notes_keep_their_smaller_type(self) -> None:
        """Set a block whose lines fit a size far below the body type in that size."""
        lines = [_line(LEFT_EDGE, RIGHT_EDGE, 0, block=0), _line(LEFT_EDGE, RIGHT_EDGE, 30, block=0)]
        notes = [_line(LEFT_EDGE, 340, 60, block=1), _line(LEFT_EDGE, 340, 90, block=1)]

        set_lines = _setter(lines + notes).set(BODY)

        assert [line.size for line in set_lines.lines] == pytest.approx([BODY, BODY, 6.0, 6.0])

    def test_a_line_far_too_short_for_its_frame_is_set_left_as_loose(self) -> None:
        """Set flush left, and count, a justified line whose text fills its frame only with wide gaps."""
        lines = [_line(LEFT_EDGE, RIGHT_EDGE, top) for top in (0, 30, 60)]

        set_lines = _setter(lines, [WIDTH_AT_ONE_POINT, WIDTH_AT_ONE_POINT, 20.0]).set(BODY)

        assert set_lines.lines[2].align is LineAlign.LEFT
        assert set_lines.lines[2].size == BODY
        assert set_lines.loose == 1

    def test_a_line_is_never_set_larger_than_its_frame_holds(self) -> None:
        """Set a line that is wider in the typeface than the body type allows in the size it fits."""
        lines = [_line(LEFT_EDGE, RIGHT_EDGE, top) for top in (0, 30)]

        set_lines = _setter(lines, [WIDTH_AT_ONE_POINT, 50.0]).set(BODY)

        assert set_lines.lines[1].size == pytest.approx(8.0)

    def test_a_line_wider_in_another_spelling_is_set_no_larger_than_its_new_text_fits(self) -> None:
        """Set a line whose new text is wider smaller, and keep the size of one whose new text is as wide or narrower."""
        lines = [_line(LEFT_EDGE, RIGHT_EDGE, top) for top in (0, 30)]
        setter = _setter(lines)

        respelled = setter.respelled(setter.set(BODY), ['wider', 'narrower'], [50.0, 30.0])

        expect([line.text for line in respelled.lines] == ['wider', 'narrower'])
        expect(respelled.lines[0].size == pytest.approx(8.0))
        expect(respelled.lines[1].size == pytest.approx(BODY))
        assert_expectations()
