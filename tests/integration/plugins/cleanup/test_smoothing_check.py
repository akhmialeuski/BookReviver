"""Tests for the smoothing Binarize keeps only when the reading of the page confirms it."""

from typing import TYPE_CHECKING
from unittest.mock import patch

import numpy as np
import pytest
from PIL import Image

from bookreviver.domain.step_settings import OcrLanguage
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.cleanup.binarize import Binarize
from bookreviver.plugins.cleanup.smoothing_check import Reading, SmoothingCheck, check_smoothing
from bookreviver.plugins.kit.cv_image import BLACK
from bookreviver.ports.processing import ProcessorSettings
from tests.harness.images.runner import run_on
from tests.harness.images.scans import SCANS_DIR
from tests.harness.models import MODELS_DIR, RUSSIAN_MISSING, RUSSIAN_MODEL

if TYPE_CHECKING:
    from pathlib import Path

CLEAN_PAGE: Path = SCANS_DIR / 'book_clean_page.jpg'
REFERENCE = Reading(confidence=62, characters=1705)
BETTER = Reading(confidence=73, characters=REFERENCE.characters)
SHORTER = Reading(confidence=BETTER.confidence, characters=REFERENCE.characters - 1)
CHECK_SMOOTHING = 'bookreviver.plugins.cleanup.binarize.check_smoothing'
# The parameters of Binarize and the keys of the evidence it records
SMOOTH: str = 'smooth'
VERIFY_SMOOTHING: str = 'verify_smoothing'
LANGUAGE: str = 'language'
ORIGINAL: str = 'original'
SMOOTHED: str = 'smoothed'
ACCEPTED: str = 'accepted'


class TestBinarizeVerifySmoothing:
    """Tests for Binarize.run with the smoothing checked by a reading of the page."""

    @pytest.mark.skipif(not RUSSIAN_MODEL.is_file(), reason=RUSSIAN_MISSING)
    def test_verify_real_page_in_both_orders(self, tmp_path: Path) -> None:
        """Check the chosen raster and reverse the comparison to detect adaptive carry-over.

        :param tmp_path: Original and candidate processor outputs.
        :type tmp_path: Path
        """
        processor = Binarize()
        settings = ProcessorSettings(models_dir=MODELS_DIR)
        processor.configure(settings)

        masks = []
        for smooth in (False, True):
            result = run_on(processor, CLEAN_PAGE, tmp_path, {SMOOTH: smooth})
            assert result.image is not None
            with Image.open(result.image) as image:
                masks.append(np.asarray(image.convert('L')) == BLACK)
        plain, treated = masks

        reverse = check_smoothing(
            original=treated, smoothed=plain, picture=None, settings=settings, language=OcrLanguage.RUS
        )
        assert reverse is not None

        params = {SMOOTH: True, VERIFY_SMOOTHING: True, LANGUAGE: OcrLanguage.RUS}
        checked = run_on(processor, CLEAN_PAGE, tmp_path, params)
        evidence = checked.data[VersionData.SMOOTHING_CHECK]
        assert Reading(**evidence[ORIGINAL]) == reverse.smoothed
        assert Reading(**evidence[SMOOTHED]) == reverse.original

        assert checked.image is not None
        with Image.open(checked.image) as output:
            kept = treated if evidence[ACCEPTED] else plain
            np.testing.assert_array_equal(np.asarray(output.convert('L')) == BLACK, kept)

    @pytest.mark.parametrize('reading', [BETTER, SHORTER])
    def test_ocr_decision_selects_the_actual_raster(self, tmp_path: Path, reading: Reading) -> None:
        """Compare both OCR decisions against the corresponding independent output.

        :param tmp_path: Output directory for each binary scan.
        :type tmp_path: Path
        :param reading: Evidence after smoothing.
        :type reading: Reading
        """
        choice = SmoothingCheck.compare(original=REFERENCE, smoothed=reading)
        expected = run_on(Binarize(), CLEAN_PAGE, tmp_path, {SMOOTH: choice.accepted})
        assert expected.image is not None
        with Image.open(expected.image) as reference:
            original = np.asarray(reference.convert('L'))

        with patch(CHECK_SMOOTHING, return_value=choice) as compare:
            actual = run_on(Binarize(), CLEAN_PAGE, tmp_path, {SMOOTH: True, VERIFY_SMOOTHING: True})

        compare.assert_called_once()
        assert actual.image is not None
        with Image.open(actual.image) as result:
            np.testing.assert_array_equal(result.convert('L'), original)
