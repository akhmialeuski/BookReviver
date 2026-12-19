"""Control symbol classification independently of the Tesseract language model."""

from pathlib import Path
from unittest.mock import Mock, patch

import pytest
from tesserocr import PT, PyResultIterator

from bookreviver.domain.geometry import Rect
from bookreviver.domain.layout import BlockKind
from bookreviver.domain.stages import ReviewReason
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.geometry.text_size import TextSize
from bookreviver.plugins.kit.heron import Block
from bookreviver.plugins.kit.tess import ANY_CONFIDENCE, FULL_CONFIDENCE
from tests.harness.images.runner import run_on
from tests.harness.images.scans import SCANS_DIR

ENGINE = 'bookreviver.plugins.geometry.text_size.tesseract'
ITERATE = 'bookreviver.plugins.kit.tess.iterate_level'
REFERENCE = '\N{CYRILLIC SMALL LETTER O}'
BODY_BOX = (32, 40, 42, 54)
SCAN = SCANS_DIR / 'book_clean_page.jpg'
PARAMS = {'letter': REFERENCE, 'minimum_confidence': FULL_CONFIDENCE, 'trust_letter': True}


def _letter() -> Mock:
    """Create a recognised reference on an ordinary baseline.

    :returns: Symbol iterator for one printed letter.
    :rtype: Mock
    """
    item = Mock(spec=PyResultIterator)
    item.Empty.return_value = False
    item.GetUTF8Text.return_value = REFERENCE
    item.SymbolIsSuperscript.return_value = False
    item.SymbolIsSubscript.return_value = False
    item.SymbolIsDropcap.return_value = False
    item.BlockType.return_value = PT.FLOWING_TEXT
    item.Confidence.return_value = FULL_CONFIDENCE
    item.BoundingBox.return_value = BODY_BOX
    return item


@pytest.mark.parametrize('valid', [False, True])
def test_only_body_type_can_override_the_scan_dpi(tmp_path: Path, *, valid: bool) -> None:
    """Discard non-body symbols and trust an exact confidence boundary only for ordinary print.

    :param tmp_path: Working directory for Text size.
    :type tmp_path: Path
    :param valid: Include one eligible letter alongside the rejected ones.
    :type valid: bool
    """
    caption, initial, upper, lower, uncertain, other = _letter(), _letter(), _letter(), _letter(), _letter(), _letter()
    caption.BlockType.return_value = PT.CAPTION_TEXT
    initial.SymbolIsDropcap.return_value = True
    upper.SymbolIsSuperscript.return_value = True
    lower.SymbolIsSubscript.return_value = True
    uncertain.Confidence.return_value = ANY_CONFIDENCE
    other.GetUTF8Text.return_value = REFERENCE.upper()
    symbols = [caption, initial, upper, lower, uncertain, other]
    if valid:
        symbols.append(_letter())
    with patch(ENGINE), patch(ITERATE, return_value=symbols):
        output = run_on(TextSize(), SCAN, tmp_path, PARAMS)
    assert output.data[VersionData.REFERENCE_COUNT] == int(valid)
    assert output.data[VersionData.MATCH_TYPE] is valid
    assert output.review is (None if valid else ReviewReason.LOW_CONFIDENCE)


def test_no_iterator_cannot_override_dpi(tmp_path: Path) -> None:
    """An empty recognition result cannot supply a reference height.

    :param tmp_path: Working directory for Text size.
    :type tmp_path: Path
    """
    with patch(ENGINE) as create:
        create.return_value.__enter__.return_value.GetIterator.return_value = None
        output = run_on(TextSize(), SCAN, tmp_path, PARAMS)
    assert output.review is ReviewReason.LOW_CONFIDENCE
    assert not output.data[VersionData.MATCH_TYPE]


DETECT = 'bookreviver.plugins.geometry.text_size.detect'
PARAGRAPH = Rect(left=20, top=20, width=320, height=500)
SMALL_BOX = (32, 450, 40, 460)
NESTED_NOTE = Rect(left=20, top=420, width=300, height=80)


@pytest.mark.parametrize('kind', [BlockKind.FOOTNOTE, BlockKind.CAPTION, BlockKind.SECTION_HEADER, BlockKind.PICTURE])
@pytest.mark.parametrize('body_first', [False, True])
def test_nested_region_cannot_outvote_body_type(tmp_path: Path, kind: BlockKind, *, body_first: bool) -> None:
    """Reject ambiguous letter centres even when an enclosing text rectangle also contains them.

    :param tmp_path: Working folder for the measured scan.
    :type tmp_path: Path
    :param kind: Non-body class inside the paragraph.
    :type kind: BlockKind
    :param body_first: Order of the model detections.
    :type body_first: bool
    """
    body = Block(BlockKind.TEXT, PARAGRAPH, None)
    note = Block(kind, NESTED_NOTE, None)
    regions = [body, note] if body_first else [note, body]

    small = _letter()
    small.BoundingBox.return_value = SMALL_BOX

    params = {**PARAMS, 'body_only': True}
    with patch(ENGINE), patch(DETECT, return_value=regions), patch(ITERATE, return_value=[_letter(), small, small]):
        result = run_on(TextSize(), SCAN, tmp_path, params)

    assert result.data[VersionData.REFERENCE_HEIGHT] == BODY_BOX[3] - BODY_BOX[1]
    assert result.data[VersionData.REFERENCE_COUNT] == 1
    assert result.data[VersionData.REFERENCE_LINES] == 1
    assert result.data[VersionData.MATCH_TYPE] is True

    with patch(ENGINE), patch(DETECT, return_value=regions), patch(ITERATE, return_value=[small]):
        ambiguous = run_on(TextSize(), SCAN, tmp_path, params)
    assert ambiguous.review is ReviewReason.LOW_CONFIDENCE
    assert not ambiguous.data[VersionData.MATCH_TYPE]
