"""Require independent evidence before accepting text smoothing."""

from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest
from PIL import Image

from bookreviver.app.settings import ProcessingSettings
from bookreviver.domain.step_settings import OcrLanguage
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.cleanup.binarize import Binarize
from bookreviver.plugins.cleanup.smoothing_check import Reading, SmoothingCheck, check_smoothing
from bookreviver.plugins.kit.cv_image import BLACK
from bookreviver.ports.processing import ProcessorSettings
from tests.harness.images.runner import run_on
from tests.harness.images.scans import SCANS_DIR

MODELS = ProcessingSettings().models_dir.resolve()
LANGUAGE = OcrLanguage.RUS
MODEL = MODELS / 'tessdata' / f'{LANGUAGE}.traineddata'
REFERENCE = Reading(confidence=62, characters=1705)
BETTER = Reading(confidence=73, characters=REFERENCE.characters)
SHORTER = Reading(confidence=BETTER.confidence, characters=REFERENCE.characters - 1)
NO_TEXT = Reading(confidence=0, characters=0)
SHAPE = (30, 40)
PLATE = np.s_[10:20, 10:30]


def test_coverage_and_confidence_must_both_pass() -> None:
    """More confidence cannot compensate for fewer recognised letters."""
    assert SmoothingCheck.compare(original=REFERENCE, smoothed=BETTER).accepted
    assert not SmoothingCheck.compare(original=REFERENCE, smoothed=SHORTER).accepted
    assert not SmoothingCheck.compare(original=REFERENCE, smoothed=REFERENCE).accepted
    assert not SmoothingCheck.compare(original=NO_TEXT, smoothed=NO_TEXT).accepted
    assert not SmoothingCheck.compare(original=BETTER, smoothed=REFERENCE).accepted


def test_no_recognition_for_picture_only_changes() -> None:
    """No engine is needed when all differences belong to a protected image."""
    original = np.zeros(SHAPE, dtype=np.bool_)
    picture = original.copy()
    picture[PLATE] = True
    assert (
        check_smoothing(original=original, smoothed=picture, picture=picture, settings=None, language=LANGUAGE) is None
    )


@pytest.mark.skipif(not MODEL.exists(), reason='Russian OCR model required')
def test_verify_real_page_in_both_orders(tmp_path: Path) -> None:
    """Check the chosen raster and reverse the comparison to detect adaptive carry-over.

    :param tmp_path: Original and candidate processor outputs.
    :type tmp_path: Path
    """
    processor = Binarize()
    settings = ProcessorSettings(models_dir=MODELS)
    processor.configure(settings)
    source = SCANS_DIR / 'book_clean_page.jpg'
    masks = []
    for smooth in (False, True):
        result = run_on(processor, source, tmp_path, {'smooth': smooth})
        assert result.image is not None
        with Image.open(result.image) as image:
            masks.append(np.asarray(image.convert('L')) == BLACK)
    plain, treated = masks
    reverse = check_smoothing(original=treated, smoothed=plain, picture=None, settings=settings, language=LANGUAGE)
    assert reverse is not None
    checked = run_on(processor, source, tmp_path, {'smooth': True, 'verify_smoothing': True, 'language': LANGUAGE})
    evidence = checked.data[VersionData.SMOOTHING_CHECK]
    assert Reading(**evidence['original']) == reverse.smoothed
    assert Reading(**evidence['smoothed']) == reverse.original
    assert checked.image is not None
    with Image.open(checked.image) as output:
        np.testing.assert_array_equal(
            np.asarray(output.convert('L')) == BLACK, treated if evidence['accepted'] else plain
        )


CHECK_SMOOTHING = 'bookreviver.plugins.cleanup.binarize.check_smoothing'


@pytest.mark.parametrize('reading', [BETTER, SHORTER])
def test_ocr_decision_selects_the_actual_raster(tmp_path: Path, reading: Reading) -> None:
    """Compare both OCR decisions against the corresponding independent output.

    :param tmp_path: Output directory for each binary scan.
    :type tmp_path: Path
    :param reading: Evidence after smoothing.
    :type reading: Reading
    """
    source = SCANS_DIR / 'book_clean_page.jpg'
    choice = SmoothingCheck.compare(original=REFERENCE, smoothed=reading)
    expected = run_on(Binarize(), source, tmp_path, {'smooth': choice.accepted})
    assert expected.image is not None
    with Image.open(expected.image) as reference:
        original = np.asarray(reference.convert('L'))
    with patch(CHECK_SMOOTHING, return_value=choice) as compare:
        actual = run_on(Binarize(), source, tmp_path, {'smooth': True, 'verify_smoothing': True})
    compare.assert_called_once()
    assert actual.image is not None
    with Image.open(actual.image) as result:
        np.testing.assert_array_equal(result.convert('L'), original)
