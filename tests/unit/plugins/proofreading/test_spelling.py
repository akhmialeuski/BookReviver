"""Tests for the guard of the spelling of the page in what a model of Proofreading suggests."""

import pytest

from bookreviver.plugins.proofreading.spelling import SpellingGuard

# The modern pronoun of the old genitive ``ея`` without the dots of yo, whose letters all look like Latin ones
DOTLESS_HER: str = '\N{CYRILLIC SMALL LETTER IE}\N{CYRILLIC SMALL LETTER IE}'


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
            pytest.param('русскія', 'русские', True, id='plural-adjective-in-decimal-i-and-ya'),
            pytest.param('хорошія', 'хорошие', True, id='plural-adjective-after-a-hushing-letter'),
            pytest.param('древнія', 'древние', True, id='plural-adjective-in-soft-n'),
            pytest.param('послѣднія', 'последние', True, id='plural-adjective-with-yat'),
            pytest.param('выя', 'вые', True, id='plural-ending-after-a-broken-word'),
            pytest.param('добраго', 'доброго', True, id='genitive-ending'),
            pytest.param('безполезный', 'бесполезный', True, id='prefix'),
            pytest.param('ея', 'её', True, id='pronoun-from-the-dictionary'),
            pytest.param('ея', DOTLESS_HER, True, id='pronoun-without-the-dots-of-yo'),
            pytest.param('нея', 'нее', True, id='pronoun-after-a-preposition-without-the-dots-of-yo'),
            pytest.param('звѣзды', 'звёзды', True, id='yat-become-yo'),
            pytest.param('пріобрѣлъ', 'приобрёл', True, id='yat-become-yo-with-decimal-i-and-hard-sign'),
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

    @pytest.mark.parametrize(
        ('read', 'suggested', 'expected'),
        [
            pytest.param('Онъ сталъ домъ', '— Он стал дом', '— Онъ сталъ домъ', id='dash-added'),
            pytest.param(
                'Онъ пришелъ въдомъ брата',
                'Он пришел в дом брата',
                'Онъ пришелъ в дом брата',
                id='word-split',
            ),
        ],
    )
    def test_an_added_or_split_word_leaves_the_words_around_it_guarded(
        self, read: str, suggested: str, expected: str
    ) -> None:
        """Verify the words a model only modernised are put back where it also added or split a word.

        :param read: The line as read.
        :type read: str
        :param suggested: The line the model suggests.
        :type suggested: str
        :param expected: The suggestion once the modernised words are put back.
        :type expected: str
        """
        assert SpellingGuard().guarded(read, suggested).text == expected

    @pytest.mark.parametrize(
        ('read', 'suggested', 'expected'),
        [
            pytest.param('въ дѣло,', 'в дело.', 'въ дѣло.', id='punctuation-corrected'),
            pytest.param('и міръ', 'и Мир!', 'и Міръ!', id='capital-and-punctuation-corrected'),
        ],
    )
    def test_a_word_put_back_keeps_the_punctuation_and_the_capital_of_the_suggestion(
        self, read: str, suggested: str, expected: str
    ) -> None:
        """Verify the letters read come back with the punctuation and the first capital the model corrected.

        :param read: The line as read.
        :type read: str
        :param suggested: The line the model suggests.
        :type suggested: str
        :param expected: The suggestion once the modernised words are put back.
        :type expected: str
        """
        assert SpellingGuard().guarded(read, suggested).text == expected
