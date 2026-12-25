"""Tests for the guard of the spelling of the page in what a model of Proofreading suggests."""

import pytest

from bookreviver.plugins.proofreading.spelling import guarded, modern_forms, modernises, old_marks


class TestModern:
    """Tests for modern_forms and old_marks."""

    @pytest.mark.parametrize(
        ('old', 'new', 'marks'),
        [
            ('дѣло', 'дело', 1),
            ('міръ', 'мир', 2),
            ('добраго', 'доброго', 1),
            ('новыя', 'новые', 1),
            ('россія', 'россия', 2),
            ('исторія', 'история', 2),
            ('безполезный', 'бесполезный', 1),
            ('ѳеатръ', 'феатр', 2),
            ('въ', 'в', 1),
            ('ъ', 'ъ', 0),
            ('книга', 'книга', 0),
        ],
    )
    def test_a_word_of_the_old_spelling_is_written_as_the_reform_wrote_it(self, old: str, new: str, marks: int) -> None:
        """Verify each mark of the old spelling is counted and folded into the modern letter, ending or prefix.

        :param old: The word in the old spelling.
        :type old: str
        :param new: The word in the modern spelling.
        :type new: str
        :param marks: The marks of the old spelling in the word.
        :type marks: int
        """
        assert (new in modern_forms(old), old_marks(old)) == (True, marks)


class TestModernises:
    """Tests for modernises."""

    @pytest.mark.parametrize(
        ('read', 'suggested', 'expected'),
        [
            ('дѣло', 'дело', True),
            ('голубчикъ,', 'голубчик,', True),
            ('Міръ', 'Мир', True),
            ('Россія', 'Россия', True),
            ('линія,', 'линия,', True),
            ('новыя', 'новые', True),
            ('дело', 'дѣло', False),
            ('двло', 'дѣло', False),
            ('голубчпкъ', 'голубчикъ', False),
            ('дѣло', 'дѣло', False),
        ],
    )
    def test_only_a_word_that_loses_marks_of_the_old_spelling_and_nothing_else_is_modernised(
        self, read: str, suggested: str, *, expected: bool
    ) -> None:
        """Verify a suggestion that adds an old letter or corrects a misread one is no modernisation.

        :param read: The word as read.
        :type read: str
        :param suggested: The word the model suggests.
        :type suggested: str
        :param expected: Whether the suggestion only modernises the word.
        :type expected: bool
        """
        assert modernises(read, suggested) is expected


class TestGuarded:
    """Tests for guarded."""

    def test_the_modernised_words_are_put_back_and_the_corrections_kept(self) -> None:
        """Verify a line whose model fixed a misread word and modernised two others keeps the fix alone."""
        kept = guarded('Поздно явплся, голубчикъ, въ дѣлѣ', 'Поздно явился, голубчик, в деле')

        assert (kept.text, kept.modernised) == ('Поздно явился, голубчикъ, въ дѣлѣ', 3)

    def test_a_line_the_model_only_modernised_comes_back_as_read(self) -> None:
        """Verify nothing is left to suggest once every change was a modernisation."""
        kept = guarded('міръ и миръ', 'мир и мир')

        assert (kept.text, kept.modernised) == ('міръ и миръ', 2)

    def test_words_the_model_joined_are_left_as_it_wrote_them(self) -> None:
        """Verify a run that joins two words is no matter of spelling and stays as the model wrote it."""
        kept = guarded('кре стьянинъ', 'крестьянинъ')

        assert (kept.text, kept.modernised) == ('крестьянинъ', 0)
