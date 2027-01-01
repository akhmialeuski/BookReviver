"""Tests for the symbols that despeckling protects, checked without the weights of a language."""

from math import nextafter
from unittest.mock import Mock

import numpy as np
import pytest
from pydantic import ValidationError
from tesserocr import PyResultIterator

from bookreviver.plugins.cleanup.despeckle import DespeckleParams, SpeckFinder, is_mark, protects_symbol
from bookreviver.plugins.kit.tess import ANY_CONFIDENCE, FULL_CONFIDENCE

PRINTED_SYMBOLS = ('=', '+', '÷', '±', '\N{MULTIPLICATION SIGN}', '€', '°', '½', '²', '₈')
ORDINARY_LETTER = 'x'
ACCENTED = 'ё'
DECOMPOSED = '\N{CYRILLIC SMALL LETTER IE}\N{COMBINING DIAERESIS}'
NO_SELECTION = frozenset[str]()
CONFIDENCE_LIMIT = 83.5
UNTRUSTED = nextafter(CONFIDENCE_LIMIT, ANY_CONFIDENCE)


def _symbol(text: str) -> Mock:
    """Represent the state of a Tesseract iterator over ordinary baseline type.

    :param text: Model transcription.
    :type text: str
    :returns: Symbol iterator double.
    :rtype: Mock
    """
    symbol = Mock(spec=PyResultIterator)
    symbol.GetUTF8Text.return_value = text
    symbol.Confidence.return_value = FULL_CONFIDENCE
    symbol.SymbolIsSuperscript.return_value = False
    symbol.SymbolIsSubscript.return_value = False
    return symbol


class TestProtectsSymbol:
    """Tests for protects_symbol."""

    @pytest.mark.parametrize('text', PRINTED_SYMBOLS)
    def test_notation_is_independent_of_punctuation(self, text: str) -> None:
        """Protect Unicode symbol categories only when selected.

        :param text: Symbol on a technical page.
        :type text: str
        """
        item = _symbol(text)
        assert not protects_symbol(item, DespeckleParams(protect_symbols=True), NO_SELECTION)
        assert protects_symbol(item, DespeckleParams(protect_notation=True), NO_SELECTION)

    def test_baseline_attributes(self) -> None:
        """An ordinary letter may be an index even without a dedicated Unicode character."""
        params = DespeckleParams(protect_notation=True)
        assert params.uses_ocr

        item = _symbol(ORDINARY_LETTER)
        assert not protects_symbol(item, params, NO_SELECTION)

        item.SymbolIsSuperscript.return_value = True
        assert protects_symbol(item, params, NO_SELECTION)

        item.SymbolIsSuperscript.return_value = False
        item.SymbolIsSubscript.return_value = True
        assert protects_symbol(item, params, NO_SELECTION)

    def test_custom_characters_and_inclusive_confidence(self) -> None:
        """Canonical equivalents match, while case and the confidence boundary remain exact."""
        params = DespeckleParams(protected_characters=ACCENTED, minimum_confidence=CONFIDENCE_LIMIT)
        assert params.uses_ocr
        assert not DespeckleParams(minimum_confidence=CONFIDENCE_LIMIT).uses_ocr

        extra = frozenset(params.protected_characters)
        item = _symbol(DECOMPOSED)
        item.Confidence.return_value = UNTRUSTED
        assert not protects_symbol(item, params, extra)

        item.Confidence.return_value = CONFIDENCE_LIMIT
        assert protects_symbol(item, params, extra)
        assert not protects_symbol(_symbol(ACCENTED.upper()), params, extra)
        assert not protects_symbol(_symbol(''), params, extra)


class TestDespeckleParams:
    """Tests for DespeckleParams."""

    @pytest.mark.parametrize('value', [-FULL_CONFIDENCE, nextafter(FULL_CONFIDENCE, float('inf')), float('nan')])
    def test_invalid_confidence(self, value: float) -> None:
        """Reject values outside the confidence scale.

        :param value: Invalid Tesseract confidence.
        :type value: float
        """
        with pytest.raises(ValidationError):
            DespeckleParams(minimum_confidence=value)


@pytest.mark.parametrize('symbol', ['i', 'j', 'ё', 'й', 'ї', '…', ',', ';', ':', '!', '?'])
def test_dotted_letters_and_punctuation_have_protected_marks(symbol: str) -> None:
    """Include decomposed accents and Unicode punctuation.

    :param symbol: A letter with a dot or an accent, or a punctuation mark.
    :type symbol: str
    """
    assert is_mark(symbol)


def test_whole_component_survives_even_if_ocr_box_intersects_one_pixel() -> None:
    """Keep a connected comma but remove an equal-sized isolated stain."""
    ink = np.zeros((1000, 300), dtype=np.bool_)
    ink[60:85, 40:46] = True
    ink[80:82, 60] = True
    ink[80:82, 120] = True

    protected = np.zeros_like(ink)
    protected[80, 60] = True

    expected = np.zeros_like(ink)
    expected[80:82, 120] = True

    removed, count = SpeckFinder(ink, DespeckleParams(strength=3, protect_diacritics=False)).find(lambda: protected)

    assert count == 1
    np.testing.assert_array_equal(removed, expected)
