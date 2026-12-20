"""Tests for the evidence that the reading of a page gives before its smoothed text is kept."""

import numpy as np

from bookreviver.domain.step_settings import OcrLanguage
from bookreviver.plugins.cleanup.smoothing_check import Reading, SmoothingCheck, check_smoothing

REFERENCE = Reading(confidence=62, characters=1705)
BETTER = Reading(confidence=73, characters=REFERENCE.characters)
SHORTER = Reading(confidence=BETTER.confidence, characters=REFERENCE.characters - 1)
NO_TEXT = Reading(confidence=0, characters=0)
SHAPE = (30, 40)
PLATE = np.s_[10:20, 10:30]


class TestSmoothingCheckCompare:
    """Tests for SmoothingCheck.compare."""

    def test_coverage_and_confidence_must_both_pass(self) -> None:
        """More confidence cannot compensate for fewer recognised letters."""
        assert SmoothingCheck.compare(original=REFERENCE, smoothed=BETTER).accepted
        assert not SmoothingCheck.compare(original=REFERENCE, smoothed=SHORTER).accepted
        assert not SmoothingCheck.compare(original=REFERENCE, smoothed=REFERENCE).accepted
        assert not SmoothingCheck.compare(original=NO_TEXT, smoothed=NO_TEXT).accepted
        assert not SmoothingCheck.compare(original=BETTER, smoothed=REFERENCE).accepted


class TestCheckSmoothing:
    """Tests for check_smoothing."""

    def test_no_recognition_for_picture_only_changes(self) -> None:
        """No engine is needed when all differences belong to a protected image."""
        original = np.zeros(SHAPE, dtype=np.bool_)
        picture = original.copy()
        picture[PLATE] = True

        checked = check_smoothing(
            original=original, smoothed=picture, picture=picture, settings=None, language=OcrLanguage.RUS
        )

        assert checked is None
