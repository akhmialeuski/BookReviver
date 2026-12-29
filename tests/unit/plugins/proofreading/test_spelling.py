"""Tests for the guard of the spelling of the page in what a model of Proofreading suggests."""

import pytest

from bookreviver.plugins.proofreading.spelling import SpellingGuard


class TestModernises:
    """Tests for SpellingGuard.modernises."""

    @pytest.mark.parametrize(
        ('read', 'suggested', 'expected'),
        [
            pytest.param('дѣло', 'дело', True, id='yat'),
            pytest.param('голубчикъ,', 'голубчик,', True, id='final-hard-sign'),
            pytest.param('Міръ', 'Мир', True, id='decimal-i-in-capitals'),
            pytest.param('Россія', 'Россия', True, id='noun-in-iya'),
            pytest.param('линія,', 'линия,', True, id='noun-in-iya-with-comma'),
            pytest.param('новыя', 'новые', True, id='adjective-ending'),
            pytest.param('добраго', 'доброго', True, id='genitive-ending'),
            pytest.param('безполезный', 'бесполезный', True, id='prefix'),
            pytest.param('ея', 'её', True, id='pronoun-from-the-dictionary'),
            pytest.param('однѣ', 'одни', True, id='plural-from-the-dictionary'),
            pytest.param('вѣкъ', 'вѣк', True, id='only-the-hard-sign-dropped'),
            pytest.param('дело', 'дѣло', False, id='yat-added'),
            pytest.param('двло', 'дѣло', False, id='misread-letter'),
            pytest.param('голубчпкъ', 'голубчикъ', False, id='misread-letter-in-old-spelling'),
            pytest.param('голубчпкъ', 'голубчик', False, id='misread-letter-and-modernised'),
            pytest.param('дѣло', 'дѣло', False, id='same-word'),
            pytest.param('идея', 'идеи', False, id='modern-word-corrected'),
        ],
    )
    def test_only_a_word_that_becomes_the_same_modern_word_and_nears_it_is_modernised(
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
        assert SpellingGuard().modernises(read, suggested) is expected


class TestGuarded:
    """Tests for SpellingGuard.guarded."""

    def test_the_modernised_words_are_put_back_and_the_corrections_kept(self) -> None:
        """Verify a line whose model fixed a misread word and modernised three others keeps the fix alone."""
        kept = SpellingGuard().guarded('Поздно явплся, голубчикъ, въ дѣлѣ', 'Поздно явился, голубчик, в деле')

        assert (kept.text, kept.modernised) == ('Поздно явился, голубчикъ, въ дѣлѣ', 3)

    def test_a_line_the_model_only_modernised_comes_back_as_read(self) -> None:
        """Verify nothing is left to suggest once every change was a modernisation."""
        kept = SpellingGuard().guarded('міръ и миръ', 'мир и мир')

        assert (kept.text, kept.modernised) == ('міръ и миръ', 2)

    def test_words_the_model_joined_are_left_as_it_wrote_them(self) -> None:
        """Verify a run that joins two words is no matter of spelling and stays as the model wrote it."""
        kept = SpellingGuard().guarded('кре стьянинъ', 'крестьянинъ')

        assert (kept.text, kept.modernised) == ('крестьянинъ', 0)
