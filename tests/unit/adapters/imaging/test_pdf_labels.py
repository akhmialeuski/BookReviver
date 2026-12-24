"""Tests for reading the page labels of a PDF from its rules and for spelling the rules of a book as PyMuPDF takes them."""

from typing import Any

import pytest
from delayed_assert import assert_expectations, expect

from bookreviver.adapters.imaging.pdf_labels import (
    PdfLabelKey,
    pdf_label_entries,
    pdf_text,
    read_label_rules,
)
from bookreviver.domain.page_label_rules import LabelStyle, PageLabelRule

HAND_WRITTEN: str = '12a'


def _label_rule(start: int, style: str = '', prefix: str = '', first: int = 1) -> dict[str, Any]:
    """Build a dictionary as ``Document.get_page_labels`` returns it.

    :param start: Page the rule starts at.
    :type start: int
    :param style: Style letter of the rule, or empty.
    :type style: str
    :param prefix: Prefix of the rule.
    :type prefix: str
    :param first: Number of the first page of the run.
    :type first: int
    :returns: The rule as PyMuPDF spells it.
    :rtype: dict[str, Any]
    """
    return {
        PdfLabelKey.START_PAGE: start,
        PdfLabelKey.PREFIX: prefix,
        PdfLabelKey.STYLE: style,
        PdfLabelKey.FIRST_NUMBER: first,
    }


class TestReadLabelRules:
    """Tests for read_label_rules()."""

    def test_the_style_letters_become_the_styles_of_the_domain(self) -> None:
        """Verify each letter of PDF 32000 reads as its style, and an unknown letter reads as a prefix alone."""
        entries = [
            _label_rule(0, 'D'),
            _label_rule(1, 'R'),
            _label_rule(2, 'r'),
            _label_rule(3, 'A'),
            _label_rule(4, 'a'),
            _label_rule(5, 'X', prefix='x'),
        ]

        rules = read_label_rules(entries, page_count=6)

        assert [rule.style for rule in rules] == [
            LabelStyle.ARABIC,
            LabelStyle.ROMAN_UPPER,
            LabelStyle.ROMAN_LOWER,
            LabelStyle.ALPHA_UPPER,
            LabelStyle.ALPHA_LOWER,
            LabelStyle.NONE,
        ]

    def test_rules_come_in_page_order_and_a_rule_past_the_last_page_is_dropped(self) -> None:
        """Verify the rules are sorted by their start and one that starts after the last page is left out."""
        rules = read_label_rules([_label_rule(2, 'D'), _label_rule(0, 'r'), _label_rule(9, 'D')], page_count=4)

        assert [(rule.first_index, rule.style) for rule in rules] == [
            (0, LabelStyle.ROMAN_LOWER),
            (2, LabelStyle.ARABIC),
        ]

    def test_the_prefix_and_the_first_number_are_kept(self) -> None:
        """Verify a rule keeps its prefix and the number of its first page."""
        [rule] = read_label_rules([_label_rule(0, 'D', prefix='A-', first=7)], page_count=2)

        expect(rule == PageLabelRule(first_index=0, style=LabelStyle.ARABIC, prefix='A-', start=7))
        assert_expectations()

    @pytest.mark.parametrize(
        ('shown', 'text'),
        [('<feff04220430>', '\u0422\u0430'), ('<41>', 'A'), ('<4>', '@'), ('plain', 'plain')],
        ids=['utf-16', 'latin-1', 'odd-digits', 'literal'],
    )
    def test_a_prefix_shown_as_hexadecimal_digits_is_decoded(self, shown: str, text: str) -> None:
        """Verify the form PyMuPDF shows a non-ASCII string in is turned back into text.

        :param shown: The prefix as PyMuPDF returns it.
        :type shown: str
        :param text: The text of the prefix.
        :type text: str
        """
        [rule] = read_label_rules([_label_rule(0, 'D', prefix=shown)], page_count=1)

        assert rule.prefix == text


class TestPdfText:
    """Tests for pdf_text()."""

    @pytest.mark.parametrize(
        ('text', 'expected'),
        [
            ('Plate ', 'Plate '),
            ('(a)', '\\050a\\051'),
            ('a\\b', 'a\\134b'),
            ('line\nbreak', 'line\\012break'),
            ('\u0422', '\\376\\377\\004"'),
        ],
        ids=['plain', 'parentheses', 'backslash', 'control', 'non-ascii'],
    )
    def test_text_is_written_as_the_inside_of_a_literal_string(self, text: str, expected: str) -> None:
        """Verify what a literal string cannot hold is written as an octal escape, a non-ASCII text in UTF-16.

        :param text: The text of a prefix.
        :type text: str
        :param expected: The inside of the literal string.
        :type expected: str
        """
        assert pdf_text(text) == expected


class TestPdfLabelEntries:
    """Tests for pdf_label_entries()."""

    def test_rules_become_the_dictionaries_of_set_page_labels(self) -> None:
        """Verify the style letters, the escaped prefix and the first numbers of the rules."""
        rules = [
            PageLabelRule(first_index=0, style=LabelStyle.ROMAN_LOWER),
            PageLabelRule(first_index=3, style=LabelStyle.ARABIC, prefix='(x)', start=4),
            PageLabelRule(first_index=4, style=LabelStyle.NONE, prefix=HAND_WRITTEN),
        ]

        assert pdf_label_entries(rules) == [
            _label_rule(0, 'r'),
            _label_rule(3, 'D', prefix='\\050x\\051', first=4),
            _label_rule(4, '', prefix=HAND_WRITTEN),
        ]
