"""Tests for the agreement of the text of a vision model with the lines Tesseract read in the same block."""

import pytest

from bookreviver.domain.text import FULL_CONFIDENCE, LINE_SEPARATOR, NO_CONFIDENCE
from bookreviver.plugins.recognition.agreement import Agreement, normalised

# Two lines of a block as Tesseract read them, with the misreadings it makes of small type
SEEN: tuple[str, ...] = ('Поздно явплся, голубчпкъ, прошипѣлъ', 'крупчатникъ: и безъ тебя')


class TestNormalised:
    """Tests for normalised."""

    def test_runs_of_spaces_and_empty_lines_are_dropped(self) -> None:
        """Verify a model that writes extra spaces and blank lines gives the same lines with one space between words."""
        written = LINE_SEPARATOR.join(['  Поздно   явился,', '', ' голубчикъ  ', ''])
        assert normalised(written) == LINE_SEPARATOR.join(['Поздно явился,', 'голубчикъ'])


class TestAgreement:
    """Tests for Agreement.lines."""

    def test_the_text_of_the_model_takes_the_line_breaks_of_tesseract(self) -> None:
        """Verify a model that writes the block as one line is cut where Tesseract ended its lines."""
        model = 'Поздно явился, голубчикъ, прошипѣлъ крупчатникъ: и безъ тебя'

        lines = Agreement(SEEN, model).lines()

        assert [' '.join(word.text for word in line) for line in lines] == [
            'Поздно явился, голубчикъ, прошипѣлъ',
            'крупчатникъ: и безъ тебя',
        ]

    def test_a_word_both_readers_read_the_same_is_sure_and_one_they_part_on_is_not(self) -> None:
        """Verify the confidence of a word is the share of its letters Tesseract read the same."""
        model = LINE_SEPARATOR.join(['Поздно явился, голубчикъ, прошипѣлъ', 'крупчатникъ: и безъ тебя'])

        confidence = {word.text: word.confidence for line in Agreement(SEEN, model).lines() for word in line}

        assert confidence['Поздно'] == FULL_CONFIDENCE
        assert confidence['прошипѣлъ'] == FULL_CONFIDENCE
        assert NO_CONFIDENCE < confidence['явился,'] < FULL_CONFIDENCE
        assert NO_CONFIDENCE < confidence['голубчикъ,'] < FULL_CONFIDENCE

    def test_a_word_the_model_spells_in_the_modern_way_is_doubted(self) -> None:
        """Verify a model that drops or changes a letter of the old spelling Tesseract read is caught on that word."""
        model = LINE_SEPARATOR.join(['Поздно явился, голубчикъ, прошипел', 'крупчатник: и без тебя'])

        confidence = {word.text: word.confidence for line in Agreement(SEEN, model).lines() for word in line}

        assert confidence['прошипел'] < FULL_CONFIDENCE
        assert confidence['крупчатник:'] < FULL_CONFIDENCE
        assert confidence['без'] < FULL_CONFIDENCE
        assert confidence['тебя'] == FULL_CONFIDENCE

    def test_a_line_the_model_left_out_has_no_words(self) -> None:
        """Verify every line of Tesseract gets its words, an empty list where the model wrote nothing of it."""
        agreement = Agreement(SEEN, '')

        assert agreement.lines() == [[], []]
        assert agreement.left_out == sum(len(line.split()) for line in SEEN)

    def test_a_line_the_model_left_out_at_the_start_of_a_block_takes_no_word(self) -> None:
        """Verify a noise line Tesseract found above the text, which the model rightly skips, gets none of its words."""
        agreement = Agreement(['\N{EM DASH} ..', *SEEN], LINE_SEPARATOR.join(SEEN))

        lines = agreement.lines()

        assert lines[0] == []
        assert [' '.join(word.text for word in line) for line in lines[1:]] == list(SEEN)
        assert agreement.left_out == len(['\N{EM DASH}', '..'])

    def test_a_line_the_model_left_out_at_the_end_of_a_block_takes_no_word(self) -> None:
        """Verify the last word the model wrote stays on its own line when the model leaves out the last line."""
        lines = Agreement(SEEN, SEEN[0]).lines()

        assert [' '.join(word.text for word in line) for line in lines] == [SEEN[0], '']

    def test_a_line_left_out_between_two_is_counted_and_charged_to_no_word(self) -> None:
        """Verify the words of a line the model left out are counted, and the words read beside it stay sure."""
        reference = ['alpha beta', 'gamma delta', 'epsilon zeta']

        agreement = Agreement(reference, LINE_SEPARATOR.join([reference[0], reference[2]]))

        assert {word.confidence for line in agreement.lines() for word in line} == {FULL_CONFIDENCE}
        assert agreement.left_out == len(reference[1].split())

    def test_a_line_left_out_before_one_that_begins_alike_takes_no_word_of_it(self) -> None:
        """Verify a line the model left out stays empty, though the next line begins with the same letters."""
        reference = ['and went home', 'and lay down', 'and rose early']

        lines = Agreement(reference, LINE_SEPARATOR.join([reference[0], reference[2]])).lines()

        assert [' '.join(word.text for word in line) for line in lines] == [reference[0], '', reference[2]]

    def test_a_letter_the_model_left_out_of_a_word_counts_against_that_word(self) -> None:
        """Verify a final hard sign the model drops lowers that word and leaves out no word."""
        agreement = Agreement(['и безъ тебя'], 'и без тебя')

        confidence = {word.text: word.confidence for line in agreement.lines() for word in line}

        assert confidence['без'] == len('без') / len('безъ')
        assert confidence['тебя'] == FULL_CONFIDENCE
        assert agreement.left_out == 0

    @pytest.mark.parametrize(
        ('reference', 'text', 'left_out'),
        [
            pytest.param(
                ['read it aloub', 'gone by noon', 'then we left'],
                'read it aloud\nthen we left',
                len(['gone', 'by', 'noon']),
                id='a-line-beside-a-misread-letter',
            ),
            pytest.param(
                ['read it aloud', 'gone by noon', 'then we left'],
                'read it aloud.',
                len(['gone', 'by', 'noon', 'then', 'we', 'left']),
                id='the-end-of-a-block-after-a-new-letter',
            ),
            pytest.param(['read it aloud'], 'read it loudly', 0, id='a-word-misread-whole'),
        ],
    )
    def test_words_left_out_beside_a_letter_the_two_part_on_are_counted(
        self, reference: list[str], text: str, left_out: int
    ) -> None:
        """Verify whole words of Tesseract in a run the model wrote otherwise count as left out, a misread word not.

        :param reference: The lines Tesseract read.
        :type reference: list[str]
        :param text: The text of the model.
        :type text: str
        :param left_out: The words expected to count as left out.
        :type left_out: int
        """
        agreement = Agreement(reference, text)

        assert agreement.left_out == left_out
