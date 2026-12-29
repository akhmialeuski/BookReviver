"""Tests for how the number reader of the kit settles what Tesseract read into a page number."""

import pytest

from bookreviver.plugins.kit.numbers import settled_number


class TestSettledNumber:
    """Tests for settled_number."""

    @pytest.mark.parametrize(
        ('read', 'number'),
        [
            pytest.param('29', '29', id='digits'),
            pytest.param('Ill', 'III', id='capital-i-and-small-l'),
            pytest.param('lll', 'iii', id='small-l-for-small-i'),
            pytest.param('Vill', 'viii', id='small-i-tells-the-case'),
            pytest.param('XiV', 'xiv', id='small-i-against-the-first-letter'),
            pytest.param('XIV', 'XIV', id='capital'),
        ],
    )
    def test_a_read_that_spells_a_number_gives_it_in_one_case(self, read: str, number: str) -> None:
        """Give a read in Roman letters as the number it spells, in the case its letters of two shapes tell.

        :param read: What Tesseract read.
        :type read: str
        :param number: The number given.
        :type number: str
        """
        assert settled_number(read) == number

    @pytest.mark.parametrize(
        'read',
        [
            pytest.param('xX', id='x-read-twice'),
            pytest.param('XxX', id='xx-read-with-a-third-x'),
            pytest.param('IIII', id='no-numeral'),
            pytest.param('xl', id='forty-or-eleven'),
            pytest.param('Xl', id='forty-or-eleven-after-a-capital'),
        ],
    )
    def test_a_read_that_spells_no_single_number_is_refused(self, read: str) -> None:
        """Refuse a read that spells no Roman number, one only in a mix of cases, or two numbers at once.

        :param read: What Tesseract read.
        :type read: str
        """
        assert settled_number(read) is None
