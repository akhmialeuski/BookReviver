"""Tests for the reconstruction that drops faint reverse print and keeps the strokes of the front."""

from unittest.mock import Mock

import numpy as np

from bookreviver.plugins.cleanup.showthrough import reconstruct
from bookreviver.plugins.kit.cv_image import BLACK, WHITE

SHEET = (240, 240)
BACK_TONE = 168
ACCENT = np.s_[25:30, 40:46]
STAIN = np.s_[25:30, 110:116]
STEM = np.s_[40:160, 40:46]
# What the recognition protects: the stem and the last row of the accent above it
RECOGNISED = np.s_[29:160, 40:46]


class TestReconstruct:
    """Tests for reconstruct."""

    def test_connected_weak_strokes_survive_reconstruction(self) -> None:
        """An entire diagonal stroke survives on the strength of a single dark marker."""
        gray = np.full(SHEET, WHITE, dtype=np.uint8)
        np.fill_diagonal(gray, BACK_TONE)
        gray[0, 0] = BLACK
        gray[: SHEET[0] // 2, -1] = BLACK
        gray[-1, 0] = BACK_TONE
        ink = gray != WHITE

        result, evidence = reconstruct(gray=gray, ink=ink, selection=None)

        assert evidence is not None
        assert evidence.excluded_components == 1
        assert np.diagonal(result).all()
        assert not result[-1, 0]

    def test_no_seeds_or_no_contrast_keeps_the_original_ink(self) -> None:
        """A blank histogram or an empty marker must not erase a page."""
        gray = np.full(SHEET, WHITE, dtype=np.uint8)
        ink = np.eye(*SHEET, dtype=np.bool_)
        assert reconstruct(gray=gray, ink=ink, selection=None)[0] is ink

        gray[-1, 0] = BLACK
        assert reconstruct(gray=gray, ink=ink, selection=None)[0] is ink

    def test_ocr_recovers_only_connected_parts_of_recognised_ink(self) -> None:
        """One marked pixel recovers a detached accent, leaving an identical spot outside."""
        gray = np.full(SHEET, WHITE, dtype=np.uint8)
        gray[ACCENT] = gray[STAIN] = BACK_TONE
        gray[STEM] = BLACK
        ink = gray != WHITE

        protected = np.zeros_like(ink)
        protected[RECOGNISED] = True
        recognize = Mock(return_value=protected)

        result, evidence = reconstruct(gray, ink, None, recognize)

        recognize.assert_called_once()
        assert np.array_equal(recognize.call_args.args[0], ink)

        assert evidence is not None
        assert evidence.rescued_components == evidence.excluded_components == 1
        assert result[ACCENT].all()
        assert not result[STAIN].any()
        assert not (result & ~ink).any()

    def test_no_ocr_when_all_components_have_markers(self) -> None:
        """Avoid loading the model if the first pass retains every stroke."""
        gray = np.full(SHEET, WHITE, dtype=np.uint8)
        np.fill_diagonal(gray, BLACK)
        ink = gray == BLACK
        recognize = Mock()

        result, evidence = reconstruct(gray, ink, None, recognize)

        recognize.assert_not_called()
        assert evidence is not None
        assert evidence.rescued_components == evidence.excluded_components == 0
        assert result is ink
