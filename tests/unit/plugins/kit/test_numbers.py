"""Tests for how the number reader of the kit settles what Tesseract read into a page number."""

import pytest

from bookreviver.domain.geometry import Rect
from bookreviver.plugins.kit.numbers import MIN_CONFIDENCE, ReadNumber, settled_number

# The glyphs of a number of a preface 12 pixels high, and of «xxx», whose x is wider than it is high
GLYPH_HEIGHT: int = 12
SURE: float = 87.0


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
            pytest.param('X1V', 'XIV', id='one-for-i'),
            pytest.param('Vi1', 'vii', id='one-for-small-i'),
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


class TestAcceptedRead:
    """Tests for ReadNumber.accepted."""

    @pytest.mark.parametrize(
        ('text', 'width', 'confidence', 'kept'),
        [
            pytest.param('X1V', 27, SURE, True, id='i-read-as-one'),
            pytest.param('xxx', 40, SURE, True, id='three-wide-glyphs'),
            pytest.param('62', 20, SURE, True, id='arabic'),
            pytest.param('xlii', 40, SURE, True, id='small-roman-whose-l-may-be-an-i'),
            pytest.param('1a', 20, SURE, False, id='a-letter-outside-roman-numbers'),
            pytest.param('X1V', 27, MIN_CONFIDENCE - 1, False, id='unsure'),
            pytest.param('xi', 60, SURE, False, id='glyphs-too-wide'),
        ],
    )
    def test_a_read_is_kept_only_when_it_is_a_number_that_fits_its_glyphs(
        self, text: str, width: int, confidence: float, *, kept: bool
    ) -> None:
        """Keep a sure read of digits or of Roman letters, the digit 1 among them, whose glyphs are not too wide for it.

        :param text: What Tesseract read.
        :type text: str
        :param width: Width of the frame of the glyphs.
        :type width: int
        :param confidence: The confidence of Tesseract.
        :type confidence: float
        :param kept: Whether the read is a number.
        :type kept: bool
        """
        frame = Rect(left=300, top=790, width=width, height=GLYPH_HEIGHT)

        assert (ReadNumber.accepted(text, confidence, frame) is not None) is kept
