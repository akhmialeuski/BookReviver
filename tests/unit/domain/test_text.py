"""Tests for the text a step read on a page: the doubt of a word, the data of the page and its corrections."""

import pytest
from attrs import evolve

from bookreviver.domain.geometry import LineCorrection, Rect, TextCorrections
from bookreviver.domain.text import LINE_SEPARATOR, PageText, ReadLine, ReadWord, WordDoubt

DOUBTFUL_BELOW: float = 0.75
WRONG_BELOW: float = 0.5


def word(text: str, confidence: float) -> ReadWord:
    """Build a word judged with the limits of the tests.

    :param text: The word.
    :type text: str
    :param confidence: How sure the step is of it.
    :type confidence: float
    :returns: The word with its doubt.
    :rtype: ReadWord
    """
    doubt = WordDoubt.of(confidence, doubtful_below=DOUBTFUL_BELOW, wrong_below=WRONG_BELOW)
    return ReadWord(text=text, confidence=confidence, doubt=doubt)


PAGE: PageText = PageText(
    lines=[
        ReadLine(block=0, box=Rect(left=10, top=20, width=300, height=18), words=[word('Глава', 0.9)]),
        ReadLine(
            block=1,
            box=Rect(left=10, top=60, width=500, height=18),
            words=[word('Въ', 0.95), word('мірѣ', 0.6), word('ѳита', 0.2)],
        ),
    ]
)


class TestWordDoubt:
    """Tests for WordDoubt.of."""

    @pytest.mark.parametrize(
        ('confidence', 'doubt'),
        [
            (1.0, WordDoubt.SURE),
            (DOUBTFUL_BELOW, WordDoubt.SURE),
            (0.6, WordDoubt.DOUBTFUL),
            (WRONG_BELOW, WordDoubt.DOUBTFUL),
            (0.1, WordDoubt.LIKELY_WRONG),
        ],
        ids=['full', 'at-the-doubtful-limit', 'between', 'at-the-wrong-limit', 'below'],
    )
    def test_a_word_is_judged_by_the_limit_it_falls_below(self, confidence: float, doubt: WordDoubt) -> None:
        """Verify a word is doubtful below the first limit and likely wrong below the second, each limit itself sure.

        :param confidence: How sure the step is of the word.
        :type confidence: float
        :param doubt: The doubt expected.
        :type doubt: WordDoubt
        """
        assert WordDoubt.of(confidence, doubtful_below=DOUBTFUL_BELOW, wrong_below=WRONG_BELOW) is doubt


class TestPageText:
    """Tests for PageText."""

    def test_the_text_reads_line_by_line_with_its_letters_as_printed(self) -> None:
        """Verify the text joins the words of a line with a space and the lines with a line break."""
        assert PAGE.text == LINE_SEPARATOR.join(['Глава', 'Въ мірѣ ѳита'])

    def test_the_words_of_each_doubt_are_counted(self) -> None:
        """Verify each doubt counts its own words only."""
        assert [PAGE.count(doubt) for doubt in WordDoubt] == [2, 1, 1]

    def test_the_data_of_the_text_reads_back_as_the_same_text(self) -> None:
        """Verify the file a step writes gives the lines, the frames, the words and their doubt back unchanged."""
        assert PageText.from_data(PAGE.to_data()) == PAGE

    def test_the_suggestion_and_the_check_of_a_line_read_back_and_older_files_read_without_them(self) -> None:
        """Verify a line keeps what Proofreading gave it, and a file Recognition wrote reads as a line with neither."""
        proofread = PageText(lines=[evolve(PAGE.lines[1], suggestion='Въ мірѣ ѳита', checked=True), PAGE.lines[0]])

        assert (PageText.from_data(proofread.to_data()), PageText.from_data(PAGE.to_data()).lines[1].suggestion) == (
            proofread,
            None,
        )


def correction(line: int, read: str, text: str) -> TextCorrections:
    """Build the corrections of one line.

    :param line: Number of the line.
    :type line: int
    :param read: The line as the person found it.
    :type read: str
    :param text: The text they gave it.
    :type text: str
    :returns: The corrections.
    :rtype: TextCorrections
    """
    return TextCorrections(corrections=(LineCorrection(line=line, read=read, text=text),))


def page_of(*texts: str) -> PageText:
    """Build a page of lines of one sure word each.

    :param texts: The text of each line, top to bottom.
    :type texts: str
    :returns: The page.
    :rtype: PageText
    """
    return PageText(
        lines=[
            ReadLine(block=0, box=Rect(left=10, top=20 * index, width=300, height=18), words=[word(text, 1.0)])
            for index, text in enumerate(texts)
        ]
    )


class TestPageTextCorrected:
    """Tests for PageText.corrected, ReadLine.corrected and PageText.waiting."""

    def test_a_corrected_line_takes_the_text_is_checked_and_waits_no_more(self) -> None:
        """Verify the person's text replaces the words read, every one of them sure, and the other lines stay."""
        corrected = PAGE.corrected(correction(1, 'Въ мірѣ ѳита', 'Въ мірѣ ѳита.'))

        [heading, line] = corrected.text.lines
        assert (heading, line.text, line.checked, {word.doubt for word in line.words}, corrected.stale) == (
            PAGE.lines[0],
            'Въ мірѣ ѳита.',
            True,
            {WordDoubt.SURE},
            0,
        )
        assert (PAGE.waiting, corrected.text.waiting, corrected.text.checked) == (1, 0, 1)

    def test_a_correction_follows_its_line_to_another_number_after_a_new_reading(self) -> None:
        """Verify a correction finds the line that reads as it did when a line above was added since."""
        moved = PageText(lines=[PAGE.lines[0], *PAGE.lines])

        corrected = moved.corrected(correction(0, 'Въ мірѣ ѳита', 'Въ мірѣ это'))

        assert [line.text for line in corrected.text.lines] == ['Глава', 'Глава', 'Въ мірѣ это']

    def test_of_two_lines_that_read_the_same_the_nearer_to_the_number_takes_the_correction(self) -> None:
        """Verify the number of a correction chooses between lines that read alike."""
        twice = PageText(lines=[PAGE.lines[0], PAGE.lines[1], PAGE.lines[0]])

        corrected = twice.corrected(correction(2, 'Глава', 'Глава I'))

        assert [line.text for line in corrected.text.lines] == ['Глава', 'Въ мірѣ ѳита', 'Глава I']

    def test_a_correction_no_line_reads_as_is_stale_and_an_empty_one_drops_its_line(self) -> None:
        """Verify a lost correction is counted and left out, and a line given no text leaves the page."""
        corrections = TextCorrections(
            corrections=(
                LineCorrection(line=0, read='Глава', text=' '),
                LineCorrection(line=1, read='Въ міръ', text='Въ мірѣ'),
            )
        )

        corrected = PAGE.corrected(corrections)

        assert ([line.text for line in corrected.text.lines], corrected.stale) == (['Въ мірѣ ѳита'], 1)

    def test_a_correction_a_new_reading_agrees_with_holds_for_its_line(self) -> None:
        """Verify a line now read as the text a person gave takes their correction, checked and waiting no more."""
        corrections = TextCorrections(corrections=(LineCorrection(line=1, read='Въ мірѣ ѳнта', text='Въ  мірѣ ѳита'),))

        corrected = PAGE.corrected(corrections)

        [heading, line] = corrected.text.lines
        assert (heading, line.text, line.checked, corrected.stale, corrected.text.waiting) == (
            PAGE.lines[0],
            'Въ мірѣ ѳита',
            True,
            0,
            0,
        )

    def test_two_corrections_of_one_place_each_take_a_line_read_as_their_text(self) -> None:
        """Verify a correction is found by its text, so two that name one place after a new reading both hold."""
        corrections = TextCorrections(
            corrections=(
                LineCorrection(line=0, read='Глава', text='Глава I'),
                LineCorrection(line=0, read='Въ мірѣ ѳита', text='Въ мірѣ ѳита.'),
            )
        )

        corrected = PAGE.corrected(corrections)

        assert ([line.text for line in corrected.text.lines], corrected.stale) == (['Глава I', 'Въ мірѣ ѳита.'], 0)

    @pytest.mark.parametrize(
        'reread',
        [
            pytest.param(('да', 'да', 'нѣтъ'), id='a-line-lost-above'),
            pytest.param(('Глава', 'Глава', 'да', 'да', 'нѣтъ'), id='a-line-gained-above'),
        ],
    )
    def test_corrections_of_lines_that_read_the_same_keep_their_order_after_a_new_reading(
        self, reread: tuple[str, ...]
    ) -> None:
        """Verify two corrections of one text read never swap when the page is read with a line more or less.

        :param reread: The lines of the page as Recognition read it again.
        :type reread: tuple[str, ...]
        """
        corrections = TextCorrections(
            corrections=(
                LineCorrection(line=1, read='да', text='да,'),
                LineCorrection(line=2, read='да', text='да!'),
            )
        )

        corrected = page_of(*reread).corrected(corrections)

        texts = [line.text for line in corrected.text.lines]
        assert (texts[texts.index('да,') :], corrected.stale) == (['да,', 'да!', 'нѣтъ'], 0)

    def test_the_corrections_read_back_from_their_data(self) -> None:
        """Verify the edit the server stores gives the corrections back unchanged."""
        corrections = correction(1, 'Въ мірѣ ѳита', 'Въ мірѣ ѳита.')

        assert TextCorrections.from_data(corrections.to_data()) == corrections
