"""Tests for the evidence that the glyphs of a page give for the height of its body type."""

from bookreviver.plugins.geometry.text_size import GlyphEvidence

BODY_HEIGHT = 29.0
NOTE_HEIGHT = 11.0
LEFT_LINE = (20, 30, 220, 70)
RIGHT_LINE = (240, 30, 440, 70)
FOOTNOTE = (20, 100, 440, 120)
REFERENCE = 'o'
NOTE_LENGTH = 10
NOTE_TEXT = REFERENCE * NOTE_LENGTH


class TestGlyphEvidenceHeight:
    """Tests for GlyphEvidence.height."""

    def test_short_lines_in_adjacent_columns_outvote_a_dense_note(self) -> None:
        """Use both coordinates to distinguish columns sharing one baseline."""
        evidence = GlyphEvidence()
        for line in (LEFT_LINE, RIGHT_LINE):
            evidence.add(REFERENCE, line, BODY_HEIGHT)
        for letter in NOTE_TEXT:
            evidence.add(letter, FOOTNOTE, NOTE_HEIGHT)

        assert evidence.height(balance_lines=False) == NOTE_HEIGHT
        assert evidence.height(balance_lines=True) == BODY_HEIGHT
