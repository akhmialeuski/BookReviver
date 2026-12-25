"""Tests for the text a step of Recognition read on a page: the doubt of a word and the data of the page."""

import pytest

from bookreviver.domain.geometry import Rect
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
