"""Tests for the spelling the lines of a page are set in."""

import pytest

from bookreviver.domain.geometry import Rect
from bookreviver.domain.text import ReadLine, ReadWord, WordDoubt
from bookreviver.plugins.typesetting.spelling import Spelling, spelled

BOX: Rect = Rect(left=0, top=0, width=400, height=20)


def _line(text: str) -> ReadLine:
    """Build a read line of the words of a text.

    :param text: The words, one space apart.
    :type text: str
    :returns: The line.
    :rtype: ReadLine
    """
    words = [ReadWord(text=word, confidence=1.0, doubt=WordDoubt.SURE) for word in text.split()]
    return ReadLine(block=0, box=BOX, words=words)


class TestSpelled:
    """Tests for spelled."""

    def test_modern_spelling_follows_the_reform(self) -> None:
        """Spell the old letters, the hard sign at the end of a word and the old endings and prefixes anew."""
        lines = [_line('Онъ стоялъ подлѣ письменнаго стола,'), _line('безсмертіе Ѳомы и Іоанна, ея мѵро')]

        modern = spelled(lines, Spelling.MODERN)

        assert [line.text for line in modern] == [
            'Он стоял подле письменного стола,',
            'бессмертие Фомы и Иоанна, её миро',
        ]

    def test_a_line_keeps_its_words_and_its_frame(self) -> None:
        """Keep the number of words of a line, their confidence and the frame of the line."""
        [line] = spelled([_line('всѣхъ своихъ дѣтей.')], Spelling.MODERN)

        assert len(line.words) == 3
        assert line.box == BOX
        assert all(word.doubt is WordDoubt.SURE for word in line.words)

    def test_a_word_keeps_the_capitals_it_was_printed_with(self) -> None:
        """Keep the capital of a word that opens a sentence and the capitals of a word printed in them."""
        [line] = spelled([_line('Ея слова. Однѣ ГЛАВЫ')], Spelling.MODERN)

        assert line.text == 'Её слова. Одни ГЛАВЫ'

    def test_a_word_broken_over_two_lines_is_spelt_whole(self) -> None:
        """Spell a word broken with a hyphen at the end of a line as one word, broken again in the same place."""
        lines = spelled([_line('ихъ воз-'), _line('питаніе шло')], Spelling.MODERN)

        assert [line.text for line in lines] == ['их вос-', 'питание шло']

    @pytest.mark.parametrize(
        ('printed', 'modern'),
        [
            pytest.param(('какъ-', 'то было'), ['как-', 'то было'], id='compound before a consonant'),
            pytest.param(('Санктъ-', 'Петербургъ'), ['Санкт-', 'Петербург'], id='compound before a capital'),
            pytest.param(('объ-', 'явленіе'), ['объ-', 'явление'], id='word divided before a vowel'),
        ],
    )
    def test_a_hard_sign_before_the_break_ends_a_word_unless_it_divides_one(
        self, printed: tuple[str, str], modern: list[str]
    ) -> None:
        """Spell the halves of a compound broken at its hyphen apart, and a word the hard sign divides whole.

        :param printed: The two lines as read.
        :type printed: tuple[str, str]
        :param modern: The two lines expected in the modern spelling.
        :type modern: list[str]
        """
        lines = spelled([_line(text) for text in printed], Spelling.MODERN)

        assert [line.text for line in lines] == modern

    @pytest.mark.parametrize(
        ('printed', 'modern'),
        [
            pytest.param(
                'сталъ \N{CYRILLIC SMALL LETTER HARD SIGN} домъ',
                'стал \N{CYRILLIC SMALL LETTER HARD SIGN} дом',
                id='lone hard sign',
            ),
            pytest.param('онъ \N{CYRILLIC SMALL LETTER BYELORUSSIAN-UKRAINIAN I} я', 'он и я', id='lone old i'),
        ],
    )
    def test_a_word_of_one_letter_has_only_its_retired_letter_replaced(self, printed: str, modern: str) -> None:
        """Set a stray hard sign as read and turn a lone old i into the modern Cyrillic letter, not a Latin one.

        :param printed: The line as read.
        :type printed: str
        :param modern: The line expected in the modern spelling.
        :type modern: str
        """
        [line] = spelled([_line(printed)], Spelling.MODERN)

        assert line.text == modern

    def test_the_spelling_as_printed_leaves_the_text(self) -> None:
        """Leave the words as they were read."""
        lines = [_line('Онъ стоялъ подлѣ стола')]

        assert spelled(lines, Spelling.AS_PRINTED) == lines
