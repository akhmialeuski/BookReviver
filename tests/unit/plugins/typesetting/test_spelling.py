"""Tests for the spelling the lines of a page are set in."""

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

    def test_the_spelling_as_printed_leaves_the_text(self) -> None:
        """Leave the words as they were read."""
        lines = [_line('Онъ стоялъ подлѣ стола')]

        assert spelled(lines, Spelling.AS_PRINTED) == lines
